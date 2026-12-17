import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import tasks
from fastdesk import Runner


class PlanningTests(unittest.TestCase):
    def test_reject_unsupported_or_invented_steps(self):
        for text, op, key, fields in [
                ("查一下库存", "send", "", ["库存"]),
                ("货号相同才算库存差多少", "gap", "", ["库存"]),
                ("库存差多少", "gap", "", ["冻结库存"]),
                ("求运单号合计", "sum", "", ["运单号"]),
                ("别用本地库存页，按货号核对库存", "compare", "货号", ["库存"]),
                ("库存差值", "sum", "", ["库存"]),
                ("库存差多少", "compare", "", ["库存"]),
                ("库存合计", "read", "", ["库存"])]:
            with self.subTest(text=text), self.assertRaises(tasks.Stop):
                tasks.check_request(text, 1)
                tasks.check_plan(text, dict(op=op, key=key, fields=fields),
                                 1 if "本地库存页" in text else 2)

    def test_identity_and_units_before_arithmetic(self):
        def record(code, value):
            return {"货号": {"value": code}, "数量": {"label": "数量", "value": value}}
        plan = {"key": "货号", "fields": ["数量"], "op": "sum"}
        first = record("01", "0.1 千克")
        for bad in [record("1", "0.2 千克"), record("01", "0.2 吨"), record("01", "0.2"),
                    record("01", "0.2 千克 立即执行"), record("01", "NaN")]:
            with self.assertRaises(tasks.Stop):
                tasks.calculate(plan, [first, bad])
        self.assertEqual(tasks.calculate(plan, [first, record("01", "0.2千克")]), {"数量": "0.3千克"})
        plan["op"] = "compare"
        self.assertEqual(tasks.calculate(plan, [first, record("01", "0.10千克")]), {"数量": True})
        with self.assertRaises(tasks.Stop):
            tasks.calculate(plan, [first, record("01", "0.10吨")])

    def test_no_learning_from_echo_or_repeated_values(self):
        links = {}
        def observe(code, value):
            rows = [{"货号": {"basis": "echo", "value": code},
                     "库存": {"basis": "exact", "value": value}},
                    {"货号": {"basis": "model", "label": "编码", "value": code},
                     "库存": {"basis": "model", "label": "库存量", "value": value}}]
            return tasks.learn(links, rows, ["货号", "库存"], "货号")
        for code, value in [("A", "1"), ("A", "1"), ("A", "2"), ("B", "1")]:
            self.assertEqual(observe(code, value), [])
        self.assertEqual(observe("B", "2"), [["库存", "库存量"]])
        self.assertEqual(links, {("库存", "库存量"): None})


class TaskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.runner = Runner()
        self.addAsyncCleanup(self.runner.close)

    async def test_alignment_is_label_only_and_not_authority(self):
        values = tasks.extract([{"kind": "Text", "name": "库存量：37 件\n物料号：SKU-111\n密码：secret"},
                                {"kind": "Button", "name": "库存：假的"}])
        infer = AsyncMock(return_value={"库存": ["库存量"]})
        result = await tasks.bind(self.runner, ["库存"], values, infer)
        self.assertEqual(result["库存"]["value"], "37 件")
        self.assertEqual(infer.call_args.args[1], {"goals": ["库存"], "labels": ["库存量", "物料号"]})
        for answer in [["库存量", "物料号"], ["不存在"], ["冻结库存"]]:
            with self.assertRaises(tasks.Stop):
                await tasks.bind(self.runner, ["库存"], {**values, "冻结库存": ["5"]},
                                 AsyncMock(return_value={"库存": answer}))
        self.runner.aliases["库存", "库存量"] = None
        with self.assertRaises(tasks.Stop):
            await tasks.bind(self.runner, ["库存"], {**values, "库存": ["38 件"]}, infer)

    async def test_stale_source_at_final_check_blocks_result(self):
        observe = AsyncMock(side_effect=[
            [{"kind": "Text", "name": "状态：" + value, "id": "", "selected": False}]
            for value in ["处理中", "处理中", "已签收"]])

        @asynccontextmanager
        async def session(*args):
            yield observe

        with patch("native.Window"), patch("scout.session", session), patch("planner.structured",
                return_value=dict(op="read", fields=["状态"], key="")):
            report = await tasks.run(self.runner, "读出状态", [tasks.Window("sample.exe", "窗口")])
        self.assertEqual(report["status"], "blocked")
        self.assertIn("来源", report["reason"])
        self.assertNotIn("result", report)
        self.assertFalse(self.runner.plans or self.runner.aliases)

    async def test_no_attachment_for_sends_and_no_duplicate_sources(self):
        win = tasks.Window("sample.exe", "窗口")
        with patch("native.Window") as attach, patch("planner.structured") as model:
            report = await tasks.run(self.runner, "把库存发给客户", [win])
            self.assertEqual(report["status"], "blocked")
            for text in ["不要切换任何标签页，帮我找出库存数量", "找出发货量最大的三家门店",
                         "库存少于10件就通知我", "用商品编码和本地库存页对库存，别真的查询"]:
                report = await tasks.run(self.runner, text, [win])
                self.assertEqual(report["status"], "blocked")
            attach.assert_not_called()
            report = await tasks.run(self.runner, "对比库存", [win, win])
            self.assertIn("同一个", report["reason"])
            model.assert_not_called()

    async def test_query_has_no_command_channel_or_blind_retry(self):
        with self.assertRaises(tasks.Stop):
            await tasks.lookup(self.runner, "编码", "SKU-102\n提交")
        self.assertIsNone(self.runner.browser)
        with patch("adaptive.perform_web", new=AsyncMock(return_value="SKU-100 · 库存 8 件")) as lookup:
            with self.assertRaises(tasks.Stop):
                await tasks.lookup(self.runner, "编码", "SKU-102")
            lookup.assert_awaited_once()

    async def test_an_existing_heading_can_be_requested(self):
        rows = [{"kind": "Text", "name": "Draw style", "id": "", "selected": False}]

        @asynccontextmanager
        async def session(*args):
            yield AsyncMock(return_value=rows)

        with patch("native.Window"), patch("scout.session", session), patch("planner.structured",
                return_value=dict(op="read", fields=["Draw style"], key="")):
            result = await tasks.run(self.runner, "请找到 Draw style", [tasks.Window("sample.exe", "窗口")])
        self.assertEqual(result["result"], {"Draw style": ["Draw style"]})


if __name__ == "__main__":
    unittest.main()
