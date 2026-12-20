"""Locate the document behind an owned floating panel and follow live image menus."""

import re
import time

import win32gui as gui

import proof
import relay
import roam
import savesurface
import soundpopup
import studio


_EFFECTS = {
    "cw": r"rotate (?:image )?(?:by )?\+?90°(?: cw| clockwise)?|rotate right 90(?:°| degrees)|向右旋转\s*90°?|右へ90度回転|girar 90° horário",
    "ccw": r"rotate (?:image )?(?:by )?(?:-90°|90° (?:ccw|counterclockwise))|rotate left 90(?:°| degrees)|向左旋转\s*90°?|左へ90度回転|girar 90° anti-horário",
    "half": r"rotate (?:image )?(?:by )?180(?:°| degrees)|旋转\s*180°?|180度回転|girar 180°",
    "flip": r"(?:flip|mirror) vertical(?:ly)?|上下翻转|垂直翻转|上下反転|espelhar vertical",
    "mirror": r"(?:flip|mirror) horizontal(?:ly)?|左右翻转|水平翻转|左右反転|espelhar horizontal",
}
_SAVE = r"save (?:image|picture)(?: \(as\)| as)?(?:\.{3}|…)?|保存图像"
_AS = r"(?:save(?: image)? as|另存为|別形式で保存|名前を付けて保存)(?:\.{3}|…)?"
_INFO = r"(?i)\bEXIF|文件信息|ファイル情報|file info(?:rmation)?"


def panel_label(label):
    """Only this bounded command grammar can admit a slash in an editing label."""
    return bool(re.fullmatch(
        r"(?i)(?:transform|image|edit|图像|编辑|变换) > "
        r"(?:(?:flip|mirror|rotate)\s*(?:/|and|&)\s*(?:flip|mirror|rotate)|翻转/旋转|旋转/翻转)(?:\.{3}|…)?", label))


def _panel_entry(labels):
    entries = [s for s in labels if panel_label(s) and relay.permitted(s)]
    saves = [s for s in labels if relay.persist(s) and re.fullmatch(r"(?i)file > save|文件 > 保存", s)]
    if len(entries) == len(saves) == 1:
        return entries[0], saves[0]


def _panel_options(rows):
    """Read enabled presets. Numeric angles are predictions; the rendered canvas decides."""
    choices = {}
    for row in rows:
        if not row.get("enabled") or row["kind"] != "RadioButton":
            continue
        text = row["name"].strip()
        angle = re.fullmatch(r"(?i)(90|180|270)\s*(?:degrees?|°|度)", text)
        if angle:
            op = {"90": "cw", "180": "half", "270": "ccw"}[angle[1]]
        else:
            op = next((k for k, pattern in _EFFECTS.items() if re.fullmatch(pattern, text, re.I)), None)
        if op:
            choices.setdefault(op, []).append(row)
    return {op: hits[0] for op, hits in choices.items() if len(hits) == 1}


def _panel_move(proc, root, bridge, ops, observed, event):
    import ensemble as e

    for _ in range(30):
        time.sleep(.04)
        windows = e.present(proc)
        if len(windows) == 1 and root not in windows:
            break
    else:
        raise ValueError("Missing image transform dialog")
    dialog = windows[0]

    def view():
        relay.active(proc, dialog)
        if (gui.GetWindow(dialog, 4) != root or gui.IsWindowEnabled(root) or not gui.IsWindowEnabled(dialog)
                or gui.GetClassName(dialog) != "#32770" or e.present(proc) != [dialog]):
            raise ValueError("Unexpected transform popup")
        return bridge.call(dialog)["rows"]

    def click(row):
        child = row.get("hwnd")
        if (not child or not gui.IsChild(dialog, child) or roam.pid(child) != proc.pid
                or not gui.IsWindowEnabled(child) or gui.GetClassName(child) != "Button"
                or gui.GetWindowText(child).replace("&", "").strip() != row["name"].strip()):
            raise ValueError("Stale image preset")
        gui.PostMessage(child, 245, 0, 0)
        event["actions"].append(row["name"].strip())

    options = _panel_options(view())
    step = _orientation({key: row["name"] for key, row in options.items()}, ops, observed)
    if not step:
        raise ValueError("No observed transform preset")
    key = step["expect"]
    choice = options[key]
    event.setdefault("forecasts", []).append(dict(before=list(observed), expected=step["probe"], confirmed=False))
    click(choice)
    time.sleep(.1)
    rows = view()
    active = _panel_options(rows).get(key, {})
    buttons = [r for r in rows if r["kind"] == "Button" and r["enabled"] and r["name"].lower() in ("ok", "确定")]
    if active.get("hwnd") != choice["hwnd"] or not active.get("selected") or len(buttons) != 1:
        raise ValueError("Unconfirmed image preset")
    click(buttons[0])
    for _ in range(30):
        time.sleep(.04)
        if gui.IsWindowEnabled(root) and e.present(proc) == [root]:
            return step["probe"], step["final"]
    raise ValueError("Unexpected popup after transform")


