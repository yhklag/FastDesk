"""Offline checks for format and Save As boundaries."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import savesurface


class ImageSaveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = self.root / "picture.png"
        self.rows = [dict(kind="Text", name="Format"),
                     dict(kind="Button", enabled=True, name="OK"),
                     dict(kind="Button", enabled=True, name="Cancel")]
        self.labels = ["Format", ".png", "OK", "Cancel"]

    def test_only_unique_format_and_button(self):
        self.assertEqual(savesurface._format_button(self.rows, self.labels, ".png"), self.rows[1])
        for row in (self.rows[1], dict(kind="Edit", name="Path"),
                    dict(kind="Text", name="Replace?"), dict(kind="Button", enabled=True, name="Yes")):
            with self.subTest(row=row), self.assertRaises(ValueError):
                savesurface._format_button(self.rows + [row], self.labels, ".png")

    def test_reject_overwrite_or_different_extension(self):
        for labels in (self.labels + ["Overwrite"], self.labels + [".png"], [".png"], ["Format", ".bmp"]):
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                savesurface._format_button(self.rows, labels, ".png")

    def test_only_requested_file_or_one_extra_extension(self):
        self.target.touch()
        self.assertEqual(savesurface._output(self.target), self.target)
        appended = self.target.rename(self.root / "picture.png.png")
        self.assertEqual(savesurface._output(self.target), appended)
        self.target.touch()
        with self.assertRaises(ValueError):
            savesurface._output(self.target)

    def test_unexpected_filename_or_hardlink_rejected(self):
        original = self.root / "elsewhere.png"
        original.touch()
        with self.assertRaises(ValueError):
            savesurface._output(self.target)
        private = self.root / "fresh"
        private.mkdir()
        dest = private / self.target.name
        os.link(original, dest)
        with self.assertRaises(ValueError):
            savesurface._output(dest)

    def test_resume_requires_verified_target_in_current_editor(self):
        app = (self.target.name, None, 11)
        event = dict(commit=True, matched="visual", predicted=dict(before="target"))
        events = [dict(preview_verified=True), dict(editor="new"), event]
        log = dict(steps={app[0]: events}, audit=dict(images={app[0]: ["mirror"]}))
        with patch.object(savesurface, "export") as save:
            self.assertFalse(savesurface.resume_picker(app, None, self.target, 42, {}))
            with self.assertRaisesRegex(ValueError, "Unverified"):
                savesurface.resume_picker(app, None, self.target, 42, log)
            save.assert_not_called()
            events.insert(-1, dict(preview_verified=True))
            self.assertTrue(savesurface.resume_picker(app, None, self.target, 42, log))
            save.assert_called_once_with(app, None, self.target, ["mirror"], event, None, picker=42)
            self.assertTrue(event["resumed_save"])

    def test_resume_rejects_other_owner_without_input(self):
        for directory in ("inputs", "delivery"):
            (self.root / directory).mkdir()
            (self.root / directory / self.target.name).write_bytes(b"original")
        path = self.root / "delivery" / self.target.name
        with (patch.object(savesurface.roam, "private_desktop"),
              patch.object(savesurface.relay, "active"),
              patch.object(savesurface.gui, "GetWindow", return_value=99),
              patch.object(savesurface.gui, "PostMessage") as send,
              self.assertRaisesRegex(ValueError, "Unbound image save dialog")):
            savesurface.export((path.name, None, 11), None, path, ["half"], {}, None, picker=42)
        send.assert_not_called()

    def test_modified_copy_rejected_before_trigger(self):
        for directory, value in (("inputs", b"original"), ("delivery", b"changed")):
            (self.root / directory).mkdir()
            (self.root / directory / self.target.name).write_bytes(value)
        trigger = Mock()
        with patch.object(savesurface.roam, "private_desktop"), self.assertRaises(ValueError):
            savesurface.export((self.target.name, None, None), None, self.root / "delivery" / self.target.name,
                               ["mirror"], {}, trigger)
        trigger.assert_not_called()
