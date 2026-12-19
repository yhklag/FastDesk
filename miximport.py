"""Discover an audio import menu, verify a newly exposed clip and check its rendered edits."""

import re
import struct
import tempfile
import time
import wave
from pathlib import Path

import proof


def _hits(rows, kind, pattern):
    return [r for r in rows if r["kind"] == kind and r["enabled"] and re.fullmatch(pattern, r["name"], re.I)]


def _unique(rows, kind, pattern):
    matches = _hits(rows, kind, pattern)
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous clip action")
    return matches[0]


def _inside(outer, inner):
    x, y, w, h = outer
    a, b, c, d = inner
    return x <= a < a + c <= x + w and y <= b < b + d <= y + h


def _lanes(rows):
    """Pair a track strip (editable name, mute, solo) with an adjacent time surface."""
    boxes = {tuple(r["box"]) for r in rows if r["kind"] in ("Custom", "Pane") and r["enabled"]}
    labels = [r for r in rows if r["kind"] == "Edit" and r["enabled"] and r["name"]]
    result = []
    for strip in boxes:
        x, y, w, height = strip
        if not 28 <= height <= 180:
            continue
        fields = [r for r in labels if _inside(strip, r["box"])]
        if len(fields) != 1:
            continue
        controls = {r["name"].lower() for r in rows if r["kind"] == "Button" and _inside(strip, r["box"])}
        if not (controls & {"mute", "m"} and controls & {"solo", "s"}):
            continue
        spans = [b for b in boxes if 0 <= b[0] - (x+w) <= 8 and b[1] <= y and b[1]+b[3] >= y+height
                 and b[2] > w and b[3] >= height]
        if len(spans) == 1:
            result.append((fields[0]["name"], strip, spans[0]))
    return result