def _expand_document(proc, root, name):
    """A rotation can clip the image inside a child document. Expand only its own MDI frame."""
    children = [(w, kind) for w, kind, _, _ in roam.children(root) if gui.IsWindowVisible(w)]
    clients = [w for w, kind in children if kind.casefold() == "mdiclient"]
    if len(clients) == 1 and roam.pid(clients[0]) == proc.pid:
        docs = [w for w, _ in children if gui.GetParent(w) == clients[0]]
        if (len(docs) == 1 and gui.GetWindowText(docs[0]).casefold() == name.casefold()
                and roam.pid(docs[0]) == proc.pid and not gui.GetWindowLong(docs[0], -16) & 0x1000000):
            gui.PostMessage(clients[0], 0x0225, docs[0], 0)  # WM_MDIMAXIMIZE
            time.sleep(.12)


def _native_step(labels, ops, observed):
    """Match unambiguous enabled image edits and ask the orientation planner for a single move."""
    import ensemble as e

    commands = {}
    for label in labels:
        parts = label.split(" > ")
        if relay.persist(label) and re.fullmatch(_AS, parts[-1], re.I):
            commands.setdefault("save", []).append(label)
        elif (relay.permitted(label) and 2 <= len(parts) <= 3
              and all(re.fullmatch(r"(?i)image|edit|transform|rotate|flip|图像|编辑|变换|旋转|翻转", s)
                      for s in parts[:-1])):
            for op, pattern in _EFFECTS.items():
                if re.fullmatch(pattern, parts[-1], re.I) or e.canvas_control(parts[-1]) == op:
                    commands.setdefault(op, []).append(label)
                    break
    unique = {op: rows[0] for op, rows in commands.items() if len(rows) == 1}
    if "save" not in unique:
        return
    save = unique.pop("save")
    step = _orientation(unique, ops, observed)
    if step:
        return unique[step["expect"]], step["probe"], step["final"], save


def _orientation(unique, ops, observed):
    import ensemble as e

    # Normalise synonyms only for the planner. Dispatch always uses the live, full label.
    names = dict(cw="rotate right", ccw="rotate left", half="rotate 180", mirror="flip horizontal", flip="flip vertical")
    state = dict(view="editor", items={op: "command " + label for op, label in unique.items()},
                 capability=dict(visible="partial" if observed else "source", observed=observed,
                                 controls={op: names[op] for op in unique}))
    step = e.visual_step(state, ops, [])
    return step if step and step.get('probe') and step.get('expect') in unique else None


