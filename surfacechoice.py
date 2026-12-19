"""Locate the document behind an owned floating palette and follow live image menus."""

import re
import time

import win32gui as gui

import proof
import relay
import roam
import soundpopup
import studio


_EFFECTS = {
    "cw": r"rotate (?:image )?(?:by )?\+?90°(?: cw| clockwise)?|向右旋转\s*90°?",
    "ccw": r"rotate (?:image )?(?:by )?(?:-90°|90° (?:ccw|counterclockwise))|向左旋转\s*90°?",
    "flip": r"(?:flip|mirror) vertical(?:ly)?|上下翻转|垂直翻转",
    "mirror": r"(?:flip|mirror) horizontal(?:ly)?|左右翻转|水平翻转",
}
_SAVE = r"save (?:image|picture)(?: \(as\)| as)?(?:\.{3}|…)?|保存图像"


def propose(state, ops, history):
    refresh = (len(history) == 1 and history[0].get("actions") == [] and history[0].get("after")
               and history[0].get("before") != history[0]["after"])
    if (history and not refresh) or not ops or any(op not in _EFFECTS for op in ops):
        return False
    return palette(state)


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


def edit(app, bridge, path, ops, event):
    import ensemble as e

    roam.private_desktop()
    name, proc, root = app
    source = path.parent.parent / "inputs" / name
    if (path.name != name or path.parent.name != "delivery" or path.suffix.lower() not in e.RASTER
            or not ops or any(op not in _EFFECTS for op in ops)):
        raise ValueError("Invalid image edit")
    original = relay.digest(source)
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
