import tempfile
import unittest
import wave
from pathlib import Path

import proof
import trackview


class TrackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "tone.wav"
        with wave.open(str(self.path), "wb") as f:
            f.setparams((2, 2, 8000, 0, "NONE", ""))
            f.writeframes(b"\0" * 4 * 2002)
        self.rows = [dict(kind="Text", enabled=True, name=s, box=[11, 11, 28, 14])
                     for s in ("tone", "Timeline", "Stereo, 8000 Hz, 32-bit float", "Actual Rate: 8000")]
        self.rows.extend(dict(kind="Button", enabled=True, name=s, box=[10, 10, 80, 16])
                         for s in ("tone", "Close track"))

    def test_only_single_named_track_and_exact_source_clock(self):
        self.assertTrue(trackview.single_track(self.rows, self.path))
        for row in self.rows:
            self.assertFalse(trackview.single_track([r for r in self.rows if r is not row], self.path))
        for row in [self.rows[0], self.rows[-1], self.rows[2]]:
            self.assertFalse(trackview.single_track(self.rows + [row], self.path))
        for label in ("Mono, 8000 Hz, 32-bit float", "Stereo, 44100 Hz, 32-bit float"):
            self.rows[2]["name"] = label
            self.assertFalse(trackview.single_track(self.rows, self.path))

    def test_displaced_filename_and_duplicate_command(self):
        self.rows[0]["box"][0] = 95
        self.assertFalse(trackview.single_track(self.rows, self.path))
        with self.assertRaises(ValueError):
            trackview._unique(self.rows + self.rows, "Button", "tone")

    def test_selection_covers_entire_recording(self):
        info = proof.audio_info(self.path)
        for start, length, accepted in [(0, 250, True), (1, 250, False), (0, 247, False)]:
            text = f"START   00:00:00.{start:03d}\nLENGTH  00:00:00.{length:03d}"
            row = dict(kind="Text", enabled=True, name=text)
            self.assertEqual(trackview._selected([row], info), accepted)
            self.assertFalse(trackview._selected([row, row], info))

    def test_export_never_overwrites_an_existing_file(self):
        folder = self.root / "local" / "Music"
        folder.mkdir(parents=True)
        trackview._fresh(folder)
        (folder / "tone.wav").touch()
        with self.assertRaises(ValueError):
            trackview._fresh(folder)

    def test_direct_commands_precede_semantic_submenus(self):
        groups = [dict(kind="MenuItem", enabled=True, invoke=False, name=s)
                  for s in ("Special", "Open", "Polarity", "Time", "Transform")]
        self.assertEqual(trackview._routes(groups, "invert"), ([], ["Polarity", "Transform", "Special"]))
        self.assertEqual(trackview._routes(groups, "reverse"), ([], ["Time", "Transform", "Special"]))
        groups.append(dict(kind="MenuItem", enabled=True, invoke=True, name="Invert"))
        self.assertEqual(trackview._routes(groups, "invert"), (["Invert"], []))