def _native_edit(app, bridge, source, path, ops, event, digest):
    import ensemble as e

    name, proc, root = app

    def bound():
        relay.active(proc, root)
        if (e.present(proc) != [root] or not gui.IsWindowEnabled(root)
                or not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", gui.GetWindowText(root), re.I)
                or source.samefile(path) or any(f.resolve() != f or f.stat().st_nlink != 1
                                               or relay.digest(f) != digest for f in (source, path))):
            raise ValueError("Changed native canvas binding")

    def dispatch(label):
        bound()
        keys = [key for text, key, enabled in relay.menu_paths(proc, root) if text == label and enabled]
        if len(keys) != 1 or keys[0] is None:
            raise ValueError("Ambiguous native image command")
        relay.dispatch(proc, root, (label, keys[0]), bridge)
        event["actions"].append(label)

    def preview(steps, mdi=False):
        for attempt in range(6):
            bound()
            if e.picture_bound(source, roam.render(proc, root), steps):
                return
            if mdi and attempt == 0:
                _expand_document(proc, root, name)
            time.sleep(.08)
        raise ValueError("Unverified native canvas effect")

    observed = []
    for _ in range(7):  # at most eight distinct orientations
        labels = [s for s, key, enabled in relay.menu_paths(proc, root) if enabled and key is not None]
        step = _native_step(labels, ops, observed)
        panel = _panel_entry(labels) if not step and "gray" not in ops else None
        if not step and not panel:
            if not observed:
                return False
            raise ValueError("Lost native transform route")
        if not observed:
            preview([], panel)
            event.update(method="canvas_panel" if panel else "canvas_menu", preview_ops=[])
        if panel:
            label, save = panel
            dispatch(label)
            predicted, final = _panel_move(proc, root, bridge, ops, observed, event)
        else:
            label, predicted, final, save = step
            forecast = dict(before=list(observed), expected=list(predicted), confirmed=False)
            event.setdefault("forecasts", []).append(forecast)
            dispatch(label)
        time.sleep(.07)
        preview(predicted, panel)
        event["forecasts"][-1]["confirmed"] = True
        event["preview_ops"] = observed = predicted
        if final:
            event["preview_verified"] = True
            if panel:
                dispatch(save)
                if (not e.completed_save(proof.image_matches, source, path, ops)
                        or relay.digest(source) != digest or e.present(proc) != [root]):
                    raise ValueError("Unconfirmed image preset save")
                event.update(written=True, save_verified=True, saved_digest=relay.digest(path))
            else:
                savesurface.export(app, bridge, path, ops, event, lambda: dispatch(save))
            event["pixels_verified"] = True
            return True
    raise ValueError("Unresolved native canvas orientation")


_IMAGE = r"image|imagem|imagen|图像|画像"
_EXPORT = r"(?:export|exportar|导出)(?:\.{3}|…)?"


def _unique(rows, kind, pattern):
    hits = [r for r in rows if r["kind"] == kind and r.get("enabled")
            and re.fullmatch(pattern, r["name"].strip(), re.I)]
    if len(hits) == 1:
        return hits[0]


def _has_export(items):
    rows = [dict(kind=m[1], name=m[2], enabled=True) for s in items
            if (m := re.fullmatch(r"(MenuItem|Button) (.+) @\d+,\d+", s))]
    return bool(_unique(rows, "MenuItem", _IMAGE) and _unique(rows, "Button", _EXPORT))


def _inline_step(rows, before, ops, observed):
    """Resolve unique operations exposed by expanding the image menu in place."""
    controls = {}
    for op, pattern in _EFFECTS.items():
        matches = [r for r in rows if r["kind"] == "MenuItem" and r.get("enabled")
                   and r["name"] not in before and re.fullmatch(pattern, r["name"].strip(), re.I)]
        if len(matches) == 1:
            controls[op] = matches[0]
    step = _orientation({op: r["name"] for op, r in controls.items()}, ops, observed)
    if not step:
        raise ValueError("No verified inline image command")
    return controls[step["expect"]], step["probe"], step["final"]


