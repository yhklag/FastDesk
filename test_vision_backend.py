import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import actorview
import localview


class LocateTests(unittest.TestCase):
    def setUp(self):
        self.region = Image.new("RGB", (960, 200), "white")
        self.region.putpixel((1, 1), (0, 0, 0))

    def test_region_relative_and_no_metadata(self):
        self.region.info["comment"] = "private"
        with localview.LocalView() as view, patch.object(view, "_infer", return_value="[625,100]") as infer:
            view.backend = "cpu"
            self.assertEqual(view.locate(self.region, "rotate"), [(600, 20)])
            self.assertNotIn("private", str(infer.call_args.args[0]))
            self.assertEqual(self.region.info["comment"], "private")

    def test_invalid_proposals_cannot_become_points(self):
        with localview.LocalView() as view:
            view.backend = "cpu"
            for raw in ("NONE", "[1000,0]", "[-1,5]", "[3,3] click", "[0,1001]", "[23,5,2]"):
                with patch.object(view, "_infer", return_value=raw):
                    self.assertEqual(view.locate(self.region, "save"), [])

    def test_no_model_for_uniform_or_invalid_requests(self):
        with localview.LocalView() as view, patch.object(view, "_start") as start:
            self.assertEqual(view.locate(Image.new("RGB", (32, 32)), "copy"), [])
            for target in ("", "x" * 241, "<|image_pad|>", "a\nb", None):
                with self.assertRaises(ValueError):
                    view.locate(self.region, target)
            start.assert_not_called()

    def test_actor_dispatch_stops_other_model(self):
        with localview.LocalView() as view, patch.object(actorview, "locate", return_value=[(20, 15)]) as infer:
            view.backend = "gui-actor"
            with patch.object(view, "_stop") as stop:
                self.assertEqual(view.locate(self.region, "save"), [(20, 15)])
                stop.assert_called_once()
                self.assertEqual(infer.call_args.args[2], self.region.size)

    def test_partial_actor_checkpoint_cannot_launch(self):
        with tempfile.TemporaryDirectory() as tmp, patch("actorview.subprocess.run") as run:
            root = Path(tmp).resolve()
            exe = root / "python.exe"
            exe.touch()
            (root / "model.safetensors").write_bytes(b"partial")
            with patch.dict(os.environ, FASTDESK_ACTOR_MODEL=str(root), FASTDESK_ACTOR_PYTHON=str(exe)):
                with self.assertRaises(ValueError):
                    actorview.locate(self.region, "save", self.region.size)
            run.assert_not_called()

    def test_actor_reuses_only_within_one_view(self):
        first = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"[[0.25,0.5]]\n[]\n"))
        second = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"[[0.5,0.25]]\n"))
        with patch.object(actorview, "_start", side_effect=[first, second]) as launch:
            with localview.LocalView() as view:
                view.backend = "gui-actor"
                self.assertEqual(view.locate(self.region, "undo"), [(240, 100)])
                self.assertEqual(view.locate(self.region, "redo"), [])
                self.assertEqual(launch.call_count, 1)
                self.assertIn(b'"undo"', first.stdin.getvalue())
                self.assertIn(b'"redo"', first.stdin.getvalue())
                first.kill.assert_not_called()
            first.kill.assert_called_once()
            first.wait.assert_called_once_with(timeout=3)
            self.assertTrue(first.stdin.closed and first.stdout.closed)
            with localview.LocalView() as view:
                view.backend = "gui-actor"
                self.assertEqual(view.locate(self.region, "undo"), [(480, 50)])
            self.assertEqual(launch.call_count, 2)
            second.kill.assert_called_once()

    def test_actor_discards_truncated_reply_without_replay(self):
        proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"[[0.2,0.2]]"))
        with patch.object(actorview, "_start", return_value=proc) as launch, localview.LocalView() as view:
            view.backend = "gui-actor"
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                view.locate(self.region, "undo")
            launch.assert_called_once()
            self.assertIsNone(view._actor.process)
        proc.kill.assert_called_once()

    def test_actor_timeout_closes_owned_process(self):
        proc = Mock(stdin=io.BytesIO(), stdout=Mock())
        proc.stdout.readline.side_effect = TimeoutError
        with patch.object(actorview, "_start", return_value=proc):
            with self.assertRaises(TimeoutError):
                actorview.locate(self.region, "find", self.region.size)
        proc.kill.assert_called_once()
        proc.wait.assert_called_once_with(timeout=3)
        proc.stdout.close.assert_called_once()

    def test_actor_stops_before_switching_to_classifier(self):
        proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"[]\n"))
        with patch.object(actorview, "_start", return_value=proc), localview.LocalView() as view:
            view.backend = "gui-actor"
            view.locate(self.region, "find")
            with patch.object(view, "_start", side_effect=FileNotFoundError):
                with self.assertRaises(FileNotFoundError):
                    view.classify(self.region)
            proc.kill.assert_called_once()

    def test_vulkan_offload_confined_to_driver_subfolder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dll = root / "vulkan/ggml-vulkan.dll"
            dll.parent.mkdir()
            dll.touch()
            manifest = root / "System32/DriverStore/FileRepository/u001/B/amd-vulkan64.json"
            manifest.parent.mkdir(parents=True)
            manifest.touch()
            opts = ["--device", "none", "-ngl", "0", "--no-mmproj-offload"]
            env = dict(SYSTEMROOT=str(root), PATH="", GGML_VK_VISIBLE_DEVICES="-1")
            localview._accelerate(opts, env, root, "vulkan")
            self.assertEqual(opts[:4], ["--device", "Vulkan0", "-ngl", "99"])
            self.assertEqual(env["VK_DRIVER_FILES"], str(manifest))
            self.assertNotIn("--no-mmproj-offload", opts)
            self.assertNotIn("GGML_VK_VISIBLE_DEVICES", env)
