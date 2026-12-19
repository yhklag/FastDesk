"""Exercise probe decisions against a simulated control; no desktop input."""

import ctypes
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ensemble
import trialedit


class ImportTests(unittest.TestCase):
    def test_selection_refresh_can_only_recover_with_second_reversible_signal(self):
        refresh = dict(percent=.068, rect=[2, 0, 217, 113])
        short = dict(percent=.166, rect=[2, 0, 234, 12])
        large = dict(percent=1.436, rect=[2, 0, 274, 129])
        for final, expected in [(refresh, True), (large, False)]:
            with (tempfile.TemporaryDirectory() as d,
                  patch.object(ensemble.gui, "GetWindowText", return_value="copy.tsv"),
                  patch.object(ensemble.gui, "IsWindowEnabled", return_value=True),
                  patch.object(ensemble, "target", return_value=1),
                  patch.object(ensemble, "focus_child", return_value=1),
                  patch.object(ensemble, "guarded_input") as send,
                  patch.object(ensemble.roam, "render"),
                  patch.object(trialedit.time, "sleep"),
                  patch.object(ensemble, "frame_delta", side_effect=[short, refresh, large, final])):
                path = Path(d) / "copy.tsv"
                path.write_bytes(b"input")
                result = trialedit.selection_signal((path.name, None, 1), path)
                self.assertEqual(result["selection_feedback"], expected)
                self.assertEqual([v.args[1][0] for v in send.call_args_list],
                                 ["ctrl+home", "shift+end", "ctrl+home", "ctrl+home", "ctrl+a", "ctrl+home"])

    def test_ignore_only_disjoint_residual_refresh(self):
        changed = dict(percent=0.31, rect=[368, 67, 1248, 760])
        outside = dict(percent=0.79, rect=[24, 127, 188, 520])
        self.assertTrue(trialedit.selection_restored(changed, outside))
        self.assertFalse(trialedit.selection_restored(changed, dict(outside, rect=[24, 127, 388, 520])))
        self.assertFalse(trialedit.selection_restored(changed, {"window_changed": True}))
        self.assertFalse(trialedit.selection_restored({}, outside))

    def test_import_requires_scoped_medium_and_file_identity(self):
        for label, ext in (("Add Audio Files...", ".wav"), ("添加图像文件", ".png"), ("Open", ".bmp")):
            self.assertTrue(ensemble.import_offer(label, ext))
        for label in ("Open Project", "Open URL", "Add Folder", "Load Image...", "Record", "Save"):
            self.assertFalse(ensemble.import_offer(label, ".wav"))
        path = Path("delivery/x.wav")
        row = dict(enabled=True, kind="DataItem", name=str(path))
        self.assertTrue(ensemble.file_visible([row], path))
        self.assertFalse(ensemble.file_visible([dict(row, kind="MenuItem")], path))
        self.assertFalse(ensemble.file_visible([row, dict(row, name="other/x.wav")], path))
        self.assertFalse(ensemble.file_visible([dict(row, enabled=False)], path))

    def test_fallback_inference_gets_relevant_causes_only(self):
        learned = {"capabilities": {"private-editor": {"1": {
            ".tsv": dict(evidence={"selection": 1, "soft_break": 2}), ".png": dict(evidence={"effect": 1})}}}}
        pool = {"editor": dict(desc="Text editor", version="1")}
        with patch.object(ensemble.discovery, "decide", return_value={"choices": {}}) as decide:
            ensemble.elect(pool, "edit", ["x.csv"], dict(learned, retry=["binding"]))
        data = decide.call_args.args[1]
        self.assertEqual(data["observed_failures"], {"x.csv": {"selection": 1}})
        self.assertEqual(data["current_failures"], ["binding"])
        self.assertNotIn("private-editor", str(data))

    def test_download_helper_in_nested_archive(self):
        for member in (r"bin\ARIA2C.EXE", "tools/wget.exe", "x/yt-dlp_x64.exe"):
            with self.assertRaisesRegex(ValueError, "download client"):
                ensemble.check_helpers([member])
        ensemble.check_helpers(["readme.aria2c.exe.txt", "open.exe"])

    def test_release_description_requires_matching_digest_and_executable(self):
        meta = dict(desc="Tool", exe="tool.exe", digest="a"*64)
        with patch.object(ensemble, "catalog", side_effect=lambda *_: {"tool": meta.copy()}):
            for changed in (dict(exe="other.exe"), dict(digest="b"*64), {}):
                extra = meta | dict(desc="audio editor") | changed
                item = ensemble.candidates(None, [], {"tool": extra})["tool"]
                self.assertEqual("audio editor" in item["desc"], not changed)

    def test_selected_option_cannot_be_reused_after_context_change(self):
        with patch.object(ensemble.relay, "active"), patch.object(ensemble, "effect_options", return_value=[]), \
                patch.object(ensemble.relay.native, "send") as send:
            with self.assertRaisesRegex(ValueError, "changed"):
                ensemble.select_effect(None, 1, "Reverse", (2, 3))
            send.assert_not_called()


