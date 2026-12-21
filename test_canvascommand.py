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


class CanvasSamplingTests(unittest.TestCase):
    def test_require_one_unambiguous_color_and_position(self):
        full = dict(text="(13, 41) RGB(1, 2, 255) A=255 #0102FF")
        self.assertEqual(canvas._pixel([full]), (13, 41, (1, 2, 255, 255)))
        self.assertEqual(canvas._pixel([dict(name="(1, 2) #AABBCC")]), (1, 2, (170, 187, 204, 255)))
        for rows in ([full, full], [dict(text=full["text"].replace("0102", "AA02"))],
                     [dict(text="(4,5) RGB(400, 33, 0)")], [dict(text="(4,5) #112233 click")],
                     [dict(text="(4,5)"), dict(text="#101010")]):
            self.assertIsNone(canvas._pixel(rows))

    def setUp(self):
        self.image = Image.new("RGBA", (60, 40))
        self.locations = [(12, 8), (42, 8), (12, 28), (42, 28)]
        self.points = [(12, 10), (27, 10), (12, 20), (27, 20)]
        for i, (x, y) in enumerate(self.locations):
            self.image.putpixel((x, y), (20 + i, 40, 90, 255))
            self.image.putpixel((59-x, y), (60 + i, 20, 60, 255))
        self.live = [(x, y, self.image.getpixel((x, y))) for x, y in self.locations]

    def test_recognize_pan_and_zoom_without_assuming_client_origin(self):
        self.assertEqual(canvas._sampled_state(self.image, "mirror", self.points, self.live), "source")
        result = self.image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        live = [(x, y, result.getpixel((x, y))) for x, y in self.locations]
        self.assertEqual(canvas._sampled_state(self.image, "mirror", self.points, live), "target")
        live[-1] = self.live[-1]
        self.assertEqual(canvas._sampled_state(self.image, "mirror", self.points, live), "conflict")

    def test_stale_skewed_and_ambiguous_reports_are_unknown(self):
        for live in ([self.live[0]] * 4, self.live[::-1], self.live[:3],
                     self.live[:3] + [(43, 28, self.live[-1][2])],
                     [(x, y, self.live[0][2]) for x, y in self.locations]):
            self.assertIsNone(canvas._sampled_state(self.image, "mirror", self.points, live))
        self.assertIsNone(canvas._sampled_state(self.image, "mirror", self.points,
                                                [(x * 20, y, c) for x, y, c in self.live]))

    def test_survey_spreads_over_unseen_content_without_reusing_coordinates(self):
        frame = Image.new("RGBA", (180, 120))
        frame.putdata([(x, y, 80, 255) for y in range(frame.height) for x in range(frame.width)])
        seen = [(x, y, frame.getpixel((x, y))) for x, y in ((55, 45), (120, 45), (55, 85), (120, 85))]
        axes = ((1, 0), (1, 0))
        rounds = [canvas._frontier(frame, "mirror", axes, frame.size, seen, i) for i in range(3)]
        self.assertTrue(all(len(points) == 6 for points in rounds))
        self.assertEqual(len(set(sum(rounds, []))), 18)
        self.assertFalse(set(sum(rounds, [])).intersection((x, y) for x, y, _ in seen))
        self.assertTrue(any(x < 55 or x > 120 for x, y in rounds[0]))
        self.assertEqual(rounds[1], canvas._frontier(frame, "mirror", axes, frame.size, seen, 1))

    def test_survey_uses_visible_bounds_and_skips_indistinguishable_pixels(self):
        frame = Image.new("RGBA", (180, 120), "white")
        axes = ((1.25, -15), (1.25, 28))
        self.assertEqual(canvas._frontier(frame, "half", axes, (98, 64), self.live, 0), [])
        frame.paste("blue", (86, 0, 180, 120))
        for op in ("cw", "half", "ccw"):
            pts = canvas._frontier(frame, op, axes, (98, 64), self.live, 0)
            self.assertTrue(pts)
            w, h = frame.transpose(canvas.proof.TRANSFORMS[op]).size
            for x, y in pts:
                self.assertTrue(0 <= x < 98 and 0 <= y < 64)
                self.assertTrue(0 <= 1.25*x-15 < w and 0 <= 1.25*y+28 < h)

    def test_disagreement_cannot_be_cleared_with_different_samples(self):
        def observe(*args, **kw):
            modified, visual = args[-2:]
            if not modified:
                return "source"
            first = "disputed_samples" not in visual
            visual["post_samples"] = dict(readings=self.live, features=[], survey=[(3 if first else 4, 6, (1, 2, 3, 255))])
            return "conflict" if first else "target"

        case = CanvasCommandTests()
        with patch.object(canvas, "_probe_pixels", side_effect=observe), self.assertRaisesRegex(ValueError, "sample"):
            case._exercise(frames=["blank"] * 4)
        self.assertEqual(case.commands, [70])

    def test_survey_retries_only_an_absent_read_with_a_finite_budget(self):
        hit = (9, 12, (66, 14, 31, 255))
        for learned, readings, expected in (
                (False, [None, hit], hit), (False, [None, None, hit], None),
                (True, [None, None, hit], hit), (True, [None] * 4, None), (True, [hit, None], hit)):
            with patch.object(canvas.time, "sleep"), patch.object(canvas, "_pixel", side_effect=readings) as pixels:
                v = {"prior_gap": learned}
                self.assertEqual(canvas._survey_read(lambda x, y: canvas._pixel([]), (9, 12), v), expected)
                self.assertEqual(pixels.call_count, 1 if readings[0] else (3 if learned else 2))

    def test_recheck_saved_view_matches_every_previous_site_and_color(self):
        points = [(10, 2), (11, 4), (14, 12)]
        values = [(i, 6, (21, 30, i, 255)) for i in range(3)]
        frame = dict(points=points[:1], probes=points[1:2], visits=points[2:],
                     readings=values[:1], features=values[1:2], survey=values[2:])
        for last, state in ((values[2], "target"), (None, "missing"), ((4, 6, values[2][2]), "conflict"),
                            ((2, 6, (11, 40, 30, 255)), "conflict")):
            actual = dict(zip(points, values[:2]+[last]))
            record = {}
            self.assertEqual(canvas._saved_points(lambda x, y: actual[x, y], frame, record), state)
            self.assertEqual(len(record["readings"]), 3)

    def test_after_save_rechecks_do_not_issue_a_second_save(self):
        for replies, accepted in ((["missing", "target"], True), (["missing"] * 2, False),
                                  (["conflict", "target", "target"], True),
                                  (["conflict", "target", "missing"], False), (["conflict"] * 2, False)):
            with self.subTest(replies=replies):
                case = CanvasCommandTests()
                pending = iter(replies)

                def observe(*args, saved=False, **kwargs):
                    if saved:
                        return next(pending)
                    if args[-2]:
                        args[-1]["post_samples"] = {"state": "target"}
                        return "target"
                    return "source"

                with patch.object(canvas, "_probe_pixels", side_effect=observe):
                    if accepted:
                        case._exercise(frames=["blank"] * 6)
                        self.assertTrue(case.event["visual"]["saved_verified"])
                    else:
                        with self.assertRaisesRegex(ValueError, "canvas"):
                            case._exercise(frames=["blank"] * 6)
                        self.assertNotIn("written", case.event)
                self.assertTrue(case.event["save_dispatched"])
                self.assertTrue(case.event["disk_match"])
                self.assertEqual(case.commands, [70, 33])

    def test_motion_matches_independent_image_coordinates(self):
        image = Image.new("RGBA", (15, 11))
        for x, y in ((1, 3), (14, 9), (7, 0)):
            image.putpixel((x, y), (x, y, 71, 255))
            for op, method in canvas.proof.TRANSFORMS.items():
                moved = canvas._moved(x, y, image.size, op)
                self.assertEqual(image.transpose(method).getpixel(moved), image.getpixel((x, y)))

    def test_supporting_points_resolve_ambiguous_grid(self):
        image = Image.new("RGBA", self.image.size, "white")
        blank = [(x, y, image.getpixel((x, y))) for x, y in self.locations]
        self.assertFalse(canvas._features(image, "mirror", blank))
        for x in range(18, 28):
            for y in range(11, 23):
                image.putpixel((x, y), (x, y, 100, 255))
        points = canvas._features(image, "mirror", blank)
        self.assertEqual(len(set(points)), 3)
        self.assertFalse(set(points).intersection(self.locations))
        extra = [(x, y, image.getpixel((x, y))) for x, y in points]
        self.assertIsNone(canvas._sampled_state(image, "mirror", self.points, blank))
        self.assertEqual(canvas._sampled_state(image, "mirror", self.points, blank, extra), "source")
        extra[1] = (*points[1], (0, 0, 10, 255))
        self.assertEqual(canvas._sampled_state(image, "mirror", self.points, blank, extra), "conflict")

    def test_reject_skewed_mouse_coordinates_and_unknown_scale(self):
        for points in (self.points[:3], self.points[::-1], self.points[:3]+[(27, 21)],
                       [self.points[0]] * 4):
            self.assertIsNone(canvas._mapping(points, self.live))
        self.assertEqual(canvas._mapping(self.points, self.live), ((2, -12), (2, -12)))

    def test_only_verified_same_pixels_in_an_unscaled_view_can_replace_caption_inference(self):
        for exact, calls in ((True, 0), (False, 1)):
            def observe(app, bridge, path, child, source, op, modified, visual):
                if modified:
                    visual["motion_verified"] = exact
                return "target" if modified else "source"

            with patch.object(canvas, "_probe_pixels", side_effect=observe):
                case = CanvasCommandTests()
                case._exercise(frames=["blank"] * 4, prediction="marked")
                visual = case.event["visual"]
                self.assertEqual(int("model" in visual), calls)
                self.assertNotIn("preview_verified", case.event)
                self.assertNotIn("learned", visual)
                with self.assertRaisesRegex(ValueError, "pixel mismatch"):
                    case._exercise(frames=["blank"] * 4, prediction="marked", corrupt=True)
                self.assertNotIn("written", case.event)

    def test_transient_sample_conflict_requires_two_fresh_observations(self):
        with patch.object(canvas, "_probe_pixels", side_effect=["source", "conflict", "target", "target"]) as sample:
            case = CanvasCommandTests()
            case._exercise(frames=["blank"] * 4)
            self.assertEqual(case.commands, [70, 33])
            self.assertTrue(case.event["visual"]["sample_recovered"])
            self.assertTrue(sample.call_args.kwargs["alternate"])
            self.assertNotIn("preview_verified", case.event)

    def test_cannot_commit_after_sample_contradiction_or_loss(self):
        for replies in (["target"], ["conflict"], ["source", "source"], ["source", None],
                        ["source", "conflict", "conflict"], ["source", "conflict", "target", "source"]):
            with self.subTest(replies=replies), patch.object(canvas, "_probe_pixels", side_effect=replies):
                case = CanvasCommandTests()
                with self.assertRaisesRegex(ValueError, "sample"):
                    case._exercise(frames=["blank"] * 4)
                self.assertNotIn(33, case.commands)
                self.assertNotIn("written", case.event)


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

    def _exercise(self, *, undo=True, dimensions=(2, 3), drift=False, corrupt=False,
                  frames=None, prediction=None, square=False):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            source = Path(directory).resolve() / "inputs" / "clip.png"
            path = source.parent.parent / "delivery" / source.name
            path.parent.mkdir()
            source.parent.mkdir()
            if square:
                dimensions = (3, 3)
            image = Image.new("RGBA", (3, 3) if square else (3, 2), (12, 24, 60, 120))
            image.putpixel((0, 1), (38, 29, 70, 255))
            image.save(source)
            shutil.copyfile(source, path)
            stage = []
            self.commands = stage
            self.event = event = {}
            statuses = iter(frames or ["blank"] * 3)

            def view(*args):
                band = Image.new("RGB", (240, 25), (125, 135, 155))
                band.putpixel((12, 8), (255, 255, 255))
                shift = 6 if stage == [70] else 0
                if shift:
                    band.putpixel((41, 7), (0, 0, 0))
                for i in range(20):
                    band.putpixel((44 + shift + i, 8), (i * 9, 0, 0))
                return next(statuses), band

            stack.enter_context(patch.object(canvas, "_view", side_effect=view, create=True))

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
            extra = {"read_caption": lambda im: prediction} if prediction else {}
            canvas.edit((path.name, None, 1), None, path, ["ccw"], event, **extra)
            self.assertEqual(stage, [70, 33])
            self.assertEqual(event["stable_reads"], 2)
            self.assertTrue(event["pixels_verified"])

    def test_stale_frame_resampled_then_confirmed_without_model(self):
        self._exercise(frames=["source", "source", "target", "target"])
        self.assertTrue(self.event["preview_verified"])
        self.assertEqual(self.event["visual"]["resampled"], 1)
        self.assertTrue(self.event["visual"]["cycle"])

    def test_wrong_before_or_after_does_not_save(self):
        for frames, sent in ((["target"], []), (["source"] * 4, [70])):
            with self.subTest(frames=frames), self.assertRaisesRegex(ValueError, "canvas"):
                self._exercise(frames=frames)
            self.assertEqual(self.commands, sent)
            self.assertNotIn("observed", self.event)

    def test_caption_is_independent_of_canvas_content(self):
        for prediction in ("marked", "clean", "unknown"):
            with self.subTest(prediction=prediction):
                self._exercise(frames=["blank"] * 5, prediction=prediction)
                self.assertEqual(self.event["visual"]["model"], prediction)
                self.assertNotIn("preview_verified", self.event)
                self.assertEqual(self.event["visual"]["cycle"], prediction == "marked")
                self.assertTrue(self.event["pixels_verified"])

    def test_blank_or_ambiguous_frame_does_not_claim_preview(self):
        for status in ("ambiguous", "blank", "unknown"):
            self._exercise(frames=[status] * 3)
            self.assertNotIn("preview_verified", self.event)

    def test_caption_never_certifies_bad_file(self):
        with self.assertRaisesRegex(ValueError, "pixel mismatch"):
            self._exercise(frames=["blank"] * 3, prediction="marked", corrupt=True)
        self.assertNotIn("observed", self.event)
        self.assertFalse(self.event.get("save_verified"))

    def test_saved_canvas_cannot_revert_to_source(self):
        with self.assertRaisesRegex(ValueError, "canvas"):
            self._exercise(frames=["source", "target", "source"])
        self.assertNotIn("observed", self.event)

    def test_marker_needs_same_trailing_pixels_after_save(self):
        first = Image.new("RGB", (200, 20))
        second = first.copy()
        for i in range(30):
            first.putpixel((70 + i, 12), (i * 7, 99, 123))
            second.putpixel((65 + i, 12), (i * 7, 99, 123))
        first.putpixel((62, 5), (225, 12, 22))
        self.assertTrue(canvas._marker_removed(first, second))
        self.assertFalse(canvas._marker_removed(second, first))
        self.assertFalse(canvas._marker_removed(first, first))
        self.assertFalse(canvas._marker_removed(first, None))
        second.putpixel((84, 12), (0, 0, 0))
        self.assertFalse(canvas._marker_removed(first, second))

    def test_view_ignores_moving_or_unowned_documents(self):
        image = Image.new("RGB", (640, 480))
        with (patch.object(canvas.gui, "GetWindowRect", return_value=(1, 1, 420, 320)),
              patch.object(canvas.gui, "ScreenToClient", side_effect=lambda w, pt: pt),
              patch.object(canvas.gui, "ClientToScreen", return_value=(8, 26)),
              patch.object(canvas.gui, "GetClientRect", return_value=(0, 0, 400, 260)) as bounds,
              patch.object(canvas.roam, "render", return_value=image),
              patch.object(canvas.roam, "pid", return_value=27) as owner):
            args = (("view.png", unittest.mock.Mock(pid=27), 1), 2, Path("view.png"), ["half"])
            self.assertEqual(canvas._view(*args), ("blank", None))
            owner.return_value = 12
            self.assertEqual(canvas._view(*args), ("unknown", None))
            owner.return_value = 27
            bounds.side_effect = [(0, 0, 400, 260), (0, 0, 400, 258)]
            self.assertEqual(canvas._view(*args), ("unknown", None))

    def test_large_uniform_center_does_not_hide_edge_content(self):
        import ensemble

        frame = Image.new("RGB", (240, 240))
        frame.putpixel((12, 42), (255, 200, 120))
        with (patch.object(canvas.gui, "GetWindowRect", return_value=(0, 0, 240, 240)),
              patch.object(canvas.gui, "ScreenToClient", side_effect=lambda w, pt: pt),
              patch.object(canvas.gui, "ClientToScreen", return_value=(0, 20)),
              patch.object(canvas.gui, "GetClientRect", return_value=(0, 0, 240, 220)),
              patch.object(canvas.roam, "render", return_value=frame),
              patch.object(canvas.roam, "pid", return_value=27),
              patch.object(ensemble, "canvas_probe", return_value={"visible": "source"}) as probe):
            app = ("a.png", unittest.mock.Mock(pid=27), 1)
            self.assertEqual(canvas._view(app, 2, Path("a.png"), ["cw"])[0], "source")
            probe.assert_called_once()

    def test_lost_visible_document_cannot_continue(self):
        with self.assertRaisesRegex(ValueError, "Stale canvas"):
            self._exercise(frames=["source", "unknown", "blank", "unknown"])
        self.assertEqual(self.commands, [70])

    def test_unchanged_dimensions_and_visual_insertion_avoid_inference(self):
        self._exercise(frames=["blank"] * 3, prediction="marked", square=True)
        visual = self.event["visual"]
        self.assertTrue(visual["marker_inserted"] and visual["marker_removed"])
        self.assertTrue(visual["cycle"])
        self.assertNotIn("model", visual)
        self.assertNotIn("preview_verified", self.event)

    def test_no_fast_path_on_changed_dimensions(self):
        self._exercise(frames=["blank"] * 3, prediction="marked")
        self.assertEqual(self.event["visual"]["model"], "marked")
        self.assertNotIn("marker_inserted", self.event["visual"])

    def test_only_matching_lossless_output_commits(self):
        self._exercise()
        with self.assertRaisesRegex(ValueError, "pixel mismatch"):
            self._exercise(corrupt=True)

    def test_do_not_save_with_missing_or_stale_feedback(self):
        for changes in (dict(undo=False), dict(dimensions=(3, 2)), dict(drift=True)):
            with self.assertRaisesRegex(ValueError, "geometry"):
                self._exercise(**changes)
            self.assertEqual(self.commands, [70])
