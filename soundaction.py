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


def propose(state, ops, history):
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
    done = _progress(state, history[start:])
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
