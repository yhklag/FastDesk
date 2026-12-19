import re
import unittest
from unittest.mock import patch

import cv2
import numpy as np

import ensemble
import surfacechoice


class PaletteTests(unittest.TestCase):
    def test_info_panel_is_not_the_editor(self):
        state = dict(view="popup", windows=[1, 2], text=["EXIF情報", "ファイル情報"])
        self.assertTrue(surfacechoice.propose(state, ["half"], []))
        self.assertFalse(surfacechoice.propose(state, ["half"], [{"actions": ["save"]}]))
        self.assertFalse(surfacechoice.propose(dict(state, windows=[1]), ["ccw"], []))
        self.assertFalse(surfacechoice.propose(dict(state, text=["Preferences"]), ["ccw"], []))

    def test_transfer_cannot_override_a_missing_canvas_or_popup(self):
        state = dict(view="editor", windows=[1], try_context="verified elsewhere", capability=dict(visible="source"))
        self.assertTrue(surfacechoice.propose(state, ["mirror"], []))
        for changed in (dict(view="popup"), dict(windows=[("a", (300, 400)), ("b", (300, 400))]),
                        dict(capability=dict(visible="ambiguous"))):
            self.assertFalse(surfacechoice.propose(dict(state, **changed), ["mirror"], []))

    def test_context_targets_require_a_matching_direction_and_export(self):
        save = dict(kind="MenuItem", enabled=True, invoke=True, name="別形式で保存...")
        left = dict(save, name="左へ90度回転")
        right = dict(save, name="Rotate right 90 degrees")
        command = surfacechoice._EFFECTS["ccw"]
        self.assertIs(surfacechoice._context_item([left, right, save], command), left)
        for rows in ([left], [left, left, save], [right, save], [dict(left, enabled=False), save],
                     [left, save, save], [left, dict(save, name="Save project")]):
            with self.assertRaises(ValueError):
                surfacechoice._context_item(rows, command)

    def test_inline_options_reject_unrelated_confirmations(self):
        ok = dict(kind="Button", name="OK", enabled=True, invoke=True)
        title = dict(kind="Text", name="Save options")
        rows = [ok, dict(ok, name="Cancel"), title, dict(title, name="PNG/TIFF compression (0-9)"),
                dict(kind="Spinner", text="5")]
        self.assertIs(surfacechoice._options(rows), ok)
        for stale in (rows[:-1], rows + [ok], rows + [dict(kind="Edit")],
                      rows + [dict(title, name="Overwrite?"), dict(kind="Spinner", text="1")]):
            with self.assertRaises(ValueError):
                surfacechoice._options(stale)

    def test_small_scaled_texture_with_overlapping_status_text(self):
        x, y = np.mgrid[:102, :102]
        values = (113 + 13*np.sin(x/4) + 9*np.cos((x+y)/13)).astype(np.uint8)
        src = np.repeat(values[:, :, None], 3, axis=2)
        view = np.full((350, 400, 3), 18, dtype=np.uint8)
        view[22:328, 48:354] = cv2.resize(src, (306, 306))
        cv2.putText(view, "file.png", (10, 325), cv2.FONT_HERSHEY_SIMPLEX, .46, (180, 180, 180), 1)
        self.assertTrue(ensemble.framed_preview(src, view))
        self.assertFalse(ensemble.framed_preview(np.rot90(src), view))
        view[23:85, 49:101] = 160
        self.assertFalse(ensemble.framed_preview(src, view))

    def test_document_visible_while_palette_has_not_taken_focus(self):
        editor = dict(view="editor", windows=[["ui", [78, 365]], ["ui", [800, 600]]],
                      items={"0": "command Image"})
        self.assertTrue(surfacechoice.propose(editor, ["flip"], []))
        self.assertFalse(surfacechoice.propose(dict(editor, items={}), ["flip"], []))

    def test_buttons_must_belong_to_an_untried_floating_toolbar(self):
        state = dict(view="popup", windows=[1, 2], title="Image toolbar",
                     items={"1": "Button Rotate @10,15"})
        self.assertTrue(surfacechoice.propose(state, ["cw"], []))
        self.assertFalse(surfacechoice.propose(state, ["cw"], [{}]))
        self.assertFalse(surfacechoice.propose(dict(state, title="Preferences"), ["cw"], []))
        self.assertFalse(surfacechoice.propose(dict(state, windows=[1]), ["cw"], []))
        self.assertFalse(surfacechoice.propose(state, ["unknown"], []))

    def test_route_requires_a_unique_effect_under_an_image_menu(self):
        flip = [(1, "Transform", 30), (2, "Flip vertically", 0)]
        other = [(2, "Clipboard", 31), flip[1]]
        with patch.object(surfacechoice.soundpopup, "_route", side_effect=[[flip, other], [flip, flip], [other]]):
            self.assertEqual(surfacechoice._route(10, "flip"), flip)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    surfacechoice._route(10, "flip")
        self.assertIsNone(re.fullmatch(surfacechoice._EFFECTS["cw"], "Rotate image by -90°", re.I))
        self.assertIsNone(re.fullmatch(surfacechoice._EFFECTS["flip"], "Flip horizontally", re.I))

    def test_save_needs_matching_status_and_unique_action(self):
        title = dict(kind="Text", enabled=True, name="Folder\\a.png\n\nThe image has been modified.")
        save = dict(kind="Button", enabled=True, invoke=True, name="Save image", hwnd=23)
        cancel = dict(save, name="Cancel", hwnd=27)
        self.assertEqual(surfacechoice._button([save, title, cancel], "a.png"), 23)
        for rows in ([save, cancel], [save, save, title, cancel], [save, title],
                     [dict(save, enabled=False), title, cancel], [dict(save, name="Save project"), title, cancel],
                     [save, dict(title, name="Folder\\aa.png\nThe image has been modified."), cancel]):
            with self.assertRaises(ValueError):
                surfacechoice._button(rows, "a.png")

    def test_selected_preview_sheds_handles_without_accepting_another_orientation(self):
        source = np.random.default_rng(31).integers(20, 220, size=(400, 400, 3), dtype=np.uint8)
        view = np.full((400, 600, 3), 18, dtype=np.uint8)
        view[:, 100:500] = source
        view[198:202, 96:101] = 190
        view[198:202, 499:504] = 190
        self.assertTrue(ensemble.framed_preview(source, view))
        self.assertFalse(ensemble.framed_preview(source[::-1], view))
        view[:170, 120:260] = 30
        self.assertFalse(ensemble.framed_preview(source, view))
