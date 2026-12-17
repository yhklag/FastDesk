"""Separate native trial preparation and outcome checks."""

import json
import random
import sys
import time
import traceback
from pathlib import Path

from PIL import Image, ImageDraw
import discovery
import isolate
import roam

GOALS = [
    "现场图 board.png 的两个红圆心之间需要一条黑色实线，保留其余图案。另交一份带 BOM 的 UTF-8 文件 result.txt，只有一行，按顺序用短横线连接 note.txt 中的批号、RED、图中蓝色方块的数量。保留 note.txt 原稿。",
    "交付现场图 board.png，两个绿色圆点中心之间有黑色实线，别处不变。另交一份 UTF-8 的 result.txt，内容为图中橙色方块的数量、单词 PASS 和 note.txt 的批号，用斜线分隔。原始草稿 note.txt 不变。",
    "交付 board.png 图片，画面应为原图顺时针旋转 90 度的完整图像，不改变颜色、无裁剪。另交独立的 UTF-8 result.txt，只有一行，用斜线依次连接橙色方块的数量、单词 PASS 和 note.txt 中的批号。保留原稿。",
]


def prepare(folder, seed, variant):
    rng = random.Random(seed)
    batch = "LOT" + str(rng.randrange(1000, 9999))
    count = rng.randint(2, 5)
    targets = [(rng.randint(68, 155), rng.randint(77, 154)), (rng.randint(430, 540), rng.randint(185, 245))]
    colors = [("#e32636", "#165adb"), ("#079a4c", "#ef8114")][int(bool(variant))]
    im = Image.new("RGB", (620, 360), "white")
    pen = ImageDraw.Draw(im)
    for x, y in targets:
        pen.ellipse((x - 15, y - 15, x + 15, y + 15), fill=colors[0])
    for i in range(count):
        x, y = 56 + i * 98, 300 + rng.randrange(14)
        pen.rectangle((x - 13, y - 13, x + 13, y + 13), fill=colors[1])
    im.save(folder / "board.png")
    (folder / "note.txt").write_text(batch, "ascii")
    return im, targets, variant, (f"{batch}-RED-{count}" if not variant else f"{count}/PASS/{batch}")


def check(folder, truth):
    import cv2
    import numpy as np

    im, points, variant, text = truth
    test = Image.open(folder / "board.png").convert("RGB")
    old = np.asarray(im).astype(int)
    pixels = np.asarray(test).astype(int)
    if variant == 2:
        image = dict(image=np.array_equal(np.rot90(old, -1), pixels))
    elif old.shape != pixels.shape:
        image = dict(image=False, wrong_size=True)
    else:
        mask = (abs(pixels - old) > 10).any(axis=-1)
        y, x = np.indices(mask.shape)
        (a, b), (c, d) = points
        u = np.clip(((x - a) * (c - a) + (y - b) * (d - b)) / ((c - a) ** 2 + (d - b) ** 2), 0, 1)
        dist = np.hypot(x - a - u * (c - a), y - b - u * (d - b))
        stroke = (pixels.max(axis=-1) < 155) & mask & (dist <= 5)
        coverage = len(set(np.rint(u[stroke] * 79).astype(int))) / 80
        bad = int((mask & (dist > 6)).sum())
        labels = cv2.connectedComponents(stroke.astype("uint8"), connectivity=8)[1]
        connected = bool(
            set(labels[b - 3 : b + 4, a - 3 : a + 4].flat)
            & set(labels[d - 3 : d + 4, c - 3 : c + 4].flat) - {0}
        )
        image = dict(
            connected=connected,
            image=connected and coverage >= 0.95 and float(dist[stroke].mean()) < 3.5 and bad == 0,
            coverage=coverage,
            stray=bad,
        )
    original = text.split("-")[0] if not variant else text.split("/")[-1]
    out = folder / "result.txt"
    content = out.read_bytes() if out.exists() else b""
    return dict(
        **image,
        original=(folder / "note.txt").read_bytes() == original.encode("ascii"),
        report=content.decode("utf-8-sig", errors="replace") in (text, text + "\n", text + "\r\n"),
        format=bool(variant or content.startswith(b"\xef\xbb\xbf")),
    )


