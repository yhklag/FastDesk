"""Discover native image commands using live MDI document, menu and undo state."""
import hashlib
import re
import time
import unicodedata

from PIL import Image
import win32gui as gui

import menuview
import proof
import relay
import roam


# Menu names are observations, not executable command numbers. Reject ambiguous leaves.
_LABELS = {
    "mirror": ("水平方向に反転", "左右反転", "horizontal flip", "mirror"),
    "flip": ("垂直方向に反転", "上下反転", "vertical flip"),
    "cw": ("90°右回転", "右に90度回転", "rotate clockwise 90°", "rotate right"),
    "ccw": ("90°左回転", "左に90度回転", "rotate left", "rotate 90° counterclockwise"),
    "half": ("180°回転", "180度回転", "rotate 180 degrees"),
    "save": (*menuview.SAVE, "上書き保存", "保存"),
    "undo": ("undo", "撤销", "元に戻す", "rückgängig", "annuler", "deshacer"),
}


def _label(text):
    name = unicodedata.normalize("NFKC", text).replace("&", "")
    return re.sub(r"\s*\([A-Za-z0-9]\)$", "", name).strip().casefold()


def _commands(entries, op):
    found = {}
    for key in (op, "undo", "save"):
        labels = (*_LABELS[key], *menuview.LABELS.get(key, ()))
        options = []
        for label, ident, enabled in entries:
            path = [_label(s) for s in label.split(" > ")]
            if len(path) < 2 or path[-1] not in labels:
                continue
            if key == "save" and path[0] not in (*menuview.FILES, "ファイル"):
                continue
            if key == op and path[0] not in (*menuview.IMAGES, "画像", "edit", "編集", "编辑"):
                continue
            options.append((label, ident, enabled))
        if len(options) != 1:
            return None
        found[key] = options[0]
    identifiers = [v[1] for v in found.values()]
    if len(set(identifiers)) != 3 or sum(cmd in identifiers for _, cmd, _ in entries) != 3:
        return None
    return found


def _caption(text, name):
    match = re.fullmatch(r"\s*" + re.escape(name) + r"\s*(\*?)\s*\(\s*(\d+)\s*[x×]\s*(\d+)\s*\)\s*",
                         text, re.I)
    if not match:
        raise ValueError("Unconfirmed image title or dimensions")
    return bool(match[1]), (int(match[2]), int(match[3]))


def _active(app, path):
    import ensemble as e

    name, proc, root = app
    relay.active(proc, root)
    title = gui.GetWindowText(root)
    if (roam.handles(proc) != [root] or not gui.IsWindowEnabled(root)
            or not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", title, re.I)
            or (re.search(r"[A-Za-z]:[\\/]|\\\\", title) and not e.bound_copy(title, path))):
        raise ValueError("Changed image owner")
    children = roam.children(root)
    clients = [h for h, kind, *_ in children if kind.casefold() == "mdiclient"]
    if len(clients) != 1:
        raise ValueError("No unique MDI client")
    _, child = gui.SendMessageTimeout(clients[0], 0x229, 0, 0, 2, 600)  # WM_MDIGETACTIVE
    documents = [h for h, *_ in children if gui.GetParent(h) == clients[0]]
    if (not child or documents != [child] or gui.GetParent(child) != clients[0] or roam.pid(child) != proc.pid
            or not gui.IsWindowEnabled(child) or not gui.IsWindowVisible(child)):
        raise ValueError("Unconfirmed MDI child")
    return child, *_caption(gui.GetWindowText(child), name)


def offered(app, path, ops):
    """Only claim a single, grounded command on the current working copy."""
    if (not isinstance(ops, list) or len(ops) != 1 or not isinstance(ops[0], str)
            or ops[0] not in proof.TRANSFORMS or path.name != app[0] or path.suffix.casefold() not in (".png", ".bmp")):
        return False
    try:
        if not gui.GetMenu(app[2]) or not _commands(roam.menus(app[2]), ops[0]):
            return False
        return not _active(app, path)[1]
    except (ValueError, gui.error):
        return False


def _snapshot(root, op):
    # Many native menus enable Undo only when the containing menu initializes.
    bar = gui.GetMenu(root)
    for index in range(gui.GetMenuItemCount(bar)):
        sub = gui.GetSubMenu(bar, index)
        if sub:
            gui.SendMessageTimeout(root, 0x117, sub, index, 2, 600)  # WM_INITMENUPOPUP
    commands = _commands(roam.menus(root), op)
    if not commands:
        raise ValueError("Ambiguous native menu")
    return commands


