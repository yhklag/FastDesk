"""Blind ID-list benchmark on public web apps and local programs. Synthetic data only."""
import argparse
import asyncio
import bz2
import gzip
import hashlib
import json
import lzma
import random
import statistics
import tempfile
import time
from pathlib import Path

import blackbox
import lab_ports
import planner
from fastdesk import Runner

# Unordered inventories only. No selectors, options, expected intermediate
# results or application/action pairings are sent to the search engine.
PRIMARY = ("https://zerotool.dev/tools/line-tools/",
           "https://www.quickcaseconverter.com/",
           "https://www.thecrazyprogrammer.com/tools/text-to-json/")
ALTERNATE = (PRIMARY[0],
             "https://novaverb.com/free-tools/convert-case",
             "https://www.listcombinator.com/tools/list-to-json/")
STANDBY = ("https://magica.com/utilities/transform-text", "https://qgenxtools.com/tools/case-converter",
           "https://www.openutilitytools.com/tools/list-to-json-array/")
FILTERS = ("gzip.exe", "bzip2.exe", "sha256sum.exe", "md5sum.exe", "tac.exe",
           "uniq.exe", "base64.exe", "nl.exe", "cat.exe")

GOALS = (
    "仓库交付需要一份型号清单，行首尾无空白，去掉空行，统一大写，不重复，字典升序。要 TXT、JSON 字符串数组、该 JSON 的 GZIP 压缩包和压缩包的 SHA256 校验值。",
    "仓库交付需要一份型号清单，行首尾无空白，去掉空行，统一小写，保留重复，字典降序。要 TXT、JSON 字符串数组、该 JSON 的 BZIP2 压缩包和压缩包的 SHA256 校验值。",
    "仓库交付需要一份型号清单，行首尾无空白，去掉空行，统一大写，不重复，按首次出现顺序。要 TXT、JSON 字符串数组、该 JSON 的 XZ 压缩包和压缩包的 SHA256 校验值。",
)
SUFFIX = ("gz", "bz2", "xz")


def dataset(seed):
    rng = random.Random(seed)
    words = [rng.choice(["Red", "aBx", "LIME", "gRu", "CoB", "Pine"]) + f"{seed}{i:04d}" for i in range(27)]
    words += [f"00{seed}71", f"00{seed}03", f"00{seed}07"]
    words.extend(words[:9] + [w.swapcase() for w in words[7:16]])
    rng.shuffle(words)
    records = [" " * rng.randrange(3) + w + " " * rng.randrange(4) for w in words]
    for _ in range(4):
        records.insert(rng.randrange(len(records)), "")
    return ("\n".join(records) + "\n").encode()


def check(folder, raw, case):
    # Independent oracle, invoked only on files already written by the engine.
    lines = [row.strip() for row in raw.decode().splitlines() if row.strip()]
    if case == 0:
        expected = sorted(set(s.upper() for s in lines))
    elif case == 1:
        expected = sorted((s.lower() for s in lines), reverse=True)
    else:
        expected = list(dict.fromkeys(s.upper() for s in lines))
    packed = (folder / ("list.json." + SUFFIX[case])).read_bytes()
    plain = (folder / "list.json").read_bytes()
    digest = (folder / "checksum.txt").read_text("ascii").split()[0]
    if ((folder / "list.txt").read_text("utf8").splitlines() != expected
            or json.loads(plain) != expected
            or (gzip.decompress, bz2.decompress, lzma.decompress)[case](packed) != plain
            or hashlib.sha256(packed).hexdigest() != digest):
        raise ValueError("Independent check failed")
    return len(expected)


