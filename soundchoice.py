"""Choose lossless WAV export parameters by inspecting live menu and dropdown state."""

import base64
import re
import tempfile
import time
from pathlib import Path

import win32gui as gui

import proof
import relay
import roam
import soundaction

_FILE = r"Файл|File|文件"
_PROCESS = r"Обработка|Process(?:ing)?|处理"
_SAVE = r"Сохранить|Save|保存"
_AS = r"(?:Сохранить как|Save as|另存为)(?:…|\.\.\.)?"
_OPS = {"reverse": r"Реверс|Reverse(?: audio)?|倒放", "invert": r"Инверсия|Invert(?: polarity)?|反相"}
_FORMAT = r"Формат|Format|格式"
_QUALITY = r"Качество|Quality|Bit depth|质量|位深"
_DEPTH = r"24[ -]?(?:бит|bits?|位)"
_AUDIO = re.compile(r"([\d ]+) (?:Гц|Hz) · (\d+) (?:бит|bits?) · (Стерео|Моно|Stereo|Mono) · \d+:\d\d:\d\d\.\d{3}", re.I)
_COUNT = re.compile(r"([\d ]+) (?:сэмплов|samples)", re.I)


def propose(state, ops, history):
    if history or state.get("view") != "editor" or len(ops) != 1 or ops[0] not in _OPS:
        return False
    items = state.get("items", {}).values()
    text = state.get("text", [])
    return (any(_AUDIO.fullmatch(s) for s in text) and any(_COUNT.fullmatch(s) for s in text)
            and all(sum(bool(re.fullmatch(r"MenuItem (?:" + field + r") @\d+,\d+", s, re.I))
                        for s in items) == 1 for field in (_FILE, _PROCESS)))


def _one(rows, kind, label):
    found = [r for r in rows if r["enabled"] and r["kind"] == kind and re.fullmatch(label, r["name"], re.I)]
    if len(found) != 1:
        raise ValueError("Missing or ambiguous audio control")
    return found[0]


def _document(rows, name, meta, dirty):
    tabs = [r["name"] for r in rows if r["kind"] == "TabItem"]
    words = [r["name"] for r in rows if r["kind"] == "Text"]
    formats = [m for s in words if (m := _AUDIO.fullmatch(s))]
    counts = [m for s in words if (m := _COUNT.fullmatch(s))]
    if tabs != [name + (" •" if dirty else "")] or len(formats) != 1 or len(counts) != 1:
        return False
    rate, depth, channel = formats[0].groups()
    return (int(rate.replace(" ", "")) == meta["rate"] and int(depth) == meta["bits"]
            and (2 if channel.casefold() in ("стерео", "stereo") else 1) == meta["channels"]
            and int(counts[0][1].replace(" ", "")) == meta["frames"])


def _field(rows, path, depth, expanded=False):
    codec = _one(rows, "ComboBox", _FORMAT)
    quality = _one(rows, "ComboBox", _QUALITY)
    edit = _one(rows, "Edit", ".*")
    if (codec["text"] != "WAV" or codec["expandState"] != "Collapsed" or not edit["write"]
            or Path(edit["text"]) != path or quality["text"] != depth
            or quality["expandState"] != ("Expanded" if expanded else "Collapsed")):
        raise ValueError("Changed audio format or destination")
    return edit


def _option(rows, depth):
    choices = [r for r in rows if r["kind"] == "ListItem" and r["enabled"]]
    if [r["name"] for r in choices if r["selected"]] != [depth]:
        raise ValueError("Unconfirmed quality selection")
    return _one(choices, "ListItem", _DEPTH)


