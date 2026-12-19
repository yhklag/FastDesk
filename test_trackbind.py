import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import trackbind


class MixTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "pair.wav"
        self.rows = [dict(kind="Text", enabled=True, name=s) for s in
                     ("Imported pair.wav at sample 0.", "1 physical span", "00:00.000 / 00:00.200")]
        self.frame = Image.new("L", (200, 130), 230)
        draw = ImageDraw.Draw(self.frame)
        envelope = np.random.default_rng(15).integers(1, 11, size=(160, 2))
        for i, baseline in enumerate((35, 89)):
            for x, level in enumerate(envelope[:, i], 18):
                draw.line((x, baseline-level, x, baseline+level), fill=80)
        pcm = np.repeat(envelope, 10, axis=0) * 1200
        pcm[::2] *= -1
        with wave.open(str(self.path), "wb") as f:
            f.setparams((2, 2, 8000, 0, "NONE", ""))
            f.writeframes(pcm.astype("<i2").tobytes())

    def test_reject_duplicate_import_wrong_path_or_duration(self):
        self.assertTrue(trackbind.matches(self.rows, self.path, self.frame))
        for r in self.rows:
            self.assertFalse(trackbind.matches(self.rows + [r], self.path, self.frame))
        for index, text in [(0, r"Imported D:\old\pair.wav at sample 0."), (0, "Imported pair.wav at sample 2."),
                            (1, "2 physical spans"), (2, "00:00.000 / 00:00.207")]:
            rows = list(self.rows)
            rows[index] = dict(rows[index], name=text)
            self.assertFalse(trackbind.matches(rows, self.path, self.frame))

    def test_both_lanes_in_source_order_required(self):
        for frame in (self.frame.crop((0, 0, 200, 60)), self.frame.transpose(Image.Transpose.FLIP_TOP_BOTTOM),
                      self.frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT), None):
            self.assertFalse(trackbind.matches(self.rows, self.path, frame))

    def test_dispatch_uses_current_controls_and_only_requested_effect(self):
        items = [dict(kind="MenuItem", name=s, enabled=True)
                 for s in ("File", "Track", "Routing", "Channel routing...", "Swap stereo channels")]
        self.assertEqual(trackbind._route(items, ["swap"], set())[0], "swap")
        self.assertEqual(trackbind._route(items, ["invert"], set())[0], "matrix")
        self.assertEqual(trackbind._route(items[:3], ["invert"], set())[1]["name"], "Routing")
        self.assertEqual(trackbind._route(items[:3], ["invert"], {"routing"})[1]["name"], "Track")
        self.assertEqual(trackbind._route(items, ["export"], set())[1]["name"], "File")
        items.append(dict(kind="Button", enabled=True, name="Invert phase"))
        self.assertEqual(trackbind._route(items, ["invert"], set())[0], "invert")
        with self.assertRaises(ValueError):
            trackbind._route(items + items, ["invert"], set())
        with self.assertRaises(ValueError):
            trackbind._route([items[-1]], ["swap"], set())

    def test_routing_matrix_from_whole_track_effects(self):
        self.assertEqual(trackbind._matrix(["swap"]), ["0,1", "1,0"])
        self.assertEqual(trackbind._matrix(["invert"]), ["-1,0", "0,-1"])
        self.assertEqual(trackbind._matrix(["invert", "swap"]), ["0,-1", "-1,0"])
        with self.assertRaises(ValueError):
            trackbind._matrix(["reverse"])
