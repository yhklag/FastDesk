"""Verify editable buffers in owned document panes, including managed child windows."""

import base64
import ctypes
import re
import time

import win32gui as gui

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


def _replace_value(app, bridge, path, view, field, body, expected, steps, event, active, unchanged):
    """Use the existing UIA write operation, scoped to the observed tree signature."""
    import ensemble as e

    _, _, root = app
    title = gui.GetWindowText(root)
    if active() != root or not unchanged():
        raise ValueError("Changed document before value replacement")
    steps.append(event)
    event.update(source_verified=True, value_pattern=True)
    data = base64.b64encode(body.encode()).decode()
    bridge.call(root, f" {field['id']} {view['signature']} write {data}")
    event["actions"].append("replace verified value")

    def verified():
        if active() != root:
            return False
        pane = value_field(bridge.call(root)["rows"], expected)
        current = gui.GetWindowText(root)
        return (pane and pane["id"] == field["id"] and pane["box"] == field["box"]
                and (current == title or trialedit.marked_title(title, current)))

    if not verified() or not unchanged() or active() != root:
        raise ValueError("Unconfirmed value replacement")
    event["buffer_verified"] = True
    if not e.menuview.command(app[1], root, bridge, e.menuview.FILES, e.menuview.SAVE, event):
        e.guarded_input(app, ["ctrl+s"], event)
    else:
        event["actions"].append(event["commands"][-1][1])
    for _ in range(16):
        time.sleep(.08)
        if not unchanged(saved=True):
            raise ValueError("Invalid document path after save")
        raw = path.read_bytes()
        if raw.decode("utf-8-sig").splitlines() != expected:
            continue
        time.sleep(.08)
        if verified() and unchanged(saved=True) and path.read_bytes() == raw:
            event.update(written=True, verified=True, stable_reads=2)
            return True
        break
    raise ValueError("Value save mismatch")


def _text_range(app, bridge, path, source_rows, expected, steps, event, active, unchanged):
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
    for _ in range(16):
        time.sleep(.08)
        if not unchanged(saved=True):
            raise ValueError("Invalid document path after save")
        raw = path.read_bytes()
        if raw.decode("utf-8-sig", errors="replace").splitlines() != expected:
            continue
        time.sleep(.08)
        if unchanged(saved=True) and path.read_bytes() == raw:
            event.update(written=True, verified=True, stable_reads=2)
            return True
        break
    raise ValueError("Document text save mismatch")


def commit(app, bridge, path, source_rows, expected, steps, key):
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

    def locate(w):
        fields = [c for c, cls, _, _ in roam.children(w) if field_kind(cls)
                  and gui.IsChild(w, c) and gui.IsWindowEnabled(c) and gui.IsWindowVisible(c)
                  and roam.pid(c) == proc.pid]
        if len(fields) == 1 and not relay.native.send(fields[0], 2140):  # SCI_GETREADONLY
            return fields[0]

    w = active()
    if not w:
        return False
    event = dict(before=key, method="document_buffer", actions=[], overlay=w != root)
    field = locate(w)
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
            return _replace_value(app, bridge, path, view, pane, body, expected, steps, event, active, unchanged)
        if not body.isascii():
            return False
        if document(rows) and button(rows):
            return _text_range(app, bridge, path, source_rows, expected, steps, event, active, unchanged)
        mode = button(rows, mode=True)
        if not mode or active() != root:
            return False
        e.point(proc, root, *e.seek.center(root, mode))
        event["actions"].append("enter edit mode")
        for _ in range(12):
            time.sleep(.06)
            w = active()
            if w:
                field = locate(w)
                if field:
                    break
        if not field:
            raise ValueError("No confirmed edit buffer after mode transition")
    if not field or not all(line.isascii() for line in expected):
        return False

    def read():
        if (active() != w or locate(w) != field or not safe(path) or not safe(src)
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
    text = "\n".join(expected).encode("ascii")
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
        e.guarded_input(app, ["ctrl+s"], event)
    else:
        raise ValueError("No verified save control on document owner")
    for _ in range(16):
        time.sleep(.08)
        if not safe(path) or active() != w:
            raise ValueError("Unbound save result")
        raw = path.read_bytes()
        if raw == original or raw.decode("utf-8-sig", errors="replace").splitlines() != expected:
            continue
        time.sleep(.08)
        if read() == expected and path.read_bytes() == raw:
            event.update(verified=True, written=True, stable_reads=2)
            return True
        break
    raise ValueError("Buffer saved content mismatch")
