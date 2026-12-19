import unittest

import relay
import soundaction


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
