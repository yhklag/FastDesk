"""Use a GUI's signed numeric transforms on a private, header-free PCM payload."""

import ctypes
import struct
import tempfile
import time
from pathlib import Path

import win32gui as gui

import native
import proof
import relay
import roam
import savesurface


def _plain(path):
    return (path.is_absolute() and not str(path).startswith("\\\\") and ":" not in str(path)[2:]
            and path.resolve() == path and path.is_file() and path.stat().st_nlink == 1
            and 0 < path.stat().st_size <= 12 << 20)


def _split(wav):
    """Require an unambiguous little-endian 16-bit RIFF layout with one data chunk."""
    if wav.parent.name != "delivery" or not _plain(wav):
        raise ValueError("Unbound audio file")
    info = proof.audio_info(wav)
    if not info or info["bits"] != 16 or info["channels"] not in (1, 2):
        raise ValueError("Unsupported PCM precision")
    data = wav.read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE" or int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise ValueError("Unexpected RIFF length")
    start = end = block = 0
    i = 12
    while i + 8 <= len(data):
        key, length = struct.unpack_from("<4sI", data, i)
        i += 8
        if i + length > len(data):
            raise ValueError("Truncated chunk")
        if key == b"fmt ":
            if block or length != 16:
                raise ValueError("Unsupported format chunk")
            codec, channels, rate, speed, block, bits = struct.unpack_from("<HHIIHH", data, i)
            if (codec != 1 or bits != 16 or channels != info["channels"] or rate != info["rate"]
                    or block != 2 * channels or speed != block * rate):
                raise ValueError("Inconsistent PCM descriptor")
        elif key == b"data":
            if start or not block or length != info["frames"] * block:
                raise ValueError("Ambiguous PCM payload")
            start, end = i, i + length
        i += length + (length & 1)
    if i != len(data) or not start:
        raise ValueError("Incomplete PCM layout")
    return data[:start], data[start:end], data[end:]


def _private(path):
    base = Path(tempfile.gettempdir()).resolve()
    return (path.parent.name == "pcm" and path.name == "source.raw" and path.is_relative_to(base)
            and path.relative_to(base).parts[0].startswith("fd-verify-") and path.resolve() == path)


def stage(wav, scratch):
    roam.private_desktop()
    raw = scratch / "source.raw"
    if not _private(raw):
        raise ValueError("Unbound PCM workspace")
    _, samples, _ = _split(wav)
    scratch.mkdir()
    with raw.open("xb") as stream:
        stream.write(samples)
    return raw


def _same(proc, h, raw):
    relay.active(proc, h)
    if (not _private(raw) or not _plain(raw) or not gui.GetWindowText(h).startswith(raw.name + " - ")
            or not any(str(raw).casefold() in label.casefold() for label, _, _ in roam.menus(h))):
        raise ValueError("Lost PCM document binding")


def bind(proc, bridge, raw, item):
    roam.private_desktop()
    for h in roam.handles(proc):
        if not gui.GetWindowText(h).startswith(raw.name + " - "):
            continue
        _same(proc, h, raw)
        rows = bridge.call(h)["rows"]
        labels = [r["name"] for r in rows if r["kind"] == "SplitButton"]
        menus = {s for s, _, _ in roam.menus(h)}
        if f"{raw.stat().st_size} bytes" in labels and {"Edit > Select All", "Tools > Transform", "File > Save"} <= menus:
            item.update(pcm_bytes=raw.stat().st_size, pcm_path_verified=True)
            return h
    raise ValueError("No verified PCM selection surface")


def _pick(dlg, rows, label):
    hits = []
    for c, kind, number, _ in rows:
        if kind != "ComboBox" or not gui.IsWindowEnabled(c):
            continue
        count = native.send(c, 0x146)
        if not 1 <= count <= 64:
            raise ValueError("Unexpected option count")
        for i in range(count):
            if not 0 < native.send(c, 0x149, i) < 128:
                raise ValueError("Invalid format choice")
            text = ctypes.create_unicode_buffer(128)
            native.send(c, 0x148, i, ctypes.addressof(text))
            if text.value.casefold() == label:
                hits.append((c, number, i))
    if len(hits) != 1:
        raise ValueError("Ambiguous numeric transform")
    c, number, i = hits[0]
    native.send(c, 0x14E, i)
    native.send(dlg, 273, number + (1 << 16), c)
    if native.send(c, 0x147) != i:
        raise ValueError("Unconfirmed numeric transform")


