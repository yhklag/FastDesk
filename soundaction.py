"""Ground edits in the current audio menu and check the resulting undo stack."""

import re


class ProjectRate(ValueError):
    """Detected a non-matching project clock before making any edits."""

    def __init__(self, rate):
        super().__init__("Source and project rates differ")
        self.rate = rate


def single_clip(rows, path):
    """Recognize a sole matching clip even when the caption names a project."""
    import proof

    if path.suffix.lower() != ".wav":
        return False
    labels = [r["name"].strip() for r in rows if r.get("enabled") and r["kind"] == "Text"]
    if not any(re.fullmatch(r"(?i)1 clip", t) for t in labels):
        return False
    if any(re.fullmatch(r"(?i)(?!1 )(?:\d+) (?:tracks?|clips?)", t) for t in labels):
        return False
    records = [m.groups() for t in labels if (m := re.fullmatch(
        r"(.+?)\s*[·•]\s*(\d+):(\d\d)\.(\d{3})", t))]
    if len(records) != 1:
        return False
    name, minutes, seconds, millis = records[0]
    if name.casefold() not in (path.stem.casefold(), path.name.casefold()):
        return False
    info = proof.audio_info(path)
    shown = (int(minutes) * 60 + int(seconds)) * 1000 + int(millis)
    return bool(info and abs(shown - 1000 * info["frames"] / info["rate"]) <= 1)


def _clip_clock(rows):
    rates = {round(float(m[1]) * 1000) for r in rows if r["kind"] == "Text" and r["enabled"]
             and (m := re.fullmatch(r"(?i)(\d+(?:\.\d+)?) kHz\s+stereo", r["name"]))}
    if len(rates) == 1:
        return rates.pop()


def _unique(rows, pattern, kind="Text"):
    hits = [r for r in rows if r["enabled"] and r["kind"] == kind
            and re.fullmatch(pattern, r["name"], re.I)]
    if len(hits) != 1:
        raise ValueError("Expected a unique audio control: " + pattern)
    return hits[0]


def _clip_effect(op):
    return {"reverse": "Reverse", "invert": "Invert Polarity", "swap": "Swap Channels",
            "invert:1": "Invert Left Channel Polarity", "invert:2": "Invert Right Channel Polarity"}[op]


