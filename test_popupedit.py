"""Live menu geometry, planning and verified transfer boundaries."""

import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import discovery
import ensemble
import pcmroute
import popupedit
import retryhint
import skillstore


class PopupTests(unittest.TestCase):
    def test_only_enabled_unique_leaf(self):
        rows = [("Tools", "Flip vertical"), ("Tools", "Rotate left")]
        self.assertEqual(popupedit._choose(rows, "flip"), ("flip", rows[0]))
        self.assertEqual(popupedit._choose(rows, "half"), ("ccw", rows[1]))
        for ambiguous in (rows * 2, [("Edit", "Save As")], []):
            with self.assertRaises(ValueError):
                popupedit._choose(ambiguous, "flip")

    def test_two_failed_returns_without_handle_reuse(self):
        editor = dict(view="editor", appearance="07" * 96, capability=dict(visible="source"))
        items = {"1": "MenuItem View @10,20", "2": "MenuItem Tools @10,60"}
        views = dict(a=editor, b=dict(view="popup", items=items), c=editor,
                     d=dict(view="popup", items=dict(items, extra="ocr Tools @10,60")), e=editor)
        steps = [dict(before=x, after=y, actions=[action]) for x, y, action in
                 zip("abcd", "bcde", ["More", "Tools"] * 2)]
        self.assertTrue(retryhint.menu_cycle(steps, views))
        self.assertFalse(retryhint.menu_cycle(steps[:2], views))
        views["e"] = dict(editor, capability=dict(visible="partial"))
        self.assertFalse(retryhint.menu_cycle(steps, views))
        views["e"] = dict(editor, appearance="ff" * 96)
        self.assertFalse(retryhint.menu_cycle(steps, views))

    def test_picker_receipt_needs_metadata(self):
        self.assertTrue(ensemble.import_offer("＋  导入音频", ".wav"))
        self.assertFalse(ensemble.import_offer("+ Open URL", ".wav"))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "voice.wav"
            with wave.open(str(p), "wb") as w:
                w.setparams((2, 2, 48000, 0, "NONE", ""))
                w.writeframes(b"\0" * 80)
            row = dict(kind="Text", enabled=True, name="voice")
            fmt = dict(row, name="WAV · 48 kHz · 16-bit · stereo")
            self.assertTrue(ensemble.imported_audio([row, fmt], p))
            self.assertFalse(ensemble.imported_audio([row, fmt, row], p))
            self.assertFalse(ensemble.imported_audio([row, dict(fmt, name="48 kHz")], p))

    def test_invalid_draft_does_not_start_slow_local_model(self):
        with (patch.object(discovery.planner, "cloud_intent", side_effect=TimeoutError()) as cloud,
              patch.object(discovery.planner, "structured") as local):
            with self.assertRaises(TimeoutError):
                discovery.decide('{"work":{}}', {"inputs": {"x": {"source_rows": {}}}}, [])
            self.assertEqual(cloud.call_count, 2)
            local.assert_not_called()
        audit = dict(images={"a": ["cw"]}, keep={"b": [1]})
        self.assertEqual(set(ensemble.constrained_plan(["a", "b"], audit)), {"a", "b"})
        with self.assertRaises(ValueError):
            ensemble.constrained_plan(["a", "b"], dict(images={"a": ["cw"]}))

    def test_accepted_partial_menu_transfers_without_promoting_goal(self):
        mem = dict(capabilities={}, skills=[])
        trace = dict(passed=False, errors={"other": "failed"}, software={"photo.png": "tool"},
                     attempts=[dict(name="photo.png", id="tool", version="v", bound=True)],
                     checks={"photo.png": dict(ok=True)}, steps={"photo.png": [
                         dict(written=True, method="native_submenu", pixels_verified=True, preview_verified=True)]})
        skillstore._record(mem, trace, {})
        pool = {k: dict(version="v", desc="Picture editor", signals=["geometry"]) for k in ("a", "tool")}
        order, reason = ensemble.responsive_order("different.bmp", list(pool), pool, [], mem)
        self.assertEqual(order[0], "tool")
        self.assertIn("native_submenu", reason["evidence"])
        self.assertFalse(ensemble.verified_output("different.bmp", "tool", pool, mem))
        self.assertEqual(mem["skills"], [])

    def test_stereo_frame_order_odd_length_and_refused_second_pass(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder).resolve() / "clip.wav"
            data = bytes(range(44))
            with wave.open(str(p), "wb") as w:
                w.setparams((2, 2, 44100, 0, "NONE", ""))
                w.writeframes(data)
            before = p.read_bytes()

            def turn(path, ops, event):
                self.assertEqual(ops, ["half"])
                with Image.open(path) as im:
                    transformed = im.transpose(Image.Transpose.ROTATE_180)
                transformed.save(path)
                event["actions"].append("half")

            with self.assertRaises(ValueError):
                pcmroute.reverse_planes(p, lambda path, ops, e: turn(path, ops, e)
                                        if e["channel"] == 1 else None, dict(actions=[]))
            self.assertEqual(p.read_bytes(), before)
            pcmroute.reverse_planes(p, turn, dict(actions=[]))
            with wave.open(str(p)) as w:
                self.assertEqual(w.readframes(11), b"".join(data[i:i+4] for i in range(40, -1, -4)))
