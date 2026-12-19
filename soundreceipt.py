"""Verify native menu actions against new entries in an editor's accessible activity log."""

import math
import re
import shutil
import tempfile
import time
import wave
from collections import deque
from pathlib import Path

import win32gui as gui

import proof
import relay
import roam

_CLOCK = r"(\d+):([0-5]\d)[.,](\d{2,3})"
_OPEN = re.compile(r"Opened (.+\.wav)\. Length " + _CLOCK + r", (\d+) channels?, (\d+) hertz\.(?: .*)?", re.I)
_SELECT = re.compile(r"Selected the whole audio, " + _CLOCK + r"\.", re.I)
_ACTIONS = {
    "swap": r"swap (?:stereo |left and right )?channels|swap left and right",
    "reverse": r"reverse(?: audio)?",
    "invert": r"invert(?: polarity| phase)?",
}


def propose(state, ops, history):
    if history or state.get("view") != "editor" or not ops or not all(op in _ACTIONS for op in ops):
        return False
    labels = [v.casefold() for v in state.get("items", {}).values()]
    return (labels.count("command file > save") == labels.count("command edit > select all") == 1
            and sum(bool(_OPEN.fullmatch(line)) for line in state.get("reading", [])) == 1)


def _length(clock, meta):
    minutes, seconds, part = clock
    unit = 10 ** len(part)
    value = (int(minutes) * 60 + int(seconds)) * unit + int(part)
    return abs(value * meta["rate"] - meta["frames"] * unit) <= meta["rate"]


def _bound(messages, name, meta):
    opened = [m for line in messages if (m := _OPEN.fullmatch(line))]
    if len(opened) != 1:
        return False
    m = opened[0]
    return (m[1].casefold() == name.casefold() and _length(m.groups()[1:4], meta)
            and int(m[5]) == meta["channels"] and int(m[6]) == meta["rate"])


_MENUS = {
    "select": "Edit > Select all", "save": "File > Save",
    "clear": "Edit > Clear selection", "undo": "Edit > Undo",
    "left": "Effects > Pan", "right": "Effects > Pan",
    "difference": "Effects > Remove or reduce vocals",
    "gain": r"Effects > Gain(?: \(volume up or down\))?",
    "mix": "Mix > Mix a file in at the cursor",
}
_LABELS = {"left": "pan", "right": "pan", "difference": "vocal removal",
           "gain": f"gain {20 * math.log10(2):.1f} dB"}


def _command(menus, op):
    pattern = _MENUS.get(op)
    if not pattern:
        pattern = r"(?:Effects?|Process|Tools|Audio|Edit) > (?:" + _ACTIONS[op] + ")"
    options = [(title, key) for title, key, enabled in menus if enabled and re.fullmatch(pattern, title, re.I)]
    if len(options) != 1:
        raise ValueError("Missing or ambiguous menu action")
    return options[0]


def _routes(menus, ops):
    """Find short paths to unit rows of the requested signed stereo permutation."""
    available = set()
    for key in [*_MENUS, *_ACTIONS]:
        try:
            _command(menus, key)
            available.add(key)
        except ValueError:
            pass
    if not {"select", "save"} <= available:
        raise ValueError("No verified selection and save")
    if set(ops) <= available:
        return []
    if not ({"undo", "mix", "clear"} <= available and ("reverse" not in ops or "reverse" in available)):
        raise ValueError("Missing stereo controls")
    a, b = (2, 1) if ops.count("swap") % 2 else (1, 2)
    if ops.count("invert") % 2:
        a, b = -a, -b
    goals = [(a, 0), (0, b)]
    # Signed channel numbers describe signal routing only. No output samples are synthesized.
    start = (1, 2)
    paths = {start: []}
    queue = deque([start])
    while queue:
        left, right = here = queue.popleft()
        edges = {"left": (left, 0), "right": (0, right), "swap": (right, left),
                 "invert": (-left, -right)}
        if (not left or not right) and "gain" in available:
            # Classic centre cancellation returns half the difference and its opposite.
            # Restrict it to an isolated channel, then compensate for half amplitude.
            edges["difference"] = (left - right, right - left)
        for key, result in edges.items():
            if key in available and result not in paths and any(result):
                paths[result] = paths[here] + ([key, "gain"] if key == "difference" else [key])
                queue.append(result)
    if any(goal not in paths for goal in goals):
        raise ValueError("No lossless stereo route")
    return [(goal, paths[goal]) for goal in goals]


