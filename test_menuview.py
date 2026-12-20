"""Regressions for live menu evidence, relative layouts and lossless sample carriers."""
from contextlib import ExitStack
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import ensemble
import librarybind
import menuview
import pcmroute
import proof
import skillstore


class MenuEvidenceTests(unittest.TestCase):
    def test_unique_enabled_label(self):
        row = dict(enabled=True, kind="MenuItem", name="&Open…\tCtrl+O")
        self.assertIs(menuview._choice([row], menuview.OPEN), row)
        for other in (dict(row, enabled=False), dict(row, name="Open recent"), dict(row, kind="Text")):
            self.assertIsNone(menuview._choice([other], menuview.OPEN))
        self.assertIsNone(menuview._choice([row, dict(row, name="Open")], menuview.OPEN))

    def test_project_does_not_imply_image(self):
        state = dict(items={"1": "MenuItem 图像 @120,24"})
        self.assertTrue(menuview.can_edit(state, ["flip"]))
        self.assertFalse(menuview.can_edit(state, ["unknown"]))
        self.assertFalse(menuview.can_edit(dict(state, project=True), ["flip"]))

    def test_transfer_needs_verified_save_and_buffer(self):
        attempt = {"name": "a.csv", "id": "first", "bound": True,
                   "import": {"method": "observed menu", "path_verified": True}}
        event = dict(method="document_buffer", written=True, source_verified=True)
        for verified, checked in ((False, True), (True, False), (True, True)):
            trace = dict(software={"a.csv": "first"}, attempts=[attempt], checks={"a.csv": dict(ok=checked)},
                         steps={"a.csv": [dict(event, buffer_verified=verified)]})
            memory = dict(skills=[], capabilities={})
            skillstore._record(memory, trace, {})
            hints = memory["capabilities"]["first"][""][".csv"].get("evidence", {})
            self.assertEqual("picker_buffer" in hints, verified and checked)
            if verified and checked:
                pool = {"other": dict(signals=["editor_menu"]), "new": dict(signals=["widget_menu"])}
                order, info = ensemble.responsive_order("b.tsv", list(pool), pool, [], memory)
                self.assertEqual(order, ["new", "other"])
                self.assertIn("picker_buffer", info["evidence"])
                self.assertTrue(info["transferred"])

    def test_package_screening_retains_menu_and_transform_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            binary = cache / "editor.zip"
            binary.touch()
            meta = dict(exe="app.exe", desc="Text editor. Image editor.", digest="x")
            with (patch.object(ensemble, "candidates", return_value={"candidate": meta}),
                  patch.object(ensemble, "package", return_value=binary),
                  patch.object(ensemble, "appropriate", return_value=True),
                  patch.object(ensemble, "screen_release", return_value=set()),
                  patch.object(ensemble, "buffer_signals", return_value={"widget_menu"}),
                  patch.object(ensemble, "resource_signals", return_value={"rotate_save"}),
                  patch.object(ensemble, "elect", return_value=dict(choices={"a.csv": ["candidate"], "b.png": []}))):
                pool, _, _ = ensemble.choose(cache, "", ["a.csv", "b.png"], [], {})
            self.assertEqual(set(pool["candidate"]["signals"]), {"widget_menu", "rotate_save"})

    def test_menu_save_retry_only_for_unchanged_output(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory).resolve()
            src = root / "inputs" / "demo.png"
            dst = root / "delivery" / src.name
            src.parent.mkdir()
            dst.parent.mkdir()
            src.write_bytes(b"source")
            for target, key, value in ((menuview.roam, "private_desktop", None), (menuview.relay, "active", None),
                                       (ensemble, "target", 9), (menuview.roam, "render", None),
                                       (menuview.gui, "GetWindowText", src.name), (ensemble, "guarded_input", None)):
                stack.enter_context(patch.object(target, key, return_value=value))
            def trigger(proc, window, bridge, group, leaves, event, **kwargs):
                event.setdefault("commands", []).append([group[0], leaves[0]])
                return True
            def check(*args):
                if dirty:
                    dst.write_bytes(b"wrong")
                return len(receipt["commands"]) == 2
            stack.enter_context(patch.object(menuview, "command", side_effect=trigger))
            stack.enter_context(patch.object(ensemble, "completed_save", side_effect=check))
            for dirty in (False, True):
                shutil.copyfile(src, dst)
                receipt = dict(actions=[])
                with patch.object(ensemble, "picture_bound", side_effect=[True, True, False, True, True]):
                    args = ((src.name, None, 9), None, dst, ["half"], receipt)
                    if dirty:
                        with self.assertRaisesRegex(ValueError, "mismatch"):
                            menuview.edit(*args)
                        self.assertNotIn("menu_save", receipt)
                    else:
                        menuview.edit(*args)
                        self.assertTrue(receipt["menu_save"])
                    self.assertEqual(receipt["observed"], ["half"])

    @patch("menuview.time.sleep")
    @patch("ensemble.target", return_value=4)
    @patch("ensemble.picture_bound", side_effect=[False, True])
    def test_slow_canvas_waits_without_gestures(self, bound, target, sleep):
        initial = (4, None, None, dict(items={}, key="empty"))
        def frame(key):
            return 4, None, None, dict(items={"1": "MenuItem Image @20,25"}, key=key)
        frames = iter([frame("menu"), frame("ready")])
        receipt = {}
        snap = menuview.observe_canvas(("x", None, 4), initial, None, ["half"], ["rotate_save"],
                                       lambda: next(frames), receipt)
        self.assertEqual(snap[3]["key"], "ready")
        self.assertEqual([s["source"] for s in receipt["canvas_observations"]], [False, False, True])
        target.return_value = 7
        with self.assertRaisesRegex(ValueError, "owner"):
            menuview.observe_canvas(("x", None, 4), initial, None, ["half"], ["rotate_save"], None, {})

    def test_relative_expression(self):
        columns = ["key", "gross", "fee"]
        self.assertEqual(proof.insertion_requirement("net 为 gross 减 fee，放在 key 后", columns), ("net", 1))
        self.assertEqual(proof.insertion_requirement("net=gross-fee，置于 fee 左侧", columns), ("net", 2))
        with self.assertRaises(ValueError):
            proof.insertion_requirement("net 为 gross 减 fee，放在 key 后", columns + ["fee"])

    def test_check_composited_orientation(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "subject.png"
            im = Image.new("RGBA", (140, 170))
            im.paste("navy", (20, 16, 112, 57))
            im.paste("gold", (60, 57, 112, 120))
            im.save(src)
            view = Image.new("RGB", (240, 240), "silver")
            view.paste(im, (12, 36), im)
            self.assertTrue(ensemble.picture_bound(src, view))
            self.assertFalse(ensemble.picture_bound(src, view, ["flip"]))

    @patch("roam.private_desktop")
    def test_empty_library_must_be_in_fresh_profile(self, guard):
        with tempfile.TemporaryDirectory(prefix="fd-verify-") as directory:
            home = Path(directory).resolve() / "local"
            (home / "Music").mkdir(parents=True)
            outside = home.parent / "external"
            outside.mkdir()
            with self.assertRaises(ValueError):
                librarybind.seed(home, outside, home.parent / "delivery" / "item.wav")
            with self.assertRaises(ValueError):
                librarybind.seed(outside, "Music", home.parent / "delivery" / "item.wav")
            self.assertEqual(list(outside.iterdir()), [])
            guard.assert_called()

    def test_mono_does_not_have_two_channels(self):
        with self.assertRaises(ValueError):
            pcmroute._plane_image(bytes(128), 2, "swap")

    @patch("roam.private_desktop")
    def test_carrier_swap_and_missing_transformation(self, guard):
        with tempfile.TemporaryDirectory(prefix="fd-verify-") as folder:
            root = Path(folder).resolve()
            src = root / "inputs" / "a.wav"
            dst = root / "delivery" / src.name
            src.parent.mkdir()
            dst.parent.mkdir()
            with wave.open(str(src), "wb") as f:
                f.setparams((2, 2, 44100, 0, "NONE", ""))
                f.writeframes(bytes(range(256)) * 16 + bytes(range(4)))
            shutil.copyfile(src, dst)
            png = pcmroute.stage_raster(dst, root / "stage", "swap")
            with self.assertRaises(ValueError):
                pcmroute.finish_raster(dst, png, dict(actions=["rotate"]), "swap")
            self.assertEqual(src.read_bytes(), dst.read_bytes())
            with Image.open(png) as im:
                rotated = im.transpose(Image.Transpose.ROTATE_180)
            rotated.save(png)
            pcmroute.finish_raster(dst, png, dict(actions=["rotate"]), "swap")
            guard.assert_called()
            with wave.open(str(dst), "rb") as f:
                raw = f.readframes(1025)
            self.assertEqual(raw, bytes(i ^ 2 for i in range(256)) * 16 + bytes([2, 3, 0, 1]))
