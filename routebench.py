import sys
import traceback
import json
import time
import hashlib
from pathlib import Path
import discovery
import roam
import isolate
import surface
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps

GOALS = [
    "交付 terrain.png 上的巡查路线。brief.pdf 是巡查顺序图例，按上面色标从左到右的次序，在地形图上把对应的站点圆心用细黑线依次连成折线。不要连其他站点，保留地形和原始图例。",
    "交付复核标记后的现场照片 floor.png。参考单 card.jpg 上的色签指定了要复核的两个灯号，只将现场中同色灯号的中心用黑色叉号标记（叉号每条对角线横跨16个原图像素，纵跨16个原图像素），其余灯号及背景保持不变，参考单原样保留。",
    "交付竖版的 terrain.png。按 brief.pdf 两枚色签的先后，原图中同色圆点分别应在成品左上、右上。照片要完整，保持比例与原有像素，不裁剪、不画线，参考文件不变。",
    "交付完整竖版 archive.png。detail.pdf 上从左到右两张局部照片所示的区域，在成品中应分别位于左上、右上。保持原始像素，不得裁剪、补画或修改参考文件。",
]


def make(w, v, seed=334, pose=0):
    import random
    import skimage.data as data

    rng = random.Random(seed)
    if v == 3:
        name = ("coffee.png", "coins.png")[seed % 2]
        original = Image.open(Path(data.__file__).parent / name).convert("L").convert("RGB")
        photo = ImageOps.fit(original, (580, 360))
        guide = Image.new("RGB", (444, 180), "#283640")
        corners = [(30, 20), (350, 20), (30, 195), (350, 195)]
        for j, i in enumerate(((0, 2), (2, 0), (1, 3), (3, 1))[pose]):
            x, y = corners[i]
            x += rng.randrange(-9, 10)
            y += rng.randrange(-9, 10)
            patch = photo.crop((x, y, x + 195, y + 140))
            guide.paste(patch, (15 + j * 218, 20))
        guide.save(w / "detail.pdf", quality=95, resolution=100)
        photo.save(w / "archive.png")
        return photo, []
    c = ["#ed3761", "#00bcef", "#ff9d23", "#2ed074", "#b346ff"]
    colors = rng.sample(c, 3 if v == 0 else 2)
    rng.shuffle(c)
    if v == 2:
        colors = [c[i] for i in ((0, 2), (2, 0), (1, 3), (3, 1))[pose]]
    guide = Image.new("RGB", (432, 188), "#1c293a")
    d = ImageDraw.Draw(guide)
    for i, k in enumerate(colors):
        x = int((i + 1) * 432 / (len(colors) + 1))
        d.rounded_rectangle([x - 29, 65, x + 29, 123], 10, k)
    guide.save(
        w / ("detail.pdf" if v == 3 else "card.jpg" if v == 1 else "brief.pdf"), quality=96, resolution=100
    )
    photo = ImageOps.fit(
        Image.open(Path(data.__file__).parent / ("rocket.jpg" if v else "gravel.png")).convert("RGB"),
        (580, 360),
    )
    if not v:
        photo = ImageOps.colorize(photo.convert("L"), "#122439", "#929e88")
    d = ImageDraw.Draw(photo)
    points = {}
    for (x, y), col in zip([(90, 79), (457, 81), (128, 268), (486, 256), (295, 180)], c):
        x += rng.randrange(-18, 19)
        y += rng.randrange(-19, 20)
        d.ellipse((x - 17, y - 17, x + 17, y + 17), fill="#ecf2ff")
        d.ellipse((x - 14, y - 14, x + 14, y + 14), fill=col)
        points[col] = (x, y)
    photo.save(w / ("archive.png" if v == 3 else "floor.png" if v == 1 else "terrain.png"))
    return photo, [points[k] for k in colors]


def target_file(w, v):
    return w / ("archive.png" if v == 3 else "floor.png" if v == 1 else "terrain.png")


def audit(w, v, truth, pose=0):
    original, points = truth
    after = Image.open(target_file(w, v)).convert("RGB")
    if v in (2, 3):
        transposed = np.asarray(original).transpose(1, 0, 2)
        if pose & 1:
            transposed = transposed[:, ::-1]
        if pose & 2:
            transposed = transposed[::-1]
        return dict(image=np.array_equal(np.asarray(after), transposed))
    if after.size != original.size:
        return {"image": False}
    a = np.asarray(original)
    b = np.asarray(after)
    changed = (a != b).any(axis=2)
    ink = changed & (b.max(axis=2) < 95)
    lines = []
    if not v:
        lines = list(zip(points, points[1:]))
    else:
        for x, y in points:
            for sign in [-1, 1]:
                lines.append(((x - 8, y - 8 * sign), (x + 8, y + 8 * sign)))
    cover = []
    allowed = np.zeros(ink.shape, "uint8")
    for p, q in lines:
        mask = np.zeros(ink.shape, "uint8")
        cv2.line(mask, p, q, 1)
        cv2.line(allowed, p, q, 1, 7 if not v else 11)
        segment = cv2.dilate(ink.astype("uint8"), np.ones((5, 5), "uint8"))
        cover.append(round(float(segment[mask == 1].mean()), 3))
    stray = int((changed & ~allowed.astype(bool)).sum())
    connected = cv2.connectedComponents(ink.astype("uint8"))[1]

    def near(x, y):
        return set(connected[y - 3 : y + 4, x - 3 : x + 4].flat) - {0}

    if not v:
        joined = bool(set.intersection(*(near(x, y) for x, y in points)))
    else:
        joined = all(
            near(x, y) and all(near(x, y) & near(x + i, y + j) for i in (-7, 7) for j in (-7, 7))
            for x, y in points
        )
    return dict(
        image=joined
        and min(cover) >= 0.98
        and stray == 0
        and ink.sum() <= sum(max(abs(a - b) for a, b in zip(p, q)) + 1 for p, q in lines) * (7 if v else 3.5),
        coverage=cover,
        connected=joined,
        stray=stray,
        ink=int(ink.sum()),
    )