def _digest(path):
    if (not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1
            or path.stat().st_size > 64 << 20):
        raise ValueError("Unexpected image copy")
    return relay.digest(path)


def _view(app, child, source, ops):
    """Read the active document's client and title from the same owned frame."""
    import ensemble

    _, proc, root = app

    def bounds():
        x, y, r, b = gui.GetWindowRect(child)
        left, top = gui.ScreenToClient(root, (x, y))
        u, v = gui.ScreenToClient(root, gui.ClientToScreen(child, (0, 0)))
        w, h = gui.GetClientRect(child)[2:]
        return left, top, u, v, w, h

    try:
        box = bounds()
        frame = roam.render(proc, root)
        if box != bounds() or roam.pid(child) != proc.pid:
            return "unknown", None
    except (ValueError, gui.error):
        return "unknown", None
    left, top, x, y, w, h = box
    if not (0 <= left <= x and 0 <= top < y and 0 < w <= frame.width - x and 0 < h <= frame.height - y):
        return "unknown", None
    # Keep the document text, excluding the icon and title-bar action buttons.
    height = y - top
    cap = None
    if 12 <= height <= 96 and w > height * 6:
        cap = frame.crop((x, top + height // 5, x + w - 3 * height, y))
        if cap.getcolors(4):
            cap = None
    body = frame.crop((x, y, x + w, y + h))
    center = body.crop((w // 8, h // 8, w - w // 8, h - h // 8))
    if body.getcolors(1):
        return "blank", cap
    match = ensemble.canvas_probe(source, body, {}, ops).get("visible")
    if not match and center.getcolors(1) and body.getcolors(256):
        return "blank", cap
    return match or "unknown", cap


def _pixel(rows):
    """Require a single position/color readout from the owned status bar."""
    hits = []
    for row in rows:
        text = row.get("text") or row.get("name") or ""
        m = re.fullmatch(r"\s*\((\d{1,6}),\s*(\d{1,6})\)\s*"
                         r"(?:RGB\((\d{1,3}),\s*(\d{1,3}),\s*(\d{1,3})\)\s*)?"
                         r"(?:A=(\d{1,3})\s*)?(?:#([0-9a-f]{6}))?\s*", text, re.I)
        if not m or not (m[3] or m[7]):
            continue
        rgb = tuple(map(int, m.group(3, 4, 5))) if m[3] else tuple(bytes.fromhex(m[7]))
        rgba = (*rgb, int(m[6] or 255))
        if max(rgba) > 255 or (m[7] and bytes(rgb) != bytes.fromhex(m[7])):
            return None
        hits.append((int(m[1]), int(m[2]), rgba))
    return hits[0] if len(hits) == 1 else None


def _mapping(points, readings):
    """Map a measured client rectangle to image coordinates, including zoom and pan."""
    if len(points) != 4 or len(readings) != 4:
        return None
    (x, y), (u, b), (c, v), (p, q) = points
    dx, dy = u - x, v - y
    if (c, b, p, q) != (x, y, u, v) or min(dx, dy) <= 0:
        return None
    (i, j, _), (r, k, _), (m, s, _), (t, z, _) = readings
    if (m, k, t, z) != (i, j, r, s) or not (0 <= i < r and 0 <= j < s):
        return None
    if abs((r-i) * dy - (s-j) * dx) > dx + dy:
        return None
    sx, sy = (r-i) / dx, (s-j) / dy
    return (sx, i - x*sx), (sy, j - y*sy)


def _moved(x, y, size, op):
    w, h = size
    return {"cw": (h-1-y, x), "ccw": (y, w-1-x), "half": (w-1-x, h-1-y),
            "mirror": (w-1-x, y), "flip": (x, h-1-y)}[op]


def _features(image, op, readings):
    """Choose diverse, changing pixels away from previously measured positions."""
    left, top, _ = readings[0]
    right, bottom, _ = readings[-1]
    if right >= image.width or bottom >= image.height:
        return []
    candidates = {}
    for i in range(1, 12):
        for j in range(1, 12):
            x = left + (right-left)*i//12
            y = top + (bottom-top)*j//12
            u, v = _moved(x, y, image.size, op)
            color = image.getpixel((x, y))
            if not color[3] or (x, y) == (u, v):
                continue
            contrast = 0
            if u < image.width and v < image.height:
                contrast = max(abs(a-b) for a, b in zip(color, image.getpixel((u, v))))
                if not contrast:
                    continue
            candidates[x, y] = (color, contrast + max(color[:3]) - min(color[:3]))
    used = [(x, y) for x, y, _ in readings]
    selected = []
    while candidates and len(selected) < 3:
        def score(point):
            x, y = point
            gap = min(((x-i)/(right-left))**2 + ((y-j)/(bottom-top))**2 for i, j in used)
            if len(selected) == 2:
                (u, v), (r, s) = selected
                area = abs((x-u)*(s-v) - (y-v)*(r-u))
                gap *= min(1, 8*area/((right-left)*(bottom-top)))
            return gap * (1 + candidates[point][1]/512)
        best = max(candidates, key=score)
        if score(best) <= 0:
            break
        used.append(best)
        selected.append(best)
        candidates = {p: item for p, item in candidates.items() if item[0] != candidates[best][0]}
    return selected


def _frontier(image, op, axes, client, samples, prior):
    """Rank visible, changing content by distance from observations in this frame."""
    inverse = {"cw": "ccw", "ccw": "cw"}.get(op, op)
    w, h = image.size[::-1] if op in ("cw", "ccw") else image.size
    grid = []
    for size, length, (scale, shift) in zip((w, h), client, axes):
        low, high = max(3, shift), min(size-4, shift + scale*(length-1))
        if high-low < 12:
            return []
        grid.append([round((low+(high-low)*(i+.5)/13-shift)/scale) for i in range(13)])

    def distance(p, q):
        return ((p[0]-q[0])/w)**2 + ((p[1]-q[1])/h)**2

    choices = {}
    for u in grid[0]:
        for v in grid[1]:
            x, y = (round(a*scale+shift) for a, (scale, shift) in zip((u, v), axes))
            if not (0 <= u < client[0] and 0 <= v < client[1] and 0 <= x < w and 0 <= y < h):
                continue
            color = image.getpixel(_moved(x, y, (w, h), inverse))
            if not color[3]:
                continue
            contrast = 0
            if x < image.width and y < image.height:
                contrast = max(abs(a-b) for a, b in zip(color, image.getpixel((x, y))))
                if not contrast:
                    continue
            gap = min(distance((x, y), seen) for seen in samples)
            choices[x, y] = ((u, v), gap, 1 + contrast/255)

    # Rebuild the ranking from the current view. Only a count crosses sessions.
    offset = 6 * (prior % 4)
    ranked = []
    while choices and len(ranked) < offset+6:
        point = max(choices, key=lambda p: choices[p][1]*choices[p][2])
        pos, gap, _ = choices.pop(point)
        if gap < .0025:
            break
        ranked.append(pos)
        for q, (loc, space, weight) in choices.items():
            choices[q] = loc, min(space, distance(q, point)), weight
    return ranked[offset:] or ranked[:6]


def _survey_read(observe, pos, visual):
    # Only silence is retried here. Any color returned must be evaluated.
    reading = observe(*pos)
    for _ in range(2 if visual.get("prior_gap") else 1):
        if reading is not None:
            break
        time.sleep(.04)
        visual["survey_retries"] = visual.get("survey_retries", 0) + 1
        reading = observe(*pos)
    return reading


def _same_sites(first, second):
    def sites(frame):
        return [row[:2] for k in ("readings", "features", "survey") for row in frame.get(k, ())]
    return sites(first or {}) == sites(second or {})


def _sampled_state(image, op, points, readings, extra=()):
    """Compare every measured color with both hypotheses independently of the title."""
    samples = [*readings, *extra]
    if (not _mapping(points, readings) or len({value for _, _, value in samples}) < 3
            or len({(x, y) for x, y, _ in samples}) != len(samples)):
        return None

    def matches(frame):
        return all(0 <= i < frame.width and 0 <= j < frame.height and frame.getpixel((i, j)) == color
                   for i, j, color in samples)

    before = matches(image)
    after = matches(image.transpose(proof.TRANSFORMS[op]))
    if before and after:
        return None
    return "source" if before else "target" if after else "conflict"


def _saved_points(observe, frame, record):
    """Compare the clean document to the positions and colors verified just before Save."""
    points = frame["points"] + frame["probes"] + frame["visits"]
    expected = frame["readings"] + frame["features"] + frame["survey"]
    if not points or len(expected) != len(points):
        return "missing"
    readings = record["readings"] = []
    for pos, previous in zip(points, expected):
        reading = observe(*pos)
        readings.append(reading)
        if reading is None:
            return "missing"
        if reading != previous:
            return "conflict"
    return "target"


def _probe_pixels(app, bridge, path, child, source, op, modified, visual, *, alternate=False, saved=False):
    """Ask the application for live pixel feedback without moving the system cursor."""
    if bridge is None:
        return None
    _, proc, root = app
    roam.private_desktop()
    bars = [h for h, kind, *_ in roam.children(root) if kind.casefold() in ("msctls_statusbar32", "statusbar")]
    if len(bars) != 1:
        return None
    bar, = bars
    binding = _active(app, path)
    if binding[:2] != (child, modified):
        raise ValueError("Changed canvas before sample")
    w, h = gui.GetClientRect(child)[2:]
    divisor = 4 if alternate else 5
    a, b = min(w, binding[2][0]) // divisor, min(h, binding[2][1]) // divisor
    if min(a, b) < 3 or max(w, h) > 32767:
        return None
    points = [(w // 2 + i, h // 2 + j) for j in (-b, b) for i in (-a, a)]
    reads = []

    def guard():
        if (_active(app, path) != binding or gui.GetClientRect(child)[2:] != (w, h)
                or not gui.IsChild(root, bar) or not gui.IsWindowVisible(bar) or roam.pid(bar) != proc.pid):
            raise ValueError("Lost canvas sample binding")

    start = time.monotonic()

    def observe(x, y):
        guard()
        if time.monotonic() - start > 1:
            return None
        gui.SendMessageTimeout(child, 0x200, 0, x | (y << 16), 2, 300)  # WM_MOUSEMOVE, no buttons
        return _pixel(bridge.call(bar)["rows"])

    if saved:
        previous = visual["post_samples"]
        if previous["client"] != (w, h):
            return "conflict"
        record = {}
        visual.setdefault("saved_samples", []).append(record)
        state = _saved_points(observe, previous, record)
        guard()
        record.update(state=state, ms=round((time.monotonic()-start)*1000, 2))
        return state

    for x, y in points:
        reading = observe(x, y)
        if not reading:
            return None
        reads.append(reading)
    axes = _mapping(points, reads)
    if not axes:
        return None
    with Image.open(source) as image:
        rgba = image.convert("RGBA")
    pre = visual.get("pre_samples", {})
    if modified:
        wanted = [_moved(x, y, rgba.size, op) for x, y, _ in pre.get("features", [])]
    else:
        wanted = _features(rgba, op, reads)
    extra = []
    probes = []
    matched = 0
    for goal in wanted:
        target = tuple(round((a-shift)/scale) for a, (scale, shift) in zip(goal, axes))
        for _ in range(2 if modified else 1):
            if target in points or target in probes or not (0 <= target[0] < w and 0 <= target[1] < h):
                break
            seen = observe(*target)
            if not seen or any(abs(a-b) > 1 for a, b in zip(seen[:2], goal)):
                return None
            probes.append(target)
            extra.append(seen)
            if seen[:2] == goal:
                matched += 1
                break
            # Round-trip the measured error once. Keep both readings for the color check.
            target = tuple(a + round((b-c)/axis[0]) for a, b, c, axis in zip(target, goal, seen, axes))
    survey, visits = [], []
    if modified and not alternate:
        visits = _frontier(rgba, op, axes, (w, h), reads + extra, visual.get("survey_round", 0))
        for pos in visits:
            seen = _survey_read(observe, pos, visual)
            if seen is None:
                visual["survey_missing"] = True
                raise ValueError("Canvas survey unavailable")
            if any(abs(a*scale+shift-b) > 2.5 for a, b, (scale, shift) in zip(pos, seen, axes)):
                return None
            survey.append(seen)
    guard()
    state = _sampled_state(rgba, op, points, reads, extra + survey)
    key = "cross_samples" if alternate else "post_samples" if modified else "pre_samples"
    unit = all(scale == 1 for scale, _ in axes)
    visual[key] = dict(client=(w, h), points=points, readings=reads, state=state, probes=probes, features=extra, unit=unit,
                       visits=visits, survey=survey,
                       ms=round((time.monotonic() - start) * 1000, 2))
    if modified and not alternate and state == "target":
        visual["tracked"] = matched
        # Fractional zoom can make different image pixels land on the same cursor location.
        if (matched == 3 and unit and pre.get("unit")
                and len({c for _, _, c in extra}) == 3):
            visual["motion_verified"] = True
    return state


def _marker_removed(dirty, saved):
    """A short insertion must disappear while the trailing glyphs stay pixel-identical."""
    import numpy as np

    if dirty is None or saved is None or dirty.size != saved.size:
        return False
    a, b = np.asarray(dirty), np.asarray(saved)
    cols = np.flatnonzero((a != b).any(axis=(0, 2)))
    if len(cols) < 12 or cols[0] < dirty.height:
        return False
    x, end = cols[0], cols[-1] + 1
    candidates = [i for i in range(2, min(dirty.height, (end - x) // 2))
                  if np.array_equal(a[:, x+i:end], b[:, x:end-i])]
    if len(candidates) != 1:
        return False
    shift, = candidates
    # A solid background or a second displaced marker cannot prove a title transition.
    return len(np.unique(b[:, x:end-shift].reshape(-1, 3), axis=0)) >= 4


def _fingerprint(band):
    if band is not None:
        return hashlib.sha256(band.tobytes()).hexdigest()[:16]


def edit(app, bridge, path, ops, event, *, read_caption=None, learned_caption=False, survey_round=0, prior_gap=False,
         prior_saved_gap=False):
    """Accept an edit only after the active document changes and the saved pixels agree."""
    roam.private_desktop()
    name, proc, root = app
    if path.parent.name != "delivery" or not offered(app, path, ops):
        raise ValueError("No verified image command")
    source = path.parent.parent / "inputs" / name
    initial = _digest(source)
    op = ops[0]
    with Image.open(source) as image:
        if image.width * image.height > 12_000_000 or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Unsupported image dimensions")
        size = image.size
    target = size[::-1] if op in ("cw", "ccw") else size
    child, dirty, original = _active(app, path)
    if original != size or dirty or _digest(path) != initial or path.samefile(source):
        raise ValueError("Stale native image copy")
    before = _snapshot(root, op)
    if before["undo"][2]:
        raise ValueError("Image already has an undo history")
    event.update(method="native_canvas", predicted=ops, source_verified=True, source_size=size)

    def issue(key, menu, modified, dimensions):
        label, command, enabled = menu[key]
        if (not enabled or _digest(source) != initial or _digest(path) != initial
                or _commands(roam.menus(root), op) != menu or _active(app, path) != (child, modified, dimensions)):
            raise ValueError("Native image command changed")
        event.setdefault("actions", []).append(label)
        if key == "save":
            event["save_dispatched"] = True
        gui.SendMessageTimeout(root, 0x111, command, 0, 2, 2500)  # WM_COMMAND

    visual = event["visual"] = {"survey_round": survey_round, "prior_gap": prior_gap, "prior_saved_gap": prior_saved_gap}
    first, band = _view(app, child, source, ops)
    original_band = band
    visual.update(before=first, clean=_fingerprint(band))
    if first == "target":
        raise ValueError("Unexpected canvas target before edit")
    sampled = None
    if first in ("blank", "unknown"):
        sampled = _probe_pixels(app, bridge, path, child, source, op, False, visual)
        if sampled in ("target", "conflict"):
            raise ValueError("Unexpected canvas sample before edit")
    issue(op, before, False, size)
    after = _snapshot(root, op)
    if (not after["undo"][2] or any(before[k][:2] != after[k][:2] for k in before)
            or _active(app, path) != (child, True, target)):
        raise ValueError("Unconfirmed canvas undo or geometry")
    event.update(menu_feedback=dict(undo_before=False, undo_after=True, dirty=True, size=target))
    for attempt in range(3):
        current, band = _view(app, child, source, ops)
        visual.update(after=current, dirty=_fingerprint(band), resampled=attempt)
        if (current != "source" and (first != "source" or current == "target")
                and (not visual["clean"] or visual["dirty"] != visual["clean"])):
            break
        if attempt < 2:
            time.sleep(.06)
    if current == "source" or (first == "source" and current != "target"):
        raise ValueError("Stale canvas after edit")
    if sampled == "source":
        state = _probe_pixels(app, bridge, path, child, source, op, True, visual)
        if state == "conflict":
            # A stale status report can mix two frames. Never replay the edit to resolve uncertainty.
            visual["disputed_samples"] = visual.pop("post_samples", None)
            time.sleep(.06)
            if (_probe_pixels(app, bridge, path, child, source, op, True, visual) != "target"
                    or not _same_sites(visual["disputed_samples"], visual.get("post_samples"))
                    or _probe_pixels(app, bridge, path, child, source, op, True, visual, alternate=True) != "target"):
                raise ValueError("Conflicting canvas sample after recheck")
            visual["sample_recovered"] = True
        elif state != "target":
            raise ValueError("Unconfirmed canvas sample after edit")
        visual["sampled_transition"] = True
    if first == "source" and current == "target":
        event["preview_verified"] = True
    elif band is not None and visual["clean"] and visual["dirty"] != visual["clean"]:
        # The same unchanged suffix can prove insertion before save as well as removal after it.
        if size == target and _marker_removed(band, original_band):
            visual["marker_inserted"] = True
        elif visual.get("motion_verified") and read_caption:
            visual["caption_skipped"] = True
        elif learned_caption:
            visual["learned"] = True
        elif read_caption:
            visual["model"] = read_caption(band)
            # A model can request reinspection, never authorize a command.
            if visual["model"] != "marked":
                check, _ = _view(app, child, source, ops)
                visual["recheck"] = check
                if check == "source":
                    raise ValueError("Contradictory canvas before save")
    dirty_band = band
    issue("save", after, True, target)
    for _ in range(15):
        time.sleep(.08)
        final = _digest(path)
        if final == initial:
            continue
        try:
            current_child, dirty, dimensions = _active(app, path)
        except (ValueError, gui.error):
            event["binding_waits"] = event.get("binding_waits", 0) + 1
            continue
        if current_child != child:
            raise ValueError("Changed canvas after save")
        if not dirty and dimensions == target:
            break
    else:
        raise ValueError("Unstable native canvas save")
    if _digest(source) != initial or not proof.image_matches(source, path, ops):
        raise ValueError("Native canvas pixel mismatch")
    event["disk_match"] = True

    # A good file can coexist with a stale view. Only read after dispatch.
    start = time.monotonic()
    sampled = bool(visual.get("post_samples"))
    required = 1
    limit = 2 + int(bool(prior_saved_gap))
    for attempt in range(limit + 1):
        if attempt:
            time.sleep(.05)
            if _digest(path) != final or _digest(source) != initial or _active(app, path) != (child, False, target):
                raise ValueError("Unstable native canvas save")
        saved, band = _view(app, child, source, ops)
        visual.update(saved=saved, final=_fingerprint(band))
        if not sampled:
            if saved == "source":
                raise ValueError("Unexpected canvas reversal after save")
            break
        if saved == "source":
            status = "conflict"
        else:
            status = _probe_pixels(app, bridge, path, child, source, op, False, visual, saved=True) or "missing"
        history = visual.setdefault("saved_status", [])
        history.append(status)
        if status == "target":
            required -= 1
            if not required:
                visual["saved_verified"] = True
                break
        elif status == "conflict":
            if history.count("conflict") > 1:
                raise ValueError("Saved canvas feedback conflict")
            required = 2
        elif "conflict" in history:
            raise ValueError("Saved canvas feedback conflict")
        elif len(history) >= limit:
            raise ValueError("Saved canvas feedback missing")
    else:
        raise ValueError("Saved canvas feedback conflict")
    visual["marker_removed"] = _marker_removed(dirty_band, band)
    visual["cycle"] = bool(visual["marker_removed"] and visual["clean"] and visual["final"] and visual["dirty"]
                           and visual["dirty"] not in (visual["clean"], visual["final"])
                           and visual.get("model", "marked") == "marked")
    time.sleep(max(0, .08 - (time.monotonic() - start)))
    if _digest(path) != final or _digest(source) != initial or _active(app, path) != (child, False, target):
        raise ValueError("Unstable native canvas save")
    event.update(pixels_verified=True, save_verified=True, written=True, stable_reads=2,
                 saved_digest=final, observed=[op])
