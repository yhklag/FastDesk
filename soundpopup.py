"""Ground self-drawn audio menu bars in their live, nested Win32 popup menus."""

import ctypes
import re
import time

import win32gui as gui

import proof
import relay
import roam
import studio


_BAR = {"edit": "edit|编辑", "file": "file|文件", "effects": "effects?|process|效果|处理"}
_OPS = {
    "swap": "swap (?:stereo |left and right )?channels|swap left and right|交换左右声道|交换声道",
    "reverse": "reverse(?: audio)?|倒放|反转音频",
    "invert": "invert(?: polarity| phase)?|反相|反转极性",
}
_CLOCK = r"(\d+)[:.]([0-5]\d)[.,](\d{3})"
_INFO = _CLOCK + r",\s*(\d+(?:\.\d+)?)\s*kHz,\s*(stereo|mono),\s*(16|24)-bit"


def propose(state, ops, history):
    if history or state.get("view") != "editor" or not ops or any(op not in _OPS for op in ops):
        return False
    labels = [v[4:].split(" @")[0] for v in state.get("items", {}).values() if v.startswith("ocr ")]
    return (all(sum(bool(re.fullmatch(p, s, re.I)) for s in labels) == 1 for p in _BAR.values())
            and any(re.fullmatch(_INFO, line, re.I) for line in state.get("reading", [])))


def _millis(m):
    return (int(m[1]) * 60 + int(m[2])) * 1000 + int(m[3])


def _bar(lines, name, info):
    names = [s.strip("* •●") for s, _, _ in lines if s.strip("* •●").casefold().endswith(".wav")]
    meta = [m for s, _, _ in lines if (m := re.fullmatch(_INFO, s, re.I))]
    if names != [name] or len(meta) != 1:
        raise ValueError("Ambiguous waveform document")
    m = meta[0]
    if (abs(_millis(m) - info["frames"] * 1000 / info["rate"]) > 1 or
            abs(float(m[4]) * 1000 - info["rate"]) > 50 or int(m[6]) != info["bits"] or
            info["channels"] != (2 if m[5].lower() == "stereo" else 1)):
        raise ValueError("Waveform format mismatch")
    bar = {}
    for key, pattern in _BAR.items():
        hits = [(s, x, y) for s, x, y in lines if re.fullmatch(pattern, s, re.I)]
        if len(hits) != 1:
            raise ValueError("Missing or ambiguous waveform menu")
        bar[key] = hits[0]
    ys = [v[2] for v in bar.values()]
    if max(ys) - min(ys) > 5:
        raise ValueError("Unaligned waveform menu")
    return bar


def _full_selection(lines, info):
    anchors = [(x, y) for s, x, y in lines if re.fullmatch(r"(?:[I|l]\s*)?(?:selection|选区)", s, re.I)]
    if len(anchors) != 1:
        return False
    x, y = anchors[0]
    values = sorted((u, _millis(m)) for s, u, v in lines if u > x and abs(v-y) <= 6
                    and (m := re.fullmatch(_CLOCK, s)))
    return (len(values) == 3 and values[0][1] == 0 and values[1][1] == values[2][1]
            and abs(values[1][1] - info["frames"] * 1000 / info["rate"]) <= 1)


def _entries(menu):
    user = ctypes.windll.user32
    count = gui.GetMenuItemCount(menu)
    if not 0 <= count <= 200:
        raise ValueError("Invalid popup size")
    for slot in range(count):
        # With MF_BYPOSITION the high byte can be the submenu length, not flags.
        if user.GetMenuState(menu, slot, 1024) & 3:
            continue
        buf = ctypes.create_unicode_buffer(256)
        if not 0 < user.GetMenuStringW(menu, slot, buf, len(buf), 1024) < len(buf) - 1:
            continue
        label = buf.value.split("\t")[0].replace("&", "").strip()
        if label:
            yield slot, label, gui.GetSubMenu(menu, slot)


def _route(menu, pattern, depth=0):
    paths = []
    for item in _entries(menu):
        _, label, child = item
        if child and depth < 3:
            paths.extend([item] + path for path in _route(child, pattern, depth + 1))
        elif not child and re.fullmatch(pattern, label, re.I):
            paths.append([item])
    return paths


class _Lost(Exception):
    """No command has been committed. A new menu may replace this one."""


def _handle(proc, hwnd):
    try:
        if not gui.IsWindow(hwnd) or roam.pid(hwnd) != proc.pid or gui.GetClassName(hwnd) != "#32768":
            raise _Lost
        ok, menu = gui.SendMessageTimeout(hwnd, 0x1E1, 0, 0, 2, 500)
    except gui.error as exc:
        raise _Lost from exc
    if not ok or not menu:
        raise _Lost
    return menu


