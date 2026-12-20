import threading
import unittest
from unittest.mock import Mock

import ensemble
import proof
import retryhint
import skillstore


class RecoveryTests(unittest.TestCase):
    def test_timed_records_keep_multiline_body(self):
        lines = ["8", "00:00:01,000 --> 00:00:02,500", "line", "second", "", "9",
                 "00:00:02,500 --> 00:00:04,000", "end"]
        rows, groups, fields = proof.records(lines)
        self.assertEqual(groups, [[1, 2, 3, 4], [6, 7, 8]])
        self.assertEqual(rows[0][2], "line\nsecond")
        self.assertEqual(fields[0], "id")
        self.assertFalse(proof.records(lines[:-2] + ["not timed", "other"])[1])

    def test_deadline_interrupts_only_owned_editor(self):
        p = Mock()
        p.poll.return_value = None
        released = threading.Event()
        p.terminate.side_effect = released.set
        with self.assertRaisesRegex(TimeoutError, "bind"):
            with ensemble.operation_limit(p, .04, "bind"):
                self.assertTrue(released.wait(2))
        p.terminate.assert_called_once_with()
        p.reset_mock()
        with ensemble.operation_limit(p, 2, "observe"):
            pass
        p.terminate.assert_not_called()

    def test_progress_needs_different_frames(self):
        views = {i: dict(frame_key=str(i)) for i in range(4)}
        steps = [dict(before=i, after=i+1, actions=["turn"]) for i in range(3)]
        steps[-1]["visible"] = "target"
        self.assertFalse(retryhint.repeated_without_progress(steps, views))
        views[3]["frame_key"] = "0"
        self.assertTrue(retryhint.repeated_without_progress(steps, views))
        self.assertTrue(retryhint.repeated_without_progress(steps, {}))

    def test_signed_turns_choose_one_and_reobserve(self):
        state = dict(view="editor", capability={"visible": "source", "controls": {}},
                     items={"2": "Button +90° @12,32", "4": "Button -90° @54,32"})
        self.assertEqual(ensemble.visual_step(state, ["cw"], [])["actions"], [["click", "2"]])
        self.assertEqual(ensemble.visual_step(state, ["ccw"], [])["actions"], [["click", "4"]])

    def test_reject_bad_action_before_dispatch(self):
        for moves in ([["key"]], [["click", 1007]], [["key", 4]], ["xx"], [[None, 1]]):
            self.assertTrue(ensemble.invalid_moves(moves, {"1": "active"}))
        self.assertFalse(ensemble.invalid_moves([["click", 1], ["key", "esc"]], {"1": "active"}))

    def test_partial_preview_is_not_a_save(self):
        m = dict(skills=[], capabilities={})
        t = dict(software={"a.png": "app"}, steps={"a.png": [
            dict(before="b", after="a", visible="target")]},
            attempts=[dict(name="a.png", id="app", version="2", bound=True)])
        skillstore._record(m, t, {})
        result = m["capabilities"]["app"]["2"][".png"]
        self.assertEqual(result["evidence"]["target_preview"], 1)
        self.assertEqual(result["written"], 0)
        self.assertFalse(m["skills"])

    def test_partial_preview_survives_switch(self):
        m = dict(skills=[], capabilities={})
        t = dict(software={"a.png": "y"}, steps={"a.png": [
            dict(before="b", after="a", visible="target"), dict(editor="y")]},
            attempts=[dict(name="a.png", id=k, version="1", bound=True) for k in ("x", "y")],
            runs=[dict(name="a.png", editor="x", error="Editor deadline during input")])
        skillstore._record(m, t, {})
        detail = m["capabilities"]["x"]["1"][".png"]
        self.assertEqual(detail["evidence"]["target_preview"], 1)
        self.assertEqual(detail["evidence"]["editor_deadline"], 1)
        self.assertFalse(m["capabilities"]["y"]["1"][".png"].get("evidence"))

    def test_retry_before_dispatch_only(self):
        import soundchoice
        from unittest.mock import patch

        leaf = dict(kind="MenuItem", name="Reverse", enabled=True, invoke=True, id=1)
        rows = [leaf, dict(kind="MenuItem", name="Effects", enabled=True, expandState="Expanded")]
        b = Mock()
        s = dict(rows=rows, signature="first")
        event = dict(actions=[])
        with (patch.object(soundchoice.gui, "GetWindowText", return_value="clean"),
              patch.object(soundchoice.gui, "IsWindowEnabled", return_value=True),
              patch.object(soundchoice, "_matches_clock", return_value=True)):
            b.call.side_effect = [RuntimeError("Changed element"), dict(s, signature="new"), {}]
            soundchoice._invoke_effect(b, 1, s, lambda: 1, "clean", {}, event)
            self.assertEqual(event["actions"], ["Reverse"])
            self.assertIn("new", b.call.call_args.args[-1])
            b.reset_mock()
            b.call.side_effect = RuntimeError("unknown dispatch")
            with self.assertRaisesRegex(RuntimeError, "unknown dispatch"):
                soundchoice._invoke_effect(b, 1, s, lambda: 1, "clean", {}, event)
            self.assertEqual(b.call.call_count, 1)

    def test_stalled_bridge_is_killed_not_replayed(self):
        import panels
        from unittest.mock import patch

        b = object.__new__(panels.Bridge)
        b.proc = Mock()
        b.proc.poll.return_value = None
        released = threading.Event()
        b.proc.kill.side_effect = released.set
        b.proc.stdout.readline.side_effect = lambda: b'{}' if released.wait(1) else b''
        timer = threading.Timer
        with (patch.object(panels.win32process, "GetWindowThreadProcessId", return_value=(2, 3)),
              patch.object(panels.threading, "Timer", side_effect=lambda t, fn: timer(.03, fn))):
            with self.assertRaisesRegex(TimeoutError, "bridge deadline"):
                b.call(1, " action")
        b.proc.kill.assert_called_once()
        b.proc.stdin.write.assert_called_once()
