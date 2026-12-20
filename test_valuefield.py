"""Safety checks for focused documents without a native edit handle."""

import unittest
from unittest.mock import Mock, patch

import docbuffer
import ensemble


class ValueFieldTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(kind="Edit", enabled=True, focusable=True, focused=True, write=True,
                        id=7, box=[5, 20, 640, 300], text="α\r\n\r\nβ\r\n")
        self.lines = ["α", "", "β"]

    def test_requires_exact_unique_focused_value(self):
        self.assertIs(docbuffer.value_field([self.row], self.lines), self.row)
        for change in (dict(enabled=False), dict(focused=False), dict(focusable=False),
                       dict(write=False), dict(kind="Text"), dict(text="α\nβ"), dict(text=None)):
            self.assertIsNone(docbuffer.value_field([dict(self.row, **change)], self.lines))
        duplicate = dict(self.row, id=8, focused=False)
        self.assertIsNone(docbuffer.value_field([self.row, duplicate], self.lines))

    @patch.object(ensemble, "guarded_input")
    @patch.object(docbuffer.gui, "GetWindowText", return_value="file.txt")
    def test_changed_value_or_focus_never_dispatches_save(self, title, guarded):
        for change in (dict(id=8), dict(focused=False), dict(text="wrong"), dict(box=[1, 1, 1, 1])):
            bridge = Mock()
            current = dict(self.row, text="β")
            current.update(change)
            bridge.call.side_effect = [{"ok": True}, {"rows": [current]}]
            with self.assertRaisesRegex(ValueError, "Unconfirmed value"):
                docbuffer._replace_value(("file.txt", None, 12), bridge, None, {"signature": "ok"},
                                         self.row, "β", ["β"], [], {"actions": []}, lambda: 12, lambda: True)
        guarded.assert_not_called()