def _export_choice(rows, size):
    """An enabled PNG choice, exact canvas size and an explicit local export."""
    png = _unique(rows, "CheckBox", "PNG")
    button = _unique(rows, "Button", _EXPORT)
    shape = [r["name"] for r in rows if r["kind"] == "Text"
             and re.fullmatch(r"\d+\s*[×x]\s*\d+\s*px", r["name"])]
    if (not png or png.get("toggleState") != "On" or not button or len(shape) != 1
            or tuple(map(int, re.findall(r"\d+", shape[0]))) != size
            or not _unique(rows, "Button", r"cancel|cancelar|取消")
            or any(r["kind"] == "CheckBox" and r.get("toggleState") == "On"
                   and re.fullmatch(r"(?i)jpe?g|bmp|gif|webp|tiff?|psd|tga|heic|avif", r["name"])
                   for r in rows)):
        raise ValueError("Unconfirmed PNG export settings")
    return button


def _inline_edit(app, bridge, source, path, ops, event, digest):
    import ensemble as e

    name, proc, root = app

    def bound(w):
        relay.active(proc, w)
        title = gui.GetWindowText(root)
        if (e.target(proc, root) != w or not gui.IsWindowEnabled(w)
                or (w != root and (gui.GetWindow(w, 4) != root or gui.IsWindowEnabled(root)))
                or not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", title, re.I)
                or (re.search(r"[\\/]", title) and not e.bound_copy(title, path))
                or source.samefile(path) or any(f.resolve() != f or f.stat().st_nlink != 1
                                               or relay.digest(f) != digest for f in (source, path))):
            raise ValueError("Changed image export binding")

    def tap(w, row):
        if not row:
            raise ValueError("Missing image export control")
        bound(w)
        e.point(proc, w, *e.seek.center(w, row))
        event["actions"].append(row["name"])
        time.sleep(.12)

    def popup(previous):
        for _ in range(42):
            time.sleep(.06)
            wins = e.present(proc)
            if len(wins) == 1 and wins[0] not in (root, previous):
                bound(wins[0])
                return wins[0]
        raise ValueError("Missing image export dialog")

    observed = []
    for _ in range(7):
        rows = bridge.call(root)["rows"]
        menu = _unique(rows, "MenuItem", _IMAGE)
        if not menu or not _unique(rows, "Button", _EXPORT):
            if not observed:
                return False
            raise ValueError("Lost image menu")
        bound(root)
        if not observed:
            if not e.picture_bound(source, roam.render(proc, root)):
                raise ValueError("Unconfirmed image preview")
            event.update(method="inline_export", preview_ops=[])
        tap(root, menu)
        before = {r["name"] for r in rows if r["kind"] == "MenuItem"}
        row, predicted, final = _inline_step(bridge.call(root)["rows"], before, ops, observed)
        forecast = dict(before=observed, expected=predicted, confirmed=False)
        event.setdefault("forecasts", []).append(forecast)
        tap(root, row)
        for _ in range(6):
            bound(root)
            if e.picture_bound(source, roam.render(proc, root), predicted):
                break
            time.sleep(.07)
        else:
            raise ValueError("Changed canvas does not match predicted transform")
        forecast["confirmed"] = True
        event["preview_ops"] = observed = predicted
        if final:
            break
    else:
        raise ValueError("Unresolved inline image orientation")
    event["preview_verified"] = True
    tap(root, _unique(bridge.call(root)["rows"], "Button", _EXPORT))
    modal = popup(root)
    if gui.GetClassName(modal) != "#32770":
        if not re.fullmatch(_EXPORT, gui.GetWindowText(modal), re.I):
            raise ValueError("Unknown image export dialog")
        with e.Image.open(source) as original:
            size = original.size
        if sum(op in ("cw", "ccw") for op in ops) % 2:
            size = size[::-1]
        rows = bridge.call(modal)["rows"]
        if not e.picture_bound(source, roam.render(proc, modal), ops):
            raise ValueError("Unexpected export preview")
        tap(modal, _export_choice(rows, size))
        event["export_preview"] = True
        modal = popup(modal)
    savesurface.export(app, bridge, path, ops, event, None, picker=modal)
    event["pixels_verified"] = True
    return True


_PREVIEW = re.compile(r"(?i)\b(?:canvas|image)\b.*\bbefore\b.*\b(?:applied|committed)\b|应用前.*预览")
_FILE_MENU = r"(?i)file|文件"


