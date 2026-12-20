"""Check the private payload boundary, exact WAV reassembly, and failed native saves."""

import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import pcmtools
import proof


class NumericPCMTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="fd-verify-"))).resolve()
        (self.root / "delivery").mkdir()
        self.wav = self.root / "delivery" / "isolated.wav"
        with wave.open(str(self.wav), "wb") as w:
            w.setparams((2, 2, 22050, 0, "NONE", ""))
            w.writeframes(b"\x01\x00\xfe\xff\x00\x00\x00\x01")
        original = self.wav.read_bytes()
        self.trailer = b"LIST\x04\x00\x00\x00INFO"
        self.original = self.append(original, self.trailer)
        self.wav.write_bytes(self.original)
        self.enterContext(patch.object(pcmtools.roam, "private_desktop"))
        self.scratch = self.root / "pcm"

    @staticmethod
    def append(data, extra):
        return data[:4] + (len(data) + len(extra) - 8).to_bytes(4, "little") + data[8:] + extra

    def test_stage_only_exposes_samples_and_never_reuses_workspace(self):
        with self.assertRaises(ValueError):
            pcmtools.stage(self.wav, self.root / "outside")
        raw = pcmtools.stage(self.wav, self.scratch)
        self.assertEqual(raw.read_bytes(), self.original[44:52])
        with self.assertRaises(FileExistsError):
            pcmtools.stage(self.wav, self.scratch)
        self.assertEqual(self.wav.read_bytes(), self.original)

    def test_refuse_wrong_directory_multiple_payloads_or_hardlinks(self):
        other = self.root / self.wav.name
        other.write_bytes(self.original)
        with self.assertRaises(ValueError):
            pcmtools.stage(other, self.scratch)
        self.wav.write_bytes(self.append(self.original, b"data\x04\x00\x00\x00abcd"))
        with self.assertRaises(ValueError):
            pcmtools.stage(self.wav, self.scratch)
        self.wav.write_bytes(self.original)
        (self.root / "another").hardlink_to(self.wav)
        with self.assertRaises(ValueError):
            pcmtools.stage(self.wav, self.scratch)

    def test_only_accept_verified_gui_result_and_preserve_metadata(self):
        raw = pcmtools.stage(self.wav, self.scratch)
        app = (self.wav.name, None, 7)
        event = {"actions": []}
        self.enterContext(patch.object(pcmtools, "bind", return_value=7))
        convert = self.enterContext(patch.object(pcmtools, "_multiply"))
        for ops in (["reverse"], ["invert", "invert"], ["invert:1"]):
            with self.assertRaises(ValueError):
                pcmtools.edit(app, None, self.wav, raw, ops, event)
        convert.assert_not_called()
        with self.assertRaises(ValueError):
            pcmtools.edit(app, None, self.wav, raw, ["invert"], event)
        valid = b"\xff\xff\x02\x00\x00\x00\x00\xff"
        convert.side_effect = lambda *args: raw.write_bytes(valid[:-1] + b"\x01")
        with self.assertRaises(ValueError):
            pcmtools.edit(app, None, self.wav, raw, ["invert"], event)
        self.assertEqual(self.wav.read_bytes(), self.original)
        raw.write_bytes(self.original[44:52])
        convert.side_effect = lambda *args: raw.write_bytes(valid)
        pcmtools.edit(app, None, self.wav, raw, ["invert"], event)
        self.assertEqual(self.wav.read_bytes(), self.original[:44] + valid + self.trailer)
        self.assertTrue(event["samples_verified"])
        self.assertEqual(proof.audio_info(self.wav)["frames"], 2)