class SelectedInputTests(unittest.TestCase):
    def setUp(self):
        self.proc = Mock()
        self.field = dict(kind="Edit", text="old\nvalue", enabled=True, focused=True, focusable=True,
                          write=True, hwnd=0, id=4, box=[10, 60, 300, 140])
        self.select = dict(kind="Button", enabled=True, invoke=True, id=3, name="Select All", box=[50, 4, 20, 20])
        self.view = dict(signature="tree", rows=[self.field, self.select, dict(self.select, name="Save", id=2)])
        self.bridge = Mock()
        self.event = {"actions": []}
        self.body = "甲\tA\nB"
        self.sent = []
        self.current = ""
        self.selected = False

        def call(h, args=""):
            if args:
                self.assertEqual(args, " 4 tree selection")
                return dict(supported=True, whole=self.selected)
            if self.sent:
                return dict(rows=[dict(self.field, text=self.current)])
            return self.view

        def send(h, msg, key, flags):
            self.assertTrue(self.selected)
            self.assertEqual(h, 22)
            self.sent.append((msg, key))
            if msg == 258:
                self.current += chr(key)
            elif msg == 256:
                self.current += "\n"

        self.bridge.call.side_effect = call
        self.enterContext(patch.object(docbuffer.roam, "private_desktop"))
        self.enterContext(patch.object(ensemble.seek, "center", return_value=(60, 14)))
        self.focus = self.enterContext(patch.object(ensemble, "focus_child", return_value=22))
        self.send = self.enterContext(patch.object(docbuffer.relay.native, "send", side_effect=send))
        self.point = self.enterContext(patch.object(ensemble, "point",
                                                    side_effect=lambda *a: setattr(self, "selected", True)))

    def enter(self):
        return docbuffer._range_entry(("private", self.proc, 22), self.bridge, self.view, self.field,
                                      self.body, self.event, lambda: 22, lambda: True)

    def test_exact_selection_and_native_prefixes(self):
        self.assertTrue(self.enter())
        self.assertEqual(self.current, self.body)
        self.assertTrue(self.event["range_input"])
        self.assertGreaterEqual(self.event["prefix_checks"], 4)
        self.assertEqual(self.sent, [(258, ord("甲")), (258, 9), (258, 65), (256, 13), (257, 13), (258, 66)])

    def test_ineligible_or_ambiguous_controls_are_never_pressed(self):
        self.view["rows"].append(dict(self.select, id=8))
        self.assertFalse(self.enter())
        self.view["rows"].pop()
        for text in ("", "\n", "\tfirst", "a\x00", "a\U0001f310"):
            self.body = text
            self.assertFalse(self.enter())
        self.bridge.call.assert_not_called()
        self.point.assert_not_called()
        self.send.assert_not_called()

    def test_unsupported_selection_leaves_legacy_path_available(self):
        self.bridge.call.side_effect = [dict(supported=False)]
        self.assertFalse(self.enter())
        self.point.assert_not_called()
        self.send.assert_not_called()

    def test_partial_selection_or_stale_toolbar_blocks_input(self):
        self.point.side_effect = None
        with self.assertRaisesRegex(ValueError, "Unconfirmed full selection"):
            self.enter()
        self.assertTrue(self.event["range_rejected"])
        self.event = {"actions": []}
        self.bridge.call.side_effect = [dict(supported=True, whole=False), dict(signature="different")]
        with self.assertRaisesRegex(ValueError, "Changed select"):
            self.enter()
        self.point.assert_called_once()
        self.send.assert_not_called()

    def test_first_character_mismatch_never_retries_or_saves(self):
        self.current = "old"
        with patch.object(ensemble.menuview, "command") as save, patch.object(
                docbuffer.gui, "GetWindowText", return_value="file.txt"):
            with self.assertRaisesRegex(ValueError, "Unconfirmed selection input"):
                docbuffer._replace_value(("file.txt", self.proc, 22), self.bridge, None, self.view,
                                         self.field, self.body, self.body.splitlines(), [], self.event,
                                         lambda: 22, lambda: True)
            save.assert_not_called()
        self.send.assert_called_once()
        self.assertTrue(self.event["range_rejected"])
        self.assertNotIn("range_input", self.event)
        self.assertNotIn("buffer_verified", self.event)

    def test_changed_focus_does_not_complete_an_entry(self):
        self.focus.side_effect = lambda *a: 33 if self.sent else 22
        with self.assertRaisesRegex(ValueError, "Changed selection target"):
            self.enter()
        self.send.assert_called_once()
        self.assertNotIn("range_rejected", self.event)

    def test_rejected_input_is_attributed_only_to_its_origin(self):
        import skillstore

        name = "sample.csv"
        t = dict(attempts=[dict(name=name, id=k, version="3", bound=True) for k in ("first", "other")],
                 steps={name: [dict(method="document_buffer", source_verified=True, range_rejected=True),
                               dict(editor="other")]}, software={name: "other"}, passed=False,
                 runs=[dict(name=name, editor="first", error="Unconfirmed selection input")])
        stats = skillstore.from_trace(t)["capabilities"]
        failed = stats["first"]["3"][".csv"]["evidence"]
        self.assertEqual(failed["range_rejected"], 1)
        self.assertNotIn("range_rejected", stats["other"]["3"][".csv"].get("evidence", {}))
        self.event.update(learned_recovery=list(failed))
        self.assertFalse(self.enter())
        self.bridge.call.assert_not_called()
        self.point.assert_not_called()

    def test_crlf_prefixes_preserve_empty_lines(self):
        self.body = "A\n\nB"
        normal = self.bridge.call.side_effect

        def crlf(root, args=""):
            view = normal(root, args)
            if self.sent:
                view["rows"][0]["text"] = self.current.replace("\n", "\r\n")
            return view

        self.bridge.call.side_effect = crlf
        self.assertTrue(self.enter())
        self.assertEqual(self.current, self.body)

    def test_tab_cannot_redirect_remaining_text_to_another_pane(self):
        normal = self.bridge.call.side_effect

        def focus_moved(root, args=""):
            view = normal(root, args)
            if self.current.endswith("\t"):
                view["rows"][0]["focused"] = False
            return view

        self.bridge.call.side_effect = focus_moved
        with self.assertRaisesRegex(ValueError, "Lost selection field"):
            self.enter()
        self.assertEqual(self.current, "甲\t")

    def test_rebind_selection_after_toolbar_update_only_with_identical_source(self):
        self.bridge.call.side_effect = [dict(supported=True, whole=False), self.view,
                                        dict(signature="new", rows=[dict(self.field, text="other")])]
        with self.assertRaisesRegex(ValueError, "Changed selection field"):
            self.enter()
        self.send.assert_not_called()

    def test_selection_does_not_teach_ignored_value_writes(self):
        import skillstore

        name = "sample.csv"
        trace = dict(attempts=[dict(name=name, id="first", version="3", bound=True)],
                     steps={name: [dict(method="document_buffer", source_verified=True, range_input=True)]},
                     software={name: "first"}, passed=False,
                     runs=[dict(name=name, editor="first", error="Unconfirmed value replacement")])
        stats = skillstore.from_trace(trace)["capabilities"]["first"]["3"][".csv"]
        self.assertNotIn("value_ignored", stats.get("evidence", {}))
