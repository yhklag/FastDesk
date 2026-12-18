"""Reversible in-memory edit on a verified private copy. Never request a save."""

import ctypes
import re
import time


def rejection(title):
    """Explicit negative evidence takes priority over filename matches."""
    if re.search(
        r"\b(?:unsupported (?:file|image|audio|document|format|type)|"
        r"(?:format|type|file|codec) (?:is )?not supported|unknown (?:file )?format)\b"
        r"|不支持.{0,6}(?:格式|类型|文件)|(?:格式|类型|文件).{0,4}不支持",
        title, re.I,
    ):
        return "unsupported"
    if re.search(r"(?<![\w.])read[ -]?only(?![\w.])|只读(?!\.)|唯讀(?!\.)", title, re.I):
        return "readonly"
    if re.search(
        r"\b(?:cannot|can't|could not|failed to|unable to) (?:open|load|read|decode|write|save)\b"
        r"|\b(?:file not found|access denied|error (?:opening|loading|reading))\b"
        r"|(?:^|[ \[(])error(?=$|[ :\])])|无法(?:打开|载入|加载|读取|保存)|"
        r"(?:打开|载入|加载|读取|保存)失败|拒绝访问|文件不存在|(?:^|[ 【（])错误(?:$|[ ：】）])",
        title, re.I,
    ):
        return "error"


def selection_signal(app, path):
    """Look for reversible selection feedback. This alone never proves write access."""
    import ensemble as engine

    name, process, root = app
    if not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", engine.gui.GetWindowText(root), re.I):
        return {}
    if not engine.gui.IsWindowEnabled(root) or engine.target(process, root) != root:
        return {}
    event = dict(actions=[])

    def capture(key):
        engine.guarded_input(app, [key], event)
        time.sleep(0.07)
        if engine.target(process, root) != root or rejection(engine.gui.GetWindowText(root)):
            raise ValueError("Selection probe changed window")
        return engine.roam.render(process, root)

    original = path.read_bytes()
    before = capture("ctrl+home")
    selected = capture("shift+end")
    final = capture("ctrl+home")
    if path.read_bytes() != original:
        raise ValueError("Unexpected disk change during selection")
    changes = engine.frame_delta(before, selected)
    residual = engine.frame_delta(before, final)
    return dict(selection_delta=changes, residual=residual, selection_feedback=bool(
        changes.get("percent", 0) > 0.015 and not residual.get("window_changed")
        and residual.get("percent", 0) < changes["percent"] * 0.25))


def probe(app, rows, path):
    """Only claim a buffer edit after positive change, undo and disk readback."""
    import ensemble as engine

    name, process, root = app
    engine.roam.private_desktop()
    source = path.parent.parent / "inputs" / name
    if path.parent.name != "delivery" or path.name != name:
        raise ValueError("Not a delivery copy")
    for file in (path, source):
        if (file.parent.is_symlink() or file.parent.is_junction() or file.is_symlink()
                or not file.is_file() or file.stat().st_nlink != 1 or file.stat().st_size > 8192):
            raise ValueError("Unsafe probe path")
    original = path.read_bytes()
    if original != source.read_bytes() or engine.lines_for_edit(path) != rows:
        raise ValueError("Stale probe copy")
    engine.relay.active(process, root)
    reason = rejection(engine.gui.GetWindowText(root))
    if reason:
        raise ValueError("Editor rejected file: " + reason)
    result = dict(engine.probe_editor(app, rows), trial="unknown")
    if not result.get("selection"):
        return result

    field = engine.matching_editor(root, rows)
    if not field:
        return result
    send = engine.relay.native.send

    def check_owner():
        if engine.target(process, root) != root or engine.roam.pid(field) != process.pid:
            raise ValueError("Probe editor changed")

    check_owner()
    if send(field, 0xC6):  # EM_CANUNDO: never risk undoing an existing change
        return result
    before = engine.relay.native.read_value(field, 16385)
    initial = send(field, 0xB0)  # EM_GETSEL
    if before.splitlines() != rows or not 0 <= initial < 0xFFFFFFFF:
        return result
    try:
        send(field, 0xB1, 0, 0)  # EM_SETSEL
        if send(field, 0xB0) != 0:
            return result
        check_owner()
        marker = ctypes.create_unicode_buffer(" ")
        send(field, 0xC2, 1, ctypes.addressof(marker))  # EM_REPLACESEL, allow undo
        after = engine.relay.native.read_value(field, 16385)
        if after == before:
            result.update(trial="unchanged", changed=False)
        else:
            check_owner()
            if after != " " + before:
                raise ValueError("Unexpected probe edit")
            send(field, 0xC7)  # EM_UNDO
            if engine.relay.native.read_value(field, 16385) != before:
                raise ValueError("Probe undo not verified")
            result.update(trial="verified", changed=True, undo_verified=True)
    finally:
        check_owner()
        send(field, 0xB1, initial & 65535, initial >> 16)
        if send(field, 0xB0) != initial or path.read_bytes() != original:
            raise ValueError("Probe state not restored")
    return result
