"""Offline tests for observation and planning boundaries. No executable or provider calls."""

import json
from unittest import TestCase
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

import horizon
import horizonbench


class HorizonTests(TestCase):
    def test_scroll_overlap(self):
        rows = [[str(n), "item"] for n in range(1, 19)]
        facts = [dict(cells=[["code", "name"]] + rows[:10]), dict(cells=rows[7:])]
        self.assertEqual(horizon.progress(facts, ["Line 2/19"]), 0)
        self.assertEqual(horizon.progress(facts, ["Line 2/23"]), 4)
        self.assertIsNone(horizon.progress(facts, ["Page 2/19"]))
        self.assertEqual(horizon.coverage(facts)["count"], 18)

    def test_hole_and_conflict(self):
        data = [[str(n), "item"] for n in range(1, 15)]
        for bad in (data[:6] + data[7:], data + [["7", "other"]]):
            self.assertIsNone(horizon.progress([dict(cells=bad)], ["Line 1/14"]))

    def test_page_evidence(self):
        pages = {}
        horizon.register_page(pages, ["Page 1"], ["PAGE 2 OF 2"], "x")
        self.assertFalse(pages)
        horizon.register_page(pages, ["Page 1"], ["PAGE 1 OF 2"], "x")
        horizon.register_page(pages, ["页: 2"], ["PAGE 2 OF 2"], "x")
        self.assertFalse(horizon.complete(pages))
        horizon.register_page(pages, ["页: 2"], ["PAGE 2 OF 3"], "y")
        self.assertFalse(horizon.complete(pages))
        horizon.register_page(pages, ["页: 2"], ["PAGE 2 OF 2"], "y")
        self.assertTrue(horizon.complete(pages))

    def test_viewport(self):
        data = dict(
            size=[800, 500],
            origin=[310, 70],
            children=[[1, "x", 0, [0, 0, 800, 440]]],
            rows=[dict(kind="Custom", box=[320, 80, 740, 400]), dict(kind="Edit", box=[320, 80, 30, 14])],
        )
        self.assertEqual(horizon.pane(data), [10, 10, 740, 400])

    def test_surface_affordances(self):
        rows = [
            dict(id=n, kind="Button", name=name, enabled=n != 2, help=help_text)
            for n, (name, help_text) in enumerate(
                [
                    ("Unknown", "Fit document to window"),
                    ("Run", ""),
                    ("Next page", ""),
                    ("Send", "send a page"),
                    ("上一页", ""),
                ]
            )
        ]
        self.assertEqual(set(horizon.services(dict(rows=rows))), {"b0", "b4"})

    def test_prediction_binding(self):
        reply = dict(
            choices={"new.txt": ["secret", "x"], "a.bin": ["z"]}, output="out.txt", editable="new.txt"
        )
        with patch.object(horizon.discovery, "catalog", return_value={}), patch.object(
            horizon.discovery,
            "candidates",
            return_value={"x": {"desc": "Editor"}, "z": {"desc": "Data viewer"}},
        ), patch.object(horizon.discovery, "decide", return_value=reply) as decide:
            _, plan = horizon.predict(None, "out.txt", list(reply["choices"]))
            self.assertEqual(plan["choices"]["new.txt"], ["x"])
            self.assertTrue(
                horizon.predict(None, "out.txt", list(reply["choices"]), memory=plan)[1]["reused"]
            )
            self.assertEqual(decide.call_count, 1)
            reply["output"] = "../out.txt"
            with self.assertRaises(ValueError):
                horizon.predict(None, "../out.txt", list(reply["choices"]))

    def test_reuse_only_successful_transitions(self):
        trace = dict(
            passed=False,
            plan=dict(output="o.txt", surface=[401, 307]),
            events=[],
            software={"x": "tool"},
            journey=[
                dict(name="x", decision=dict(action="pageup"), changed=True),
                dict(name="x", decision=dict(action="wheel"), changed=False, labels={"wheel": "wheel"}),
                dict(name="x", decision=dict(action="done"), changed=True, visual="canary"),
            ],
        )
        self.assertEqual(horizon.learn(trace), {})
        trace["passed"] = True
        memory = horizon.learn(trace)
        self.assertEqual(memory["navigation"], {"tool": "wheel"})
        self.assertNotIn("surface", memory["plan"])
        self.assertNotIn("canary", json.dumps(memory))

    def test_no_answer_without_native_evidence(self):
        with TemporaryDirectory() as tmp, patch.object(
            horizon, "execute", return_value=dict(events=[], software=dict(x="one", y="two"))
        ):
            p = Path(tmp)
            result = horizonbench.run(p, dict(out=tmp, cache=tmp, seed=773, variant=0))
            self.assertFalse(result["passed"])
            self.assertFalse(result["produced"])
            self.assertFalse(result["verified_views"])
            self.assertEqual(len((p / "files" / "shift.log").read_text().splitlines()), 111)

    def test_ambiguous_first_frame_after_navigation(self):
        from PIL import Image

        first = [["19.0rbit"]]
        check = [{"caption": "19,Orbit"}]
        more = first + [["28,Ring"]]
        data = {
            "x": (
                dict(rows=[], size=[460, 280], origin=[0, 0], children=[], doc={}, menus=[]),
                Image.new("RGB", (460, 280)),
            )
        }
        trace = dict(goal="reconcile", plan=dict(editable="x"))
        with patch.object(horizon, "scan", return_value=first), patch.object(
            horizon.discovery, "decide", return_value={"investigate": ["x"]}
        ), patch.object(horizon, "explore", return_value=more), patch.object(
            horizon.seek, "visual", return_value=check
        ) as check_frame:
            facts = horizon.gather({"x": None}, data, trace, None, None, None, {})
        check_frame.assert_called_once()
        self.assertEqual(facts["x"]["visual_check"], check)
        self.assertEqual(facts["x"]["ocr_may_confuse_similar_characters"], more)

    def test_one_retry_for_incomplete_decision(self):
        error = RuntimeError("deepseek incomplete response")
        with patch.object(horizon.planner, "cloud_intent", side_effect=[error, {"action": "done"}]) as model:
            log = []
            self.assertEqual(horizon.discovery.decide("inspect", {"count": 12}, log), {"action": "done"})
            self.assertEqual(log, ["compact"])
            self.assertEqual(model.call_count, 2)
            self.assertEqual(model.call_args_list[0].args[2], model.call_args_list[1].args[2])
        with patch.object(horizon.planner, "cloud_intent", side_effect=error) as model:
            with self.assertRaises(RuntimeError):
                horizon.discovery.decide("inspect", {}, [])
            self.assertEqual(model.call_count, 2)

    def test_partial_menu_rebinding(self):
        memory = {
            "moves": [
                ["select", "Edit > Select All", "", ".txt"],
                ["type", "type over selection", "$content", ".txt"],
            ]
        }
        choices = {"c1": ("popup", 1, "Edit"), "c2": ("popup", 2, "Other")}
        self.assertEqual(horizon.seek.rebind(memory, False, choices, {}, [], ".txt"), [["c1", ""]])
        history = [dict(kind="popup", label="Edit", ok=True)]
        submenu = {"x": ("popup", 7, "Select All")}
        self.assertEqual(horizon.seek.rebind(memory, False, submenu, {}, history, ".txt"), [["x", ""]])
        self.assertEqual(horizon.seek.rebind(memory, False, submenu, {}, [], ".txt"), [])
        submenu["y"] = submenu["x"]
        self.assertEqual(horizon.seek.rebind(memory, False, submenu, {}, history, ".txt"), [])
        typing = {"k": ("type", 1, "type over selection")}
        self.assertEqual(horizon.seek.rebind(memory, False, typing, {}, history, ".txt"), [])
        self.assertEqual(
            horizon.seek.rebind(memory, False, typing, {"selected": True}, history, ".txt"),
            [["k", "$content"]],
        )

    def test_cross_page_and_scrollbar_track(self):
        pages = {}
        horizon.register_page(pages, ["Page 2"], ["PAGE 2 OF 3", "PAGE 3 OF 3"], "x")
        self.assertFalse(pages)
        horizon.register_page(pages, ["页: 2"], ["第 2 页 共 3 页"], "y")
        self.assertEqual(pages, {2: (3, "y")})
        row = dict(kind="Button", name="Next page", enabled=True, id=12)
        self.assertFalse(horizon.services(dict(rows=[dict(row, box=[10, 11, 15, 610])])))
        self.assertTrue(horizon.services(dict(rows=[dict(row, box=[10, 11, 28, 28])])))
        self.assertEqual(horizon.joined([dict(unverified=True, vision=["mixed"], cells=[])]), [])
