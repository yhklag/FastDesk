"""Bind an imported stereo mix to two waveform lanes, then verify the rendered samples."""

import re
import time
import wave
from pathlib import Path

import proof


def _single(rows, path, info, imported=True):
    names = [r["name"] for r in rows if r["kind"] == "Text" and r.get("enabled")]
    if imported:
        imports = [t for t in names if re.match(r"Imported\s", t, re.I)]
        if len(imports) != 1 or not re.match(
                r"Imported\s+" + re.escape(path.name) + r"\s+at sample 0(?:\.|$)", imports[0], re.I):
            return False
    spans = [m[1] for t in names if (m := re.match(r"(\d+) physical spans?\b", t, re.I))]
    times = [m.groups() for t in names if (m := re.fullmatch(
        r"0+:00\.000\s*/\s*(\d+):([0-5]\d)\.(\d{3})", t))]
    if spans != ["1"] or len(times) != 1 or sum(r["kind"] == "ListItem" for r in rows) > 1:
        return False
    minutes, seconds, ms = map(int, times[0])
    return abs((minutes * 60 + seconds) * 1000 + ms - 1000 * info["frames"] / info["rate"]) <= 1.1


def _lanes(frame, path, info):
    """Align both visible baselines with the source's local peak-to-peak envelopes."""
    import cv2
    import numpy as np
    from PIL import Image

    if (not isinstance(frame, Image.Image) or max(frame.size) > 4096
            or frame.width * frame.height > 4_000_000 or not 256 <= info["frames"] <= 2_000_000):
        return False
    with wave.open(str(path), "rb") as stream:
        samples = np.frombuffer(stream.readframes(info["frames"]), "<i2").astype(np.float32).reshape(-1, 2)
    ink = (np.asarray(frame.convert("L")) < 155).astype(np.uint8)
    lines = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, 51), np.uint8))
    contours = cv2.findContours(lines, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]
    lanes = {}
    for c in contours[:256]:
        x, y, w, h = cv2.boundingRect(c)
        y += h // 2
        if h > 12 or w < 72 or w > len(samples) or y < 16 or y + 16 >= frame.height:
            continue
        levels = ink[y-16:y+17, x:x+w].sum(0)
        # A ruler or playhead can cross the start of both lanes.
        offset = next((j + 1 for j in range(11, -1, -1) if levels[j] > 24), 0)
        profile = levels[offset+1:-1]
        if profile.std() < .7:
            continue
        lanes.setdefault((x+offset, w-offset), []).append((y, profile))
    for (_, w), group in lanes.items():
        if len(group) < 2:
            continue
        group.sort(key=lambda p: p[0])
        spans = None
        for (y, left), (z, right) in zip(group, group[1:]):
            if not 32 <= z - y <= 160:
                continue
            if spans is None:
                edges = np.arange(w) * len(samples) // w
                spans = (np.maximum.reduceat(samples, edges) - np.minimum.reduceat(samples, edges))[1:-1]
            if all(s.std() > 1 and np.corrcoef(profile, s)[0, 1] >= .82
                   for profile, s in zip((left, right), spans.T)):
                return True
    return False


def matches(rows, path, frame):
    if not any(r["kind"] == "Text" and r["name"].lower().startswith("imported ") for r in rows):
        return False
    info = proof.audio_info(path)
    return bool(info and info["bits"] == 16 and info["channels"] == 2 and _single(rows, path, info)
                and _lanes(frame, path, info))


def _one(rows, kind, pattern):
    found = [r for r in rows if r["kind"] == kind and r["enabled"] and re.fullmatch(pattern, r["name"], re.I)]
    if len(found) != 1:
        raise ValueError("Missing or ambiguous audio control: " + pattern)
    return found[0]


def _matrix(ops):
    rows = [[1, 0], [0, 1]]
    for op in ops:
        if op == "swap":
            rows.reverse()
        elif op == "invert":
            rows = [[-v for v in row] for row in rows]
        else:
            raise ValueError("Not a channel routing operation")
    return [",".join(map(str, row)) for row in rows]


