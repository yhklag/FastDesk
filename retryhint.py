"""Identify unproductive menu paths without carrying handles or labels into a retry hint."""

import re
from collections import Counter


def _options(state):
    result = {}
    for key, item in state.get("items", {}).items():
        m = re.fullmatch(r"(MenuItem|ocr) (.+) @(\d+),(\d+)", item)
        if m and re.fullmatch(r"[0-9]{1,6}", str(key)):
            result[str(key)] = (m[1], m[2], int(m[3]), int(m[4]))
    return result


def _shape(state):
    # Focus highlights and fresh popup handles can change the frame even on an identical path.
    return (state.get("view"), state.get("title"), tuple(state.get("size", ())),
            tuple(choice[:2] for choice in _options(state).values()))


def appearance(image):
    """Small, window-local luminance map for recognizing a revisited surface."""
    return image.convert("L").resize((12, 8)).tobytes().hex()


def repeated_without_progress(history, views):
    recent = history[-3:]
    if len(recent) < 3 or len({str(e.get("actions")) for e in recent}) != 1:
        return False
    if any(e.get("ineffective") or e.get("unexpected") for e in recent):
        return True
    frames = [views.get(k, {}).get("frame_key")
              for k in [recent[0].get("before")] + [e.get("after") for e in recent]]
    # A third turn can legitimately reach the requested orientation.
    if (all(frames) and len(set(frames)) == 4
            and all(a.get("after") == b.get("before") for a, b in zip(recent, recent[1:]))
            and recent[-1].get("visible") in ("partial", "target")):
        return False
    return True


def menu_cycle(history, views):
    """Two identical returns to an unchanged editor, allowing fresh popup handles and OCR."""
    if len(history) < 4:
        return False
    steps = history[-4:]
    if any(len(e.get("actions", [])) != 1 or any(e.get(f) for f in (
            "editor", "written", "preview_verified", "confirmed_audio", "checkpoint_pixels",
            "rebound", "recovery", "commit", "partial")) for e in steps):
        return False
    if any(a.get("after") != b.get("before") for a, b in zip(steps, steps[1:])):
        return False
    if any(steps[i]["actions"] != steps[i + 2]["actions"] for i in range(2)):
        return False
    frames = [views.get(e.get("before"), {}) for e in steps] + [views.get(steps[-1].get("after"), {})]
    editors, menus = frames[::2], frames[1::2]
    if not all(x.get("view") == "editor" and x.get("capability", {}).get("visible") == "source"
               and re.fullmatch("[0-9a-f]{192}", x.get("appearance", "")) for x in editors):
        return False
    first = editors[0]
    for x in editors[1:]:
        if any(first.get(k) != x.get(k) for k in ("size", "title")):
            return False
        a, b = bytes.fromhex(first["appearance"]), bytes.fromhex(x["appearance"])
        if sum(abs(u - v) for u, v in zip(a, b)) > 3 * len(a):
            return False
    rows = [sorted(v for v in _options(x).values() if v[0] == "MenuItem") for x in menus]
    return (all(x.get("view") == "popup" for x in menus) and len(rows[0]) >= 2
            and rows[0] == rows[1] and sum(v[1] == steps[1]["actions"][0] for v in rows[0]) == 1)


def revisited(state, history, views):
    """Recognize a visually unchanged menu even after a redraw or handle change."""
    def same(other):
        if not other or any(state.get(k) != other.get(k) for k in ("size", "view", "title")):
            return False
        if not all(re.fullmatch("[0-9a-f]{192}", v.get("appearance", "")) for v in (state, other)):
            return False
        a, b = (bytes.fromhex(v["appearance"]) for v in (state, other))
        return sum(abs(x-y) for x, y in zip(a, b)) <= 3 * len(a)

    options = _options(state)
    if len(options) < 2 or state.get("capability", {}).get("visible") in ("partial", "target"):
        return {}
    names = Counter(v[1] for v in options.values())
    avoid = set()
    for i in range(len(history)-1, max(-1, len(history)-17), -1):
        step = history[i]
        if any(step.get(k) for k in ("editor", "written", "confirmed_audio", "preview_verified",
                                     "checkpoint_pixels", "rebound", "recovery", "commit")):
            break
        before = views.get(step.get("before"))
        if len(step.get("actions", [])) != 1 or not same(before):
            continue
        action = step["actions"][0]
        old = [v for v in _options(before).values() if v[1] == action]
        if names[action] != 1 or len(old) != 1:
            continue
        abandoned = (i+1 < len(history) and history[i+1].get("actions") == ["esc"]
                     and step.get("after") == history[i+1].get("before")
                     and same(views.get(history[i+1].get("after"))))
        if abandoned or (step.get("ineffective") and same(views.get(step.get("after")))):
            avoid.update(k for k, opt in options.items() if opt[:2] == old[0][:2])
    if not avoid:
        return {}
    prefer = [k for k, (role, name, x, y) in options.items()
              if k not in avoid and names[name] == 1 and any(
                  options[a][0] == role and min(abs(x-options[a][2]), abs(y-options[a][3])) <= 6
                  for a in avoid)]
    if prefer:
        return dict(reason="revisited_menu", avoid=sorted(avoid), prefer=prefer)
    return {}


