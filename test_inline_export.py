"""Inline image commands and independent export-dialog validation."""

import unittest

import surfacechoice


class InlineExportTests(unittest.TestCase):
    @staticmethod
    def row(kind, name, **kwargs):
        return dict(kind=kind, name=name, enabled=True, **kwargs)

    def test_propose_only_for_single_verified_canvas(self):
        state = dict(view="editor", windows=[["window", [800, 600]]], capability=dict(visible="source"),
                     items={"1": "MenuItem Image @200,10", "2": "Button Export @600,100"})
        self.assertTrue(surfacechoice.propose(state, ["cw"], []))
        for change in (dict(capability={}), dict(project=True), dict(windows=[]), dict(view="popup"),
                       dict(items={**state["items"], "3": "Button Export @632,100"})):
            self.assertFalse(surfacechoice.propose(dict(state, **change), ["cw"], []))
        self.assertFalse(surfacechoice.propose(state, ["cw"], [dict(actions=["Export"])]))

    def test_operations_use_live_new_controls_and_orientation(self):
        right = self.row("MenuItem", "Girar 90° horário")
        left = self.row("MenuItem", "Girar 90° anti-horário")
        flip = self.row("MenuItem", "Espelhar vertical")
        self.assertEqual(surfacechoice._inline_step([right, left], [], ["ccw"], []), (left, ["ccw"], True))
        self.assertEqual(surfacechoice._inline_step([flip], [], ["flip"], []), (flip, ["flip"], True))
        self.assertEqual(surfacechoice._inline_step([right], [], ["half"], []), (right, ["cw"], False))
        self.assertEqual(surfacechoice._inline_step([right], [], ["half"], ["cw"]),
                         (right, ["cw", "cw"], True))
        for rows, prior in (([right], [right["name"]]), ([right, right], []),
                            ([dict(right, enabled=False)], []), ([dict(right, kind="Text")], [])):
            with self.assertRaises(ValueError):
                surfacechoice._inline_step(rows, prior, ["cw"], [])

    def test_preview_requires_explicit_size_and_one_format(self):
        png = self.row("CheckBox", "PNG", toggleState="On")
        export = self.row("Button", "Exportar…")
        cancel = self.row("Button", "Cancelar")
        size = self.row("Text", "480 × 320 px")
        rows = [png, cancel, size, export]
        self.assertEqual(surfacechoice._export_choice(rows, (480, 320)), export)
        for invalid in (rows + [size], rows + [export], rows[1:], [png, export, size],
                        rows + [self.row("CheckBox", "JPG", toggleState="On")],
                        [dict(png, toggleState="Off"), cancel, size, export],
                        [png, cancel, size, dict(export, name="Export to server")]):
            with self.assertRaises(ValueError):
                surfacechoice._export_choice(invalid, (480, 320))
        with self.assertRaises(ValueError):
            surfacechoice._export_choice(rows, (320, 480))
