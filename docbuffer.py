"""Verify editable buffers in owned document panes, including managed child windows."""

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


def commit(app, bridge, path, source_rows, expected, steps, key):
    """Inspect the current editor. No keystroke or file write without an exact source readback."""
    import ensemble as e

    n, proc, root = app
    src = path.parent.parent / "inputs" / n
    if not e.bounded_rows(expected, source_rows) or not all(line.isascii() for line in expected):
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
        mode = button(bridge.call(root)["rows"], mode=True)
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
    if not field:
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
