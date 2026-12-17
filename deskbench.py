"""Non-image desktop trials. Only the evaluator sees inputs before launch and the expected answer."""

from pathlib import Path
import json
import random
import string
import sys
import time
import traceback
import isolate
import seek

GOALS = [
    "给值班组交付 带 BOM 的 UTF-8 文件 dispatch.txt，以及内容一致的 dispatch.html 网页版。依据 events.srt 中按时间更新的工单和 roster.txt 的负责人表，只列每个工单最后状态为 OPEN 的记录，按编号升序。首行 id,owner,units，数据行用英文逗号，末行 TOTAL 加一个空格和总件数。两份原件不变。",
    "交付 claim.txt。lost.pdf 为三件失物的照片和各自代号。用 prices.txt 的代号表为饮品、支付用的硬币各找出保管柜和标价，排除其他物品。按饮品在前、硬币在后，各写一行 代号,柜号,标价，最后一行写 SUM 和空格及合计，不写表头。保留两个原件。",
]


def make(work, variant, seed):
    rng = random.Random(seed)
    if not variant:
        names = rng.sample(
            ["Iris", "Oscar", "Gina", "Adam", "Betty", "Peter", "Emma", "David", "Max", "Frank"], 4
        )
        ids = sorted(rng.sample(range(21, 89), 4))
        people = dict(zip(ids, names))
        sequence = rng.sample(ids, 4)
        a, b, c, d = sequence
        rows = [(a, "OPEN"), (b, "OPEN"), (c, "CLOSED"), (d, "OPEN"), (a, "CLOSED"), (c, "OPEN"), (b, "OPEN")]
        body = []
        jobs = {}
        for i, (code, state) in enumerate(rows, 1):
            count = rng.randint(2, 9)
            body.append(f"{i}\n00:00:{i*3:02d},000 --> 00:00:{i*3+2:02d},000\n{code} {state} {count}")
            jobs[code] = count if state == "OPEN" else 0
        (work / "events.srt").write_text("\n\n".join(body) + "\n", "utf8")
        (work / "roster.txt").write_text(
            "id,owner\n" + "\n".join(f"{k},{people[k]}" for k in rng.sample(ids, 4)) + "\n", "utf8"
        )
        return "dispatch.txt", "\n".join(
            ["id,owner,units"]
            + [f"{k},{people[k]},{jobs[k]}" for k in ids if jobs[k]]
            + [f"TOTAL {sum(jobs.values())}"]
        )
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    import skimage.data

    photos = [
        "coffee.png",
        "coins.png",
        rng.choice(["chelsea.png", "rocket.jpg", "clock_motion.png", "motorcycle_left.png"]),
    ]
    codes = rng.sample(["BLUE", "PINK", "LIME", "GOLD", "JADE", "NOVA", "WEST", "EAST"], 3)
    lockers = rng.sample(["F2", "H7", "T3", "R4", "B6", "P8", "A9"], 3)
    prices = rng.sample(range(10, 44), 3)
    page = Image.new("RGB", (900, 340), "#303B4B")
    pen = ImageDraw.Draw(page)
    font = ImageFont.truetype("arialbd.ttf", 46)
    for j, i in enumerate(rng.sample(range(3), 3)):
        img = Image.open(Path(skimage.data.__file__).parent / photos[i]).convert("RGB")
        page.paste(ImageOps.fit(img, (276, 221)), (j * 300 + 12, 14))
        pen.text((150 + 300 * j, 285), codes[i], fill="white", font=font, anchor="mm")
    page.save(work / "lost.pdf", resolution=96, quality=96)
    table = [f"{a},{b},{c}" for a, b, c in zip(codes, lockers, prices)]
    (work / "prices.txt").write_text("tag,locker,price\n" + "\n".join(rng.sample(table, 3)) + "\n", "utf8")
    return "claim.txt", "\n".join([*table[:2], f"SUM {sum(prices[:2])}"])


def run(tmp, x):
    out = Path(x["out"])
    work = out / "files"
    work.mkdir()
    v = x["variant"]
    name, expected = make(work, v, x["seed"])
    before = {p.name: p.read_bytes() for p in work.iterdir()}
    start = time.perf_counter()
    t = seek.execute(Path(x["cache"]), tmp, work, GOALS[v], out, x.get("exclude", []), x.get("memory", {}))
    product = work / name
    exists = product.is_file()
    actual = product.read_text("utf-8-sig", errors="replace").rstrip("\n") if exists else ""
    exports = {}
    if not v:
        import html, re

        exports["bom"] = exists and product.read_bytes().startswith(b"\xef\xbb\xbf")
        report = work / "dispatch.html"
        text = report.read_text("utf8", errors="replace") if report.exists() else ""
        body = re.search(r"<body[^>]*>(.*?)</body>", text, re.I | re.S)
        clean = html.unescape(re.sub(r"<[^>]+>", "", body.group(1))) if body else ""
        exports["html"] = bool(body and "".join(clean.split()) == "".join(expected.split()))
    t["exports"] = exports
    original = all((work / k).is_file() and (work / k).read_bytes() == b for k, b in before.items())
    apps = set(t.get("software", {}).values())
    t.update(
        variant=v,
        seed=x["seed"],
        excluded=x.get("exclude", []),
        expected=expected,
        actual=actual,
        original=original,
        produced=exists,
    )
    t["passed"] = (
        all(exports.values())
        and original
        and exists
        and expected == actual
        and len(apps) == 2
        and not apps.intersection(t["excluded"])
        and not t.get("error")
    )
    t["total_ms"] = round((time.perf_counter() - start) * 1000, 1)
    (out / "trace.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), "utf8")
    return {
        k: v
        for k, v in t.items()
        if k not in ("observations", "events", "goal", "expected", "actual", "decisions")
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
            memory=seek.learn(previous or {}),
        )
        mark = time.perf_counter()
        t = {}
        try:
            result = isolate.run(str(Path(__file__).resolve()), "trial", 210000, True, req)
            t = json.loads((out / "trace.json").read_text("utf8"))
        except (RuntimeError, OSError, ValueError) as e:
            result = dict(passed=False, error=str(e)[-160:], total_ms=seek.ms(mark))
        row = {
            k: v for k, v in result.items() if k not in ("plan", "scores", "attempts", "evidence", "state")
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
    parser.add_argument("--seed", type=int, default=408471)
    parser.add_argument("--run-portable", action="store_true")
    args = parser.parse_args()
    if not args.run_portable or seek.planner.intent_provider() != "deepseek":
        sys.exit("Review the security notes. Requires --run-portable and FASTDESK_PROVIDER=deepseek.")
    benchmark(args.output.resolve(), args.cache.resolve(), args.seed, args.pairs)