def _pending_preview(state, ops, history):
    return bool(len(ops) == 1 and ops[0] in _EFFECTS and history
                and state.get("view") == "editor" and len(state.get("windows", [])) == 1
                and state.get("dirty") and state.get("invokable") == {}
                and not state.get("checked_ops") and state.get("pending_op") == ops[0]
                and history[-1].get("matched") == "tree" and history[-1].get("predicted") == ops
                and history[-1].get("expected") == ops[0]
                and any(_PREVIEW.search(s) for s in state.get("text", [])))


def _preview_control(rows):
    """A two-option overlay may expose only a description and anonymous controls."""
    notes = [r for r in rows if r["enabled"] and r["kind"] == "Text" and _PREVIEW.search(r["name"])]
    if len(notes) != 1 or any(r["enabled"] and r["kind"] in ("Edit", "Document") for r in rows):
        raise ValueError("Unverified canvas overlay")
    x, y, w, h = notes[0]["box"]
    options = []
    for r in rows:
        if r["enabled"] and r.get("invoke") and r.get("focusable") and r["kind"] in ("Button", "Custom"):
            left, top, width, height = r["box"]
            if x <= left < left + width <= x + w and y + h <= top <= y + 2*h and 0 < height <= 3*h:
                options.append(r)
    if len(options) != 2 or not any(not r["enabled"] and r["kind"] == "Button"
                                    and re.fullmatch(_FILE_MENU, r["name"]) for r in rows):
        raise ValueError("Ambiguous preview controls")
    a, b = sorted(options, key=lambda r: r["box"][0])
    if a["box"][1] != b["box"][1] or a["box"][0] + a["box"][2] >= b["box"][0]:
        raise ValueError("Unexpected preview layout")
    if all(r["kind"] == "Custom" and not r["name"] and not r.get("help") for r in options):
        # A tentative choice only. The live edit history must confirm the effect before saving.
        return b, "preview"
    apply = [r for r in options if r["kind"] == "Button" and re.fullmatch(r"(?i)apply|commit|应用", r["name"])]
    if len(apply) != 1:
        raise ValueError("Missing preview confirmation")
    return apply[0], "press"


def _resume_preview(app, bridge, source, path, ops, event, digest):
    import ensemble as e

    name, proc, root = app
    title = gui.GetWindowText(root)
    if (len(ops) != 1 or ops[0] not in _EFFECTS or not title.startswith("*" + name)
            or (re.search(r"[\\/]", title) and not e.bound_copy(title, path)) or source.samefile(path)):
        raise ValueError("Unbound preview document")

    def bound():
        relay.active(proc, root)
        if (e.target(proc, root) != root or gui.GetWindowText(root) != title or not gui.IsWindowEnabled(root)
                or any(f.resolve() != f or f.stat().st_nlink != 1 or relay.digest(f) != digest for f in (source, path))):
            raise ValueError("Stale preview")

    bound()
    snap = bridge.call(root)
    row, action = _preview_control(snap["rows"])
    if not any(r["kind"] == "Button" and r["name"] == "*" + name and not r["enabled"] for r in snap["rows"]):
        raise ValueError("Unbound preview tab")
    event.update(method="canvas_preview", predicted=ops)
    for pattern in (None, _FILE_MENU, r"(?i)(?:save|保存)(?:\s+ctrl\+s)?"):
        if pattern:
            snap = bridge.call(root)
            rows = [r for r in snap["rows"] if r["enabled"]]
            if not any(r["kind"] in ("Button", "Text") and e.canvas_control(r["name"].lstrip("•● ")) == ops[0]
                       for r in rows if r["name"].startswith(("•", "●"))):
                raise ValueError("No matching edit in canvas history")
            event["history_verified"] = True
            hits = [r for r in rows if r["kind"] == "Button" and r["invoke"] and re.fullmatch(pattern, r["name"])]
            if len(hits) != 1:
                raise ValueError("Unclear canvas save command")
            row, action = hits[0], "press"
        bound()
        bridge.call(root, f" {row['id']} {snap['signature']} {action}")
        event["actions"].append(row["name"] or "trial preview control")
        time.sleep(.13)
    if relay.digest(source) != digest or not e.completed_save(proof.image_matches, source, path, ops):
        raise ValueError("Unverified canvas result")
    event.update(written=True, pixels_verified=True, save_verified=True)


