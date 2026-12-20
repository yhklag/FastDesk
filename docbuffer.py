"""Verify editable buffers in owned document panes, including managed child windows."""

import base64
import ctypes
import re
import time

import win32gui as gui

import buffercommit
import relay
import roam
import trialedit


def button(rows, mode=False):
    label = (r"(?:编辑模式|切换到编辑模式|edit mode|switch to edit mode|enable editing)"
             if mode else r"(?:保存|save|enregistrer|speichern|guardar|salva)")
    hits = [r for r in rows if r["kind"] == "Button" and r.get("enabled")
            and re.fullmatch(label + r"(?:\s*[\[(](?:F\d{1,2}|ctrl\+s)[\])])?", r["name"].strip(), re.I)]
    return hits[0] if len(hits) == 1 else None


def field_kind(kind):
    return bool(re.fullmatch(r"(?i)(?:scintilla|windowsforms\d+\.scintilla\.app\.[\w.]+)", kind))


def document(rows):
    docs = [r for r in rows if r["kind"] == "Document" and r.get("enabled") and r.get("focusable")]
    return docs[0] if len(docs) == 1 else None


def value_field(rows, lines):
    """Only a single focused, writable pane with the entire expected text is eligible."""
    matches = [r for r in rows if r["kind"] in ("Edit", "Document") and r.get("enabled")
               and r.get("focusable") and r.get("write") and isinstance(r.get("text"), str)
               and r["text"].splitlines() == lines]
    if len(matches) == 1 and matches[0].get("focused"):
        return matches[0]


def save_receipt(rows, filename):
    """A receipt for this document, not a prompt to overwrite, save or discard it."""
    messages = [r for r in rows if r["kind"] == "Text" and r["name"].strip()]
    if len(messages) != 1 or not re.fullmatch(
            re.escape(filename) + r"\s*(?:(?:(?:is|was|has been)\s+)?(?:successfully\s+)?saved"
            r"(?:\s+successfully)?|已(?:成功)?保存|保存成功)[.!。！]?", messages[0]["name"].strip(), re.I):
        return None
    def title_control(r):
        box, message = r.get("box"), messages[0].get("box")
        return (box and message and box[1] + box[3] <= message[1]
                and re.fullmatch(r"(?i)最小化|最大化|还原|关闭|minimize|maximize|restore|close", r["name"]))

    buttons = [r for r in rows if r["kind"] == "Button" and not title_control(r)]
    if (len(buttons) == 1 and buttons[0].get("enabled") and buttons[0].get("invoke")
            and buttons[0]["name"].strip().casefold() in ("ok", "确定", "知道了")
            and not any(r["kind"] in ("Edit", "Document", "CheckBox", "RadioButton", "ComboBox", "Hyperlink")
                        for r in rows)):
        return buttons[0]


