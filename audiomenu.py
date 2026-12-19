"""Explore accessible audio menus and require a fresh undo receipt for each edit."""

import re

import soundaction


_EFFECTS = r"effects?|process|audio effects?|效果|处理|音频效果"
_FILE = r"file|文件"
_EDIT = r"edit|编辑"
_SAVE = r"save|保存"
_CLOCK = r"(\d+):([0-5]\d)[.,](\d\d\d)"
_GROUPS = {"utility", "utilities", "transform", "special", "tools", "other", "转换", "工具", "特殊", "其他"}
_TOPICS = {
    "reverse": {"time", "time and pitch", "time effects", "时间", "时间和音高"},
    "invert": {"polarity", "phase", "amplitude", "相位", "极性", "振幅"},
    "swap": {"channel", "channels", "stereo", "channel operations", "声道", "立体声"},
}


def propose(state, ops, history):
    """Offer a bounded menu search only on a newly bound waveform document."""
    if history or not state.get("loaded_document") or state.get("view") != "editor" or not ops:
        return False
    if not all(op in _TOPICS or (len(ops) == 1 and op in ("invert:1", "invert:2")) for op in ops):
        return False
    labels = [v[9:].split(" @")[0] for v in state.get("items", {}).values() if v.startswith("MenuItem ")]
    text = {s.casefold() for s in state.get("text", [])}
    return ({"start", "end", "duration"} <= text
            and any(re.search(r"\d+\s*hz", s) for s in text)
            and any(re.fullmatch(_EFFECTS, s, re.I) for s in labels)
            and any(re.fullmatch(_FILE, s, re.I) for s in labels))


def _millis(m):
    minutes, seconds, ms = map(int, m.groups())
    return (minutes * 60 + seconds) * 1000 + ms


def _document(rows, name, info, selected):
    """Require one open document, exact sample rate, channel layout and full duration."""
    files = [r["name"].strip(" *").casefold() for r in rows if r["kind"] in ("ListItem", "TabItem")
             and r["enabled"] and r["name"].strip(" *").casefold().endswith(".wav")]
    if files != [name.casefold()]:
        return False
    text = [r["name"].strip().casefold() for r in rows if r["kind"] == "Text" and r["enabled"]]
    descriptions = [s for s in text if re.search(r"\d+\s*hz", s)]
    if len(descriptions) != 1:
        return False
    description = descriptions[0]
    rates = re.findall(r"\b(\d+)\s*hz", description)
    channels = re.findall(r"\b(?:stereo|mono)\b", description)
    times = list(re.finditer(_CLOCK, description))
    duration = info["frames"] * 1000 / info["rate"]
    if (rates != [str(info["rate"])] or channels != [{1: "mono", 2: "stereo"}.get(info["channels"])]
            or len(times) != 1 or abs(_millis(times[0]) - duration) > 1):
        return False
    if not selected:
        return True
    # Bind each value by its visible caption and position, not by enumeration order.
    edits = [(r["box"], _millis(m)) for r in rows if r["kind"] == "Edit" and r["enabled"]
             and (m := re.fullmatch(_CLOCK, r.get("text") or ""))]
    for label, expected in (("start", 0), ("end", duration), ("duration", duration)):
        hits = [r["box"] for r in rows if r["kind"] == "Text" and r["enabled"]
                and r["name"].casefold() == label]
        if len(hits) != 1:
            return False
        x, y, w, h = hits[0]
        values = [ms for (a, b, c, d), ms in edits if a <= x + w / 2 <= a + c and y < b <= y + h + d]
        if len(values) != 1 or abs(values[0] - expected) > (0 if label == "start" else 1):
            return False
    return True


def _undo(rows):
    receipts = {m[1] for r in rows if r["kind"] in ("Button", "MenuItem") and r["enabled"]
                and (m := re.fullmatch(r"(?:undo\s+|撤销\s*)(.+)", r["name"], re.I))}
    if len(receipts) > 1:
        raise ValueError("Conflicting undo evidence")
    if receipts:
        return soundaction.operation("edit > " + receipts.pop())


