"""Relative geometry from one clean, coloured chart. Never infer axis values."""
import asyncio
import time

import native


def direction(delta, span):
    return "flat" if abs(delta) < 0.08 * span else "up" if delta > 0 else "down"


def analyze(png):
    import cv2
    import numpy as np

    image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Unreadable window image")
    height, width = image.shape[:2]
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = ((hsv[:, :, 1] >= 85) & (hsv[:, :, 2] >= 70)).astype("uint8")
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    total = int(mask.sum())
    if not 2 <= count <= 1500 or total < 100:
        raise RuntimeError("No isolated coloured series")
    objects = [(i, *map(int, stats[i])) for i in range(1, count) if stats[i, 4] >= 24]
    series = [o for o in objects if o[3] >= width * 0.55]
    if len(series) == 1:
        index, x, y, w, h, area = series[0]
        if h < 12 or area < total * 0.90 or area > w * h * 0.24:
            raise RuntimeError("Ambiguous line plot")
        region = labels[y:y+h, x:x+w] == index
        top = region.argmax(axis=0)
        bottom = h - 1 - region[::-1].argmax(axis=0)
        if (np.any(bottom - top + 1 > region.sum(axis=0) + 2) or
                np.median(region.sum(axis=0)) > max(8, height * 0.04)):
            raise RuntimeError("Overlapping or thick curves")
        mid = (top + bottom) / 2
        edge = max(2, w // 100)
        delta = np.median(mid[:edge]) - np.median(mid[-edge:])
        return {"kind": "line", "direction": direction(delta, h),
                "peak_x_fraction": round(float(mid.argmin()) / (w-1), 3),
                "trough_x_fraction": round(float(mid.argmax()) / (w-1), 3)}

    bars = sorted([o for o in objects if o[3] >= 5 and o[4] >= 10], key=lambda o: o[1])
    if not 5 <= len(bars) <= 200 or sum(b[-1] for b in bars) < total * 0.90:
        raise RuntimeError("No dominant series")
    widths = [b[3] for b in bars]
    gaps = np.diff([b[1] + b[3] / 2 for b in bars])
    if (max(widths) > min(widths) * 1.35 or gaps.min() <= max(widths) or
            gaps.max() > 1.25 * gaps.min() or gaps.sum() < width * 0.45):
        raise RuntimeError("Irregular spacing or multiple series")
    tops, ends, centers, kinds = [], [], [], set()
    for i, x, y, w, h, area in bars:
        region = labels[y:y+h, x:x+w] == i
        tops.append(y)
        ends.append(y+h)
        body = np.flatnonzero(region[:, :2].any(axis=1) & region[:, -2:].any(axis=1))
        if len(body) < 3 or np.any(np.diff(body) != 1):
            raise RuntimeError("Unclear body")
        centers.append(y + (body[0] + body[-1]) / 2)
        if area >= w*h*0.94:
            kinds.add("bars")
        else:
            wick = np.vstack((region[:body[0]], region[body[-1]+1:]))
            if (body[0] < 2 or body[-1] > h-3 or
                    np.any(np.abs(np.where(wick)[1] - (w-1)/2) > max(2, w*0.22))):
                raise RuntimeError("Unclear wick")
            kinds.add("candles")
    if len(kinds) != 1 or ("bars" in kinds and max(ends)-min(ends) > 2):
        raise RuntimeError("Mixed series or inconsistent baseline")
    peak = tops.index(min(tops))
    low = ends.index(max(ends)) if "candles" in kinds else tops.index(max(tops))
    return {"kind": kinds.pop(), "count": len(bars), "peak_1based": peak+1,
            "trough_1based": low+1, "direction": direction(centers[0]-centers[-1], max(ends)-min(tops))}


async def read(runner, app, title, pid=None):
    async with runner.lock:
        start = time.perf_counter()
        window = native.Window({"app": app, "title": title})
        if pid is not None and window.identity[1] != pid:
            raise RuntimeError("Process does not match")
        png = await asyncio.to_thread(window.capture)
        result = await asyncio.to_thread(analyze, png)
        if await asyncio.to_thread(window.capture) != png:
            raise RuntimeError("Chart changed during readback")
        return {**result, "status": "relative_only",
                "elapsed_ms": round(1000 * (time.perf_counter() - start), 2)}
