import re
import unittest
from unittest.mock import patch

import numpy as np

import ensemble
import surfacechoice


class PaletteTests(unittest.TestCase):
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
