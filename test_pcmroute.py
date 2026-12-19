"""Audio routes are plans, not substitutes for native edits and disk verification."""

import tempfile
import unittest
import wave
from pathlib import Path

import pcmroute


class RouteTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "delivery" / "clip.wav"
        self.source = self.path.parent.parent / "inputs" / self.path.name
        self.payload = bytes(range(28))
        for p in (self.source, self.path):
            p.parent.mkdir()
            with wave.open(str(p), "wb") as f:
                f.setparams((2, 2, 44100, 0, "NONE", ""))
                f.writeframes(self.payload)

    def test_layout_cannot_perform_effects(self):
        other = self.path.with_name("mono.wav")
        pcmroute._layout(self.path, other, 1)
        with wave.open(str(other), "rb") as f:
            self.assertEqual(f.getnchannels(), 1)
            self.assertEqual(f.getnframes(), 14)
            self.assertEqual(f.readframes(14), self.payload)
        with self.assertRaises(ValueError):
            pcmroute._layout(other, self.source, 2)

    def test_search_prefers_direct_shortest_supported_route(self):
        self.assertEqual(pcmroute.plan(["swap"], 2, ["swap", "reverse"]), [(2, "swap")])
        self.assertEqual(pcmroute.plan(["swap"], 2, ["reverse"]), [(2, "reverse"), (1, "reverse")])
        for ops in (["swap", "reverse"], ["reverse", "swap"]):
            self.assertEqual(pcmroute.plan(ops, 2, ["reverse"]), [(1, "reverse")])
        self.assertFalse(pcmroute.plan(["invert"], 2, ["reverse"]))
        self.assertFalse(pcmroute.plan(["swap"], 1, ["reverse"]))
        self.assertFalse(pcmroute.plan(["invert:1"], 2, ["reverse", "invert"]))

    def test_missing_gui_effect_leaves_delivery_unchanged(self):
        def no_op(path, op, receipt):
            receipt["actions"].append(op)
            receipt["save_verified"] = True

        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "Unconfirmed native"):
            pcmroute.execute(self.path, ["swap"], [(2, "reverse")], no_op, dict(actions=[]))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.source.read_bytes(), before)
