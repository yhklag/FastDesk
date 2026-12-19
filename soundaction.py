"""Ground edits in the current audio menu and check the resulting undo stack."""

import re


def operation(path):
    """Only allow unambiguous whole-signal effects. Never admit a plugin submenu."""
    match = re.fullmatch(r"(?:audio|process|effects?|edit|音频|效果|处理|编辑) > (.+)", path, re.I)
    if match:
        leaf = match[1].casefold()
        if leaf in ("invert", "invert phase", "invert polarity", "反相", "反转极性"):
            return "invert"
        if leaf in ("reverse", "reverse audio", "倒放", "反向"):
            return "reverse"
        if leaf in ("swap channels", "swap stereo channels", "交换声道", "交换左右声道"):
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
        label = state["items"][str(key)].split(" ", 1)[-1].split(" @")[0] if kind == "click" else key
        if re.search(r"save|export|保存|另存|导出|ctrl\+(?:shift\+)?[se]$", label, re.I):
            if done != ops or len(moves) != 1:
                raise ValueError("Missing audio content transformation before save")
        if kind == "click" and (op := operation(menus.get(str(key), ""))):
            if len(moves) != 1 or ops[len(done):len(done)+1] != [op]:
                raise ValueError("Separate and verify each audio content transformation")
            event.update(predicted_audio=op, prior_undo=_undo(menus),
                         prior_wave=state.get("capability", {}).get("waveform", {}).get("visible"))


def quantization(source, path, ops):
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
    count = 0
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
    if 0 < count <= max(1, frames * channels // 100):
        return dict(different=count, total=frames * channels, max_lsb=1)
    return {}


def repack(path, width):
    """Lossless depth conversion on an isolated working file, independent of the requested edits."""
    import tempfile
    import wave
    from pathlib import Path

    import proof

    path = Path(path)
    if (path.parent.name != "delivery" or path.parent.is_symlink() or path.parent.is_junction()
            or path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("Unbound PCM copy")
    meta = proof.audio_info(path)
    if not meta or (meta["bits"], width) not in ((16, 3), (24, 2)):
        raise ValueError("Incompatible PCM depth")
    size = meta["frames"] * meta["channels"]
    if size * width + 44 > 52 << 20:
        raise ValueError("Oversize PCM copy")
    before = path.stat()
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        dest = Path(folder) / path.name
        with wave.open(str(path), "rb") as a, wave.open(str(dest), "wb") as b:
            b.setparams(a.getparams())
            b.setsampwidth(width)
            for start in range(0, meta["frames"], 16384):
                frames = min(16384, meta["frames"] - start)
                raw = a.readframes(frames)
                if len(raw) != frames * meta["channels"] * a.getsampwidth():
                    raise ValueError("Truncated PCM")
                if width == 3:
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
        if (after != dict(meta, bits=width * 8) or path.is_symlink() or current.st_nlink != 1
                or (current.st_ino, current.st_size, current.st_mtime_ns)
                != (before.st_ino, before.st_size, before.st_mtime_ns)):
            raise ValueError("Changed PCM binding")
        dest.replace(path)
    return dict(before=meta, after=after)
