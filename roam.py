"""Observe only newly launched processes on an isolated Windows desktop."""

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import psutil
import win32api
import win32gui as gui
import win32process
import win32service
import win32ui
from PIL import Image

import discovery
import native
import panels
import vision
import visualtools


def private_desktop():
    desktop = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
    if not re.fullmatch(r"FastDesk-[a-f0-9]{32}", win32service.GetUserObjectInformation(desktop, 2)):
        raise RuntimeError("Not a private desktop")


def launch(cache, root, info, source, *, extract=None, library=None):
    private_desktop()
    if info["exe"].lower() in {str(p.info["name"]).lower() for p in psutil.process_iter(["name"])}:
        raise RuntimeError("Already running")
    exe = (extract or discovery.materialize)(cache, info, root)
    root.mkdir(exist_ok=True)
    home = root / "local"
    home.mkdir()
    for name in ("Desktop", "Documents", "Pictures", "Music", "Downloads"):
        (home / name).mkdir()
    if library is not None:
        import librarybind
        librarybind.seed(home, library, source)
    env = {
        k: os.environ[k]
        for k in (
            "WINDIR",
            "SYSTEMROOT",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "COMMONPROGRAMFILES",
            "PROCESSOR_ARCHITECTURE",
            "SYSTEMDRIVE",
            "COMSPEC",
            "PROGRAMDATA",
        )
        if k in os.environ
    }
    env.update({k: str(home) for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA")})
    env.update(
        PATH=os.pathsep.join([str(exe.parent), env["SYSTEMROOT"] + r"\System32", env["SYSTEMROOT"]]),
        LANG="en_US.UTF-8",
        QT_OPENGL="software",
    )
    if info.get("native_surface") and source.suffix.lower() == ".wav":
        for program in ("ffprobe.exe", "ffmpeg.exe"):
            found = shutil.which(program)
            if not found:
                continue
            folder = Path(found).parent
            if (folder.is_absolute() and not str(folder).startswith("\\\\") and folder.resolve() == folder
                    and folder != Path.cwd() and all((folder / f).is_file() and not (folder / f).is_symlink()
                                                     for f in ("ffprobe.exe", "ffmpeg.exe"))):
                env["PATH"] += os.pathsep + str(folder)
                break
    if info.get("canvas"):
        env["PYTHONDONTWRITEBYTECODE"]="1"
        env["PYTHONPYCACHEPREFIX"]=str(home / "pycache")
        env["QT_ACCESSIBILITY"]="1"
        if info.get("native_surface"):
            env["QSG_RHI_BACKEND"] = "d3d11"
            env["QSG_RENDER_LOOP"] = "basic"
        else:
            env["QT_QUICK_BACKEND"]="software"
    return subprocess.Popen(
        [exe, source],
        env=env,
        cwd=exe.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def pid(h):
    return win32process.GetWindowThreadProcessId(h)[1]


def handles(proc):
    wins = []

    def visit(h, _):
        try:
            if (
                gui.IsWindowVisible(h)
                and pid(h) == proc.pid
                and gui.IsWindowEnabled(h)
                and not gui.IsIconic(h)
                and gui.GetClassName(h) not in ("tooltips_class32", "IME", "Shell_InputSwitchTopLevelWindow")
            ):
                x, y, r, b = gui.GetWindowRect(h)
                if r - x > 90 and b - y > 48:
                    wins.append(h)
        except gui.error:
            pass
        return True

    for attempt in range(3):
        wins.clear()
        try:
            ctypes.windll.kernel32.SetLastError(0)
            gui.EnumWindows(visit, None)
            break
        except gui.error as e:
            if e.winerror in (18, 122):
                break
            if e.winerror not in (2, 1400) or attempt == 2:
                raise
            time.sleep(0.04)
    return wins


def active(proc, timeout=7):
    stop = time.monotonic() + timeout
    while proc.poll() is None and time.monotonic() < stop:
        wins = handles(proc)
        if wins:
            return wins[0]
        time.sleep(0.05)
    raise RuntimeError("Missing private window")


def menus(h):
    user = ctypes.windll.user32
    results = []

    def walk(handle, path):
        if not handle or len(path) > 5 or len(results) > 800:
            return
        m = ctypes.c_void_p(handle)
        for i in range(user.GetMenuItemCount(m)):
            s = ctypes.create_unicode_buffer(512)
            user.GetMenuStringW(m, i, s, len(s), 0x400)
            label = s.value.split("\t")[0].replace("&", "").strip().rstrip(".…")
            cmd = user.GetMenuItemID(m, i)
            if cmd == -1:
                walk(gui.GetSubMenu(handle, i), [*path, label])
            elif label and 0 < cmd <= 65535:
                results.append((" > ".join([*path, label]), cmd, not user.GetMenuState(m, i, 0x400) & 3))

    walk(gui.GetMenu(h), [])
    return results


def children(h):
    result = []

    def visit(child, _):
        if gui.IsWindowVisible(child) and pid(child) == pid(h):
            x, y, r, b = gui.GetWindowRect(child)
            x, y = gui.ScreenToClient(h, (x, y))
            w, d = gui.GetClientRect(child)[2:]
            result.append((child, gui.GetClassName(child), gui.GetDlgCtrlID(child), [x, y, w, d]))

    gui.EnumChildWindows(h, visit, None)
    return result


def render(proc, h):
    """Use an initially blank client bitmap. Never fall back to the visible desktop."""
    private_desktop()
    if proc.poll() is not None or pid(h) != proc.pid or not gui.IsWindowVisible(h):
        raise ValueError("Unbound window")
    w, d = gui.GetClientRect(h)[2:]
    if min(w, d) < 1 or w * d > 16000000:
        raise ValueError("Unexpected dimensions")
    handle = gui.GetDC(h)
    dc = win32ui.CreateDCFromHandle(handle)
    local = dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    try:
        bmp.CreateCompatibleBitmap(dc, w, d)
        local.SelectObject(bmp)
        local.FillSolidRect((0, 0, w, d), 0)
        if not ctypes.windll.user32.PrintWindow(ctypes.c_void_p(h), ctypes.c_void_p(local.GetSafeHdc()), 3):
            raise ValueError("Window does not support direct painting")
        if proc.poll() is not None or pid(h) != proc.pid:
            raise ValueError("Changed window")
        return Image.frombytes("RGB", (w, d), bmp.GetBitmapBits(True), "raw", "BGRX")
    finally:
        local.DeleteDC()
        # GetDC returns a borrowed DC. Only the compatible memory DC is ours to delete.
        gui.ReleaseDC(h, handle)
        gui.DeleteObject(bmp.GetHandle())


def inspect(bridge, proc, folder, tag):
    h = active(proc)
    frame = render(proc, h)
    frame.save(folder / (tag + ".png"))
    try:
        rows = bridge.call(h)["rows"]
    except RuntimeError:
        rows = []
    result = dict(
        window=h,
        cls=gui.GetClassName(h),
        title=gui.GetWindowText(h),
        tree=rows,
        children=children(h),
        menus=menus(h),
        fingerprint=hashlib.sha256(frame.tobytes()).hexdigest(),
    )
    (folder / (tag + ".json")).write_text(json.dumps(result, ensure_ascii=False), "utf8")
    return result, frame


def regions(frame):
    """Locate separated chromatic regions on a plain white surface."""
    import cv2
    import numpy as np

    pixels = np.asarray(frame.convert("RGB"))
    white = np.all(pixels > 240, axis=-1).astype("uint8")
    boxes = cv2.connectedComponentsWithStats(white)[2][1:]
    panels = [(x, y, w, h, s) for x, y, w, h, s in boxes if w >= 150 and h >= 120 and s > w * h * 0.65]
    if not panels:
        return [], None
    x, y, w, h, _ = map(int, max(panels, key=lambda b: b[4]))
    hsv = cv2.cvtColor(pixels[y : y + h, x : x + w], cv2.COLOR_RGB2HSV)
    mask = ((hsv[:, :, 1] > 105) & (hsv[:, :, 2] > 100)).astype("uint8")
    n, labels, stats, centers = cv2.connectedComponentsWithStats(mask)
    found = []
    for i in range(1, n):
        a, b, c, d, size = map(int, stats[i])
        if size < 40 or c < 6 or d < 6 or c > 100 or d > 100:
            continue
        hue = float(np.median(hsv[labels == i, 0]))
        color = next(
            label
            for cut, label in (
                (8, "red"),
                (21, "orange"),
                (35, "yellow"),
                (82, "green"),
                (98, "cyan"),
                (132, "blue"),
                (167, "purple"),
                (181, "red"),
            )
            if hue < cut
        )
        shape = "rectangle" if size / (c * d) > 0.92 else "round" if 0.8 < c / d < 1.2 else "object"
        found.append(
            dict(
                color=color,
                shape=shape,
                point=[x + round(float(centers[i, 0])), y + round(float(centers[i, 1]))],
            )
        )
    return sorted(found, key=lambda item: (item["color"], item["point"])), [x, y, w, h]


def gesture(proc, h, p, q):
    if h != active(proc):
        raise RuntimeError("Stale window")
    dest = h
    origin = gui.ClientToScreen(h, tuple(p))
    end = gui.ClientToScreen(h, tuple(q))
    for _ in range(10):
        a = gui.ScreenToClient(dest, origin)
        b = gui.ScreenToClient(dest, end)
        r = gui.GetClientRect(dest)
        if not all(0 <= u < r[2] and 0 <= v < r[3] for u, v in (a, b)):
            raise ValueError("Stroke outside canvas")
        first = gui.ChildWindowFromPointEx(dest, a, 7)
        if first == dest:
            break
        if not first or first != gui.ChildWindowFromPointEx(dest, b, 7) or pid(first) != proc.pid:
            raise ValueError("Ambiguous surface")
        dest = first
    else:
        raise ValueError("Too deep")

    def point(f):
        return win32api.MAKELONG(*[round(x + (y - x) * f) for x, y in zip(a, b)])

    widget = gui.GetClassName(dest)
    native.send(dest, 512, 0, point(0))
    native.send(dest, 513, 1, point(0))
    try:
        steps = max(2, max(abs(a[i] - b[i]) for i in (0, 1)) // 5)
        for step in range(1, steps + 1):
            native.send(dest, 512, 1, point(step / steps))
    finally:
        native.send(dest, 514, 0, point(1))
    return widget


def retrace(proc, h, a, b):
    """Some custom canvases accept a press but discard synthetic move events."""
    n = max(abs(u - v) for u, v in zip(a, b))
    if n > 650:
        raise ValueError("Stroke too long for individual presses")
    for k in range(1, n + 1):
        p = tuple(round(i + (j - i) * k / n) for i, j in zip(a, b))
        gesture(proc, h, p, p)
    return n


def label(s):
    return re.sub(r"\([A-Za-z0-9]\)$", "", s).strip()


def permitted(path):
    parts = list(map(label, path.split(" > ")))
    if len(parts) < 2 or any(not v for v in parts):
        return False
    root = parts[0].lower()
    leaf = parts[-1].lower()
    if root in {"file", "文件", "文档"}:
        if len(parts) == 2 and leaf in {
            "save",
            "save as",
            "save a copy",
            "save copy",
            "保存",
            "另存为",
            "保存副本",
        }:
            return True
        return re.match("utf-?8|unicode|ansi", leaf) and not re.search(
            "load|reload|恢复|重载|default|默认", path, re.I
        )
    if root in {"encoding", "编码"}:
        return bool(re.match("utf-?8|unicode|ansi|convert to utf", leaf))
    return root in {
        "tools",
        "tool",
        "工具",
        "image",
        "图像",
        "edit",
        "编辑",
        "draw",
        "drawing",
        "绘图",
        "colors",
        "颜色",
    } and bool(
        re.fullmatch(
            "pen|pencil|brush|paintbrush|line|straight line|polyline|freehand|undo|redo|"
            "flip horizontal|flip vertical|horizontal flip|vertical flip|invert colors|"
            "铅笔|画笔|笔|直线|线段|撤销|水平翻转|垂直翻转|旋转180度|顺时针旋转90度|逆时针旋转90度|rotate 180.*",
            leaf,
        )
    )


def replace(h, content, *, multiline=False):
    printable=content.replace("\n","").replace("\t","") if multiline else content
    if len(content) > 300 or not printable.isprintable():
        raise ValueError("Plain short fields only")
    for enc in ("utf-16le", "utf8"):
        if enc == "utf8" and not content.isascii():
            break
        buf = ctypes.create_string_buffer(content.encode(enc) + b"\0\0\0\0")
        native.send(h, 12, 0, ctypes.addressof(buf))
        if native.read_value(h, 512) == content:
            return enc
    raise ValueError("Readback mismatch")


def file_edit(h, controls):
    if gui.GetClassName(h) != "#32770":
        return None
    hits = []
    for handle, kind, number, _ in controls:
        if kind == "Edit" and gui.IsWindowEnabled(handle):
            parent = gui.GetParent(handle)
            ids = [number]
            while parent and parent != h:
                ids.append(gui.GetDlgCtrlID(parent))
                parent = gui.GetParent(parent)
            if (
                1152 in ids
                or 1148 in ids
                or number == 1001
                and any(c[1] == "Button" and c[2] == 1 for c in controls)
            ):
                hits.append(handle)
    return hits[0] if len(hits) == 1 else None


def display(s):
    s = re.sub(r"[A-Za-z]:[\\/][^\r\n]+", "(local)", s)
    return s[:110]


class Page:
    def __init__(self, bridge, proc, key, work, tag, report, outputs=()):
        self.outputs = {
            path
            for path in outputs
            if Path(path).suffix.lower() == Path(key).suffix.lower() and not (work / path).exists()
        }
        self.report = report
        self.bridge, self.proc, self.key, self.work, self.tag = bridge, proc, key, work, tag
        self.last_menu = ""
        self.new_file = None
        self.saving = False
        self.root = None
        self.revisions = 0
        self.icons = {}
        self.probe = False
        self.group_layout = None
        self.tools = {}
        self.tool_state = None

    def read(self):
        self.revisions += 1
        obs, frame = inspect(self.bridge, self.proc, self.report, f"{self.tag}-{self.revisions}")
        self.h = obs["window"]
        self.fingerprint = obs["fingerprint"]
        self.controls = {}
        self.items = {}
        self.values = {}
        self.features, self.canvas = regions(frame)
        self.frame = frame

        def register(kind, obj, label):
            ref = self.tag + kind[0] + str(len(self.controls) + 1)
            self.controls[ref] = (kind, obj)
            self.items[ref] = label

        target = file_edit(self.h, obs["children"])
        if target and self.saving:
            register("destination", target, "file name")
        elif obs["menus"] or self.h == self.root:
            self.root = self.h
            for path, cmd, enabled in obs["menus"]:
                if not self.outputs and re.search(r"as$|copy$|另存为|保存副本", path, re.I):
                    continue
                if permitted(path):
                    register("menu", (path, cmd), path)
            docs = panels.doc_controls(self.h)
            if docs:
                self.features, self.canvas = [], None
            if len(docs) == 1 and native.send(docs[0], 14) <= 300:
                register("write", docs[0], "document")
                self.values[self.tag + "text"] = native.read_value(docs[0], 512)
            if self.new_file and self.new_file.exists():
                for ref, name in list(self.items.items()):
                    if re.search(r"as$|copy$|另存为|保存副本", name, re.I):
                        del self.controls[ref], self.items[ref]
            if self.canvas and self.features:
                boxes = [r[3] for r in obs["children"]]
                palette = visualtools.swatches(frame, boxes)
                groups = list(visualtools.groups(frame, boxes))
                if groups and not self.probe:
                    register("inspect", None, "inspect unlabeled drawing tools locally")
                if self.probe and self.group_layout != groups:
                    self.group_layout = groups
                    tools = {}
                    for group in groups:
                        tiles = visualtools.drawing_tiles(frame, group)
                        if tiles:
                            tools = visualtools.identify(frame, tiles, self.icons)
                            break
                    self.tools = tools
                for name, point in self.tools.items():
                    register("tool", point, "drawing tool " + name)
                for name, point in palette.items():
                    register("color", point, "color " + name)
        popup = self.h != self.root
        if popup:
            notices = " ".join(r["name"] for r in obs["tree"] if r["kind"] == "Text")
            encoding = bool(
                re.search("编码|encoding", self.last_menu, re.I)
                and re.search("编码|encoding", notices, re.I)
                and re.search("utf", self.last_menu, re.I)
                and not re.search("overwrite|覆盖|delete|删除", notices, re.I)
            )
            for handle, kind, idx, _ in obs["children"]:
                if kind.lower() == "button" and gui.IsWindowEnabled(handle):
                    text = label(gui.GetWindowText(handle).replace("&", "")).lower()
                    if text in ("yes", "是") and encoding:
                        register("button", handle, "confirm encoding Yes")
                    if (
                        text in ("ok", "确定")
                        and self.saving
                        and str(self.work / self.key).lower() in obs["title"].lower()
                    ):
                        register("button", handle, "confirm format OK")
                    if text in ("保存", "save") and target or text in ("cancel", "取消", "no", "否"):
                        register("button", handle, text)
            if (
                not self.controls
                and self.root
                and self.root != self.h
                and re.search(r"save.*as|另存为", obs["title"], re.I)
            ):
                register("dismiss", self.h, "Cancel unsupported Save As")
            fmt = Path(self.key).suffix[1:]
            output_options = self.saving and re.fullmatch(
                re.escape(fmt) + r"\s*(?:选项|options|settings)", obs["title"].strip(), re.I
            )
            if not self.controls and (
                output_options
                or re.fullmatch(r".{0,12}(?:主题|语言|theme|language).{0,12}", obs["title"].strip(), re.I)
            ):
                for line in vision.recognize(frame)["lines"]:
                    if line["score"] < 0.9 or line["text"].strip().lower() not in ("ok", "确定", "完成"):
                        continue
                    points = line["box"]
                    point = tuple(sum(p[i] for p in points) // len(points) for i in (0, 1))
                    hits = [
                        r
                        for r in obs["children"]
                        if r[3][0] <= point[0] < r[3][0] + r[3][2]
                        and r[3][1] <= point[1] < r[3][1] + r[3][3]
                        and 36 < r[3][2] < 200
                        and 16 < r[3][3] < 80
                    ]
                    if len(hits) == 1:
                        register(
                            "visual",
                            point,
                            "confirm format OK" if output_options else "accept default appearance OK",
                        )
        if self.canvas and not popup:
            for color in sorted({p["color"] for p in self.features}):
                self.values[self.tag + color] = str(sum(p["color"] == color for p in self.features))
        ids = {}
        anchors = {}
        for p in self.features:
            base = self.tag + p["color"] + p["shape"]
            ids[base] = ids.get(base, 0) + 1
            anchors[base + str(ids[base])] = p
        self.state = dict(
            source=self.key,
            window=display(obs["title"]),
            popup=popup,
            controls=self.items,
            values=self.values,
            canvas=self.canvas,
            anchors=anchors if not popup else {},
        )
        if target and self.saving:
            self.state["allowed_filenames"] = sorted(self.outputs)
        if self.new_file and self.new_file.exists():
            self.state["destination"] = self.new_file.name
        if self.tool_state:
            self.state["selected"] = self.tool_state
        if popup:
            self.state["labels"] = [
                display(r["name"]) for r in obs["tree"] if r["kind"] == "Button" and r["hwnd"]
            ][:12]
        return self.state

    def act(self, ref, arg):
        h = self.h
        if active(self.proc) != h:
            raise ValueError("Window changed")
        kind, obj = self.controls[ref]
        if kind == "inspect":
            self.probe = True
            return "inspect icons"
        if kind in ("tool", "color"):
            live = render(self.proc, h)
            x, y = obj
            area = x - 3, y - 3, x + 4, y + 4
            if live.crop(area).tobytes() != self.frame.crop(area).tobytes():
                raise ValueError("Icon changed")
            gesture(self.proc, h, obj, obj)
            self.tool_state = (self.tool_state or {}) | {kind: self.items[ref]}
            return self.items[ref]
        if kind == "menu":
            path, cmd = obj
            if not permitted(path) or (path, cmd) not in [(s, c) for s, c, e in menus(h) if e]:
                raise ValueError("Menu changed")
            if self.outputs and label(path.split(" > ")[-1]).lower() in ("save", "保存"):
                if (
                    not self.new_file
                    or not self.new_file.exists()
                    or self.new_file.name not in gui.GetWindowText(h)
                ):
                    raise ValueError("Original protected, use requested destination")
            if re.search("save|存", path, re.I):
                self.saving = True
            self.last_menu = path
            gui.PostMessage(h, 273, cmd, 0)
            return path
        if kind == "dismiss" and h != self.root:
            gui.PostMessage(h, 16, 0, 0)
            return "dismissed dialog"
        if kind == "visual":
            return "OCR " + gesture(self.proc, h, obj, obj)
        if not gui.IsChild(h, obj) or pid(obj) != self.proc.pid:
            raise ValueError("Child changed")
        if kind == "write":
            if panels.doc_controls(h) != [obj]:
                raise ValueError("Editor changed")
            return replace(obj, arg)
        if kind == "destination":
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}\.(?:txt|png|bmp|csv)", arg) or os.path.isreserved(arg):
                raise ValueError("Invalid output")
            path = self.work / arg
            if arg not in self.outputs or path.exists() or file_edit(h, children(h)) != obj:
                raise ValueError("Occupied or ambiguous")
            replace(obj, str(path))
            self.new_file = path
            return "name verified"
        if kind == "button":
            if (
                self.items[ref] == "confirm format OK"
                and str(self.work / self.key).lower() not in gui.GetWindowText(h).lower()
            ):
                raise ValueError("Destination changed")
            if self.items[ref] in ("保存", "save"):
                field = file_edit(h, children(h))
                if (
                    not self.new_file
                    or self.new_file.exists()
                    or not field
                    or native.read_value(field, 512) != str(self.new_file)
                ):
                    raise ValueError("Unverified destination")
                self.saving = False
            gui.PostMessage(obj, 245, 0, 0)
            return "pressed"
        raise ValueError("Action not granted")
