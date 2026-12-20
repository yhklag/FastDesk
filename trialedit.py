"""Probe input behavior, then verify edits to a private working copy."""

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


def selection_restored(changes, residual):
    if changes.get("percent", 0) <= 0.015 or residual.get("window_changed"):
        return False
    if residual.get("percent", 0) < changes["percent"] * 0.25:
        return True
    # A navigation tree or clock may refresh outside the selected text.
    x0, y0, x1, y1 = changes["rect"]
    u0, v0, u1, v1 = residual["rect"]
    return u1 < x0 or u0 > x1 or v1 < y0 or v0 > y1


def focused_frame(image, root, focus):
    """Measure the editing client, excluding unrelated toolbar and status messages."""
    import win32gui as gui

    if root == focus:
        return image
    left, top = gui.ScreenToClient(root, gui.ClientToScreen(focus, (0, 0)))
    w, h = gui.GetClientRect(focus)[2:]
    box = (max(left, 0), max(top, 0), min(left + w, image.width), min(top + h, image.height))
    if box[2] <= box[0] or box[3] <= box[1]:
        raise ValueError("Invisible editor focus")
    return image.crop(box)


def selection_signal(app, path):
    """Look for reversible selection feedback. This alone never proves write access."""
    import ensemble as engine

    name, process, root = app
    if not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", engine.gui.GetWindowText(root), re.I):
        return {}
    if not engine.gui.IsWindowEnabled(root) or engine.target(process, root) != root:
        return {}
    event = dict(actions=[])

    focus = engine.focus_child(process, root)

    def capture(key):
        engine.guarded_input(app, [key], event)
        time.sleep(0.07)
        if engine.target(process, root) != root or rejection(engine.gui.GetWindowText(root)):
            raise ValueError("Selection probe changed window")
        if engine.focus_child(process, root) != focus:
            raise ValueError("Selection probe lost focus")
        return focused_frame(engine.roam.render(process, root), root, focus)

    original = path.read_bytes()
    before = capture("ctrl+home")
    selected = capture("shift+end")
    final = capture("ctrl+home")
    if path.read_bytes() != original:
        raise ValueError("Unexpected disk change during selection")
    changes = engine.frame_delta(before, selected)
    residual = engine.frame_delta(before, final)
    result = dict(selection_delta=changes, residual=residual, selection_feedback=selection_restored(changes, residual))
    # Refreshes can swamp a short first line. Re-probe a larger selection on the same focused copy.
    if (not result["selection_feedback"] and changes.get("percent") and residual.get("percent")
            and not residual.get("window_changed") and not changes.get("window_changed")):
        before = capture("ctrl+home")
        selected = capture("ctrl+a")
        final = capture("ctrl+home")
        if path.read_bytes() != original:
            raise ValueError("Unexpected disk change during selection")
        changes = engine.frame_delta(before, selected)
        residual = engine.frame_delta(before, final)
        result.update(retry_delta=changes, retry_residual=residual,
                      selection_feedback=selection_restored(changes, residual))
    return result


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
            # Some controls implement WM_UNDO but ignore EM_UNDO. Retry only
            # when our exact insertion remains and a new undo entry exists.
            if engine.relay.native.read_value(field, 16385) == after and send(field, 0xC6):
                check_owner()
                if path.read_bytes() != original or engine.relay.native.read_value(field, 16385) != after:
                    raise ValueError("Unstable probe state")
                send(field, 0x304)  # WM_UNDO
                result["undo_retry"] = "WM_UNDO"
            if engine.relay.native.read_value(field, 16385) != before:
                raise ValueError("Probe undo not verified")
            result.update(trial="verified", changed=True, undo_verified=True)
    finally:
        check_owner()
        send(field, 0xB1, initial & 65535, initial >> 16)
        if send(field, 0xB0) != initial or path.read_bytes() != original:
            raise ValueError("Probe state not restored")
    return result


def _extra_breaks(actual, expected):
    return len(expected) > 1 and actual[::2] == expected and actual[1::2] == [""] * (len(expected) - 1)


def _missing_breaks(actual, expected):
    return 0 < len(actual) < len(expected) and "".join(actual) == "".join(expected)


