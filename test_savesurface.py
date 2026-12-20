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

    def test_format_after_picker_requires_return_to_verified_document(self):
        import ensemble
        from contextlib import ExitStack

        proc = Mock(pid=30)
        root, picker, options = 1, 2, 3
        path = self.root / "delivery" / self.target.name
        for directory in ("inputs", "delivery"):
            (self.root / directory).mkdir()
            (self.root / directory / path.name).write_bytes(b"original")
        bridge = Mock()
        bridge.call.return_value = {"rows": self.rows}
        focus = [picker]
        field = [path.name]

        def click(*args):
            self.assertEqual(focus[0], options)
            Path(field[0]).write_bytes(b"encoded")
            focus[0] = root

        with ExitStack() as stack:
            def fake(obj, key, value):
                return stack.enter_context(patch.object(obj, key, **(
                    {"side_effect": value} if callable(value) else {"return_value": value})))

            for module, key, value in [
                (savesurface.roam, "private_desktop", None), (savesurface.roam, "pid", 30),
                (savesurface.roam, "render", None), (savesurface.roam, "file_edit", 5),
                (savesurface.roam, "children", [(4, "Button", 1, "")]),
                (savesurface.roam, "replace", lambda _, s: field.__setitem__(0, s)),
                (savesurface.relay, "active", None), (savesurface.relay.native, "read_value", lambda *_: field[0]),
                (savesurface.gui, "GetWindow", root), (savesurface.gui, "GetClassName", "#32770"),
                (savesurface.gui, "GetWindowText", "Save"), (savesurface.gui, "IsChild", True),
                (savesurface.gui, "IsWindowEnabled", lambda w: w in (4, focus[0])),
                (savesurface.gui, "PostMessage", lambda *_: focus.__setitem__(0, options)),
                (savesurface.gui, "IsWindowVisible", lambda w: w == focus[0]),
                (savesurface.time, "sleep", None), (savesurface.seek, "center", (3, 4)),
                (ensemble, "target", lambda *_: focus[0]), (ensemble, "picture_bound", True),
                (ensemble, "frame_delta", False), (ensemble, "ocr", [(s, 0, 0) for s in self.labels]),
                (ensemble, "completed_save", True), (ensemble, "point", click)
            ]:
                fake(module, key, value)
            event = {}
            savesurface.export((path.name, proc, root), bridge, path, ["flip"], event, None, picker=picker)
            self.assertTrue(event["resumed_after_format"] and event["preview_restored"])
            self.assertEqual(path.read_bytes(), b"encoded")

    def test_late_picker_still_requires_unique_verified_owner(self):
        import ensemble

        path = self.root / "delivery" / self.target.name
        for directory in ("inputs", "delivery"):
            (self.root / directory).mkdir()
            (self.root / directory / path.name).write_bytes(b"original")
        proc = Mock(pid=30)
        proc.poll.return_value = None
        trigger = Mock()
        with (patch.object(savesurface.roam, "private_desktop"),
              patch.object(savesurface.roam, "handles", side_effect=[[]] * 65 + [[2]]),
              patch.object(savesurface.roam, "pid", return_value=99),
              patch.object(savesurface.roam, "render", return_value=None),
              patch.object(savesurface.relay, "active"),
              patch.object(savesurface.gui, "GetWindow", return_value=1),
              patch.object(savesurface.gui, "IsWindowEnabled", return_value=False),
              patch.object(savesurface.gui, "PostMessage") as send,
              patch.object(savesurface.time, "sleep"),
              patch.object(ensemble, "target", return_value=1),
              patch.object(ensemble, "picture_bound", return_value=True),
              self.assertRaisesRegex(ValueError, "Unbound image save dialog")):
            savesurface.export((path.name, proc, 1), None, path, ["mirror"], {"preview_verified": True}, trigger)
        trigger.assert_called_once_with()
        send.assert_not_called()

    def test_save_retry_requires_continuously_idle_unchanged_preview(self):
        import ensemble

        path = self.root / "delivery" / self.target.name
        for directory in ("inputs", "delivery"):
            (self.root / directory).mkdir()
            (self.root / directory / path.name).write_bytes(b"original")
        proc = Mock(pid=30)
        proc.poll.return_value = None
        for observed, same, count in (([1], True, 2), ([1], False, 1), ([1, 3], True, 1), ([], True, 1)):
            event = dict(method="toolbar", preview_verified=True)
            trigger = Mock()
            with (self.subTest(observed=observed, same=same),
                  patch.object(savesurface.roam, "private_desktop"),
                  patch.object(savesurface.roam, "handles", side_effect=[observed] + [[1]] * 119),
                  patch.object(savesurface.roam, "render"),
                  patch.object(savesurface.relay, "active"),
                  patch.object(savesurface.gui, "GetWindow", return_value=0),
                  patch.object(savesurface.gui, "IsWindowEnabled", return_value=True),
                  patch.object(savesurface.time, "sleep"),
                  patch.object(ensemble, "target", return_value=1),
                  patch.object(ensemble, "picture_bound", side_effect=[True, same, same]),
                  self.assertRaisesRegex(ValueError, "Missing image save dialog|Changed image preview")):
                savesurface.export((path.name, proc, 1), None, path, ["mirror"], event, trigger)
            self.assertEqual(trigger.call_count, count)
            self.assertEqual(bool(event.get("retried_save")), count == 2)

    def test_repaint_dispatches_pending_save_before_retry(self):
        import ensemble

        path = self.root / "delivery" / self.target.name
        for directory in ("inputs", "delivery"):
            (self.root / directory).mkdir()
            (self.root / directory / path.name).write_bytes(b"original")
        proc = Mock(pid=30)
        proc.poll.return_value = None
        event = dict(method="toolbar", preview_verified=True)
        trigger = Mock()
        focus = [1]

        def render(*_):
            if trigger.called:
                focus[0] = 2

        with (patch.object(savesurface.roam, "private_desktop"),
              patch.object(savesurface.roam, "handles", side_effect=lambda _: list(focus)),
              patch.object(savesurface.roam, "render", side_effect=render),
              patch.object(savesurface.roam, "pid", return_value=30),
              patch.object(savesurface.relay, "active"),
              patch.object(savesurface.gui, "GetWindow", return_value=1),
              patch.object(savesurface.gui, "GetClassName", return_value="#32770"),
              patch.object(savesurface.gui, "GetWindowText", return_value="Unrecognized"),
              patch.object(savesurface.gui, "IsWindowEnabled", side_effect=lambda w: w == focus[0]),
              patch.object(savesurface.time, "sleep"),
              patch.object(ensemble, "target", side_effect=lambda *_: focus[0]),
              patch.object(ensemble, "picture_bound", return_value=True),
              self.assertRaisesRegex(ValueError, "Unexpected image file picker")):
            savesurface.export((path.name, proc, 1), None, path, ["mirror"], event, trigger)
        trigger.assert_called_once_with()
        self.assertEqual(event["save_observations"], 1)
        self.assertIn("picker_wait_ms", event)
        self.assertNotIn("retried_save", event)

    def test_modified_copy_rejected_before_trigger(self):
        for directory, value in (("inputs", b"original"), ("delivery", b"changed")):
            (self.root / directory).mkdir()
            (self.root / directory / self.target.name).write_bytes(value)
        trigger = Mock()
        with patch.object(savesurface.roam, "private_desktop"), self.assertRaises(ValueError):
            savesurface.export((self.target.name, None, None), None, self.root / "delivery" / self.target.name,
                               ["mirror"], {}, trigger)
        trigger.assert_not_called()
