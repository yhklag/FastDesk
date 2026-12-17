import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import win32gui
import adaptive
import demo
from fastdesk import Runner


class AdaptiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.enterContext(patch.object(adaptive, "SAVED", self.root / "learned"))
        self.runner = Runner()
        self.addAsyncCleanup(self.runner.close)

    async def test_replay_with_new_ids_and_layout(self):
        data = await adaptive.task(self.runner, "inventory", {"商品编码": "SKU-073"},
                                   "SKU-073 · 库存 43 件", save="probe")
        self.assertEqual(data["button"], "查询")
        saved = (adaptive.SAVED / "probe.json").read_text(encoding="utf-8")
        self.assertNotIn("SKU-073", saved)
        self.assertNotIn("库存 43", saved)
        with self.assertRaises(ValueError):
            await adaptive.task(self.runner, "inventory", {"商品编码": "x"}, "y", save="probe")
        await self.runner.close()
        html = (demo.FIXTURES / "index.html").read_text(encoding="utf-8")
        html = html.replace("sku", "newCode").replace("lookup", "findThis").replace("result", "outNew")
        html = html.replace("<article>", '<article style="order:2">', 1)
        (self.root / "index.html").write_text(html, encoding="utf-8")
        with patch.object(demo, "FIXTURES", self.root):
            read = await self.runner.run("probe", {"商品编码": "SKU-102"}, "SKU-102 · 库存 8 件")
            self.assertEqual(read["status"], "verified")
            self.assertEqual(await self.runner.browser.page.locator("#sku").count(), 0)

    async def test_wrong_result_not_persisted(self):
        with self.assertRaisesRegex(RuntimeError, "verification failed"):
            await adaptive.task(self.runner, "inventory", {"商品编码": "SKU-073"}, "wrong", save="bad")
        self.assertFalse(adaptive.saved_path("bad").exists())

    async def test_no_unapproved_action(self):
        info = {"fields": ["名称"], "buttons": ["发送"]}
        with self.assertRaises(RuntimeError):
            adaptive.choose(info, ["名称"], ["查询"])
        with self.assertRaises(RuntimeError):
            adaptive.choose({"fields": ["名称", "名称"], "buttons": ["查询"]}, ["名称"], ["查询"])
        with patch("planner.suggest", return_value=("提交", {})):
            with self.assertRaises(RuntimeError):
                adaptive.advice(self.runner, b"", "查询", {"fields": ["名称"], "buttons": ["查询"]}, ["查询"])

    async def test_changed_target_blocked(self):
        inputs = {"目标仓库": "杭州仓", "调拨件数": "12"}
        await adaptive.task(self.runner, "inventory", inputs, "杭州仓 · 12 件 · 未提交", save="note")
        altered = self.root / "changed.json"
        altered.write_text(json.dumps({"inventory": {"url": "demo", "buttons": ["查询"]}}))
        with patch.object(adaptive, "TARGETS", altered), self.assertRaisesRegex(ValueError, "changed"):
            await self.runner.run("note", inputs)

    async def test_background_and_swapped_fields(self):
        for version in ["v1", "v2"]:
            with demo.windows(version) as proc:
                w = await demo.lookup_ready(proc)
                before = win32gui.GetForegroundWindow()
                self.assertNotEqual(before, w.hwnd)
                if version == "v1":
                    data = await adaptive.task(self.runner, "lookup_window",
                        {"商品编码": "SKU-073", "仓库": "杭州仓"}, "杭州仓 SKU-073 库存 43 · 1", save="native")
                else:
                    data = await self.runner.run("native",
                        {"商品编码": "SKU-102", "仓库": "苏州仓"}, "苏州仓 SKU-102 库存 8 · 1")
                self.assertEqual(data["status"], "verified")
                self.assertEqual(before, win32gui.GetForegroundWindow())

    async def test_cancel_prevents_click(self):
        with demo.windows("v1") as proc:
            window = await demo.lookup_ready(proc)
            stop = threading.Event()
            stop.set()
            with self.assertRaisesRegex(RuntimeError, "Stopped"):
                window.perform({"仓库": "杭州仓", "商品编码": "SKU-102"}, "查询", stop)
            data = await adaptive.task(self.runner, "lookup_window", {"仓库": "杭州仓", "商品编码": "SKU-102"},
                                       "杭州仓 SKU-102 库存 8 · 1", save="once")
            self.assertEqual(data["status"], "verified")

    async def test_missing_field_blocks_before_input(self):
        with self.assertRaisesRegex(RuntimeError, "approved"):
            await adaptive.task(self.runner, "inventory", {"目标仓库": "杭州仓"}, "x", save="partial")
        self.assertEqual(await self.runner.browser.page.get_by_label("目标仓库").input_value(), "")
        self.assertFalse(adaptive.saved_path("partial").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
