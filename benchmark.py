"""Repeat paired single-step / batch comparisons on local synthetic data only."""
import asyncio
import json
import statistics
import time

import demo
import desktop
import web
from fastdesk import Runner


EXPECTED = {demo.TITLES[0]: ["SKU-073   /   Stock 43"], demo.TITLES[1]: ["SKU-073   /   Held 12"]}


def summarize(rows):
    return {k: {"median_ms": round(statistics.median(v), 3), "n": len(v), "ms": v}
            for k, v in rows.items()}


async def web_bench():
    runner = Runner()
    reference = web.ReferenceBrowser("127.0.0.1")
    report = {}
    try:
        with demo.webpage() as url:
            for name, inputs, expected in demo.CASES:
                rows = {"single": [], "batch": [], "fastdesk": []}
                for i in range(11):
                    modes = list(rows)
                    for mode in modes[i % 3:] + modes[:i % 3]:
                        if mode == "fastdesk":
                            result = await runner.run(name, inputs, expected)
                            elapsed = result["elapsed_ms"]
                        else:
                            start = time.perf_counter()
                            batch = web.commands(web.recipe(name), inputs, url)
                            reads = []
                            for group in ([[s] for s in batch] if mode == "single" else [batch]):
                                reads.extend(reference.invoke(group))
                            if reads != [expected]:
                                raise RuntimeError("Web readback mismatch")
                            elapsed = round((time.perf_counter() - start) * 1000, 2)
                        if i:
                            rows[mode].append(elapsed)
                report[name] = summarize(rows)
    finally:
        reference.close()
        await runner.close()
    return report


def wait_ready(proc):
    for _ in range(50):
        if proc.poll() is not None:
            break
        try:
            ids = desktop.select_windows(demo.APP, demo.TITLES)
            if all(pid == proc.pid for _, pid in ids):
                return
        except (RuntimeError, desktop.gui.error):
            pass
        time.sleep(0.1)
    raise RuntimeError("Fixture missing or ambiguous")


def windows_bench():
    rows = {"static": [], "uia": []}
    with demo.windows() as proc:
        wait_ready(proc)
        for mode in rows:
            for i in range(13):
                start = time.perf_counter()
                data = desktop.read_windows(demo.APP, demo.TITLES, mode)
                elapsed = (time.perf_counter() - start) * 1000
                if data != EXPECTED:
                    raise RuntimeError("Windows readback mismatch")
                if i:
                    rows[mode].append(round(elapsed, 3))
    return summarize(rows)


if __name__ == "__main__":
    print(json.dumps({**asyncio.run(web_bench()), "windows": windows_bench()}, indent=2))
