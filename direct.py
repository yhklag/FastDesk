"""Bounded native input for isolated, already registered surfaces."""

import time
import win32api
import win32gui as gui

import roam
import native


def target(proc, h, point):
    if roam.active(proc) != h:
        raise ValueError("stale window")
    origin = gui.ClientToScreen(h, tuple(point))
    child = h
    for _ in range(12):
        p = gui.ScreenToClient(child, origin)
        _, _, w, b = gui.GetClientRect(child)
        if not (0 <= p[0] < w and 0 <= p[1] < b):
            raise ValueError("outside window")
        found = gui.ChildWindowFromPointEx(child, p, 7)
        if found == child:
            return child, p
        if not found or roam.pid(found) != proc.pid:
            raise ValueError("unsafe child")
        child = found
    raise ValueError("ambiguous surface")


def press(proc, h, point):
    child, p = target(proc, h, point)
    lp = win32api.MAKELONG(*p)
    gui.PostMessage(child, 512, 0, lp)
    gui.PostMessage(child, 513, 1, lp)
    gui.PostMessage(child, 514, 0, lp)


def stroke(proc, h, box, start, end, step=2048):
    x, y, w, b = box
    if not all(x <= i < x + w and y <= j < y + b for i, j in (start, end)):
        raise ValueError("outside registered surface")
    child, a = target(proc, h, start)
    last, z = target(proc, h, end)
    if last != child:
        raise ValueError("crosses surface")
    distance = max(abs(s - t) for s, t in zip(a, z))
    if distance > 2048:
        raise ValueError("long stroke")
    n = max(1, (distance + step - 1) // step)

    def point(k):
        return win32api.MAKELONG(*(round(s + (t - s) * k / n) for s, t in zip(a, z)))

    before = time.perf_counter()
    native.send(child, 512, 0, point(0))
    native.send(child, 513, 1, point(0))
    try:
        for k in range(1, n + 1):
            native.send(child, 512, 1, point(k))
    finally:
        native.send(child, 514, 0, point(n))
    return dict(messages=n + 3, send_ms=round(1000 * (time.perf_counter() - before), 2), length=distance)
