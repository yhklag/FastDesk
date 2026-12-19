"""Audio popup command grounding and recovery guards."""

import unittest
from unittest.mock import patch

import soundpopup as popup


class PopupTests(unittest.TestCase):
    def setUp(self):
        self.info = dict(channels=2, bits=16, rate=22050, frames=44100)
        self.meta = "0:02.000, 22.1 kHz, stereo, 16-bit"
        self.bar = [("File", 8, 9), ("Edit", 55, 9), ("Effects", 92, 8)]

    def test_only_new_bound_audio_attempt(self):
        state = dict(view="editor", reading=[self.meta],
                     items={i: f"ocr {s} @{x},{y}" for i, (s, x, y) in enumerate(self.bar)})
        self.assertTrue(popup.propose(state, ["invert"], []))
        self.assertFalse(popup.propose(state, ["invert"], [{}]))
        self.assertFalse(popup.propose(state, ["erase"], []))
        self.assertFalse(popup.propose(dict(state, reading=[]), ["swap"], []))

    def test_bar_requires_unique_visible_file_and_consistent_format(self):
        lines = self.bar + [("left.wav", 20, 80), (self.meta, 24, 109)]
        self.assertEqual(popup._bar(lines, "left.wav", self.info)["effects"], self.bar[-1])
        changed = self.bar + [("left.wav•", 20, 80), (self.meta.replace(":", "."), 24, 109)]
        self.assertEqual(popup._bar(changed, "left.wav", self.info)["effects"], self.bar[-1])
        for more in [[("other.wav", 41, 180)], [("Edit", 10, 110)], [(self.meta, 32, 109)]]:
            with self.assertRaises(ValueError):
                popup._bar(lines + more, "left.wav", self.info)
        for option in (dict(rate=44100), dict(bits=24), dict(channels=1), dict(frames=42000)):
            with self.assertRaises(ValueError):
                popup._bar(lines, "left.wav", dict(self.info, **option))

    def test_selection_is_not_view_or_partial(self):
        lines = [("I Selection", 7, 50), ("0:00.000", 50, 50), ("0:02.000", 80, 51), ("0:02.000", 110, 49)]
        self.assertTrue(popup._full_selection(lines, self.info))
        self.assertFalse(popup._full_selection([("View", 7, 50)] + lines[1:], self.info))
        self.assertFalse(popup._full_selection(lines[:-1] + [("0:01.995", 110, 50)], self.info))
        self.assertFalse(popup._full_selection(lines + [lines[-1]], self.info))

    def test_nested_route_ignores_keyword_neighbours_and_refuses_ties(self):
        nodes = {1: [(0, "Reverse Each Region", None), (2, "Options", 2)],
                 2: [(3, "Modify", 3)], 3: [(1, "Reverse", None)]}
        with patch.object(popup, "_entries", side_effect=nodes.__getitem__):
            paths = popup._route(1, popup._OPS["reverse"])
            self.assertEqual([[i[1] for i in path] for path in paths], [["Options", "Modify", "Reverse"]])
            nodes[1].append((4, "Reverse", None))
            self.assertEqual(len(popup._route(1, popup._OPS["reverse"])), 2)

    def test_expired_popup_never_gets_a_key(self):
        with patch.object(popup.gui, "IsWindow", return_value=False), patch.object(popup.studio, "key") as key:
            with self.assertRaises(popup._Lost):
                popup._choose(None, 12, 13, [(2, "Save", None)])
            key.assert_not_called()

    def test_changed_submenu_is_not_activated(self):
        branch = (0, "Tools", 42)
        route = [branch, (0, "Invert", None)]
        with (patch.object(popup, "_handle", side_effect=[10, 10, 99]),
              patch.object(popup, "_entries", return_value=[branch]),
              patch.object(popup.gui, "GetMenuItemCount", return_value=1),
              patch.object(popup.studio, "key") as key,
              patch.object(popup.studio, "family", return_value=[1, 2]),
              patch.object(popup.studio, "popup", return_value=3),
              patch.object(popup.ctypes.windll.user32, "GetMenuState", return_value=128)):
            with self.assertRaises(popup._Lost):
                popup._choose(None, 2, 10, route)
            self.assertEqual([c.args[1] for c in key.call_args_list], [36, 39])
