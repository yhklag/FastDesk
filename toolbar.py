"""Use local toolbar evidence to verify an image action before saving the working copy."""
import ctypes
import time

import win32api
import win32gui as gui
import win32process

import proof
import relay
import roam
import savesurface


def press(proc, root, point, expected=None):
    """Some controls query the thread's physical button state while processing a message."""
    roam.private_desktop()
    relay.active(proc, root)
    pos = gui.ClientToScreen(root, point)
    control = root
    for _ in range(18):
        xy = gui.ScreenToClient(control, pos)
        w, h = gui.GetClientRect(control)[2:]
        if not (0 <= xy[0] < w and 0 <= xy[1] < h):
            raise ValueError("Toolbar outside client")
        child = gui.ChildWindowFromPointEx(control, xy, 7)
        if child == control:
            break
        if not child or gui.GetParent(child) != control or roam.pid(child) != proc.pid:
            raise ValueError("Changed toolbar owner")
        control = child
    else:
        raise ValueError("Deep toolbar")
    if expected is not None and (control == root or control != expected):
        raise ValueError("Changed save control")
    user = ctypes.windll.user32
    me = win32api.GetCurrentThreadId()
    tid, owner = win32process.GetWindowThreadProcessId(control)
    if owner != proc.pid or not user.AttachThreadInput(me, tid, True):
        raise ValueError("Cannot bind input queue")
    original = (ctypes.c_ubyte * 256)()
    try:
        if not user.GetKeyboardState(original):
            raise ValueError("Cannot read button state")
        state = (ctypes.c_ubyte * 256)()
        for msg, down in ((512, 0), (513, 1), (514, 0)):
            if (proc.poll() is not None or roam.pid(control) != proc.pid or gui.GetAncestor(control, 2) != root
                    or not gui.IsWindowEnabled(root) or gui.ClientToScreen(control, xy) != pos):
                raise ValueError("Stale toolbar target")
            state[1] = 128 * down
            if not user.SetKeyboardState(state):
                raise ValueError("No button feedback")
            gui.SendMessageTimeout(control, msg, down, win32api.MAKELONG(*xy), 2, 1500)
            time.sleep(.06)
    finally:
        user.SetKeyboardState(original)
        user.AttachThreadInput(me, tid, False)
    return control


def controls(state):
    import ensemble as e

    info = state.get("capability", {})
    grouped = {}
    for k in info.get("toolbar", []):
        op = e.canvas_control(info["controls"][k])
        grouped.setdefault(op, []).append(k)
    return {op: ids[0] for op, ids in grouped.items() if len(ids) == 1}


def route(state, ops):
    keys = controls(state)
    if (not ops or state.get("view") != "editor" or state.get("project") or "save" not in keys
            or state["capability"].get("visible") != "source"):
        return
    path = []
    for op in ops:
        if op in keys:
            path.append(op)
        elif op == "half" and ("cw" in keys or "ccw" in keys):
            path.extend(["cw" if "cw" in keys else "ccw"] * 2)
        else:
            return
    return path if len(path) <= 4 else None


def same_label(rows, label, x, y):
    hits = [(u, v) for text, u, v in rows if text == label]
    return len(hits) == 1 and abs(hits[0][0] - x) <= 4 and abs(hits[0][1] - y) <= 4


def edit(app, snapshot, bridge, path, ops, event):
    import ensemble as e

    name, proc, root = app
    hwnd, image, items, state = snapshot
    source = path.parent.parent / "inputs" / name
    steps = route(state, ops)
    if not steps or hwnd != root or name != path.name or not e.bound_copy(gui.GetWindowText(root), path):
        raise ValueError("No confirmed document for toolbar")
    keys = controls(state)
    digest = relay.digest(source)
    done = []
    event.update(method="toolbar", predicted=list(steps))

    saved_control = None

    def invoke(op):
        nonlocal saved_control
        key = keys[op]
        label, x, y, kind, _ = items[key]
        rect = (max(x - 24, 0), max(y - 8, 0), x + 24, y + 8)
        live = roam.render(proc, root)
        if (kind != "ocr" or e.canvas_control(label) != op or e.target(proc, root) != root
                or not e.bound_copy(gui.GetWindowText(root), path) or relay.digest(path) != digest
                or live.size != image.size
                or not e.picture_bound(source, live, done)):
            raise ValueError("Toolbar label or canvas changed")
        if live.crop(rect).tobytes() != image.crop(rect).tobytes():
            # A pressed button can stay highlighted. Re-read the label on the original control.
            if (op != "save" or not saved_control or not event.get("retried_save")
                    or not same_label(e.ocr(live.crop((0, 0, live.width, y + 32))), label, x, y)):
                raise ValueError("Toolbar text changed")
            event["label_reconfirmed"] = True
        # Accept a point only inside the same observed control, never an adjacent button.
        hint = event.get("grounding", {})
        point = (x, y)
        if hint.get("accepted") and hint.get("control") == key and hint.get("frame") == state["frame_key"]:
            u, v = hint["accepted"]
            def tile(pos):
                child = root
                screen = gui.ClientToScreen(root, pos)
                for _ in range(14):
                    hit = gui.ChildWindowFromPointEx(child, gui.ScreenToClient(child, screen), 7)
                    if not hit or child == hit or roam.pid(hit) != proc.pid:
                        break
                    child = hit
                    w, h = gui.GetClientRect(child)[2:]
                    if w <= 120 and h <= 90:
                        return child
            candidate = tile((u, v))
            if candidate and candidate == tile(point):
                point = (u, v)
                hint["used"] = True
        control = press(proc, root, point, saved_control if op == "save" else None)
        if op == "save":
            saved_control = control
        event["actions"].append(label)

    for op in steps:
        invoke(op)
        done.append(op)
        for _ in range(10):
            time.sleep(.12)
            if e.target(proc, root) != root:
                raise ValueError("Unexpected canvas dialog")
            current = roam.render(proc, root)
            if e.picture_bound(source, current, done) and not e.picture_bound(source, current, done[:-1]):
                event.setdefault("observed", []).append(op)
                break
        else:
            raise ValueError("No distinct toolbar effect")
    # A preview can repaint while the editor is still finishing its command.
    time.sleep(.24)
    current = roam.render(proc, root)
    if not e.picture_bound(source, current, ops):
        raise ValueError("No final orientation")
    event.update(preview_verified=True)
    savesurface.export(app, bridge, path, ops, event, lambda: invoke("save"))
    if not proof.image_matches(source, path, ops):
        raise ValueError("Toolbar output mismatch")
    event.update(pixels_verified=True, save_verified=True)


def locate(views, snapshot, ops):
    """Match a local prediction to an independently observed named control."""
    _, image, items, state = snapshot
    op = route(state, ops)[0]
    targets = dict(cw="rotate the photo clockwise a quarter turn",
                   ccw="rotate the photo counterclockwise a quarter turn",
                   flip="reflect vertically, exchanging top and bottom",
                   mirror="reflect across the vertical axis, exchanging left and right",
                   half="rotate by a half turn")
    key = controls(state)[op]
    _, x, y, *_ = items[key]
    width = min(960, image.width)
    left = min(image.width - width, x // width * width)
    top = max(0, y - 160)
    region = image.crop((left, top, left + width, min(top + 201, image.height)))
    points = [(u + left, v + top) for u, v in views.locate(region, targets[op])]
    matches = [p for p in points if abs(p[0] - x) <= 24 and y - 42 <= p[1] <= y + 7]
    return dict(frame=state["frame_key"], op=op, candidates=points, control=key,
                accepted=matches[0] if matches else None)