def _check_row(source, part, goal):
    """Validate a GUI-rendered isolated channel before mixing it into another document."""
    meta = proof.audio_info(source)
    if not meta or meta["channels"] != 2 or proof.audio_info(part) != meta:
        return False
    width = meta["bits"] // 8
    with wave.open(str(source), "rb") as a, wave.open(str(part), "rb") as b:
        for start in range(0, meta["frames"], 16384):
            size = min(16384, meta["frames"] - start)
            raw = proof.pcm_frames(a.readframes(size), width, 2)
            actual = proof.pcm_frames(b.readframes(size), width, 2)
            if len(raw) != size or len(actual) != size:
                return False
            for i, channel in enumerate(goal):
                expected = 0 if not channel else raw[:, abs(channel) - 1] * (1 if channel > 0 else -1)
                if (actual[:, i] != expected).any():
                    return False
    return True


def _options(proc, root, bridge, op, part):
    def modal(title, prior=0):
        for _ in range(38):
            time.sleep(.05)
            windows = roam.handles(proc)
            if len(windows) == 1 and windows[0] != prior:
                w = windows[0]
                if (gui.GetWindow(w, 4) == root and roam.pid(root) == proc.pid and not gui.IsWindowEnabled(root)
                        and gui.GetClassName(w) == "#32770" and gui.GetWindowText(w).casefold() == title.casefold()):
                    return w
        raise ValueError("Missing owned audio dialog")

    def accept(w, picker=False):
        relay.active(proc, w)
        if gui.GetWindow(w, 4) != root or gui.IsWindowEnabled(root):
            raise ValueError("Lost dialog ownership")
        ok, = [c for c, kind, number, _ in roam.children(w) if kind == "Button" and gui.IsWindowEnabled(c)
               and (number == 1 if picker else gui.GetWindowText(c).replace("&", "") == "OK")]
        gui.PostMessage(ok, 245, 0, 0)

    def number(w, label, value):
        field, = [r["hwnd"] for r in bridge.call(w)["rows"] if r["kind"] == "Edit" and r["enabled"]
                  and r["write"] and re.fullmatch(label, r["name"], re.I)]
        if not gui.IsChild(w, field) or roam.pid(field) != proc.pid or gui.GetClassName(field) != "Edit":
            raise ValueError("Unbound effect value")
        roam.replace(field, str(value))

    if op == "difference":
        previous = 0
        for label in ("Classic removal", "Remove vocals completely"):
            w = modal("Remove or reduce vocals", previous)
            option, = [r for r in bridge.call(w)["rows"] if r["kind"] == "ListItem" and r["enabled"]
                       and re.fullmatch(re.escape(label) + r"(?: \(.*\))?", r["name"], re.I)]
            relay.tap(proc, w, option)
            time.sleep(.08)
            accept(w)
            previous = w
    elif op in ("left", "right"):
        w = modal("Pan")
        number(w, r"Pan, minus 100 is full left, 100 is full right, 0 is center:?", -100 if op == "left" else 100)
        accept(w)
    elif op == "gain":
        w = modal("Gain")
        number(w, r"Gain in dB(?: \(.*\))?:?", 20 * math.log10(2))
        accept(w)
    elif op == "mix":
        w = modal("Choose the audio to mix in at the cursor")
        field = roam.file_edit(w, roam.children(w))
        if not field or not gui.IsChild(w, field) or part.resolve() != part or part.stat().st_nlink != 1:
            raise ValueError("Unbound audio import")
        roam.replace(field, str(part))
        accept(w, True)
        w = modal("Mix options", w)
        number(w, r"Volume of the added audio in dB(?: \(.*\))?:?", 0)
        number(w, r"Pan of the added audio \(minus 100 left, 100 right, 0 center\):?", -100)
        accept(w)


def _effect(op):
    return re.escape(_LABELS[op]) if op in _LABELS else _ACTIONS[op]


def _receipt(previous, messages, op, meta, path):
    if not previous or messages[:len(previous)] != previous:
        return False
    new = messages[len(previous):]
    if op == "select":
        return len(new) == 1 and bool((m := _SELECT.fullmatch(new[0])) and _length(m.groups(), meta))
    if op == "save":
        return any(s.casefold() == f"saved to {path}.".casefold() for s in new)
    return (len(new) == 1 and
            bool(re.fullmatch(r"(?:" + _effect(op) + r") applied to the selection\.", new[0], re.I)))


