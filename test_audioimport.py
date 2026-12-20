"""Native file drops and exact sample permutations via a GUI's saved raster."""

import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import pcmroute
import proof
import soundchoice


class AudioImportTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("roam.private_desktop"))
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="fd-verify-"))).resolve()
        self.wav = self.directory / "delivery" / "声标.wav"
        self.source = self.directory / "inputs" / self.wav.name
        for path in (self.wav, self.source):
            path.parent.mkdir()
            with wave.open(str(path), "wb") as f:
                f.setparams((2, 2, 44100, 0, "NONE", ""))
                f.writeframes(bytes(range(256)) * 5 + b"\x00\x00\x00\x80")

    def test_unique_row_requires_its_own_directory(self):
        def cell(name, y=20):
            return dict(name=name, kind="Text", enabled=True, box=[1, y, 40, 16])

        item = cell(self.wav.name)
        self.assertTrue(soundchoice._dropped([item, cell(str(self.wav.parent))], self.wav))
        self.assertTrue(soundchoice._dropped([cell(str(self.wav))], self.wav))
        for rows in ([item], [item, cell(str(self.wav.parent), 42)],
                     [cell(str(self.source))], [cell(str(self.wav)), cell("second.wav")]):
            self.assertFalse(soundchoice._dropped(rows, self.wav))

    def test_send_once_then_require_feedback(self):
        for endpoint, reply in (("relay.active", None), ("win32gui.GetWindowLong", 0x10),
                                ("win32gui.IsWindowEnabled", True), ("win32gui.GetParent", 0),
                                ("ensemble.target", 7), ("time.sleep", None)):
            self.enterContext(patch(endpoint, return_value=reply))
        bridge = Mock()
        bridge.call.return_value = {"rows": []}
        probe = {}
        with patch.object(soundchoice, "_post_drop") as send:
            for _ in range(2):
                self.assertFalse(soundchoice.drop_audio(None, 7, bridge, self.wav, probe))
            send.assert_called_once_with(7, self.wav)
        self.assertFalse(probe["import"].get("path_verified"))

    def test_channel_order_and_all_byte_values(self):
        for channels in (1, 2):
            with self.subTest(channels=channels):
                for path in self.wav, self.source:
                    with wave.open(str(path), "wb") as f:
                        f.setparams((channels, 2, 44100, 0, "NONE", ""))
                        f.writeframes(bytes(range(256)) * 5 + b"\x00\x80" * channels)
                before = self.source.read_bytes()
                png = pcmroute.stage_raster(self.wav, self.directory / str(channels))
                with Image.open(png) as image:
                    rotated = image.transpose(Image.Transpose.ROTATE_180)
                rotated.save(png)
                event = dict(actions=["half turn", "Save"])
                pcmroute.finish_raster(self.wav, png, event)
                self.assertTrue(event["samples_verified"])
                self.assertTrue(proof.audio_matches(self.source, self.wav, ["reverse"]))
                self.assertEqual(before, self.source.read_bytes())

    def test_no_commit_on_empty_action_or_bad_pixels_or_wrong_binding(self):
        png = pcmroute.stage_raster(self.wav, self.directory / "work")
        with Image.open(png) as image:
            rotated = image.transpose(Image.Transpose.ROTATE_180)
        rotated.save(png)
        with self.assertRaises(ValueError):
            pcmroute.finish_raster(self.wav, png, {})
        r, g, b = rotated.getpixel((0, 0))
        rotated.putpixel((0, 0), (r ^ 1, g, b))
        rotated.save(png)
        with self.assertRaises(ValueError):
            pcmroute.finish_raster(self.wav, png, dict(actions=["Save"]))
        rotated.transpose(Image.Transpose.ROTATE_180).save(png.parent.parent / "inputs" / png.name)
        with self.assertRaises(ValueError):
            pcmroute.finish_raster(self.wav, png, dict(actions=["Save"]))
        self.assertEqual(self.wav.read_bytes(), self.source.read_bytes())

    def test_unsafe_workspace_and_stale_audio_refused(self):
        with tempfile.TemporaryDirectory() as root, self.assertRaises(ValueError):
            pcmroute.stage_raster(self.wav, Path(root).resolve())
        self.wav.write_bytes(self.wav.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            pcmroute.stage_raster(self.wav, self.directory / "stale")