def run(tmp, x):
    roam.private_desktop()
    out = Path(x["out"])
    w = out / "files"
    w.mkdir()
    v = x["variant"]
    pose = x.get("pose", 0)
    truth = make(w, v, x["seed"], pose)
    guide = w / ("detail.pdf" if v == 3 else "card.jpg" if v == 1 else "brief.pdf")
    old = guide.read_bytes()
    mark = time.perf_counter()
    t = surface.execute(
        Path(x["cache"]),
        tmp,
        w,
        GOALS[v],
        out,
        x.get("memory"),
        x.get("exclude", []),
        spacing=x.get("spacing", 2048),
    )
    a = audit(w, v, truth, pose)
    a["image"] = bool(a["image"])
    a["guide"] = guide.read_bytes() == old
    t.update(audit=a, pose=pose, seed=x["seed"], variant=v, excluded=x.get("exclude", []))
    t["passed"] = (
        a["image"] and a["guide"] and len(set(t.get("software", {}).values())) == 2 and not t.get("error")
    )
    drags = [e for e in t["events"] if "send_ms" in e]
    t["send_ms"] = round(sum(e["send_ms"] for e in drags), 3)
    t["messages"] = sum(e["messages"] for e in drags)
    t["pixels"] = hashlib.sha256(
        np.asarray(Image.open(target_file(w, v)).convert("RGB")).tobytes()
    ).hexdigest()
    t["total_ms"] = round((time.perf_counter() - mark) * 1000, 1)
    (out / "trace.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), "utf8")
    return {
        k: v for k, v in t.items() if k not in ("discovery", "views", "plans", "events", "attempts", "goal")
    }


if (
    __name__ == "__main__"
    and len(sys.argv) == 4
    and sys.argv[1].startswith("FastDesk-")
    and sys.argv[3] == "lab"
):
    tmp = Path(sys.argv[2])
    try:
        z = run(tmp, json.loads((tmp / "request.json").read_text("utf8")))
        (tmp / "result.json").write_text(json.dumps(z))
    except Exception:
        (tmp / "errors.txt").write_text(traceback.format_exc(), "utf8")
        sys.exit(1)


def benchmark(root, cache, seed, pairs):
    root.mkdir()
    cache.mkdir(exist_ok=True)
    rows = []

    def trial(group, mode, v, n, prior=None, exclude=(), spacing=2048, pose=0):
        out = root / f"{group + 1:02d}-{mode}"
        out.mkdir()
        req = dict(
            cache=str(cache),
            out=str(out),
            seed=n,
            variant=v,
            pose=pose,
            memory=surface.learn(prior or {}),
            exclude=list(exclude),
            spacing=spacing,
        )
        start = time.perf_counter()
        t = {}
        try:
            row = isolate.run(str(Path(__file__).resolve()), "lab", 165000, True, req)
            t = json.loads((out / "trace.json").read_text("utf8"))
        except (RuntimeError, OSError, ValueError) as exc:
            row = dict(
                passed=False, error=str(exc)[-175:], total_ms=round((time.perf_counter() - start) * 1000, 1)
            )
        row.update(mode=mode, group=group, wall_ms=round((time.perf_counter() - start) * 1000, 1))
        rows.append(row)
        (root / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf8")
        print(
            group + 1,
            mode,
            row["passed"],
            row.get("software"),
            row["total_ms"],
            row.get("error", ""),
            flush=True,
        )
        return t

    for g in range(pairs):
        n = seed + g * 20
        first = trial(g, "first", 0, n)
        for mode in ["repeat", "dense", "control"] if not g % 2 else ["control", "dense", "repeat"]:
            trial(
                g,
                mode,
                0,
                n + 1,
                first if mode != "control" else None,
                spacing=4 if mode == "dense" else 2048,
            )
        trial(g, "orientation", 2, n + 2, first)
        excluded = list(first.get("software", {}).values())
        for mode in ["switch", "switch_control"] if not g % 2 else ["switch_control", "switch"]:
            result = trial(g, mode, 1, n + 3, first if mode == "switch" else None, excluded)
            if mode == "switch":
                switched = result
        trial(g, "switch_repeat", 1, n + 4, switched, excluded)
        detail = trial(g, "detail", 3, n + 5, first, pose=(2 * g) % 4)
        trial(g, "detail_repeat", 3, n + 6, detail, pose=(2 * g + 1) % 4)


if __name__ == "__main__" and not (len(sys.argv) == 4 and sys.argv[1].startswith("FastDesk-")):
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--pairs", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--seed", type=int, default=712907)
    parser.add_argument("--run-portable", action="store_true")
    args = parser.parse_args()
    if not args.run_portable or discovery.planner.intent_provider() != "deepseek":
        sys.exit("Requires --run-portable and FASTDESK_PROVIDER=deepseek. Review the security notes first.")
    benchmark(args.output.resolve(), args.cache.resolve(), args.seed, args.pairs)