def propose(state, ops, history):
    if _pending_preview(state, ops, history):
        return True
    refresh = (len(history) == 1 and history[0].get("actions") == [] and history[0].get("after")
               and history[0].get("before") != history[0]["after"])
    if (history and not refresh) or not ops or any(op not in _EFFECTS for op in ops):
        return False
    if (state.get("view") == "editor" and len(state.get("windows", [])) == 1
            and state.get("capability", {}).get("visible") in (None, "source") and not state.get("project")):
        labels = [s[8:] for s in state.get("items", {}).values() if s.startswith("command ")]
        if state.get("capability", {}).get("visible") == "source" and _has_export(state.get("items", {}).values()):
            return True
        if _native_step(labels, ops, []) or ("gray" not in ops and _panel_entry(labels)):
            return True
    return palette(state) or inspector(state) or bool(
        state.get("try_context") and state.get("view") == "editor" and len(state.get("windows", [])) == 1
        and state.get("capability", {}).get("visible") == "source")


def inspector(state):
    return (state.get("view") == "popup" and len(state.get("windows", [])) == 2
            and any(re.search(_INFO, label) for label in state.get("text", [])))


def palette(state):
    labels = [s.split(" @")[0] for s in state.get("items", {}).values() if s.startswith(("Button ", "command "))]
    if state.get("view") == "editor" and len(state.get("windows", [])) == 2:
        sizes = [size for _, size in state["windows"]]
        return (any(min(size) < 150 and max(size) > 220 for size in sizes)
                and any(min(size) > 350 for size in sizes)
                and any(re.fullmatch("(?i)command (image|图像)", s) for s in labels))
    return (state.get("view") == "popup" and len(state.get("windows", [])) == 2
            and re.search(r"toolbar|palette|工具栏", state.get("title", ""), re.I) is not None
            and any(re.search(r"flip|mirror|rotate|旋转|翻转", s, re.I) for s in labels))


def _route(menu, pattern):
    paths = [path for path in soundpopup._route(menu, pattern)
             if all(re.fullmatch(r"(?i)image|transform|rotate|flip|图像|变换", item[1]) for item in path[:-1])]
    if len(paths) != 1:
        raise ValueError("Missing or ambiguous image command")
    return paths[0]


def _button(rows, name):
    status = [r["name"] for r in rows if r["kind"] == "Text" and r["enabled"]
              and re.search(r"(?i)(?:^|[\\/])" + re.escape(name) + r"\s*$", r["name"], re.M)]
    buttons = [r for r in rows if r["kind"] == "Button" and r["enabled"] and r.get("invoke")]
    save = [r for r in buttons if re.fullmatch(r"(?i)save (?:image|picture)|保存图像", r["name"])]
    if (len(status) != 1 or not re.search(r"(?i)\bimage has been modified\b|图像已修改", status[0])
            or len(save) != 1 or not any(r["name"].casefold() in ("cancel", "取消") for r in buttons)):
        raise ValueError("Unbound image save options")
    return save[0]["hwnd"]


def _context_item(rows, pattern):
    commands = [r for r in rows if r["kind"] == "MenuItem" and r["enabled"] and r.get("invoke")]
    hit = [r for r in commands if re.fullmatch(pattern, r["name"], re.I)]
    if len(hit) != 1 or sum(bool(re.fullmatch(_AS, r["name"], re.I)) for r in commands) != 1:
        raise ValueError("Missing or ambiguous image context action")
    return hit[0]


