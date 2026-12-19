"""Ground one audio track in the timeline and validate its full selection."""

import re

import proof


def single_track(rows, path):
    titles = [r for r in rows if r["kind"] == "Button" and r.get("enabled")
              and r["name"].casefold() == path.stem.casefold()]
    if (path.suffix.lower() != ".wav" or len(titles) != 1
            or sum(r["kind"] == "Button" and r["name"].lower() == "close track" for r in rows) != 1):
        return False
    names = [r for r in rows if r["kind"] == "Text" and r.get("enabled")]
    labels = [r for r in names if r["name"].casefold() == path.stem.casefold()]
    if len(labels) != 1 or not any(r["name"].lower() == "timeline" for r in names):
        return False
    x, y, w, h = titles[0]["box"]
    a, b, c, d = labels[0]["box"]
    if not (x <= a < a + c <= x + w and y <= b < b + d <= y + h):
        return False
    formats = [m.groups() for r in names if (m := re.fullmatch(
        r"(mono|stereo),\s*(\d+) Hz, \d+-bit(?: float)?", r["name"], re.I))]
    rates = [int(m[1]) for r in names if (m := re.fullmatch(r"Actual Rate: (\d+)", r["name"], re.I))]
    info = proof.audio_info(path)
    return bool(info and len(formats) == 1 and rates == [info["rate"]] and int(formats[0][1]) == info["rate"]
                and {"mono": 1, "stereo": 2}[formats[0][0].lower()] == info["channels"])


def _selected(rows, info):
    times = [m for r in rows if r["kind"] == "Text" and r.get("enabled") and (m := re.fullmatch(
        r"START\s+00:00:00\.000\s+LENGTH\s+(\d+):(\d\d):(\d\d)\.(\d{3})", r["name"]))]
    if len(times) != 1:
        return False
    h, m, s, ms = map(int, times[0].groups())
    return abs(((h * 60 + m) * 60 + s) * 1000 + ms - 1000 * info["frames"] / info["rate"]) <= 1


def _unique(rows, kind, pattern):
    hits = [r for r in rows if r["kind"] == kind and r.get("enabled")
            and re.fullmatch(pattern, r["name"], re.I)]
    if len(hits) != 1:
        raise ValueError("Missing or ambiguous track control: " + pattern)
    return hits[0]


def _fresh(folder):
    if (not folder.is_absolute() or folder.name != "Music" or folder.parent.name != "local"
            or not folder.is_dir() or folder.resolve() != folder or any(folder.iterdir())):
        raise ValueError("Unbound track export folder")


def _routes(rows, op):
    items = [r for r in rows if r["kind"] == "MenuItem" and r["enabled"]]
    direct = [r for r in items if r["name"].casefold() == op]
    if direct:
        return [r["name"] for r in direct], []
    specific = ("phase", "polarity", "相位", "极性") if op == "invert" else ("time", "时间")
    groups = specific + ("transform", "process", "utility", "utilities", "special", "变换", "工具", "特殊")
    return [], [r["name"] for g in groups for r in items if r["name"].casefold() == g and not r["invoke"]]


def edit_track(app, bridge, path, ops, event, folder):
    """Select the verified timeline, check each undo caption and compare the exported PCM."""
    import hashlib
    import time

    import ensemble
    import relay
    import roam

    roam.private_desktop()
    name, proc, root = app
    info = proof.audio_info(path)
    if (not info or name != path.name or info["bits"] != 16 or info["channels"] not in (1, 2)
            or not path.is_absolute() or path.parent.name != "delivery" or path.resolve() != path
            or path.stat().st_nlink != 1 or not re.fullmatch(r"[\w -]+\.wav", name, re.I)):
        raise ValueError("Unbound PCM track")
    proof.audio_ops(ops, info["channels"])
    if set(ops) - {"reverse", "invert"}:
        raise ValueError("Unsupported whole track operation")
    _fresh(folder)
    digest = hashlib.sha256(path.read_bytes()).digest()
    event.update(method="track", confirmed_audio=[], export_verified=False)
    actions = event.setdefault("actions", [])

    def snapshot(selected=True):
        relay.active(proc, root)
        view = bridge.call(root)
        rows = view["rows"]
        if not single_track(rows, path) or (selected and not _selected(rows, info)):
            raise ValueError("Changed audio track or selection")
        return view

    def invoke(view, label, verb="menu"):
        row = _unique(view["rows"], "Button" if verb == "press" else "MenuItem", label)
        relay.active(proc, root)
        bridge.call(root, f" {row['id']} {view['signature']} {verb}")
        actions.append(row["name"])
        time.sleep(.16)

    if ensemble.target(proc, root) != root:
        raise ValueError("Track editor no longer active")
    snapshot(False)
    ensemble.keyboard(proc, root, "ctrl+a")
    actions.append("ctrl+a")
    time.sleep(.12)
    view = snapshot()
    event["full_selection"] = True
    for op in ops:
        event["predicted_audio"] = op
        invoke(view, "Effects?|Process|效果|处理")
        view = snapshot()
        direct, groups = _routes(view["rows"], op)
        decision = dict(effect=op, direct=direct, groups=groups, inspected=[])
        event.setdefault("routes", []).append(decision)
        for group in groups[:3]:
            invoke(view, re.escape(group), "expand")
            view = snapshot()
            decision["inspected"].append(group)
            direct, _ = _routes(view["rows"], op)
            if direct:
                break
        if len(direct) != 1:
            raise ValueError("No unique effect on the current track")
        decision["matched"] = direct[0]
        invoke(view, re.escape(direct[0]))
        invoke(snapshot(), "Edit|编辑")
        view = snapshot()
        undo = _unique(view["rows"], "MenuItem", rf"Undo (?:Applied effect: )?{op}")
        decision["feedback"] = undo["name"]
        event["confirmed_audio"].append(op)

    invoke(view, "File|文件")
    invoke(snapshot(), r"Export Audio(?:…|\.{3})?")
    # A layout change can invalidate the signature before dispatch. Re-read
    # the destination once, but never retry a click which may have executed.
    for attempt in range(2):
        time.sleep(.56)
        view = snapshot()
        rows = view["rows"]
        _unique(rows, "Text", "Export Audio")
        field = _unique(rows, "Edit", "File name")
        if (field["text"] != path.stem or sum(r["kind"] == "Text" and r.get("enabled")
                and r["name"] == str(folder) for r in rows) != 1):
            raise ValueError("Unverified track export location")
        _fresh(folder)
        try:
            invoke(view, "Export", "press")
            break
        except RuntimeError as exc:
            if attempt or str(exc) != "Changed element":
                raise
            event["export_refreshed"] = True
    exported = folder / name
    for _ in range(40):
        if exported.is_file():
            break
        time.sleep(.05)
    if (folder.resolve() != folder or exported.resolve() != exported
            or not ensemble.completed_save(proof.audio_matches, path, exported, ops)):
        raise ValueError("Exported track samples differ")
    if (path.resolve() != path or path.stat().st_nlink != 1 or exported.resolve() != exported
            or exported.stat().st_nlink != 1 or hashlib.sha256(path.read_bytes()).digest() != digest):
        raise ValueError("Changed track input or export")
    exported.replace(path)
    event["export_verified"] = True
