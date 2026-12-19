"""Compose verified, native audio edits using lossless frame layouts of a PCM stream."""

import hashlib
import os
import shutil
import tempfile
import wave
from collections import deque
from pathlib import Path

import proof


def plan(ops, channels, available):
    """Search sign, time and stereo permutation parity using only observed effects."""
    if not ops or not set(ops) <= {"reverse", "swap", "invert"}:
        return []
    if "swap" in ops and channels != 2:
        return []
    # Reversing an interleaved stream as individual samples flips time AND channel order.
    edges = [(channels, op, mask) for op, mask in (("reverse", 1), ("swap", 2), ("invert", 4))
             if op in available]
    if channels == 2 and "reverse" in available:
        edges.append((1, "reverse", 3))
    target = sum(1 << i for i, op in enumerate(("reverse", "swap", "invert")) if ops.count(op) % 2)
    queue = deque([(0, [])])
    seen = {0}
    while queue:
        mask, path = queue.popleft()
        if mask == target:
            return path
        for width, op, delta in edges:
            if mask ^ delta not in seen:
                seen.add(mask ^ delta)
                queue.append((mask ^ delta, path + [(width, op)]))
    return []


def _digest(path):
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Unbound PCM stage")
    return hashlib.sha256(path.read_bytes()).digest()


def _layout(source, dest, channels):
    """Copy sample bytes unchanged. Only their grouping into frames may differ."""
    info = proof.audio_info(source)
    if (not info or {channels, info["channels"]} - {1, 2} or info["bits"] != 16
            or dest.exists() or dest.is_symlink() or dest.resolve() != dest):
        raise ValueError("Invalid PCM layout")
    _digest(source)
    count = info["frames"] * info["channels"]
    if count % channels or count > 2_000_000:
        raise ValueError("Incomplete PCM frame or oversized edit")
    with wave.open(str(source), "rb") as stream:
        raw = stream.readframes(info["frames"])
    if len(raw) != count * 2:
        raise ValueError("Truncated PCM")
    with dest.open("xb") as file, wave.open(file, "wb") as stream:
        stream.setparams((channels, 2, info["rate"], 0, "NONE", ""))
        stream.writeframes(raw)
    with wave.open(str(dest), "rb") as stream:
        if stream.readframes(count) != raw:
            raise ValueError("Changed PCM layout payload")


def execute(path, ops, route, perform, event):
    source = path.parent.parent / "inputs" / path.name
    prior = _digest(path)
    if (path.parent.name != "delivery" or source.samefile(path) or _digest(source) != prior
            or not route or path.suffix.lower() != ".wav"):
        raise ValueError("Expected fresh audio copy")
    working = prior
    receipts = event["native_passes"] = []
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as folder:
        current = source
        for i, (channels, op) in enumerate(route):
            if i == 0 and channels == proof.audio_info(source)["channels"]:
                original, output = source, path
            else:
                root = Path(folder) / str(i)
                original = root / "inputs" / path.name
                output = root / "delivery" / path.name
                original.parent.mkdir(parents=True)
                output.parent.mkdir()
                _layout(current, original, channels)
                shutil.copyfile(original, output)
            baseline = _digest(original)
            receipt = dict(channels=channels, effect=op, actions=[])
            receipts.append(receipt)
            perform(output, op, receipt)
            _digest(output)
            if (baseline != _digest(original) or not receipt["actions"]
                    or not proof.audio_matches(original, output, [op])):
                raise ValueError("Unconfirmed native audio effect")
            if output == path:
                working = _digest(output)
            receipt["verified"] = True
            event["actions"].extend(receipt["actions"])
            current = output
        staged = Path(folder) / path.name
        _layout(current, staged, proof.audio_info(source)["channels"])
        if (not proof.audio_matches(source, staged, ops) or _digest(source) != prior
                or _digest(path) != working or _digest(staged) == prior):
            raise ValueError("Unconfirmed composite signal path")
        os.replace(staged, path)
    event.update(confirmed_audio=ops, save_verified=True)