def _multiply(proc, h, raw, actions):
    def invoke(title):
        _same(proc, h, raw)
        options = [(label, cmd) for label, cmd, on in relay.menu_paths(proc, h) if label == title and on]
        if len(options) != 1:
            raise ValueError("Missing or ambiguous PCM command")
        relay.dispatch(proc, h, options[0], None)
        actions.append(title)
        time.sleep(.09)

    invoke("Edit > Select All")
    invoke("Tools > Transform")
    windows = [w for w in roam.handles(proc) if gui.GetWindow(w, 4) == h and gui.GetClassName(w) == "#32770"
               and gui.GetWindowText(w) == "Transform"]
    if len(windows) != 1:
        raise ValueError("No unique numeric transform dialog")
    dlg = windows[0]
    rows = roam.children(dlg)

    def button(name):
        hits = [c for c, kind, _, _ in rows if kind == "Button" and gui.GetWindowText(c).replace("&", "") == name]
        if len(hits) != 1:
            raise ValueError("Unexpected transform controls")
        return hits[0]

    _pick(dlg, rows, "multiply")
    _pick(dlg, rows, "signed word")
    inputs = [c for c, kind, _, _ in rows if kind == "Edit" and gui.IsWindowEnabled(c)]
    if len(inputs) != 1 or any(native.send(button(name), 240) for name in ("Big Endian", "Hex")):
        raise ValueError("Unsupported operand format")
    relay.active(proc, dlg)
    roam.replace(inputs[0], "-1")
    confirm = button("Transform")
    if (native.read_value(inputs[0], 8) != "-1" or not gui.IsWindowEnabled(confirm)
            or not gui.IsChild(dlg, confirm) or gui.GetWindow(dlg, 4) != h):
        raise ValueError("Unconfirmed PCM multiplier")
    gui.PostMessage(confirm, 245, 0, 0)
    actions.append("multiply signed words by -1")
    for _ in range(24):
        time.sleep(.06)
        if h in roam.handles(proc) and gui.GetWindowText(h).endswith("*"):
            break
    else:
        raise ValueError("No changed document feedback")
    invoke("File > Save")
    for _ in range(24):
        _same(proc, h, raw)
        if not gui.GetWindowText(h).endswith("*"):
            break
        time.sleep(.06)
    else:
        raise ValueError("No save feedback")
    invoke("File > Close")


def edit(app, bridge, wav, raw, ops, event):
    """Only reassemble bytes saved by the application, with the WAV container unchanged."""
    roam.private_desktop()
    name, proc, h = app
    if name != wav.name or ops != ["invert"] or bind(proc, bridge, raw, {}) != h:
        raise ValueError("Unsupported PCM request")
    header, samples, trailer = _split(wav)
    if raw.read_bytes() != samples:
        raise ValueError("PCM payload changed")
    event.update(method="numeric PCM", predicted_audio=ops)
    _multiply(proc, h, raw, event["actions"])
    if not _plain(raw) or not savesurface._writer_closed(raw):
        raise ValueError("Unconfirmed PCM save")
    saved = raw.read_bytes()
    if len(saved) != len(samples) or saved == samples:
        raise ValueError("Unexpected PCM payload")
    with tempfile.TemporaryDirectory(dir=wav.parent.parent) as folder:
        staged = Path(folder) / wav.name
        staged.write_bytes(header + saved + trailer)
        if (not proof.audio_matches(wav, staged, ops) or not _plain(raw) or saved != raw.read_bytes()
                or _split(wav) != (header, samples, trailer)):
            raise ValueError("Unverified PCM edit")
        staged.replace(wav)
    event.update(samples_verified=True, confirmed_audio=ops, export_verified=True, stable_reads=2)