def assess(state, history, views):
    """Suggest untried siblings only. The caller must still ground and validate each operation."""
    options = _options(state)
    if len(options) < 2 or state.get("capability", {}).get("visible") in ("partial", "target"):
        return {}
    start = _shape(state)
    dest, shape = state, start
    path, routes = [], []
    for event in reversed(history[-12:]):
        source = views.get(event.get("before"))
        actions = event.get("actions", [])
        if (not source or not event.get("after") or event["after"] != dest.get("key") or len(actions) != 1
                or any(event.get(k) for k in ("editor", "recovery", "rebound", "dismissed_notice",
                                             "preview_verified", "checkpoint_pixels", "confirmed_audio", "written"))):
            break
        path.append((actions[0], shape))
        dest, shape = source, _shape(source)
        if shape == start:
            routes.append(path[::-1])
            path = []
    if not routes:
        return {}
    latest = routes[0]
    label, child = latest[0]
    closed = (len(latest) == 2 and latest[1][0] == label and start[0] == child[0]
              and set(start[-1]) < set(child[-1]))
    if not closed and not (start[0] == "popup" and len(routes) > 1 and latest == routes[1]):
        return {}
    matches = [k for k, opt in options.items() if opt[1] == label]
    if len(matches) != 1:
        return {}
    kind, _, x, y = options[matches[0]]
    tried = {route[0][0] for route in routes}
    counts = Counter(choice[1] for choice in options.values())
    siblings = [k for k, (role, name, u, v) in options.items()
                if role == kind and counts[name] == 1 and name not in tried and min(abs(x-u), abs(y-v)) <= 6]
    return dict(reason="closed_parent" if closed else "repeated_route", avoid=matches, prefer=siblings)


def wrong_format(name, state):
    """Recognize a file picker offering only incompatible types. Never confirm a destination."""
    if (state.get("view") != "popup" or not any(w[0] == "#32770" for w in state.get("windows", []))
            or not re.search(r"(?i)save|project|export|保存|导出|сохран|проект|экспорт", state.get("title", ""))):
        return {}
    items = state.get("items", {})
    masks = {s.casefold() for v in items.values() for s in re.findall(r"\*\.([\w]{1,16})\b", v)}
    suffix = name.rsplit(".", 1)[-1].casefold()
    aliases = {"jpg": "jpeg", "tif": "tiff"}
    if (not masks or any("*.*" in v for v in items.values()) or
            any(aliases.get(k, k) == aliases.get(suffix, suffix) for k in masks)):
        return {}
    cancel = [k for k, v in items.items() if re.fullmatch(r"(?i)Button (?:取消|cancel|отмена) @\d+,\d+", v)]
    if len(cancel) == 1:
        return dict(actions=[["click", cancel[0]]], expect="Leave incompatible file picker",
                    strategy="reject incompatible format", format_rejected=True)
    return {}


def alternate(name, state, history, views):
    """Bind the rejected command to this editor only and find untried export entrances."""
    rejected = set()
    for step in history:
        before = views.get(step.get("before"), {})
        if step.get("format_rejected") or wrong_format(name, before):
            actions = before.get("transition", {}).get("action", [])
            if actions:
                rejected.add(actions[-1].casefold())
    if not rejected:
        return {}
    avoid, prefer = [], []
    for key, item in state.get("items", {}).items():
        m = re.fullmatch(r"(?:Button|MenuItem|SplitButton|command|ocr) (.+?)(?: @\d+,\d+)?", item)
        if not m:
            continue
        label = m[1].casefold()
        if label in rejected:
            avoid.append(key)
        elif re.search(r"\bexport\b|save a copy|导出|另存副本|экспорт", label):
            prefer.append(key)
    if not prefer:
        prefer = [k for k, v in state.get("items", {}).items() if
                  re.fullmatch(r"(?i)MenuItem (?:file|文件|файл) @\d+,\d+", v) and k not in avoid]
    return dict(reason="incompatible_format", avoid=avoid, prefer=prefer)
