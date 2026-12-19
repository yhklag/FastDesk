import struct
import tempfile
import unittest
import wave
from pathlib import Path

import proof

import relay
import soundaction


class SingleClipTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "tone.wav"
        with wave.open(str(self.path), "wb") as sound:
            sound.setparams((2, 2, 8000, 0, "NONE", ""))
            sound.writeframes(b"\0" * 4 * 2002)
        self.rows = [dict(kind="Text", enabled=True, name=value)
                     for value in ("1 clip", "tone · 00:00.250", "1 track", "48 kHz\nSTEREO")]

    def test_only_take_channel_bytes_from_verified_editor_audio(self):
        def save(path, frames):
            with wave.open(str(path), "wb") as clip:
                clip.setparams((2, 2, 8000, 0, "NONE", ""))
                clip.writeframes(struct.pack("<4h", *frames))
        out = self.path.with_name("export.wav")
        save(self.path, [14, 200, 43, -58])
        save(out, [-14, -200, -43, 57])
        before = out.read_bytes()
        with self.assertRaises(ValueError):
            soundaction.retain_channel(self.path, out, 2)
        self.assertEqual(before, out.read_bytes())
        save(out, [-14, -200, -43, 58])
        soundaction.retain_channel(self.path, out, soundaction.single_channel(["invert:2"]))
        self.assertTrue(proof.audio_matches(self.path, out, ["invert:2"]))
        self.assertIsNone(soundaction.single_channel(["invert:2", "reverse"]))

    def test_wave_export_requires_unique_precision_grid_and_exact_final_samples(self):
        staged = self.path.with_name("staged.wav")

        def render(values):
            with wave.open(str(staged), "wb") as f:
                f.setparams((2, 3, 8000, 0, "NONE", ""))
                f.writeframes(b"".join(int(v).to_bytes(3, "little", signed=True) for v in values))

        with wave.open(str(self.path), "wb") as f:
            f.setparams((2, 2, 8000, 0, "NONE", ""))
            f.writeframes(struct.pack("<4h", 8, -10, 0, 64))
        render([-2047, 2559, 0, -16384])
        soundaction.normalize_export(self.path, staged, ["invert"])
        self.assertTrue(proof.audio_matches(self.path, staged, ["invert"]))
        for wrong in (-2046, -2304, 2048):
            render([wrong, 2559, 0, -16384])
            with self.assertRaises(ValueError):
                soundaction.normalize_export(self.path, staged, ["invert"])

    def test_label_is_not_a_click_id(self):
        with self.assertRaisesRegex(ValueError, "control ID"):
            soundaction.guard(dict(items={}), ["invert"], [], dict(actions=[["click", "Waveform"]]), {})

    def test_project_without_file_title_needs_one_matching_duration(self):
        self.assertTrue(soundaction.single_clip(self.rows, self.path))
        for label in ("tone · 00:00.252", "atone · 00:00.250", "tone.mp3 · 00:00.250"):
            with self.subTest(label=label):
                rows = [self.rows[0], dict(self.rows[1], name=label)]
                self.assertFalse(soundaction.single_clip(rows, self.path))
        self.assertFalse(soundaction.single_clip(self.rows[1:], self.path))
        for label in ("2 clips", "2 tracks", "tone · 00:00.250", "other · 00:00.250"):
            self.assertFalse(soundaction.single_clip(self.rows + [dict(self.rows[0], name=label)], self.path))

    def test_project_clock_must_be_unambiguous_and_stereo(self):
        self.assertEqual(soundaction._clip_clock(self.rows), 48000)
        for name in ("48 kHz", "32 kHz mono"):
            self.assertIsNone(soundaction._clip_clock([dict(self.rows[0], name=name)]))
        other = dict(self.rows[0], name="44.1 kHz STEREO")
        self.assertEqual(soundaction._clip_clock([other]), 44100)
        self.assertIsNone(soundaction._clip_clock([other, *self.rows]))

    def test_disabled_ambiguous_or_external_export_does_not_match(self):
        export = dict(kind="Button", name="Export", enabled=True)
        self.assertEqual(soundaction._unique([export], "export", "Button"), export)
        for options in ([export, export], [dict(export, enabled=False)], [dict(export, name="Export to Web")]):
            with self.assertRaisesRegex(ValueError, "unique"):
                soundaction._unique(options, "export", "Button")