class RejectionTests(unittest.TestCase):
    def test_title_vetoes(self):
        for title, reason in (
            ("Format not supported - table.csv - Viewer", "unsupported"),
            ("map.bmp – Unsupported file format", "unsupported"),
            ("不支持的文件格式 - 资料", "unsupported"),
            ("此文件类型不支持", "unsupported"),
            ("Letter [Read-Only]", "readonly"),
            ("副本（只读）", "readonly"),
            ("Error - sample", "error"),
            ("Failed to open input", "error"),
            ("无法打开文件", "error"),
            ("error.csv - Editor", None),
            ("Read Only.md - Editor", None),
            ("Notes - Errorless Studio", None),
        ):
            with self.subTest(title=title):
                self.assertEqual(trialedit.rejection(title), reason)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.path = base / "delivery" / "doc.csv"
        self.original = "a,b\r\n中,2\r\n"
        for d in ("inputs", "delivery"):
            (base / d).mkdir()
            (base / d / self.path.name).write_bytes(self.original.encode())
        self.app = self.path.name, SimpleNamespace(pid=5), 10
        self.buffer = self.original
        self.selection = 3 | (4 << 16)
        self.changes = []
        self.refuse = self.prior = self.bad_undo = False
        for module, attr, value in (
            (ensemble.roam, "private_desktop", None),
            (ensemble.roam, "pid", 5),
            (ensemble.relay, "active", None),
            (ensemble.gui, "GetWindowText", "doc.csv - Editor"),
            (ensemble.gui, "GetClassName", "Edit"),
            (ensemble.panels, "doc_controls", [11]),
            (ensemble, "target", 10),
        ):
            stack.enter_context(patch.object(module, attr, return_value=value))
        stack.enter_context(patch.object(ensemble.relay.native, "send", self.send))
        stack.enter_context(patch.object(ensemble.relay.native, "read_value", lambda *_: self.buffer))

    def send(self, hwnd, msg, count=0, address=0):
        self.assertEqual(hwnd, 11)
        if msg == 0xB0:
            return self.selection
        if msg == 0xB1:
            self.selection = count | (address << 16)
        elif msg == 0xC6:
            return self.prior
        elif msg == 0xC2:
            self.assertEqual((count, self.selection), (1, 0))
            self.changes.append("edit")
            if not self.refuse:
                self.buffer = ctypes.wstring_at(address) + self.buffer
        elif msg == 0xC7:
            self.changes.append("undo")
            if not self.bad_undo:
                self.buffer = self.original
        else:
            self.fail(f"Unexpected message {msg}")

    def run_probe(self):
        return trialedit.probe(self.app, self.original.splitlines(), self.path)

    def test_readback_and_restore(self):
        selection = self.selection
        result = self.run_probe()
        self.assertEqual(result["trial"], "verified")
        self.assertTrue(result["undo_verified"])
        self.assertEqual(self.changes, ["edit", "undo"])
        self.assertEqual((self.buffer, self.selection), (self.original, selection))
        self.assertEqual(self.path.read_bytes(), self.original.encode())

    def test_undo_failure_aborts(self):
        self.bad_undo = True
        with self.assertRaisesRegex(ValueError, "undo not verified"):
            self.run_probe()

    def test_undo_retry_requires_exact_probe_and_new_undo_entry(self):
        self.bad_undo = True

        def send(hwnd, msg, *args):
            if msg == 0xC6:
                return bool(self.changes)
            if msg == 0x304:
                self.changes.append("alternate undo")
                self.buffer = self.original
                return 0
            return self.send(hwnd, msg, *args)

        with patch.object(ensemble.relay.native, "send", send):
            result = self.run_probe()
        self.assertTrue(result["undo_verified"])
        self.assertEqual(result["undo_retry"], "WM_UNDO")
        self.assertEqual(self.changes, ["edit", "undo", "alternate undo"])
        self.assertEqual(self.buffer, self.original)

    def test_partial_undo_cannot_trigger_second_undo(self):
        def send(hwnd, msg, *args):
            if msg == 0xC6:
                return bool(self.changes)
            result = self.send(hwnd, msg, *args)
            if msg == 0xC7:
                self.buffer += "x"
            return result

        with patch.object(ensemble.relay.native, "send", send), self.assertRaisesRegex(ValueError, "undo not verified"):
            self.run_probe()
        self.assertEqual(self.changes, ["edit", "undo"])

    def test_refusal_does_not_trigger_undo(self):
        self.refuse = True
        self.assertEqual(self.run_probe()["trial"], "unchanged")
        self.assertEqual(self.changes, ["edit"])

    def test_unknown_when_readback_missing_or_preexisting_change(self):
        self.prior = True
        self.assertEqual(self.run_probe()["trial"], "unknown")
        self.prior = False
        self.buffer = ""
        self.assertEqual(self.run_probe()["trial"], "unknown")
        self.assertFalse(self.changes)

    def test_blocked_window_and_stale_copy(self):
        ensemble.gui.GetWindowText.return_value = "Format not supported - doc.csv"
        with self.assertRaisesRegex(ValueError, "unsupported"):
            self.run_probe()
        self.path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.run_probe()
        self.assertFalse(self.changes)


