"""Discover a unique command on a live menu and check the next surface before continuing."""
import re
import time

import win32gui as gui

import relay
import roam
import seek


def _label(s):
    return s.split("\t")[0].replace("&", "").strip().rstrip(".…").casefold()


def _choice(rows, names):
    hits = [r for r in rows if r.get("enabled") and r["kind"] == "MenuItem" and _label(r["name"]) in names]
    return hits[0] if len(hits) == 1 else None


FILES = ("file", "文件", "fichier", "datei", "archivo")
IMAGES = ("image", "图像", "图片", "transform", "变换", "画布", "canvas")
OPEN = ("open", "open file", "打开", "打开文件", "ouvrir", "abrir", "öffnen")
SAVE = ("save", "保存", "enregistrer", "speichern", "guardar")


def command(proc, root, bridge, headings, leaves, event, *, locate=None):
    import ensemble as e

    roam.private_desktop()
    relay.active(proc, root)
    if e.target(proc, root) != root or not gui.IsWindowEnabled(root):
        raise ValueError("Inactive menu owner")
    parent = _choice(bridge.call(root)["rows"], headings)
    if not parent:
        return False
    caption = gui.GetWindowText(root)
    if e.target(proc, root) != root:
        raise ValueError("Changed menu owner")
    e.point(proc, root, *seek.center(root, parent))
    for _ in range(24):
        time.sleep(.05)
        popups = [w for w in roam.handles(proc) if w != root]
        if len(popups) == 1:
            break
    if len(popups) != 1:
        raise ValueError("No distinct popup menu")
    w = popups[0]
    relay.active(proc, w)
    if (gui.GetClassName(w) == "#32770" or gui.GetWindow(w, 4) not in (0, root)
            or not gui.IsWindowEnabled(root)):
        raise ValueError("Unexpected popup")
    rows = bridge.call(w)["rows"]
    if not any(r["kind"] == "MenuItem" for r in rows):
        raise ValueError("Not a command menu")
    action = _choice(rows, leaves)
    if action:
        text = action["name"]
        x, y = seek.center(w, action)
    elif headings == IMAGES:
        # Some toolkits omit the first item from the accessibility tree.
        frame = roam.render(proc, w)
        hits = [(s, x, y) for s, x, y in e.ocr(frame) if _label(s) in leaves]
        if len(hits) != 1:
            raise ValueError("No unique image command")
        text, x, y = hits[0]
        if locate:
            x, y = locate(frame, text, x, y)
        if frame.tobytes() != roam.render(proc, w).tobytes():
            raise ValueError("Stale menu pixels")
    else:
        raise ValueError("No unique document command")
    if (gui.GetWindowText(root) != caption or set(roam.handles(proc)) != {root, w} or not gui.IsWindowEnabled(w)
            or (action and _choice(bridge.call(w)["rows"], leaves) != action)):
        raise ValueError("Changed menu target")
    e.point(proc, w, x, y)
    event.setdefault("commands", []).append([parent["name"], text])
    return True


def can_edit(state, ops):
    return bool(ops and all(x in LABELS for x in ops) and not state.get("project") and
                any(re.fullmatch(r"MenuItem (?:Image|图像|图片|Canvas|画布|Transform|变换) @\d+,\d+", s, re.I)
                    for s in state["items"].values()))


LABELS = {
    "mirror": ("flip horizontal", "flip horizontally", "水平翻转", "左右翻转", "mirror horizontally"),
    "flip": ("flip vertical", "flip vertically", "垂直翻转", "上下翻转"),
    "ccw": ("rotate 90° left", "rotate left 90°", "rotate counterclockwise 90°", "向左旋转90°"),
    "cw": ("rotate 90° right", "rotate right 90°", "rotate clockwise 90°", "向右旋转90°"),
    "half": ("rotate 180°", "rotate 180", "旋转180°"),
}


def observe_canvas(app, snapshot, source, ops, hints, inspect, event):
    """A file title can precede both menus and pixels. Refresh observations only, never an edit."""
    import ensemble as e

    if not ops or not set(ops) <= LABELS.keys() or snapshot[0] != app[2]:
        return snapshot
    if "rotate_save" not in hints and not can_edit(snapshot[3], ops):
        return snapshot
    observations = event.setdefault("canvas_observations", [])
    for delay in (0, .18, .42):
        if delay:
            time.sleep(delay)
            if e.target(app[1], app[2]) != app[2]:
                raise ValueError("Canvas owner changed while waiting")
            snapshot = inspect()
        hwnd, frame, _, state = snapshot
        if hwnd != app[2] or state.get("project"):
            break
        menu = can_edit(state, ops)
        pixels = e.picture_bound(source, frame, []) if menu else False
        observations.append(dict(key=state["key"], menu=menu, source=pixels))
        if menu and pixels:
            break
    return snapshot


def edit(app, bridge, path, ops, event, locate=None):
    import ensemble as e

    name, proc, root = app
    source = path.parent.parent / "inputs" / name
    digest = relay.digest(source)

    def ready():
        relay.active(proc, root)
        return (path.name == name and path.parent.name == "delivery" and path.resolve() == path
                and path.stat().st_nlink == 1 and source.resolve() == source and relay.digest(path) == digest
                and relay.digest(source) == digest and e.target(proc, root) == root
                and re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", gui.GetWindowText(root), re.I))

    roam.private_desktop()
    if not ready() or not e.picture_bound(source, roam.render(proc, root)):
        raise ValueError("Unconfirmed initial canvas")
    event.update(method="observed_menu", predicted=ops)
    for index, op in enumerate(ops):
        if not ready() or not command(proc, root, bridge, IMAGES, LABELS[op], event, locate=locate):
            raise ValueError("Image command unavailable")
        event["actions"].extend(event["commands"][-1])
        for _ in range(12):
            time.sleep(.11)
            if not ready():
                continue
            frame = roam.render(proc, root)
            if e.picture_bound(source, frame, ops[:index + 1]) and not e.picture_bound(source, frame, ops[:index]):
                event.setdefault("observed", []).append(op)
                break
        else:
            raise ValueError("Unconfirmed canvas operation")
    if not ready() or not e.picture_bound(source, roam.render(proc, root), ops):
        raise ValueError("Changed image preview")
    event["preview_verified"] = True
    e.guarded_input(app, ["ctrl+s"], event)
    saved = e.completed_save(e.proof.image_matches, source, path, ops)
    if not saved and ready() and e.picture_bound(source, roam.render(proc, root), ops) and ready():
        # The shortcut may not be wired. Never repeat the transform or touch a changed file.
        if command(proc, root, bridge, FILES, SAVE, event):
            event["actions"].append(event["commands"][-1][1])
            event["menu_save"] = True
            saved = e.completed_save(e.proof.image_matches, source, path, ops)
    if not saved or relay.digest(source) != digest:
        raise ValueError("Image menu output mismatch")
    event.update(pixels_verified=True, save_verified=True, written=True)