def edit(app, bridge, path, ops, event):
    """Require fresh document, full-selection, effect and destination acknowledgements."""
    name, proc, root = app
    roam.private_desktop()
    source = path.parent.parent / "inputs" / name
    meta = proof.audio_info(path)
    if (not meta or name != path.name or path.parent.name != "delivery" or source.samefile(path)
            or not ops or not all(op in _ACTIONS for op in ops)):
        raise ValueError("Unbound audio receipt")
    proof.audio_ops(ops, meta["channels"])
    original, prior = relay.digest(source), relay.digest(path)
    event.update(method="activity_log", confirmed_audio=[])

    def messages(saved=False):
        relay.active(proc, root)
        title = gui.GetWindowText(root)
        if (not gui.IsWindowEnabled(root) or not re.match(r"^\*?\s*" + re.escape(name) + r"(?:\s|$)", title, re.I)
                or path.resolve() != path or source.resolve() != source or path.stat().st_nlink != 1
                or relay.digest(source) != original or (not saved and relay.digest(path) != prior)):
            raise ValueError("Changed audio binding")
        lines = [r["name"] for r in bridge.call(root)["rows"] if r["kind"] == "ListItem" and r["enabled"]]
        lines = [s for s in lines if not s.startswith("Checking for updates - ")]
        if not _bound(lines, name, meta):
            raise ValueError("Ambiguous audio activity log")
        return lines, title.startswith("*")


    lines, dirty = messages()
    if dirty:
        raise ValueError("Dirty audio document")
    routes = _routes(relay.menu_paths(proc, root), ops)

    def run(op, undo="", part=None):
        nonlocal lines, dirty, prior
        before, was_dirty = messages()
        if before != lines or dirty != was_dirty:
            raise ValueError("Unobserved audio changes")
        action = _command(relay.menu_paths(proc, root), op)
        relay.dispatch(proc, root, action, bridge)
        event["actions"].append(action[0])
        _options(proc, root, bridge, op, part)
        expect_dirty = was_dirty if op in {"select", "clear"} else op != "save"
        for _ in range(32):
            time.sleep(.06)
            if not gui.IsWindowEnabled(root):
                continue
            current, changed = messages(op == "save")
            if changed != expect_dirty or current[:len(before)] != before:
                continue
            new = current[len(before):]
            if op == "undo":
                ack = bool(len(new) == 1 and re.fullmatch("Undid (?:" + _effect(undo) + r")\.", new[0], re.I))
            elif op == "mix":
                ack = ("mix file applied to the whole audio." in new
                       and f"Mixed {part.name} in at 0:00.00." in new)
            elif op == "clear":
                ack = new == ["Selection cleared."]
            else:
                ack = _receipt(before, current, op, meta, path)
            if ack:
                lines, dirty = current, changed
                break
        else:
            raise ValueError("Missing audio activity confirmation")
        if op == "select":
            event["full_selection"] = True
        elif op == "save":
            if relay.digest(path) == prior or proof.audio_info(path) != meta:
                raise ValueError("Unconfirmed audio save")
            prior = relay.digest(path)

    if routes:
        if original != prior or meta["channels"] != 2:
            raise ValueError("Requires a fresh stereo source")
        event["signal_routes"] = routes
        with tempfile.TemporaryDirectory(dir=path.parent.parent) as scratch:
            part = Path(scratch) / "channel.wav"
            for index, (goal, commands) in enumerate(routes):
                for command in commands:
                    run("select")
                    run(command)
                if index == 0:
                    run("save")
                    shutil.copyfile(path, part)
                    if not _check_row(source, part, goal):
                        raise ValueError("Unexpected isolated audio channel")
                    event["channel_verified"] = True
                    for command in reversed(commands):
                        run("undo", undo=command)
            run("clear")
            run("mix", part=part)
            if ops.count("reverse") % 2:
                run("select")
                run("reverse")
    else:
        run("select")
        for op in ops:
            run(op)
    run("save")
    if not proof.audio_matches(source, path, ops):
        raise ValueError("Audio sample verification failed")
    event.update(confirmed_audio=list(ops), save_verified=True)
