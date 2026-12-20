"""Bound observations and actions to the processes of a private desktop trial."""

import base64
import ctypes
import hashlib
import json
import re
import time
import threading

import native
import vision
import subprocess
from pathlib import Path

import win32api
import win32gui as gui
import win32process


def build(folder):
    framework = Path(win32api.GetWindowsDirectory()) / "Microsoft.NET/Framework64/v4.0.30319"
    exe = folder / "Panel.exe"
    refs = [
        "/r:" + str(framework / "WPF" / (name + ".dll"))
        for name in ("UIAutomationClient", "UIAutomationTypes", "WindowsBase")
    ]
    r = subprocess.run(
        [
            framework / "csc.exe",
            "/nologo",
            "/codepage:65001",
            "/out:" + str(exe),
            "/r:System.Web.Extensions.dll",
            "/r:Accessibility.dll",
            *refs,
            Path(__file__).with_name("Panel.cs"),
        ],
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.PIPE,
        timeout=10,
    )
    if r.returncode:
        raise RuntimeError(r.stdout.decode("gbk", "replace"))
    return exe


class Bridge:
    def __init__(self, exe):
        self.exe = exe
        self.proc = self._start()

    def _start(self):
        return subprocess.Popen(
            [self.exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW
        )

    def call(self, h, args=""):
        pid = win32process.GetWindowThreadProcessId(h)[1]
        if self.proc.poll() is not None:
            self.proc = self._start()
        proc = self.proc
        # A stalled UIA provider can block even after its editor has exited.
        # Cancel that bridge only. Never resend an action with unknown dispatch status.
        expired = threading.Event()

        def interrupt():
            expired.set()
            if proc.poll() is None:
                proc.kill()

        timer = threading.Timer(5, interrupt)
        timer.daemon = True
        timer.start()
        try:
            proc.stdin.write(f"{h} {pid}{args}\n".encode())
            proc.stdin.flush()
            result = json.loads(proc.stdout.readline())
        finally:
            timer.cancel()
            timer.join()
            if expired.is_set():
                proc.wait(timeout=1)
                raise TimeoutError("UI Automation bridge deadline")
        if "error" in result:
            raise RuntimeError(result["error"])
        return result


SAFE = re.compile(r"Save(?: All)?|Done|Next|Prev(?:ious)?|Undo|Redo|保存|全部保存|完成|下一项|上一项", re.I)


def layout(lines):
    """Group OCR cells into visual lines and blocks before giving them to the planner."""
    bands = []
    for item in sorted(lines, key=lambda t: min(p[1] for p in t["box"])):
        x = min(p[0] for p in item["box"])
        y = min(p[1] for p in item["box"])
        h = max(p[1] for p in item["box"]) - y
        if not bands or y - bands[-1][0] > max(5, h * 0.52):
            bands.append([y, h, []])
        bands[-1][2].append((x, item["text"]))
    blocks = []
    prev = None
    for y, h, items in bands:
        if prev is None or y - prev > max(26, h * 2):
            blocks.append([])
        blocks[-1].append([text for x, text in sorted(items)])
        prev = y
    return blocks


def nearby(row, rows):
    x, y, w, h = row["box"]
    labels = []
    for other in rows:
        if other["kind"] != "Text" or not other["name"]:
            continue
        a, b, c, d = other["box"]
        if (0 <= y - b - d <= 24 and x <= a + c and a <= x + w) or (
            0 <= x - a - c <= 60 and b <= y + h and y <= b + d
        ):
            labels.append((abs(x - a) + abs(y - b), other["name"]))
    return min(labels)[1] if labels else ""


def doc_controls(root):
    children = []

    def collect(h, _):
        if not gui.IsWindowVisible(h) or not gui.IsWindowEnabled(h):
            return
        if gui.GetClassName(h).lower() not in ("scintilla", "richedit50w", "richedit20w", "edit"):
            return
        if win32process.GetWindowThreadProcessId(h)[1] != win32process.GetWindowThreadProcessId(root)[1]:
            raise RuntimeError("Unexpected editor owner")
        if gui.GetClassName(h).lower() != "scintilla":
            style = gui.GetWindowLong(h, -16)
            if style & (0x20 | 0x800) or not style & 4:
                return
        children.append(h)

    gui.EnumChildWindows(root, collect, None)
    return children


def menu_id(root, label):
    menu = gui.GetMenu(root)
    selected = []
    if not menu:
        return None
    user = ctypes.windll.user32

    def scan(handle, depth):
        if not handle or depth > 2:
            return
        h = ctypes.c_void_p(handle)
        for i in range(user.GetMenuItemCount(h)):
            buf = ctypes.create_unicode_buffer(256)
            user.GetMenuStringW(h, i, buf, 256, 0x400)
            name = buf.value.split("\t")[0].replace("&", "").strip()
            cmd = user.GetMenuItemID(h, i)
            if cmd == -1:
                scan(gui.GetSubMenu(handle, i), depth + 1)
            elif name == label and 0 < cmd < 65536 and not user.GetMenuState(h, i, 0x400) & 3:
                selected.append(cmd)

    scan(menu, 0)
    return selected[0] if len(selected) == 1 else None


class Window:
    def __init__(self, bridge, proc, root, key, writable):
        self.bridge, self.proc, self.root, self.key = bridge, proc, root, key
        self.writable = writable
        self.visual = []
        self.tree = {}
        self.last = None
        self.paths = {}
        self.check()

    def check(self):
        h = self.root
        if (
            self.proc.poll() is not None
            or win32process.GetWindowThreadProcessId(h)[1] != self.proc.pid
            or not gui.IsWindowVisible(h)
            or not gui.IsWindowEnabled(h)
            or gui.IsIconic(h)
            or gui.GetWindow(h, 6) not in (0, h)
        ):
            raise RuntimeError("Window changed or blocked")

    def observe(self, folder, mark, scan=False):
        self.check()
        result = self.bridge.call(self.root)
        rows = result["rows"]
        self.signature = result["signature"]
        from PIL import ImageGrab

        image = ImageGrab.grab(window=self.root)
        self.check()
        if image.convert("L").getextrema()[1] - image.convert("L").getextrema()[0] < 24:
            raise RuntimeError("Blank window")
        path = folder / (self.key + "-" + mark)
        image.save(path.with_suffix(".png"))
        self.last = hashlib.sha256(image.tobytes()).hexdigest()
        self.tree, self.paths = {}, {}
        fields = []

        def add(row, op, label, value=None, enabled=True):
            ref = self.key + str(len(self.tree) + 1)
            self.tree[ref] = (row, op, label)
            self.paths[ref] = [op, label]
            if value is not None:
                self.paths[ref].append(value[:512])
            if not enabled:
                self.paths[ref].append("disabled")

        for r in rows:
            kind, name = r["kind"], r["name"].strip()
            if kind in ("Edit", "Document"):
                label = nearby(r, rows) or name or kind
                if r["write"] and self.writable:
                    add(r, "write", label, r["text"] or "")
                elif (r["text"] or "").strip() and r["box"][3] > 20:
                    fields.append([label, r["text"][:180]])
            if self.writable and kind == "Button" and r["invoke"] and SAFE.fullmatch(name):
                add(r, "press", name, enabled=r["enabled"])
                if r["help"] and r["help"] != name:
                    self.paths[list(self.tree)[-1]].append(r["help"])
            if r["select"] and kind in ("TreeItem", "ListItem", "TabItem") and name:
                add(r, "select", name)
        if self.writable and not any(t[1] == "write" for t in self.tree.values()):
            for hwnd in doc_controls(self.root):
                size = native.send(hwnd, 14)
                if 0 <= size <= 512:
                    add(
                        {"native": hwnd, "enabled": True},
                        "write",
                        "Document",
                        native.read_value(hwnd, 1024),
                    )
        if scan or not self.tree and not self.visual:
            self.visual = [line for line in vision.recognize(image)["lines"] if line["score"] >= 0.85]
        path.with_suffix(".json").write_text(
            json.dumps(
                dict(tree=rows, ocr=self.visual, controls=self.paths, hash=self.last), ensure_ascii=False
            ),
            "utf8",
        )
        title = re.sub(r"\[.*?\]", "", gui.GetWindowText(self.root))
        self.state = dict(title=self.key + " " + title, fields=fields, controls=self.paths)
        if self.visual:
            self.state["pixels"] = layout(self.visual)
        return self.state

    def expand(self):
        self.check()
        gui.MoveWindow(self.root, 10, 10, 1300, 1250, True)
        time.sleep(0.12)

    def act(self, ref, content, via="auto", hops=0):
        self.check()
        r, op, label = self.tree[ref]
        if not r["enabled"]:
            raise ValueError("disabled")
        if op in ("write", "press") and not self.writable:
            raise ValueError("read only window")
        if op == "write" and (
            not isinstance(content, str)
            or len(content) > 512
            or any(c != "\n" and not c.isprintable() for c in content)
        ):
            raise ValueError("invalid text")
        if op == "press" and not SAFE.fullmatch(label):
            raise ValueError("unsafe button")
        if "native" in r:
            h = r["native"]
            if h not in doc_controls(self.root):
                raise RuntimeError("Editor disappeared")
            # Some document widgets accept their native byte encoding for
            # WM_SETTEXT even though the surrounding window is Unicode.
            for encoding in ("utf-16le", "utf8"):
                if encoding == "utf8" and not content.isascii():
                    continue
                value = content.replace("\n", "\r\n")
                buf = ctypes.create_string_buffer(value.encode(encoding) + b"\0\0\0\0")
                native.send(h, 12, 0, ctypes.addressof(buf))
                if native.read_value(h, 1024).replace("\r\n", "\n") == content:
                    return "WM_SETTEXT/" + encoding
            raise ValueError("Native editor readback mismatch")
        if op == "press" and label in ("Save", "Save All", "保存", "全部保存"):
            cmd = menu_id(self.root, label)
            if cmd:
                native.send(self.root, 273, cmd)
                return "menu"
        if op == "press" and via != "uia":
            if self.bridge.call(self.root)["signature"] != self.signature:
                raise ValueError("Tree changed")
            x, y, w, h = r["box"]
            pt = (x + w // 2, y + h // 2)
            dest = self.root
            for _ in range(6):
                x, y = gui.ScreenToClient(dest, pt)
                bounds = gui.GetClientRect(dest)
                if not 0 <= x < bounds[2] or not 0 <= y < bounds[3]:
                    raise ValueError("Button outside window")
                child = gui.ChildWindowFromPointEx(dest, (x, y), 7)
                if child == dest:
                    break
                if not child or win32process.GetWindowThreadProcessId(child)[1] != self.proc.pid:
                    raise ValueError("Button not found")
                dest = child
            else:
                raise ValueError("Unstable control")
            pos = win32api.MAKELONG(x, y)
            native.send(dest, 513, 1, pos)
            native.send(dest, 514, 0, pos)
            return "client_click"
        if via == "auto" and op == "write" and r["focusable"] and not r["text"] and content.isprintable():
            then = time.perf_counter()
            values = {q["id"]: q["text"] for q in self.bridge.call(self.root)["rows"] if q["write"]}
            if not r["focused"] and any(values.values()):
                return self.act(ref, content, "uia")
            if 0 < hops <= 18:
                for _ in range(hops):
                    native.send(self.root, 256, 9, 0xF0001)
                    native.send(self.root, 257, 9, 0xC00F0001)
                time.sleep(0.02)
            for i in range(19):
                view = self.bridge.call(self.root)
                if values != {q["id"]: q["text"] for q in view["rows"] if q["write"]}:
                    raise RuntimeError("Text changed during focus navigation")
                if view["rows"][r["id"]]["focused"]:
                    break
                native.send(self.root, 256, 9, 0xF0001)
                native.send(self.root, 257, 9, 0xC00F0001)
                time.sleep(0.008)
            else:
                self.signature = self.bridge.call(self.root)["signature"]
                return self.act(ref, content, "uia")
            focus = time.perf_counter() - then
            view = self.bridge.call(self.root)
            self.signature = view["signature"]
            field = view["rows"][r["id"]]
            if nearby(field, view["rows"]) != label or field["text"]:
                raise ValueError("Target changed during focus search")
            if field["focused"] and field["write"]:
                for c in content:
                    native.send(self.root, 258, ord(c), 1)
                time.sleep(0.04)
                view = self.bridge.call(self.root)
                self.signature = view["signature"]
                now = view["rows"][r["id"]]["text"]
                if now == content:
                    return {"method": "focused", "tabs": hops + i, "focus_ms": round(focus * 1000, 2)}
                if now:
                    raise ValueError("partial write")
        encoded = base64.b64encode(content.encode()).decode() if op == "write" else "-"
        self.bridge.call(self.root, f" {r['id']} {self.signature} {op} {encoded}")
        return "UIA"
