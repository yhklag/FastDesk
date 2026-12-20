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
