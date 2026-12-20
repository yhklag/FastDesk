import unittest

import surfacechoice


class PendingPreviewTest(unittest.TestCase):
    def setUp(self):
        self.note = "The image shows a preview before it is applied."
        self.state = dict(view="editor", windows=[["Canvas", [900, 620]]], text=[self.note],
                          invokable={}, pending_op="cw", dirty=True)
        self.history = [dict(matched="tree", expected="cw", predicted=["cw"])]
        self.rows = [
            dict(enabled=False, kind="Button", name="File"),
            dict(enabled=True, kind="Text", name=self.note, box=[60, 150, 260, 20]),
            dict(enabled=True, kind="Custom", invoke=True, focusable=True, name="", box=[60, 180, 70, 30]),
            dict(enabled=True, kind="Custom", invoke=True, focusable=True, name="", box=[145, 180, 65, 30]),
            dict(enabled=True, kind="Custom", invoke=True, focusable=True, name="", box=[145, 590, 65, 30]),
        ]

    def test_resume_requires_previous_command_and_preview(self):
        self.assertTrue(surfacechoice.propose(self.state, ["cw"], self.history))
        self.assertFalse(surfacechoice.propose(self.state, ["ccw"], self.history))
        for change in (dict(text=[]), dict(dirty=False), dict(pending_op="mirror"), dict(invokable={"1": "save"})):
            self.assertFalse(surfacechoice.propose({**self.state, **change}, ["cw"], self.history))

    def test_only_the_local_pair_is_eligible(self):
        self.assertEqual(surfacechoice._preview_control(self.rows), (self.rows[3], "preview"))
        named = [*self.rows[:2], dict(self.rows[2], kind="Button", name="Apply"),
                 dict(self.rows[3], kind="Button", name="Cancel")]
        self.assertEqual(surfacechoice._preview_control(named), (named[2], "press"))

    def test_unsafe_or_ambiguous_overlay(self):
        for extra in (dict(enabled=True, kind="Edit"), self.rows[2], self.rows[1]):
            with self.assertRaises(ValueError):
                surfacechoice._preview_control([*self.rows, extra])
        self.rows[3]["help"] = "Upload"
        with self.assertRaises(ValueError):
            surfacechoice._preview_control(self.rows)
        self.rows[3]["help"] = ""
        self.rows[0]["enabled"] = True
        with self.assertRaises(ValueError):
            surfacechoice._preview_control(self.rows)