def type_keys(app, focus, body, verify):
    """Use the target layout's text keys only. Never synthesize Ctrl/Alt or system input."""
    import ensemble as engine
    import win32api
    import win32process

    _, p, root = app
    engine.roam.private_desktop()
    tid, pid = win32process.GetWindowThreadProcessId(focus)
    if pid != p.pid or focus == root:
        raise ValueError("Unknown input control")
    user = ctypes.windll.user32
    layout = ctypes.c_void_p(user.GetKeyboardLayout(tid))
    keys = []
    allowed = {32, *range(48, 58), *range(65, 91), *range(186, 193), *range(219, 224)}
    for ch in body:
        code = 13 if ch == "\n" else user.VkKeyScanExW(ord(ch), layout)
        if ch != "\n" and (not ch.isascii() or not ch.isprintable() or not 0 <= code < 512
                or (code & 255) not in allowed):
            raise ValueError("Unsupported text key")
        keys.append(code)
    me = win32api.GetCurrentThreadId()
    if not user.AttachThreadInput(me, tid, True):
        raise ValueError("Cannot attach input")
    old = (ctypes.c_ubyte * 256)()
    try:
        user.GetKeyboardState(old)
        previous = None
        for i, code in enumerate(keys):
            shift = code >> 8
            if previous != shift or i % 28 == 0:
                if previous is not None:
                    time.sleep(0.022)
                verify()
                if engine.focus_child(p, root) != focus:
                    raise ValueError("Changed keyboard focus")
                state = (ctypes.c_ubyte * 256)()
                state[16] = state[160] = 128 if shift else 0
                if not user.SetKeyboardState(state):
                    raise ValueError("Keyboard state rejected")
                previous = shift
            vk = code & 255
            bits = (user.MapVirtualKeyW(vk, 0) << 16) | 1
            engine.gui.PostMessage(focus, 256, vk, bits)
            engine.gui.PostMessage(focus, 257, vk, ctypes.c_int(bits | 0xC0000000).value)
            time.sleep(0.041 if vk == 13 else 0.008)
        time.sleep(0.09)
    finally:
        user.SetKeyboardState(old)
        user.AttachThreadInput(me, tid, False)


def save_command(paths):
    """Accept a single enabled in-place save, never Save As or Save All."""
    hits = [(name, cmd) for name, cmd, enabled in paths if enabled
            and type(cmd) is int and 0 < cmd <= 65535
            and re.sub(r"\s*\([a-z]\)(?= > |$)", "", name.casefold()) in (
                "file > save", "文件 > 保存", "fichier > enregistrer",
                "datei > speichern", "archivo > guardar", "file > salva")]
    return hits[0] if len(hits) == 1 else None


def marked_title(before, after):
    """A single modification mark may be inside the filename's brackets."""
    return (after.count("*") == 1 and (
        after.strip(" *") == before.strip()
        or re.sub(r"\s*\*(?=\])", "", after) == before))


