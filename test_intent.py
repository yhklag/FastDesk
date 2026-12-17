import json
import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import planner
import tasks
from fastdesk import Runner


class IntentTests(unittest.TestCase):
    def test_complete_commands_only(self):
        for text, op, key in [("读取库存", "read", ""), ("求和库存", "sum", ""),
                              ("先确认货号相同，再求绝对差库存", "gap", "货号"),
                              ("请先确认货号一致，再核对库存。", "compare", "货号")]:
            plan = tasks.check_plan(text, tasks.direct_plan(text), 2)
            self.assertEqual((plan["op"], plan["key"], plan["fields"]), (op, key, ["库存"]))
        for text in ["核对库存和颜色", "先确认货号一致再核对库存和数量", "先确认货号再核对库存",
                     "读取库存，若缺货则通知我", "请看一下库存", "核对库存是否一致"]:
            self.assertIsNone(tasks.direct_plan(text))

    def test_condition_cannot_be_dropped_or_swapped(self):
        for text in ("如果货号相同，核对库存", "先确认货号一致，再核对库存", "如果是同一货号，核对库存"):
            for key, fields in [("", ["库存"]), ("库存", ["货号"])]:
                with self.assertRaises(tasks.Stop):
                    tasks.check_plan(text, dict(op="compare", key=key, fields=fields), 2)
            tasks.check_plan(text, dict(op="compare", key="货号", fields=["库存"]), 2)

    def test_unknowns_do_not_establish_identity_or_equality(self):
        def row(code, value):
            return {"货号": {"value": code}, "库存": {"value": value, "label": "库存"}}

        for op in ("compare", "sum", "gap"):
            plan = dict(op=op, key="货号", fields=["库存"])
            for code, a, b in [("—", "1 件", "1 件"), ("A", "N/A", "n/a"), ("B", "3 件", "-"),
                               ("C", "未知", "未知"), ("D", "0", "停用"), ("E", "暂无数据", "暂无数据")]:
                with self.assertRaises(tasks.Stop):
                    tasks.calculate(plan, [row(code, a), row(code, b)])
        result = tasks.calculate(dict(op="compare", key="货号", fields=["库存"]),
                                 [row("A", "0 件"), row("A", "0件")])
        self.assertEqual(result, {"库存": True})

    def test_cloud_transport_never_follows_redirects_or_returns_bodies(self):
        for provider, host in [("openai", "api.openai.com"), ("deepseek", "api.deepseek.com")]:
            with patch.dict(os.environ, {provider.upper() + "_API_KEY": "unit-test-only"}), \
                    patch("planner.http.client.HTTPSConnection") as connect:
                conn = connect.return_value
                reply = conn.getresponse.return_value
                reply.status = 302
                with self.assertRaisesRegex(RuntimeError, f"^{provider} HTTP 302$"):
                    planner.cloud_intent(provider, tasks.INTENT, "看一下库存")
                reply.read.assert_not_called()
                conn.request.assert_called_once()
                connect.assert_called_once_with(host, timeout=15)
                conn.close.assert_called_once()
                reply.status = 200
                reply.read.return_value = b'{"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
                self.assertEqual(planner.cloud_intent(provider, tasks.INTENT, "看一下库存"), {})
                messages = json.loads(conn.request.call_args.args[2])["messages"]
                self.assertEqual(messages[1], {"role": "user", "content": "看一下库存"})

    def test_misconfiguration_stops_before_connections(self):
        with patch.dict(os.environ, {}, clear=True), patch("planner.http.client.HTTPSConnection") as connect:
            self.assertEqual(planner.intent_provider(), "local")
            with self.assertRaisesRegex(RuntimeError, "Missing"):
                planner.cloud_intent("openai", tasks.INTENT, "查看库存")
            with self.assertRaises(ValueError):
                planner.cloud_intent("deepseek", tasks.ALIGN, {"labels": ["库存"]})
            os.environ["FASTDESK_PROVIDER"] = "invalid"
            with self.assertRaises(ValueError):
                planner.intent_provider()
            connect.assert_not_called()


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_instruction_leaves_device_and_rules_skip_both_models(self):
        runner = Runner()
        self.addAsyncCleanup(runner.close)
        rows = [{"kind": "Text", "id": "", "name": "库存量：89 件", "selected": False}]

        @asynccontextmanager
        async def session(*args):
            yield AsyncMock(return_value=rows)

        source = [tasks.Window("local.exe", "TestWindow")]
        with patch.dict(os.environ, {"FASTDESK_PROVIDER": "deepseek"}), patch("native.Window"), \
                patch("scout.session", session), patch("planner.cloud_intent") as cloud, \
                patch("planner.structured") as local:
            direct = await tasks.run(runner, "读取库存量", source)
            self.assertEqual((direct["status"], direct["model_calls"]), ("read", 0))
            cloud.assert_not_called()
            local.assert_not_called()
            cloud.return_value = {"op": "read", "key": "", "fields": ["库存"]}
            local.return_value = {"库存": ["库存量"]}
            result = await tasks.run(runner, "告诉我库存有多少", source)
            self.assertEqual(result["result"], {"库存": ["89 件"]})
            cloud.assert_called_once_with("deepseek", tasks.INTENT, "告诉我库存有多少")
            local.assert_called_once_with(runner, tasks.ALIGN, {"goals": ["库存"], "labels": ["库存量"]})
            cloud.return_value = {"op": "send", "fields": ["库存"], "key": ""}
            blocked = await tasks.run(runner, "告诉我库存有多少", source)
            self.assertEqual(blocked["status"], "blocked")
            self.assertNotIn("result", blocked)
