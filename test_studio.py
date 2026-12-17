"""Offline checks. No model requests, desktop input or package downloads."""

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

import canvasbench
import studio
import discovery


class StudioTests(unittest.TestCase):
    def test_visual_rotation_and_flat_ambiguity(self):
        a = np.random.default_rng(17).integers(8, 220, size=(168, 234, 3), dtype=np.uint8)
        a[15:68, 44:132] //= 3

        def view(arr):
            im = Image.new("RGB", (400, 330), "#606060")
            im.paste(Image.fromarray(arr), (94, 50))
            return studio.viewport(im)

        first = view(a)
        self.assertEqual(first[0]["aspect"], "横")
        for b, expected in [
            (np.rot90(a), "counterclockwise"),
            (np.fliplr(a), "horizontal"),
            (np.flipud(a), "vertical"),
        ]:
            self.assertEqual(studio.change(first, view(b))["transform"], expected)
        flat = studio.viewport(Image.new("RGB", (320, 200)))
        self.assertEqual(studio.change(flat, flat)["transform"], "uncertain")

    def test_only_exact_overwrite(self):
        dest = Path(r"C:\test\poster.bmp")

        def accept(message):
            return studio.overwrite([dict(kind="Text", name=message)], dest)

        self.assertTrue(accept("Overwrite this file?\r\n" + str(dest)))
        self.assertFalse(accept("Overwrite this file?\r\n" + str(dest) + ".bak"))
        self.assertFalse(accept("Overwrite this file?\r\n" + str(dest.parent / "other.bmp")))
        self.assertFalse(accept("Delete this file?\r\n" + str(dest)))

    def test_tree_selection_does_not_complete_an_effect(self):
        controls = {"a": ("Tree > Sample", "row"), "b": ("File > Save", "row"), "c": ("Edit > Apply", "row")}
        idea = {"effects": {"one": ["change"]}}
        partial = dict(actions=[["a", 0]], save="b")
        corrected = dict(actions=[["a", 0], ["c", 0]], save="b")
        log = {"events": []}
        with patch.object(discovery, "decide", side_effect=[partial, corrected]):
            moves, _ = studio.bind("one", controls, idea, {}, log, None)
        self.assertEqual(len(moves), 2)
        self.assertEqual(log["events"][0]["kind"], "replan")

    def test_unverified_and_ambiguous_experience(self):
        self.assertFalse(studio.learn(dict(passed=False)))
        for change, neutral, count in [
            ("changed content", False, 0),
            ("same", False, 0),
            ("same", True, 1),
            ("vertical", False, 1),
        ]:
            obs = dict(transform=change, neutral=neutral)
            ref = dict(source="old", label="previous", outcome=obs)
            step = dict(reference=ref, changed=True, name="file", observation=obs, label="new")
            t = dict(timeline=[], steps=[step], passed=True, software={"file": "other"})
            self.assertEqual(len(canvasbench.stats(t)["verified"]), count)
            t["passed"] = False
            self.assertFalse(canvasbench.stats(t)["verified"])

    def test_inference_overlap(self):
        t = dict(
            steps=[],
            timeline=[
                dict(stage="reason", start=0, end=8, name="both"),
                dict(stage="explore", start=3, end=10, name="A"),
                dict(stage="model", start=20, end=30, name="A"),
                dict(stage="input", start=25, end=35, name="B"),
            ],
        )
        self.assertEqual(canvasbench.stats(t), dict(overlap_ms=10, cross_ms=5, verified=[]))

    def test_revalidate_cached_binary(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            raw = root / "sample.zip"
            with zipfile.ZipFile(raw, "w") as z:
                z.writestr("editor.exe", b"example")
            digest = hashlib.sha256(raw.read_bytes()).hexdigest()
            raw.rename(root / (digest + ".zip"))
            info = dict(digest=digest, exe="editor.exe", assets=True, prepared=True)
            app = discovery.materialize(root, info, root / "worker")
            self.assertEqual(discovery.materialize(root, info, root / "other"), app)
            app.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                discovery.materialize(root, info, root / "new")

    def test_grader_rejects_extra_frame_or_wrong_duration(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "src"
            out = Path(d) / "out"
            src.mkdir()
            out.mkdir()
            images = [
                Image.fromarray(np.arange(60, dtype=np.uint8).reshape(6, 10) + i * 13) for i in range(3)
            ]

            def save(folder, seq, delays):
                seq[0].save(
                    folder / "motion.gif", save_all=True, append_images=seq[1:], duration=delays, disposal=2
                )

            save(src, images, [100, 200, 300])
            images[0].save(src / "poster.bmp")
            images[0].transpose(Image.Transpose.ROTATE_270).save(out / "poster.bmp")
            rest = [a.transpose(Image.Transpose.FLIP_LEFT_RIGHT) for a in images[1:]]
            for seq, delays, ok in [
                (rest, [200, 300], True),
                (rest, [200, 310], False),
                (images, [100, 200, 300], False),
            ]:
                save(out, seq, delays)
                checks = canvasbench.grade(src, out, 1)
                self.assertTrue(checks["poster.bmp"]["ok"])
                self.assertEqual(checks["motion.gif"]["ok"], ok)

    def test_ocr_menu_carries_window_origin(self):
        import vision

        line = dict(text="Image", score=0.98, box=[[2, 2], [70, 2], [70, 20], [2, 20]])
        with (
            patch.object(vision, "recognize", return_value={"lines": [line]}),
            patch.object(studio.roam, "render", return_value=Image.new("RGB", (320, 180))),
            patch.object(studio.gui, "ClientToScreen", side_effect=lambda h, xy: (xy[0] + 70, xy[1] + 50)),
            patch.object(studio, "show", return_value=5),
            patch.object(studio, "child_rows", return_value=[{"name": "Flip"}]),
            patch.object(studio, "close_popup"),
        ):
            rows = studio.regain(("file", None, 3), "Image > Flip", None, {"events": []})
        self.assertEqual(rows[0][2]["kind"], "OCR")
        self.assertEqual(rows[0][2]["origin"], (70, 50))

    def test_commit_is_not_an_edit(self):
        response = {
            "effects": {"a": ["翻转", "覆盖更新并保留GIF格式"], "b": ["裁剪", "覆盖更新并保留BMP格式"]}
        }
        with patch.object(discovery, "decide", return_value=response):
            result = studio.resolve("edit both", {"a": {}, "b": {}}, {"events": []})
        self.assertEqual(result["effects"], {"a": ["翻转"], "b": ["裁剪"]})
