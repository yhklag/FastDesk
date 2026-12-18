"""Exercise probe decisions against a simulated control; no desktop input."""

import ctypes
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ensemble
import trialedit


class RejectionTests(unittest.TestCase):
    def test_title_vetoes(self):
        for title, reason in (
            ("Format not supported - table.csv - Viewer", "unsupported"),
            ("map.bmp – Unsupported file format", "unsupported"),
            ("不支持的文件格式 - 资料", "unsupported"),
            ("此文件类型不支持", "unsupported"),
            ("Letter [Read-Only]", "readonly"),
            ("副本（只读）", "readonly"),
            ("Error - sample", "error"),
            ("Failed to open input", "error"),
            ("无法打开文件", "error"),
            ("error.csv - Editor", None),
            ("Read Only.md - Editor", None),
            ("Notes - Errorless Studio", None),
        ):
            with self.subTest(title=title):
                self.assertEqual(trialedit.rejection(title), reason)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.path = base / "delivery" / "doc.csv"
        self.original = "a,b\r\n中,2\r\n"
        for d in ("inputs", "delivery"):
            (base / d).mkdir()
            (base / d / self.path.name).write_bytes(self.original.encode())
        self.app = self.path.name, SimpleNamespace(pid=5), 10
        self.buffer = self.original
        self.selection = 3 | (4 << 16)
        self.changes = []
        self.refuse = self.prior = self.bad_undo = False
        for module, attr, value in (
            (ensemble.roam, "private_desktop", None),
            (ensemble.roam, "pid", 5),
            (ensemble.relay, "active", None),
            (ensemble.gui, "GetWindowText", "doc.csv - Editor"),
            (ensemble.gui, "GetClassName", "Edit"),
            (ensemble.panels, "doc_controls", [11]),
            (ensemble, "target", 10),
        ):
            stack.enter_context(patch.object(module, attr, return_value=value))
        stack.enter_context(patch.object(ensemble.relay.native, "send", self.send))
        stack.enter_context(patch.object(ensemble.relay.native, "read_value", lambda *_: self.buffer))

    def send(self, hwnd, msg, count=0, address=0):
        self.assertEqual(hwnd, 11)
        if msg == 0xB0:
            return self.selection
        if msg == 0xB1:
            self.selection = count | (address << 16)
        elif msg == 0xC6:
            return self.prior
        elif msg == 0xC2:
            self.assertEqual((count, self.selection), (1, 0))
            self.changes.append("edit")
            if not self.refuse:
                self.buffer = ctypes.wstring_at(address) + self.buffer
        elif msg == 0xC7:
            self.changes.append("undo")
            if not self.bad_undo:
                self.buffer = self.original
        else:
            self.fail(f"Unexpected message {msg}")

    def run_probe(self):
        return trialedit.probe(self.app, self.original.splitlines(), self.path)

    def test_readback_and_restore(self):
        selection = self.selection
        result = self.run_probe()
        self.assertEqual(result["trial"], "verified")
        self.assertTrue(result["undo_verified"])
        self.assertEqual(self.changes, ["edit", "undo"])
        self.assertEqual((self.buffer, self.selection), (self.original, selection))
        self.assertEqual(self.path.read_bytes(), self.original.encode())

    def test_undo_failure_aborts(self):
        self.bad_undo = True
        with self.assertRaisesRegex(ValueError, "undo not verified"):
            self.run_probe()

    def test_refusal_does_not_trigger_undo(self):
        self.refuse = True
        self.assertEqual(self.run_probe()["trial"], "unchanged")
        self.assertEqual(self.changes, ["edit"])

    def test_unknown_when_readback_missing_or_preexisting_change(self):
        self.prior = True
        self.assertEqual(self.run_probe()["trial"], "unknown")
        self.prior = False
        self.buffer = ""
        self.assertEqual(self.run_probe()["trial"], "unknown")
        self.assertFalse(self.changes)

    def test_blocked_window_and_stale_copy(self):
        ensemble.gui.GetWindowText.return_value = "Format not supported - doc.csv"
        with self.assertRaisesRegex(ValueError, "unsupported"):
            self.run_probe()
        self.path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.run_probe()
        self.assertFalse(self.changes)


class NativeTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.path = folder / "delivery" / "copy.tsv"
        self.rows = ["p\tq", "x\ty", "1\t2", "a\tb"]
        self.kept = [self.rows[i] for i in [0, 3, 2]]
        for part in ("delivery", "inputs"):
            (folder / part).mkdir()
            (folder / part / self.path.name).write_text("\n".join(self.rows), "utf8")
        self.steps = []
        self.app = self.path.name, object(), 3
        self.state = (3, None, None, {"key": "init"})
        self.response = dict(rect=[10, 2, 110, 28], percent=4)
        for module, attr, value in (
            (ensemble.roam, "private_desktop", None),
            (ensemble.roam, "render", None),
            (ensemble.gui, "GetWindowText", self.path.name),
            (ensemble, "target", 3),
            (ensemble, "focus_child", 4),
            (trialedit.time, "sleep", None),
        ):
            stack.enter_context(patch.object(module, attr, return_value=value))
        self.post = stack.enter_context(patch.object(ensemble.gui, "PostMessage"))
        stack.enter_context(patch.object(ensemble, "guarded_input", side_effect=self.key))
        stack.enter_context(patch.object(ensemble, "frame_delta", side_effect=lambda *_: self.response))

    def key(self, app, keys, event):
        self.assertEqual(app, self.app)
        event["actions"].extend(keys)
        if keys == ["ctrl+s"]:
            sep = "\n\n" if event["separator"] == "enter" else "\n"
            self.path.write_text(sep.join(self.kept), "utf8")

    def run_native(self):
        return trialedit.try_native(self.app, self.state, self.rows, self.kept, self.path, self.steps)

    def test_observed_paragraph_expansion_selects_alternative(self):
        self.assertTrue(self.run_native())
        self.assertEqual(self.path.read_text("utf8").splitlines(), self.kept)
        self.assertEqual([event["separator"] for event in self.steps], ["enter", "shift+enter"])
        self.assertTrue(self.steps[0]["mismatch"])
        self.assertTrue(self.steps[-1]["verified"])
        self.assertIn(9, [c.args[2] for c in self.post.call_args_list])

    def test_no_selection_no_character_or_save(self):
        self.response.clear()
        self.assertFalse(self.run_native())
        self.assertTrue(self.steps[0]["selection_unconfirmed"])
        self.post.assert_not_called()
        self.assertNotIn("ctrl+s", self.steps[0]["actions"])

    def test_changed_focus_and_stale_input_fail_closed(self):
        ensemble.focus_child.side_effect = [4, 7]
        with self.assertRaisesRegex(ValueError, "focus"):
            self.run_native()
        self.post.assert_not_called()
        self.path.write_text("changed", "utf8")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.run_native()

    def test_alternative_requires_specific_mismatch(self):
        self.assertFalse(trialedit._extra_breaks(["a", "b", "c"], ["a", "c"]))
        self.assertFalse(trialedit._extra_breaks(["a", "", "b"], ["a", "c"]))
        self.assertFalse(trialedit._extra_breaks(["a"], ["a"]))
        self.assertTrue(trialedit._extra_breaks(["a", "", "c"], ["a", "c"]))
