"""Independent grading of cross-window desktop trials. Only the evaluator sees inputs before launch and the expected answer."""

from pathlib import Path
import json
import random
import horizon
import sys
import time
import traceback
import isolate
import seek

GOALS = [
    "交付班次核查结果 handoff.txt。整份 shift.log 每行一条记录，仅保留标有 ALERT 的行。用 contacts.txt 中的对照表把站号替换为负责人。按记录序号升序，每行 记录序号,负责人,件数，最后一行写 TOTAL、一个空格和总件数。原件保持不变。",
    "交付补货通知 order.txt。cards.pdf 有多页，每页两张商品卡，只有印有实心星号的一张入选。按页码从小到大，查 catalog.txt 中对应的仓库和单价。每行写 货号,仓库,单价，末行写 COST 加一个空格和总价。原件保持不变。",
]


def make(work, variant, seed):
    rng = random.Random(seed)
    if not variant:
        people = dict(
            zip(
                [23, 34, 45, 56, 67],
                rng.sample(["John", "Adam", "David", "Betty", "Oscar", "Emma", "Mary", "Max"], 5),
            )
        )
        (work / "contacts.txt").write_text(
            "Station,Owner\n" + "\n".join(f"{k},{v}" for k, v in people.items()) + "\n", "utf8"
        )
        lines = ["Record    Status      Station     Units"]
        matched = []
        total = 0
        hit = {rng.randint(i, i + 5) for i in [3, 36, 68, 102]}
        for i in range(1, 111):
            k = rng.choice(list(people))
            qty = rng.randint(2, 9)
            flag = "ALERT" if i in hit else "OK"
            lines.append(f"{i:3}       {flag:10}  {k}          {qty}")
            if i in hit:
                matched.append(f"{i},{people[k]},{qty}")
                total += qty
        (work / "shift.log").write_text("\n".join(lines) + "\n", "utf8")
        return "handoff.txt", "\n".join(matched + [f"TOTAL {total}"])
    import math
    from PIL import Image, ImageDraw, ImageFont

    table = {
        k: (v, p)
        for k, v, p in zip(
            rng.sample(["MOON", "FISH", "WIND", "WOLF", "BEAR", "GOLD", "JADE", "BLUE"], 6),
            rng.sample(["East", "West", "Hill", "Lake", "North", "South"], 6),
            rng.sample(range(12, 42), 6),
        )
    }
    pages = []
    orders = []
    cost = 0
    for j in range(3):
        page = Image.new("RGB", (700, 820), "#e2e9f2")
        pen = ImageDraw.Draw(page)
        pen.text(
            (350, 70),
            f"PAGE {j+1} OF 3",
            font=ImageFont.truetype("arialbd.ttf", 58),
            anchor="mm",
            fill="#24304e",
        )
        choose = rng.randrange(2)
        for i in range(2):
            k = list(table)[2 * j + i]
            y = 290 + 325 * i
            pen.rounded_rectangle((35, y - 145, 665, y + 145), 24, fill="white")
            pen.text((267, y), k, font=ImageFont.truetype("arialbd.ttf", 104), anchor="mm", fill="#17283a")
            points = []
            for q in range(10):
                a = math.pi * q / 5
                r = 87 if not q % 2 else 42
                points.append((552 + r * math.sin(a), y - r * math.cos(a)))
            pen.polygon(points, fill="#151c29" if i == choose else "white", outline="#151c29", width=7)
            if i == choose:
                v, p = table[k]
                orders.append(f"{k},{v},{p}")
                cost += p
        pages.append(page)
    pages[0].save(work / "cards.pdf", save_all=True, append_images=pages[1:], resolution=100, quality=95)
    (work / "catalog.txt").write_text(
        "SKU,Warehouse,Price\n"
        + "\n".join(f"{k},{table[k][0]},{table[k][1]}" for k in rng.sample(list(table), 6))
        + "\n",
        "utf8",
    )
    return "order.txt", "\n".join(orders + [f"COST {cost}"])


def run(tmp, x):
    out = Path(x["out"])
    work = out / "files"
    work.mkdir()
    v = x["variant"]
    name, expected = make(work, v, x["seed"])
    before = {p.name: p.read_bytes() for p in work.iterdir()}
    start = time.perf_counter()
    t = horizon.execute(Path(x["cache"]), tmp, work, GOALS[v], out, x.get("exclude", []), x.get("memory", {}))
    product = work / name
    exists = product.is_file()
    actual = product.read_text("utf-8-sig", errors="replace").rstrip("\n") if exists else ""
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
    journey = t.get("journey", [])
    if v:
        pages = {}
        for e in journey:
            if e["name"] == "cards.pdf":
                horizon.register_page(pages, e["status"], e.get("visual"), e["frame"])
        verified = len(pages) == 3 and horizon.complete(pages)
    else:
        coverage = [
            e["coverage"] for e in journey if e["name"] == "shift.log" and e["changed"] and e["coverage"]
        ]
        verified = (
            len(coverage) >= 2
            and coverage[0]["last"] < 110
            and any(a["first"] == 1 and a["last"] == a["count"] == 110 and not a["gaps"] for a in coverage)
        )
    t["verified_views"] = verified
    t["distinct_views"] = len(set(e["frame"] for e in journey))
    t["visual_calls"] = sum(1 for e in journey if "visual" in e)
    t["rebound_views"] = sum(1 for e in journey if e["decision"].get("learned"))
    t["dialog_children"] = [
        len(d["children"])
        for p in out.glob("step*.json")
        if (d := json.loads(p.read_text("utf8")))["classname"] == "#32770"
    ]
    t["passed"] = (
        verified
        and any(e.get("ok") and e.get("kind") == "confirm" for e in t["events"])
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
        if k not in ("journey", "observations", "events", "goal", "expected", "actual", "decisions")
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
            memory=horizon.learn(previous or {}),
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
            if k not in ("plan", "scores", "attempts", "evidence", "state", "review", "resolved")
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
    parser.add_argument("--seed", type=int, default=612874)
    parser.add_argument("--run-portable", action="store_true")
    args = parser.parse_args()
    if not args.run_portable or seek.planner.intent_provider() != "deepseek":
        sys.exit("Review the security notes. Requires --run-portable and FASTDESK_PROVIDER=deepseek.")
    benchmark(args.output.resolve(), args.cache.resolve(), args.seed, args.pairs)
