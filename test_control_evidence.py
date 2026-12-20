"""Guard the boundary between a suggestion, an action and a confirmed delivery."""
import os
from pathlib import Path
from unittest import TestCase, mock

from PIL import Image

import ensemble
import proof
import skillstore
import toolbar


class NativeControls(TestCase):
    def test_paired_toolbar(self):
        row = [("Left 90°", 12, 20), ("Right 90°", 100, 19), ("Save", 170, 24)]
        self.assertEqual(list(ensemble.toolbar_labels(row)), row)
        self.assertFalse(list(ensemble.toolbar_labels([row[0], ("Right 90°", 110, 53)])))
        self.assertFalse(list(ensemble.toolbar_labels([("Left", 10, 15), ("Right", 30, 15)])))
        self.assertIsNone(ensemble.canvas_control("Left 90° and overwrite"))

    def test_confirmed_label_stays_unique_and_in_place(self):
        self.assertTrue(toolbar.same_label([("Save", 52, 13)], "Save", 50, 12))
        for rows in ([], [("Save as", 50, 12)], [("Save", 56, 12)], [("Save", 50, 12), ("Save", 94, 12)]):
            self.assertFalse(toolbar.same_label(rows, "Save", 50, 12))

    def test_bound_tool_and_negative_point(self):
        labels = ["Left 90°", "Right 90°", "Save"]
        items = {str(i): (label, 50 + 64*i, 45, "ocr", None) for i, label in enumerate(labels)}
        state = dict(view="editor", frame_key="frame", capability=dict(visible="source",
                     controls={k: v[0] for k, v in items.items()}, toolbar=list(items)))
        snap = (1, Image.new("RGB", (480, 240)), items, state)
        self.assertEqual(toolbar.route(state, ["half"]), ["cw", "cw"])
        model = mock.Mock()
        model.locate.return_value = [(178, 35)]
        self.assertIsNone(toolbar.locate(model, snap, ["ccw"])["accepted"])
        model.locate.return_value = [(46, 23)]
        self.assertEqual(toolbar.locate(model, snap, ["ccw"])["accepted"], (46, 23))
        state["project"] = True
        self.assertIsNone(toolbar.route(state, ["cw"]))

    def test_rename_retries_do_not_redo_actions(self):
        temp = mock.Mock()
        temp.replace.side_effect = [PermissionError(), PermissionError(), None]
        with mock.patch("ensemble.time.sleep"):
            ensemble.publish_progress(temp, Path("result.json"))
        self.assertEqual(temp.replace.call_count, 3)
        temp.replace.side_effect = PermissionError()
        with mock.patch("ensemble.time.sleep"), self.assertRaises(PermissionError):
            ensemble.publish_progress(temp, Path("result.json"))

    def test_disable_visual_model(self):
        with mock.patch.dict(os.environ, FASTDESK_LOCAL_VISION="0"):
            self.assertFalse(ensemble.vision_enabled())

    def test_explicit_numeric_bound(self):
        spec = dict(compute=dict(name="price"), **{"and": []})
        f = {"x.csv": spec}
        self.assertEqual(proof.reconcile_bounds("仅计入 price 至少 1.25 的订单。", f),
                         {"x.csv": [["result", ">=", "1.25"]]})
        self.assertFalse(proof.reconcile_bounds("price 至少 1.25。", f))
        with self.assertRaises(ValueError):
            proof.reconcile_bounds("price 至少 2。", f)

    def test_reject_ambiguous_bound(self):
        f = {"x": {"compute": {"name": "cost"}, "and": []}}
        for text in ["去掉 cost 大于 20 的行", "cost 不超过 8 或深度不超过 3", "总价格 megacost 大于 1"]:
            self.assertEqual(proof.reconcile_bounds(text, f), {})
        self.assertFalse(f["x"]["and"])

    def test_never_credit_waveform_support_to_image_editor(self):
        memory = dict(skills=[], capabilities={})
        trace = dict(attempts=[dict(name="x.wav", id="tool", carrier="samples.png", version="1", bound=True)],
                     software={"x.wav": "tool"}, errors={}, checks={"x.wav": {"ok": True}},
                     steps={"x.wav": [dict(written=True, samples_verified=True, raster=dict(method="toolbar", pixels_verified=True))]})
        skillstore._record(memory, trace, {})
        caps = memory["capabilities"]["tool"]["1"]
        self.assertNotIn(".wav", caps)
        self.assertEqual(caps[".png"]["evidence"]["raster_toolbar"], 1)
