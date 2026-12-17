"""Intrinsic grounding checks and black-box delivery gates."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import ensemble
import stagebench


class EvidenceTests(unittest.TestCase):
    def test_bands_and_local_change(self):
        im = Image.new("RGB", (420, 220), (83, 88, 91))
        edit = im.copy()
        edit.paste((120, 100, 120), (180, 68, 232, 130))
        rows = [(12, 60, 58, 16, "X"), (12, 140, 58, 16, "Y")]
        self.assertFalse(ensemble.segments(im, rows))
        self.assertEqual(ensemble.segments(edit, rows), [("X", 180, 68, 231, 136)])
        self.assertEqual(ensemble.frame_delta(im, edit)["rect"], [180, 68, 231, 129])
        self.assertEqual(ensemble.frame_delta(im, im), {})

    def test_unverified_outputs_are_not_lessons(self):
        trace = dict(checks={"x": {"ok": False}}, errors={}, steps={"x": [{"written": True}]})
        with patch.object(ensemble.discovery, "decide") as model:
            self.assertEqual(ensemble.learn(trace), {})
            trace["checks"]["x"]["ok"] = True
            trace["errors"]["x"] = "uncertain"
            self.assertEqual(ensemble.learn(trace), {})
            trace["errors"].clear()
            trace["steps"]["x"] = [{}]
            self.assertEqual(ensemble.learn(trace), {})
            model.assert_not_called()

    def test_relocate_unique_label_only(self):
        hints = [["editor", "Foo"], ["popup", "Bar"]]
        state = dict(view="popup", items={"994": "ocr Bar @33,8"})
        history = [dict(actions=["Foo"], before="a", after="b")]
        self.assertEqual(ensemble.suggest(state, history, hints)["actions"], [["click", "994"]])
        self.assertIsNone(ensemble.suggest(state, [], hints))
        history[0]["after"] = "a"
        self.assertIsNone(ensemble.suggest(state, history, hints))
        history[0]["after"] = "b"
        state["items"]["777"] = "ocr Bar @66,78"
        self.assertIsNone(ensemble.suggest(state, history, hints))

    def test_verified_transfer_has_no_old_ids(self):
        steps = dict(a=[dict(actions=["Foo"], written=True)], b=[])
        t = dict(
            steps=steps,
            errors={},
            checks={"a": {"ok": True}, "b": {"ok": False}},
            objectives={"a": {"effect": "first"}},
            software={"a": "old"},
        )
        with patch.object(
            ensemble.discovery, "decide", return_value={"lessons": {"a": "keep order", "b": "bad"}}
        ):
            m = ensemble.learn(t)
        self.assertEqual(m, {"skills": [dict(rule="keep order", origin="old")]})
        with patch.object(
            ensemble.discovery, "decide", return_value={"work": {"x": {"transfer": 0}, "y": {"transfer": 1}}}
        ):
            work = ensemble.draft("goal", dict(x={}, y={}), m)
        self.assertEqual(work["x"]["skill"]["rule"], "keep order")
        self.assertNotIn("skill", work["y"])

    def test_local_format_and_path(self):
        path = Path("runner/fd-verify-83bklyq3/app/local")
        row = ("/fd-verify-83bklyq3/app/local/Documents/Editor", 90, 10)
        fmt = ("WAV (Microsoft)", 60, 50)
        self.assertTrue(ensemble.staged([row, fmt], path, "edit.wav"))
        for val in [
            "Documents",
            "/fd-verify-83bklyq3/other/local/Documents",
            "/fd-verify-83bklyq3/app/local/Documents/../bad",
        ]:
            self.assertFalse(ensemble.staged([(val, 90, 10), fmt], path, "edit.wav"))
        self.assertFalse(ensemble.staged([row, fmt], path, "edit.ogg"))
        self.assertFalse(ensemble.safe_label("分享到 audio.com"))
        self.assertFalse(ensemble.safe_label("Upload"))

    def test_original_branch_and_line_order(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for seed in (0, 1):
                src = root / str(seed)
                stagebench.make(root, src, 2, seed)
                out = root / ("out" + str(seed))
                shutil.copytree(src, out)
                self.assertFalse(any(c["ok"] for c in stagebench.grade(src, out, 2).values()))
                table = out / "rundown.tsv"
                table.write_bytes(b"\r\n".join(reversed(table.read_bytes().splitlines())))
                intro = out / "intro.txt"
                lines = intro.read_bytes().splitlines()
                intro.write_bytes(b"\r\n".join(lines[:-1] if seed else lines[1:]))
                self.assertTrue(all(c["ok"] for c in stagebench.grade(src, out, 2).values()))
                intro.write_bytes(b"\r\n".join(lines[1:] if seed else lines[:-1]))
                self.assertFalse(stagebench.grade(src, out, 2)["intro.txt"]["ok"])

    def test_track_position_and_source_offsets(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "work.mlt"
            stagebench.project(path, 5)
            fps, tracks = stagebench.mlt(path)
            self.assertEqual(fps, 25)
            self.assertEqual(len(tracks), 4)
            self.assertEqual(tracks[1][2][0], ["detail.mp4", 17, 15, 58])
            self.assertEqual(tracks[3][2][0][1], 21)

    def test_tinted_background_is_not_a_clip(self):
        im = Image.new("RGB", (520, 210), (47, 47, 47))
        im.paste((100, 100, 44), (0, 53, 260, 154))
        rows = [(8, 57, 153, 18, "top")]
        self.assertEqual(ensemble.segments(im, rows), [])
        im.paste((65, 85, 130), (179, 53, 223, 154))
        self.assertEqual(ensemble.segments(im, rows), [("top", 179, 66, 222, 142)])

    def test_duplicate_destination_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            folder = home / "Documents"
            folder.mkdir()
            (folder / "first.wav").write_bytes(b"a")
            (folder / "second.wav").write_bytes(b"b")
            with patch.object(ensemble.time, "sleep"):
                self.assertRaises(ValueError, ensemble.deliver, home, "result.wav", home)
            self.assertFalse((home / "result.wav").exists())

    def test_border_requires_unchanged_interior(self):
        from PIL import ImageDraw

        bg = Image.new("RGB", (240, 180), (60, 50, 70))
        selected = bg.copy()
        ImageDraw.Draw(selected).rectangle((16, 30, 90, 104), outline="cyan", width=2)
        self.assertEqual(ensemble.focus_ring(bg, selected, 30, 50), [16, 30, 75, 75])
        self.assertIsNone(ensemble.focus_ring(bg, selected, 160, 50))
        selected.paste((80, 100, 120), (16, 30, 91, 105))
        self.assertIsNone(ensemble.focus_ring(bg, selected, 30, 50))

    def test_focus_and_target_judged_separately(self):
        state = dict(selection={"selected_row": 2, "rows": [["11..42"], ["20..52"]]}, items={}, view="editor")
        with patch.object(
            ensemble.discovery, "decide", return_value=dict(target_row=1, key="delete")
        ) as model:
            self.assertFalse(ensemble.predict("x", state, {"effect": "remove first"}, [])["actions"])
            self.assertNotIn("selected_row", model.call_args.args[1])
            state["selection"]["selected_row"] = 1
            self.assertEqual(
                ensemble.predict("x", state, {"effect": "remove first"}, [])["actions"], [["key", "delete"]]
            )

    def test_empty_key_can_replan_but_must_confirm_row(self):
        state = dict(selection={"selected_row": 2, "rows": [["11..42"], ["20..52"]]}, items={}, view="editor")
        for row in (1, 2):
            replies = [dict(target_row=2, key=""), dict(target_row=row, key="delete")]
            with patch.object(ensemble.discovery, "decide", side_effect=replies):
                answer = ensemble.predict("x", state, {"effect": "remove second"}, [])
            self.assertEqual(bool(answer["actions"]), row == 2)

    def test_in_place_checkpoint(self):
        state = dict(view="editor", new_undo=True, items={"44": "Button Save @67,21"})
        self.assertIsNone(ensemble.pending_save(dict(state, imported=True)))
        self.assertIsNone(ensemble.pending_save(dict(state, view="popup")))
        self.assertIsNone(ensemble.pending_save(dict(state, new_undo=False)))
        self.assertEqual(ensemble.pending_save(state)["actions"], [["click", "44"]])
        state["items"]["12"] = "Button Save @700,150"
        self.assertIsNone(ensemble.pending_save(state))

    def test_absolute_editor_binding(self):
        target = Path("delivery/cut.test").resolve()
        self.assertTrue(ensemble.bound_copy("*" + target.as_posix() + " - Editor", target))
        self.assertFalse(ensemble.bound_copy(target.as_posix() + ".bak", target))
        self.assertFalse(ensemble.bound_copy("cut.test", target))

    def test_elided_bound_title(self):
        p = Path("test_work_area/experiment_01843529/delivery/production.mlt").resolve()
        label = "…" + p.as_posix()[-48:] + "* - Editor"
        self.assertTrue(ensemble.bound_copy(label, p))
        self.assertFalse(ensemble.bound_copy(label.replace("01843529", "01843528"), p))
        self.assertFalse(ensemble.bound_copy("…delivery/production.mlt", p))
        self.assertFalse(ensemble.bound_copy(label.replace(".mlt", ".mlt.bak"), p))