def _route(rows, ops, visited):
    """Choose one action in the current view. Prefer an exact effect over a configurable matrix."""
    choices = [r for r in rows if r["enabled"] and r["kind"] in ("MenuItem", "Button")]
    if ops == ["export"]:
        targets = [("export", r"Export (?:master )?WAV(?:\.{3}|…)?")]
        groups = ("WAV", "File", "Export")
    else:
        targets = []
        if ops == ["swap"]:
            targets.append(("swap", r"Swap (?:stereo |left and right )?(?:source )?channels"))
        if ops == ["invert"]:
            targets.append(("invert", r"Invert (?:stereo )?(?:phase|polarity)"))
        targets.append(("matrix", r"(?:Stereo )?Channel routing(?:\.{3}|…)?"))
        groups = ("Channels", "Stereo", "Routing", "Layer", "Track", "Process", "Effects", "Edit")
    for intent, pattern in targets:
        hits = [r for r in choices if re.fullmatch(pattern, r["name"], re.I) and r.get("expandState") != "Collapsed"]
        if len(hits) > 1:
            raise ValueError("Ambiguous audio command")
        if hits:
            return intent, hits[0]
    for group in groups:
        if group.lower() in visited:
            continue
        hits = [r for r in choices if r["kind"] == "MenuItem" and r["name"].lower() == group.lower()]
        if len(hits) == 1:
            return "inspect", hits[0]
    raise ValueError("No matching stereo or export capability")


