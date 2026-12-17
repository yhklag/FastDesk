"""Bounded search over reviewed Windows menus, ending at a labelled, custom-drawn view."""
import asyncio
import hashlib
import json
import re
import threading
import time
from io import BytesIO

import win32gui as gui
import win32process

import adaptive
import native
import web

PROFILES = web.ROOT / "navigation.json"


def profile(key):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key):
        raise ValueError("Invalid target name")
    spec = json.loads(PROFILES.read_text("utf-8-sig")).get(key)
    if not spec or set(spec) != {"app", "title", "start", "menus", "back", "dialogs", "chart", "views"}:
        raise ValueError("Unknown or incomplete navigation target")
    if not isinstance(spec["menus"], list) or spec["back"] in spec["menus"]:
        raise ValueError("Invalid navigation actions")
    names = [spec["start"], spec["chart"], spec["back"], *spec["menus"],
             *spec["views"], *spec["views"].values(), *spec["dialogs"]]
    for dialog in spec["dialogs"].values():
        names.extend([dialog["text"], dialog["dismiss"]])
    if not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError("Empty name in navigation profile")
    return spec


def one_line(lines, name):
    matches = [line for line in lines if line["text"] == name]
    if len(matches) != 1 or matches[0]["score"] < 0.93:
        raise RuntimeError("Missing, ambiguous or uncertain chart text")
    return matches[0]["box"]


def read_number(lines, label):
    box = one_line(lines, label)
    right = max(x for x, _ in box)
    top, bottom = min(y for _, y in box), max(y for _, y in box)
    nearby = [line for line in lines if min(x for x, _ in line["box"]) > right
              and top <= sum(y for _, y in line["box"]) / 4 <= bottom]
    if (len(nearby) != 1 or nearby[0]["score"] < 0.93 or
            not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]+)?", nearby[0]["text"])):
        raise RuntimeError("No unique, confident number next to the requested label")
    return nearby[0]["text"]


