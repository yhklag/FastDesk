"""Confirm a painted menu bar above a bound document and dispatch one accessible save action."""

import time

import win32gui as gui

import menuview
import relay
import roam
import seek


def _heading(labels):
    siblings = {"edit", "view", "format", "help", "编辑", "视图", "格式", "帮助",
                "édition", "affichage", "aide", "bearbeiten", "ansicht", "hilfe", "editar", "ver", "ayuda"}
    hits = [(title, x, y) for title, x, y in labels if title.casefold() in menuview.FILES]
    if len(hits) == 1:
        title, x, y = hits[0]
        if len({s.casefold() for s, u, v in labels if s.casefold() in siblings and u > x and abs(v-y) <= 6}) >= 2:
            return title, x, y


def same_heading(previous, choices, size, box, strip, heading, x, y):
    """Check a fresh strip against the previous full-window OCR and unchanged pixels."""
    if previous.size != size or previous.crop(box).tobytes() != strip.tobytes():
        return False
    labels = [(s, u, v) for s, u, v, kind, _ in choices.values() if kind == "ocr"]
    hit = _heading(labels)
    return bool(hit and hit[0].casefold() == heading.casefold()
                and abs(hit[1] - box[0] - x) <= 3 and abs(hit[2] - box[1] - y) <= 3)


def menu_point(points, size, x, y):
    """Corroborate one visual proposal within a single OCR-confirmed menu strip."""
    width, height = size
    if len(points) != 1 or height > 40 or not 0 < y < height:
        return None
    u, v = points[0]
    if 0 < u < width and 0 < v < height and abs(u - x) <= 6:
        return u, y if abs(v - y) > 5 else v


def _save_item(rows):
    # Keep disabled duplicates and ellipses out of the eligible set.
    matches = [r for r in rows if r["kind"] == "MenuItem"
               and r["name"].split("\t")[0].replace("&", "").strip().casefold() in menuview.SAVE]
    if len(matches) == 1 and matches[0]["enabled"]:
        return matches[0]


def _header(root, field, frame, recognize):
    top = gui.ScreenToClient(root, gui.ClientToScreen(field, (0, 0)))[1]
    hits = []
    for child, _, _, (x, y, w, h) in roam.children(root):
        if (gui.GetParent(child) != root or not gui.IsWindowEnabled(child)
                or min(x, y) < 0 or not 14 <= h <= 70 or w < frame.width / 2
                or y + h > min(top, frame.height // 3)):
            continue
        box = x, y, min(x + w, x + 500, frame.width), y + h
        strip = frame.crop(box)
        hit = _heading(recognize(strip))
        if hit:
            hits.append((child, box, strip, hit))
    if len(hits) == 1:
        return hits[0]


def save(app, bridge, field, event, confirm, *, path, locate=None):
    """Return True for dispatch only. The caller still verifies buffer and disk twice."""
    import ensemble as e

    name, proc, root = app
    roam.private_desktop()
    relay.active(proc, root)
    if not event.get("source_verified") or not event.get("buffer_verified") or not confirm():
        raise ValueError("Unverified document before menu discovery")
    if e.present(proc) != [root]:
        raise ValueError("Unexpected surface before save")
    frame = roam.render(proc, root)
    found = _header(root, field, frame, e.ocr)
    if not found:
        return False
    child, box, strip, (heading, u, v) = found
    original = path.parent.parent / "inputs" / name
    caption = gui.GetWindowText(root)
    body = relay.native.read_value(field, 16385)

    def current():
        return (proc.poll() is None and gui.IsWindowEnabled(root) and gui.GetWindowText(root) == caption
                and gui.IsChild(root, field) and roam.pid(field) == proc.pid
                and gui.IsWindowEnabled(field) and gui.IsWindowVisible(field)
                and relay.native.read_value(field, 16385) == body
                and path.name == name and path.parent.name == "delivery"
                and all(f.is_file() and f.resolve() == f and f.stat().st_nlink == 1 and f.stat().st_size <= 16384
                        for f in (original, path)) and original.read_bytes() == path.read_bytes())

    x, y = box[0] + u, box[1] + v
    if locate:
        px, py = locate(strip, heading, u, v, frame.size, box)
        if abs(px-u) <= 6 and abs(py-v) <= 5 and 0 < py < strip.height:
            x, y = box[0] + px, box[1] + py
    if (not confirm() or e.present(proc) != [root] or not current()
            or gui.ChildWindowFromPointEx(root, (x, y), 7) != child
            or roam.render(proc, root).crop(box).tobytes() != strip.tobytes()):
        raise ValueError("Changed document or menu heading")
    e.point(proc, root, x, y)
    event["actions"].append(heading)
    for _ in range(15):
        time.sleep(.05)
        popups = [w for w in e.present(proc) if w != root]
        if popups:
            break
    if (len(popups) != 1 or gui.GetWindow(popups[0], 4) != root
            or gui.GetClassName(popups[0]) == "#32770" or not current()):
        raise ValueError("No unique document popup")
    w = popups[0]
    rows = bridge.call(w)["rows"]
    item = _save_item(rows)
    if (not item or not menuview._choice(rows, menuview.OPEN)
            or _save_item(bridge.call(w)["rows"]) != item or not current()
            or set(e.present(proc)) != {root, w} or gui.GetWindow(w, 4) != root):
        raise ValueError("Unconfirmed document save action")
    e.point(proc, w, *seek.center(w, item))
    event["actions"].append(item["name"])
    event.update(menu_save=True, commands=[[heading, item["name"]]])
    return True
