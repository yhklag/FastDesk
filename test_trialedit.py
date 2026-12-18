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
