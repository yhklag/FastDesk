"""Audio menus, scrolling and lossless clip receipts on synthetic local states."""

import struct
import tempfile
import unittest
from pathlib import Path

import miximport


class ClipTests(unittest.TestCase):
    @staticmethod
    def row(kind, name, box=(), help="", enabled=True):
        return dict(kind=kind, name=name, box=box, help=help, enabled=enabled)

    def test_strip_requires_adjacent_time_surface_and_unambiguous_labels(self):
        rows = [self.row("Custom", "", (0, 0, 185, 64)), self.row("Edit", "voice", (20, 4, 65, 18)),
                self.row("Button", "M", (86, 5, 16, 18)), self.row("Button", "Solo", (110, 5, 16, 18)),
                self.row("Custom", "", (186, 0, 520, 245))]
        self.assertEqual(miximport._clip(rows, "voice"), (198, 45))
        self.assertIsNone(miximport._clip(rows[:-1], "voice"))
        self.assertIsNone(miximport._clip(rows, "other"))
        self.assertIsNone(miximport._clip(rows + [rows[1]], "voice"))
        self.assertIsNone(miximport._clip(rows + [self.row("Pane", "", (187, 0, 480, 200))], "voice"))

    def test_wrong_file_clip_duration_and_rate_do_not_bind(self):
        clip = self.row("Text", "a  /  a.wav   WAV, 48.0 kHz, 16-bit, stereo  0:02.50")
        info = dict(channels=2, bits=16, frames=120000, rate=48000)
        self.assertTrue(miximport._details([clip], Path("a.wav"), info))
        for bad in (dict(info, rate=24000), dict(info, frames=100000), dict(info, channels=1)):
            self.assertFalse(miximport._details([clip], Path("a.wav"), bad))
        self.assertFalse(miximport._details([clip, clip], Path("a.wav"), info))
        self.assertFalse(miximport._details([clip], Path("other.wav"), info))

    def test_propose_from_available_commands(self):
        group = self.row("Button", "Effects", help="Apply a filter or swap channels")
        direct = self.row("Button", "Swap channels")
        fit = self.row("Button", "Fit", help="Show whole clip. Double-click selects it all")
        off = self.row("Button", "Invert", enabled=False)
        self.assertEqual(miximport._proposal([group], ["swap"]), ("group", "swap", group))
        self.assertEqual(miximport._proposal([direct], ["swap"]), ("direct", "swap", direct))
        self.assertEqual(miximport._proposal([fit, off], ["invert"]), ("select", None, fit))
        for items in ([direct, direct], [group, group], [fit, off], [self.row("Button", "Delete")]):
            with self.assertRaises(ValueError):
                miximport._proposal(items, ["swap"])

    def test_read_only_exact_float_render(self):
        def pack(value):
            return (b"RIFF" + struct.pack("<I", 44) + b"WAVEfmt " +
                    struct.pack("<IHHIIHH", 16, 3, 2, 48000, 384000, 8, 32) +
                    b"data" + struct.pack("<Iff", 8, value, -0.5))
        info = dict(rate=48000, frames=1)
        self.assertEqual(miximport._float_pcm(pack(0.25), info), struct.pack("<hh", 8192, -16384))
        for blob in (pack(.1), pack(1.0), pack(float("nan")), pack(.25)[:-1]):
            with self.assertRaises(ValueError):
                miximport._float_pcm(blob, info)
        with self.assertRaises(ValueError):
            miximport._float_pcm(pack(.25), dict(info, rate=44100))

    def test_render_may_replace_file_in_place(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            p = folder / "clip.wav"
            p.write_bytes(b"before")
            previous = miximport._renders(folder)
            p.write_bytes(b"after")
            self.assertEqual(set(previous), miximport._files(folder))
            self.assertNotEqual(previous, miximport._renders(folder))

    def test_clip_workspace_rejects_shared_file(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            a = folder / "side.wav"
            a.write_bytes(b"wav")
            self.assertEqual(miximport._files(folder), {a})
            (folder / "copy.wav").hardlink_to(a)
            with self.assertRaises(ValueError):
                miximport._files(folder)
