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


def _plane_image(payload, stride, operation="reverse"):
    """Pack each byte lane in time order, leaving coarse luminance as a visual fingerprint."""
    import numpy as np
    from PIL import Image

    count = len(payload)
    if not 2 * stride <= count <= 8_000_000:
        raise ValueError("Unsupported PCM raster size")
    width = max(640, math.isqrt(count * 5 // 3) // 2 * 2)
    height = max(384, (count + width - 1) // width)
    start = (width * height - count) // 2
    data = np.zeros(width * height, dtype=np.uint8)
    planes = np.frombuffer(payload, dtype=np.uint8).reshape(-1, stride).T
    if operation == "swap" and stride == 4:
        # A half-turn exchanges the two channels, with both byte and time order restored.
        planes = np.concatenate((planes[:2], planes[2:][::-1, ::-1]))
    elif operation != "reverse":
        raise ValueError("Unsupported PCM plane mapping")
    data[start:start + count] = planes.ravel()
    # Distinct, low-frequency texture remains visible at different zoom levels.
    size = width // 12, height // 12
    texture = hashlib.shake_256(payload).digest(size[0] * size[1])
    image = Image.frombytes("L", size, texture).resize((width, height), Image.Resampling.BILINEAR)
    levels = np.asarray(image).ravel() & 248
    rgb = np.column_stack((levels | (data >> 5), levels | ((data >> 3) & 3), levels | (data & 7)))
    return Image.fromarray(rgb.reshape(height, width, 3))


def _raster_source(path, png, operation):
    import pcmtools
    import roam

    roam.private_desktop()
    folder = Path(tempfile.gettempdir()).resolve()
    original = path.parent.parent / "inputs" / path.name
    if (not png.is_relative_to(folder) or png.name != "samples.png" or png.parent.name != "delivery"
            or not png.relative_to(folder).parts[0].startswith("fd-verify-") or png.resolve() != png
            or original.samefile(path) or _digest(original) != _digest(path)):
        raise ValueError("Invalid PCM raster workspace")
    head, payload, trailer = pcmtools._split(path)
    stride = proof.audio_info(path)["channels"] * 2
    return head, payload, trailer, stride, _plane_image(payload, stride, operation)


def stage_raster(path, directory, operation="reverse"):
    """Stage a single ordered image without changing the source or delivery WAV."""
    src = directory / "inputs" / "samples.png"
    png = directory / "delivery" / src.name
    *_, image = _raster_source(path, png, operation)
    src.parent.mkdir(parents=True)
    png.parent.mkdir()
    with src.open("xb") as f:
        image.save(f, "PNG")
    with src.open("rb") as f, png.open("xb") as g:
        shutil.copyfileobj(f, g)
    return png


def _check_receipt(event, path, png, audio, source, saved):
    # Direct codec callers may supply just actions. A routed GUI edit must bind the whole chain.
    if "raster" not in event and "matched" not in event:
        return
    receipt = event.get("raster")
    if (event.get("matched") != "pcm_raster" or event.get("window") != path.name
            or event.get("audio_source_digest") != audio.hex() or not isinstance(receipt, dict)
            or receipt.get("window") != png.name or not receipt.get("helper")
            or not isinstance(event.get("actions"), list) or event["actions"] != receipt.get("actions")
            or receipt.get("source_digest") != source.hex() or receipt.get("saved_digest") != saved.hex()
            or receipt.get("pixels_verified") is not True or receipt.get("error")
            or any(receipt.get(k, True) is not True for k in ("written", "save_verified", "source_verified"))):
        raise ValueError("Unbound raster receipt")
    if receipt.get("method") == "native_canvas" and (
            not all(receipt.get(k) for k in ("source_verified", "written", "save_verified"))
            or receipt.get("predicted") != ["half"] or receipt.get("observed") != ["half"]
            or receipt.get("stable_reads") != 2):
        raise ValueError("Unverified native raster effect")


def finish_raster(path, png, event, operation="reverse", *, release_reader=None):
    """Decode a GUI's verified half-turn, putting the byte lanes back in their original slots."""
    import numpy as np
    from PIL import Image

    src = png.parent.parent / "inputs" / png.name
    original = path.parent.parent / "inputs" / path.name
    before = _digest(path)
    head, payload, trailer, stride, expected = _raster_source(path, png, operation)
    digest = _digest(png)
    source_digest = _digest(src)
    _check_receipt(event, path, png, before, source_digest, digest)
    if (not event.get("actions") or source_digest == digest or not proof.image_matches(src, png, ["half"])):
        raise ValueError("Missing verified half-turn")
    with Image.open(src) as source, Image.open(png) as result:
        if source.format != "PNG" or source.size != expected.size or source.convert("RGB").tobytes() != expected.tobytes():
            raise ValueError("Changed PCM raster source")
        pixels = np.asarray(result.convert("RGB")).reshape(-1, 3)
    start = (len(pixels) - len(payload)) // 2
    red, green, blue = pixels[start:start + len(payload)].T
    lanes = ((red & 7) << 5) | ((green & 3) << 3) | (blue & 7)
    # A half-turn reverses the order of the planes as well as the frames within each plane.
    planes = lanes.reshape(stride, -1)
    if operation == "swap":
        planes = np.concatenate((planes[:2], planes[2:][::-1, ::-1]))
    else:
        planes = planes[::-1, :]
    raw = planes.T.tobytes()
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as directory:
        candidate = Path(directory) / path.name
        data = head + raw + trailer
        expected_digest = hashlib.sha256(data).digest()
        candidate.write_bytes(data)
        if expected_digest == before or not proof.audio_matches(original, candidate, [operation]):
            raise ValueError("Unverified raster audio result")
        # A locked delivery may retry only this proven file, never a newly decoded candidate.
        for attempt in range(2):
            _check_receipt(event, path, png, before, source_digest, digest)
            if (_digest(src) != source_digest or _digest(png) != digest or _digest(original) != before
                    or _digest(path) != before or _digest(candidate) != expected_digest):
                raise ValueError("Changed raster audio stage")
            try:
                os.replace(candidate, path)
                break
            except PermissionError as err:
                if attempt or not release_reader or not err.filename2 or Path(err.filename2) != path:
                    raise
                release_reader()
                event["released_reader"] = True
        if _digest(path) != expected_digest or _digest(original) != before:
            raise ValueError("Audio save readback failed")
    event.update(raster_verified=True, raster_digest=digest.hex(), confirmed_audio=[operation],
                 saved_audio_digest=expected_digest.hex(), samples_verified=True, save_verified=True,
                 written=True, frames=len(payload) // stride)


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
