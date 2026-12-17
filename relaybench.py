"""External evaluator. Generate synthetic inputs and check native edits independently."""

import json
import random
import shutil
import sys
import time
import traceback
import wave
from pathlib import Path

import isolate
import relay
import seek

GOALS = [
    "交付倒带开场素材。sting.wav 要完整倒放，若原始 cover.bmp 中大圆是红色，还要将全部采样的正负号反转。封面要成为原图的彩色负片，且原音频波形振幅更大的一半在左就把原封面顺时针转九十度，在右就逆时针转九十度。长度、精度和像素细节不变，直接更新两份交付副本。",
    "交付展台双面灯箱的印前文件。map.bmp 要变为灰度图，图中大箭头最终朝向必须与 badge.png 原图的大箭头一致。badge.png 要变为彩色负片，同时若原地图中大圆为红色则徽标需左右镜像，蓝色则上下镜像。两份交付副本原格式，保持像素细节，不裁切。",
]


def make(work, v, seed):
    import numpy as np
    from PIL import Image, ImageDraw

    rng = random.Random(seed)
    color = rng.choice(["red", "blue"])
    side = rng.randrange(2)

    def sign(name, angle, tint):
        img = Image.new("RGB", (480, 320), "#efeee2")
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle((6, 6, 473, 313), 20, fill="#f9f6ec", outline="#16334f", width=8)
        draw.ellipse((37, 87, 181, 231), fill=tint)
        for i in range(8):
            draw.rectangle(
                (201 + 30 * i, 268, 215 + 30 * i, 282), fill=tuple(rng.randrange(255) for j in range(3))
            )
        draw.polygon(
            [(214, 122), (327, 122), (327, 60), (448, 160), (327, 260), (327, 198), (214, 198)],
            fill="#122334",
        )
        if angle:
            img = img.transpose(angle)
        img.save(work / name)

    from PIL.Image import Transpose as T

    if not v:
        sign("cover.bmp", None, color)
        rate = 22050
        t = np.arange(rate * 4) / rate
        freq = rng.randint(80, 240)
        values = np.sin(t * 2 * np.pi * freq) * np.where((t < 2) == (side == 0), 27000, 4200)
        with wave.open(str(work / "sting.wav"), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(rate)
            f.writeframes(values.astype("<i2").tobytes())
    else:
        sign("map.bmp", None, color)
        sign("badge.png", T.ROTATE_90 if side else T.ROTATE_270, "#ef9910")


def grade(src, work, v):
    import numpy as np
    from PIL import Image, ImageOps
    from PIL.Image import Transpose as T

    def picture(root, n):
        with Image.open(root / n) as im:
            return im.convert("RGB"), im.format

    def samples(root, n):
        with wave.open(str(root / n), "rb") as f:
            return f.getparams()[:4], np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(int)

    status = {}

    def compare(n, expected, gray=False):
        result, fmt = picture(work, n)
        target = np.asarray(expected, dtype=int)
        a = np.asarray(result, dtype=int)
        same = a.shape == target.shape and fmt == picture(src, n)[1]
        if gray:
            # Native grayscale coefficients vary. Require neutral pixels and match all major regions.
            ok = same and np.ptp(a, axis=2).max() == 0 and np.max(np.abs(a - target)) <= 1
        else:
            ok = same and np.array_equal(a, target)
        status[n] = dict(
            ok=bool(ok),
            format=fmt,
            size=result.size,
            mae=round(float(np.mean(np.abs(a - target))), 3) if same else None,
        )

    if not v:
        art, _ = picture(src, "cover.bmp")
        info, original = samples(src, "sting.wav")
        fmt, actual = samples(work, "sting.wav")
        reverse = original[::-1] * (-1 if art.getpixel((100, 155))[0] > 150 else 1)
        status["sting.wav"] = dict(
            ok=bool(info == fmt and np.array_equal(actual, reverse)),
            samples=len(actual),
            mismatch=int(np.count_nonzero(actual != reverse)) if len(actual) == len(reverse) else -1,
        )
        power = [np.abs(p).mean() for p in np.array_split(original, 2)]
        compare(
            "cover.bmp", ImageOps.invert(art).transpose(T.ROTATE_270 if power[0] > power[1] else T.ROTATE_90)
        )
    else:
        m, _ = picture(src, "map.bmp")
        badge, _ = picture(src, "badge.png")
        red = m.getpixel((100, 155))[0] > 150
        compare(
            "badge.png", ImageOps.invert(badge).transpose(T.FLIP_LEFT_RIGHT if red else T.FLIP_TOP_BOTTOM)
        )
        tip = np.asarray(badge)[34:62, 155:165].mean() < 110
        compare(
            "map.bmp", m.transpose(T.ROTATE_90 if tip else T.ROTATE_270).convert("L").convert("RGB"), True
        )
    return status


def run(tmp, x):
    out = Path(x["out"])
    src = out / "inputs"
    work = out / "delivery"
    src.mkdir()
    v = x["variant"]
    make(src, v, x["seed"])
    originals = {p.name: p.read_bytes() for p in src.iterdir()}
    shutil.copytree(src, work)
    mark = time.perf_counter()
    t = relay.execute(
        Path(x["cache"]),
        tmp,
        work,
        GOALS[v],
        out,
        x.get("exclude", []),
        x.get("memory", {}),
        x.get("parallel", True),
    )
    t.update(variant=v, seed=x["seed"], excluded=x.get("exclude", []))
    try:
        t["checks"] = grade(src, work, v)
    except Exception as exc:
        t.update(checks={}, error=str(exc)[:88])
    t["original"] = all((src / n).read_bytes() == b for n, b in originals.items())
    apps = set(t.get("software", {}).values())
    t["passed"] = bool(
        not t.get("error")
        and t["original"]
        and len(t["checks"]) == 2
        and all(r["ok"] for r in t["checks"].values())
        and len(apps) == 2
        and not apps.intersection(set(t["excluded"]) | relay.PAST)
    )
    t["total_ms"] = seek.ms(mark)
    (out / "trace.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), "utf8")
    return {
        k: v
        for k, v in t.items()
        if k not in ("events", "goal", "decisions", "frames", "steps", "memory", "candidates")
    }


if (
    __name__ == "__main__"
    and len(sys.argv) == 4
    and sys.argv[1].startswith("FastDesk-")
    and sys.argv[3] == "trial"
):
    tmp = Path(sys.argv[2])
    try:
        z = run(tmp, json.loads((tmp / "request.json").read_text("utf8")))
        (tmp / "result.json").write_text(json.dumps(z), "utf8")
    except Exception:
        (tmp / "errors.txt").write_text(traceback.format_exc(), "utf8")
        sys.exit(1)


def benchmark(root, cache, seed, pairs):
    root.mkdir()
    cache.mkdir(exist_ok=True)
    rows = []

    def trial(group, mode, v, n, previous=None, exclude=()):
        out = root / f"{group+1:02d}-{mode}"
        out.mkdir()
        req = dict(
            cache=str(cache),
            out=str(out),
            seed=n,
            variant=v,
            exclude=list(exclude),
            memory=relay.learn(previous or {}),
        )
        mark = time.perf_counter()
        t = {}
        try:
            result = isolate.run(str(Path(__file__).resolve()), "trial", 210000, True, req)
            t = json.loads((out / "trace.json").read_text("utf8"))
        except (RuntimeError, OSError, ValueError) as e:
            result = dict(passed=False, error=str(e)[-160:], total_ms=seek.ms(mark))
        row = {
            k: v
            for k, v in result.items()
            if k
            not in (
                "plan",
                "scores",
                "timeline",
                "perception",
                "attempts",
                "evidence",
                "state",
                "review",
                "resolved",
            )
        }
        row.update(group=group, mode=mode, wall_ms=seek.ms(mark))
        rows.append(row)
        (root / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf8")
        print(
            group + 1,
            mode,
            row["passed"],
            row["total_ms"],
            row.get("software"),
            row.get("error", ""),
            flush=True,
        )
        return t

    for g in range(pairs):
        n = seed + g * 20
        first = trial(g, "first", 0, n)
        for a in ([True, False] if not g % 2 else [False, True]):
            trial(g, "repeat" if a else "control", 0, n + 1, first if a else None)
        excluded = list(first.get("software", {}).values())
        for a in ([True, False] if not g % 2 else [False, True]):
            t = trial(g, "switch" if a else "switch_control", 1, n + 2, first if a else None, excluded)
            if a:
                switched = t
        for a in ([False, True] if not g % 2 else [True, False]):
            trial(g, "switch_repeat" if a else "fresh", 1, n + 3, switched if a else None, excluded)


if __name__ == "__main__" and not (len(sys.argv) == 4 and sys.argv[1].startswith("FastDesk-")):
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--pairs", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--seed", type=int, default=414009)
    parser.add_argument("--run-portable", action="store_true")
    args = parser.parse_args()
    if not args.run_portable or seek.planner.intent_provider() != "deepseek":
        sys.exit("Review the security notes. Requires --run-portable and FASTDESK_PROVIDER=deepseek.")
    benchmark(args.output.resolve(), args.cache.resolve(), args.seed, args.pairs)
