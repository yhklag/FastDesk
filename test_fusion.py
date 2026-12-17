import asyncio
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import experience
import fusion
import tasks
import vision

GOAL = "各找一条 Batch=642 且 Status=Approved 的记录，读取 Amount，合计并标出超过 130 的窗口"


def tabs(active):
    return [dict(kind="TabItem", name="Document " + str(i), select=True, selected=i == active,
                 box=[80*i, 10, 80, 25]) for i in (1, 2, 3)]


class ReviewTests(unittest.TestCase):
    def test_compact_chinese_and_exact_arithmetic(self):
        plan = fusion.parse("每个窗口找一条批次为008且状态为已审的记录，提取金额，求差并列出至少0.1的来源")
        self.assertEqual(plan["where"], {"批次": "008", "状态": "已审"})
        rows = [{"fields": {"金额": v}} for v in ("0.1", "-0.2")]
        self.assertEqual(fusion.summarize(plan, rows), {"range": "0.3", "flagged": [1], "values": ["0.1", "-0.2"]})
        plan = fusion.parse(GOAL)
        rows = [{"fields": {"Amount": v}} for v in ("130", "130.01")]
        self.assertEqual(fusion.summarize(plan, rows)["flagged"], [2])

    def test_reject_unsupported_instructions(self):
        for text in (GOAL + "并保存", "只读当前页" + GOAL, GOAL.replace("Amount", "编号"),
                     GOAL.replace("Amount", "batch"), GOAL.replace("合计", "求平均"),
                     GOAL.replace("超过", "不超过"), GOAL.replace("Status", "密码")):
            with self.subTest(text=text), self.assertRaises(tasks.Stop):
                fusion.parse(text)

    def test_split_fields_and_ambiguity(self):
        plan = fusion.parse(GOAL)
        rows = [dict(text="Batch:·642·|·Status:•Approved·|·Amount: 105", score=.96)]
        self.assertEqual(fusion.fields(rows, plan)["Amount"], "105")
        self.assertIsNone(fusion.fields([dict(rows[0], score=.42)], plan))
        self.assertIsNone(fusion.fields([dict(text="Batch:715.|Status:Approved|Amount:9", score=.98)], plan))
        for value in ["105元", "1e5", "10.5.7", "N/A"]:
            self.assertIsNone(fusion.fields([dict(rows[0], text=rows[0]["text"].replace("105", value))], plan))
        with self.assertRaises(tasks.Stop):
            fusion.fields(rows + [dict(text="Amount: 400", score=1)], plan)

    def test_ambiguous_navigation_and_unsafe_controls(self):
        group = tabs(1)
        side = [dict(r, kind="TreeItem", name=f"Other {i}", box=[20, 80+i*20, 99, 20], selected=False)
                for i, r in enumerate(group)]
        self.assertEqual(list(fusion.candidates(group + side)), [r["name"] for r in group])
        side[2]["selected"] = True
        for unsafe in (group + side, group + [group[0]], [dict(r, name="Delete " + r["name"]) for r in group]):
            with self.assertRaises(tasks.Stop):
                fusion.candidates(unsafe)

    def test_visual_conflict_blocks_computation(self):
        row = dict(kind="Edit", text="Batch:642|Status:Approved|Amount:141")
        area = SimpleNamespace(width=80, height=25, size=(80, 25))
        with patch.object(fusion, "pixels", return_value=area), \
                patch.object(fusion, "trim_blank_margin", return_value=area), \
                patch.object(fusion, "ocr", return_value=[dict(text="Batch:642|Status:Approved|Amount:147", score=.96)]):
            with self.assertRaisesRegex(tasks.Stop, "不符"):
                fusion.read_page(None, [row], fusion.parse(GOAL), None)

    def test_named_tabs_must_align_with_the_content(self):
        pages = [dict(r, name=label) for label, r in zip(("Alpha", "West", "Transit"), tabs(1))]
        with self.assertRaises(tasks.Stop):
            fusion.candidates(pages)
        panel = dict(kind="Image", name="", box=[75, 45, 250, 155])
        self.assertEqual(list(fusion.candidates(pages + [panel])), ["Alpha", "West", "Transit"])

    def test_split_page_label_requires_second_complete_read(self):
        parts = [dict(text=t, score=.99) for t in ("Document", "2")]
        for second in ("Document 2", "Document 3"):
            with patch.object(fusion, "pixels", return_value=SimpleNamespace(height=22)), patch.object(
                    fusion, "ocr", side_effect=[parts, [dict(text=second, score=.96)]]):
                self.assertEqual(fusion.visible_label(None, tabs(1)[1], None), second == "Document 2")

    def test_retry_only_same_image_on_exhausted_cuda_arena(self):
        gpu = Mock(side_effect=RuntimeError("BFCArena"))
        cpu = Mock(return_value=SimpleNamespace(txts=[]))
        for stage in (cpu.text_det, cpu.text_rec):
            stage.session.session.get_providers.return_value = ["CPUExecutionProvider"]
        with patch.object(vision, "_engine", side_effect=[gpu, cpu]) as engine:
            self.assertEqual(vision.recognize(b"same frame")["lines"], [])
            engine.assert_called_with(cpu=True)
            cpu.assert_called_once_with(b"same frame", use_det=True)
        with patch.object(vision, "_engine", return_value=Mock(side_effect=RuntimeError("invalid model"))) as engine:
            with self.assertRaisesRegex(RuntimeError, "invalid model"):
                vision.recognize(b"image")
            engine.assert_called_once()


