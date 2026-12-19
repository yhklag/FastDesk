"""Offline evidence checks for adaptive waveform menu editing."""

import unittest

import audiomenu


def control(name, kind="MenuItem", **kwargs):
    return dict(name=name, kind=kind, enabled=True, **kwargs)


class AudioMenuTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(rate=8000, channels=2, frames=10000)
        self.rows = [
            control("take.wav *", "ListItem"),
            control("8000 Hz · Stereo · 32-bit float · 0:01.250", "Text"),
        ]
        for x, label in enumerate(("Start", "End", "Duration")):
            self.rows.append(control(label, "Text", box=[x * 100, 5, 96, 12]))
            self.rows.append(control("", "Edit", text="0:01.250" if x else "0:00.000",
                                     box=[x * 100, 18, 96, 20]))

    def test_scope_requires_active_document_and_audio_controls(self):
        state = dict(view="editor", loaded_document="take.wav", text=["Start", "End", "Duration", "48000 Hz"],
                     items={"4": "MenuItem Process @22,17", "1": "MenuItem File @8,17"})
        self.assertTrue(audiomenu.propose(state, ["reverse", "invert"], []))
        self.assertTrue(audiomenu.propose(state, ["invert:1"], []))
        for change in (dict(view="popup"), dict(loaded_document=None), dict(text=[]), dict(items={})):
            self.assertFalse(audiomenu.propose(dict(state, **change), ["reverse"], []))
        self.assertFalse(audiomenu.propose(state, ["swap"], [{}]))
        self.assertFalse(audiomenu.propose(state, ["erase"], []))

    def test_match_name_rate_channels_duration_and_selection(self):
        def valid(rows, **changes):
            return audiomenu._document(rows, "take.wav", dict(self.meta, **changes), True)
        self.assertTrue(valid(self.rows[::-1]))
        self.assertFalse(valid(self.rows, rate=16000, frames=20000))
        self.assertFalse(valid(self.rows, channels=1))
        self.assertFalse(valid(self.rows, frames=10050))
        self.assertFalse(valid(self.rows + [self.rows[0]]))
        self.assertFalse(valid(self.rows + [control("other.wav", "ListItem")]))
        self.assertFalse(valid(self.rows + [self.rows[1]]))
        self.assertFalse(valid(self.rows + [self.rows[-1]]))
        self.assertFalse(valid(self.rows[:-1]))
        self.assertFalse(valid(self.rows[:-1] + [dict(self.rows[-1], text="0:01.233")]))
        self.rows[3]["text"] = "0:00.001"
        self.assertFalse(valid(self.rows))
        self.assertTrue(audiomenu._document(self.rows, "take.wav", self.meta, False))

    def test_route_explores_live_groups_and_prefers_a_verified_one(self):
        root, group, other = map(control, ["Effects", "Tools", "Other"])
        self.assertEqual(audiomenu._route([root], "reverse", []), (root, False))
        menu = [root, group, other]
        self.assertEqual(audiomenu._route(menu, "reverse", ["Effects"]), (group, False))
        self.assertEqual(audiomenu._route(menu, "reverse", ["Effects", "Tools"]), (other, False))
        self.assertEqual(audiomenu._route(menu, "swap", ["Effects"], "Other"), (other, False))
        direct = control("Swap Channels")
        self.assertEqual(audiomenu._route(menu + [direct], "swap", ["Effects"]), (direct, True))
        self.assertEqual(audiomenu._route([control("反相")], "invert", []), (control("反相"), True))

    def test_exhaustion_ambiguity_and_unrelated_commands_rejected(self):
        reverse = control("Reverse")
        for menu in ([dict(reverse, enabled=False)], [reverse, reverse], [control("Reverse plugin")],
                     [control("Special")], [control("Save")]):
            with self.subTest(menu=menu), self.assertRaises(ValueError):
                audiomenu._route(menu, "reverse", ["Effects", "Special"])

    def test_separate_undo_receipts_from_predictions(self):
        self.assertIsNone(audiomenu._undo([control("Reverse"), control("Redo Reverse")]))
        undo = control("Undo Swap Channels", "Button")
        self.assertEqual(audiomenu._undo([undo]), "swap")
        self.assertIsNone(audiomenu._undo([dict(undo, enabled=False)]))
        with self.assertRaises(ValueError):
            audiomenu._undo([undo, control("Undo Invert")])

    def test_save_requires_unique_role(self):
        menu = [control("Save", "Button"), control("Save"), control("Save As…")]
        self.assertIs(audiomenu._unique(menu, audiomenu._SAVE), menu[1])
        with self.assertRaises(ValueError):
            audiomenu._unique(menu + [control("Save")], audiomenu._SAVE)
