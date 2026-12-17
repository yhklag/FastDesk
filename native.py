"""Label-based background actions for Win32 and WinForms. No global input."""
import ctypes
import time

import win32gui as gui
import win32process

from desktop import select_windows, static_labels


def controls(hwnd, *, for_capture=False):
    found = {"edit": [], "button": [], "static": []}

    def collect(child, _):
        cls = gui.GetClassName(child).lower()
        kind = cls.split(".")[1] if cls.startswith("windowsforms10.") else cls
        if kind not in found or not gui.IsWindowVisible(child):
            return
        style = gui.GetWindowLong(child, -16)
        if for_capture and kind == "edit" and style & 0x20:
            raise RuntimeError("Sensitive input visible")
        if not gui.IsWindowEnabled(child):
            return
        if kind == "edit" and style & (0x20 | 0x800):  # password, read-only
            return
        if kind == "button" and style & 15 not in (0, 1, 11):
            return
        left, top, right, bottom = gui.GetWindowRect(child)
        name = "" if kind == "edit" else gui.GetWindowText(child).strip()
        found[kind].append((child, name, gui.GetParent(child), left, top, right, bottom))

    gui.EnumChildWindows(hwnd, collect, None)
    fields, buttons = {}, {}
    for edit, _, parent, left, top, _, bottom in found["edit"]:
        labels = [name for _, name, p, _, y, right, y2 in found["static"]
                  if p == parent and name and 0 <= left - right <= 320 and y < bottom and y2 > top]
        if len(labels) == 1:
            fields.setdefault(labels[0].rstrip("：:"), []).append(edit)
    for child, name, *_ in found["button"]:
        if name:
            buttons.setdefault(name, []).append(child)
    return fields, buttons


def unique(mapping, key):
    if len(mapping.get(key, [])) != 1:
        raise RuntimeError("Missing or ambiguous control. No guessed click.")
    return mapping[key][0]


def send(handle, msg, count=0, address=0):
    ok, result = gui.SendMessageTimeout(handle, msg, count, address, 2, 600)
    if not ok:
        raise RuntimeError("Control did not respond. Check state before retrying.")
    return result


def read_value(handle, capacity=1024):
    buf = ctypes.create_unicode_buffer(capacity)
    send(handle, 0x000D, len(buf), ctypes.addressof(buf))  # WM_GETTEXT
    return buf.value


def editor_text(window):
    """Fallback for one visible native document editor when UIA exposes no table."""
    window.check()
    candidates = []

    def collect(handle, _):
        if not gui.IsWindowVisible(handle) or not gui.IsWindowEnabled(handle):
            return
        cls = gui.GetClassName(handle).lower()
        if cls not in ("scintilla", "edit", "richedit20w", "richedit50w"):
            return
        style = gui.GetWindowLong(handle, -16)
        if cls != "scintilla" and style & 0x20:
            raise RuntimeError("Sensitive editor")
        if cls == "scintilla" or style & 4:  # ES_MULTILINE
            candidates.append(handle)

    gui.EnumChildWindows(window.hwnd, collect, None)
    if len(candidates) != 1 or not gui.IsWindowEnabled(window.hwnd):
        raise RuntimeError("Expected one accessible table or visible multiline editor")
    handle = candidates[0]
    if win32process.GetWindowThreadProcessId(handle)[1] != window.identity[1]:
        raise RuntimeError("Foreign editor")
    size = send(handle, 0x000E, 0, 0)  # WM_GETTEXTLENGTH
    if not 1 <= size <= 32768:
        raise RuntimeError("Editor size outside limits")
    text = read_value(handle, size+1)
    if len(text.encode("utf-16-le")) != size*2 or not gui.IsChild(window.hwnd, handle):
        raise RuntimeError("Incomplete editor text")
    window.check()
    return text


class Window:
    def __init__(self, target):
        self.app = target["app"]
        self.title = target["title"]
        self.identity = select_windows(self.app, [self.title])[0]
        self.hwnd = self.identity[0]

    def check(self):
        if select_windows(self.app, [self.title])[0] != self.identity:
            raise RuntimeError("Window identity changed")

    def inspect(self):
        fields, buttons = controls(self.hwnd)
        result = {"fields": list(fields), "buttons": list(buttons),
                  "ambiguous": [k for group in (fields, buttons) for k, v in group.items() if len(v) > 1]}
        self.check()
        return result

    def capture(self):
        from io import BytesIO
        frame = self.capture_frame()
        stream = BytesIO()
        frame.save(stream, "PNG")
        return stream.getvalue()

    def capture_frame(self):
        from PIL import ImageGrab
        # The control tree can be visible before the window has painted its first frame.
        deadline = time.monotonic() + 0.6
        previous = None
        while time.monotonic() < deadline:
            self.check()
            controls(self.hwnd, for_capture=True)
            frame = ImageGrab.grab(window=self.hwnd)
            self.check()
            gray = frame.convert("L")
            low, high = gray.getextrema()
            pixels = gray.tobytes() if high - low >= 32 else None
            if pixels is not None and pixels == previous:
                return frame
            previous = pixels
            time.sleep(0.025)
        raise RuntimeError("No stable, readable window frame")

    def perform(self, inputs, button, stop):
        foreground = gui.GetForegroundWindow()

        def resolve():
            if stop.is_set():
                raise RuntimeError("Stopped")
            self.check()
            if gui.GetForegroundWindow() != foreground:
                raise RuntimeError("Foreground changed. Stopped.")
            fields, buttons = controls(self.hwnd)
            return ({label: unique(fields, label) for label in inputs}, unique(buttons, button))

        fields, action = resolve()
        for label, handle in fields.items():
            if resolve() != (fields, action):
                raise RuntimeError("Controls changed before input")
            value = ctypes.create_unicode_buffer(inputs[label])
            if not send(handle, 0x000C, 0, ctypes.addressof(value)):  # WM_SETTEXT
                raise RuntimeError("Input rejected")
        if resolve() != (fields, action) or any(read_value(h) != inputs[k] for k, h in fields.items()):
            raise RuntimeError("Field verification failed before click")
        before = static_labels(self.hwnd)
        if stop.is_set() or resolve() != (fields, action):
            raise RuntimeError("Stopped before click")
        send(action, 0x00F5)  # BM_CLICK once; the return code does not prove that it worked.
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self.check()
            if gui.GetForegroundWindow() != foreground:
                raise RuntimeError("Foreground changed after click. Check state.")
            changed = [text for text in static_labels(self.hwnd) if text not in before]
            if len(changed) == 1:
                return changed[0]
            if len(changed) > 1:
                raise RuntimeError("Ambiguous result after click")
            time.sleep(0.03)
        raise RuntimeError("No fresh result after click. Check state before retrying.")
