"""Independent stereo evidence checks for the private canvas probe."""

import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import waveview


class LaneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.wav"
        self.heights = np.repeat(np.array([[8, 5], [15, 12], [4, 14], [2, 6], [5, 3]]), 50, axis=0)
        values = (self.heights[:, None, :] * np.array([-256, 256])[None, :, None]).astype("<i2")
        with wave.open(str(self.path), "wb") as stream:
            stream.setparams((2, 2, 24000, 0, "NONE", ""))
            stream.writeframes(values.tobytes())

    def scene(self, directions, bg=20, ink=220):
        im = Image.new("L", (400, 230), bg)
        draw = ImageDraw.Draw(im)
        for lane, direction in enumerate(directions):
            y = 40 + 48 * lane
            for x, height in enumerate(self.heights[::direction, lane % 2], 65):
                draw.line((x, y - height, x, y + height), fill=ink)
        return im

    def test_direction_is_independent_of_theme(self):
        for bg, ink in ((20, 200), (246, 30)):
            for sign, result in ((1, "source"), (-1, "reversed")):
                view = waveview.preview(self.path, self.scene([sign, sign], bg, ink))
                self.assertEqual(view["visible"], result)
                self.assertEqual(len(view["lanes"]), 2)

    def test_missing_conflicting_or_duplicate_lanes(self):
        for directions in ([], [1], [1, -1], [1, 1, 1, 1]):
            self.assertEqual(waveview.preview(self.path, self.scene(directions)), {})

    def test_cannot_verify_polarity_or_save(self):
        view = waveview.preview(self.path, self.scene([1, 1]))
        self.assertEqual(set(view), {"visible", "lanes", "forward", "backward"})


class ShortcutTests(unittest.TestCase):
    def setUp(self):
        self.heading = ("Keyboard shortcuts", 197, 47)

    def test_pairs_live_keys_instead_of_assuming_bindings(self):
        rows = [self.heading, ("Reverse", 82, 84), ("Ctrl+Shift+V", 346, 83),
                ("Export (WAV, FLAC)...", 120, 116), ("Ctrl+Shift+X", 344, 117),
                ("Select all", 103, 148), ("Ctrl+A", 343, 148),
                ("Invert polarity", 111, 180), ("Ctrl+Shift+Q", 341, 178)]
        self.assertEqual(waveview._bindings(rows), dict(reverse="ctrl+shift+v", export="ctrl+shift+x",
                                                         invert="ctrl+shift+q", select="ctrl+a"))

    def test_missing_header_ambiguous_rows_and_dangerous_near_matches(self):
        with self.assertRaises(ValueError):
            waveview._bindings([("Invert", 30, 30), ("Ctrl+Shift+R", 120, 30)])
        rows = [self.heading, ("Invert", 80, 93), ("Ctrl+Shift+N", 240, 91), ("Ctrl+Shift+M", 330, 95),
                ("Export and upload", 150, 180), ("Ctrl+Shift+E", 320, 180),
                ("Reverse", 110, 220), ("Ctrl+Shift+U", 290, 242),
                ("Invert selection", 91, 260), ("Ctrl+Shift+X", 300, 260)]
        self.assertEqual(waveview._bindings(rows), {})
        with self.assertRaises(ValueError):
            waveview._bindings([self.heading, ("Reverse", 81, 93), ("Ctrl+Shift+T", 240, 90),
                                ("Invert", 86, 142), ("Ctrl+Shift+T", 240, 142)])

    def test_selection_requires_complete_duration_and_separate_history(self):
        info = dict(frames=22050, rate=22050)
        rows = [("00:00.000 → 00:01.000", 70, 18), ("History", 70, 54),
                ("Reverse", 58, 92), ("• Invert polarity", 60, 120)]
        self.assertEqual(waveview._history(rows, info), ["reverse", "invert"])
        with self.assertRaises(ValueError):
            waveview._history(rows, dict(frames=44100, rate=22050))
        with self.assertRaises(ValueError):
            waveview._history([rows[0], rows[2]], info)
