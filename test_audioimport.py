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

    def _saved_raster(self):
        png = pcmroute.stage_raster(self.wav, self.directory / "work")
        original = pcmroute._digest(png).hex()
        with Image.open(png) as image:
            image.transpose(Image.Transpose.ROTATE_180).save(png)
        receipt = dict(actions=["Half", "Save"], helper="editor", window=png.name, pixels_verified=True,
                       source_digest=original, saved_digest=pcmroute._digest(png).hex(), method="native_canvas",
                       source_verified=True, predicted=["half"], observed=["half"], written=True,
                       save_verified=True, stable_reads=2)
        return png, dict(actions=receipt["actions"].copy(), window=self.wav.name, matched="pcm_raster",
                         audio_source_digest=pcmroute._digest(self.source).hex(), raster=receipt)

    def test_identical_pixels_cannot_replace_recorded_save(self):
        from PIL.PngImagePlugin import PngInfo

        png, event = self._saved_raster()
        info = PngInfo()
        info.add_text("note", "later save")
        with Image.open(png) as image:
            newer = image.copy()
        newer.save(png, pnginfo=info)
        self.assertTrue(proof.image_matches(png.parent.parent / "inputs" / png.name, png, ["half"]))
        self.assertNotEqual(event["raster"]["saved_digest"], pcmroute._digest(png).hex())
        with self.assertRaises(ValueError):
            pcmroute.finish_raster(self.wav, png, event)
        self.assertEqual(self.wav.read_bytes(), self.source.read_bytes())
        self.assertNotIn("written", event)

    def test_wrong_sample_after_proof_is_never_installed(self):
        png, event = self._saved_raster()
        verify = proof.audio_matches

        def drift(src, candidate, ops):
            valid = verify(src, candidate, ops)
            self.assertTrue(valid)
            changed = bytearray(candidate.read_bytes())
            changed[-1] ^= 1
            candidate.write_bytes(changed)
            return valid

        with patch.object(proof, "audio_matches", drift), self.assertRaises(ValueError):
            pcmroute.finish_raster(self.wav, png, event)
        self.assertEqual(self.wav.read_bytes(), self.source.read_bytes())
        self.assertNotIn("written", event)

    def test_reject_source_change_during_proof(self):
        png, event = self._saved_raster()
        source = png.parent.parent / "inputs" / png.name
        verify = proof.audio_matches

        def drift(*args):
            valid = verify(*args)
            source.write_bytes(source.read_bytes() + b"!")
            return valid

        with patch.object(proof, "audio_matches", drift), self.assertRaises(ValueError):
            pcmroute.finish_raster(self.wav, png, event)
        self.assertEqual(self.wav.read_bytes(), self.source.read_bytes())

    def test_success_needs_destination_readback(self):
        png, event = self._saved_raster()
        with patch.object(pcmroute.os, "replace", return_value=None), self.assertRaises(ValueError):
            pcmroute.finish_raster(self.wav, png, event)
        self.assertNotIn("written", event)

    def test_reject_incomplete_or_conflicting_receipts(self):
        png, event = self._saved_raster()
        for change in (dict(helper=""), dict(actions=[]), dict(window="wrong"), dict(saved_digest=None),
                       dict(source_digest="changed"), dict(pixels_verified=False), dict(predicted=["cw"]),
                       dict(observed=[]), dict(stable_reads=1), dict(save_verified=False), dict(error="lost")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                pcmroute.finish_raster(self.wav, png, dict(event, raster=dict(event["raster"], **change)))
        for change in (dict(window="other.wav"), dict(audio_source_digest="new"), dict(raster=None)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                pcmroute.finish_raster(self.wav, png, dict(event, **change))
        self.assertEqual(self.wav.read_bytes(), self.source.read_bytes())

    def test_locked_reader_retries_proven_candidate_once(self):
        png, event = self._saved_raster()
        replace = pcmroute.os.replace
        attempts = []
        release = Mock()

        def locked(candidate, path):
            attempts.append(candidate)
            if len(attempts) == 1:
                raise PermissionError(13, "busy", str(candidate), None, str(path))
            replace(candidate, path)

        with patch.object(pcmroute.os, "replace", locked), patch.object(
                proof, "audio_matches", wraps=proof.audio_matches) as verify:
            pcmroute.finish_raster(self.wav, png, event, release_reader=release)
            verify.assert_called_once()
        self.assertEqual(attempts, [attempts[0]] * 2)
        release.assert_called_once()
        self.assertEqual(event["saved_audio_digest"], pcmroute._digest(self.wav).hex())
        self.assertTrue(event["released_reader"])

    def test_no_retry_if_reader_changes_stage_or_error_is_unrelated(self):
        png, event = self._saved_raster()
        for target in (self.source, self.wav):
            release = Mock(side_effect=lambda: png.write_bytes(png.read_bytes() + b"!"))
            error = PermissionError(13, "busy", "candidate", None, str(target))
            with patch.object(pcmroute.os, "replace", side_effect=error) as replace, self.assertRaises(
                    ValueError if target == self.wav else PermissionError):
                pcmroute.finish_raster(self.wav, png, event, release_reader=release)
            replace.assert_called_once()
            self.assertEqual(release.call_count, int(target == self.wav))
            self.assertNotIn("written", event)
        self.assertEqual(self.wav.read_bytes(), self.source.read_bytes())

    def test_single_wrong_sample_at_block_edges_fails(self):
        data = bytes(range(256)) * 257
        for op in ("reverse", "swap"):
            for size in (16383, 16384, 16385):
                for path in self.wav, self.source:
                    with wave.open(str(path), "wb") as f:
                        f.setparams((2, 2, 44100, 0, "NONE", ""))
                        f.writeframes(data[:size * 4])
                png = pcmroute.stage_raster(self.wav, self.directory / f"{op}-{size}", op)
                with Image.open(png) as image:
                    image.transpose(Image.Transpose.ROTATE_180).save(png)
                pcmroute.finish_raster(self.wav, png, dict(actions=["Save"]), op)
                self.assertTrue(proof.audio_matches(self.source, self.wav, [op]))
                wrong = bytearray(self.wav.read_bytes())
                wrong[-1] ^= 1
                self.wav.write_bytes(wrong)
                self.assertFalse(proof.audio_matches(self.source, self.wav, [op]))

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