def try_native(app, state, rows, expected, path, steps):
    """Replace only after visual selection feedback. Accept only stable disk readback."""
    import ensemble as engine

    name, proc, root = app
    engine.roam.private_desktop()
    source = path.parent.parent / "inputs" / name
    if path.name != name or path.parent.name != "delivery" or state[0] != root:
        raise ValueError("Unbound native target")
    if (not expected or len("\n".join(expected)) > 2048 or any(
            not ch.isprintable() and ch != "\t" for line in expected for ch in line)):
        return False

    def validate():
        for file in (source, path):
            if (file.parent.is_symlink() or file.parent.is_junction() or file.is_symlink()
                    or not file.is_file() or file.stat().st_nlink != 1 or file.stat().st_size > 16384):
                raise ValueError("Unsafe native target")
        title = engine.gui.GetWindowText(root)
        if state[3].get("layout_keys") and not engine.bound_copy(title, path):
            raise ValueError("Native path binding lost")
        if (engine.target(proc, root) != root or rejection(title)
                or not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", title, re.I)):
            raise ValueError("Native focus or filename changed")

    if not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", engine.gui.GetWindowText(root), re.I):
        return False
    validate()
    original = source.read_bytes()
    if path.read_bytes() != original or engine.lines_for_edit(path) != rows:
        raise ValueError("Stale native copy")
    initial_title = engine.gui.GetWindowText(root)
    preferred = state[3].get("prefer_soft_break")
    separators = ("shift+enter", "enter") if preferred else ("enter", "shift+enter")
    slower = False
    for turn, enter in enumerate(separators):
        if slower:
            enter = separators[0]
        event = dict(before=state[3]["key"], actions=[], method="native", separator=enter)
        if slower:
            event["strategy"] = "paced line boundaries"
        steps.append(event)

        def key(k):
            engine.guarded_input(app, [k], event)

        def frame():
            time.sleep(0.055)
            validate()
            if engine.focus_child(proc, root) != focus:
                raise ValueError("Changed editor focus")
            return focused_frame(engine.roam.render(proc, root), root, focus)

        focus = engine.focus_child(proc, root)
        shortcuts = ("ctrl+a", "ctrl+shift+end")
        if state[3].get("alternative_selection"):
            shortcuts = shortcuts[::-1]
            event["strategy"] = "alternate selection from prior failure"
        for select in shortcuts:
            key("ctrl+home")
            initial = frame()
            key(select)
            selected = frame()
            delta = engine.frame_delta(initial, selected)
            if delta.get("percent", 0) > 0.015 and delta["rect"][2] - delta["rect"][0] >= 10:
                event["selection_delta"] = delta
                break
        else:
            event["selection_unconfirmed"] = True
            key("ctrl+home")
            if turn == 0:
                return False
            raise ValueError("Lost selection on retry")

        use_keys = state[3].get("layout_keys") and all(s.isascii() and "\t" not in s for s in expected)
        tab_key = (focus != root and state[3].get("probe", {}).get("selection_feedback")
                   and any("\t" in s for s in expected) and engine.gui.GetMenu(root))
        if use_keys:
            event.update(strategy="keyboard layout", layout_keys=True)
            type_keys(app, focus, "\n".join(expected), validate)
        for index, line in enumerate(() if use_keys else expected):
            if index:
                time.sleep(0.09 if slower else 0.012)
                key(enter)
                if slower:
                    time.sleep(0.06)
            body = line.encode("utf-16-le")
            for j in range(0, len(body), 2):
                if j % 96 == 0:
                    validate()
                    if engine.focus_child(proc, root) != focus:
                        raise ValueError("Native input focus changed")
                unit = int.from_bytes(body[j:j+2], "little")
                if unit == 9 and tab_key:
                    # Custom native panes can discard WM_CHAR for tabs. Verify the key stayed in the pane.
                    key("tab")
                    if engine.focus_child(proc, root) != focus:
                        raise ValueError("Tab moved focus away from document")
                    continue
                engine.gui.PostMessage(focus, 258, unit, 1)
        event["actions"].append("type checked rows")
        time.sleep(0.09)
        validate()
        if engine.focus_child(proc, root) != focus:
            raise ValueError("Lost focus before save")
        event["buffer_delta"] = engine.frame_delta(selected, frame())
        if not event["buffer_delta"].get("percent"):
            raise ValueError("No visible buffer response")
        if engine.focus_child(proc, root) != focus:
            raise ValueError("Changed focus after buffer check")
        # A newly dirty document may expose a real Save command but no Ctrl+S accelerator.
        title = engine.gui.GetWindowText(root)
        menu = None
        if not turn and "*" not in initial_title and "*" in title:
            if (not marked_title(initial_title, title)
                    or (re.search(r"[\\/]", title) and not engine.bound_copy(title, path))):
                raise ValueError("Dirty document binding changed")
            menu = save_command(engine.relay.menu_paths(proc, root))
        if menu:
            validate()
            if (engine.focus_child(proc, root) != focus or engine.gui.GetWindowText(root) != title
                    or path.read_bytes() != original or source.read_bytes() != original):
                raise ValueError("Native menu save target changed")
            engine.relay.dispatch(proc, root, menu, None)
            event["actions"].append(menu[0])
            event["menu_save"] = True
        else:
            key("ctrl+s")
        for _ in range(12):
            time.sleep(0.05)
            validate()
            actual = path.read_text("utf-8-sig").splitlines()
            if actual == expected:
                time.sleep(0.07)
                validate()
                if path.read_text("utf-8-sig").splitlines() == expected:
                    event.update(written=True, verified=True, stable_reads=2)
                    return True
        event.update(mismatch=True, altered=actual != rows, observed_lengths=[len(s) for s in actual[:80]])
        if use_keys:
            raise ValueError("Keyboard input readback mismatch")
        if turn == 0 and _missing_breaks(actual, expected):
            event["reason"] = "missing line breaks"
            slower = True
            continue
        if turn == 0 and _extra_breaks(actual, expected):
            event["reason"] = "extra line breaks"
            continue
        raise ValueError("Native text readback mismatch")
