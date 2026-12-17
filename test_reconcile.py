import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import win32api

import experience
import reconcile
import scout
import tasks
from fastdesk import Runner


class TableTests(unittest.TestCase):
    def test_short_windows_path_preserves_same_directory(self):
        with tempfile.TemporaryDirectory(prefix="FastDesk long directory ") as folder:
            alias = win32api.GetShortPathName(folder)
            with patch.dict(os.environ, {"FASTDESK_MEMORY_DIR": alias}):
                hints = experience.Hints(True)
                hints.put(("route", "sample"), [experience.token("TabItem", "test")])
                hints.save()
                self.assertTrue(hints.path.parent.samefile(folder))
                self.assertEqual(experience.Hints(True).get("route", "sample"),
                                 {experience.token("TabItem", "test")})

    def test_reparse_point_is_still_rejected(self):
        import stat
        with patch.object(Path, "lstat", return_value=SimpleNamespace(
                st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                experience.Hints(True)

    def test_paraphrased_objective_needs_every_clause(self):
        text = "用名称对齐两边的文件，把大小相差至少3的列出来，再合计差额。"
        predicate = reconcile.condition(text)
        plan = dict(op="reconcile", key="名称", field="大小", threshold="3", comparison=">=", total=True)
        checked = reconcile.verify_intent(text, predicate, plan)
        self.assertEqual(checked["left"], ["名称", "大小"])
        for change in [{"total": False}, {"threshold": "9"}, {"comparison": ">"},
                       {"field": "两边"}, {"key": "文件"}, {"op": "read"}]:
            with self.assertRaises(tasks.Stop):
                reconcile.verify_intent(text, predicate, dict(plan, **change))
        for extra in ["只列最贵的三个", "但不要读取库存", "要少于5", "只取前两行"]:
            with self.assertRaises(tasks.Stop):
                reconcile.condition(text + extra)

    def test_unsorted_threshold_and_exact_decimals(self):
        left = [["01", "12.2 元"], ["02", "7.3 元"], ["03", "0 元"]]
        right = [["03", "0元"], ["01", "9.1元"], ["02", "10.3元"]]
        for condition, keys, total in [
                ("差额大于3", ["01"], "3.1"), ("差额至少3", ["01", "02"], "6.1"),
                ("左侧多出超过3", ["01"], "3.1"), ("右侧多出大于等于3", ["02"], "3.0")]:
            plan = reconcile.parse("按编号核对金额，列出" + condition + "的记录并合计差额")
            result, evidence = reconcile.calculate(plan, [left, right])
            self.assertFalse(evidence)
            self.assertEqual([r["key"] for r in result["rows"]], keys)
            self.assertEqual((result["checked"], result["total_gap"], result["unit"]), (3, total, "元"))

    def test_block_missing_duplicate_blank_mixed_or_unknown(self):
        plan = reconcile.parse("按货号核对库存，合计差额")
        left = [["01", "3 件"], ["02", "0 件"]]
        for invalid in [[["01", "2 件"]], [["1", "3 件"], ["02", "0 件"]],
                        [["01", "3 件"], ["01", "2 件"]], [["—", "3 件"], ["02", "0 件"]],
                        [["01", "0 件"], ["02", "3 箱"]], [["01", "3 件"], ["02", "N/A"]]]:
            with self.subTest(rows=invalid), self.assertRaises(tasks.Stop):
                reconcile.calculate(plan, [left, invalid])

    def test_excess_or_ambiguous_text(self):
        for text in ["货号\t数量\nA", "货号\t货号\nA\tA", "货号\t数量\n" + "A\t1\n"*129,
                     "货号\t数量\nA\t" + "a"*129, "货号\t数量\n"]:
            with self.assertRaises(tasks.Stop):
                reconcile.editor_table(text, [0, 1])
        text = "数量\t货号\r\n1\tA\r\n2\tB\r\n"
        self.assertEqual(reconcile.editor_table(text, [1, 0])["rows"], [["A", "1"], ["B", "2"]])

    def test_only_allow_bounded_matching(self):
        for text in ["按编号核对编号", "按客户核对订单编号", "按货号核对库存然后发送", "按货号核对库存并删除"]:
            with self.assertRaises(tasks.Stop):
                reconcile.parse(text)
        self.assertIsNone(reconcile.parse("按货号核对库存，找出最大一行"))
        self.assertIsNone(reconcile.parse("找出发货量最大的三家门店"))


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.runner = Runner()
        self.addAsyncCleanup(self.runner.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.enterContext(patch.dict(os.environ, {"FASTDESK_MEMORY_DIR": self.tmp.name}))
        self.sources = [tasks.Window("left.exe", "left"), tasks.Window("right.exe", "right")]

    async def execute(self, change=None, values=None, remember=True, explicit=True):
        left = [["sample-A", "7 件"], ["sample-B", "8 件"], ["sample-C", "10 件"]]
        right = values or [["sample-B", "8 件"], ["sample-A", "7 件"], ["sample-C", "15 件"]]
        @asynccontextmanager
        async def session(runner, window, table):
            side = window.identity[1]
            headers = ["货号", "库存"] if side == 1 else ["物料编号", "存量"]
            items = left if side == 1 else right
            base = dict(kind="grid", labels=headers, count=len(items), rows=[])
            original = dict(base, rows=items)
            fresh = dict(original)
            if change and side == 2:
                fresh.update(change)
            yield AsyncMock(side_effect=[[base], [original], [fresh]])

        specs = [SimpleNamespace(identity=(11, 1)), SimpleNamespace(identity=(22, 2))]
        command = "按货号（对应物料编号）核对库存（对应存量）" if explicit else "按货号核对库存"
        with patch("native.Window", side_effect=specs), patch("scout.session", session):
            return await tasks.run(self.runner, command+"，只列差额大于3的记录并合计差额", self.sources, remember)

    async def test_restart_and_privacy(self):
        row = await self.execute()
        self.assertEqual(row["result"]["total_gap"], "5")
        raw = (Path(self.tmp.name)/"hints-v1.json").read_text("utf-8")
        self.assertIsInstance(json.loads(raw), dict)
        for value in ["left", "right", "库存", "物料", "sample-A", "15 件"]:
            self.assertNotIn(value, raw)
        await self.runner.close()
        self.runner = Runner()
        self.addAsyncCleanup(self.runner.close)
        with patch("planner.structured") as model:
            row = await self.execute(explicit=False, values=[["sample-A", "0 件"], ["sample-B", "8 件"],
                                                             ["sample-C", "9 件"]])
            self.assertEqual(row["result"]["total_gap"], "7")
            self.assertEqual(row["steps"][1]["basis"], ["learned", "learned"])
            model.assert_not_called()

    async def test_no_learning_with_bad_evidence(self):
        for change in [{"rows": [["sample-A", "1"], ["sample-B", "2"], ["sample-C", "3"]]},
                       {"labels": ["存量", "物料编号"]}, {"count": 4}]:
            row = await self.execute(change=change)
            self.assertEqual(row["status"], "blocked")
            self.assertNotIn("result", row)
        with patch("planner.structured", return_value={"货号": ["物料编号"], "库存": ["存量"]}) as model:
            values = [["sample-A", "7 件"], ["sample-B", "1 件"], ["sample-C", "12 件"]]
            row = await self.execute(explicit=False, values=values)
            self.assertEqual(row["status"], "blocked")
            self.assertNotIn("sample-A", str(model.call_args))
        self.assertFalse(list(Path(self.tmp.name).iterdir()))

    async def test_ambiguous_recalled_schema(self):
        await self.execute()
        with self.assertRaises(tasks.Stop):
            await reconcile.columns(reconcile.parse("按货号核对库存"),
                                    [["货号", "库存"], ["货号", "物料编号", "库存"]],
                                    experience.Hints(True), AsyncMock())

    async def test_no_persistence_by_default(self):
        self.assertEqual((await self.execute(remember=False))["status"], "computed")
        self.assertFalse(list(Path(self.tmp.name).iterdir()))

    async def test_bad_or_incomplete_navigation_cannot_save(self):
        @asynccontextmanager
        async def session(*args):
            yield AsyncMock(return_value=[dict(id="1", name="货品", kind="Text", selected=False)])

        with patch("native.Window") as attach, patch("scout.session", session):
            for text in ["依次查找货品、删除全部", "依次查找货品、货品", "按货号核对库存并发送"]:
                result = await tasks.run(self.runner, text, self.sources[:1], True)
                self.assertEqual(result["status"], "blocked")
            attach.assert_not_called()
            row = await tasks.run(self.runner, "依次查找货品、价格", self.sources[:1], True)
            self.assertEqual(row["status"], "blocked")
            self.assertNotIn("result", row)
        self.assertFalse(list(Path(self.tmp.name).iterdir()) or self.runner.hints)

    def test_stale_route_is_only_a_hint(self):
        hints = {experience.token("TabItem", "旧目录"), experience.token("TabItem", "删除全部")}
        options = [dict(name=n, id=str(i), kind="TabItem", selected=False, select=True, expand=False)
                   for i, n in enumerate(["旧目录", "删除全部", "新目录"])]
        self.assertEqual(scout.choose(options, "目录", {("s", "0")}, hints), ("s", 2))
