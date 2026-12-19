"""Grounded audio commands, document identity and parameter readback."""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import soundchoice


def row(kind, name, **kwargs):
    return dict(kind=kind, name=name, enabled=True, **kwargs)


class SoundChoiceTests(unittest.TestCase):
    def setUp(self):
        self.status = ["48 000 Гц · 16 бит · Стерео · 0:00:01.100", "52 800 сэмплов"]
        self.state = dict(view="editor", text=self.status, items={
            "a": "MenuItem Обработка @310,12", "b": "MenuItem Файл @130,12"})
        self.path = Path("trial.wav")
        self.fields = [
            row("ComboBox", "Формат", text="WAV", expandState="Collapsed"),
            row("ComboBox", "Качество", text="16 бит", expandState="Collapsed"),
            row("Edit", "", text=str(self.path), write=True),
        ]

    def test_infer_only_primitive_commands_on_fresh_matching_surface(self):
        for op in ("reverse", "invert"):
            self.assertTrue(soundchoice.propose(self.state, [op], []))
        for ops in ([], ["swap"], ["reverse", "invert"]):
            self.assertFalse(soundchoice.propose(self.state, ops, []))
        self.assertFalse(soundchoice.propose(self.state, ["reverse"], [{}]))
        self.assertFalse(soundchoice.propose(dict(self.state, text=self.status[:1]), ["reverse"], []))
        self.assertFalse(soundchoice.propose(dict(self.state, view="popup"), ["reverse"], []))
        self.state["items"]["c"] = "MenuItem Файл @342,47"
        self.assertFalse(soundchoice.propose(self.state, ["reverse"], []))

    def test_document_requires_matching_tab_format_and_exact_sample_count(self):
        rows = [row("Text", s) for s in self.status] + [row("TabItem", "trial.wav")]
        meta = dict(rate=48000, frames=52800, bits=16, channels=2)
        self.assertTrue(soundchoice._document(rows, "trial.wav", meta, False))
        for key in meta:
            self.assertFalse(soundchoice._document(rows, "trial.wav", dict(meta, **{key: 1}), False))
        self.assertFalse(soundchoice._document(rows, "trial.wav", meta, True))
        rows[-1]["name"] += " •"
        self.assertTrue(soundchoice._document(rows, "trial.wav", meta, True))
        self.assertFalse(soundchoice._document(rows + rows[-1:], "trial.wav", meta, True))

    def test_pick_depth_by_value_not_index_and_require_current_selection(self):
        original = row("ListItem", "16 бит", selected=True)
        wide = row("ListItem", "24 бит", selected=False)
        choices = [wide, row("ListItem", "32 бит", selected=False), original]
        self.assertIs(soundchoice._option(choices, "16 бит"), wide)
        for bad in (choices[:-1], choices + [wide], choices + [original],
                    [original, dict(wide, enabled=False)], [original, dict(wide, name="124 бит")]):
            with self.assertRaises(ValueError):
                soundchoice._option(bad, "16 бит")

    def test_never_accept_changed_format_path_or_missing_readback(self):
        self.assertIs(soundchoice._field(self.fields, self.path, "16 бит"), self.fields[2])
        for index, change in [(0, dict(text="MP3")), (1, dict(text="24 бит")),
                              (1, dict(expandState="Expanded")), (2, dict(text="other.wav")),
                              (2, dict(write=False))]:
            rows = [dict(r) for r in self.fields]
            rows[index].update(change)
            with self.assertRaises(ValueError):
                soundchoice._field(rows, self.path, "16 бит")

    def test_reject_missing_ambiguous_or_disabled_commands(self):
        cmd = row("MenuItem", "Reverse")
        for rows in ([], [cmd, cmd], [dict(cmd, enabled=False)], [dict(cmd, name="Reverse selected")]):
            with self.assertRaises(ValueError):
                soundchoice._one(rows, "MenuItem", soundchoice._OPS["reverse"])

    def test_live_region_commands_include_disabled_effects_but_require_unique_ids(self):
        menu = [("Page > Select All", 1, True), ("File > Save", 2, False),
                ("Edit > Channel Swap", 3, False), ("Edit > Invert", 4, False),
                ("Edit > Plugins > Reverse", 5, True), ("Edit > Select All Files", 6, True)]
        commands = soundchoice._commands(menu)
        self.assertEqual(set(commands), {"select", "save", "swap", "invert"})
        self.assertFalse(commands["swap"][2])
        self.assertNotIn("swap", soundchoice._commands(menu + [("Edit > Swap Channels", 7, True)]))
        self.assertNotIn("save", soundchoice._commands(menu + [("Edit > Cut", 2, True)]))

    def test_menu_probe_requires_current_copy_and_matching_audio_metadata(self):
        path = Path("delivery") / self.path
        proc = Mock(args=[Path("editor.exe"), path])
        proc.poll.return_value = None
        app = (path.name, proc, 7)
        menu = [("Edit > Select All", 1, True), ("File > Save", 2, False), ("Process > Reverse", 3, False)]
        with (patch.object(soundchoice.roam, "private_desktop"),
              patch.object(soundchoice.roam, "handles", return_value=[7]) as handles,
              patch.object(soundchoice.roam, "menus", return_value=menu),
              patch.object(soundchoice.gui, "GetMenu", return_value=1),
              patch.object(soundchoice.gui, "GetWindowText") as title,
              patch.object(soundchoice.proof, "audio_info", return_value=dict(rate=44100, bits=16))):
            title.return_value = "trial.wav (44100.0 Hz 16 Bits/Sample)"
            self.assertEqual(soundchoice.native_effects(app, path), ["reverse"])
            for caption in ("btrial.wav", "trial.wav *", "trial.wav (48000 Hz 16 bit)",
                            "trial.wav (44100 Hz 24 bit)", "trial.wav (unrelated)"):
                title.return_value = caption
                self.assertEqual(soundchoice.native_effects(app, path), [])
            title.return_value = "trial.wav"
            handles.return_value = [8, 7]
            self.assertEqual(soundchoice.native_effects(app, path), [])
            handles.return_value = [7]
            proc.args = [Path("editor.exe"), self.path]
            self.assertEqual(soundchoice.native_effects(app, path), [])