def _options(rows):
    """Only accept a newly displayed lossless-compression panel, never a generic OK."""
    labels = [r["name"] for r in rows if r["kind"] == "Text"]
    spin = [r for r in rows if r["kind"] == "Spinner"]
    buttons = [r for r in rows if r["kind"] == "Button" and r["enabled"] and r.get("invoke")]
    title = r"(?i)save options|保存オプション|保存选项"
    lossless = r"(?i)PNG(?:/TIFF)?\s*(?:compression|圧縮|压缩)\s*(?:\(0-9\))?"
    lossy = r"(?i)JPEG(?:/WebP)?(?:/HEIC)?\s*(?:quality|品質|质量)\s*(?:\(0-100\))?"
    if (len(labels) != len(spin) + 1 or sum(bool(re.fullmatch(title, s)) for s in labels) != 1
            or sum(bool(re.fullmatch(lossless, s)) for s in labels) != 1
            or any(not any(re.fullmatch(p, s) for p in (title, lossless, lossy)) for s in labels)
            or any(r["kind"] not in ("Spinner", "Text", "Button") for r in rows)
            or not spin or not all(str(r.get("text", "")).isdigit() for r in spin)
            or sorted(r["name"].casefold() for r in buttons) != ["cancel", "ok"]):
        raise ValueError("Unconfirmed image options")
    return next(r for r in buttons if r["name"].casefold() == "ok")


