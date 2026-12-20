"""Exercise observed document feedback and failure-only memory."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import buffercommit
import docbuffer
import ensemble
import skillstore


class SavedStateTests(unittest.TestCase):
    def setUp(self):
        self.notice = dict(kind="Text", name="demo.txt is saved", box=[10, 42, 92, 21])
        self.ok = dict(kind="Button", enabled=True, name="OK", invoke=True, id=3, box=[28, 65, 30, 20])
        self.rows = [dict(self.ok, name="Close", box=[70, 1, 20, 18]), self.notice, self.ok]

    def test_receipt_requires_positive_text_and_no_second_action(self):
        self.assertEqual(docbuffer.save_receipt(self.rows, "demo.txt"), self.ok)
        for text in ("demo.txt is not saved", "demo.txt is saved?", "other.txt is saved", "demoXtxt is saved"):
            self.assertIsNone(docbuffer.save_receipt([dict(self.notice, name=text), self.ok], "demo.txt"))
        for extra in (dict(self.ok, name="Close"), dict(self.ok, name="Cancel"), dict(kind="Edit"), self.notice):
            self.assertIsNone(docbuffer.save_receipt(self.rows + [extra], "demo.txt"))

    def test_drift_prevents_dialog_acknowledgment(self):
        proc = Mock(pid=4)
        proc.poll.return_value = None
        bridge = Mock()
        bridge.call.return_value = dict(signature="fresh", rows=self.rows)
        with (patch.object(docbuffer.gui, "IsWindow", return_value=True),
              patch.object(docbuffer.gui, "IsWindowEnabled", return_value=False),
              patch.object(docbuffer.gui, "GetWindow", return_value=2),
              patch.object(docbuffer.roam, "pid", return_value=4),
              patch.object(docbuffer.roam, "handles", return_value=[7]),
              patch.object(docbuffer.relay, "active")):
            with self.assertRaisesRegex(ValueError, "Unconfirmed save notice"):
                docbuffer._resume_saved(("demo.txt", proc, 2), bridge, {}, lambda: False)
            bridge.call.assert_called_once_with(7)

    def test_only_clear_client_buttons_are_tapped(self):
        gui = docbuffer.gui
        with (patch.object(gui, "ScreenToClient", side_effect=lambda h, pt: pt),
              patch.object(gui, "GetClientRect", return_value=(0, 0, 100, 100)),
              patch.object(gui, "ChildWindowFromPointEx", return_value=7) as child):
            self.assertTrue(docbuffer._notice_point(7, self.rows, self.ok))
            overlap = dict(kind="Custom", box=[42, 74, 8, 8])
            self.assertFalse(docbuffer._notice_point(7, self.rows + [overlap], self.ok))
            outside = dict(self.ok, box=[-1, 55, 80, 25])
            self.assertFalse(docbuffer._notice_point(7, [outside], outside))
            child.return_value = 9
            self.assertFalse(docbuffer._notice_point(7, self.rows, self.ok))

    def test_changed_notice_is_not_acted_on_or_retried(self):
        proc = Mock(pid=4)
        proc.poll.return_value = None
        bridge = Mock()
        view = dict(signature="current", rows=self.rows)
        with (patch.object(docbuffer.gui, "IsWindow", return_value=True),
              patch.object(docbuffer.gui, "IsWindowEnabled", return_value=False),
              patch.object(docbuffer.gui, "GetWindow", return_value=2),
              patch.object(docbuffer.roam, "pid", return_value=4),
              patch.object(docbuffer.roam, "handles", return_value=[7]),
              patch.object(docbuffer.relay, "active"),
              patch.object(docbuffer, "_notice_point", return_value=True),
              patch.object(docbuffer.relay, "tap") as tap):
            for second, stable in ((dict(view, signature="new"), True), (view, False)):
                bridge.call.reset_mock()
                bridge.call.side_effect = [view, second]
                with self.assertRaisesRegex(ValueError, "Changed save notice"):
                    docbuffer._resume_saved(("demo.txt", proc, 2), bridge, {}, Mock(side_effect=[True, stable]))
                tap.assert_not_called()
                self.assertEqual(bridge.call.call_count, 2)

    def test_visual_column_must_match_unique_observed_row(self):
        point = buffercommit.menu_point
        self.assertEqual(point([(29, 3)], (400, 30), 26, 14), (29, 14))
        self.assertEqual(point([(27, 13)], (400, 30), 26, 14), (27, 13))
        for proposals in ([], [(29, 3), (30, 4)], [(50, 7)], [(26, -3)], [(26, 31)]):
            self.assertIsNone(point(proposals, (400, 30), 26, 14))
        self.assertIsNone(point([(26, 3)], (400, 75), 26, 14))

    def test_learn_cause_only_for_responsible_editor(self):
        name = "private.csv"
        first = dict(method="document_buffer", source_verified=True, buffer_verified=True,
                     actions=["ctrl+s"], reset_copy=True)
        second = dict(first, editor="beta", commands=[["File", "Save"]], actions=["Save"])
        t = dict(attempts=[dict(name=name, id=k, version="1", bound=True) for k in ("alpha", "beta")],
                 steps={name: [first, second]}, software={name: "beta"}, passed=False,
                 runs=[dict(name=name, editor="alpha", error="saved content mismatch"),
                       dict(name=name, editor="beta", error="stale window")])
        with tempfile.TemporaryDirectory() as root:
            skills = skillstore.update(Path(root) / "memory.json", t, {})
        self.assertNotIn(name, json.dumps(skills))
        self.assertNotIn("ctrl+s", json.dumps(skills))
        self.assertFalse(skills["skills"])
        def evidence(app):
            return skills["capabilities"][app]["1"][".csv"]["evidence"]

        self.assertEqual(evidence("alpha")["shortcut_rejected"], 1)
        self.assertNotIn("lost_after_save", evidence("alpha"))
        self.assertEqual(evidence("beta")["lost_after_save"], 1)
        self.assertNotIn("shortcut_rejected", evidence("beta"))

    def test_negative_evidence_changes_order_but_does_not_exclude(self):
        pool = {k: dict(version="1", signals=["value_buffer", "widget_menu"]) for k in ("a", "b")}
        m = {"capabilities": {"a": {"1": {".csv": {"evidence": {"value_ignored": 1}}}}}}
        def order():
            return ensemble.responsive_order("new.tsv", list(pool), pool, [], m)[0]

        self.assertEqual(order(), ["b", "a"])
        pool["a"]["version"] = "2"
        self.assertEqual(order(), ["a", "b"])
