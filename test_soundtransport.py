import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

import pcmroute
import proof
import soundchoice


class ProtectedAudioTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "delivery" / "sample.wav"
        self.source = self.path.parent.parent / "inputs" / self.path.name
        for path in (self.path, self.source):
            path.parent.mkdir()
            with wave.open(str(path), "wb") as stream:
                stream.setparams((2, 2, 44100, 0, "NONE", ""))
                stream.writeframes(np.array([0, -1, 1, 32767, -32768, 31415], dtype="<i2").tobytes())

    @staticmethod
    def edit(path, op, receipt, error=1):
        with wave.open(str(path), "rb") as stream:
            params = stream.getparams()
            data = np.frombuffer(stream.readframes(params.nframes), "<i2").reshape(-1, params.nchannels)
        # Model a GUI that truncates on 16-bit export.
        result = data[::-1].copy()
        result -= np.sign(result) * error
        with wave.open(str(path), "wb") as stream:
            stream.setparams(params)
            stream.writeframes(result.astype("<i2").tobytes())
        receipt["actions"].append(op)

    def test_lossless_stereo_exchange_with_roundoff(self):
        route = pcmroute.plan(["swap"], 2, ["reverse"])
        receipt = {"actions": []}
        pcmroute.execute(self.path, ["swap"], route, self.edit, receipt, guarded=True)
        self.assertTrue(proof.audio_matches(self.source, self.path, ["swap"]))
        self.assertEqual(len(receipt["native_passes"]), 2)
        for entry in receipt["native_passes"]:
            self.assertTrue(entry["decoded_verified"])
            self.assertEqual(entry["adjusted_codes"], 12)

    def test_code_errors_never_accepted(self):
        for error in (2, 100):
            with self.assertRaises(ValueError):
                pcmroute._guarded_reverse(self.path, lambda *args: self.edit(*args, error=error), {"actions": []})
            self.assertEqual(self.source.read_bytes(), self.path.read_bytes())

    def test_ambiguous_reference_and_wrong_rate(self):
        rows = [dict(kind="Text", name=t) for t in ("44,100 Hz · Stereo", "0:00.000 / 0:01.000")]
        meta = dict(frames=44100, rate=44100, channels=2)
        self.assertTrue(soundchoice._matches_clock(rows, meta))
        self.assertFalse(soundchoice._matches_clock(rows, dict(meta, channels=1)))
        self.assertFalse(soundchoice._matches_clock(rows, dict(meta, rate=48000)))
        self.assertFalse(soundchoice._matches_clock(rows + rows, meta))
        items = {i: f"MenuItem {name} @16,2" for i, name in enumerate(("Edit", "File", "Effects"))}
        state = dict(title="sample.wav – Editor", view="editor", items=items)
        self.assertTrue(soundchoice.propose(state, ["reverse"], []))
        items[3] = items[2]
        self.assertFalse(soundchoice.propose(state, ["reverse"], []))
