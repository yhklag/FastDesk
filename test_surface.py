"""Offline tests without launching programs, sending input, or using external models."""

from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw

import scene
import surface
import direct
import roam
import routebench


def windows():
    return {
        "A": dict(
            writable=False, points={"A0": {"rgb": [225, 48, 56]}, "A1": {"rgb": [10, 205, 143]}}, controls={}
        ),
        "B": dict(
            writable=True,
            points={"B0": {"rgb": [8, 199, 143]}, "B1": {"rgb": [223, 47, 55]}},
            controls={"Bb1": "line", "Bb2": "save"},
        ),
    }


class SurfaceTests(TestCase):
    def test_translated_and_scaled_markers(self):
        ref = Image.new("RGB", (240, 150), "#1f2645")
        pen = ImageDraw.Draw(ref)
        for n in range(10, 240, 7):
            pen.line([(0, n), (n, 0)], fill="#283344")
        for x, y, c in [(23, 60, "#e52255"), (110, 45, "#00bbff"), (200, 113, "#00cd62")]:
            pen.ellipse((x - 10, y - 10, x + 10, y + 10), fill=c)
        image = Image.new("RGB", (800, 440), "#202020")
        image.paste(ref.resize((480, 300)), (171, 81))
        m = scene.register(image, ref)
        self.assertAlmostEqual(m["scale"], 2, delta=0.02)
        self.assertEqual(len(m["points"]), 3)
        self.assertIsNone(scene.register(Image.new("RGB", (800, 440), "white"), ref))

    def test_natural_details_without_colored_markers(self):
        import numpy as np

        pattern = np.random.default_rng(3201).integers(0, 256, size=(320, 510), dtype=np.uint8)
        photo = Image.fromarray(pattern).convert("RGB")
        frame = Image.new("RGB", (900, 570), "black")
        frame.paste(photo, (100, 120))
        self.assertEqual(scene.register(frame, photo)["box"], [100, 120, 510, 320])
        guide = Image.new("RGB", (400, 180), "gray")
        guide.paste(photo.crop((310, 147, 499, 315)), (4, 6))
        guide.paste(photo.crop((10, 10, 180, 166)), (203, 6))
        hits = scene.regions(guide, photo)
        self.assertEqual(len(hits), 2)
        self.assertGreater(hits[0]["relative"][0], 0.6)
        self.assertLess(hits[1]["relative"][0], 0.4)
        self.assertEqual(scene.regions(Image.new("RGB", guide.size), photo), [])
        w = windows()
        w["A"]["points"] = {"A0": dict(feature="region", relative=[0.2, 0.75])}
        w["B"]["points"] = {}
        surface.ground_patches(w, {"B": dict(reg=dict(box=[12, 15, 200, 120]))})
        self.assertEqual(surface.correspond(w), {"A0": "B0"})
        self.assertEqual(w["B"]["points"]["B0"]["center"], [52, 105])

    def test_shape_requires_tool_bounds(self):
        frame = Image.new("RGB", (80, 80), "white")
        ImageDraw.Draw(frame).line((12, 12, 35, 35), fill="black", width=2)
        chip = dict(box=[107, 207, 38, 38], kind="CheckBox", enabled=True, name="...")
        self.assertFalse(scene.controls(frame, [], (100, 200)))
        self.assertIn("line", scene.controls(frame, [chip], (100, 200)))
        self.assertFalse(scene.controls(frame, [dict(chip, enabled=False)], (100, 200)))

    def test_ambiguous_matches_not_replayed(self):
        w = windows()
        self.assertEqual(surface.correspond(w), {"A0": "B1", "A1": "B0"})
        w["B"]["points"]["B2"] = w["B"]["points"]["B0"]
        self.assertEqual(surface.correspond(w), {"A0": "B1"})
        m = dict(goal="draw", actions=[["drag", "A0", "A1"]])
        self.assertEqual(surface.bind(m, w, "draw"), [])
        self.assertEqual(surface.learn(dict(passed=False)), {})

    def test_verified_actions_follow_new_color_order(self):
        w = windows()
        t = dict(
            views=w,
            goal="draw",
            icons={},
            passed=True,
            discovery=dict(choices={"img": ["x", "y"]}),
            software={"img": "y"},
            events=[dict(action=["click", "Bb1"], label="line"), dict(action=["drag", "B0", "B1"])],
        )
        m = surface.learn(t)
        self.assertEqual(m["discovery"]["choices"]["img"], ["y", "x"])
        self.assertEqual(surface.bind(m, w, "changed"), [])
        w["A"]["points"] = {"A0": w["A"]["points"]["A1"], "A1": w["A"]["points"]["A0"]}
        self.assertEqual(surface.bind(m, w, "draw"), [["click", "Bb1"], ["drag", "B1", "B0"]])

    def test_preview_reachability_from_live_controls(self):
        v = dict(
            points={"p": dict(center=[30, 36]), "q": dict(center=[30, 160])},
            controls={"a": "rotate cw", "b": "flip vertical"},
        )
        result = surface.previews(v, (0, 0, 300, 200))
        self.assertEqual(len(result), 8)
        self.assertTrue(
            any(r["layout"] == "竖版" and r["locations"] == {"p": "左上", "q": "右上"} for r in result)
        )
        v["controls"] = {"n": "save"}
        self.assertEqual(len(surface.previews(v, (0, 0, 300, 200))), 1)

    def test_layout_predicts_reference_positions_and_uses_live_ids(self):
        w = windows()
        w["B"]["points"]["B0"]["center"] = [30, 36]
        w["B"]["points"]["B1"]["center"] = [30, 160]
        w["B"]["controls"]["rotate"] = "rotate cw"
        targets = {tag: dict(reg=dict(box=(0, 0, 300, 200))) for tag in w}
        options, paths = surface.layouts(w, targets)
        selected = [k for k, v in options.items() if v["by_reference"] == {"A0": "左上", "A1": "右上"}]
        self.assertEqual(len(selected), 1)
        a = ["click", selected[0]]
        self.assertEqual(surface.validate([a], w, paths), [["click", "rotate"]])
        with self.assertRaises(ValueError):
            surface.validate([a, a], w, paths)
        with self.assertRaises(ValueError):
            surface.validate([a], w)

    def test_resolve_name_and_reject_invalid_batch_before_input(self):
        w = windows()
        self.assertEqual(surface.validate([["click", "Save"]], w), [["click", "Bb2"]])
        w["B"]["controls"]["Bb3"] = "save"
        with self.assertRaises(ValueError):
            surface.validate([["click", "Bb1"], ["click", "save"]], w)
        with self.assertRaises(ValueError):
            surface.validate([["drag", "B0", "A1"]], w)
        with self.assertRaises(ValueError):
            surface.validate([["drag", "B0", "B0", 0, 0, 77, 0]], w)
        w["A"]["controls"]["Ab1"] = "line"
        with self.assertRaises(ValueError):
            surface.validate([["click", "Ab1"]], w)

    def test_four_message_stroke_releases_button(self):
        with (
            patch.object(direct, "target", side_effect=lambda p, h, x: (h, x)),
            patch.object(direct.native, "send") as send,
        ):
            r = direct.stroke(None, 4, (0, 0, 400, 300), (14, 61), (310, 220))
            self.assertEqual(r["messages"], 4)
            self.assertEqual([c.args[1] for c in send.call_args_list], [512, 513, 512, 514])
            send.reset_mock()
            send.side_effect = [1, 1, RuntimeError("failed move"), 1]
            with self.assertRaises(RuntimeError):
                direct.stroke(None, 4, (0, 0, 400, 300), (14, 61), (310, 220))
            self.assertEqual(send.call_args.args[1], 514)

    def test_outside_stroke_denied(self):
        with patch.object(direct.native, "send") as send:
            with self.assertRaises(ValueError):
                direct.stroke(None, 1, (20, 20, 100, 100), (15, 30), (88, 88))
            send.assert_not_called()

    def test_retry_cached_missing_window_once_before_input(self):
        from unittest.mock import MagicMock

        with TemporaryDirectory() as d:
            folder = Path(d)
            work = folder / "files"
            work.mkdir()
            (folder / "verified.zip").touch()
            pool = {"candidate": dict(digest="verified")}
            with (
                patch.object(roam, "launch", side_effect=[MagicMock(), MagicMock()]) as start,
                patch.object(roam, "active", side_effect=RuntimeError("Missing private window")),
                patch.object(direct, "press") as press,
            ):
                trace = dict(attempts=[])
                with self.assertRaisesRegex(ValueError, "No usable window"):
                    surface.launch(folder, folder, work, trace, pool, {"x.png": ["candidate"]}, "x.png")
                self.assertEqual(start.call_count, 2)
                self.assertTrue(trace["attempts"][0]["retry"])
                self.assertNotIn("retry", trace["attempts"][1])
                press.assert_not_called()

    def test_unrelated_window_not_rendered(self):
        with (
            patch.object(roam, "private_desktop"),
            patch.object(roam, "pid", return_value=11),
            patch.object(roam.gui, "GetDC") as dc,
        ):
            with self.assertRaises(ValueError):
                roam.render(SimpleNamespace(pid=12, poll=lambda: None), 1)
            dc.assert_not_called()

    def test_grade_rejects_extra_mark(self):
        with TemporaryDirectory() as d:
            w = Path(d)
            original = Image.new("RGB", (170, 121), "gray")
            points = [(20, 20), (125, 78), (24, 104)]
            changed = original.copy()
            draw = ImageDraw.Draw(changed)
            draw.line(points, fill="black")
            changed.save(w / "terrain.png")
            self.assertTrue(routebench.audit(w, 0, (original, points))["image"])
            draw.point((100, 10), fill="black")
            changed.save(w / "terrain.png")
            self.assertFalse(routebench.audit(w, 0, (original, points))["image"])
