"""Local verification of media constraints. No network or desktop interaction."""

import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import proof


def write_wave(path, frames, width=2, rate=22050):
    with wave.open(str(path), "wb") as f:
        f.setparams((len(frames[0]), width, rate, 0, "NONE", ""))
        f.writeframes(b"".join((v + (128 if width == 1 else 0)).to_bytes(width, "little", signed=width != 1)
                               for frame in frames for v in frame))


class MediaProofTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.src, self.dst = Path(root.name) / "raw.wav", Path(root.name) / "done.wav"

    def test_reverse_is_frame_order_across_blocks(self):
        rows = [(i - 100, -i, i + 12) for i in range(16387)]
        write_wave(self.src, rows)
        write_wave(self.dst, rows[::-1])
        self.assertTrue(proof.audio_matches(self.src, self.dst, ["reverse"]))
        rows[1] = (0, 0, 0)
        write_wave(self.dst, rows[::-1])
        self.assertFalse(proof.audio_matches(self.src, self.dst, ["reverse"]))

    def test_signed_and_unsigned_pcm_and_channel_order(self):
        rows = [(17, -45), (-7, 0), (2, 3)]
        for width in (1, 2, 3, 4):
            with self.subTest(width=width):
                write_wave(self.src, rows, width)
                write_wave(self.dst, [(-3, 2), (0, -7), (45, 17)], width)
                self.assertTrue(proof.audio_matches(self.src, self.dst, ["reverse", "swap", "invert:1"]))
                self.assertFalse(proof.audio_matches(self.src, self.dst, ["invert:1", "swap", "reverse"]))
                write_wave(self.dst, [(-17, 45), (7, 0), (-2, -3)], width)
                self.assertTrue(proof.audio_matches(self.src, self.dst, ["invert"]))

    def test_invalid_or_lossy_inputs_are_rejected(self):
        write_wave(self.src, [(-32768,), (0,)])
        for candidate in ([(32767,), (0,)], [(-32768,), (0,)]):
            write_wave(self.dst, candidate)
            self.assertFalse(proof.audio_matches(self.src, self.dst, ["invert"]))
        for bad in ([], ["swap"], ["invert:0"], ["invert:2"], ["exec"], ["reverse"] * 5):
            self.assertFalse(proof.audio_matches(self.src, self.src, bad))
        write_wave(self.dst, [(0,), (-32768,)], rate=11025)
        self.assertFalse(proof.audio_matches(self.src, self.dst, ["reverse"]))
        self.src.write_bytes(self.src.read_bytes()[:-1])
        self.assertIsNone(proof.audio_info(self.src))
        self.dst.write_bytes(b"not a wave")
        self.assertIsNone(proof.audio_info(self.dst))

    def test_conditional_media_metadata_and_pixel_check(self):
        p = self.src.with_suffix(".png")
        im = Image.new("RGBA", (9, 16), "green")
        im.putpixel((1, 0), (4, 3, 8, 111))
        im.save(p)
        write_wave(self.src, [(14999, 0), (3, 12)])
        sizes = proof.geometry(p.parent, [p.name, self.src.name])
        answer = dict(
            images={p.name: {"when": [self.src.name, "channels", "==", 2], "then": ["CCW"], "else": ["cw"]}},
            audio={self.src.name: {"when": [p.name, "width", ">", 10], "then": ["swap"], "else": ["reverse"]}},
        )
        with patch.object(proof.discovery, "decide", return_value=answer) as model:
            audit = proof.derive("goal", {}, sizes)
        self.assertEqual(model.call_args.args[1]["originals"][self.src.name],
                         dict(kind="audio", channels=2, bits=16, rate=22050, frames=2))
        self.assertNotIn("14999", str(model.call_args))
        self.assertEqual(audit["audio"], {self.src.name: ["reverse"]})
        self.assertEqual(audit["images"], {p.name: ["ccw"]})
        dst = self.dst.with_suffix(".png")
        im.transpose(Image.Transpose.ROTATE_90).save(dst)
        self.assertTrue(proof.image_matches(p, dst, audit["images"][p.name]))
        self.assertFalse(proof.image_matches(p, dst, ["rotate_cw"]))
        self.assertFalse(proof.image_matches(p, dst, ["unknown"]))

    def test_branch_evaluated_only_on_retained_rows_and_validated_type(self):
        text = {"source": ["item,status", "1,x", "2,y", "3,x"]}
        source = {"chart.png": dict(width=11, height=14)}
        answer = dict(
            filters={"source": {"header": 1, "and": [[1, "!=", "2"]]}},
            images={"chart.png": {"when": ["source", "all", 2, "==", "x"],
                                  "then": ["flip_horizontal"], "else": ["flip_vertical"]}},
        )
        with patch.object(proof.discovery, "decide", side_effect=[{"audio": {"chart.png": ["reverse"]}}, answer]):
            audit = proof.derive("goal", text, source)
        self.assertTrue(audit["branches"]["chart.png"]["met"])
        self.assertEqual(audit["images"]["chart.png"], ["mirror"])
        self.assertEqual(audit["retries"], 1)

    def test_compound_conditions_and_singleton_branch(self):
        sizes = {"a": dict(width=20, height=13), "b": dict(width=21, height=18)}
        when = ["and", ["a", "width", ">", "height"], ["b", "height", "<", "a", "width"]]
        branch = {"when": when, "then": ["ccw"], "else": ["mirror"]}
        answer = {"images": {"a": [branch], "b": branch}}
        with patch.object(proof.discovery, "decide", return_value=answer):
            self.assertEqual(proof.derive("", {}, sizes)["images"], {"a": ["ccw"], "b": ["ccw"]})
            sizes["b"]["height"] = 20
            self.assertEqual(proof.derive("", {}, sizes)["images"], {"a": ["mirror"], "b": ["mirror"]})
            when[0] = "or"
            self.assertEqual(proof.derive("", {}, sizes)["images"], {"a": ["ccw"], "b": ["ccw"]})

    def test_compound_condition_rejects_unknown_and_unbounded_operands(self):
        sizes = {"a": dict(width=20, height=13)}
        good = ["a", "width", ">", 0]
        nested = ["or", good, good]
        for bad in (["or", good, ["a", "height", "==", "other", "width"]],
                    ["or", good, ["a", "height", "==", "a", "missing"]],
                    ["and", *([good] * 5)], ["and", good, ["or", good, nested]]):
            branch = {"when": bad, "then": ["flip"], "else": ["mirror"]}
            with self.subTest(condition=bad), patch.object(proof.discovery, "decide",
                                                          return_value={"images": {"a": branch}}):
                with self.assertRaises(ValueError):
                    proof.derive("", {}, sizes)

    def test_grouped_headers_and_conditional_audio_on_complete_paragraphs(self):
        sizes = {"track": dict(kind="audio", channels=2)}
        for first, header, retained in (("name:X", 0, [4, 5]), ("name:", 1, [1, 2, 3, 4, 5])):
            text = {"cards": [first, "state:no", "", "name:Y", "state:yes"]}
            answer = {"filters": {"cards": {"header": 1 - header, "and": [[2, "==", "yes"]]}},
                      "audio": {"track": [{"when": ["cards", "all", 1, "==", "Y"],
                                           "then": ["swap"], "else": ["invert"]}]}}
            with self.subTest(header=header), patch.object(proof.discovery, "decide", return_value=answer):
                audit = proof.derive("", text, sizes)
                self.assertEqual(audit["keep"]["cards"], retained)
                self.assertEqual(audit["headers_adjusted"]["cards"]["detected"], header)
                self.assertEqual(audit["audio"]["track"], ["swap"])


if __name__ == "__main__":
    unittest.main()