async def trial(runner, lab, folder, seed, case, memory, reserve=None):
    raw = dataset(seed)
    folder.mkdir()
    (folder / "input.txt").write_bytes(raw)
    goal = GOALS[case]
    record = dict(status="failed", seed=seed, goal=goal, ports=len(lab.ports))
    start = time.perf_counter()
    try:
        async with asyncio.timeout(80):
            parsed = await asyncio.to_thread(planner.structured, runner, blackbox.PROMPT, goal)
            target = blackbox.contract(goal, parsed)
            record["intent_ms"] = round(1000*(time.perf_counter()-start), 1)
            ports = list(lab.ports.items())
            random.Random(seed).shuffle(ports)
            files = await blackbox.solve(dict(ports), memory, raw, target, record, reserve=reserve)
            for fmt, content in files.items():
                name = {"txt": "list.txt", "json": "list.json", "sha256": "checksum.txt"}.get(fmt)
                if name is None:
                    name = "list.json" + blackbox.CODECS[fmt]
                (folder / name).write_bytes(content)
            record["steps"] = [lab.labels[key] for key in record["solution"]]
            record["rows"] = check(folder, raw, case)
            if len({app for app, _ in record["steps"] if app.startswith("https://")}) < 3:
                raise ValueError("Fewer than three independent web tools")
            record["status"] = "passed"
    except Exception as exc:
        record["reason"] = str(exc)[:150] if type(exc) is ValueError else type(exc).__name__
    record["ms"] = round(1000*(time.perf_counter()-start), 1)
    return record


def stats(rows):
    good = [r["ms"] for r in rows if r["status"] == "passed"]
    return {"passed": len(good), "n": len(rows), "median_success_ms": statistics.median(good) if good else None,
            "median_all_ms": statistics.median(r["ms"] for r in rows)}


async def benchmark(folder, git_bin, xz, pairs, replay=None):
    folder.mkdir()
    paths = [git_bin / n for n in FILTERS] + [xz]
    runner = Runner()
    reports = {"rescue": []} if replay else {"cold": [], "repeat": [], "control": [], "replacement": []}
    info = dict(labs=[], trials=reports)
    with tempfile.TemporaryDirectory(prefix="fd-discover-") as tmp:
        try:
            for i in range(pairs):
                case = i % len(GOALS)
                memo = folder / f"{i+1:02d}-learned.json"
                warm = ("control", "repeat") if i % 2 else ("repeat", "control")
                groups = [(PRIMARY, ("cold", *warm)), (ALTERNATE, ("replacement",))]
                if replay:
                    # Withhold one entire application. Keep the same replacement
                    # inputs, original cold observations and independent rubric.
                    memo = replay / memo.name
                    groups = [((ALTERNATE[0], ALTERNATE[2]), ("rescue",))]
                for batch, modes in groups:
                    seed = 28011 + 3*i
                    lab = lab_ports.Lab(Path(tmp))
                    then = time.perf_counter()
                    try:
                        await lab.load(batch, paths)
                        setup = round(1000*(time.perf_counter()-then), 1)
                        async def reserve():
                            await lab.load(STANDBY, ())
                            return lab.ports

                        info["labs"].append(dict(pair=i, stage=modes[0], setup_ms=setup, labels=lab.labels,
                                                 failed=lab.failures))
                        for mode in modes:
                            which = seed + (0 if mode == "cold" else 2 if mode in ("replacement", "rescue") else 1)
                            memory = {} if mode in ("cold", "control") else json.loads(memo.read_text("utf8"))
                            dest = folder / f"{i+1:02d}-{mode}"
                            record = await trial(runner, lab, dest, which, case, memory,
                                                 reserve=reserve if replay else None)
                            record["pair"] = i
                            record["launch_ms"] = setup if mode == modes[0] else 0
                            reports[mode].append(record)
                            if mode == "cold":
                                memo.write_text(json.dumps(blackbox.experience(record)), "utf8")
                            print(i+1, mode, record["status"], record["ms"], "ms", record.get("probes"),
                                  len(record.get("attempts", [])), record.get("reason", ""), flush=True)
                            (folder / "results.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), "utf8")
                    finally:
                        await lab.stack.aclose()
        finally:
            await runner.close()
    info["summary"] = {mode: stats(items) for mode, items in reports.items()}
    (folder / "results.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), "utf8")
    return info["summary"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--git-bin", type=Path, required=True)
    parser.add_argument("--xz", type=Path, required=True)
    parser.add_argument("--pairs", type=int, choices=range(1, 13), default=6)
    parser.add_argument("--replay", type=Path, help="Test missing-app recovery using an earlier benchmark directory")
    opts = parser.parse_args()
    print(asyncio.run(benchmark(opts.output, opts.git_bin, opts.xz, opts.pairs, opts.replay)))