def edit(app, bridge, path, ops, event):
    import tempfile

    import ensemble as engine
    import relay
    import roam
    import soundaction
    import studio
    import win32api
    import win32gui as gui

    roam.private_desktop()
    name, proc, root = app
    info = proof.audio_info(path)
    if (name != path.name or path.parent.name != "delivery" or not path.is_absolute()
            or path.resolve() != path or path.stat().st_nlink != 1 or not info
            or not re.fullmatch(r"[\w -]+\.wav", name, re.I)):
        raise ValueError("Unbound audio delivery")
    proof.audio_ops(ops, info["channels"])
    matrix = _matrix(ops)
    before = relay.digest(path)
    event.update(method="stereo routing", predicted_audio=ops, export_verified=False, confirmed_audio=[])
    actions = event.setdefault("actions", [])

    def view(w):
        relay.active(proc, w)
        if engine.target(proc, root) != w:
            raise ValueError("Stale audio menu")
        return bridge.call(w)

    def child(w, row):
        x, y = engine.seek.center(w, row)
        for i in range(30):
            relay.active(proc, w)
            if engine.target(proc, root) != w:
                break
            dx = x + i % min(17, max(1, row["box"][2] // 3))
            if not (0 <= dx < gui.GetClientRect(w)[2] and 0 <= y < gui.GetClientRect(w)[3]):
                raise ValueError("Outside audio menu")
            gui.PostMessage(w, 512, 0, win32api.MAKELONG(dx, y))
            time.sleep(.034)
        sub = engine.target(proc, root)
        if sub in (root, w):
            raise ValueError("No audio submenu")

    def dispatch(goal):
        visited = set()
        for _ in range(5):
            w = engine.target(proc, root)
            state = view(w)
            event.setdefault("menu_views", []).append(dict(
                root=w == root, menus=sum(r["kind"] == "MenuItem" for r in state["rows"]),
                groups=sum(r.get("expandState") == "Collapsed" for r in state["rows"])))
            intent, row = _route(state["rows"], goal, visited)
            if intent == "inspect":
                visited.add(row["name"].lower())
            if w == root or row["kind"] == "Button":
                engine.point(proc, w, *engine.seek.center(w, row))
            elif intent == "inspect":
                if row.get("expandState") != "Collapsed":
                    raise ValueError("Unverified audio group")
                child(w, row)
            else:
                bridge.call(w, f" {row['id']} {state['signature']} menu")
            actions.append(row["name"])
            time.sleep(.15)
            if intent != "inspect":
                return intent
            # Reading the old menu too early can send the next operation to its parent.
            for _ in range(16):
                if engine.target(proc, root) != w:
                    break
                time.sleep(.05)
            else:
                # Activation can consume the first click. Only retry a group, once,
                # after re-reading the same root and ruling out a pending child.
                if (w != root or row["kind"] != "MenuItem" or engine.present(proc) != [root]
                        or event.get("group_retry") or relay.digest(path) != before):
                    raise ValueError("No audio menu transition")
                fresh = view(root)
                again = _one(fresh["rows"], "MenuItem", re.escape(row["name"]))
                if again["box"] != row["box"] or again.get("expandState") == "Expanded":
                    raise ValueError("Changed audio menu group")
                event["group_retry"] = True
                engine.point(proc, root, *engine.seek.center(root, again))
                actions.append(again["name"])
                for _ in range(15):
                    time.sleep(.06)
                    if engine.target(proc, root) != root:
                        break
                else:
                    raise ValueError("No audio menu transition")
        raise ValueError("Audio menu search limit")

    rows = view(root)["rows"]
    if not matches(rows, path, roam.render(proc, root)):
        raise ValueError("Changed stereo mix")
    event["source_lanes"] = 2
    # A second editor can cover the menu or take focus during parallel preparation.
    # Only bring this worker's verified document to the top of the private desktop.
    relay.active(proc, root)
    gui.SetWindowPos(root, 0, 0, 0, 0, 0, 3)
    time.sleep(.10)
    intent = dispatch(ops)
    if intent == "swap":
        status = r"Swapped (?:stereo )?(?:source[- ])?channels?\b.*"
    elif intent == "invert":
        status = r"(?:Inverted (?:phase|polarity)|(?:Phase|Polarity) inverted)\.?"
    else:
        w = engine.target(proc, root)
        settings = view(w)["rows"]
        _one(settings, "Text", r".*comma-separated coefficient per source channel, in source order.*")
        fields = sorted([r for r in settings if r["kind"] == "Edit" and r["enabled"]], key=lambda r: r["box"][1])
        if (w == root or not re.fullmatch(r"(?:Layer|Track) channel routing", gui.GetWindowText(w), re.I)
                or len(fields) != 2 or fields[0]["box"][0] != fields[1]["box"][0]
                or fields[0]["box"][1] + fields[0]["box"][3] >= fields[1]["box"][1]):
            raise ValueError("Ambiguous stereo matrix")
        for row, value in zip(fields, matrix):
            engine.point(proc, w, *engine.seek.center(w, row))
            time.sleep(.09)
            if not any(r["focused"] and r["kind"] == "Edit" and r["box"] == row["box"] for r in view(w)["rows"]):
                raise ValueError("Lost coefficient focus")
            studio.key(w, 36)
            for _ in range(32):
                studio.key(w, 46)
            for ch in value:
                gui.PostMessage(w, 258, ord(ch), 1)
            time.sleep(.08)
        event["routing"] = matrix
        apply = _one(view(w)["rows"], "Button", "Apply")
        engine.point(proc, w, *engine.seek.center(w, apply))
        actions.append("Apply")
        time.sleep(.2)
        status = r"(?:Layer|Track) channel routing updated\.?"
    rows = view(root)["rows"]
    if not _single(rows, path, info, False):
        raise ValueError("Timeline changed during routing")
    event["routing_feedback"] = _one(rows, "Text", status)["name"]
    dispatch(["export"])
    for _ in range(80):
        dialogs = [w for w in roam.handles(proc) if gui.GetClassName(w) == "#32770"
                   and re.fullmatch(r"Export (?:master )?WAV(?: [—-] [\d:.]+)?", gui.GetWindowText(w), re.I)]
        if len(dialogs) == 1:
            w = dialogs[0]
            entries = roam.children(w)
            field = roam.file_edit(w, entries)
            if field:
                break
        time.sleep(.05)
    else:
        raise ValueError("Missing waveform export dialog")
    buttons = [k for k, kind, i, _ in entries if kind == "Button" and i == 1
               and gui.IsWindowEnabled(k) and engine.seek.label(gui.GetWindowText(k)) in ("save", "export", "保存", "导出")]
    if (len(buttons) != 1 or gui.GetAncestor(w, 3) != gui.GetAncestor(root, 3)
            or roam.pid(field) != proc.pid or roam.pid(buttons[0]) != proc.pid):
        raise ValueError("Unbound waveform export")
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as folder:
        dest = Path(folder) / name
        relay.active(proc, w)
        roam.replace(field, str(dest))
        if relay.native.read_value(field, 512) != str(dest) or dest.exists():
            raise ValueError("Changed waveform destination")
        relay.active(proc, w)
        gui.PostMessage(buttons[0], 245, 0, 0)
        actions.append("export verified path")
        for _ in range(60):
            time.sleep(.05)
            rendered = proof.audio_info(dest)
            if rendered and w not in roam.handles(proc) and engine.present(proc):
                break
        else:
            raise ValueError("No PCM render")
        event["rendered"] = rendered
        if (rendered["rate"] != info["rate"] and rendered["channels"] == info["channels"]
                and abs(rendered["frames"] - info["frames"] * rendered["rate"] / info["rate"]) <= 1):
            raise soundaction.ProjectRate(rendered["rate"])
        soundaction.normalize_export(path, dest, ops)
        if path.resolve() != path or path.stat().st_nlink != 1 or relay.digest(path) != before:
            raise ValueError("Changed stereo source")
        dest.replace(path)
        event.update(export_verified=True, confirmed_audio=ops)
