"""Locate full-file PCM lanes by their amplitude envelopes, without assuming a theme."""

import re
import time
import wave

import cv2
import numpy as np
from PIL import Image

import proof


def _lanes(frame):
    gray = np.asarray(frame.convert("L"))
    mode = int(np.median(gray[::8, ::8]))
    mask = cv2.bitwise_not(cv2.inRange(gray, mode - 60, mode + 60))
    joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8))
    contours = cv2.findContours(joined, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]
    for x, y, w, h in sorted(map(cv2.boundingRect, contours), key=lambda b: b[1]):
        if w < max(96, frame.width // 5) or h < 7 or h >= w:
            continue
        ink = mask[y:y+h, x:x+w] != 0
        # A bordered overview can duplicate the first waveform but is not a channel.
        if ink.any(axis=0).mean() < 0.85 or min(ink[0].mean(), ink[-1].mean()) > 0.9:
            continue
        heights = ink.sum(axis=0)
        if heights.std() >= 1.4:
            yield (x, y, w, h), heights


def preview(path, frame):
    """Require aligned, disjoint evidence for every channel. Polarity is unobservable here."""
    info = proof.audio_info(path)
    if (not info or not 2 <= info["channels"] <= 8 or info["bits"] != 16
            or not 256 <= info["frames"] <= 2_000_000 // info["channels"]
            or not isinstance(frame, Image.Image) or min(frame.size) < 32
            or max(frame.size) > 4096 or frame.width * frame.height > 4_000_000):
        return {}
    count = info["channels"]
    try:
        with wave.open(str(path), "rb") as sound:
            raw = sound.readframes(info["frames"])
        samples = np.frombuffer(raw, "<i2").reshape(info["frames"], count).astype(np.float32)
    except (ValueError, wave.Error, EOFError, OSError):
        return {}

    lanes = list(_lanes(frame))
    if len(lanes) > 24:
        return {}
    matches = []
    for i in range(len(lanes) - count + 1):
        group = lanes[i:i+count]
        x, _, width, _ = group[0][0]
        if width > len(samples) or any(
            abs(b[0] - x) > 3 or abs(b[2] - width) > 3 or b[1] < a[1] + a[3]
            for (a, _), (b, _) in zip(group, group[1:])
        ):
            continue
        scores = []
        for channel, ((_, _, w, _), observed) in enumerate(group):
            if w > len(samples):
                break
            edges = np.arange(w, dtype=np.int64) * len(samples) // w
            series = samples[:, channel]
            peaks = np.maximum.reduceat(series, edges) - np.minimum.reduceat(series, edges)
            profiles = np.stack((observed, peaks, peaks[::-1]))
            smooth = profiles[:, :-2] + profiles[:, 1:-1] + profiles[:, 2:]
            if smooth.std(axis=1).min() < 1:
                break
            scores.append(np.corrcoef(smooth)[0, 1:])
        if len(scores) != count:
            continue
        # Every lane must independently support the same direction.
        signs = np.min(scores, axis=0)
        direction = int(signs.argmax())
        if signs[direction] < 0.80 or signs[direction] - np.max(scores, axis=0)[1-direction] < 0.25:
            continue
        matches.append(dict(visible=("source", "reversed")[direction], lanes=[list(b) for b, _ in group],
                            forward=round(float(signs[0]), 3), backward=round(float(signs[1]), 3)))
    return matches[0] if len(matches) == 1 else {}


def tap(p, h, x, y):
    """Deliver a single in-frame gesture to a bound, self-drawn private client."""
    import ctypes
    import win32api
    import win32gui as gui
    import win32process
    import roam
    import relay

    roam.private_desktop()
    relay.active(p, h)
    width, height = gui.GetClientRect(h)[2:]
    if not (0 <= x < width - 1 and 0 <= y < height):
        raise ValueError("Outside client")
    tid, owner = win32process.GetWindowThreadProcessId(h)
    user = ctypes.windll.user32
    me = win32api.GetCurrentThreadId()
    user.GetMessagePos()
    if owner != p.pid or not user.AttachThreadInput(me, tid, True):
        raise ValueError("Cannot focus client")
    try:
        user.SetActiveWindow(ctypes.c_void_p(h))
        gui.SetFocus(h)
        relay.active(p, h)
        if (gui.GetFocus() != h or not gui.IsWindowEnabled(h) or gui.ChildWindowFromPointEx(h, (x, y), 7) != h
                or gui.GetClientRect(h)[2:] != (width, height)):
            raise ValueError("Changed client")
        position = win32api.MAKELONG(x, y)
        gui.PostMessage(h, 512, 0, win32api.MAKELONG(x + 1, y))
        for msg, flags in ((512, 0), (513, 1), (512, 1), (514, 0)):
            gui.PostMessage(h, msg, flags, position)
    finally:
        user.AttachThreadInput(me, tid, False)


def has_help(frame):
    """Only infer a shortcut when the editor advertises both its key and intent."""
    import ensemble as e

    if not isinstance(frame, Image.Image) or not 320 <= frame.width <= 4096 or not 180 <= frame.height <= 4096:
        return False
    footer = frame.crop((0, frame.height * 94 // 100, frame.width, frame.height))
    return any(re.search(r"(?i)\?\s*(?:keyboard\s+)?(?:shortcuts?\b|hotkeys?\b|快捷键)", s)
               for s, _, _ in e.ocr(footer))


def _operation(label):
    text = label.strip(" •·*").casefold()
    if text in ("select all", "全选"):
        return "select"
    if re.fullmatch(r"invert(?: polarity| phase)?|phase invert|反相|反转极性", text):
        return "invert"
    if re.fullmatch(r"reverse(?: \(play backwards\))?|倒放|反向播放", text):
        return "reverse"
    if re.fullmatch(r"(?:export(?: audio)?|导出(?:音频)?)(?:\s*\(wav[ ,a-z0-9/]*\))?[.…]*", text):
        return "export"


def _bindings(rows):
    if not any(re.fullmatch(r"(?i)(?:keyboard )?shortcuts|hotkeys|快捷键", s) for s, _, _ in rows):
        raise ValueError("No visible shortcuts table")
    matches = {}
    for label, x, y in rows:
        op = _operation(label)
        if not op:
            continue
        # A second cell near either row makes a geometric association unsafe.
        peers = [(s, px, py) for s, px, py in rows if px > x and abs(py - y) <= 6]
        if len(peers) != 1:
            continue
        key, kx, ky = peers[0]
        if any(x < px < kx and abs(ky - py) <= 6 for _, px, py in rows):
            continue
        if not re.fullmatch(r"Ctrl\+A" if op == "select" else r"Ctrl\s*\+\s*Shift\s*\+\s*[A-Z]", key):
            continue
        combo = key.replace(" ", "").lower()
        if op in matches or combo in matches.values():
            raise ValueError("Ambiguous shortcut row")
        matches[op] = combo
    return matches


def _scroll(p, h, bounds):
    """Keep the wheel and its pointer events on the same owned overlay."""
    import ctypes
    import win32api
    import win32gui as gui
    import win32process
    import relay
    import roam

    roam.private_desktop()
    relay.active(p, h)
    x0, y0, x1, y1 = bounds
    x, y = (x0+x1)//2, (y0+y1)//2
    tid, owner = win32process.GetWindowThreadProcessId(h)
    user = ctypes.windll.user32
    me = win32api.GetCurrentThreadId()
    user.GetMessagePos()
    if owner != p.pid or not user.AttachThreadInput(me, tid, True):
        raise ValueError("Cannot focus shortcut list")
    try:
        user.SetActiveWindow(ctypes.c_void_p(h))
        gui.SetFocus(h)
        if (gui.GetFocus() != h or not gui.IsWindowEnabled(h) or gui.ChildWindowFromPointEx(h, (x, y), 7) != h
                or not (0 <= x0 < x < x1 <= gui.GetClientRect(h)[2] and 0 <= y0 < y < y1 <= gui.GetClientRect(h)[3])):
            raise ValueError("Unbound shortcut list")
        screen = win32api.MAKELONG(*gui.ClientToScreen(h, (x, y)))
        for _ in range(min(10, max(1, (y1-y0)//96))):
            if roam.pid(h) != p.pid or gui.GetFocus() != h or not gui.IsWindowEnabled(h):
                raise ValueError("Changed shortcut list")
            gui.PostMessage(h, 512, 0, win32api.MAKELONG(x+1, y))
            gui.PostMessage(h, 512, 0, win32api.MAKELONG(x, y))
            gui.PostMessage(h, 522, win32api.MAKELONG(0, -240), screen)
            time.sleep(.008)
    finally:
        user.AttachThreadInput(me, tid, False)


def _history(rows, info):
    headings = [y for s, _, y in rows if s.lower() in ("history", "undo history", "历史记录", "历史")]
    if len(headings) != 1:
        raise ValueError("Missing audio edit history")
    timestamps = r"00:00[.,]000\s*(?:→|->|[-–])\s*(\d+):(\d\d)[.,](\d{3})"
    expected = info["frames"] * 1000 / info["rate"]
    for text, x, y in rows:
        match = re.fullmatch(timestamps, text)
        if match and y < headings[0]:
            minutes, seconds, ms = map(int, match.groups())
            if abs((minutes*60 + seconds)*1000 + ms - expected) <= 1:
                break
    else:
        raise ValueError("Full audio selection not confirmed")
    return [op for s, _, y in sorted(rows, key=lambda row: row[2])
            if y > headings[0] and (op := _operation(s)) in ("invert", "reverse")]


def edit_wave(app, bridge, path, ops, event):
    """Discover editor-advertised shortcuts and verify each change before exporting."""
    import ensemble as e
    import relay
    import roam
    import win32gui as gui

    roam.private_desktop()
    name, p, h = app
    source = path.parent.parent / "inputs" / name
    info = proof.audio_info(path)
    if (not info or name != path.name or not path.is_absolute() or path.parent.name != "delivery"
            or path.resolve() != path or source.resolve() != source or path.stat().st_nlink != 1
            or relay.digest(source) != relay.digest(path) or not isinstance(ops, list) or not 1 <= len(ops) <= 4
            or any(op not in ("invert", "reverse") for op in ops)):
        raise ValueError("Unsupported or unbound audio edit")
    initial = relay.digest(source)

    def check():
        relay.active(p, h)
        if (e.target(p, h) != h or not gui.IsWindowEnabled(h)
                or name.casefold() not in gui.GetWindowText(h).casefold() or relay.digest(path) != initial):
            raise ValueError("Changed audio editor")

    def frame():
        check()
        return roam.render(p, h)

    def hotkey(combo, observed=None):
        check()
        e.keyboard(p, h, combo, observed=observed)
        event.setdefault("actions", []).append(combo)
        time.sleep(.17)

    for _ in range(12):
        base = frame()
        visible = preview(source, base)
        if visible.get("visible") == "source" and has_help(base):
            break
        time.sleep(.10)
    else:
        raise ValueError("Missing waveform or keyboard hint")

    hotkey("shift+?", "shortcuts")
    keys = {}
    pages = event["shortcut_pages"] = []
    seen = set()
    for _ in range(6):
        sheet = frame()
        panels = e.changed_panels(base, sheet)
        if not panels:
            raise ValueError("No shortcuts overlay")
        panel = panels[0]
        rows = e.ocr(sheet.crop(panel))
        found = _bindings(rows)
        signature = tuple(t for t, _, _ in rows)
        if signature in seen:
            break
        seen.add(signature)
        pages.append(dict(panel=panel, bindings=found))
        for op, combo in found.items():
            if keys.get(op, combo) != combo or any(v == combo and k != op for k, v in keys.items()):
                raise ValueError("Conflicting shortcuts")
            keys[op] = combo
        if (set(ops) | {"export", "select"}) <= keys.keys():
            break
        check()
        _scroll(p, h, panel)
        time.sleep(.28)
    hotkey("esc")
    if not (set(ops) | {"export", "select"}) <= keys.keys() or preview(source, frame()).get("visible") != "source":
        raise ValueError("Missing audio shortcuts or obscured waveform")

    hotkey(keys["select"])
    feedback = event["wave_feedback"] = []
    for i in range(len(ops)+1):
        if i:
            op = ops[i-1]
            hotkey(keys[op], op)
        current = frame()
        view = preview(source, current)
        expected = "reversed" if ops[:i].count("reverse") % 2 else "source"
        if view.get("visible") != expected:
            raise ValueError("Unexpected waveform direction")
        left = min(lane[0] for lane in view["lanes"])
        if left < 80:
            raise ValueError("No separate history pane")
        history = _history(e.ocr(current.crop((0, 0, left, current.height))), info)
        feedback.append(dict(history=history, waveform=view))
        if history != ops[:i]:
            raise ValueError("Unconfirmed audio history")
    hotkey(keys["export"], "export")
    e.export_wave(app, bridge, path, ops, event)
    if event.get("export_verified"):
        event["confirmed_audio"] = list(ops)