def edit_clip(app, bridge, path, ops, event):
    """Ground processing in a single source clip, then verify a fresh lossless export."""
    import hashlib
    import tempfile
    import time
    from pathlib import Path

    import ensemble as engine
    import proof
    import relay
    import roam
    import win32api
    import win32gui as gui

    roam.private_desktop()
    name, proc, root = app
    meta = proof.audio_info(path)
    if (not meta or meta["channels"] != 2 or meta["bits"] != 16 or name != path.name
            or not path.is_absolute() or path.parent.name != "delivery" or path.parent.is_symlink()
            or path.parent.is_junction() or path.stat().st_nlink != 1):
        raise ValueError("Unbound stereo PCM")
    proof.audio_ops(ops, 2)
    digest = hashlib.sha256(path.read_bytes()).digest()

    def current(h):
        relay.active(proc, h)
        if engine.target(proc, root) != h:
            raise ValueError("Audio document changed")
        return bridge.call(h)["rows"]

    def document():
        rows = current(root)
        if not single_clip(rows, path) or not any(r["name"] == "No selection" for r in rows):
            raise ValueError("Missing sole audio clip or selection changed")
        return rows

    def tap(h, row):
        if engine.target(proc, root) != h:
            raise ValueError("Audio menu changed")
        relay.tap(proc, h, row)
        event["actions"].append(row["name"])
        time.sleep(.135)

    def popup(parent):
        for _ in range(25):
            wins = engine.present(proc)
            if wins and wins[0] != parent and wins[0] != root and not gui.GetWindowText(wins[0]):
                return wins[0]
            time.sleep(.03)
        raise ValueError("No audio options")

    def submenu(menu, row, expected):
        # Some submenus collapse while OCR runs. Reopen only if the bitmap is identical.
        tap(menu, row)
        w = popup(menu)
        image = roam.render(proc, w)
        with engine.lock:
            hits = [(x, y) for text, x, y in engine.ocr(image) if text.casefold() == expected.casefold()]
        if len(hits) != 1:
            raise ValueError("Unverified channel effect")
        if engine.target(proc, root) == menu:
            tap(menu, _unique(current(menu), re.escape(row["name"])))
            w = popup(menu)
        frame = roam.render(proc, w)
        if frame.size != image.size or frame.tobytes() != image.tobytes():
            raise ValueError("Channel popup changed")
        x, y = gui.ClientToScreen(w, hits[0])
        tap(w, dict(name=expected, box=[x, y, 1, 1]))

    rows = document()
    rate = _clip_clock(rows)
    if not rate or rate not in (44100, 48000, 96000):
        raise ValueError("No verified stereo clock")
    if rate != meta["rate"]:
        raise ProjectRate(rate)
    event.update(method="clip", confirmed_audio=[])
    for op in ops:
        rows = document()
        label = _clip_effect(op)
        status = r"(?:Applied:\s*)?" + re.escape(label)
        if any(re.fullmatch(status, r["name"], re.I) for r in rows):
            raise ValueError("Pre-existing audio effect status")
        event["predicted_audio"] = op
        tap(root, _unique(rows, "Process", "MenuItem"))
        menu = popup(root)
        items = current(menu)
        choice = label if any(r["name"] == label for r in items) else "Channels"
        item = _unique(items, re.escape(choice))
        x, y = engine.seek.center(menu, item)
        width, height = gui.GetClientRect(menu)[2:]
        if y >= height:
            mid = (width // 2, height // 2)
            relay.active(proc, menu)
            gui.PostMessage(menu, 512, 0, win32api.MAKELONG(*mid))
            gui.PostMessage(menu, 522, win32api.MAKELONG(0, -480),
                            win32api.MAKELONG(*gui.ClientToScreen(menu, mid)))
            time.sleep(.19)
            item = _unique(current(menu), re.escape(choice))
        if choice == "Channels":
            submenu(menu, item, label)
        else:
            tap(menu, item)
        for _ in range(15):
            if engine.target(proc, root) == root:
                feedback = document()
                if any(r["kind"] == "Text" and re.fullmatch(status, r["name"], re.I) for r in feedback):
                    break
            time.sleep(.075)
        else:
            raise ValueError("Unconfirmed audio process")
        event["confirmed_audio"].append(op)
    tap(root, _unique(document(), "Export"))
    for _ in range(30):
        wins = engine.present(proc)
        if len(wins) == 1 and gui.GetWindowText(wins[0]).casefold() == "export audio":
            break
        time.sleep(.04)
    else:
        raise ValueError("No audio export settings")
    dialog = wins[0]
    options = current(dialog)
    for pattern, desired in [(r"(?:Peak|Streaming|Podcast|EBU|ATSC).*(?:dBFS|LUFS)", "No Change"),
                             (r"WAV\s*[·•]\s*\d+ bit(?: float)?", "WAV · 16 bit")]:
        if not any(r["name"] == desired for r in options):
            tap(dialog, _unique(options, pattern))
            dropdown = popup(dialog)
            tap(dropdown, _unique(current(dropdown), re.escape(desired)))
            options = current(dialog)
        _unique(options, re.escape(desired))
    checkbox = _unique(options, r"(?:TPDF )?dither", "CheckBox")

    def marked():
        image = roam.render(proc, dialog).convert("L")
        x, y = gui.ScreenToClient(dialog, tuple(checkbox["box"][:2]))
        size = checkbox["box"][3]
        if not (0 < size <= 50 and x >= 0 and y >= 0 and x + size <= image.width and y + size <= image.height):
            raise ValueError("Dither setting outside export dialog")
        pad = size // 4
        low, high = image.crop((x + pad, y + pad, x + size - pad, y + size - pad)).getextrema()
        return high - low > 35

    if marked():
        tap(dialog, checkbox)
        if marked():
            raise ValueError("Cannot verify dither disabled")
    options = current(dialog)
    _unique(options, "No Change")
    _unique(options, "WAV · 16 bit")
    _unique(options, rf"Stereo, {re.escape(format(rate / 1000, 'g'))} kHz\b.*")
    tap(dialog, _unique(options, "Export", "Button"))
    for _ in range(65):
        dialogs = [w for w in roam.handles(proc) if gui.GetClassName(w) == "#32770"
                   and re.fullmatch(r"(?i)export (?:mix|audio)|save as|导出音频|另存为", gui.GetWindowText(w))]
        if len(dialogs) == 1:
            w = dialogs[0]
            entries = roam.children(w)
            field = roam.file_edit(w, entries)
            if field:
                break
        time.sleep(.07)
    else:
        raise ValueError("No save path")
    relay.active(proc, w)
    buttons = [k for k, kind, number, _ in entries if kind == "Button" and number == 1
               and gui.IsWindowEnabled(k) and engine.seek.label(gui.GetWindowText(k)) in
               ("save", "export", "保存", "导出")]
    if len(buttons) != 1 or gui.GetAncestor(w, 3) not in (gui.GetAncestor(root, 3), dialog):
        raise ValueError("Unbound export dialog")
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as temp:
        exported = Path(temp) / path.name
        roam.replace(field, str(exported))
        if relay.native.read_value(field, 512) != str(exported) or roam.pid(buttons[0]) != proc.pid:
            raise ValueError("Unverified audio path")
        relay.active(proc, w)
        gui.PostMessage(buttons[0], 245, 0, 0)
        event["actions"].append("export verified path")
        for _ in range(40):
            if exported.is_file():
                break
            time.sleep(.05)
        if not engine.completed_save(proof.audio_matches, path, exported, ops):
            raise ValueError("Exported samples differ")
        if (exported.stat().st_nlink != 1 or exported.is_symlink() or path.is_symlink()
                or path.stat().st_nlink != 1 or hashlib.sha256(path.read_bytes()).digest() != digest):
            raise ValueError("Changed audio copy")
        exported.replace(path)
        event["export_verified"] = True


def operation(path):
    """Only allow unambiguous whole-signal effects. Never admit a plugin submenu."""
    match = re.fullmatch(r"(?:audio|process|effects?|edit|音频|效果|处理|编辑) > (.+)", path, re.I)
    if match:
        leaf = match[1].casefold()
        if leaf in ("invert", "invert phase", "invert polarity", "反相", "反转极性"):
            return "invert"
        if leaf in ("reverse", "reverse audio", "倒放", "反向"):
            return "reverse"
        if leaf in ("channel swap", "swap channels", "swap stereo channels", "交换声道", "交换左右声道"):
            return "swap"


def _menus(state):
    return {k: v[8:] for k, v in state.get("items", {}).items() if v.startswith("command ")}


def _undo(menus):
    effects = [operation("edit > " + m[1]) for item in menus.values()
               if (m := re.fullmatch(r"(?:edit|编辑) > (?:undo\s+|撤销\s*)(.+)", item, re.I))]
    return effects[0] if len(effects) == 1 else None


def _progress(state, history):
    """An issued command is only a prediction. Verify its effect in the next frame."""
    if not history:
        return []
    last = history[-1]
    done = last.get("confirmed_audio", [])
    op = last.get("predicted_audio")
    if not op:
        return done
    if last.get("after") != state.get("key") or last.get("ineffective"):
        return None
    undo = _undo(_menus(state))
    observed = state.get("capability", {}).get("waveform", {}).get("visible")
    if undo == op and undo != last.get("prior_undo"):
        return done + [op]
    if op == "reverse" and observed == "reversed" and last.get("prior_wave") == "source":
        return done + [op]
    return None


def _menu_items(state):
    return {k: m[1].casefold().strip() for k, label in state["items"].items()
            if (m := re.fullmatch(r"MenuItem (.+) @\d+,\d+", label))}


def _popup(state, ops, history):
    """Explore one owned popup at a time; a menu command must create a matching undo record."""
    last = history[-1] if history else {}
    doc = last.get("audio_document") if history else state.get("loaded_document")
    if not doc or not doc.casefold().endswith(".wav") or state.get("imported"):
        return
    menus = _menu_items(state)
    done = last.get("confirmed_audio", [])
    pending = last.get("pending_audio")
    bad = dict(actions=[], expect="Audio popup unconfirmed")
    if (last and last.get("after") != state.get("key")) or done != ops[:len(done)]:
        return bad
    index = len(done)
    expected = ops[index] if index < len(ops) else None

    def step(actions, purpose, **details):
        return dict(actions=actions, expect=purpose, matched="audio_popup",
                    feedback=dict(audio_document=doc, confirmed_audio=done, **details))

    if state["view"] == "popup":
        category = last.get("opened_audio")
        if not category:
            return bad
        if pending:
            undo = [m[1] for name in menus.values() if (m := re.fullmatch(r"(?:undo\s+|撤销\s*)(.+)", name))]
            if len(undo) != 1 or pending != expected:
                return bad
            label = "swap channels" if undo[0] == "channels swap" else undo[0]
            if operation("edit > " + label) != pending:
                return bad
            done = done + [pending]
            return step([["key", "esc"]], "Close verified undo menu", undo_effect=pending)
        hits = [k for k, name in menus.items() if operation(category + " > " + name) == expected]
        if not hits:
            return step([["key", "esc"]], "Try another menu", missing_effect=category)
        if len(hits) == 1:
            return step([["click", hits[0]]], expected, pending_audio=expected, predicted_audio=expected)
        return bad

    if state["view"] != "editor" or state.get("title", "").strip("* ") != doc:
        return bad if history else None
    if bool(pending or done) != ("*" in state["title"]):
        return bad if history else None
    if done == ops:
        return step([["key", "ctrl+s"]], "Save verified audio")
    if expected not in ("reverse", "swap", "invert"):
        return bad if history else None
    edit = ("edit", "编辑")
    effects = ("effects", "effect", "process", "audio", "效果", "处理", "音频")
    categories = edit if pending else edit + effects if expected == "swap" else effects + edit
    tried = {e.get("missing_effect") for e in history if e.get("confirmed_audio") == done}
    for category in categories:
        if not pending and category in tried:
            continue
        keys = [k for k, name in menus.items() if name == category]
        if len(keys) == 1:
            moves = [] if history else [["key", "ctrl+a"]]
            moves.append(["click", keys[0]])
            return step(moves, "Inspect undo" if pending else "Locate " + expected,
                        opened_audio=category, pending_audio=pending)
    return bad if history else None


def propose(state, ops, history):
    if not _menus(state):
        proposal = _popup(state, ops, history)
        if proposal:
            return proposal
    if state.get("view") != "editor":
        return
    menus = _menus(state)
    done = _progress(state, history)
    if done is None or done != ops[:len(done)]:
        return dict(actions=[], expect="Audio content transformation unconfirmed")
    if done == ops:
        if state.get("imported"):
            return
        candidates = [k for k, name in menus.items() if name.casefold() in ("file > save", "文件 > 保存")]
        expected = "save"
    else:
        expected = ops[len(done)]
        candidates = [k for k, name in menus.items() if operation(name) == expected]
        if len(candidates) == 1 and not history:
            select = [k for k, name in menus.items() if name.casefold() in ("edit > select all", "编辑 > 全选")]
            if len(select) == 1:
                candidates, expected = select, "select all"
    if len(candidates) == 1:
        return dict(actions=[["click", candidates[0]]], expect=expected, matched="audio")


def guard(state, ops, history, request, event):
    """Validate grounded actions even when a model proposes a combined edit and save."""
    start = max((i + 1 for i, step in enumerate(history) if step.get("editor")), default=0)
    history = history[start:]
    if request.get("matched") == "audio_popup" or (history and history[-1].get("audio_document")):
        if not request.get("actions") or request != _popup(state, ops, history):
            raise ValueError("Audio popup unconfirmed")
        event.update(request["feedback"])
        return
    done = _progress(state, history)
    if done is None or done != ops[:len(done)]:
        raise ValueError("Audio content transformation unconfirmed")
    event["confirmed_audio"] = done
    menus = _menus(state)
    moves = request.get("actions", [])
    for kind, key in moves:
        if kind == "click" and str(key) not in state["items"]:
            raise ValueError("Unknown audio control ID")
        label = state["items"][str(key)].split(" ", 1)[-1].split(" @")[0] if kind == "click" else key
        if re.search(r"save|export|保存|另存|导出|ctrl\+(?:shift\+)?[se]$", label, re.I):
            if done != ops or len(moves) != 1:
                raise ValueError("Missing audio content transformation before save")
        if kind == "click" and (op := operation(menus.get(str(key), ""))):
            if len(moves) != 1 or ops[len(done):len(done)+1] != [op]:
                raise ValueError("Separate and verify each audio content transformation")
            event.update(predicted_audio=op, prior_undo=_undo(menus),
                         prior_wave=state.get("capability", {}).get("waveform", {}).get("visible"))


def single_channel(ops):
    if len(ops) == 1 and re.fullmatch(r"invert:[1-9]\d?", ops[0]):
        return int(ops[0].split(":")[1])


def retain_channel(source, path, channel):
    """Keep one channel of a verified full-track edit. Copy all other bytes verbatim."""
    import io
    import wave

    import numpy as np
    import proof

    info = proof.audio_info(source)
    if (not info or not 1 <= channel <= info["channels"] or path.is_symlink()
            or path.samefile(source) or path.stat().st_nlink != 1 or not proof.audio_matches(source, path, ["invert"])):
        raise ValueError("Unverified full-track samples")
    shape = (info["frames"], info["channels"], info["bits"] // 8)
    with wave.open(str(source), "rb") as original, wave.open(str(path), "rb") as edited:
        data = np.frombuffer(original.readframes(shape[0]), "u1").reshape(shape).copy()
        exported = np.frombuffer(edited.readframes(shape[0]), "u1").reshape(shape)
        data[:, channel-1] = exported[:, channel-1]
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as output:
            output.setparams(original.getparams())
            output.writeframes(data.tobytes())
    path.write_bytes(buffer.getvalue())


def quantization(source, path, ops, *, dither=False):
    """Report a narrow 16-bit roundoff signature, never relax acceptance."""
    import wave

    import numpy as np
    import proof

    meta = proof.audio_info(source)
    if not meta or meta["bits"] != 16 or proof.audio_info(path) != meta:
        return {}
    channels, frames = meta["channels"], meta["frames"]
    proof.audio_ops(ops, channels)
    reverse = ops.count("reverse") % 2
    count = positive = 0
    with wave.open(str(source), "rb") as a, wave.open(str(path), "rb") as b:
        for start in range(0, frames, 16384):
            size = min(16384, frames - start)
            if reverse:
                a.setpos(frames - start - size)
            before = proof.pcm_frames(a.readframes(size), 2, channels)
            after = proof.pcm_frames(b.readframes(size), 2, channels)
            if len(before) != size or len(after) != size:
                return {}
            if reverse:
                before = before[::-1]
            for op in ops:
                if op == "swap":
                    before = before[:, ::-1]
                elif op == "invert":
                    before *= -1
                elif op.startswith("invert:"):
                    before[:, int(op[7:]) - 1] *= -1
            if before.min() < -32768 or before.max() > 32767 or np.max(np.abs(before - after)) > 1:
                return {}
            count += int(np.count_nonzero(before != after))
            if dither:
                positive += int(np.count_nonzero(after > before))
    # Dither is a reason to retry at higher precision, never to accept the file.
    if (dither and 100 <= count <= frames * channels // 3 and .4 <= positive / count <= .6):
        return dict(different=count, total=frames * channels, max_lsb=1, bipolar=True)
    if 0 < count <= max(1, frames * channels // 100):
        return dict(different=count, total=frames * channels, max_lsb=1)
    return {}


def normalize_export(source, staged, ops):
    """Reduce a higher-depth GUI export only at a uniquely identifiable PCM grid point."""
    import wave
    import numpy as np
    import proof

    info = proof.audio_info(source)
    if (not info or staged.resolve() != staged or staged.stat().st_nlink != 1 or source.samefile(staged)
            or not staged.parent.is_relative_to(source.parent.parent)):
        raise ValueError("Unbound waveform export")
    if info["bits"] == 16 and proof.audio_info(staged) == dict(info, bits=24):
        if info["frames"] * info["channels"] > 2_000_000:
            raise ValueError("Oversize waveform export")
        # A 24-bit export can be one least-significant bit away from
        # the exact original 16-bit grid. Do not round arbitrary audio.
        with wave.open(str(staged), "rb") as stream:
            raw = stream.readframes(info["frames"])
        samples = proof.pcm_frames(raw, 3, info["channels"])
        rounded = (samples + 128) // 256
        if (np.abs(samples - rounded * 256).max() > 1 or rounded.min() < -32768 or rounded.max() > 32767):
            raise ValueError("Imprecise exported samples")
        with wave.open(str(staged), "wb") as stream:
            stream.setparams((info["channels"], 2, info["rate"], 0, "NONE", ""))
            stream.writeframes(rounded.astype("<i2").tobytes())
    if not proof.audio_matches(source, staged, ops):
        raise ValueError("Unexpected waveform samples")


def repack(path, width):
    return _rewrite_pcm(path, width, None)


def retag_rate(path, rate):
    """Change the working timebase without resampling. Call only for sample permutations or polarity."""
    if type(rate) is not int or not 8000 <= rate <= 384000:
        raise ValueError("Invalid project rate")
    return _rewrite_pcm(path, None, rate)


def _rewrite_pcm(path, width, rate):
    """Lossless format change on a bound working copy, independent of the requested effects."""
    import tempfile
    import wave
    from pathlib import Path

    import proof

    path = Path(path)
    if (path.parent.name != "delivery" or path.parent.is_symlink() or path.parent.is_junction()
            or path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("Unbound PCM copy")
    meta = proof.audio_info(path)
    if not meta or (rate is None and (meta["bits"], width) not in ((16, 3), (24, 2))):
        raise ValueError("Incompatible PCM depth")
    if rate is not None:
        width = meta["bits"] // 8
    size = meta["frames"] * meta["channels"]
    if size * width + 44 > 52 << 20:
        raise ValueError("Oversize PCM copy")
    before = path.stat()
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        dest = Path(folder) / path.name
        with wave.open(str(path), "rb") as a, wave.open(str(dest), "wb") as b:
            b.setparams(a.getparams())
            b.setsampwidth(width)
            b.setframerate(rate or meta["rate"])
            for start in range(0, meta["frames"], 16384):
                frames = min(16384, meta["frames"] - start)
                raw = a.readframes(frames)
                if len(raw) != frames * meta["channels"] * a.getsampwidth():
                    raise ValueError("Truncated PCM")
                if rate is not None:
                    data = raw
                elif width == 3:
                    data = bytearray(frames * meta["channels"] * 3)
                    data[1::3], data[2::3] = raw[::2], raw[1::2]
                else:
                    if any(raw[::3]):
                        raise ValueError("Inexact PCM depth conversion")
                    data = bytearray(frames * meta["channels"] * 2)
                    data[::2], data[1::2] = raw[1::3], raw[2::3]
                b.writeframesraw(data)
        after = proof.audio_info(dest)
        current = path.stat()
        if (after != dict(meta, bits=width * 8, rate=rate or meta["rate"])
                or path.is_symlink() or current.st_nlink != 1
                or (current.st_ino, current.st_size, current.st_mtime_ns)
                != (before.st_ino, before.st_size, before.st_mtime_ns)):
            raise ValueError("Changed PCM binding")
        dest.replace(path)
    return dict(before=meta, after=after)