def _notice_point(h, rows, ok):
    """Only a single unobscured button drawn directly on the owned modal."""
    x, y, w, height = ok["box"]
    left, top = gui.ScreenToClient(h, (x, y))
    width, bottom = gui.GetClientRect(h)[2:]
    if left < 0 or top < 0 or min(w, height) < 8 or left + w > width or top + height > bottom:
        return False
    u, v = x + w // 2, y + height // 2
    for r in rows:
        if r is ok:
            continue
        a, b, c, d = r["box"]
        if a <= u < a + c and b <= v < b + d:
            return False
    return gui.ChildWindowFromPointEx(h, (left + w // 2, top + height // 2), 0) == h


def _resume_saved(app, bridge, event, on_disk):
    """Recover through an owned confirmation only after the expected bytes were seen."""
    name, proc, root = app
    if proc.poll() is not None or not gui.IsWindow(root) or roam.pid(root) != proc.pid:
        raise ValueError("Editor exited after save")
    if gui.IsWindowEnabled(root):
        return
    dialogs = roam.handles(proc)
    if len(dialogs) != 1 or gui.GetWindow(dialogs[0], 4) != root:
        raise ValueError("Unowned save dialog")
    h = dialogs[0]
    relay.active(proc, h)
    view = bridge.call(h)
    ok = save_receipt(view["rows"], name)
    if (not ok or gui.IsWindowEnabled(root) or gui.GetWindow(h, 4) != root
            or roam.handles(proc) != [h] or not on_disk()):
        raise ValueError("Unconfirmed save notice")
    if _notice_point(h, view["rows"], ok):
        fresh = bridge.call(h)
        if (fresh["signature"] != view["signature"] or save_receipt(fresh["rows"], name) != ok
                or not _notice_point(h, view["rows"], ok) or gui.IsWindowEnabled(root)
                or gui.GetWindow(h, 4) != root or roam.handles(proc) != [h] or not on_disk()):
            raise ValueError("Changed save notice")
        relay.tap(proc, h, ok)
        event["notice_tap"] = True
    else:
        bridge.call(h, f" {ok['id']} {view['signature']} press AA==")
    event["actions"].append("acknowledge saved document")
    event["dismissed_notice"] = True
    for _ in range(14):
        time.sleep(.06)
        if gui.IsWindowEnabled(root) and roam.handles(proc) == [root]:
            relay.active(proc, root)
            event["resumed_save"] = True
            return
    raise ValueError("Lost owner after save notice")


def select_all(rows):
    buttons = [r for r in rows if r["kind"] == "Button" and r.get("enabled") and r.get("invoke")
               and re.fullmatch(r"(?i)(?:select all|全选)(?:\s*[\[(]ctrl\+a[\])])?", r["name"].strip())]
    return buttons[0] if len(buttons) == 1 else None


def _range_entry(app, bridge, view, field, body, event, active, unchanged):
    """Replace a confirmed full selection in an isolated, windowless multiline editor."""
    import ensemble as e

    if ("range_rejected" in event.get("learned_recovery", ()) or field.get("hwnd") != 0
            or field["kind"] != "Edit" or "\n" not in field["text"] or not body or not body[0].isprintable()
            or any(ord(c) > 0xffff or not (c.isprintable() or c in "\n\t") for c in body)):
        return False
    control = select_all(view["rows"])
    if not control or not button(view["rows"]):
        return False
    _, proc, root = app
    roam.private_desktop()

    def guard():
        if active() != root or e.focus_child(proc, root) != root or not unchanged():
            raise ValueError("Changed selection target")

    def selection(snapshot):
        guard()
        return bridge.call(root, f" {field['id']} {snapshot['signature']} selection")

    scope = selection(view)
    if not scope.get("supported"):
        return False
    if not scope["whole"]:
        guard()
        if bridge.call(root)["signature"] != view["signature"]:
            raise ValueError("Changed select control")
        e.point(proc, root, *e.seek.center(root, control))
        event["actions"].append("select all")
        guard()
        current = bridge.call(root)
        if value_field(current["rows"], field["text"].splitlines()) != field:
            raise ValueError("Changed selection field")
        if not selection(current).get("whole"):
            event["range_rejected"] = True
            raise ValueError("Unconfirmed full selection")
    event.update(full_selection=True, prefix_checks=0)

    def confirm(prefix):
        guard()
        rows = bridge.call(root)["rows"]
        panes = [r for r in rows if r["id"] == field["id"] and r["kind"] == field["kind"]
                 and r["box"] == field["box"] and r.get("hwnd") == 0 and r.get("enabled")
                 and r.get("write") and r.get("focused") and r.get("focusable")]
        if len(panes) != 1:
            raise ValueError("Lost selection field")
        if not isinstance(panes[0].get("text"), str) or panes[0]["text"].replace("\r\n", "\n") != prefix:
            event["range_rejected"] = True
            raise ValueError("Unconfirmed selection input")
        event["prefix_checks"] += 1

    # A dispatched character is never retried. Check that the first one displaced the whole source.
    guard()
    event["actions"].append("type into verified selection")
    for i, char in enumerate(body):
        if i and (char in "\n\t" or i % 32 == 0):
            confirm(body[:i])
        if e.focus_child(proc, root) != root:
            raise ValueError("Changed input focus")
        if char == "\n":
            relay.native.send(root, 256, 13, 0x1C0001)
            relay.native.send(root, 257, 13, 0xC01C0001)
        else:
            relay.native.send(root, 258, ord(char), 1)
        if not i or char in "\n\t":
            confirm(body[:i + 1])
    confirm(body)
    event["range_input"] = True
    return True


def _write_signature(path, prior, expected):
    """A newly plausible file length warrants waiting, never accepting the output."""
    try:
        current = path.stat()
    except OSError:
        return None
    if (not current.st_ino or prior.st_dev != current.st_dev or current.st_nlink != 1
            or current.st_mtime_ns <= prior.st_mtime_ns or not current.st_size):
        return None
    size = sum(len(line.encode("utf8")) for line in expected)
    if any(current.st_size == size + bom + width * breaks
           for width in (1, 2) for bom in (0, 3) for breaks in (len(expected) - 1, len(expected))):
        return current.st_ino, current.st_mtime_ns, current.st_size


def _verify_saved(path, expected, event, bound, *, confirm=None, resume=None, original=None, prior=None):
    """Retry only delivery reads. Any denial invalidates the current pair of samples."""
    class Blocked(Exception):
        pass

    limit = 10 if "read_denied" in event.get("learned_recovery", ()) else 5

    candidate = None

    def sample(phase):
        nonlocal limit, candidate
        if not bound():
            raise ValueError("Unbound save result")
        if event.get("write_progress") and _write_signature(path, prior, expected) != candidate:
            raise ValueError("Changed save result")
        try:
            data = path.read_bytes()
        except PermissionError:
            count = event.get("read_denials", 0) + 1
            event.update(read_denials=count, denied_phase=phase)
            # Some editors replace the file atomically. Require a stable post-save identity.
            if limit < 10 and prior is not None and event.get("source_verified") and event.get("buffer_verified"):
                if count == 1:
                    candidate = _write_signature(path, prior, expected)
                elif count >= limit and candidate and _write_signature(path, prior, expected) == candidate:
                    event["write_progress"] = True
                    limit = 10
            if count >= limit:
                event["read_exhausted"] = True
                raise ValueError("Saved output read access denied") from None
            raise Blocked from None
        if event.get("write_progress") and _write_signature(path, prior, expected) != candidate:
            raise ValueError("Changed save result")
        return data

    for _ in range(16):
        time.sleep(.08)
        try:
            raw = sample("initial")
            try:
                if raw == original or raw.decode("utf-8-sig").splitlines() != expected:
                    continue
            except UnicodeDecodeError:
                # The writer may have flushed only part of a multibyte character.
                continue
            time.sleep(.08)
            if resume and not event.get("resumed_save"):
                resume(lambda: sample("notice") == raw)
            if (confirm and not confirm()) or sample("confirm") != raw:
                break
            event.update(written=True, verified=True, stable_reads=2)
            return True
        except Blocked:
            continue
    raise ValueError("Document saved content mismatch")


def _replace_value(app, bridge, path, view, field, body, expected, steps, event, active, unchanged, prior=None):
    """Use a verified selection when available, otherwise the bound UIA value operation."""
    import ensemble as e

    _, _, root = app
    title = gui.GetWindowText(root)
    if active() != root or not unchanged():
        raise ValueError("Changed document before value replacement")
    steps.append(event)
    event["source_verified"] = True
    started = time.perf_counter()
    if not _range_entry(app, bridge, view, field, body, event, active, unchanged):
        if active() != root or not unchanged():
            raise ValueError("Lost value target")
        event["value_pattern"] = True
        data = base64.b64encode(body.encode()).decode()
        bridge.call(root, f" {field['id']} {view['signature']} write {data}")
        event["actions"].append("replace verified value")
    event["entry_ms"] = round((time.perf_counter() - started) * 1000, 1)

    def verified(expected_button=None):
        if active() != root:
            return False
        rows = bridge.call(root)["rows"]
        if expected_button and button(rows) != expected_button:
            return False
        pane = value_field(rows, expected)
        current = gui.GetWindowText(root)
        return (pane and pane["id"] == field["id"] and pane["box"] == field["box"]
                and (current == title or trialedit.marked_title(title, current)))

    if not verified() or not unchanged() or active() != root:
        if event.get("range_input"):
            raise ValueError("Changed selection target after input")
        raise ValueError("Unconfirmed value replacement")
    event["buffer_verified"] = True
    # A previously interrupted menu save warrants looking for an independent toolbar control.
    alternative = button(view["rows"]) if "lost_after_save" in event.get("learned_recovery", ()) else None
    if alternative and alternative.get("invoke"):
        if not verified(alternative) or not unchanged() or active() != root:
            raise ValueError("Changed toolbar save control")
        e.point(app[1], root, *e.seek.center(root, alternative))
        event["actions"].append("press save")
        event["alternate_save"] = True
    elif not e.menuview.command(app[1], root, bridge, e.menuview.FILES, e.menuview.SAVE, event):
        e.guarded_input(app, ["ctrl+s"], event)
    else:
        event["actions"].append(event["commands"][-1][1])
    return _verify_saved(path, expected, event, lambda: unchanged(saved=True), confirm=verified, prior=prior,
                         resume=lambda stable: _resume_saved(app, bridge, event, stable))


def _text_range(app, bridge, path, source_rows, expected, steps, event, active, unchanged, prior=None):
    """Use a managed document's selection API when it does not expose an edit HWND."""
    import ensemble as e

    _, proc, root = app

    def inspect():
        if active() != root or not unchanged():
            raise ValueError("Lost document binding")
        view = bridge.call(root)
        doc = document(view["rows"])
        save = button(view["rows"])
        if not doc or not save or not save.get("invoke"):
            return None
        return f" {doc['id']} {view['signature']}", f" {save['id']} {view['signature']} press"

    pair = inspect()
    if not pair:
        return False
    ref, _ = pair
    body = bridge.call(root, ref + " document")["text"]
    if body.splitlines() != source_rows or not unchanged() or active() != root:
        raise ValueError("Document text does not match source")
    selection = bridge.call(root, ref + " selectdoc " + base64.b64encode(body.encode()).decode())
    if not selection["focused"] or selection["text"] != body or e.focus_child(proc, root) != root:
        raise ValueError("Unconfirmed document selection")
    steps.append(event)
    event.update(source_verified=True, text_range=True)
    event["actions"].append("select verified document")
    # WPF processes text composition between messages. Give a reopened document
    # more time to settle after focus, selection and each submitted character.
    relaxed = any(s.get("mismatch") for s in steps[:-1])
    time.sleep(.12)
    def focused():
        doc = document(bridge.call(root)["rows"])
        if not doc or not doc.get("focused"):
            raise ValueError("Document focus changed")

    for i, line in enumerate(expected):
        if active() != root or not unchanged() or e.focus_child(proc, root) != root:
            raise ValueError("Changed text range target")
        if i:
            focused()
            e.keyboard(proc, root, "enter")
        for pos, ch in enumerate(line):
            if pos % 64 == 0 and active() != root:
                raise ValueError("Document focus changed")
            if ch == "\t":
                e.keyboard(proc, root, "tab")
                focused()
            else:
                encoded = ch.encode("utf-16-le")
                for j in range(0, len(encoded), 2):
                    relay.native.send(root, 258, int.from_bytes(encoded[j:j+2], "little"), 1)
                time.sleep(.014 if relaxed else .005)
        time.sleep(.08)
    event["actions"].append("type checked rows")
    for _ in range(5):
        ref, save = inspect() or (None, None)
        if not ref:
            raise ValueError("Lost document binding")
        received = bridge.call(root, ref + " document")["text"].splitlines()
        if received == expected:
            break
        time.sleep(.09)
    else:
        event["mismatch"] = dict(rows=len(received), chars=sum(map(len, received)),
                                 first=next((i for i, pair in enumerate(zip(received, expected))
                                             if pair[0] != pair[1]), min(len(received), len(expected))))
        raise ValueError("Unconfirmed document text")
    event["buffer_verified"] = True
    if active() != root or not unchanged():
        raise ValueError("Stale document before save")
    bridge.call(root, save)
    event["actions"].append("press save")

    # An owned notice about formatting can follow a successful plain-text save.
    def bound():
        return (unchanged(saved=True) and proc.poll() is None and gui.IsWindow(root)
                and roam.pid(root) == proc.pid and (not gui.IsWindowEnabled(root) or active() == root))

    return _verify_saved(path, expected, event, bound, prior=prior)


def commit(app, bridge, path, source_rows, expected, steps, key, locate=None, strategies=()):
    """Inspect the current editor. No keystroke or file write without an exact source readback."""
    import ensemble as e

    n, proc, root = app
    src = path.parent.parent / "inputs" / n
    if not e.bounded_rows(expected, source_rows):
        return False
    roam.private_desktop()

    def safe(f):
        return f.is_file() and f.resolve() == f and f.stat().st_nlink == 1 and f.stat().st_size <= 16384

    if (path.parent.name != "delivery" or path.name != n or not safe(path) or not safe(src)
            or path.samefile(src) or path.read_bytes() != src.read_bytes() or e.lines_for_edit(src) != source_rows):
        raise ValueError("Changed input before buffer discovery")
    original = src.read_bytes()
    prior = path.stat()

    def active():
        relay.active(proc, root)
        title = gui.GetWindowText(root)
        if (not gui.IsWindowEnabled(root) or trialedit.rejection(title)
                or not re.search(r"(?<![\w.])" + re.escape(n) + r"(?![\w.])", title, re.I)
                or (re.search(r"[A-Za-z]:[\\/]|\\\\", title) and not e.bound_copy(title, path))):
            return None
        w = e.target(proc, root)
        if w != root and (gui.GetWindow(w, 4) != root or gui.GetClassName(w) == "#32770"
                          or gui.GetWindowText(w) or not gui.IsWindowEnabled(w)
                          or set(e.present(proc)) != {w, root}):
            return None
        return w

    def find_field(w):
        fields = [c for c, cls, _, _ in roam.children(w) if field_kind(cls)
                  and gui.IsChild(w, c) and gui.IsWindowEnabled(c) and gui.IsWindowVisible(c)
                  and roam.pid(c) == proc.pid]
        if len(fields) == 1 and not relay.native.send(fields[0], 2140):  # SCI_GETREADONLY
            return fields[0]

    w = active()
    if not w:
        return False
    event = dict(before=key, method="document_buffer", actions=[], overlay=w != root)
    if strategies:
        event["learned_recovery"] = sorted(strategies)
    field = find_field(w)
    if not field and w == root:
        if e.matching_editor(root, source_rows):
            return False
        def unchanged(saved=False):
            return (safe(src) and safe(path) and src.read_bytes() == original
                    and (saved or path.read_bytes() == original))

        view = bridge.call(root)
        rows = view["rows"]
        pane = value_field(rows, source_rows)
        body = "\n".join(expected)
        if pane and len(body.encode("utf-16-le")) <= 1024:
            return _replace_value(app, bridge, path, view, pane, body, expected, steps, event, active, unchanged, prior)
        if not body.isascii():
            return False
        if document(rows) and button(rows):
            return _text_range(app, bridge, path, source_rows, expected, steps, event, active, unchanged, prior)
        mode = button(rows, mode=True)
        if not mode or active() != root:
            return False
        e.point(proc, root, *e.seek.center(root, mode))
        event["actions"].append("enter edit mode")
        for _ in range(12):
            time.sleep(.06)
            w = active()
            if w:
                field = find_field(w)
                if field:
                    break
        if not field:
            raise ValueError("No confirmed edit buffer after mode transition")
    if not field or (not all(line.isascii() for line in expected) and relay.native.send(field, 2137) != 65001):
        return False

    def read():
        if (active() != w or find_field(w) != field or not safe(path) or not safe(src)
                or src.read_bytes() != original):
            raise ValueError("Lost document pane binding")
        return relay.native.read_value(field, 16385).splitlines()

    def options():
        save = button(bridge.call(root)["rows"])
        menu = trialedit.save_command(relay.menu_paths(proc, root)) if gui.GetMenu(root) else None
        return save, menu

    if read() != source_rows or path.read_bytes() != original:
        raise ValueError("Document buffer does not match supplied input")
    steps.append(event)
    event["source_verified"] = True
    event["predicted"] = dict(rows=len(expected), file="same name")
    text = "\n".join(expected).encode("utf-8")
    payload = ctypes.create_string_buffer(text, len(text) * 2 + 4)
    relay.native.send(field, 0xB1, 0, 0x7FFFFFFF)
    if read() != source_rows or path.read_bytes() != original:
        raise ValueError("Selection changed buffer or file")
    relay.native.send(field, 0xC2, 1, ctypes.addressof(payload))
    event["actions"].append("replace verified document")
    if read() != expected:
        raise ValueError("Unconfirmed buffer edit")
    event["buffer_verified"] = True
    save, menu = options()
    if read() != expected:
        raise ValueError("Stale editor content")
    if path.read_bytes() != original:
        event["actions"].append("inspect automatic save")
    elif menu:
        relay.dispatch(proc, root, menu, bridge)
        event["actions"].append(menu[0])
    elif save:
        fresh = button(bridge.call(root)["rows"])
        if (not fresh or fresh["box"] != save["box"] or fresh["name"] != save["name"]
                or active() != w or not safe(path) or path.read_bytes() != original):
            raise ValueError("Changed save control or document")
        e.point(proc, root, *e.seek.center(root, fresh))
        event["actions"].append("press save")
    elif w == root:
        def confirm():
            return read() == expected and path.read_bytes() == original
        if not buffercommit.save(app, bridge, field, event, confirm, path=path, locate=locate):
            if "shortcut_rejected" in strategies:
                raise ValueError("Prior shortcut did not save this buffer")
            e.guarded_input(app, ["ctrl+s"], event)
    else:
        raise ValueError("No verified save control on document owner")

    def bound():
        return safe(path) and safe(src) and src.read_bytes() == original and active() == w

    return _verify_saved(path, expected, event, bound, confirm=lambda: read() == expected, original=original, prior=prior)
