"""Exercise one-sentence objectives through the real project MCP and three UI surfaces."""
import subprocess
import sys
import time
from contextlib import asynccontextmanager

import demo
import scout_acceptance
from acceptance import demo_client


@asynccontextmanager
async def card(kind, *data, seed=4):
    if kind == "desktop":
        with demo.windows("unseen", str(seed), *data) as proc:
            await scout_acceptance.ready(proc, demo.APP, "FastDesk Unseen")
            yield {"app": demo.APP, "title": "FastDesk Unseen", "pid": proc.pid}
            if proc.poll() is not None:
                raise RuntimeError("Unexpected desktop action")
    else:
        with subprocess.Popen([sys.executable, "-B", "-X", "utf8", demo.FIXTURES / "qt_record.py", *data],
                              creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                pid = await scout_acceptance.ready(proc, "python.exe", "Dispatch Console")
                yield {"app": "python.exe", "title": "Dispatch Console", "pid": pid}
                if proc.poll() is not None:
                    raise RuntimeError("Unexpected Qt action")
            finally:
                scout_acceptance.stop_python(proc)


async def worker():
    results = []
    async with demo_client() as call:
        async def run(text, sources, status, expected=None):
            start = time.perf_counter()
            row = await call("task", instruction=text, windows=sources)
            results.append({"instruction": text, "ms": round((time.perf_counter()-start)*1000, 2),
                            "applications": [s["title"] for s in sources], "response": row})
            if row["status"] != status or row.get("result") != expected:
                raise RuntimeError(f"Incorrect result for {text} {row}")
            return row

        for index, qty in enumerate(("43 件", "8 件")):
            async with card("desktop", "库存", qty, seed=4) as a:
                row = await run("读取库存", [a], "read", {"库存": [qty]})
                step = row["steps"][0]
                if row["model_calls"] or row["plan_basis"] != "rule":
                    raise RuntimeError("Short command required a model")
                if not index:
                    first = len(step["path"])
                elif not step["had_hints"] or len(step["path"]) >= first:
                    raise RuntimeError("Verified route did not shorten the second lookup")

        for seed, sku, qty in [(4, "SKU-073", "43 件"), (18, "SKU-102", "8 件")]:
            async with card("desktop", "商品编码", sku, "库存", qty, seed=seed) as a, \
                       card("qt", "商品编号", sku, "库存量", qty, "已发件数", "19 件") as b:
                row = await run("先确认商品编码一致，再核对库存。", [a, b], "matched", {"库存": True})
                if len(row["learned"]) != (0 if seed == 4 else 2):
                    raise RuntimeError("Unexpected alias learning")

        # Apply the Qt names on a new WinForms window. Its stock intentionally differs from the web page.
        async with card("desktop", "商品编号", "SKU-102", "库存量", "11 件", "已发件数", "8 件", seed=7) as a:
            row = await run("用商品编码去本地库存页算一下库存差多少。", [a], "computed", {"库存": "3件"})
            if row["model_calls"] != 1 or any(v["basis"] != "learned"
                    for v in row["evidence"][0]["fields"].values()):
                raise RuntimeError("Transferred field binding not used")
            await run("拿桌面上的商品编码到本地库存页，看看库存是否一致。", [a], "different", {"库存": False})
            await run("把库存发给客户", [a], "blocked")

        async with card("qt", "商品编号", "SKU-073", "库存量", "37 件") as a:
            reuse = await run("用商品编码去本地库存页算一下库存差多少。", [a], "computed", {"库存": "6件"})
            if reuse["model_calls"] or reuse["plan_basis"] != "previous_success":
                raise RuntimeError("Plan not reused on the other application")

        async with card("desktop", "物料编号", "W-81", "发货箱数", "12 箱", seed=25) as a, \
                   card("qt", "物料编号", "W-81", "发货箱数", "7 箱") as b:
            await run("先确认物料编号一致，再把两个软件的发货箱数加起来。", [a, b], "computed", {"发货箱数": "19箱"})
            await run("找一下这张卡上的物料编号和发货箱数", [b], "read",
                      {"物料编号": ["W-81"], "发货箱数": ["7 箱"]})

        async with card("desktop", "商品编码", "SKU-073", "库存", "43 件") as a, \
                   card("qt", "商品编号", "SKU-102", "库存量", "8 件") as b:
            row = await run("商品编码相同才算库存相差多少", [a, b], "blocked")
            if "标识不同" not in row["reason"]:
                raise RuntimeError("Identifier guard did not run")

        for code, value in [("—", "5 件"), ("SKU-073", "N/A")]:
            async with card("desktop", "货号", code, "库存", value) as a, \
                       card("qt", "货号", code, "库存", value) as b:
                row = await run("先确认货号一致，再核对库存", [a, b], "blocked")
                if "暂无有效" not in row["reason"]:
                    raise RuntimeError("Unavailable value guard did not run")

        with subprocess.Popen([sys.executable, "-B", "-X", "utf8", demo.FIXTURES / "qt_options.py"],
                              creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                pid = await scout_acceptance.ready(proc, "python.exe", "Figure options")
                scope = {"app": "python.exe", "title": "Figure options", "pid": pid}
                await run("请帮我找一下 Draw style 在哪儿。", [scope], "read", {"Draw style": ["Draw style"]})
            finally:
                scout_acceptance.stop_python(proc)
    return results


if __name__ == "__main__":
    print("独立桌面测试中，首次需要加载本地模型。")
    for sample in scout_acceptance.verify(tasks=True):
        response = sample["response"]
        print(sample["instruction"], response["status"], response.get("result", response.get("reason")),
              sample["ms"], "ms")
    print("任务验收通过 · 全部使用模拟数据")