def _route(rows, op, tried, preferred=None):
    menus = [r for r in rows if r["kind"] == "MenuItem" and r["enabled"]]
    leaves = [r for r in menus if soundaction.operation("effects > " + r["name"]) == op]
    if len(leaves) == 1:
        return leaves[0], True
    if not leaves:
        # Explore only live grouping controls. A successful group in this
        # document is a hint, never evidence that the next effect is present.
        hints = _GROUPS | _TOPICS[op] if tried else set()
        groups = [r for r in menus if r["name"] not in tried
                  and (r["name"].casefold() in hints or re.fullmatch(_EFFECTS, r["name"], re.I))]
        if groups:
            return min(groups, key=lambda r: r["name"] != preferred), False
    raise ValueError("Missing or ambiguous effect menu command")


def _unique(rows, pattern, kind="MenuItem"):
    choices = [r for r in rows if r["enabled"] and r["kind"] == kind
               and re.fullmatch(pattern, r["name"], re.I)]
    if len(choices) != 1:
        raise ValueError("Missing or ambiguous audio command")
    return choices[0]


def edit(app, bridge, path, ops, event):
    """Choose controls from real observations, then compare every saved PCM sample."""
    import time

    import ensemble
    import proof
    import relay
    import roam
    import win32gui as gui

    roam.private_desktop()
    name, proc, root = app
    source = path.parent.parent / "inputs" / name
    info = proof.audio_info(path)
    if (not info or not path.is_absolute() or path.name != name or path.parent.name != "delivery"
            or path.resolve() != path or source.resolve() != source or path.stat().st_nlink != 1
            or source.samefile(path) or info["channels"] not in (1, 2)):
        raise ValueError("Unbound audio menu document")
    proof.audio_ops(ops, info["channels"])
    if any(op not in _TOPICS for op in ops):
        raise ValueError("Unsupported whole-signal effect")
    digest = relay.digest(source)
    actions = event.setdefault("actions", [])
    event.update(method="menu", confirmed_audio=[], save_verified=False, routes=[])

    def snapshot(selected=True):
        relay.active(proc, root)
        title = gui.GetWindowText(root)
        if (ensemble.target(proc, root) != root or not re.search(r"(?i)(?<![\w.])" + re.escape(name)
                + r"(?![\w.])", title) or path.resolve() != path or path.stat().st_nlink != 1
                or relay.digest(path) != digest):
            raise ValueError("Changed audio binding")
        rows = bridge.call(root)["rows"]
        if not _document(rows, name, info, selected):
            raise ValueError("Unconfirmed file or audio selection")
        return rows

    def click(row):
        current = _unique(snapshot(), re.escape(row["name"]), row["kind"])
        if current["box"] != row["box"] or ensemble.target(proc, root) != root:
            raise ValueError("Stale audio command")
        ensemble.point(proc, root, *ensemble.seek.center(root, current))
        actions.append(current["name"])
        time.sleep(.14)

    snapshot(False)
    ensemble.keyboard(proc, root, "ctrl+a")
    actions.append("ctrl+a")
    time.sleep(.12)
    view = snapshot()
    event["full_selection"] = True
    preferred = None
    for op in ops:
        previous = _undo(view)
        if previous == op:
            raise ValueError("Cannot distinguish repeated audio effects")
        event["predicted_audio"] = op
        decision = dict(effect=op, inspected=[])
        event["routes"].append(decision)
        for _ in range(5):
            row, leaf = _route(view, op, decision["inspected"], preferred)
            click(row)
            if leaf:
                decision["matched"] = row["name"]
                break
            decision["inspected"].append(row["name"])
            view = snapshot()
        else:
            raise ValueError("Audio menu search budget exhausted")
        view = snapshot()
        if _undo(view) != op:
            # The undo stack may only be visible in the Edit menu.
            click(_unique(view, _EDIT))
            if _undo(snapshot()) != op:
                raise ValueError("Unconfirmed audio content transformation")
            ensemble.keyboard(proc, root, "esc")
            actions.append("esc")
            time.sleep(.10)
            view = snapshot()
        decision["feedback"] = op
        event["confirmed_audio"].append(op)
        if decision["inspected"]:
            preferred = decision["inspected"][-1]

    click(_unique(view, _FILE))
    click(_unique(snapshot(), _SAVE))
    if (path.resolve() != path or source.resolve() != source or relay.digest(source) != digest
            or not ensemble.completed_save(proof.audio_matches, source, path, ops)):
        raise ValueError("Unexpected saved audio samples")
    event["save_verified"] = True
