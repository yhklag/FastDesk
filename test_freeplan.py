"""Tests for untrusted observations, bounded plans and transfer. No network or desktop access."""

import json
import sqlite3
import unittest
from unittest.mock import patch

import freeplan
import grounding
import panels


def scene(key="A"):
    return {
        key: {
            "title": "Untitled",
            "fields": [],
            "controls": {key + "1": ["write", "Body", "red"], key + "2": ["press", "Save"]},
            "pixels": [[["red 8", "unit"], ["blue 2", "unit"], ["green 5", "unit"]]],
        }
    }


class GeneralPlanning(unittest.TestCase):
    def test_layout_keeps_columns_and_blocks(self):
        def line(x, y, s):
            return {"text": s, "box": [[x, y], [x + 15, y], [x + 15, y + 10], [x, y + 10]]}

        self.assertEqual(
            panels.layout([line(90, 1, "b"), line(0, 2, "a"), line(4, 13, "c"), line(3, 90, "d")]),
            [[["a", "b"], ["c"]], [["d"]]],
        )

    def test_label_uses_geometry(self):
        a = {"box": [200, 40, 80, 18], "kind": "Text", "name": "other"}
        b = {"box": [20, 39, 80, 18], "kind": "Text", "name": "target"}
        self.assertEqual(panels.nearby({"box": [20, 60, 110, 22]}, [a, b]), "target")

    def test_no_unlisted_action(self):
        ctx = {"windows": scene(), "goal": "free text", "history": []}
        with patch.object(
            freeplan, "infer", return_value={"actions": [{"control": "upload", "text": "x"}]}
        ):
            with self.assertRaises(KeyError):
                freeplan.ask(None, ctx)
        for label in ("Send", "Save As", "Save and Publish", "Delete", "Exit"):
            self.assertIsNone(panels.SAFE.fullmatch(label))

    def test_never_promote_failed_or_unverified(self):
        self.assertEqual(freeplan.learn({"passed": False}), {})
        self.assertEqual(freeplan.learn({"passed": True, "calls": [{"error": "timeout"}]}), {})

    def test_rebind_after_reordering_without_value_leak(self):
        trace = dict(
            passed=True,
            calls=[{"context": {"windows": scene(), "goal": "report"}}],
            history=[dict(result="text verified", op="write", label="Body", action=["A1", "secret"])],
        )
        memory = freeplan.learn(trace)
        self.assertNotIn("secret", json.dumps(memory))
        self.assertEqual(freeplan.match(memory, "report", scene("Z")), {"Z1": 0})
        self.assertFalse(freeplan.match(memory, "draft", scene()))
        self.assertFalse(freeplan.select_rule([memory, memory], "report", scene()))
        self.assertEqual(freeplan.select_rule([memory], "report", scene("Z")), memory)

    def test_compute_on_live_cells(self):
        states = scene()
        data = grounding.extract(states)
        query = "SELECT c2 FROM grid WHERE c1=:original"
        self.assertEqual(grounding.calculate(query, data, 1), ["8"])
        states["A"]["controls"]["A1"][2] = "green"
        self.assertEqual(grounding.calculate(query, grounding.extract(states), 1), ["5"])

    def test_ambiguous_table_rejected(self):
        states = scene()
        states.update(scene("B"))
        with self.assertRaises(ValueError):
            grounding.extract(states)

    def test_sql_restrictions_and_cardinality(self):
        data = grounding.extract(scene())
        for sql in (
            "DELETE FROM grid",
            "SELECT c1 FROM grid",
            "SELECT 1 FROM grid LIMIT 0",
            "SELECT randomblob(120) FROM grid LIMIT 1",
            "SELECT * FROM sqlite_master",
            "SELECT max(c1) FROM grid; SELECT 2",
            "SELECT 'x' FROM grid LIMIT 1 OFFSET 90",
        ):
            with self.subTest(sql=sql), self.assertRaises((ValueError, sqlite3.Error)):
                grounding.calculate(sql, data, 1)

    def test_projection_declines_changed_shape(self):
        state = scene()
        memory = dict(
            route=[["write", "Body", 0]], sql="SELECT max(c2) FROM grid", types=["TEXT", "INTEGER"], lines=4
        )
        trace = {}
        with patch.object(freeplan, "ask", return_value=[]) as ask:
            policy = grounding.policy(memory, trace)
            self.assertEqual(
                policy(None, dict(learned=["A1"], windows=state, history=[], goal="report")), []
            )
            ask.assert_called_once()
        self.assertTrue(trace["declined"])

    def test_wrong_provider_requires_opt_in(self):
        with patch("planner.intent_provider", return_value="local"), self.assertRaises(ValueError):
            grounding.induce({})