class Navigator:
    def __init__(self, spec, stop):
        self.spec = spec
        self.stop = stop
        self.deadline = time.monotonic() + 18
        self.foreground = gui.GetForegroundWindow()
        self.window = native.Window(spec)
        self.trace = []
        self.ocr_ms = []

    def check(self):
        if self.stop.is_set() or time.monotonic() >= self.deadline:
            raise RuntimeError("Navigation stopped or timed out")
        self.window.check()
        if gui.GetForegroundWindow() != self.foreground:
            raise RuntimeError("Foreground changed. Check state.")

    def observe(self):
        self.check()
        root, pid = self.window.identity
        # Synchronize with the window thread before sampling a partially built menu.
        native.send(root, 0x0000)  # WM_NULL with a bounded timeout
        self.check()
        owned = []

        def collect(hwnd, _):
            if gui.IsWindowVisible(hwnd) and gui.GetWindow(hwnd, 4) == root:  # GW_OWNER
                owned.append(hwnd)

        gui.EnumWindows(collect, None)
        hwnd = root
        if owned:
            if len(owned) != 1 or win32process.GetWindowThreadProcessId(owned[0])[1] != pid:
                raise RuntimeError("Unexpected owned windows")
            hwnd = owned[0]
        labels = tuple(sorted(native.static_labels(hwnd)))
        fields, buttons = native.controls(hwnd, for_capture=True)
        if fields or not gui.IsWindowEnabled(hwnd):
            raise RuntimeError("Unexpected input or blocked window")
        if owned:
            rule = self.spec["dialogs"].get(gui.GetWindowText(hwnd))
            if not rule or labels != (rule["text"],):
                raise RuntimeError("Unapproved dialog. No action taken.")
            kind = "dialog"
        elif buttons or labels:
            kind = "menu"
        else:
            children = []
            gui.EnumChildWindows(hwnd, lambda h, _: children.append(h) if gui.IsWindowVisible(h) else None, None)
            if children:
                raise RuntimeError("Unrecognized child controls")
            kind = "chart"
        return (kind, gui.GetWindowText(hwnd), labels, tuple(sorted(buttons))), buttons

    def press(self, state, buttons, name):
        handle = native.unique(buttons, name)
        current, live = self.observe()
        if current != state or native.unique(live, name) != handle:
            raise RuntimeError("Controls changed before action")
        self.check()
        native.send(handle, 0x00F5)  # BM_CLICK once
        self.trace.append(name)
        until = time.monotonic() + 1.2
        previous = None
        while time.monotonic() < until:
            after = self.observe()
            # Menus can be torn down and rebuilt before their modal notice is shown.
            if after[0] != state and after == previous:
                return after
            previous = after
            time.sleep(0.025)
        raise RuntimeError("No navigation change. Action not repeated.")

    def scan(self, png):
        from vision import recognize
        data = recognize(png)
        self.ocr_ms.append(data["elapsed_ms"])
        if data["truncated"]:
            raise RuntimeError("Incomplete chart text")
        one_line(data["lines"], self.spec["chart"])
        return data["lines"]

    def chart(self, goal):
        from PIL import Image
        root = self.window.hwnd
        png = self.window.capture()
        lines = self.scan(png)
        label = self.spec["views"][goal]
        if any(row["text"] == label for row in lines):
            raise RuntimeError("Result already visible. Cannot confirm a new selection.")
        box = one_line(lines, goal)
        x, y = (sum(axis) // len(box) for axis in zip(*box))
        _, _, width, height = gui.GetClientRect(root)
        with Image.open(BytesIO(png)) as frame:
            if frame.size != (width, height) or not (0 < x < width <= 32767 and 0 < y < height <= 32767):
                raise RuntimeError("Window and chart coordinates differ")
        if self.window.capture() != png or self.observe()[0][0] != "chart":
            raise RuntimeError("Chart changed before selection")
        self.check()
        point = (y << 16) | x
        native.send(root, 0x0201, 1, point)  # WM_LBUTTONDOWN, client coordinates
        native.send(root, 0x0202, 0, point)  # WM_LBUTTONUP
        self.trace.append(goal)
        until = time.monotonic() + 1.2
        while time.monotonic() < until:
            if self.observe()[0][0] != "chart":
                raise RuntimeError("Unexpected surface after selection")
            fresh = self.window.capture()
            if fresh != png:
                result = self.scan(fresh)
                if any(line["text"] == label for line in result):
                    value = read_number(result, label)
                    if self.observe()[0][0] != "chart" or self.window.capture() != fresh:
                        raise RuntimeError("Result changed during readback")
                    self.check()
                    return value
            time.sleep(0.03)
        raise RuntimeError("No fresh chart readback. Selection not repeated.")

    def search(self, goal, prior):
        spec = self.spec
        state, buttons = self.observe()
        if state[0] != "menu" or spec["start"] not in state[2]:
            raise RuntimeError("Expected the registered starting screen")
        path, parents, tried = [], [], set()
        mode = "replay" if prior else "discover"
        while len(self.trace) < 12:
            kind, title, _, _ = state
            if kind == "chart":
                value = self.chart(goal)
                if prior and path != prior:
                    mode = "replanned"
                return value, path, mode
            if kind == "dialog":
                name = spec["dialogs"][title]["dismiss"]
                if (state, name) in tried:
                    raise RuntimeError("Repeated dialog")
            else:
                options = [b for b in buttons if b in spec["menus"] and (state, b) not in tried]
                if options:
                    # A saved path only ranks approved, currently visible options.
                    if mode == "replay" and len(path) < len(prior) and prior[len(path)] in options:
                        name = prior[len(path)]
                    else:
                        if mode == "replay":
                            mode = "replanned"
                        keywords = set(goal + spec["chart"] + spec["views"][goal])
                        name = min(options, key=lambda b: (-len(set(b) & keywords), b))
                    parents.append(state)
                    path.append(name)
                elif parents and spec["back"] in buttons:
                    name = spec["back"]
                    if mode == "replay":
                        mode = "replanned"
                    path.pop()
                    state, buttons = self.press(state, buttons, name)
                    if state != parents.pop():
                        raise RuntimeError("Back did not restore the previous menu")
                    continue
                else:
                    raise RuntimeError("No remaining approved route")
            tried.add((state, name))
            state, buttons = self.press(state, buttons, name)
        raise RuntimeError("Navigation action limit reached")


async def explore(runner, target, goal, expected=None):
    async with runner.lock:
        start = time.perf_counter()
        spec = profile(target)
        if goal not in spec["views"] or (expected is not None and not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]+)?", expected)):
            raise ValueError("Use an approved view and an optional exact numeric result")
        binding = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
        file = adaptive.SAVED / "routes" / (target + ".json")
        if file.is_symlink() or file.resolve().parent != adaptive.SAVED / "routes":
            raise ValueError("Invalid route path")
        prior = []
        if file.exists():
            saved = json.loads(file.read_text("utf-8"))
            if saved["binding"] != binding or not all(b in spec["menus"] for b in saved["route"]):
                raise ValueError("Navigation profile changed. Review the route.")
            prior = saved["route"]
        stop = threading.Event()
        nav = Navigator(spec, stop)
        try:
            async with asyncio.timeout(20):
                value, route, mode = await asyncio.to_thread(nav.search, goal, prior)
        finally:
            stop.set()
        if expected is not None and value != expected:
            raise RuntimeError("Chart result mismatch. Route not saved.")
        save = expected is not None and route != prior
        if save:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps({"binding": binding, "route": route}, ensure_ascii=False, indent=2), "utf-8")
        return {"status": "verified" if expected is not None else "read", "reads": [value],
                "metric": spec["views"][goal], "mode": mode, "saved": save, "actions": nav.trace,
                "ocr_ms": nav.ocr_ms, "elapsed_ms": round(1000 * (time.perf_counter() - start), 2)}
