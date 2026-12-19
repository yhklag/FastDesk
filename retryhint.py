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
