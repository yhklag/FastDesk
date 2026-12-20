"""Explore live Win32 popup submenus without reusing window handles or guessed shortcuts."""

import ctypes
import re
import time

import win32gui as gui

import proof
import relay
import roam
import studio


def offered(state, ops):
    labels = [label for label in state.get("items", {}).values() if re.fullmatch(
        r"(?i)Button (?:more commands|more actions|更多命令|更多操作) @\d+,\d+", label)]
    return bool(ops and state.get("view") == "editor" and len(labels) == 1
                and state.get("capability", {}).get("visible") == "source"
                and all(op in {"cw", "ccw", "half", "flip", "mirror"} for op in ops))


def _items(menu):
    user = ctypes.windll.user32
    count = gui.GetMenuItemCount(menu)
    if not 0 < count <= 128:
        return
    for index in range(count):
        if user.GetMenuState(menu, index, 1024) & 0x803:
            continue
        text = ctypes.create_unicode_buffer(256)
        user.GetMenuStringW(menu, index, text, len(text), 1024)
        label = text.value.split("\t")[0].replace("&", "").strip()
        if label:
            yield index, label, gui.GetSubMenu(menu, index)


def _walk(menu, prefix=()):
    for _, title, child in _items(menu):
        if not child:
            yield (*prefix, title)
        elif len(prefix) < 3 and re.fullmatch(
                r"(?i)edit|image|picture|transform|canvas|rotate|flip|tools|编辑|图像|变换|工具", title):
            yield from _walk(child, (*prefix, title))


def _choose(paths, op):
    import ensemble as engine

    choices = {}
    for path in paths:
        name = path[-1].lower()
        effect = {"rotate right": "cw", "rotate left": "ccw"}.get(name, engine.canvas_control(name))
        if effect:
            choices.setdefault(effect, []).append(path)
    if op == "half" and op not in choices:
        op = next((k for k in ("cw", "ccw") if len(choices.get(k, [])) == 1), op)
    if len(choices.get(op, [])) != 1:
        raise ValueError("No unique enabled transform or save")
    return op, choices[op][0]


def _native(proc, h):
    relay.active(proc, h)
    if gui.GetClassName(h) != "#32768" or roam.pid(h) != proc.pid:
        raise ValueError("Unexpected popup")
    menu = relay.native.send(h, 0x1E1)
    if not menu or not ctypes.windll.user32.IsMenu(menu):
        raise ValueError("No live menu")
    return menu


def _invoke(proc, h, path, event):
    for i, title in enumerate(path):
        menu = _native(proc, h)
        matches = [(slot, child) for slot, label, child in _items(menu) if label == title]
        if len(matches) != 1 or bool(matches[0][1]) != (i < len(path) - 1):
            raise ValueError("Menu path changed")
        slot, child = matches[0]
        if child:
            h = studio.submenu(proc, h, slot)
            if _native(proc, h) != child:
                raise ValueError("Submenu changed")
        else:
            studio.point_entry(proc, h, slot)
            if (_native(proc, h) != menu or (slot, title, child) not in _items(menu)
                    or not ctypes.windll.user32.GetMenuState(menu, slot, 1024) & 128):
                raise ValueError("Lost focused command")
            studio.key(h, 13)
        event["actions"].append(title)


def edit(app, bridge, path, ops, event):
    import ensemble as engine

    roam.private_desktop()
    name, proc, root = app
    src = path.parent.parent / "inputs" / name
    if (path.name != name or path.parent.name != "delivery" or not ops
            or not all(p.resolve() == p and p.is_file() and p.stat().st_nlink == 1 for p in (path, src))
            or path.samefile(src) or relay.digest(path) != relay.digest(src)):
        raise ValueError("Unbound canvas source")
    original = relay.digest(src)
    event.update(method="native_submenu", predicted=list(ops))
    remaining, applied = list(ops), []
    for _ in range(len(ops) * 2 + 1):
        for poll in range(9):
            if (engine.target(proc, root) == root and gui.IsWindowEnabled(root)
                    and engine.picture_bound(src, roam.render(proc, root), applied)):
                break
            time.sleep(.07)
        else:
            raise ValueError("Canvas did not reach predicted orientation")
        if relay.digest(src) != original or path.resolve() != path or path.stat().st_nlink != 1:
            raise ValueError("Lost canvas source")
        if not remaining:
            event["preview_verified"] = True
        if relay.digest(path) != original:
            if not remaining and proof.image_matches(src, path, ops):
                event.update(written=True, pixels_verified=True, save_verified=True, saved_digest=relay.digest(path))
                return
            raise ValueError("Unexpected change before save")
        buttons = [r for r in bridge.call(root)["rows"] if r["kind"] == "Button" and r["enabled"]
                   and re.fullmatch("more commands|more actions|更多命令|更多操作", r["name"], re.I)]
        if len(buttons) != 1 or engine.target(proc, root) != root:
            raise ValueError("Changed command button")
        before = studio.family(proc)
        relay.tap(proc, root, buttons[0])
        event["actions"].append(buttons[0]["name"])
        menu = studio.popup(proc, before)
        if not menu or engine.target(proc, root) != menu:
            raise ValueError("No owned commands popup")
        desired = remaining.pop(0) if remaining else "save"
        op, branch = _choose(_walk(_native(proc, menu)), desired)
        if desired == "half" and op != desired:
            remaining.insert(0, op)
        if engine.target(proc, root) != menu or relay.digest(path) != original:
            raise ValueError("Stale command before execution")
        _invoke(proc, menu, branch, event)
        if op == "save":
            event["written"] = engine.completed_save(proof.image_matches, src, path, ops)
            if not event["written"]:
                raise ValueError("Menu save failed pixel readback")
            event.update(pixels_verified=True, save_verified=True, saved_digest=relay.digest(path))
            return
        applied.append(op)
        time.sleep(.18)
    raise ValueError("No complete canvas operation")