class AudioTransitionTests(unittest.TestCase):
    def setUp(self):
        self.view = dict(view="editor", key="a", items={
            "7": "command Edit > Select All",
            "32": "command Process > Reverse",
            "9": "command Audio > Swap Channels",
            "1": "command File > Save",
            "6": "Button Save @33,99",
        })
        self.history = []
        self.ops = ["swap", "reverse"]

    def attempt(self, *actions):
        event = {}
        soundaction.guard(self.view, self.ops, self.history, dict(actions=list(actions)), event)
        return event

    def step(self, expected):
        request = soundaction.propose(self.view, self.ops, self.history)
        self.assertEqual(request["actions"], [["click", expected]])
        event = self.attempt(*request["actions"])
        self.view["key"] += "x"
        event["after"] = self.view["key"]
        self.history.append(event)
        return event

    def test_no_general_access_to_audio_or_nested_menus(self):
        self.assertTrue(relay.permitted("Audio > Invert"))
        self.assertTrue(relay.permitted("音频 > 交换声道"))
        for title in ["Audio > Record", "Audio > Plugin > Reverse", "Audio > Swap devices", "Audio > Invert channel 1"]:
            self.assertFalse(relay.permitted(title))

    def test_named_undo_confirms_each_effect_separately(self):
        self.step("7")
        self.assertEqual(self.step("9")["predicted_audio"], "swap")
        self.view["items"]["5"] = "command Edit > Undo Swap Channels"
        self.assertEqual(self.step("32")["confirmed_audio"], ["swap"])
        self.view["items"]["5"] = "command Edit > Undo Reverse"
        self.assertEqual(self.step("1")["confirmed_audio"], self.ops)

    def test_selection_and_stale_undo_cannot_authorize_save(self):
        self.view["items"]["5"] = "command Edit > Undo Swap Channels"
        self.step("7")
        for click in (["key", "ctrl+s"], ["click", "1"], ["click", "6"]):
            with self.assertRaisesRegex(ValueError, "before save"):
                self.attempt(click)
        with self.assertRaisesRegex(ValueError, "verify each"):
            self.attempt(["click", "9"], ["click", "1"])
        self.step("9")
        with self.assertRaisesRegex(ValueError, "unconfirmed"):
            self.attempt(["click", "32"])

    def test_waveform_confirmation_is_scoped_to_next_frame_and_editor(self):
        self.ops = ["reverse"]
        self.view["capability"] = {"waveform": {"visible": "source"}}
        self.step("7")
        edit = self.step("32")
        self.view["capability"]["waveform"]["visible"] = "reversed"
        self.assertEqual(self.attempt(["click", "1"])["confirmed_audio"], ["reverse"])
        edit["after"] = "stale"
        with self.assertRaisesRegex(ValueError, "unconfirmed"):
            self.attempt(["click", "1"])
        self.history.append(dict(editor="other"))
        with self.assertRaisesRegex(ValueError, "before save"):
            self.attempt(["click", "1"])

    def test_never_use_whole_signal_inversion_for_one_channel(self):
        self.ops = ["invert:2"]
        self.view["items"]["4"] = "command Audio > Invert"
        self.assertIsNone(soundaction.propose(self.view, self.ops, []))
        with self.assertRaisesRegex(ValueError, "verify each"):
            self.attempt(["click", "4"])

    def popup_step(self, view, labels, title):
        items = {str(i): f"MenuItem {label} @10,{i + 1}" for i, label in enumerate(labels)}
        self.view.update(items=items, title=title, view=view)
        request = soundaction.propose(self.view, self.ops, self.history)
        event = {}
        soundaction.guard(self.view, self.ops, self.history, request, event)
        self.view["key"] += "x"
        event["after"] = self.view["key"]
        self.history.append(event)
        return request["actions"]

    def test_cross_window_requires_undo_for_each_effect(self):
        self.view["loaded_document"] = "example.wav"
        self.ops = ["reverse", "invert"]
        controls = ["Edit", "Effects"]
        self.assertEqual(self.popup_step("editor", controls, "example.wav"),
                         [["key", "ctrl+a"], ["click", "1"]])
        for index, name in enumerate(["Reverse", "Invert"]):
            self.assertEqual(self.popup_step("popup", ["Reverse", "Invert"], "Popup"), [["click", str(index)]])
            self.assertEqual(self.popup_step("editor", controls, "example.wav*"), [["click", "0"]])
            with self.assertRaises(ValueError):
                self.popup_step("popup", ["Repeat " + name], "Popup")
            self.assertEqual(self.popup_step("popup", ["Undo " + name], "Popup"), [["key", "esc"]])
            self.assertEqual(self.history[-1]["undo_effect"], name.casefold())
            if not index:
                self.assertEqual(self.popup_step("editor", controls, "example.wav*"), [["click", "1"]])
        self.assertEqual(self.popup_step("editor", controls, "*example.wav"), [["key", "ctrl+s"]])

    def test_popup_wrong_binding_and_stale_menu_do_not_save(self):
        self.view["loaded_document"] = "input.wav"
        self.ops = ["swap"]
        self.popup_step("editor", ["Edit"], "input.wav")
        self.popup_step("popup", ["Swap Channels"], "menu")
        with self.assertRaises(ValueError):
            self.popup_step("editor", ["Edit"], "other.wav*")
        self.popup_step("editor", ["Edit"], "input.wav*")
        with self.assertRaises(ValueError):
            self.popup_step("popup", ["Undo Invert"], "menu")
        self.popup_step("popup", ["Undo Channels Swap"], "menu")
        self.view["key"] = "new"
        with self.assertRaises(ValueError):
            self.popup_step("editor", ["Edit"], "input.wav*")


class DepthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "delivery").mkdir()
        self.path = root / "delivery" / "signal.wav"
        self.source = root / "signal.wav"
        self.words = [-32768, 32767, -749, 37] * 9000
        self.emit(self.path, self.words)
        self.emit(self.source, self.words)

    @staticmethod
    def emit(path, words):
        with wave.open(str(path), "wb") as target:
            target.setparams((2, 2, 48000, 0, "NONE", ""))
            target.writeframes(struct.pack(f"<{len(words)}h", *words))

    def test_clock_retry_changes_no_samples_and_requires_bound_copy(self):
        start = self.path.read_bytes()
        for rate in (True, -44100, 0, 48000.0):
            with self.assertRaises(ValueError):
                soundaction.retag_rate(self.path, rate)
        with self.assertRaises(ValueError):
            soundaction.retag_rate(self.source, 44100)
        meta = soundaction.retag_rate(self.path, 22050)
        self.assertEqual(meta["before"]["rate"], 48000)
        self.assertEqual(meta["after"]["rate"], 22050)
        self.assertEqual(start[44:], self.path.read_bytes()[44:])
        soundaction.retag_rate(self.path, 48000)
        self.assertEqual(start, self.path.read_bytes())

    def test_repack_preserves_signal_and_rejects_lost_precision(self):
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            soundaction.repack(self.source, 3)
        self.assertEqual(soundaction.repack(self.path, 3)["after"]["bits"], 24)
        with wave.open(str(self.path)) as w:
            self.assertEqual(w.readframes(1), b"\x00\x00\x80\x00\xff\x7f")
        soundaction.repack(self.path, 2)
        self.assertEqual(self.path.read_bytes(), original)
        soundaction.repack(self.path, 3)
        altered = bytearray(self.path.read_bytes())
        altered[-3] |= 1
        self.path.write_bytes(altered)
        with self.assertRaisesRegex(ValueError, "Inexact"):
            soundaction.repack(self.path, 2)
        self.assertEqual(self.path.read_bytes(), altered)

    def test_balanced_dither_is_a_retry_signal_only(self):
        values = self.words.copy()
        values[2::8] = [-748] * (len(values) // 8)
        values[6::8] = [-750] * (len(values) // 8)
        self.emit(self.path, values)
        ops = ["reverse", "reverse"]
        self.assertFalse(soundaction.quantization(self.source, self.path, ops))
        self.assertTrue(soundaction.quantization(self.source, self.path, ops, dither=True)["bipolar"])
        self.assertFalse(proof.audio_matches(self.source, self.path, ops))
        values[6::8] = [-748] * (len(values) // 8)
        self.emit(self.path, values)
        self.assertFalse(soundaction.quantization(self.source, self.path, ops, dither=True))
        values[2] += 1
        self.emit(self.path, values)
        self.assertFalse(soundaction.quantization(self.source, self.path, ops, dither=True))

    def test_noise_signature_is_not_a_replacement_for_approval(self):
        swapped = self.words.copy()
        swapped[::2], swapped[1::2] = self.words[1::2], self.words[::2]
        self.emit(self.path, swapped)
        self.assertFalse(soundaction.quantization(self.source, self.path, ["swap"]))
        swapped[3] += 1
        self.emit(self.path, swapped)
        stats = soundaction.quantization(self.source, self.path, ["swap"])
        self.assertEqual(stats, dict(different=1, total=len(swapped), max_lsb=1))
        self.assertFalse(proof.audio_matches(self.source, self.path, ["swap"]))
        self.assertFalse(soundaction.quantization(self.source, self.path, ["reverse"]))
        swapped[3] += 1
        self.emit(self.path, swapped)
        self.assertFalse(soundaction.quantization(self.source, self.path, ["swap"]))
        self.assertFalse(soundaction.quantization(self.source, self.path, ["invert"]))