class FocusedFeedbackTests(unittest.TestCase):
    def test_status_and_toolbar_are_not_selection_feedback(self):
        from PIL import Image

        before = Image.new("RGB", (450, 240), "white")
        after = before.copy()
        after.paste("black", (7, 215, 450, 240))
        after.paste("black", (10, 0, 36, 12))
        with patch.object(ensemble.gui, "ClientToScreen", return_value=(30, 75)), \
             patch.object(ensemble.gui, "ScreenToClient", return_value=(5, 26)), \
             patch.object(ensemble.gui, "GetClientRect", return_value=(0, 0, 430, 185)):
            initial = trialedit.focused_frame(before, 3, 4)
            self.assertEqual(initial.size, (430, 185))
            self.assertTrue(ensemble.frame_delta(before, after))
            self.assertFalse(ensemble.frame_delta(initial, trialedit.focused_frame(after, 3, 4)))
            after.paste("navy", (20, 30, 85, 48))
            self.assertTrue(ensemble.frame_delta(initial, trialedit.focused_frame(after, 3, 4)))


class NativeTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.path = folder / "delivery" / "copy.tsv"
        self.rows = ["p\tq", "x\ty", "1\t2", "a\tb"]
        self.kept = [self.rows[i] for i in [0, 3, 2]]
        for part in ("delivery", "inputs"):
            (folder / part).mkdir()
            (folder / part / self.path.name).write_text("\n".join(self.rows), "utf8")
        self.steps = []
        self.app = self.path.name, object(), 3
        self.state = (3, None, None, {"key": "init"})
        self.response = dict(rect=[10, 2, 110, 28], percent=4)
        for module, attr, value in (
            (ensemble.roam, "private_desktop", None),
            (ensemble.roam, "render", None),
            (ensemble.gui, "GetWindowText", self.path.name),
            (ensemble, "target", 3),
            (ensemble, "focus_child", 4),
            (trialedit.time, "sleep", None),
        ):
            stack.enter_context(patch.object(module, attr, return_value=value))
        stack.enter_context(patch.object(trialedit, "focused_frame", side_effect=lambda im, *_: im))
        self.post = stack.enter_context(patch.object(ensemble.gui, "PostMessage"))
        stack.enter_context(patch.object(ensemble, "guarded_input", side_effect=self.key))
        stack.enter_context(patch.object(ensemble, "frame_delta", side_effect=lambda *_: self.response))

    def key(self, app, keys, event):
        self.assertEqual(app, self.app)
        event["actions"].extend(keys)
        if keys == ["ctrl+s"]:
            sep = "\n\n" if event["separator"] == "enter" else "\n"
            self.path.write_text(sep.join(self.kept), "utf8")

    def run_native(self):
        return trialedit.try_native(self.app, self.state, self.rows, self.kept, self.path, self.steps)

    def test_only_unique_enabled_in_place_save(self):
        menu = [("File > Save", 90, True), ("File > Save As", 91, True)]
        self.assertEqual(trialedit.save_command(menu), ("File > Save", 90))
        self.assertIsNone(trialedit.save_command(menu + [("文件 > 保存", 92, True)]))
        for label, cmd, enabled in (("File > Save All", 1, True), ("File > Save", 2, False),
                                    ("Plugin > Save", 5, True), ("File > Save", None, True)):
            self.assertIsNone(trialedit.save_command([(label, cmd, enabled)]))

    def test_dirty_menu_save_requires_verified_readback(self):
        ensemble.gui.GetWindowText.side_effect = lambda _: self.path.name + (" *" if self.post.called else "")
        menu = [("File > Save", 90, True)]
        with patch.object(ensemble.relay, "menu_paths", return_value=menu), \
                patch.object(ensemble.relay, "dispatch") as dispatch:
            with self.assertRaisesRegex(ValueError, "readback mismatch"):
                self.run_native()
            self.assertFalse(self.steps[-1].get("verified"))
            self.steps.clear()
            self.post.reset_mock()
            dispatch.side_effect = lambda *_: self.path.write_text("\n".join(self.kept), "utf8")
            self.assertTrue(self.run_native())
            self.assertTrue(self.steps[-1]["menu_save"])
            self.assertEqual(self.steps[-1]["stable_reads"], 2)
            self.assertNotIn("ctrl+s", self.steps[-1]["actions"])

    def test_changed_document_during_menu_inspection_aborts(self):
        ensemble.gui.GetWindowText.side_effect = lambda _: self.path.name + (" *" if self.post.called else "")

        def inspect(*_):
            self.path.write_text("outside change", "utf8")
            return [("File > Save", 10, True)]

        with patch.object(ensemble.relay, "menu_paths", side_effect=inspect), \
                patch.object(ensemble.relay, "dispatch") as dispatch:
            with self.assertRaisesRegex(ValueError, "target changed"):
                self.run_native()
            dispatch.assert_not_called()

    def test_selected_but_unresponsive_buffer_does_not_save(self):
        with patch.object(ensemble, "frame_delta", side_effect=[self.response, {}]):
            with self.assertRaisesRegex(ValueError, "buffer"):
                self.run_native()
        self.assertNotIn("ctrl+s", self.steps[0]["actions"])

    def test_failed_layout_retry_does_not_repeat_or_certify(self):
        self.state[3]["layout_keys"] = True
        self.kept = ["abc", "def"]
        with patch.object(trialedit, "type_keys") as send, patch.object(ensemble, "bound_copy", return_value=True):
            with self.assertRaisesRegex(ValueError, "readback"):
                self.run_native()
        send.assert_called_once()
        self.assertFalse(self.steps[0].get("written"))
        self.assertEqual(len(self.steps), 1)

    def test_previous_selection_failure_tries_other_shortcut_first(self):
        self.state[3]["alternative_selection"] = True
        self.assertTrue(self.run_native())
        self.assertEqual(self.steps[0]["actions"][:2], ["ctrl+home", "ctrl+shift+end"])

    def test_missing_breaks_pace_only_when_content_agrees(self):
        self.assertFalse(trialedit._missing_breaks(["ABX"], ["AB", "CD"]))

        def respond(app, keys, event):
            event["actions"].extend(keys)
            if keys == ["ctrl+s"]:
                sep = "\n" if event.get("strategy") else ""
                self.path.write_text(sep.join(self.kept), "utf8")

        with patch.object(ensemble, "guarded_input", side_effect=respond):
            self.assertTrue(self.run_native())
        self.assertEqual(self.steps[-1]["strategy"], "paced line boundaries")
        self.assertEqual(self.steps[0]["separator"], self.steps[-1]["separator"])

    def test_observed_paragraph_expansion_selects_alternative(self):
        self.assertTrue(self.run_native())
        self.assertEqual(self.path.read_text("utf8").splitlines(), self.kept)
        self.assertEqual([event["separator"] for event in self.steps], ["enter", "shift+enter"])
        self.assertTrue(self.steps[0]["mismatch"])
        self.assertTrue(self.steps[-1]["verified"])
        self.assertIn(9, [c.args[2] for c in self.post.call_args_list])

    def test_no_selection_no_character_or_save(self):
        self.response.clear()
        self.assertFalse(self.run_native())
        self.assertTrue(self.steps[0]["selection_unconfirmed"])
        self.post.assert_not_called()
        self.assertNotIn("ctrl+s", self.steps[0]["actions"])

    def test_changed_focus_and_stale_input_fail_closed(self):
        ensemble.focus_child.side_effect = [4, 7]
        with self.assertRaisesRegex(ValueError, "focus"):
            self.run_native()
        self.post.assert_not_called()
        self.path.write_text("changed", "utf8")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.run_native()

    def test_alternative_requires_specific_mismatch(self):
        self.assertFalse(trialedit._extra_breaks(["a", "b", "c"], ["a", "c"]))
        self.assertFalse(trialedit._extra_breaks(["a", "", "b"], ["a", "c"]))
        self.assertFalse(trialedit._extra_breaks(["a"], ["a"]))
        self.assertTrue(trialedit._extra_breaks(["a", "", "c"], ["a", "c"]))