def _choose(proc, hwnd, menu, route):
    """Use the live highlighted row and child identity, never the vanished menu's focus."""
    user = ctypes.windll.user32
    for item in route:
        slot, label, child = item
        if _handle(proc, hwnd) != menu or item not in _entries(menu):
            raise _Lost
        studio.key(hwnd, 36)
        for _ in range(gui.GetMenuItemCount(menu) + 1):
            time.sleep(.023)
            if _handle(proc, hwnd) != menu:
                raise _Lost
            state = user.GetMenuState(menu, slot, 1024)
            if state & 3:
                raise _Lost
            if state & 128:
                break
            studio.key(hwnd, 40)
        else:
            raise _Lost
        if item not in _entries(menu) or not user.GetMenuState(menu, slot, 1024) & 128:
            raise _Lost
        if not child:
            studio.key(hwnd, 13)
            return
        before = studio.family(proc)
        studio.key(hwnd, 39)
        hwnd = studio.popup(proc, before)
        if not hwnd or _handle(proc, hwnd) != child:
            raise _Lost
        menu = child
    raise ValueError("No terminal audio command")


def edit(app, bridge, path, ops, event):
    """Inspect the current popup tree afresh, then require per-effect undo receipts."""
    import ensemble as e

    roam.private_desktop()
    name, proc, root = app
    source = path.parent.parent / "inputs" / name
    info = proof.audio_info(path)
    if (not info or path.name != name or path.parent.name != "delivery" or path.resolve() != path
            or source.resolve() != source or path.stat().st_nlink != 1 or source.samefile(path)
            or any(op not in _OPS for op in ops)):
        raise ValueError("Unbound popup audio edit")
    proof.audio_ops(ops, info["channels"])
    original, prior = relay.digest(source), relay.digest(path)
    event.update(confirmed_audio=[], routes=[], method="native_popup")

    def check(dirty):
        relay.active(proc, root)
        title = gui.GetWindowText(root)
        if (not re.match(re.escape(name) + r"(?:$|\s)", title.lstrip("* ")) or title.startswith("*") != dirty
                or path.resolve() != path or path.stat().st_nlink != 1 or relay.digest(path) != prior
                or relay.digest(source) != original or not gui.IsWindowEnabled(root)):
            raise ValueError("Changed audio binding")

    def observe_bar():
        frame = roam.render(proc, root)
        return _bar(e.ocr(frame.crop((0, 0, frame.width, frame.height // 5))), name, info)

    def require_selection():
        frame = roam.render(proc, root)
        selected = e.ocr(frame.crop((frame.width // 2, frame.height * 3 // 4, frame.width, frame.height)))
        if not _full_selection(selected, info):
            raise ValueError("Missing full audio selection")

    def invoke(bar, key, pattern, dirty, inspect=False):
        for attempt in range(2):
            check(dirty)
            if e.target(proc, root) != root:
                raise ValueError("Unexpected popup before menu")
            label, x, y = bar[key]
            e.point(proc, root, x, y)
            hwnd = studio.popup(proc, [root])
            try:
                if not hwnd:
                    raise _Lost
                menu = _handle(proc, hwnd)
                paths = _route(menu, pattern)
                if len(paths) != 1:
                    raise ValueError("Missing or ambiguous menu action")
                route = paths[0]
                check(dirty)
                if inspect:
                    if _handle(proc, hwnd) != menu:
                        raise _Lost
                    studio.cancel(hwnd, proc)
                else:
                    _choose(proc, hwnd, menu, route)
            except _Lost as exc:
                if attempt:
                    raise ValueError("Repeated stale audio menu") from exc
                for modal in studio.family(proc):
                    if modal != root and gui.GetClassName(modal) == "#32768":
                        studio.cancel(modal, proc)
                check(dirty)
                bar = observe_bar()
                if key == "effects":
                    require_selection()
                event.setdefault("menu_rebind", []).append(label)
                continue
            labels = [label] + [item[1] for item in route]
            event["actions"].extend(labels)
            event["routes"].append(labels)
            time.sleep(.12)
            return

    check(False)
    bar = observe_bar()
    invoke(bar, "edit", "select all|全选", False)
    for op in ops:
        check(bool(event["confirmed_audio"]))
        require_selection()
        if op in event["confirmed_audio"]:
            raise ValueError("Repeated effect")
        event["full_selection"] = True
        event["predicted_audio"] = op
        invoke(bar, "effects", _OPS[op], bool(event["confirmed_audio"]))
        invoke(bar, "edit", r"(?:undo\s+|撤销\s*)(?:" + _OPS[op] + ")", True, inspect=True)
        event["confirmed_audio"].append(op)
    invoke(bar, "file", "save|保存", True)
    for _ in range(40):
        time.sleep(.08)
        if (e.target(proc, root) == root and not gui.GetWindowText(root).startswith("*")
                and path.resolve() == path and path.stat().st_nlink == 1 and relay.digest(path) != prior
                and relay.digest(source) == original and proof.audio_info(path) == info):
            event["save_verified"] = True
            return
    raise ValueError("Unconfirmed waveform save")
