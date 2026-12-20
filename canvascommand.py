"""Discover native image commands using live MDI document, menu and undo state."""
import re
import time
import unicodedata

from PIL import Image
import win32gui as gui

import menuview
import proof
import relay
import roam


# Menu names are observations, not executable command numbers. Reject ambiguous leaves.
_LABELS = {
    "mirror": ("水平方向に反転", "左右反転", "horizontal flip", "mirror"),
    "flip": ("垂直方向に反転", "上下反転", "vertical flip"),
    "cw": ("90°右回転", "右に90度回転", "rotate clockwise 90°", "rotate right"),
    "ccw": ("90°左回転", "左に90度回転", "rotate left", "rotate 90° counterclockwise"),
    "half": ("180°回転", "180度回転", "rotate 180 degrees"),
    "save": (*menuview.SAVE, "上書き保存", "保存"),
    "undo": ("undo", "撤销", "元に戻す", "rückgängig", "annuler", "deshacer"),
}


def _label(text):
    name = unicodedata.normalize("NFKC", text).replace("&", "")
    return re.sub(r"\s*\([A-Za-z0-9]\)$", "", name).strip().casefold()


def _commands(entries, op):
    found = {}
    for key in (op, "undo", "save"):
        labels = (*_LABELS[key], *menuview.LABELS.get(key, ()))
        options = []
        for label, ident, enabled in entries:
            path = [_label(s) for s in label.split(" > ")]
            if len(path) < 2 or path[-1] not in labels:
                continue
            if key == "save" and path[0] not in (*menuview.FILES, "ファイル"):
                continue
            if key == op and path[0] not in (*menuview.IMAGES, "画像", "edit", "編集", "编辑"):
                continue
            options.append((label, ident, enabled))
        if len(options) != 1:
            return None
        found[key] = options[0]
    identifiers = [v[1] for v in found.values()]
    if len(set(identifiers)) != 3 or sum(cmd in identifiers for _, cmd, _ in entries) != 3:
        return None
    return found


def _caption(text, name):
    match = re.fullmatch(r"\s*" + re.escape(name) + r"\s*(\*?)\s*\(\s*(\d+)\s*[x×]\s*(\d+)\s*\)\s*",
                         text, re.I)
    if not match:
        raise ValueError("Unconfirmed image title or dimensions")
    return bool(match[1]), (int(match[2]), int(match[3]))


def _active(app, path):
    import ensemble as e

    name, proc, root = app
    relay.active(proc, root)
    title = gui.GetWindowText(root)
    if (roam.handles(proc) != [root] or not gui.IsWindowEnabled(root)
            or not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", title, re.I)
            or (re.search(r"[A-Za-z]:[\\/]|\\\\", title) and not e.bound_copy(title, path))):
        raise ValueError("Changed image owner")
    children = roam.children(root)
    clients = [h for h, kind, *_ in children if kind.casefold() == "mdiclient"]
    if len(clients) != 1:
        raise ValueError("No unique MDI client")
    _, child = gui.SendMessageTimeout(clients[0], 0x229, 0, 0, 2, 600)  # WM_MDIGETACTIVE
    documents = [h for h, *_ in children if gui.GetParent(h) == clients[0]]
    if (not child or documents != [child] or gui.GetParent(child) != clients[0] or roam.pid(child) != proc.pid
            or not gui.IsWindowEnabled(child) or not gui.IsWindowVisible(child)):
        raise ValueError("Unconfirmed MDI child")
    return child, *_caption(gui.GetWindowText(child), name)


def offered(app, path, ops):
    """Only claim a single, grounded command on the current working copy."""
    if (not isinstance(ops, list) or len(ops) != 1 or not isinstance(ops[0], str)
            or ops[0] not in proof.TRANSFORMS or path.name != app[0] or path.suffix.casefold() not in (".png", ".bmp")):
        return False
    try:
        if not gui.GetMenu(app[2]) or not _commands(roam.menus(app[2]), ops[0]):
            return False
        return not _active(app, path)[1]
    except (ValueError, gui.error):
        return False


def _snapshot(root, op):
    # Many native menus enable Undo only when the containing menu initializes.
    bar = gui.GetMenu(root)
    for index in range(gui.GetMenuItemCount(bar)):
        sub = gui.GetSubMenu(bar, index)
        if sub:
            gui.SendMessageTimeout(root, 0x117, sub, index, 2, 600)  # WM_INITMENUPOPUP
    commands = _commands(roam.menus(root), op)
    if not commands:
        raise ValueError("Ambiguous native menu")
    return commands


def _digest(path):
    if (not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1
            or path.stat().st_size > 64 << 20):
        raise ValueError("Unexpected image copy")
    return relay.digest(path)


def edit(app, bridge, path, ops, event):
    """Accept an edit only after the active document changes and the saved pixels agree."""
    roam.private_desktop()
    name, proc, root = app
    if path.parent.name != "delivery" or not offered(app, path, ops):
        raise ValueError("No verified image command")
    source = path.parent.parent / "inputs" / name
    initial = _digest(source)
    op = ops[0]
    with Image.open(source) as image:
        if image.width * image.height > 12_000_000 or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Unsupported image dimensions")
        size = image.size
    target = size[::-1] if op in ("cw", "ccw") else size
    child, dirty, original = _active(app, path)
    if original != size or dirty or _digest(path) != initial or path.samefile(source):
        raise ValueError("Stale native image copy")
    before = _snapshot(root, op)
    if before["undo"][2]:
        raise ValueError("Image already has an undo history")
    event.update(method="native_canvas", predicted=ops, source_verified=True, source_size=size)

    def issue(key, menu, modified, dimensions):
        label, command, enabled = menu[key]
        if (not enabled or _digest(source) != initial or _digest(path) != initial
                or _commands(roam.menus(root), op) != menu or _active(app, path) != (child, modified, dimensions)):
            raise ValueError("Native image command changed")
        event.setdefault("actions", []).append(label)
        gui.SendMessageTimeout(root, 0x111, command, 0, 2, 2500)  # WM_COMMAND

    issue(op, before, False, size)
    after = _snapshot(root, op)
    if (not after["undo"][2] or any(before[k][:2] != after[k][:2] for k in before)
            or _active(app, path) != (child, True, target)):
        raise ValueError("Unconfirmed canvas undo or geometry")
    event.update(menu_feedback=dict(undo_before=False, undo_after=True, dirty=True, size=target), observed=[op])
    issue("save", after, True, target)
    for _ in range(15):
        time.sleep(.08)
        final = _digest(path)
        if final == initial or _active(app, path) != (child, False, target):
            continue
        if _digest(source) != initial or not proof.image_matches(source, path, ops):
            raise ValueError("Native canvas pixel mismatch")
        time.sleep(.08)
        if _digest(path) == final and _digest(source) == initial and _active(app, path) == (child, False, target):
            event.update(pixels_verified=True, save_verified=True, written=True, stable_reads=2, saved_digest=final)
            return
        break
    raise ValueError("Unstable native canvas save")
