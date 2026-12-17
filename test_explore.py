import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import win32gui as gui

import adaptive
import demo
import explore
import native
from fastdesk import Runner


class NavigationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(adaptive, "SAVED", Path(tmp.name)))
        self.route = adaptive.SAVED / "routes" / "reports.json"
        self.runner = Runner()
        self.addAsyncCleanup(self.runner.close)

    async def run_view(self, variant, goal="近七日", expected="43"):
        with demo.windows("reports", variant) as proc:
            window = await demo.lookup_ready(proc, "FastDesk Reports")
            before = gui.GetForegroundWindow()
            self.assertNotEqual(before, window.hwnd)
            try:
                return await explore.explore(self.runner, "reports", goal, expected)
            finally:
                self.assertEqual(before, gui.GetForegroundWindow())

    async def test_backtrack_replay_and_replan(self):
        first = await self.run_view("delay")
        self.assertEqual(first["actions"], ["库存帮助", "返回", "报表中心", "关闭提示", "库存趋势", "近七日"])
        self.assertEqual(first["mode"], "discover")
        self.assertEqual(first["reads"], ["43"])
        data = json.loads(self.route.read_text("utf-8"))
        self.assertEqual(set(data), {"binding", "route"})
        self.assertEqual(data["route"], ["报表中心", "库存趋势"])
        replay = await self.run_view("v1", "近一月", "127")
        self.assertEqual(replay["mode"], "replay")
        self.assertNotIn("库存帮助", replay["actions"])
        changed = await self.run_view("v2", expected="68")
        self.assertEqual(changed["mode"], "replanned")
        self.assertEqual(changed["reads"], ["68"])
        self.assertTrue(changed["saved"])
        self.assertEqual(json.loads(self.route.read_text("utf-8"))["route"], ["分析中心", "数据总览", "库存趋势"])

    async def test_unverified_never_learned(self):
        data = await self.run_view("v1", expected=None)
        self.assertEqual((data["reads"], data["status"]), (["43"], "read"))
        self.assertFalse(self.route.exists())
        with self.assertRaisesRegex(RuntimeError, "mismatch"):
            await self.run_view("v2", expected="43")
        self.assertFalse(self.route.exists())

    async def test_stale_visible_route_backtracks_and_keeps_last_verified_path(self):
        await self.run_view("v1")
        old = self.route.read_bytes()
        changed = await self.run_view("v3", expected=None)
        self.assertEqual(changed["mode"], "replanned")
        self.assertEqual(changed["actions"][:2], ["报表中心", "返回"])
        self.assertEqual(changed["actions"].count("报表中心"), 1)
        self.assertEqual(changed["reads"], ["43"])
        self.assertEqual(old, self.route.read_bytes())

    async def test_stop_without_retry(self):
        for variant, message, menu_clicks, chart_clicks in [
                ("duplicate", "ambiguous", 0, 0), ("unsafe", "Unapproved dialog", 3, 0),
                ("stuck", "No navigation change", 1, 0), ("ignored", "No fresh chart", 5, 1)]:
            with self.subTest(variant=variant), patch.object(native, "send", wraps=native.send) as calls:
                with self.assertRaisesRegex(RuntimeError, message):
                    await self.run_view(variant)
                messages = [args[1] for args, _ in calls.call_args_list]
                self.assertEqual(messages.count(0x00F5), menu_clicks)
                self.assertEqual(messages.count(0x0201), chart_clicks)
                self.assertEqual(messages.count(0x0202), chart_clicks)
                self.assertFalse(self.route.exists())

    async def test_binding_changed_before_open(self):
        self.route.parent.mkdir()
        self.route.write_text('{"binding":"other","route":[]}', "utf-8")
        with self.assertRaisesRegex(ValueError, "profile changed"):
            await explore.explore(self.runner, "reports", "近七日")
        for key, goal in [("../reports", "近七日"), ("reports", "提交订单"), ("unknown", "近七日")]:
            with self.assertRaises(ValueError):
                await explore.explore(self.runner, key, goal)

    async def test_cancel_before_click(self):
        with demo.windows("reports", "v1") as proc:
            await demo.lookup_ready(proc, "FastDesk Reports")
            stop = threading.Event()
            nav = explore.Navigator(explore.profile("reports"), stop)
            stop.set()
            with patch.object(native, "send") as send, self.assertRaisesRegex(RuntimeError, "stopped"):
                nav.search("近七日", [])
            send.assert_not_called()

    def test_ocr_ambiguity_and_confidence(self):
        label = {"text": "周库存", "score": 1, "box": [[1, 2], [9, 2], [9, 8], [1, 8]]}
        value = {"text": "43", "score": 0.99, "box": [[12, 2], [19, 2], [19, 8], [12, 8]]}
        self.assertEqual(explore.read_number([label, value], "周库存"), "43")
        for rows in [[label, value, value], [label, label, value], [label, dict(value, score=0.8)],
                     [label, dict(value, text="4Z")], [dict(label, score=0.91), value],
                     [label, dict(value, box=[[12, 15], [19, 15], [19, 20], [12, 20]])]]:
            with self.assertRaises(RuntimeError):
                explore.read_number(rows, "周库存")

    async def test_local_and_visual_suggestions(self):
        with patch("planner.suggest") as model:
            for goal, action in [("查询商品库存", "查询"), ("生成调拨草稿预览", "生成预览")]:
                result = await adaptive.task(self.runner, "inventory", goal=goal)
                self.assertEqual(result["suggestion"]["button"], action)
                self.assertEqual(result["suggestion"]["source"], "controls")
            model.assert_not_called()
            model.return_value = ("查询", {})
            view = await adaptive.task(self.runner, "inventory", goal="商品还有多少")
            self.assertEqual(view["suggestion"]["fields"], ["商品编码"])
            self.assertEqual(view["suggestion"]["source"], "vision")
            model.assert_called_once()
            model.return_value = ("提交订单", {})
            with self.assertRaises(RuntimeError):
                await adaptive.task(self.runner, "inventory", goal="查询商品库存", force_model=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
