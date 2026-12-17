import io
import unittest
from unittest.mock import AsyncMock, patch

import charts
import scout
from fixtures.series import figure


def control(name, ident, kind="TabItem", **kwargs):
    return dict({"name": name, "id": ident, "kind": kind, "select": True,
                 "selected": False, "expand": False}, **kwargs)


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_unsafe_and_duplicate_controls_skipped(self):
        rows = [control(name, str(i)) for i, name in enumerate(
            ["提交订单", "删除全部", "Reset", "发送", "重复", "重复"])]
        rows += [control("商品", "b", "Button"), control("资料", "c", select=False)]
        observe = AsyncMock(return_value=rows)
        data, hints = await scout.search(observe, "商品", set())
        self.assertEqual(data["status"], "not_found")
        self.assertFalse(hints)
        observe.assert_awaited_once_with()

    async def test_stale_hint_and_new_tree(self):
        first = [control("基本信息", "t1", selected=True), control("国际站", "t2")]
        second = [control("基本信息", "t1"), control("国际站", "t2", selected=True),
                  control("档案", "a", "TreeItem", expand=True)]
        last = [*second[:2], control("档案", "a", "TreeItem"), control("运单编号：B02", "", "Text")]
        observe = AsyncMock(side_effect=[first, second, second, last, last, last])
        result, hints = await scout.search(observe, "运单编号", {("TabItem", "旧站")})
        self.assertEqual(result["reads"], ["B02"])
        self.assertEqual({("TabItem", "国际站"), ("TreeItem", "档案")}, hints)
        self.assertEqual([a["op"] for a in result["actions"]], ["select", "expand"])

    async def test_changing_answer_not_accepted(self):
        rows = [[control("状态：" + s, "", "Text")] for s in ["一", "二"]]
        with self.assertRaisesRegex(RuntimeError, "changed"):
            await scout.search(AsyncMock(side_effect=rows), "状态", set())
        with self.assertRaisesRegex(RuntimeError, "Ambiguous"):
            scout.match(rows[0] + rows[1], "状态")

    async def test_no_repeat_if_unchanged(self):
        observe = AsyncMock(return_value=[control("更多", "m")])
        with patch.object(scout, "time") as clock:
            clock.monotonic.side_effect = [0, 2]
            with self.assertRaisesRegex(RuntimeError, "Unconfirmed"):
                await scout.search(observe, "版本", set())
        self.assertEqual([a.args for a in observe.call_args_list], [(), ("s0",), ("?",)])

    async def test_selection_goal_and_action_limit(self):
        rows = [control("报表", "1"), control("位置", "2", selected=True)]
        self.assertEqual(scout.match(rows, "位置"), "位置")
        self.assertIsNone(scout.match(rows, "报表"))
        states = [[control(str(i), str(i), selected=(i == n)) for i in range(18)] for n in range(17)]
        observe = AsyncMock(side_effect=[states[0]] + [s for s in states[1:] for _ in range(2)])
        data, _ = await scout.search(observe, "未出现", set())
        self.assertEqual(data["status"], "limit")
        self.assertEqual(len(data["actions"]), 16)

    async def test_sensitive_goal_rejected_before_attachment(self):
        with self.assertRaises(ValueError):
            await scout.find(None, "app.exe", "fake", "密码")


class ChartTests(unittest.TestCase):
    def test_unlabelled_series(self):
        for dark in (False, True):
            for dpi in (72, 100, 144):
                for kind in ("line", "candles", "bars", "crossed"):
                    with self.subTest(dark=dark, dpi=dpi, kind=kind):
                        buf = io.BytesIO()
                        figure(kind, dpi, dark).savefig(buf, format="png")
                        if kind == "crossed":
                            with self.assertRaises(RuntimeError):
                                charts.analyze(buf.getvalue())
                            continue
                        result = charts.analyze(buf.getvalue())
                        self.assertEqual(result["kind"], kind)
                        self.assertEqual(result["direction"], "down" if kind == "bars" else "up")
                        if kind == "line":
                            self.assertAlmostEqual(result["peak_x_fraction"], .6, delta=.02)
                            self.assertAlmostEqual(result["trough_x_fraction"], .2, delta=.02)
                        else:
                            self.assertEqual((result["count"], result["peak_1based"], result["trough_1based"]),
                                             (7, 2, 5) if kind == "bars" else (8, 6, 2))


if __name__ == "__main__":
    unittest.main()
