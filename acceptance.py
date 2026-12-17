"""Run the four FastDesk checks against synthetic data through the project MCP server."""
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager

import win32gui
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import adaptive
import demo
import web


def server_parameters():
    env = {k: os.environ[k] for k in ("OLLAMA_MODELS", "FASTDESK_OCR", "PLAYWRIGHT_BROWSERS_PATH")
           if k in os.environ}
    env["FASTDESK_PROVIDER"] = "local"
    return StdioServerParameters(command=sys.executable,
                                 args=["-B", "-X", "utf8", str(web.ROOT / "fastdesk.py"), "serve"], env=env)


@asynccontextmanager
async def demo_client(memory_dir=None):
    if adaptive.target("inventory") != {"url": "demo", "buttons": ["查询", "生成预览"]}:
        raise RuntimeError("Demo page changed")
    server = server_parameters()
    if memory_dir is not None:
        server.env["FASTDESK_MEMORY_DIR"] = str(memory_dir)
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()

        async def call(tool, **params):
            result = await client.call_tool("fastdesk_" + tool, params)
            if result.isError or result.structuredContent is None:
                raise RuntimeError(result.content)
            return result.structuredContent

        yield call


async def verify():
    if adaptive.target("lookup_window") != {"app": demo.APP, "title": "FastDesk Lookup", "buttons": ["查询"]}:
        raise RuntimeError("Demo window changed")
    async with demo_client() as call:
        async def learn_or_run(name, key, values, expected):
            saved = adaptive.load(name)
            if saved and saved["target"] != key:
                raise RuntimeError("Unexpected demo target")
            if saved:
                data = await call("run", name=name, inputs=values, expected=expected)
            else:
                data = await call("learn", name=name, target=key, inputs=values, expected=expected)
            if data["status"] != "verified":
                raise RuntimeError("Unverified result")
            print("  ", "学习" if data["saved"] else "回放", data["reads"][0], data["elapsed_ms"], "ms")

        print("1  本地识别与选表单，首次启动模型需等待数秒")
        for goal, button in [("查询商品库存", "查询"), ("生成调拨草稿预览", "生成预览")]:
            data = await call("inspect", target="inventory", vision=True, goal=goal, force_model=True)
            hint, ocr = data["suggestion"], data["vision"]
            if hint["button"] != button or ocr["providers"] not in (
                    ["CUDAExecutionProvider"] * 2, ["CPUExecutionProvider"] * 2):
                raise RuntimeError("Model selection or OCR verification failed")
            if button not in {line["text"] for line in ocr["lines"]}:
                raise RuntimeError("Button text missing from OCR")
            print("  ", goal, hint["fields"], "→", hint["button"], "Qwen", hint["elapsed_ms"],
                  "ms /", ocr["providers"][0], ocr["elapsed_ms"], "ms / 模型显存", hint["vram_bytes"], "bytes")

        print("2  网页学习与换参")
        await learn_or_run("inventory_lookup", "inventory", {"商品编码": "SKU-073"}, "SKU-073 · 库存 43 件")
        await learn_or_run("inventory_lookup", "inventory", {"商品编码": "SKU-102"}, "SKU-102 · 库存 8 件")
        print("3  Windows 后台输入与点击，第二次交换字段位置")
        for version, sku, site, count in [("v1", "SKU-073", "杭州仓", 43), ("v2", "SKU-102", "苏州仓", 8)]:
            with demo.windows(version) as proc:
                window = await demo.lookup_ready(proc)
                foreground = win32gui.GetForegroundWindow()
                view = await call("inspect", target="lookup_window", vision=True)
                if {"商品编码", "仓库", "查询"} - {line["text"] for line in view["vision"]["lines"]}:
                    raise RuntimeError("Window OCR mismatch")
                await learn_or_run("window_lookup", "lookup_window", {"商品编码": sku, "仓库": site},
                                   f"{site} {sku} 库存 {count} · 1")
                if window.hwnd == foreground or foreground != win32gui.GetForegroundWindow():
                    raise RuntimeError("Foreground changed")
        print("4  核对保存内容")
        for name in ("inventory_lookup", "window_lookup"):
            recipe = adaptive.load(name)
            if not recipe or any(s in json.dumps(recipe, ensure_ascii=False) for s in ("SKU-", "杭州仓", "苏州仓")):
                raise RuntimeError("Recipe missing or contains test inputs")
            print("  ", name, recipe["inputs"], "→", recipe["button"])
        print("验收通过 · 全部使用模拟数据")


if __name__ == "__main__":
    asyncio.run(verify())
