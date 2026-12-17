import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import benchmark
import demo
import desktop
import web
from fastdesk import Runner


class EngineTests(unittest.TestCase):
    def test_names_and_arguments(self):
        with self.assertRaises(ValueError):
            web.recipe("../stock")
        data = web.recipe("stock")
        for args in ({}, {"sku": "valid", "extra": "evil"}, {"sku": "--session"},
                     {"sku": "x\nclick"}, {"sku": 42}):
            with self.assertRaises(ValueError):
                web.commands(data, args, "demo")
        value = 'a "click" 中文 && hello'
        self.assertEqual(web.commands(data, {"sku": value}, "demo")[1], ["fill", "#sku", value])

    def test_validate_all_before_start(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(web, "RECIPES", Path(tmp)):
            path = Path(tmp) / "unsafe.json"
            for url, steps in [
                ("file:///C:/", [["text", "#a"]]),
                ("https://user:secret@example.org", [["text", "#a"]]),
                ("demo", [["click", "#a"], ["eval", "anything"], ["value", "#b"]]),
                ("demo", [["click", "#a"]]),
                ("demo", [["wait", "--fn"], ["text", "#b"]]),
            ]:
                path.write_text(json.dumps({"description": "", "url": url, "steps": steps}))
                with self.assertRaises(ValueError):
                    web.recipe("unsafe")

    def test_bad_result(self):
        cmd = ["get", "text", "#a"]
        for rows in ([], [{"command": cmd, "success": False}], [{"command": ["click", "#a"]}]):
            with self.assertRaises(RuntimeError):
                web.checked_reads([cmd], rows)

    def test_ambiguous_window(self):
        def enum(callback, data):
            callback(100, data)
            callback(101, data)

        with patch.object(desktop.gui, "EnumWindows", enum), \
                patch.object(desktop.gui, "IsWindowVisible", return_value=True), \
                patch.object(desktop.gui, "GetWindowText", return_value="Demo"), \
                patch.object(desktop.win32process, "GetWindowThreadProcessId", return_value=(1, os.getpid())):
            with self.assertRaisesRegex(RuntimeError, "ambiguous"):
                desktop.select_windows("python.exe", ["Demo"])

class AsyncEngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_bail(self):
        with demo.webpage() as url:
            browser = web.Browser(web.urlsplit(url)[:2])
            try:
                with self.assertRaisesRegex(RuntimeError, "Step 2"):
                    await browser.invoke([["open", url], ["wait", "#missing"],
                                          ["fill", "#sku", "must-not-run"]])
                self.assertEqual(await browser.invoke([["get", "value", "#sku"]]), [""])
            finally:
                await browser.close()

    async def test_wrong_expected(self):
        r = Runner()
        try:
            with self.assertRaisesRegex(RuntimeError, "did not match"):
                await r.run("stock", {"sku": "SKU-102"}, "SKU-073 · 库存 43 件")
        finally:
            await r.close()


async def check_mcp():
    from acceptance import server_parameters
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    server = server_parameters()
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        tools = await client.list_tools()
        assert {t.name for t in tools.tools} == {"fastdesk_list", "fastdesk_run", "fastdesk_windows",
                                               "fastdesk_inspect", "fastdesk_learn", "fastdesk_explore",
                                               "fastdesk_warmup", "fastdesk_find", "fastdesk_chart",
                                               "fastdesk_task", "fastdesk_review"}
        listed = await client.call_tool("fastdesk_list", {})
        assert not listed.isError and "stock" in listed.structuredContent
        for name, inputs, expected in [demo.CASES[0], *demo.CASES]:
            start = time.perf_counter()
            result = await client.call_tool("fastdesk_run", {"name": name, "inputs": inputs, "expected": expected})
            elapsed = round((time.perf_counter() - start) * 1000, 1)
            if result.isError:
                raise ValueError(result.content)
            assert result.structuredContent["reads"] == [expected]
            assert result.structuredContent["status"] == "verified"
            print(f"MCP {name} {elapsed} ms")
        error = await client.call_tool("fastdesk_run", {"name": "../stock", "inputs": {}})
        assert error.isError
        with demo.windows() as proc:
            benchmark.wait_ready(proc)
            for source in (["static", "uia"] if desktop.DESKTOP.is_file() else ["static"]):
                start = time.perf_counter()
                result = await client.call_tool("fastdesk_windows",
                    {"app": demo.APP, "titles": demo.TITLES, "source": source})
                assert not result.isError and result.structuredContent == benchmark.EXPECTED, result
                print(f"MCP {source} {(time.perf_counter()-start)*1000:.1f} ms")


class TransportTests(unittest.TestCase):
    def test_stdio(self):
        asyncio.run(check_mcp())


if __name__ == "__main__":
    unittest.main(verbosity=2)
