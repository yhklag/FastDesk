"""Native document edits use only unambiguous live controls and a completed file."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import savesurface
import surfacechoice


class NativeCanvasTests(unittest.TestCase):
    save = "File > Save As"

    def test_direction_and_route_are_read_from_menu(self):
        labels = [self.save, "Edit > Rotate Right 90°", "Edit > Rotate Left 90°"]
        for goal, command in (("cw", labels[1]), ("ccw", labels[2])):
            self.assertEqual(surfacechoice._native_step(labels, [goal], []),
                             (command, [goal], True, self.save))
        labels = [self.save, "Image > Transform > Flip Vertical", "Edit > Flip Horizontal"]
        first = surfacechoice._native_step(labels, ["half"], [])
        self.assertEqual(first, (labels[1], ["flip"], False, self.save))
        self.assertEqual(surfacechoice._native_step(labels, ["half"], first[1]),
                         (labels[2], ["flip", "mirror"], True, self.save))

    def test_missing_or_ambiguous_controls_are_not_actions(self):
        command = "Edit > Flip Vertical"
        for labels in ([command], [command, self.save, self.save], [command, command, self.save],
                       [command, "File > Save"], [command, "File > Save Project As"],
                       ["Image > Layers > Flip Vertical", self.save], ["Edit > Flip Horizontal", self.save]):
            with self.subTest(labels=labels):
                self.assertIsNone(surfacechoice._native_step(labels, ["flip"], []))

    def test_no_command_without_live_canvas_and_name(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "input.png"
            path = Path(directory) / "copy.png"
            source.write_bytes(b"input")
            path.write_bytes(source.read_bytes())
            labels = [("Edit > Flip Vertical", 1, True), (self.save, 2, True)]
            with (patch.object(surfacechoice.relay, "menu_paths", return_value=labels),
                  patch.object(surfacechoice.relay, "active"),
                  patch("ensemble.present", return_value=[1]),
                  patch.object(surfacechoice.gui, "IsWindowEnabled", return_value=True),
                  patch.object(surfacechoice.gui, "GetWindowText", return_value="uncopy.png"),
                  patch.object(surfacechoice.relay, "dispatch") as send,
                  self.assertRaisesRegex(ValueError, "binding")):
                surfacechoice._native_edit(("copy.png", None, 1), None, source, path, ["flip"], {},
                                           surfacechoice.relay.digest(source))
            send.assert_not_called()

    def test_recheck_effect_and_menu_before_advancing(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "input.png"
            path = Path(directory) / "copy.png"
            source.write_bytes(b"input")
            path.write_bytes(source.read_bytes())
            labels = [("Edit > Flip Vertical", 1, True), (self.save, 2, True)]
            for fault in ("wrong effect", "stale menu", "new popup"):
                event = {"actions": []}
                with (self.subTest(fault=fault),
                      patch.object(surfacechoice.relay, "menu_paths", side_effect=[
                          labels, labels[:1] + [labels[0]] if fault == "stale menu" else labels]),
                      patch.object(surfacechoice.relay, "active"),
                      patch("ensemble.present", side_effect=[[1], [1, 2]] if fault == "new popup" else [[1]] * 8),
                      patch("ensemble.picture_bound", side_effect=[True] + [False] * 6),
                      patch.object(surfacechoice.roam, "render"),
                      patch.object(surfacechoice.gui, "IsWindowEnabled", return_value=True),
                      patch.object(surfacechoice.gui, "GetWindowText", return_value="copy.png"),
                      patch.object(surfacechoice.time, "sleep"),
                      patch.object(surfacechoice.relay, "dispatch") as send,
                      patch.object(savesurface, "export") as save):
                    with self.assertRaises(ValueError):
                        surfacechoice._native_edit(("copy.png", None, 1), None, source, path, ["flip"], event,
                                                   surfacechoice.relay.digest(source))
                    self.assertEqual(send.call_count, int(fault == "wrong effect"))
                    self.assertNotIn("preview_verified", event)
                    save.assert_not_called()

    def test_detect_encoder_still_writing_after_modal_closes(self):
        with tempfile.TemporaryDirectory() as directory:
            staged = Path(directory) / "copy.png"
            self.assertFalse(savesurface._writer_closed(staged))
            with staged.open("wb") as encoder:
                encoder.write(b"header")
                encoder.flush()
                self.assertFalse(savesurface._writer_closed(staged))
            self.assertTrue(savesurface._writer_closed(staged))