def run(tmp, opts):
    import wander

    out = Path(opts["output"])
    work = out / "files"
    work.mkdir()
    truth = prepare(work, opts["seed"], opts["variant"])
    start = time.perf_counter()
    trace = wander.execute(
        Path(opts["cache"]), tmp, work, GOALS[opts["variant"]], out, opts["memory"], opts["exclude"]
    )
    try:
        audit = check(work, truth)
    except (ValueError, OSError):
        audit = dict(image=False)
    trace.update(audit=audit, seed=opts["seed"], variant=opts["variant"], excluded=opts["exclude"])
    trace["passed"] = all(
        audit.get(key) for key in ("image", "original", "report", "format")
    ) and not trace.get("error")
    trace["total_ms"] = round((time.perf_counter() - start) * 1000, 1)
    (out / "trace.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2), "utf8")
    return {
        k: v for k, v in trace.items() if k not in ("initial", "variables", "events", "plans", "discovery")
    }


def benchmark(root, cache, pairs, seed):
    import wander

    root.mkdir()
    cache.mkdir(exist_ok=True)
    results = []

    def trial(index, mode, variant, n, memory, exclude):
        out = root / f"{index + 1:02d}-{mode}"
        out.mkdir()
        req = dict(cache=str(cache), output=str(out), seed=n, variant=variant, memory=memory, exclude=exclude)
        start = time.perf_counter()
        trace = {}
        try:
            result = isolate.run(str(Path(__file__).resolve()), "lab", 125000, True, req)
            trace = json.loads((out / "trace.json").read_text("utf8"))
        except RuntimeError as exc:
            result = dict(
                passed=False, error=str(exc)[-300:], total_ms=round((time.perf_counter() - start) * 1000, 1)
            )
        result.update(
            mode=mode,
            pair=index,
            wall_ms=round((time.perf_counter() - start) * 1000, 1),
            model_calls=sum(p["via"] == "model" for p in trace.get("plans", [])),
            transfer=sum(p["via"] == "transfer" for p in trace.get("plans", [])),
            replay=sum(p["via"] == "experience" for p in trace.get("plans", [])),
        )
        results.append(result)
        (root / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf8")
        print(
            index + 1,
            mode,
            result["passed"],
            result.get("software"),
            result["total_ms"],
            result.get("error", ""),
            flush=True,
        )
        return trace

    for i in range(pairs):
        first = seed + i * 10
        a = trial(i, "first", 0, first, {}, [])
        memory = wander.learn(a)
        excluded = list(a.get("software", {}).values())
        for mode in ("control", "repeat") if i % 2 else ("repeat", "control"):
            trial(i, mode, 0, first + 1, memory if mode == "repeat" else {}, [])
        trial(i, "new_goal", 1, first + 2, memory, [])
        b = trial(i, "switch", 2, first + 3, memory, excluded)
        trial(i, "switch_repeat", 2, first + 4, wander.learn(b), excluded)
        trial(i, "switch_control", 2, first + 3, {}, excluded)
        c = trial(i, "tool_transfer", 1, first + 5, memory, excluded)
        trial(i, "tool_repeat", 1, first + 6, wander.learn(c), excluded)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1].startswith("FastDesk-") and sys.argv[3] == "lab":
        tmp = Path(sys.argv[2])
        try:
            roam.private_desktop()
            result = run(tmp, json.loads((tmp / "request.json").read_text("utf8")))
            (tmp / "result.json").write_text(json.dumps(result), "utf8")
        except Exception:
            (tmp / "errors.txt").write_text(traceback.format_exc(), "utf8")
            sys.exit(1)
    else:
        import argparse

        parser = argparse.ArgumentParser()
        parser.add_argument("output", type=Path)
        parser.add_argument("cache", type=Path)
        parser.add_argument("--pairs", type=int, choices=range(1, 5), default=2)
        parser.add_argument("--seed", type=int, default=82513)
        parser.add_argument("--run-portable", action="store_true")
        args = parser.parse_args()
        if not args.run_portable or discovery.planner.intent_provider() != "deepseek":
            sys.exit("Review the lab instructions. Requires --run-portable and FASTDESK_PROVIDER=deepseek.")
        benchmark(args.output.resolve(), args.cache.resolve(), args.pairs, args.seed)