def _context_edit(app, bridge, source, path, ops, event, panel, digest):
    """An owned metadata panel can remain active while the actual canvas hosts inline menus."""
    import ensemble as e

    _, proc, root = app
    event.update(method="canvas_context", preview_ops=[])

    def bound():
        relay.active(proc, root)
        windows = {root, panel} if panel else {root}
        if (set(e.present(proc)) != windows or (panel and gui.GetWindow(panel, 4) != root)
                or not gui.IsWindowEnabled(root) or source.samefile(path)
                or any(f.resolve() != f or f.stat().st_nlink != 1 or relay.digest(f) != digest
                       for f in (source, path))):
            raise ValueError("Changed image context")

    def rows():
        bound()
        return bridge.call(root)["rows"]

    def tap(row):
        bound()
        e.point(proc, root, *e.seek.center(root, row))
        event["actions"].append(row["name"])

    def preview(steps, mdi=False):
        for attempt in range(6):
            time.sleep(.08)
            bound()
            if e.picture_bound(source, roam.render(proc, root), steps):
                return
        raise ValueError("Unverified context edit")

    preview([])
    existing = {(r["kind"], r["name"]) for r in rows()}
    for i, op in enumerate([*ops, "save"]):
        bound()
        if op == "save":
            event["preview_verified"] = True
        x, y = gui.GetClientRect(root)[2:]
        studio.send(proc, root, x // 2, y // 2, right=True)
        time.sleep(.18)
        new = [r for r in rows() if (r["kind"], r["name"]) not in existing]
        tap(_context_item(new, _AS if op == "save" else _EFFECTS[op]))
        if op != "save":
            preview(ops[:i + 1])
            event["preview_ops"].append(op)
    options = False
    for _ in range(24):
        time.sleep(.09)
        pickers = [w for w in e.present(proc) if gui.GetClassName(w) == "#32770"]
        if len(pickers) == 1 and gui.GetWindow(pickers[0], 4) == root and not gui.IsWindowEnabled(root):
            savesurface.export(app, bridge, path, ops, event, None, picker=pickers[0])
            event["pixels_verified"] = True
            return
        if not options and gui.IsWindowEnabled(root):
            new = [r for r in rows() if (r["kind"], r["name"]) not in existing]
            if any(r["kind"] == "Spinner" for r in new):
                tap(_options(new))
                options = True
    raise ValueError("Missing context export destination")


def edit(app, bridge, path, ops, event):
    import ensemble as e

    roam.private_desktop()
    name, proc, root = app
    source = path.parent.parent / "inputs" / name
    if (path.name != name or path.parent.name != "delivery" or path.suffix.lower() not in e.RASTER
            or not ops or any(op not in _EFFECTS for op in ops)):
        raise ValueError("Invalid image edit")
    original = relay.digest(source)
    aux = [w for w in e.present(proc) if w != root]
    if not aux and path.suffix.lower() == ".png":
        if gui.GetWindowText(root).startswith("*" + name):
            return _resume_preview(app, bridge, source, path, ops, event, original)
        if _native_edit(app, bridge, source, path, ops, event, original):
            return
        if "gray" not in ops and _inline_edit(app, bridge, source, path, ops, event, original):
            return
        return _context_edit(app, bridge, source, path, ops, event, None, original)
    if len(aux) == 1 and re.search(_INFO, gui.GetWindowText(aux[0])) and path.suffix.lower() == ".png":
        return _context_edit(app, bridge, source, path, ops, event, aux[0], original)
    event.update(method="floating_palette", preview_ops=[])

    def bound():
        relay.active(proc, root)
        title = gui.GetWindowText(root).casefold()
        if (str(path.parent).casefold() + "\\" not in title
                or not re.search(r"(?<![\w.])" + re.escape(name.casefold()) + r"(?![\w.])", title)
                or source.samefile(path) or any(f.resolve() != f or f.stat().st_nlink != 1
                                               or relay.digest(f) != original for f in (source, path))):
            raise ValueError("Lost image document binding")

    def command(bar, pattern):
        bound()
        before = studio.family(proc)
        (label, key), = [(s, k) for s, k, enabled in relay.menu_paths(proc, root)
                      if enabled and re.fullmatch(bar, s, re.I)]
        relay.dispatch(proc, root, (label, key), bridge)
        for _ in range(40):
            time.sleep(.04)
            menus = [w for w in studio.family(proc) if w not in before and gui.GetClassName(w) == "#32768"]
            if len(menus) == 1:
                handle = soundpopup._handle(proc, menus[0])
                route = _route(handle, pattern)
                bound()
                soundpopup._choose(proc, menus[0], handle, route)
                event["actions"].append(" > ".join([label] + [item[1] for item in route]))
                return
        raise ValueError("Missing image popup menu")

    bound()
    palette, = [w for w in e.present(proc) if w != root]
    if (gui.GetWindow(palette, 4) != root or not gui.IsWindowEnabled(root)
            or not e.picture_bound(source, roam.render(proc, root))):
        raise ValueError("Unverified floating palette document")
    for i, op in enumerate(ops):
        command("image|图像", _EFFECTS[op])
        for _ in range(8):
            time.sleep(.10)
            bound()
            if e.picture_bound(source, roam.render(proc, root), ops[:i + 1]):
                event["preview_ops"].append(op)
                break
        else:
            raise ValueError("Missing requested image preview")
    event["preview_verified"] = True
    command("file|文件", _SAVE)
    for _ in range(40):
        time.sleep(.06)
        dialogs = [w for w in e.present(proc) if w not in (root, palette)
                   and gui.GetWindow(w, 4) == root and re.match(r"(?i)\s*(?:save image\b|保存图像)", gui.GetWindowText(w))]
        if len(dialogs) == 1:
            break
    else:
        raise ValueError("Missing image save options")
    modal = dialogs[0]
    time.sleep(.20)
    child = _button(bridge.call(modal)["rows"], name)
    bound()
    relay.active(proc, modal)
    if (not gui.IsChild(modal, child) or roam.pid(child) != proc.pid or gui.GetWindow(modal, 4) != root
            or gui.GetClassName(child) != "Button" or not gui.IsWindowEnabled(child)
            or not re.fullmatch(r"(?i)save (?:image|picture)|保存图像", gui.GetWindowText(child).replace("&", ""))):
        raise ValueError("Changed image save button")
    event["actions"].append(gui.GetWindowText(child))
    gui.PostMessage(child, 245, 0, 0)
    if not e.completed_save(proof.image_matches, source, path, ops) or relay.digest(source) != original:
        raise ValueError("Image pixels differ from verified preview")
    event.update(pixels_verified=True, written=True, saved_digest=relay.digest(path))
