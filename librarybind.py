"""Bind one staged WAV in a fresh profile after observing an empty, local audio library."""
import re
import tempfile
import time
from pathlib import Path

import win32gui as gui

import proof
import relay
import roam
import seek


def _private(home):
    roam.private_desktop()
    if (not home.is_absolute() or home.resolve() != home or str(home).startswith("\\\\")
            or home.name != "local" or not home.is_relative_to(root := Path(tempfile.gettempdir()).resolve())
            or not home.relative_to(root).parts[0].startswith("fd-verify-")):
        raise ValueError("Non-private library profile")


def _panel(proc, bridge, home):
    _private(home)
    panels = []
    for h in roam.handles(proc):
        relay.active(proc, h)
        if gui.GetParent(h) or gui.GetWindow(h, 4) or gui.GetClassName(h) == "#32770":
            raise ValueError("Unexpected library modal")
        snap = bridge.call(h)
        rows = [r for r in snap["rows"] if r.get("enabled")]
        if not any(re.fullmatch(r"(?i)(audio|media) library|音频库|媒体库", r["name"]) for r in rows):
            continue
        folders = [Path(r["help"]) for r in rows if r["kind"] == "Text" and r.get("help")
                   and Path(r["help"]).parent == home and Path(r["help"]).name == r["name"]]
        if len(folders) != 1 or not folders[0].is_dir() or folders[0].resolve() != folders[0]:
            raise ValueError("Unconfirmed library path")
        panels.append((h, rows, folders[0], snap["signature"]))
    if len(panels) != 1:
        raise ValueError("No unique audio library")
    return panels[0]


def discover(proc, bridge, home):
    """Return only the observed relative folder name. Relaunch with a new private profile."""
    _, rows, folder, _ = _panel(proc, bridge, home)
    if (any(folder.iterdir()) or any(r["kind"] == "ListItem" for r in rows)
            or not any(re.search(r"(?i)^0 files?\b.*\bWAV\b", r["name"]) for r in rows)):
        raise ValueError("Expected an empty WAV library")
    return folder.name


def _file(home, name, path):
    _private(home)
    folder = home / name
    original = path.parent.parent / "inputs" / path.name
    if (folder.parent != home or not folder.is_dir() or folder.resolve() != folder
            or path.parent.name != "delivery" or not proof.audio_info(path)
            or any(f.resolve() != f or not f.is_file() or f.stat().st_nlink != 1 for f in (original, path))
            or relay.digest(original) != relay.digest(path)):
        raise ValueError("Unverified audio payload")
    return folder / path.name


def seed(home, name, path):
    """Only between creation of a fresh isolated profile and start of its editor."""
    dest = _file(home, name, path)
    if any(dest.parent.iterdir()):
        raise ValueError("Library not empty")
    with dest.open("xb") as f:
        f.write(path.read_bytes())
    if relay.digest(dest) != relay.digest(path):
        raise ValueError("Library copy mismatch")


def bind(proc, bridge, home, name, path, receipt):
    """Require a single imported item, exact selection path, then two independent load labels."""
    import ensemble

    base = _file(home, name, path)

    def fresh():
        w, rows, folder, signature = _panel(proc, bridge, home)
        if (folder != base.parent or list(folder.iterdir()) != [base] or base.resolve() != base
                or base.stat().st_nlink != 1 or relay.digest(base) != relay.digest(path)):
            raise ValueError("Library changed")
        return w, rows, signature

    h, rows, _ = fresh()
    hint, = [r for r in rows if re.search(r"(?i)^1 files?\b.*\bWAV\b", r["name"])]
    item, = [r for r in rows if r["kind"] == "ListItem"]
    x, y, width, height = hint["box"]
    if (abs(item["box"][0] - x) >= width / 10 or not y < item["box"][1] < y + 3 * height
            or not item["select"] or item["selected"]):
        raise ValueError("Unconfirmed list item")
    ensemble.point(proc, h, *seek.center(h, item))
    time.sleep(.24)
    w, rows, signature = fresh()
    selection, = [r for r in rows if r["name"].splitlines()[:1] == [path.name] and r["help"] == str(base)]
    if h != w or not re.search(r"(?i)ready to load", selection["name"]):
        raise ValueError("Library selection changed")
    x, y, width, height = selection["box"]
    buttons = [r for r in rows if r["kind"] == "Button" and r["invoke"]
               and re.fullmatch(r"(?i)load [a-z0-9]", r["name"]) and y + height <= r["box"][1] < y + 3 * height
               and x - 4 <= r["box"][0] < x + width]
    slots = [r["name"][-1] for r in buttons]
    if not slots or len(set(slots)) != len(slots) or "SOURCE " + "/".join(slots) not in hint["name"].upper():
        raise ValueError("Ambiguous load target")
    relay.active(proc, h)
    receipt.update(method="private library", path_verified=True, command=buttons[0]["name"])
    bridge.call(h, " %d %s press AA==" % (buttons[0]["id"], signature))
    time.sleep(.55)
    w, rows, _ = fresh()
    source = "SOURCE " + slots[0]
    if (h != w or not any(r["name"] == source + " | " + path.name for r in rows)
            or not any(r["name"].splitlines()[:1] == [path.name] and source + " READY" in r["name"]
                       and r["help"] == str(base) for r in rows)):
        raise ValueError("Missing loaded source receipt")
    receipt.update(loaded=True, source=source, metadata=proof.audio_info(path))
    return h
