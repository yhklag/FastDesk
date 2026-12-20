"""Native canvas discovery, state transitions and fail-closed save checks."""
import shutil
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import canvascommand as canvas


def commands(undo=False):
    return [("File > Save", 33, True), ("Edit > Undo", 28, undo), ("Image > Rotate 90° left", 70, True)]


class CanvasCommandTests(unittest.TestCase):
    def test_discovery_does_not_guess_disabled_or_ambiguous_labels(self):
        entries = commands()
        self.assertEqual(canvas._commands(entries, "ccw")["ccw"][1], 70)
        self.assertIsNone(canvas._commands(entries, "cw"))
        self.assertIsNone(canvas._commands(entries + [("Transform > Rotate left", 73, False)], "ccw"))
        self.assertIsNone(canvas._commands(entries + [("File > Something else", 70, True)], "ccw"))
        self.assertIsNone(canvas._commands(entries[1:] + [("File > Save as", 32, True)], "ccw"))

    def test_unique_localized_rotation(self):
        entries = [("画像（I） > 90°右回転(W)", 77, True), ("編集(E) > 元に戻す(U)", 12, False),
                   ("ファイル(F) > 上書き保存(S)", 11, True)]
        self.assertEqual(canvas._commands(entries, "cw")["cw"], entries[0])
        self.assertIsNone(canvas._commands(entries, "ccw"))
        self.assertIsNone(canvas._commands(entries, "half"))

    def test_document_identity_includes_name_and_size(self):
        self.assertEqual(canvas._caption("clip.png *  (480 × 370)", "clip.png"), (True, (480, 370)))
        for value in ("other.png (480 x 370)", "clip.png (480 x 370) - project", "clip.png"):
            with self.assertRaises(ValueError):
                canvas._caption(value, "clip.png")

    def test_reject_foreign_path_and_competing_documents(self):
        with ExitStack() as stack:
            path = Path("delivery/clip.png").resolve()
            other = path.parent.parent / "previous" / path.name
            app = (path.name, unittest.mock.Mock(pid=5), 1)
            children = [(2, "MDIClient"), (3, "Document")]
            titles = {1: "Editor - " + str(other), 3: "clip.png (3 x 2)"}
            for owner, key, options in (
                    (canvas.relay, "active", {}), (canvas.roam, "pid", {"return_value": 5}),
                    (canvas.roam, "handles", {"return_value": [1]}),
                    (canvas.roam, "children", {"return_value": children}),
                    (canvas.gui, "IsWindowEnabled", {"return_value": True}),
                    (canvas.gui, "IsWindowVisible", {"return_value": True}),
                    (canvas.gui, "GetWindowText", {"side_effect": titles.get}),
                    (canvas.gui, "GetParent", {"side_effect": {2: 1, 3: 2, 4: 2}.get}),
                    (canvas.gui, "SendMessageTimeout", {"return_value": (1, 3)})):
                stack.enter_context(patch.object(owner, key, **options))
            with self.assertRaisesRegex(ValueError, "owner"):
                canvas._active(app, path)
            for title in ("Editor - clip.png", "Editor - " + str(path)):
                titles[1] = title
                self.assertEqual(canvas._active(app, path), (3, False, (3, 2)))
            children.append((4, "Document"))
            with self.assertRaisesRegex(ValueError, "MDI child"):
                canvas._active(app, path)

    def _exercise(self, *, undo=True, dimensions=(2, 3), drift=False, corrupt=False):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            source = Path(directory).resolve() / "inputs" / "clip.png"
            path = source.parent.parent / "delivery" / source.name
            path.parent.mkdir()
            source.parent.mkdir()
            image = Image.new("RGBA", (3, 2), (12, 24, 60, 120))
            image.putpixel((0, 1), (38, 29, 70, 255))
            image.save(source)
            shutil.copyfile(source, path)
            stage = []
            self.commands = stage
            event = {}

            def send(root, message, command, *args):
                stage.append(command)
                if command == 33:
                    image.transpose(Image.Transpose.ROTATE_270 if corrupt else Image.Transpose.ROTATE_90).save(path)

            def active(app, target):
                window = 2 if not drift or not stage else 4
                return window, len(stage) == 1, dimensions if stage else image.size

            def menu(*args):
                return commands(undo and bool(stage))

            for owner, key, options in ((canvas.roam, "private_desktop", {}),
                                        (canvas.gui, "GetMenu", {"return_value": 1}),
                                        (canvas.gui, "GetMenuItemCount", {"return_value": 0}),
                                        (canvas.gui, "SendMessageTimeout", {"side_effect": send}),
                                        (canvas.roam, "menus", {"side_effect": menu}),
                                        (canvas, "_active", {"side_effect": active}),
                                        (canvas.time, "sleep", {})):
                stack.enter_context(patch.object(owner, key, **options))
            canvas.edit((path.name, None, 1), None, path, ["ccw"], event)
            self.assertEqual(stage, [70, 33])
            self.assertEqual(event["stable_reads"], 2)
            self.assertTrue(event["pixels_verified"])

    def test_only_matching_lossless_output_commits(self):
        self._exercise()
        with self.assertRaisesRegex(ValueError, "pixel mismatch"):
            self._exercise(corrupt=True)

    def test_do_not_save_with_missing_or_stale_feedback(self):
        for changes in (dict(undo=False), dict(dimensions=(3, 2)), dict(drift=True)):
            with self.assertRaisesRegex(ValueError, "geometry"):
                self._exercise(**changes)
            self.assertEqual(self.commands, [70])
