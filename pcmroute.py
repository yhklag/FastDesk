"""Compose verified, native audio edits using lossless frame layouts of a PCM stream."""

import hashlib
import math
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
    elif channels == 2 and "sample_reverse" in available:
        # A half-turn of a raster of interleaved samples reverses both axes of the PCM layout.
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


def raster_pass(path, perform, receipt):
    """Encode one pixel per sample, retaining byte order. Only the editor may permute pixels."""
    import numpy as np
    from PIL import Image

    original = _digest(path)
    info = proof.audio_info(path)
    if (not info or info["channels"] != 1 or info["bits"] != 16
            or not 2 <= info["frames"] <= 2_000_000):
        raise ValueError("Expected a mono PCM view")
    count = info["frames"]
    width = max(2, math.isqrt(count * 5 // 3) // 2 * 2)
    width += count % 2
    height = (count + width - 1) // width
    # A symmetric border keeps every frame in the payload, including odd-length planes.
    height += (width * height - count) % 2
    pad = (width * height - count) // 2
    with wave.open(str(path), "rb") as w:
        params, raw = w.getparams(), w.readframes(count)
    data = np.zeros((width * height, 3), dtype=np.uint8)
    data[pad:pad + count, :2] = np.frombuffer(raw, dtype=np.uint8).reshape(count, 2)
    data[:, 2] = data[:, 0] ^ data[:, 1]
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as folder:
        root = Path(folder)
        src = root / "inputs" / "samples.png"
        dst = root / "delivery" / src.name
        src.parent.mkdir()
        dst.parent.mkdir()
        Image.fromarray(data.reshape(height, width, 3)).save(src)
        baseline = _digest(src)
        shutil.copyfile(src, dst)
        perform(dst, ["half"], receipt)
        if (_digest(src) != baseline or _digest(dst) == baseline or not receipt["actions"]
                or not proof.image_matches(src, dst, ["half"])):
            raise ValueError("Unconfirmed raster permutation")
        with Image.open(dst) as im:
            pixels = np.asarray(im.convert("RGB")).reshape(-1, 3)
        payload = pixels[pad:pad + count, :2].tobytes()
        staged = root / path.name
        with wave.open(str(staged), "wb") as w:
            w.setparams(params)
            w.writeframes(payload)
        if _digest(path) != original or not proof.audio_matches(path, staged, ["reverse"]):
            raise ValueError("Unconfirmed PCM permutation")
        os.replace(staged, path)
        receipt.update(pixel_count=count, raster_verified=True, padding=pad, raster_digest=_digest(dst).hex())


def reverse_planes(path, perform, event):
    """Present each PCM channel separately so reversing time never exchanges channels."""
    import numpy as np

    original = _digest(path)
    info = proof.audio_info(path)
    if (not info or info["bits"] != 16 or info["channels"] not in (1, 2)
            or not 2 <= info["frames"] <= 2_000_000):
        raise ValueError("Unsupported channel layout")
    with wave.open(str(path), "rb") as src:
        params = src.getparams()
        payload = src.readframes(info["frames"])
    samples = np.frombuffer(payload, dtype="<i2").reshape(info["frames"], info["channels"])
    result = np.empty_like(samples)
    event["planes"] = []
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as directory:
        plane = Path(directory) / "channel.wav"
        for index in range(info["channels"]):
            with wave.open(str(plane), "wb") as dest:
                dest.setparams((1, 2, params.framerate, 0, "NONE", ""))
                dest.writeframes(samples[:, index].tobytes())
            receipt = dict(actions=[], channel=index + 1)
            event["planes"].append(receipt)
            raster_pass(plane, perform, receipt)
            event["actions"].extend(receipt["actions"])
            with wave.open(str(plane), "rb") as stream:
                result[:, index] = np.frombuffer(stream.readframes(info["frames"]), dtype="<i2")
        rendered = Path(directory) / "result.wav"
        with wave.open(str(rendered), "wb") as dest:
            dest.setparams(params)
            dest.writeframes(result.tobytes())
        if _digest(path) != original or not proof.audio_matches(path, rendered, ["reverse"]):
            raise ValueError("Unverified channel permutation")
        os.replace(rendered, path)


def _guarded_reverse(path, perform, receipt):
    """Carry each sample as two tagged bytes through an editor that rounds near zero."""
    import numpy as np

    info = proof.audio_info(path)
    if (not info or info["bits"] != 16 or info["channels"] not in (1, 2)
            or not 1 <= info["frames"] * info["channels"] <= 1_000_000):
        raise ValueError("Unsupported PCM transport")
    digest = _digest(path)
    with wave.open(str(path), "rb") as stream:
        params = stream.getparams()
        raw = stream.readframes(info["frames"])
    values = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 2).astype(np.int16)
    # Preserve frame and channel order in both byte planes. Tags identify each
    # plane after a permutation. Leave a 100-unit gap between adjacent codes.
    coded = np.concatenate((values[:, 0] + 1, -values[:, 1] - 1)) * 100
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as folder:
        root = Path(folder)
        source = root / "inputs" / path.name
        target = root / "delivery" / path.name
        source.parent.mkdir()
        target.parent.mkdir()
        with wave.open(str(source), "wb") as stream:
            stream.setparams(params)
            stream.writeframes(coded.astype("<i2").tobytes())
        baseline = _digest(source)
        shutil.copyfile(source, target)
        perform(target, "reverse", receipt)
        if (_digest(source) != baseline or _digest(target) == baseline or not receipt["actions"]
                or proof.audio_info(target) != dict(info, frames=2 * info["frames"])):
            raise ValueError("Unconfirmed PCM transport")
        with wave.open(str(target), "rb") as stream:
            data = np.frombuffer(stream.readframes(2 * info["frames"]), "<i2").astype(np.int32)
        if data.size != coded.size:
            raise ValueError("Missing PCM codes")
        words = np.abs(data)
        decoded = (words + 50) // 100
        errors = np.abs(decoded * 100 - words)
        if (errors.max() > 1 or decoded.min() < 1 or decoded.max() > 256
                or not (data[:len(values)] < 0).all() or not (data[len(values):] > 0).all()):
            raise ValueError("Damaged PCM codes")
        high, low = np.split((decoded - 1).astype(np.uint8), 2)
        staged = root / path.name
        with wave.open(str(staged), "wb") as stream:
            stream.setparams(params)
            stream.writeframes(np.column_stack((low, high)).tobytes())
        if _digest(path) != digest or not proof.audio_matches(path, staged, ["reverse"]):
            raise ValueError("Unverified PCM reversal")
        receipt.update(coded_samples=int(data.size), adjusted_codes=int(np.count_nonzero(errors)),
                       max_code_error=int(errors.max()), decoded_verified=True)
        os.replace(staged, path)


def execute(path, ops, route, perform, event, *, guarded=False):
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
            if guarded and op == "reverse":
                _guarded_reverse(output, perform, receipt)
            else:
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