class NavigationTests(unittest.IsolatedAsyncioTestCase):
    async def test_occlusion_and_changed_snapshot_stop_before_click(self):
        for visible in (False, True):
            see = AsyncMock(return_value=tabs(2))
            with patch.object(fusion, "capture", return_value=(None, None)), patch.object(
                    fusion, "visible_label", return_value=visible):
                with self.assertRaises(tasks.Stop):
                    await fusion.navigate(see, object(), tabs(1), "Document 3")
                self.assertFalse(any(c.args[0].startswith("v") for c in see.await_args_list))

    async def test_bad_hint_replans_and_restores(self):
        page = 1
        clicked = []
        @asynccontextmanager
        async def session(*args, **kwargs):
            async def observe(command=None):
                return tabs(page)
            yield observe

        async def navigate(see, window, rows, label):
            nonlocal page
            clicked.append(label)
            page = int(label[-1])
            return tabs(page)

        def read(*args):
            return dict(Batch="642", Status="Approved" if page == 2 else "Draft", Amount=str(page)), "image"

        hints = Mock()
        hints.get.return_value = {experience.token("Document 3")}
        trace = {"steps": []}
        with patch.object(fusion.scout, "session", session), patch.object(fusion, "navigate", navigate), \
                patch.object(fusion, "capture", return_value=(None, None)), patch.object(fusion, "read_page", read):
            record, _ = await fusion.inspect(None, SimpleNamespace(app="test"), fusion.parse(GOAL), hints, trace)
        self.assertEqual(clicked, ["Document 3", "Document 2", "Document 1"])
        self.assertEqual(record["Amount"], "2")
        self.assertTrue(trace["steps"][1]["hint"])
        self.assertEqual(trace["steps"][1]["decision"], "reject")
        self.assertEqual(trace["restore"], "verified")

    async def test_no_partial_total_or_experience(self):
        specs = [tasks.Window("sample.exe", title) for title in ("A", "B")]
        pinned = [SimpleNamespace(identity=(1, 1)), SimpleNamespace(identity=(2, 2))]
        with patch.object(fusion.native, "Window", side_effect=pinned), patch.object(
                experience, "Hints") as hints, patch.object(fusion, "inspect", side_effect=[
                    ({"Amount": "1"}, (("key",), ["hint"])), tasks.Stop("missing")]):
            result = await fusion.run(SimpleNamespace(lock=asyncio.Lock()), GOAL, specs, True)
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("result", result)
        hints.return_value.put.assert_not_called()
        hints.return_value.save.assert_not_called()
