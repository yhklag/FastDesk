import unittest
from pathlib import Path

import soundreceipt


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.path = Path("delivery/sample.wav")
        self.meta = dict(rate=48000, frames=61895, channels=2)
        self.log = ["Opened sample.wav. Length 0:01.29, 2 channels, 48000 hertz."]
        self.menu = {"1": "command File > Save", "2": "command Edit > Select all"}

    def test_proposal_requires_scoped_log_and_selection(self):
        state = dict(view="editor", reading=self.log, items=self.menu)
        self.assertTrue(soundreceipt.propose(state, ["reverse"], []))
        self.assertFalse(soundreceipt.propose(state, ["reverse"], [{}]))
        self.assertFalse(soundreceipt.propose(state, ["unknown"], []))
        self.assertFalse(soundreceipt.propose(dict(state, reading=[]), ["reverse"], []))
        self.menu["3"] = "command File > Save"
        self.assertFalse(soundreceipt.propose(state, ["reverse"], []))

    def test_exact_binding(self):
        self.assertTrue(soundreceipt._bound(self.log, self.path.name, self.meta))
        self.assertFalse(soundreceipt._bound(self.log, "other.wav", self.meta))
        self.assertFalse(soundreceipt._bound(self.log * 2, self.path.name, self.meta))
        for meta in (dict(rate=44100), dict(channels=1), dict(frames=59999)):
            self.assertFalse(soundreceipt._bound(self.log, self.path.name, self.meta | meta))

    def test_only_new_receipts_count(self):
        full = self.log + ["Selected the whole audio, 0:01.29."]
        action = full + ["reverse applied to the selection."]
        self.assertTrue(soundreceipt._receipt(self.log, full, "select", self.meta, self.path))
        self.assertTrue(soundreceipt._receipt(full, action, "reverse", self.meta, self.path))
        self.assertFalse(soundreceipt._receipt(action, action, "reverse", self.meta, self.path))
        self.assertFalse(soundreceipt._receipt(full, action, "invert", self.meta, self.path))
        self.assertFalse(soundreceipt._receipt(full, action[1:], "reverse", self.meta, self.path))
        self.assertFalse(soundreceipt._receipt(self.log, full, "select", dict(self.meta, frames=8123), self.path))
        saved = action + [f"Saved to {self.path}."]
        self.assertTrue(soundreceipt._receipt(action, saved, "save", self.meta, self.path))
        self.assertFalse(soundreceipt._receipt(action, saved, "save", self.meta, self.path.name))

    def test_exact_unambiguous_commands(self):
        item = ("Tools > Swap left and right channels", 42, True)
        self.assertEqual(soundreceipt._command([item], "swap"), item[:2])
        for menus in ([], [item, item], [("Effects > Plugin > Swap channels", 43, True)],
                      [("Tools > Swap channels", 42, False)], [("Tools > Swap channels...", 42, True)]):
            with self.assertRaises(ValueError):
                soundreceipt._command(menus, "swap")

    def catalog(self):
        labels = ("Edit > Select all", "File > Save", "Edit > Undo", "Edit > Clear selection",
                  "Effects > Gain (volume up or down)", "Effects > Pan", "Effects > Remove or reduce vocals",
                  "Mix > Mix a file in at the cursor", "Tools > Swap channels", "Effects > Reverse")
        return [(label, 100 + i, True) for i, label in enumerate(labels)]

    def test_prefer_direct_commands(self):
        menus = self.catalog()
        self.assertEqual(soundreceipt._routes(menus, ["reverse", "swap"]), [])
        self.assertEqual(soundreceipt._routes(menus + [("Effects > Invert polarity", 200, True)], ["invert"]), [])

    def test_solve_only_with_available_operations(self):
        menus = self.catalog()
        for missing in range(8):
            with self.assertRaises(ValueError, msg=menus[missing][0]):
                soundreceipt._routes(menus[:missing] + menus[missing + 1:], ["invert"])
        with self.assertRaises(ValueError):
            soundreceipt._routes(menus[:-1], ["reverse", "invert"])
        with self.assertRaises(ValueError):
            soundreceipt._routes(menus + [menus[5]], ["invert"])

    def test_routing_with_and_without_channel_swap(self):
        for ops, target in [(["swap", "invert"], [(-2, 0), (0, -1)]), (["invert"], [(-1, 0), (0, -2)])]:
            routes = soundreceipt._routes(self.catalog(), ops)
            self.assertEqual([goal for goal, _ in routes], target)
            for goal, steps in routes:
                a, b = 1, 2
                for step in steps:
                    if step == "difference":
                        self.assertFalse(a and b)
                    a, b = {"left": (a, 0), "right": (0, b), "swap": (b, a),
                            "difference": ((a-b)/2, (b-a)/2), "gain": (2*a, 2*b)}[step]
                self.assertEqual((a, b), goal)