def _clip(rows, name):
    found = [(box, pane) for title, box, pane in _lanes(rows) if title.casefold() == name.casefold()]
    if len(found) == 1:
        (_, y, _, height), (left, _, _, _) = found[0]
        # Probe the body near the origin, clear of the edge fade handle.
        return left + max(3, height // 5), y + round(height * .7)


def _details(rows, path, info):
    if not info or info["channels"] != 2 or info["bits"] != 16:
        return False
    title = re.escape(path.name)
    labels = [r["name"] for r in rows if r["kind"] == "Text" and r["enabled"]]
    matches = [m for s in labels if (m := re.fullmatch(
        rf"(?:[^/\\]+\s+/\s+)?{title}\s+WAV,\s+([\d.]+) kHz,\s+16-bit,\s+stereo\b.*?(\d+):(\d\d\.\d+)", s, re.I))]
    if len(matches) != 1:
        return False
    rate, minutes, secs = matches[0].groups()
    return (abs(float(rate) * 1000 - info["rate"]) <= 50 and
            abs(60 * int(minutes) + float(secs) - info["frames"] / info["rate"]) < .006)


def track(rows, path):
    return bool(_clip(rows, path.stem) and _details(rows, path, proof.audio_info(path)))


def _point(proc, h, row):
    import ensemble as engine
    import relay
    relay.active(proc, h)
    engine.point(proc, h, *engine.seek.center(h, row))
    time.sleep(.28)


def _popup(proc, root):
    import ensemble as engine
    import relay
    for _ in range(18):
        w = engine.target(proc, root)
        if w != root:
            relay.active(proc, w)
            return w
        time.sleep(.05)
    raise ValueError("No audio menu transition")


def reveal(p, h, rows, path, event, bridge):
    """Only scoped media-specific import commands, never Open Project or a recent item."""
    import ensemble as engine
    import roam
    roam.private_desktop()
    groups = _hits(rows, "MenuItem", r"file|文件|import|导入")
    if (not bridge or path.suffix.lower() != ".wav" or len(groups) != 1 or _clip(rows, path.stem)
            or not _lanes(rows) or engine.target(p, h) != h):
        return False
    _point(p, h, groups[0])
    menu = _popup(p, h)
    entries = bridge.call(menu)["rows"]
    cmd = _unique(entries, "MenuItem", r"(?:(?:Import|Add|Load|Open) (?:audio|sound|wave)(?: files?)?(?: or MIDI)?|"
                  r"(?:导入|打开|添加)(?:声音|音频)(?:文件)?)(?:\.{3}|…)?")
    if engine.target(p, h) != menu:
        raise ValueError("Stale audio import menu")
    _point(p, menu, cmd)
    event.update(method="audio menu", label=cmd["name"], initial_tracks=len(_lanes(rows)))
    return True


def bound(p, h, rows, path, event, bridge):
    """Recover from a tempo prompt and inspect the imported clip before declaring a binding."""
    import win32api
    import win32gui as gui
    import ensemble as engine
    import relay
    import roam

    if event.get("method") != "audio menu" or not event.get("path_verified"):
        return False
    roam.private_desktop()
    relay.active(p, h)
    if re.fullmatch(r"(?:clip|audio|sample) tempo", gui.GetWindowText(h), re.I):
        leave = _unique(rows, "Button", r"Leave(?: as is)?|Keep original")
        if event.get("keep_tempo") or not re.search(r"own speed|original tempo", leave.get("help", ""), re.I):
            return False
        _point(p, h, leave)
        event["keep_tempo"] = True
        return False
    lanes = _lanes(rows)
    if not lanes or engine.target(p, h) != h:
        return False
    hit = _clip(rows, path.stem)
    if not hit:
        panes = {pane for _, _, pane in lanes}
        if len(panes) != 1 or event.get("scrolled", 0) >= 2:
            return False
        x, y, w, height = panes.pop()
        # Wheel coordinates use screen space. Scroll the track surface, not a device or mixer.
        pos = win32api.MAKELONG(x + w // 3, y + height // 2)
        for _ in range(4):
            if engine.target(p, h) != h:
                raise ValueError("Changed audio viewport")
            gui.PostMessage(h, 522, win32api.MAKELONG(0, -120), pos)
            time.sleep(.06)
        event["scrolled"] = event.get("scrolled", 0) + 1
        return False
    if event.get("inspected"):
        return track(rows, path)
    event["inspected"] = True
    x, y = gui.ScreenToClient(h, hit)
    if not 0 <= x < gui.GetClientRect(h)[2] or not 0 <= y < gui.GetClientRect(h)[3]:
        raise ValueError("Outside clip surface")
    for msg, flags in ((512, 0), (516, 2), (517, 0)):
        relay.active(p, h)
        gui.PostMessage(h, msg, flags, win32api.MAKELONG(x, y))
        time.sleep(.04)
    time.sleep(.26)
    menu = _popup(p, h)
    item = _unique(bridge.call(menu)["rows"], "MenuItem", r"(?:Edit (?:audio|sample)|Audio editor)(?:\.{3}|…)?")
    if engine.target(p, h) != menu:
        raise ValueError("Changed audio clip menu")
    _point(p, menu, item)
    return engine.target(p, h) == h and track(bridge.call(h)['rows'], path)


def _float_pcm(blob, info):
    """Read a float32 WAV only if every sample already lies on the original PCM16 grid."""
    import numpy as np

    if (len(blob) < 44 or blob[:4] != b"RIFF" or blob[8:12] != b"WAVE"
            or struct.unpack_from("<I", blob, 4)[0] + 8 != len(blob)):
        raise ValueError("Incomplete clip file")
    chunks = {}
    offset = 12
    while offset + 8 <= len(blob):
        tag, size = struct.unpack_from("<4sI", blob, offset)
        offset += 8
        if offset + size > len(blob) or tag in chunks:
            raise ValueError("Ambiguous clip file")
        chunks[tag] = memoryview(blob)[offset:offset+size]
        offset += size + size % 2
    rate = info["rate"]
    if (offset != len(blob) or chunks.get(b"fmt ") != struct.pack("<HHIIHH", 3, 2, rate, 8 * rate, 8, 32)
            or len(chunks.get(b"data", b"")) != 8 * info["frames"]):
        raise ValueError("Unexpected clip format or length")
    values = np.frombuffer(chunks[b"data"], dtype="<f4") * 32768
    if (not np.isfinite(values).all() or np.any(values != np.rint(values))
            or np.any(values < -32768) or np.any(values > 32767)):
        raise ValueError("Clip samples off PCM grid")
    return values.astype("<i2").tobytes()


def _files(folder):
    if folder.resolve() != folder or folder.is_symlink() or folder.is_junction():
        raise ValueError("Unbound clip directory")
    if not folder.exists():
        return set()
    files = set()
    for i, f in enumerate(folder.rglob("*")):
        if (i > 1000 or f.is_symlink() or f.is_junction() or f.resolve() != f
                or (f.is_file() and f.stat().st_nlink != 1)):
            raise ValueError("Unexpected clip directory contents")
        if f.is_file() and f.suffix.lower() == ".wav":
            files.add(f)
    return files


def _renders(folder):
    return {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in _files(folder)}


def _proposal(rows, remaining):
    """Resolve exactly one enabled operation, or the control advertising the missing capability."""
    patterns = {"swap": r"swap (?:stereo )?channels", "invert": r"invert(?: polarity| phase)?",
                "reverse": r"reverse(?: (?:the )?whole clip)?"}
    for op in remaining:
        if op not in patterns:
            raise ValueError("Unsupported audio operation")
        buttons = _hits(rows, "Button", patterns[op])
        if len(buttons) == 1:
            return "direct", op, buttons[0]
        indirect = [r for r in rows if r["kind"] == "Button" and r["enabled"]
                    and re.fullmatch(r"process|effects?|audio tools|clip", r["name"], re.I)
                    and re.search(r"\b" + patterns[op] + r"\b", r.get("help", ""), re.I)]
        if len(indirect) == 1:
            return "group", op, indirect[0]
    fit = [r for r in rows if r["kind"] == "Button" and r["enabled"]
           and re.search(r"whole clip.*double.click selects .*all", r.get("help", ""), re.I)]
    if len(fit) == 1 and any(r["kind"] == "Button" and not r["enabled"]
                             and any(re.fullmatch(patterns[op], r["name"], re.I) for op in remaining)
                             for r in rows):
        return "select", None, fit[0]
    raise ValueError("No verified audio clip command")


def _surface(rows, tool):
    boxes = {tuple(r["box"]) for r in rows if r["kind"] in ("Custom", "Pane") and _inside(r["box"], tool["box"])}
    if not boxes:
        raise ValueError("No waveform panel")
    x, y, w, h = min(boxes, key=lambda b: b[2] * b[3])
    bottom = max(r["box"][1]+r["box"][3] for r in rows if r["kind"] == "Button"
                 and _inside((x, y, w, h), r["box"]))
    if w < 200 or bottom-y > h/2 or y+h-bottom < 100:
        raise ValueError("Ambiguous waveform surface")
    return x + w // 2, (bottom + y + h) // 2


def edit(app, bridge, path, ops, event, folder):
    """Only promote native clip renders that match each cumulative predicted effect exactly."""
    import ensemble as engine
    import relay
    import roam
    import win32gui as gui

    roam.private_desktop()
    name, proc, root = app
    info = proof.audio_info(path)
    folder = Path(folder)
    if (path.parent.name != "delivery" or name != path.name or path.suffix.lower() != ".wav"
            or path.resolve() != path or path.stat().st_nlink != 1 or not info or not ops
            or info["channels"] != 2 or info["bits"] != 16 or not 1 <= info["frames"] <= 2_000_000
            or folder.name != "Music" or folder.parent.name != "local" or not folder.is_absolute()):
        raise ValueError("Unbound clip source")
    proof.audio_ops(ops, 2)
    digest = relay.digest(path)

    def current():
        relay.active(proc, root)
        if (engine.target(proc, root) != root or path.resolve() != path or path.stat().st_nlink != 1
                or relay.digest(path) != digest):
            raise ValueError("Lost clip binding")
        return bridge.call(root)["rows"]

    files = _renders(folder)
    if files or not track(current(), path):
        raise ValueError("Changed or nonempty clip workspace")
    event.update(method="clip render", export_verified=False, confirmed_audio=[])
    actions = event.setdefault("actions", [])
    remaining = list(ops)
    selected = retried = False
    expected_name = path.name
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as scratch:
        staged = Path(scratch) / path.name
        while remaining:
            rows = current()
            if not _clip(rows, path.stem) or not any(r["kind"] == "Text" and expected_name in r["name"] for r in rows):
                raise ValueError("Changed clip title")
            kind, op, control = _proposal(rows, remaining)
            if kind == "select":
                if selected:
                    raise ValueError("No selection feedback")
                x, y = gui.ScreenToClient(root, _surface(rows, control))
                engine.point(proc, root, x, y)
                time.sleep(.03)
                if engine.target(proc, root) != root:
                    raise ValueError("Lost clip surface")
                engine.point(proc, root, x, y)
                actions.append("select whole clip by help")
                time.sleep(.18)
                selected = True
                continue
            prediction = event["predicted_audio"] = event["confirmed_audio"] + [op]
            _point(proc, root, control)
            actions.append(control["name"])
            if kind == "group":
                menu = _popup(proc, root)
                command = {"swap": "Swap channels", "invert": "Invert polarity", "reverse": "Reverse"}[op]
                item = _unique(bridge.call(menu)["rows"], "MenuItem", command + r"(?: \(whole clip\))?")
                if engine.target(proc, root) != menu:
                    raise ValueError("Changed clip menu")
                _point(proc, menu, item)
                actions.append(item["name"])
            for _ in range(35):
                time.sleep(.08)
                latest = _renders(folder)
                created = {f for f in latest if files.get(f) != latest[f]}
                if len(created) != 1 or engine.target(proc, root) != root:
                    continue
                output = next(iter(created))
                if any(r["kind"] == "Text" and output.name in r["name"] for r in current()):
                    break
            else:
                event["changed_renders"] = len(created)
                if kind == "direct" and not retried and latest == files:
                    fresh = current()
                    if (any(r["kind"] == "Text" and expected_name in r["name"] for r in fresh)
                            and _proposal(fresh, remaining)[:2] == (kind, op) and _renders(folder) == files):
                        retried = True
                        actions.append("retry unchanged clip after readback")
                        continue
                raise ValueError("No unique native clip render")
            if output.stat().st_size > 20 << 20 or not engine.savesurface._writer_closed(output):
                raise ValueError("Incomplete clip render")
            raw = _float_pcm(output.read_bytes(), info)
            with wave.open(str(staged), "wb") as w:
                w.setparams((2, 2, info["rate"], 0, "NONE", ""))
                w.writeframes(raw)
            if not proof.audio_matches(path, staged, prediction):
                raise ValueError("Unverified rendered clip samples")
            if _renders(folder) != latest:
                raise ValueError("Unstable clip render")
            files = latest
            retried = False
            expected_name = output.name
            event["confirmed_audio"] = prediction
            remaining.remove(op)
            selected = False
        current()
        if not proof.audio_matches(path, staged, ops):
            raise ValueError("Unexpected composite audio edit")
        staged.replace(path)
        event.update(export_verified=True, clip_frames=info["frames"], rendered_bits=32)
