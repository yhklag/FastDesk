"""Read-only Windows text extraction, pinned to one process and exact window titles."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

import psutil
import win32gui as gui
import win32process

DESKTOP = Path(os.environ["APPDATA"]) / "npm/node_modules/agent-desktop/bin/agent-desktop-win32-x64.exe"


def select_windows(app, titles):
    if not app.lower().endswith(".exe") or Path(app).name != app:
        raise ValueError("Use the executable name, without a path")
    if not 1 <= len(titles) <= 8 or len(set(titles)) != len(titles) or not all(titles):
        raise ValueError("Expected 1 to 8 distinct full window titles")
    matches = {title: [] for title in titles}

    def collect(hwnd, _):
        if not gui.IsWindowVisible(hwnd):
            return
        title = gui.GetWindowText(hwnd)
        if title in matches:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if psutil.Process(pid).name().casefold() == app.casefold():
                matches[title].append((hwnd, pid))

    gui.EnumWindows(collect, None)
    if any(len(group) != 1 for group in matches.values()):
        raise RuntimeError("A requested window is missing or ambiguous")
    targets = [group[0] for group in matches.values()]
    if any(gui.IsIconic(h) for h, _ in targets):
        raise RuntimeError("Minimized window")
    if len({pid for _, pid in targets}) != 1:
        raise RuntimeError("The windows must belong to one process")
    return targets


def static_labels(hwnd):
    labels = []

    def collect(child, _):
        cls = gui.GetClassName(child).lower()
        if gui.IsWindowVisible(child) and (cls == "static" or cls.startswith("windowsforms10.static.")):
            text = gui.GetWindowText(child)
            if text:
                labels.append(text)

    gui.EnumChildWindows(hwnd, collect, None)
    return labels


def uia_labels(node):
    if node.get("role") == "statictext" and node.get("name"):
        yield node["name"]
    for child in node.get("children", []):
        yield from uia_labels(child)


def snapshots(app, titles, targets):
    steps = [{"command": "snapshot", "args": {"app": app, "window_id": f"w-{hwnd}", "compact": True}}
             for hwnd, _ in targets]
    with tempfile.TemporaryDirectory(prefix="fd-uia-") as tmp:
        env = dict(os.environ, AGENT_DESKTOP_HOME=str(Path(tmp) / "private"))
        proc = subprocess.run([DESKTOP, "batch", "--stop-on-error", json.dumps(steps)],
                              capture_output=True, timeout=20, env=env,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        response = json.loads(proc.stdout)
        if proc.returncode or not response["ok"]:
            raise RuntimeError("UI Automation batch failed")
        rows = response["data"]["results"]
        if len(rows) != len(steps) or not all(row["ok"] for row in rows):
            raise RuntimeError("UI Automation step failed or skipped")
        results = [row["data"] for row in rows]
        labels = []
        for title, step, data in zip(titles, steps, results, strict=True):
            window = data["window"]
            if (not data["complete"] or window["title"] != title
                    or window["id"] != step["args"]["window_id"]):
                raise RuntimeError("Window changed or snapshot is incomplete")
            labels.append(list(uia_labels(data["tree"])))
        return labels


def read_windows(app, titles, source="static"):
    targets = select_windows(app, titles)
    if source == "static":
        labels = [static_labels(hwnd) for hwnd, _ in targets]
    elif source == "uia":
        labels = snapshots(app, titles, targets)
    else:
        raise ValueError("Unknown text source")
    if select_windows(app, titles) != targets:
        raise RuntimeError("Window identity changed")
    if not all(labels) or sum(len(s) for row in labels for s in row) > 8000:
        raise RuntimeError("No matching labels or too much text. Check source and window.")
    return dict(zip(titles, labels, strict=True))