def edit(app, bridge, path, ops, event):
    """Verify each GUI operation and reduce only a confirmed high-precision WAV export."""
    import ensemble as engine

    roam.private_desktop()
    name, proc, root = app
    source = path.parent.parent / "inputs" / name
    meta = proof.audio_info(path)
    if (path.name != name or path.parent.name != "delivery" or not meta or meta["bits"] not in (16, 24)
            or proof.audio_info(source) != dict(meta, bits=16) or source.samefile(path)
            or meta["channels"] not in (1, 2) or len(ops) != 1 or ops[0] not in _OPS):
        raise ValueError("Unbound audio export")
    original, prior = relay.digest(source), relay.digest(path)
    event.update(method="audio_quality", confirmed_audio=[])

    def check():
        if (source.resolve() != source or path.resolve() != path or source.stat().st_nlink != 1
                or path.stat().st_nlink != 1 or relay.digest(source) != original or relay.digest(path) != prior):
            raise ValueError("Changed working copy")

    def active():
        # A popup with a drop shadow can be a real menu surface. Ignore only the separate OS shadow.
        windows = [w for w in roam.handles(proc) if gui.GetClassName(w) != "SysShadow"]
        if not windows:
            raise ValueError("Lost audio window")
        return windows[0]

    def tap(w, row):
        if active() != w:
            raise ValueError("Changed menu focus")
        engine.point(proc, w, *engine.seek.center(w, row))
        event["actions"].append(row["name"])
        time.sleep(.16)

    def document(dirty):
        for _ in range(24):
            if active() == root and name.casefold() in gui.GetWindowText(root).casefold():
                rows = bridge.call(root)["rows"]
                if _document(rows, name, meta, dirty):
                    return rows
            time.sleep(.08)
        raise ValueError("Missing audio change receipt")

    def command(rows, menu, action):
        check()
        tap(root, _one(rows, "MenuItem", menu))
        w = active()
        if w == root or not gui.IsWindowEnabled(root):
            raise ValueError("Missing audio menu")
        tap(w, _one(bridge.call(w)["rows"], "MenuItem", action))

    command(document(False), _PROCESS, _OPS[ops[0]])
    dirty = document(True)
    if meta["bits"] == 24:
        command(dirty, _FILE, _SAVE)
        document(False)
        if relay.digest(source) != original or path.resolve() != path or path.stat().st_nlink != 1:
            raise ValueError("Changed save target")
        soundaction.normalize_export(source, path, ops)
    else:
        command(dirty, _FILE, _AS)
        dialog = active()

        def inspect():
            if (gui.IsWindowEnabled(root) or gui.GetWindow(dialog, 4) != root or roam.pid(dialog) != proc.pid
                    or not re.fullmatch(_AS, gui.GetWindowText(dialog), re.I)):
                raise ValueError("Unbound audio picker")
            return bridge.call(dialog)

        rows = inspect()["rows"]
        quality = _one(rows, "ComboBox", _QUALITY)
        before = quality["text"]
        _field(rows, path, before)
        tap(dialog, quality)
        expanded = inspect()["rows"]
        _field(expanded, path, before, True)
        option = _option(expanded, before)
        popup = active()
        live = _option(bridge.call(popup)["rows"], before)
        if popup == dialog or live["box"] != option["box"] or live["name"] != option["name"]:
            raise ValueError("Changed audio options")
        tap(popup, live)
        chosen = live["name"]
        snap = inspect()
        field = _field(snap["rows"], path, chosen)
        event["quality"] = dict(before=before, selected=chosen, verified=True)
        with tempfile.TemporaryDirectory(dir=path.parent.parent) as folder:
            staged = Path(folder) / name
            encoded = base64.b64encode(str(staged).encode()).decode()
            bridge.call(dialog, f" {field['id']} {snap['signature']} write {encoded}")
            rows = inspect()["rows"]
            _field(rows, staged, chosen)
            check()
            if staged.exists() or staged.is_symlink():
                raise ValueError("Unexpected existing export")
            tap(dialog, _one(rows, "Button", _SAVE))
            document(False)
            check()
            if proof.audio_info(staged) != dict(meta, bits=24) or staged.resolve() != staged:
                raise ValueError("Missing requested WAV precision")
            soundaction.normalize_export(source, staged, ops)
            check()
            staged.replace(path)
            event["export_path_verified"] = True
    event.update(save_verified=True, confirmed_audio=list(ops))
