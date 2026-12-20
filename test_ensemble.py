"""Intrinsic grounding checks and black-box delivery gates."""

import shutil
import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
import ensemble
import stagebench


class ImportDialogTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = folder / "delivery" / "page.csv"
        self.source = folder / "inputs" / self.path.name
        for p in self.path, self.source:
            p.parent.mkdir()
            p.write_text("a,b", encoding="utf8")
        self.proc = Mock(pid=42)
        self.proc.poll.return_value = None
        self.event = {}
        self.rows = [dict(kind="MenuItem", name="File", enabled=True)]
        self.controls = [(4, "Edit", 1152, []), (5, "Button", 1, [])]

        def mock(obj, key, value=None, **kw):
            return self.enterContext(patch.object(obj, key, return_value=value, **kw))

        mock(ensemble.time, "sleep")
        mock(ensemble.roam, "private_desktop")
        mock(ensemble.relay, "active")
        mock(ensemble.roam, "menus", [])
        self.open = mock(ensemble.menuview, "command", True)
        self.wins = mock(ensemble.roam, "handles", [3])
        self.children = mock(ensemble.roam, "children", self.controls)
        self.field = mock(ensemble.roam, "file_edit", 4)
        self.replace = mock(ensemble.roam, "replace")
        self.read = mock(ensemble.relay.native, "read_value", str(self.path))
        self.owner = mock(ensemble.gui, "GetAncestor", 1)
        self.target = mock(ensemble, "target", 3)
        self.pid = mock(ensemble.roam, "pid", 42)
        mock(ensemble.gui, "GetClassName", "#32770")
        mock(ensemble.gui, "IsWindowEnabled", True)
        mock(ensemble.gui, "IsWindow", True)
        self.child = mock(ensemble.gui, "IsChild", True)
        self.title = mock(ensemble.gui, "GetWindowText", "Open")
        self.send = mock(ensemble.gui, "PostMessage")

    def dispatch(self):
        return ensemble.import_copy(self.proc, 1, self.rows, self.path, self.event, Mock())

    def test_late_dialog_continues_original_request(self):
        self.wins.side_effect = [[]] * 46 + [[3]] * 8
        self.assertTrue(self.dispatch())
        self.open.assert_called_once()
        self.replace.assert_called_once_with(4, str(self.path))
        self.send.assert_called_once()
        self.assertTrue(self.event["path_verified"])
        self.assertTrue(self.event["extended"])

    def test_button_allows_slow_dialog_but_never_clicks_twice(self):
        self.wins.side_effect = [[]] * 37 + [[3]] * 8
        self.rows = [dict(kind="Button", name="Open", enabled=True)]
        with patch.object(ensemble.relay, "tap") as tap:
            self.assertTrue(self.dispatch())
        self.assertEqual(self.event["method"], "button")
        self.assertEqual(self.event["first_dialog"], 38)
        tap.assert_called_once()
        self.open.assert_not_called()
        self.send.assert_called_once()

    def test_partial_controls_can_finish_without_second_open(self):
        self.children.side_effect = [self.controls[:1]] + [self.controls] * 5
        self.assertTrue(self.dispatch())
        self.open.assert_called_once()
        self.send.assert_called_once()

    def test_foreign_or_conflicting_window_is_never_typed_into(self):
        for endpoint, value in ((self.owner, lambda w, k: w), (self.target, lambda *a: 7),
                                (self.pid, lambda h: 77 if h == 4 else 42),
                                (self.child, lambda *a: False), (self.wins, lambda p: [3, 6]),
                                (self.title, lambda h: "Save" if h == 3 else "Open")):
            with self.subTest(value=value):
                self.event = {}
                endpoint.side_effect = value
                with self.assertRaises(ValueError):
                    self.dispatch()
                endpoint.side_effect = None
                self.replace.assert_not_called()
                self.send.assert_not_called()

    def test_path_and_control_rechecked_before_submit(self):
        self.read.side_effect = [str(self.path), "different"]
        with self.assertRaises(ValueError):
            self.dispatch()
        self.send.assert_not_called()
        self.assertNotIn("path_verified", self.event)

    def test_changed_field_or_copy_is_rejected(self):
        for change in (lambda: setattr(self.field, "return_value", 7),
                       lambda: self.path.write_text("other", encoding="utf8")):
            self.event = {}
            self.field.return_value = 4
            self.replace.side_effect = lambda *args: change()
            with self.assertRaises(ValueError):
                self.dispatch()
            self.send.assert_not_called()

    def test_unconfirmed_dispatch_is_never_sent_twice(self):
        self.wins.return_value = []
        with self.assertRaises(ValueError):
            self.dispatch()
        with self.assertRaises(ValueError):
            self.dispatch()
        self.open.assert_called_once()
        self.send.assert_not_called()

    def test_partial_picker_cannot_be_treated_as_missing(self):
        self.field.return_value = None
        with self.assertRaises(ValueError):
            self.dispatch()
        self.assertEqual(self.event["phase"], "incomplete")
        self.replace.assert_not_called()

    def test_restart_requires_retired_untouched_picker_and_original_files(self):
        import hashlib

        digest = hashlib.sha256(self.path.read_bytes()).digest()
        receipt = dict(method="observed menu", phase="missing", retired=True)
        retry = ensemble._retry_picker
        self.assertTrue(retry(self.path, digest, receipt))
        for method in ("button", "menu"):
            self.assertTrue(retry(self.path, digest, dict(receipt, method=method)))
        for change in (dict(method="file drop"), dict(drop_sent=True), dict(phase="incomplete"), dict(phase="unexpected"),
                       dict(phase="typing"), dict(phase="submitting"), dict(retired=False),
                       dict(path_verified=True), dict(touched=True)):
            self.assertFalse(retry(self.path, digest, dict(receipt, **change)))
        for path in self.path, self.source:
            data = path.read_bytes()
            path.write_bytes(b"changed")
            self.assertFalse(retry(self.path, digest, receipt))
            path.write_bytes(data)
        self.path.unlink()
        self.assertFalse(retry(self.path, digest, receipt))

    def test_invalid_handle_never_reopens_pending_request(self):
        for phase in ("dispatching", "waiting", "typing", "submitting"):
            with self.assertRaisesRegex(ValueError, "binding"):
                ensemble.load_window(self.proc, self.path.name, Mock(), delivery=self.path,
                                     probe={"import": {"phase": phase}})
        self.open.assert_not_called()
        self.replace.assert_not_called()

    def test_no_restart_after_unexpected_popup_or_incomplete_field(self):
        self.wins.side_effect = [[8]] + [[]] * 65
        with patch.object(ensemble.gui, "GetClassName", return_value="Other"), self.assertRaises(ValueError):
            self.dispatch()
        self.assertEqual(self.event["phase"], "unexpected")
        self.replace.assert_not_called()

    def test_disappearing_dialog_does_not_accept_replacement(self):
        self.field.side_effect = [None, 4, 4, 4]
        self.wins.side_effect = [[3], [6], [6], [6]]
        with self.assertRaises(ValueError):
            self.dispatch()
        self.replace.assert_not_called()


class InitialObservationTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (420, 360), "white")
        self.proc = Mock(pid=8)
        self.proc.poll.return_value = None
        self.rows = [
            dict(kind="Edit", name="", enabled=True, write=True, text="One\nTwo", focusable=True, focused=True),
            dict(kind="MenuItem", enabled=True, name="File"),
            dict(kind="Button", enabled=True, name="Select All", invoke=True),
            dict(kind="Button", enabled=True, name="Save", invoke=True),
        ]
        self.choices = {i: (r["name"], i * 20, 15, r["kind"], None) for i, r in enumerate(self.rows) if i}
        self.lines = ["One", "Two"]

    def test_fast_canvas_needs_original_copy_menu_and_stable_owner(self):
        out = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        name = "source.png"
        for folder in ("inputs", "delivery"):
            (out / folder).mkdir()
            self.image.save(out / folder / name)
        digest = ensemble.relay.digest(out / "inputs" / name)
        args = ((name, self.proc, 11), out, ["half"], digest, "Title")
        with (patch.object(ensemble.canvascommand, "offered", return_value=True) as menu,
              patch.object(ensemble, "present", return_value=[11]) as windows,
              patch.object(ensemble.gui, "GetWindowText", return_value="Title") as title):
            self.assertTrue(ensemble._canvas_observed(*args))
            menu.return_value = False
            self.assertFalse(ensemble._canvas_observed(*args))
            menu.return_value = True
            windows.return_value = [11, 12]
            self.assertFalse(ensemble._canvas_observed(*args))
            windows.return_value = [11]
            title.return_value = "Other"
            self.assertFalse(ensemble._canvas_observed(*args))
            title.return_value = "Title"
            for folder in ("delivery", "inputs"):
                path = out / folder / name
                original = path.read_bytes()
                path.write_bytes(original + b"!")
                self.assertFalse(ensemble._canvas_observed(*args))
                path.write_bytes(original)

    def test_document_needs_unique_active_buffer_and_visible_controls(self):
        ready = ensemble._document_observed
        self.assertTrue(ready(self.rows, self.lines, self.choices))
        self.assertFalse(ready(self.rows, self.lines[::-1], self.choices))
        for other in (dict(self.rows[0], text="other"), dict(kind="TreeItem"), dict(kind="TabItem")):
            self.assertFalse(ready(self.rows + [other], self.lines, self.choices))
        for index in (1, 2, 3):
            choices = {k: v for k, v in self.choices.items() if k != index}
            self.assertFalse(ready(self.rows, self.lines, choices))
        self.rows[0]["focused"] = False
        self.assertFalse(ready(self.rows, self.lines, self.choices))

    def test_tab_reuse_requires_window_title_dimensions_and_pixels(self):
        with patch.object(ensemble.roam, "render", return_value=self.image), patch.object(
                ensemble, "ocr", return_value=["live"]) as read:
            job = Future()
            job.set_result(["early"])
            key, _ = ensemble._tab_frame(self.proc, 11, "Title")
            self.assertEqual(ensemble._tab_labels(self.proc, 11, "Title", (key, job), {}), ["early"])
            read.assert_not_called()
            for index, other in enumerate((9, 12, "Other", (420, 501), b"changed")):
                old = key[:index] + (other,) + key[index + 1:]
                receipt = {}
                self.assertEqual(ensemble._tab_labels(self.proc, 11, "Title", (old, job), receipt), ["live"])
                self.assertEqual(receipt["tab_scan"], "changed")
            self.assertEqual(read.call_count, 5)

    def test_queued_or_failed_ocr_gets_a_fresh_read(self):
        for state in ("queued", "failed"):
            job = Future()
            if state == "failed":
                job.set_exception(RuntimeError("transient failure"))
            receipt = {}
            with patch.object(ensemble.roam, "render", return_value=self.image), patch.object(
                    ensemble, "ocr", return_value=[]) as read:
                self.assertEqual(ensemble._tab_labels(self.proc, 11, "Title", (None, job), receipt), [])
                read.assert_called_once()
                self.assertEqual(receipt["tab_scan"], state)

    def test_stale_tab_coordinates_or_absence_are_not_actionable(self):
        for labels in ([], [("file.txt", 15, 19)]):
            first = self.image.copy()
            self.image.putpixel((0, 1), (50, 80, 20))
            with patch.object(ensemble.roam, "render", side_effect=[first, self.image]), patch.object(
                    ensemble, "ocr", return_value=labels):
                self.assertIsNone(ensemble._tab_labels(self.proc, 11, "Title", None, {}))
            self.image = first

    def test_blinking_caret_can_only_reuse_identical_frame(self):
        a = self.image
        b = a.copy()
        b.putpixel((12, 30), (0, 0, 0))
        seen = {}
        receipt = {}
        with patch.object(ensemble.roam, "render", side_effect=[a, b, a, b, a]), patch.object(
                ensemble, "ocr", side_effect=[["first"], ["second"]]) as read:
            def inspect():
                return ensemble._tab_labels(self.proc, 11, "Title", None, receipt, recent=seen)

            self.assertIsNone(inspect())
            self.assertEqual(inspect(), ["first"])
            self.assertEqual(inspect(), ["first"])
        self.assertEqual(receipt["tab_scan"], "revalidated")
        self.assertEqual(receipt["stale_frames"], 1)
        self.assertEqual(read.call_count, 2)

    def test_running_scan_timeout_never_queues_another_scan(self):
        job = Future()
        job.set_running_or_notify_cancel()
        receipt = {}
        with patch.object(ensemble, "ocr") as read, self.assertRaisesRegex(ValueError, "deadline"):
            ensemble._tab_labels(self.proc, 11, "Title", (None, job), receipt, timeout=0)
        self.assertEqual(receipt["tab_scan"], "timeout")
        read.assert_not_called()

    def test_same_key_keeps_initial_proof_and_new_reading(self):
        log = dict(views={})
        view = dict(key="same", verified_document=True, reading=[])
        ensemble._store_view(log, "sample.txt", view)
        ensemble._store_view(log, "sample.txt", dict(key="same", reading=["visible"]))
        self.assertEqual(log["document_views"], {"sample.txt": "same"})
        self.assertEqual(log["views"]["same"]["reading"], ["visible"])


class EvidenceTests(unittest.TestCase):
    def test_pairs_require_both_axes_or_two_turns_and_save(self):
        raw = "&Rotate Left 90° Rotate &Right 90° Save &As...".encode("utf-16le")
        self.assertIn("axes_menu", ensemble.signal_probe(raw))
        self.assertNotIn("axes_menu", ensemble.signal_probe(b"Rotate right Save as"))
        self.assertNotIn("track_io", ensemble.signal_probe(b"import audio waveform"))
        self.assertIn("track_io", ensemble.signal_probe(b"import audio waveform export wav"))
        pool = {"viewer": dict(desc="Image editor", version="a", signals=["save", "geometry", "context_edit"]),
                "editor": dict(desc="Image viewer", version="b", signals=ensemble.signal_probe(raw))}
        self.assertEqual(ensemble.responsive_order("x.png", list(pool), pool, [], {})[0][0], "editor")
        pool["viewer"]["signals"].append("export")
        memory = dict(capabilities={"other": {"v": {".wav": dict(evidence={"wrong_type": 1})}}})
        self.assertEqual(ensemble.responsive_order("x.png", list(pool), pool, [], memory)[0][0], "editor")

    def test_cost_of_failed_probes_reserves_time_for_edit_and_readback(self):
        slow = [dict(name="a", started=0, ended=8500, error="no binding")] * 3
        self.assertTrue(ensemble.probe_room("a", slow, 90))
        self.assertFalse(ensemble.probe_room("a", slow, 110))
        self.assertTrue(ensemble.probe_room("b", slow, 110))
        self.assertTrue(ensemble.probe_room("a", slow, 110, proven=True))
        self.assertFalse(ensemble.probe_room("a", slow, 123, proven=True))

    def test_export_failure_transfers_to_other_media_without_a_blacklist(self):
        memory = dict(capabilities={"old": {"1": {".png": dict(failed=1, evidence={"preview_blocked": 1})}}})
        pool = {"a": dict(desc="Sound editor", version="a", signals=["waveform", "save"]),
                "b": dict(desc="Audio editor", version="b", signals=["waveform", "export"])}
        order, why = ensemble.responsive_order("x.wav", list(pool), pool, [], memory)
        self.assertEqual(order, ["b", "a"])
        self.assertTrue(why["transferred"])
        self.assertEqual(why["seek"], "export")

    def test_verified_part_survives_unrelated_failure_and_candidate_limit(self):
        pool = {str(i): dict(desc="Image editor", bytes=i, version="3", signals=["geometry"]) for i in range(10)}
        pool["9"]["signals"] = []
        stats = dict(written=1, failed=0, unbound=0, evidence={"menu_preview": 1})
        learned = dict(capabilities={"9": {"3": {".png": stats}}})
        with patch.object(ensemble.discovery, "decide", return_value={"choices": {"a.png": list(pool)}}):
            ranked = ensemble.elect(pool, "test", ["a.png", "b.png"], learned)["choices"]["a.png"]
        self.assertEqual(ranked[0], "9")
        self.assertEqual(ensemble.responsive_order("a.png", ["0", "9"], pool, ["commit"], learned)[0][0], "9")
        pool["9"]["version"] = "4"
        self.assertFalse(ensemble.verified_output("a.png", "9", pool, learned))
        self.assertEqual(ensemble.responsive_order("b.bmp", ["9", "0"], pool, [], learned)[0], ["0", "9"])

    def test_context_edit_requires_transform_and_save_and_yields_to_binding_failure(self):
        import zipfile
        with tempfile.TemporaryDirectory() as folder:
            f = Path(folder) / "app.zip"
            for value, ok in [(b"&Save As", True), (b"", False)]:
                with zipfile.ZipFile(f, "w") as z:
                    z.writestr("view.exe", b"Context Menu Flip horizontally " + value)
                hints = ensemble.resource_signals(f, dict(exe="view.exe"))
                self.assertEqual("context_edit" in hints, ok)
        pool = {"a": dict(desc="Image editor", signals=["menu", "geometry", "save"]),
                "b": dict(desc="Image viewer", signals=["context_edit", "geometry", "save"], version=1)}
        self.assertEqual(ensemble.responsive_order("x.png", list(pool), pool, [], {})[0], ["b", "a"])
        memory = dict(capabilities={"b": {"1": {".png": dict(evidence={"binding": 1})}}})
        self.assertEqual(ensemble.responsive_order("x.png", list(pool), pool, ["binding"], memory)[0], ["a", "b"])

    def test_cold_start_requires_two_signals_and_keeps_every_option(self):
        pool = {k: dict(desc="Image editor", version="1", signals=s) for k, s in
                (("a", []), ("b", ["save"]), ("c", ["geometry", "save"]))}
        order, evidence = ensemble.responsive_order("x.png", list(pool), pool, [], {})
        self.assertEqual(order, ["c", "a", "b"])
        self.assertFalse(evidence["transferred"])

    def test_image_failure_transfers_export_preference_to_audio_without_replaying(self):
        learned = dict(capabilities={"previous": {"4": {".png": dict(evidence={"wrong_type": 1})}}})
        pool = {"a": dict(signals=["menu", "waveform", "save"]), "b": dict(signals=["waveform", "export"])}
        self.assertEqual(ensemble.responsive_order("new.wav", list(pool), pool, [], {})[0], ["a", "b"])
        ranked, reason = ensemble.responsive_order("new.wav", list(pool), pool, [], learned)
        self.assertEqual(ranked, ["b", "a"])
        self.assertEqual(reason["seek"], "export")
        self.assertNotIn("previous", str(reason))
        pool["b"]["signals"] = ["export"]
        self.assertEqual(ensemble.responsive_order("new.wav", list(pool), pool, [], learned)[0], ["a", "b"])

    def test_accessible_menu_is_only_a_tiebreaker_until_written(self):
        pool = {k: dict(desc="Accessible audio editor", version="2", signals=s) for k, s in
                (("a", ["waveform", "save"]), ("b", ["menu"]), ("c", []))}
        for failures in ([], ["commit"]):
            order, _ = ensemble.responsive_order("x.wav", list(pool), pool, failures, {})
            self.assertEqual(order, ["b", "a", "c"])
        caps = {"a": {"2": {".wav": dict(written=1, failed=0, unbound=0, evidence={"menu_undo": 1})}}}
        ordered, _ = ensemble.responsive_order("x.wav", list(pool), pool, [], dict(capabilities=caps))
        self.assertEqual(ordered[0], "a")

    def test_revisit_sibling_only_once_after_menu_closed_without_replacement(self):
        state = dict(view="editor", capability=dict(visible="source"), items={"3": "MenuItem Image @31,4"},
                     transition=dict(action=["Image"], disappeared=["Rotate"], appeared=[]))
        prev = dict(strategy="inspect menu", actions=["Image"])
        self.assertEqual(ensemble.visual_step(state, ["mirror"], [prev])["actions"], [["click", "3"]])
        self.assertIsNone(ensemble.visual_step(state, ["mirror"], [prev, prev]))
        state["transition"]["appeared"] = ["Export"]
        self.assertIsNone(ensemble.visual_step(state, ["mirror"], [prev]))

    def test_selection_scope_requires_readable_toggle_and_full_selection(self):
        state = dict(view="editor", bound_raster=True, angle_pair=[[20, 10], [62, 10]],
                     capability=dict(visible="source"), items={"s": "MenuItem Selection @50,10",
                     "t": "MenuItem Transparent selection @32,88", "a": "MenuItem Select all @20,30"})
        self.assertIsNone(ensemble.selection_step(state, []))
        state["transparency"] = "On"
        self.assertEqual(ensemble.visual_step(state, ["cw"], [])["scope"], "opaque")
        self.assertIsNone(ensemble.selection_step(state, [dict(scope="opaque")]))
        state["transparency"] = "Off"
        self.assertEqual(ensemble.visual_step(state, ["cw"], [])["scope"], "all")
        state["items"] = {"s": "MenuItem Selection @50,10"}
        history = [dict(selection_applied=True)]
        trial = ensemble.visual_step(state, ["ccw", "mirror"], history)
        self.assertEqual(trial["probe"], ["ccw"])
        self.assertFalse(trial["final"])
        state["bound_raster"] = False
        self.assertIsNone(ensemble.visual_step(state, ["ccw"], history))

    def test_blank_or_unpaired_angle_buttons_are_not_actions(self):
        rows = [dict(kind="Spinner", text="90", enabled=True, box=[50, 25, 30, 20])]
        for x in (25, 75):
            rows.append(dict(kind="Button", name="", enabled=True, box=[x, 50, 25, 25]))
            self.assertIsNone(ensemble.angle_pair(rows, Image.new("L", (100, 80), 255), lambda r: r["box"][:2]))

    def test_save_copy_needs_unique_label_and_confirmed_pixels(self):
        state = dict(view="editor", capability=dict(visible="target"), bound_raster=True,
                     items={"a": "MenuItem Save as @65,24", "b": "MenuItem Save as brush @65,52"})
        history = [dict(preview_verified=True)]
        self.assertTrue(ensemble.visual_step(state, ["mirror"], history)["save_copy"])
        self.assertIsNone(ensemble.visual_step(state, ["mirror"], []))
        state["items"]["b"] = state["items"]["a"]
        self.assertIsNone(ensemble.visual_step(state, ["mirror"], history))

    def test_late_menu_hints_and_bounded_read(self):
        import io
        src = io.BytesIO(b"x" * ((8 << 20)-4) + b"swap channels" + b"x" * (9 << 20) + b"save as")
        self.assertEqual(ensemble.scan_vocabulary(src), ["save", "waveform"])
        empty = io.BytesIO(b"x" * (24 << 20) + b"swap channels")
        self.assertFalse(ensemble.scan_vocabulary(empty))
        self.assertEqual(empty.tell(), 24 << 20)

    def test_screening_localized_resources(self):
        import zipfile
        self.assertEqual(ensemble.signal_probe("另存为 水平翻转".encode("utf-16le")), ["geometry", "save"])
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "app.zip"
            with zipfile.ZipFile(f, "w") as z:
                z.writestr("languages/zh-cn.json", "垂直翻转")
                z.writestr("Editor.dll", b"Export Track Waveform")
                z.writestr("other.dll", b"save as")
            self.assertEqual(ensemble.resource_signals(f, dict(exe="editor.exe")), {"waveform", "geometry"})
            with zipfile.ZipFile(f, "a") as z:
                z.writestr("bin/editor.exe", b"QAction QMenu QMainWindow")
            self.assertIn("menu", ensemble.resource_signals(f, dict(exe="editor.exe")))
            self.assertNotIn("menu", ensemble.resource_signals(f, dict(exe="other.exe")))

    def test_keep_checked_orientation_only_in_an_attached_transform_popup(self):
        parent = dict(view="editor", items={"4": "Button 旋转 @22,35"},
                      capability=dict(controls={"4": "旋转"}, visible="partial", matched=1))
        ops = ["ccw", "flip"]
        self.assertEqual(ensemble.visual_step(parent, ops, [])["actions"], [["click", "4"]])
        popup = dict(view="popup", items={"1": "MenuItem 垂直翻转 @13,2", "2": "MenuItem 向左旋转 90° @13,5"})
        items = {k: (s.split(" @")[0].split(" ", 1)[1], 0, 0, "MenuItem", None) for k, s in popup["items"].items()}
        self.assertIsNone(ensemble.visual_step(popup, ops, []))
        ensemble.inherit_preview(parent, popup, items)
        self.assertEqual(ensemble.visual_step(popup, ops, [])["probe"], ops)
        other = dict(view="popup")
        ensemble.inherit_preview(dict(capability=dict(visible="ambiguous")), other, items)
        self.assertNotIn("capability", other)

    def test_disposable_desktop_cleanup_leaves_other_windows_alone(self):
        import isolate
        from unittest.mock import Mock
        desktop = Mock()
        desktop.EnumDesktopWindows.return_value = [1, 2, 3]
        with patch.object(isolate, "win32gui") as gui:
            gui.GetClassName.side_effect = ["#32770", "CabinetWClass", "CabinetWClass"]
            gui.IsWindowEnabled.side_effect = [False, True]
            isolate.close_folder_views(desktop)
        gui.PostMessage.assert_called_once_with(3, 16, 0, 0)

    def test_progress_scoped_budget(self):
        budget = ensemble.exploration_budget
        self.assertEqual(budget([dict(editor="other")], 15, 16)[0], 21)
        self.assertEqual(budget([dict(visible="target")], 21, 21)[0], 24)
        self.assertEqual(budget([dict(visible="target")], 24, 24)[0], 24)
        self.assertEqual(budget([dict(confirmed_audio=["invert"])]*2, 16, 16)[0], 16)
        self.assertEqual(budget([], 16, 16, True)[0], 32)
        self.assertTrue(ensemble.unproductive([dict(ineffective=True)]*3))
        self.assertFalse(ensemble.unproductive([dict(ineffective=True)]*3 + [dict(preview_verified=True)]))

    def test_audio_swap_needs_a_unique_specific_output_and_competing_bindings(self):
        states = {"a": [None]*3 + [dict(single_clip=True)], "b": [None]*3 + [{}]}
        initial = {"a": "x", "b": "y"}
        ops = {"a": ["swap"], "b": ["invert:2"]}
        def assign(options):
            return ensemble.reassignment(states, initial, options, {}, dict(audio=ops), {}, {})
        both = {n: ["x", "y"] for n in states}
        self.assertEqual(assign(both), {"a": "y", "b": "x"})
        self.assertIsNone(assign(dict(both, b=["y"])))
        ops["a"] = ["invert:1"]
        self.assertIsNone(assign(both))

    def test_failed_start_demoted_without_dropping_the_candidate(self):
        pool = {k: dict(desc="audio editor", version="1", bytes=30, reserve=k=="y") for k in "xy"}
        stats = dict(written=0, failed=0, unbound=1, evidence={"startup": 1})
        with patch.object(ensemble.discovery, "decide", return_value={"choices": {"a.wav": ["x"]}}):
            def ranked(memory):
                return ensemble.elect(pool, "sound", ["a.wav"], memory)["choices"]["a.wav"]
            self.assertEqual(ranked({}), ["x", "y"])
            self.assertEqual(ranked(dict(capabilities={"x": {"1": {".wav": stats}}})), ["y", "x"])

    def test_project_export_is_bound_to_verified_preview(self):
        self.assertTrue(ensemble.project_title(Path("photo.png"), "Editor • [photo.project*]"))
        self.assertFalse(ensemble.project_title(Path("photo.png"), "Editor • [photo.PNG*]"))
        self.assertFalse(ensemble.project_title(Path("photo.png"), "Editor • [newphoto.project*]"))
        state = dict(view="editor", project=True, items={"1": "Button Save @2,3", "2": "Button Export... @3,3"},
                     capability=dict(visible="target", controls={"1": "Save"}))
        history = [dict(actions=["Rotate 180°"], preview_verified=True)]
        step = ensemble.visual_step(state, ["half"], history)
        self.assertTrue(step["export_copy"])
        self.assertEqual(step["actions"], [["click", "2"]])
        self.assertFalse(ensemble.visual_step(state, ["half"], []).get("export_copy"))
        state["capability"]["occluded"] = True
        self.assertFalse(ensemble.visual_step(state, ["half"], history).get("export_copy"))
        state["capability"].pop("occluded")
        state["items"]["3"] = "Button Export... @4,3"
        self.assertFalse(ensemble.visual_step(state, ["half"], history)["actions"])

    def test_export_requires_unique_file_field_and_submit(self):
        field = dict(kind="Edit", name="File name:", enabled=True, write=True)
        button = dict(kind="Button", name="Save", enabled=True)
        self.assertEqual(ensemble.export_fields([field, button]), (field, button))
        for rows in ([field, button, field], [field, button, button], [dict(field, name="URL"), button],
                     [field, dict(button, name="Save All")], [dict(field, write=False), button]):
            with self.assertRaisesRegex(ValueError, "destination"):
                ensemble.export_fields(rows)

    def test_disabled_transform_probe_needs_selection_and_no_previous_retry(self):
        state = dict(view="editor", disabled_edits=["flip", "mirror"], capability=dict(visible="source"),
                     items={"1": "MenuItem Select @1,3"})
        step = ensemble.visual_step(state, ["mirror", "cw"], [])
        self.assertTrue(step["select_canvas"])
        self.assertEqual(step["actions"][-1], ["key", "ctrl+a"])
        self.assertIsNone(ensemble.visual_step(state, ["mirror"], [dict(actions=["ctrl+a"])]))
        self.assertIsNone(ensemble.visual_step(state, ["half"], []))
        self.assertIsNone(ensemble.visual_step(dict(state, items={}), ["mirror"], []))

    def test_lost_menu_focus_only_resumes_on_its_own_root(self):
        error = ensemble.gui.error(1400, "SetFocus", "Lost popup")
        with (patch.object(ensemble, "keyboard", side_effect=error) as send,
              patch.object(ensemble.gui, "IsWindow", return_value=False),
              patch.object(ensemble.gui, "IsWindowEnabled", return_value=True),
              patch.object(ensemble, "target", return_value=5) as active,
              patch.object(ensemble.relay, "active") as check):
            self.assertFalse(ensemble.back_out("proc", 5, 12))
            send.assert_called_once_with("proc", 12, "esc")
            check.assert_called_once_with("proc", 5)
            active.return_value = 4
            with self.assertRaises(ensemble.gui.error):
                ensemble.back_out("proc", 5, 12)
            active.return_value = 5
            send.side_effect = ensemble.gui.error(1400, "PostMessage", "Uncertain input")
            with self.assertRaises(ensemble.gui.error):
                ensemble.back_out("proc", 5, 12)

    def test_submenu_spatial_group_replaces_parent_as_action_scope(self):
        items = {"1": "MenuItem Image @90,15", "2": "MenuItem Size... @174,46",
                 "3": "MenuItem Image Rotation @174,70", "4": "MenuItem Crop @174,94"}
        state = dict(view="editor", items=items, capability=dict(visible="source", controls={"3": "Image Rotation"}),
                     transition=dict(action=["Image"], appeared=["Size...", "Image Rotation", "Crop"]))
        self.assertEqual(set(ensemble.menu_branch(state)), {"2", "3", "4"})
        self.assertEqual(ensemble.visual_step(state, ["ccw"], [dict(actions=["Image"])])["actions"], [["click", "3"]])
        items.update({"5": "MenuItem 90° Clockwise @363,70", "6": "MenuItem 90° Counterclockwise @363,94"})
        state["transition"] = dict(action=["Image Rotation"], appeared=["90° Clockwise", "90° Counterclockwise"])
        state["capability"]["controls"].update({"5": "90° Clockwise", "6": "90° Counterclockwise"})
        self.assertEqual(ensemble.visual_step(state, ["ccw"], [])["actions"], [["click", "6"]])
        items["7"] = "MenuItem Image Rotation @240,130"
        self.assertEqual(ensemble.menu_branch(state), {})

    def test_export_extension_requires_a_real_submenu_and_a_verified_preview(self):
        state = dict(view="editor", tab_format="png", capability=dict(visible="target"),
                     transition=dict(action=["Export"], appeared=["Quick Export PNG", "Export TIFF"]),
                     items={"1": "MenuItem Export @70,81", "2": "MenuItem Quick Export PNG @202,105",
                            "3": "MenuItem Export TIFF @202,81"})
        history = [dict(preview_verified=True)]
        self.assertTrue(ensemble.visual_step(state, ["flip"], history)["tab_export"])
        self.assertIsNone(ensemble.visual_step(state, ["flip"], []))
        state["tab_format"] = "jpg"
        self.assertIsNone(ensemble.visual_step(state, ["flip"], history))
        tab = dict(kind="TabItem", enabled=True, name="Sample")
        self.assertTrue(ensemble.raster_tab([tab], "Sample — Editor", Path("sample.png")))
        self.assertFalse(ensemble.raster_tab([tab], "Samples — Editor", Path("sample.png")))
        self.assertFalse(ensemble.raster_tab([tab, tab], "Sample — Editor", Path("sample.png")))

    def test_compound_orientation_can_use_object_then_canvas_controls(self):
        items = {"1": "MenuItem Canvas @10,4", "2": "MenuItem Transform @10,24"}
        state = dict(view="editor", capability=dict(visible="source"), items=items)
        ops = ["flip", "ccw"]
        self.assertEqual(ensemble.visual_step(state, ops, [])["actions"], [["click", "2"]])
        state["capability"].update(visible="partial", matched=1)
        self.assertEqual(ensemble.visual_step(state, ops, [])["actions"], [["click", "1"]])
        items["3"] = "MenuItem Rotate 90° CCW @23,40"
        state["capability"]["controls"] = {"3": "Rotate 90° CCW"}
        self.assertEqual(ensemble.visual_step(state, ops, [])["probe"], ops)

    def test_notice_close_requires_explicit_non_editing_prompt(self):
        close = dict(kind="Button", name="Close", enabled=True)
        text = dict(kind="Text", name="A new version is available")
        rows = [close, text, dict(kind="Button", name="Install", enabled=True)]
        self.assertEqual(ensemble.notice_button("Updates", rows), close)
        self.assertIsNone(ensemble.notice_button("Save changes", rows))
        self.assertIsNone(ensemble.notice_button("Updates", rows + [close]))
        self.assertIsNone(ensemble.notice_button("Updates", rows + [dict(kind="Edit", name="")]))
        self.assertIsNone(ensemble.notice_button("Updates", [close, dict(text, name="new version, unsaved changes")]))


    def test_visual_identity_combines_frame_window_and_control_state(self):
        state = dict(frame_key="abc", view="editor", title="abc", size=[240, 90], items={"8": "Edit"})
        key = ensemble.view_key(1, 7, state)
        self.assertEqual(len(key), 16)
        self.assertNotEqual(key, ensemble.view_key(1, 8, state))
        self.assertNotEqual(key, ensemble.view_key(2, 7, state))
        self.assertNotEqual(key, ensemble.view_key(1, 7, dict(state, frame_key="efg")))
        self.assertNotEqual(key, ensemble.view_key(1, 7, dict(state, items={"8": "Undo"})))

    def test_format_prompt_requires_confirmed_save_and_matching_window(self):
        state = dict(view="popup", key="z", title="Save Options: PNG", items={"2": "Button OK @54,60"})
        saved = dict(commit=True, matched="visual", predicted={"before": "target"}, after="z", actions=["Save"])
        resume = ensemble.format_prompt("img.png", state, [saved])
        self.assertEqual(resume["actions"], [["click", "2"]])
        for bad in (dict(after="b"), dict(commit=False), dict(predicted={"before": "source"}),
                    dict(actions=["Save As"]), dict(matched="other")):
            self.assertIsNone(ensemble.format_prompt("img.png", state, [dict(saved, **bad)]))
        self.assertIsNone(ensemble.format_prompt("img.bmp", state, [saved]))
        state["items"]["4"] = "Button OK @12,99"
        self.assertIsNone(ensemble.format_prompt("img.png", state, [saved]))

    def test_verified_editor_can_take_over_riskier_text(self):
        names = {"seq.txt": "A", "ledger.csv": "B"}
        choices = {n: ["A", "B"] for n in names}
        rows = {"seq.txt": ["abc"], "ledger.csv": ["1234567"]}
        audit = {"keep": {n: [1] for n in names}}
        states = {"seq.txt": (0, 0, 0, {"probe": dict(control=True, trial="verified")}),
                  "ledger.csv": (0, 0, 0, {"probe": dict(selection_feedback=True)})}
        args = (states, names, choices, rows, audit)
        versions = {"A": "1", "B": "1"}
        self.assertEqual(ensemble.reassignment(*args, {}, versions), {"seq.txt": "B", "ledger.csv": "A"})
        known = {"capabilities": {"B": {"1": {".csv": {"written": 1}}}}}
        self.assertIsNone(ensemble.reassignment(*args, known, versions))
        choices["seq.txt"] = ["A"]
        self.assertIsNone(ensemble.reassignment(*args, {}, versions))

    def test_same_menu_after_verified_edit_is_not_a_loop(self):
        a = dict(before="frm", after="menu", actions=["Edit"], confirmed_audio=[])
        self.assertFalse(ensemble.stalled([a, dict(a, confirmed_audio=["swap"])]))
        self.assertTrue(ensemble.stalled([a, a]))

    def test_tree_navigation_uses_live_menu_and_validates_save(self):
        state = dict(invokable={"7": "geometry", "3": "save"}, dirty=False,
                     items={"7": "Button Image @6,8", "3": "Button Save @2,4"})
        step = ensemble.tree_step(state, ["cw", "flip"], [])
        self.assertEqual(step["actions"], [["click", "7"]])
        failed = [dict(actions=["Image"], menu_depth=0)]
        self.assertFalse(ensemble.tree_step(state, ["cw"], failed)["actions"])
        state.update(pending_op="cw", dirty=True)
        self.assertFalse(ensemble.tree_step(state, ["cw"], [])["actions"])
        state["invokable"]["9"] = "undo"
        self.assertEqual(ensemble.tree_step(state, ["cw"], [])["actions"], [["click", "3"]])
        self.assertFalse(ensemble.tree_step(state, ["flip"], [])["actions"])
        state.update(pending_op=None, checked_ops=["cw"], dirty=False)
        self.assertEqual(ensemble.tree_step(state, ["cw", "flip"], failed)["expect"], "geometry")
        self.assertIsNone(ensemble.canvas_control("Rotate View"))
        self.assertIsNone(ensemble.canvas_control("Save All"))
        self.assertEqual(ensemble.canvas_control("逆时针 90°"), "ccw")

    def test_repeated_unbound_surfaces_only_break_ties_in_the_same_medium(self):
        pool = {"plain": dict(signals=["save"]), "menu": dict(signals=["save", "menu"])}
        stats = dict(unbound=1, evidence={"missed_surface": 1})
        memory = dict(capabilities={key: {"v": {".wav": stats}} for key in ("x", "y")})
        order, reason = ensemble.responsive_order("a.wav", list(pool), pool, [], memory)
        self.assertEqual(order, ["menu", "plain"])
        self.assertEqual(reason["menu_bias"], 2)
        self.assertEqual(ensemble.responsive_order("x.csv", list(pool), pool, [], memory)[0], list(pool))
        del memory["capabilities"]["y"]
        self.assertEqual(ensemble.responsive_order("b.wav", list(pool), pool, [], memory)[0], list(pool))

    def test_feedback_reorders_without_losing_eligible_candidates(self):
        pool = {"x": {}, "y": {"signals": ["multiline"]}}
        choices = list(pool)
        self.assertEqual(ensemble.responsive_order("z.tsv", choices, pool, [], {})[0], choices)
        order, reason = ensemble.responsive_order("z.tsv", choices, pool, ["selection"], {})
        self.assertEqual(order, ["y", "x"])
        self.assertFalse(reason["transferred"])
        learned = {"capabilities": {"other": {"v": {".csv": {"evidence": {"buffer_probe": 1}}}}}}
        order, reason = ensemble.responsive_order("z.tsv", choices, pool, [], learned)
        self.assertEqual(order, ["y", "x"])
        self.assertTrue(reason["transferred"])
        self.assertFalse(ensemble.retry_evidence(["z.tsv"], learned))

    def test_local_overlay_not_masked_by_distant_cursor(self):
        first = Image.new("RGB", (800, 480), "black")
        panel = first.copy()
        panel.paste("#303030", (80, 31, 320, 382))
        panel.paste("white", (766, 433, 769, 437))
        regions = ensemble.changed_panels(first, panel)
        self.assertEqual(len(regions), 1)
        self.assertLess(regions[0][2], 400)
        self.assertFalse(ensemble.changed_panels(first, first))

    def test_menu_does_not_reset_verified_orientation(self):
        frame = Image.new("RGB", (640, 480), "black")
        overlay = frame.copy()
        overlay.paste("white", (90, 50, 190, 140))
        labels = {"0": "Flip Canvas Horizontal", "1": "90° Clockwise"}
        original = dict(view="editor", capability=dict(visible="partial", matched=1))
        popup = dict(key="menu", view="editor", capability=dict(controls=labels),
                     items={k: "ocr " + label + " @110,70" for k, label in labels.items()})
        items = {k: (label, 110, 70, "ocr", None) for k, label in labels.items()}
        self.assertIsNone(ensemble.visual_step(popup, ["mirror", "cw"], []))
        ensemble.observe_change((1, frame, {}, original), (1, overlay, items, popup), dict(actions=["open"]))
        self.assertTrue(popup["capability"]["occluded"])
        step = ensemble.visual_step(popup, ["mirror", "cw"], [])
        self.assertEqual(step["actions"], [["click", "1"]])
        self.assertTrue(step["final"])

    def test_unconfirmed_save_uses_only_unique_file_menu(self):
        state = dict(view="editor", capability=dict(controls={}, visible="target"), items={"7": "ocr File @10,6"})
        history = [dict(actions=["ctrl+s"], ineffective=True)]
        self.assertEqual(ensemble.visual_step(state, ["mirror"], history)["actions"], [["click", "7"]])
        state["items"]["8"] = "ocr File @20,9"
        self.assertIsNone(ensemble.visual_step(state, ["mirror"], history))

    def test_texture_preview_uses_entire_canvas(self):
        import numpy as np

        y, x = np.indices((180, 240))
        tile = ((x // 15 + y // 9) % 2 * 42 + 110 + y // 3).astype("uint8")
        src = np.stack([tile, tile, tile], axis=-1)
        view = Image.new("RGB", (430, 312), "white")
        view.paste(Image.fromarray(src).resize((220, 165)), (18, 87))
        self.assertTrue(ensemble.framed_preview(src, np.asarray(view)))
        self.assertFalse(ensemble.framed_preview(src[::-1], np.asarray(view)))
        view.paste("gray", (18, 87, 93, 161))
        self.assertFalse(ensemble.framed_preview(src, np.asarray(view)))

    def test_download_deadline_survives_trickle(self):
        with patch("urllib.request.urlopen") as fetch, patch.object(
                ensemble.time, "monotonic", side_effect=[0, 0, 3]):
            reply = fetch.return_value.__enter__.return_value
            reply.url, reply.status, reply.headers = "https://example.org/", 200, {}
            reply.read1.return_value = b"x"
            with self.assertRaises(TimeoutError):
                ensemble.fetch_release(reply.url, 2)
            reply.read1.assert_called_once()

    def test_learned_file_rejection_outweighs_single_slow_start(self):
        pool = {n: dict(desc="Text editor", version="1") for n in ("a", "b")}
        history = {n: {"1": {".csv": dict(written=0, failed=0, unbound=1, evidence={reason: 1})}}
                   for n, reason in zip(pool, ("format", "startup"))}
        self.assertEqual(ensemble.rank_candidates(pool, "v.csv", ["a", "b"], dict(capabilities=history)), ["b", "a"])
        for item in pool.values():
            item["version"] = "2"
        self.assertEqual(ensemble.rank_candidates(pool, "v.csv", ["a", "b"], dict(capabilities=history)), ["a", "b"])

    def test_editor_pool_checks_medium_and_unique_names(self):
        pool = {
            "photo": dict(desc="Photo editor", exe="Painter One.exe"),
            "viewer": dict(desc="Image viewer", exe="Viewer.exe"),
            "word": dict(desc="Text editor", exe="Write.exe"),
        }
        self.assertEqual(ensemble.resolve_choices(["PainterOne", "PHOTO", "Write"], pool, "x.png"), ["photo"])
        self.assertEqual(ensemble.resolve_choices(["viewer", "write"], pool, "x.tsv"), ["word"])
        pool["other"] = dict(pool["photo"])
        self.assertEqual(ensemble.resolve_choices(["PainterOne"], pool, "x.bmp"), [])
        self.assertFalse(ensemble.appropriate("file.csv", dict(desc="Photo viewer")))
        self.assertFalse(ensemble.appropriate("x.png", dict(desc="Disk imaging tool")))

    def test_audited_media_replaces_conflicting_instructions(self):
        work = {"x.wav": dict(effect="invert", strategy="invert", locator="invert"),
                "y.bmp": dict(effect="mirror")}
        audit = dict(keep={}, images={"y.bmp": ["cw"]}, audio={"x.wav": ["reverse"]})
        ensemble.reconcile_objectives(work, audit, {})
        self.assertNotIn("invert", str(work["x.wav"]))
        self.assertNotIn("mirror", str(work["y.bmp"]))
        self.assertEqual(work["x.wav"]["expected_audio"], ["reverse"])

    def test_search_observed_transforms_and_retry(self):
        controls = {"1": "Rotate CW", "2": "Rotate CCW", "3": "Save"}
        cap = dict(visible="source", controls=controls)
        state = dict(view="editor", capability=cap, items={k: "Button " + v for k, v in controls.items()})
        self.assertIsNone(ensemble.visual_step(state, ["mirror"], []))
        result = ensemble.visual_step(state, ["half"], [])
        self.assertFalse(result["final"])
        self.assertEqual(result["probe"], ["cw"])
        failed = [dict(ineffective=True, actions=["Rotate CW"])]
        result = ensemble.visual_step(state, ["half"], failed)
        self.assertEqual(result["probe"], ["ccw"])
        cap.update(visible="partial", observed=["ccw"])
        self.assertTrue(ensemble.visual_step(state, ["half"], failed)["final"])
        cap.update(visible="target")
        self.assertEqual(ensemble.visual_step(state, ["half"], [])["actions"], [["click", "3"]])
        cap.update(visible="ambiguous")
        self.assertIsNone(ensemble.visual_step(state, ["half"], []))

    def test_fractional_zoom_requires_distributed_inliers(self):
        import numpy as np

        rng = np.random.default_rng(416)
        image = Image.fromarray(rng.integers(0, 255, (85, 103, 3), dtype=np.uint8)).resize((410, 340))
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "photo.png"
            image.save(p)
            frame = Image.new("RGB", (500, 550), "gray")
            rotated = image.transpose(Image.Transpose.ROTATE_270)
            frame.paste(rotated.resize((306, 369)), (60, 70))
            # A low support ratio alone is insufficient for accepting a wrong angle.
            self.assertFalse(ensemble.picture_bound(p, frame, ["ccw"]))
            self.assertFalse(ensemble.picture_bound(p, frame, ["mirror"]))
            self.assertTrue(ensemble.picture_bound(p, frame, ["cw"]))

    def test_partial_save_retries_readback_only(self):
        with tempfile.TemporaryDirectory() as root, patch.object(ensemble.time, "sleep"):
            p = Path(root) / "output"
            p.write_bytes(b"in progress")
            with patch.object(ensemble.proof, "image_matches", side_effect=[OSError("truncated"), False, True]) as check:
                self.assertTrue(ensemble.completed_save(check, None, p, []))
                self.assertEqual(check.call_count, 3)
            self.assertFalse(ensemble.completed_save(lambda *a: False, None, p, []))
            self.assertEqual(p.read_bytes(), b"in progress")

    def test_menu_feedback_excludes_hover_only(self):
        frame = Image.new("RGB", (100, 100))
        before = (12, frame, {"0": ("Tools",)}, {"key": "a"})
        after = (12, frame, {"0": ("Tools",), "1": ("View",)}, {"key": "b"})
        event = dict(actions=["Tools"])
        ensemble.observe_change(before, after, event)
        self.assertEqual(after[3]["transition"]["appeared"], ["View"])
        self.assertNotIn("ineffective", event)
        ensemble.observe_change(after, after, event)
        self.assertTrue(event["ineffective"])

    def test_lattice_and_thin_traces(self):
        for paper, rule in ((241, 149), (91, 158)):
            im = Image.new("L", (530, 200), paper)
            for y in range(40, 161, 20):
                im.paste(rule, (0, y, 530, y + 1))
            for x in (38, 120, 203, 268):
                im.paste(rule, (x, 40, x + 1, 161))
            im.paste(11, (290, 70, 398, 71))
            self.assertEqual(ensemble.lattice(im)[2:], (0, 38))
            self.assertEqual(ensemble.strokes(im, 60, 80), [[290, 397]])
            self.assertEqual(ensemble.strokes(im, 40, 60), [])
            words = [(str(i + 1), 16, 50 + 20 * i) for i in range(6)] + [("Sample", 63, 70)]
            with patch.object(ensemble, "ocr", return_value=words) as read:
                cache = {}
                rows = ensemble.read_grid(im, cache)
                self.assertEqual([r["index"] for r in rows if r["traces"]], ["2"])
                self.assertEqual(ensemble.read_grid(im, cache), rows)
                read.assert_called_once()
        self.assertIsNone(ensemble.lattice(Image.new("RGB", (600, 220), "gray")))

    def test_rebind_row_from_independent_success(self):
        selected = dict(row="7", delta=dict(percent=34))
        steps = {"a": [dict(actions=["old label"], row_feedback=selected, written=True)], "b": []}
        t = dict(
            steps=steps,
            errors={},
            checks={"a": {"ok": True}},
            objectives={"a": {"effect": "pick"}},
            software={"a": "prior"},
        )
        with patch.object(ensemble.discovery, "decide", return_value={"lessons": {"a": "one row"}}):
            skills = ensemble.learn(t)["skills"]
        self.assertEqual(skills, [dict(rule="one row", origin="prior", binding="row")])
        state = dict(
            grid=[
                dict(index="3", values=["Stone", "C22", "Ready"]),
                dict(index="4", values=["Star", "C23", "Ready"]),
            ],
            items={"221": "row 3 Stone @20,180", "94": "row 4 Star @20,200"},
        )
        proposal = ensemble.row_analogy(state, "star", skills)
        self.assertEqual(proposal["actions"], [["click", "94"]])
        self.assertEqual(proposal["binding"], dict(origin="prior", row="4"))
        self.assertIsNone(ensemble.row_analogy(state, "star", []))
        for q in ("Ready", "C220", "Star Stone", "restart", ""):
            self.assertIsNone(ensemble.row_analogy(state, q, skills))
        state["items"]["229"] = "row 4 Other @20,205"
        self.assertIsNone(ensemble.row_analogy(state, "star", skills))

    def test_aligned_names_must_be_distinct(self):
        labels = [(100 * j, y, 80, 18, f"{j}-{y}") for y in (10, 30, 50) for j in range(3)]
        self.assertEqual(len(ensemble.aligned(labels, 400)), 3)
        labels[-3] = (*labels[-3][:4], "0-10")
        self.assertFalse(ensemble.aligned(labels, 400))

    def test_archive_confirmation_is_local_and_scoped(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "inputs"
            work = Path(d) / "delivery"
            stagebench.make(Path(d), src, 3, 0)
            shutil.copytree(src, work)
            n = "exhibits.zip"
            entry = "P22.txt"
            steps = [{"actions": [entry]}, {"actions": ["Delete from archive"]}]
            popup = ["1 object(s):", entry]

            def ok(labels, action=steps):
                return ensemble.scoped_member(work, n, action, labels, "remove " + entry)

            self.assertTrue(ok(popup))
            self.assertFalse(ok(popup + ["P23.txt"]))
            self.assertFalse(ok(["2 object(s):", entry]))
            self.assertFalse(ok(popup, [{"actions": ["P22.txt", "Delete file"]}]))
            self.assertFalse(ok(["1 object(s):", "P23.txt"]))
            self.assertFalse(ensemble.scoped_member(work, n, steps, popup, "other"))
            (work / n).write_bytes(b"changed")
            self.assertFalse(ok(popup))

    def test_cross_file_exhibition_gate(self):
        import zipfile

        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "inputs"
            work = Path(d) / "delivery"
            stagebench.make(Path(d), src, 3, 3)
            shutil.copytree(src, work)
            self.assertFalse(any(r["ok"] for r in stagebench.grade(src, work, 3).values()))
            f = work / "manifest.csv"
            f.write_bytes(b"\n".join(r for r in f.read_bytes().splitlines() if b"Withdrawn" not in r))
            for payload in (b"", b"!"):
                with zipfile.ZipFile(src / "exhibits.zip") as z, zipfile.ZipFile(
                    work / "exhibits.zip", "w"
                ) as out:
                    for n in z.namelist():
                        if n != "P55.txt":
                            out.writestr(n, z.read(n) + payload)
                checks = stagebench.grade(src, work, 3)
                self.assertTrue(checks["manifest.csv"]["ok"])
                self.assertEqual(checks["exhibits.zip"]["ok"], not payload)
            f.write_bytes(b"\n".join(f.read_bytes().splitlines()[1:]))
            self.assertFalse(stagebench.grade(src, work, 3)["manifest.csv"]["ok"])

    def test_extra_metadata_does_not_override_catalog(self):
        d = dict(
            exe="test.exe", url="https://example.org/tool.zip", digest="a" * 64, version="1", desc="Tool"
        )
        with patch.object(ensemble, "catalog", side_effect=lambda *_: {"keep": {}}):
            pool = ensemble.candidates(None, ["blocked"], dict(keep=d, blocked=d, other=d))
            self.assertEqual(set(pool), {"keep", "other"})
            self.assertEqual(pool["keep"], {})
            for change in (dict(exe="../tool.exe"), dict(url="file:///bad"), dict(digest="***")):
                with self.assertRaises(ValueError):
                    ensemble.candidates(None, [], dict(other=d | change))

    def test_motion_distinguishes_erased_from_shifted(self):
        before = Image.new("L", (320, 114), 242)
        before.paste(32, (67, 29, 120, 34))
        before.paste(64, (96, 49, 150, 54))
        cell = dict(x=15, y=32, height=20)
        after = before.copy()
        after.paste(220, (0, 22, 320, 42))
        self.assertEqual(ensemble.row_motion(before, after, cell), "blank")
        # A selection tint may suppress the column rules on the edited row.
        for x in range(162, 320, 8):
            before.paste(88, (x, 42, x + 1, 62))
        after.paste(52, (96, 29, 150, 34))
        self.assertEqual(ensemble.row_motion(before, after, cell), "unknown")
        after.paste(241, (0, 42, 320, 62))
        self.assertEqual(ensemble.row_motion(before, after, cell), "shifted")
        self.assertEqual(ensemble.row_motion(before, before, cell), "unknown")
        self.assertEqual(ensemble.row_motion(before, after, dict(cell, y=111)), "unknown")

    def test_mirror_respects_stroke_bounds(self):
        try:
            import fitz
        except ImportError:
            self.skipTest("PyMuPDF optional")
        self.assertTrue(fitz.open)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            out = Path(tmp) / "out"
            stagebench.make(Path(tmp), src, 4, 2)
            shutil.copytree(src, out)
            original = (src / "board.svg").read_bytes()
            for offset, correct in ((640, False), (641.89115, True)):
                (out / "board.svg").write_bytes(
                    original.replace(b"<g>", f'<g transform="translate({offset},0) scale(-1,1)">'.encode())
                )
                result = stagebench.grade(src, out, 4)
                self.assertEqual(result["board.svg"]["ok"], correct)
                self.assertFalse(result["shots.csv"]["ok"])

    def test_import_is_not_an_edit(self):
        v = dict(
            items={"81": "Button 撤销 ‘导入’ @1860,48", "1": "ocr 文件(F) @22,18"}, view="editor", title="doc"
        )
        self.assertTrue(ensemble.fresh_import(v))
        with patch.object(
            ensemble.discovery, "decide", return_value=dict(actions=[["key", "ctrl+a"]])
        ) as api:
            ensemble.predict("doc", v, {"effect": "edit"}, [])
            self.assertNotIn("1", api.call_args.args[1]["view"]["items"])
        v["items"]["81"] = "Button Undo Normalize @1860,48"
        self.assertFalse(ensemble.fresh_import(v))

    def test_model_must_identify_selected_row(self):
        state = dict(view="editor", title="grid", items={}, row_feedback={"row": "3"}, grid=[{"index": "3"}])
        with patch.object(
            ensemble.discovery, "decide", return_value={"row": "4", "shift": True, "key": "delete"}
        ):
            with self.assertRaisesRegex(ValueError, "Unconfirmed"):
                ensemble.predict("foo", state, {"effect": "local edit"}, [])
        with patch.object(
            ensemble.discovery, "decide", return_value={"row": "3", "shift": True, "key": "ctrl+-"}
        ):
            choice = ensemble.predict("foo", state, {"effect": "local edit"}, [])
        self.assertTrue(choice["shift"])
        self.assertEqual(choice["actions"], [["key", "ctrl+-"]])

    def test_bands_and_local_change(self):
        im = Image.new("RGB", (420, 220), (83, 88, 91))
        edit = im.copy()
        edit.paste((120, 100, 120), (180, 68, 232, 130))
        rows = [(12, 60, 58, 16, "X"), (12, 140, 58, 16, "Y")]
        self.assertFalse(ensemble.segments(im, rows))
        self.assertEqual(ensemble.segments(edit, rows), [("X", 180, 68, 231, 136)])
        self.assertEqual(ensemble.frame_delta(im, edit)["rect"], [180, 68, 231, 129])
        self.assertEqual(ensemble.frame_delta(im, im), {})

    def test_unverified_outputs_are_not_lessons(self):
        trace = dict(checks={"x": {"ok": False}}, errors={}, steps={"x": [{"written": True}]})
        with patch.object(ensemble.discovery, "decide") as model:
            self.assertEqual(ensemble.learn(trace), {})
            trace["checks"]["x"]["ok"] = True
            trace["errors"]["x"] = "uncertain"
            self.assertEqual(ensemble.learn(trace), {})
            trace["errors"].clear()
            trace["steps"]["x"] = [{}]
            self.assertEqual(ensemble.learn(trace), {})
            model.assert_not_called()

    def test_relocate_unique_label_only(self):
        hints = [["editor", "Foo"], ["popup", "Bar"]]
        state = dict(view="popup", items={"994": "ocr Bar @33,8"})
        history = [dict(actions=["Foo"], before="a", after="b")]
        self.assertEqual(ensemble.suggest(state, history, hints)["actions"], [["click", "994"]])
        self.assertIsNone(ensemble.suggest(state, [], hints))
        history[0]["after"] = "a"
        self.assertIsNone(ensemble.suggest(state, history, hints))
        history[0]["after"] = "b"
        state["items"]["777"] = "ocr Bar @66,78"
        self.assertIsNone(ensemble.suggest(state, history, hints))

    def test_verified_transfer_has_no_old_ids(self):
        steps = dict(a=[dict(actions=["Foo"], written=True)], b=[])
        t = dict(
            steps=steps,
            errors={},
            checks={"a": {"ok": True}, "b": {"ok": False}},
            objectives={"a": {"effect": "first"}},
            software={"a": "old"},
        )
        with patch.object(
            ensemble.discovery, "decide", return_value={"lessons": {"a": "keep order", "b": "bad"}}
        ):
            m = ensemble.learn(t)
        self.assertEqual(m, {"skills": [dict(rule="keep order", origin="old")]})
        with patch.object(
            ensemble.discovery, "decide", return_value={"work": {"x": {"transfer": 0}, "y": {"transfer": 1}}}
        ):
            work = ensemble.draft("goal", dict(x={}, y={}), m)
        self.assertEqual(work["x"]["skill"]["rule"], "keep order")
        self.assertNotIn("skill", work["y"])

    def test_local_format_and_path(self):
        path = Path("runner/fd-verify-83bklyq3/app/local")
        row = ("/fd-verify-83bklyq3/app/local/Documents/Editor", 90, 10)
        fmt = ("WAV (Microsoft)", 60, 50)
        self.assertTrue(ensemble.staged([row, fmt], path, "edit.wav"))
        for val in [
            "Documents",
            "/fd-verify-83bklyq3/other/local/Documents",
            "/fd-verify-83bklyq3/app/local/Documents/../bad",
        ]:
            self.assertFalse(ensemble.staged([(val, 90, 10), fmt], path, "edit.wav"))
        self.assertFalse(ensemble.staged([row, fmt], path, "edit.ogg"))
        self.assertFalse(ensemble.safe_label("分享到 audio.com"))
        self.assertFalse(ensemble.safe_label("Upload"))

    def test_original_branch_and_line_order(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for seed in (0, 1):
                src = root / str(seed)
                stagebench.make(root, src, 2, seed)
                out = root / ("out" + str(seed))
                shutil.copytree(src, out)
                self.assertFalse(any(c["ok"] for c in stagebench.grade(src, out, 2).values()))
                table = out / "rundown.tsv"
                table.write_bytes(b"\r\n".join(reversed(table.read_bytes().splitlines())))
                intro = out / "intro.txt"
                lines = intro.read_bytes().splitlines()
                intro.write_bytes(b"\r\n".join(lines[:-1] if seed else lines[1:]))
                self.assertTrue(all(c["ok"] for c in stagebench.grade(src, out, 2).values()))
                intro.write_bytes(b"\r\n".join(lines[1:] if seed else lines[:-1]))
                self.assertFalse(stagebench.grade(src, out, 2)["intro.txt"]["ok"])

    def test_track_position_and_source_offsets(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "work.mlt"
            stagebench.project(path, 5)
            fps, tracks = stagebench.mlt(path)
            self.assertEqual(fps, 25)
            self.assertEqual(len(tracks), 4)
            self.assertEqual(tracks[1][2][0], ["detail.mp4", 17, 15, 58])
            self.assertEqual(tracks[3][2][0][1], 21)

    def test_tinted_background_is_not_a_clip(self):
        im = Image.new("RGB", (520, 210), (47, 47, 47))
        im.paste((100, 100, 44), (0, 53, 260, 154))
        rows = [(8, 57, 153, 18, "top")]
        self.assertEqual(ensemble.segments(im, rows), [])
        im.paste((65, 85, 130), (179, 53, 223, 154))
        self.assertEqual(ensemble.segments(im, rows), [("top", 179, 66, 222, 142)])

    def test_duplicate_destination_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            folder = home / "Documents"
            folder.mkdir()
            (folder / "first.wav").write_bytes(b"a")
            (folder / "second.wav").write_bytes(b"b")
            with patch.object(ensemble.time, "sleep"):
                self.assertRaises(ValueError, ensemble.deliver, home, "result.wav", home)
            self.assertFalse((home / "result.wav").exists())

    def test_border_requires_unchanged_interior(self):
        from PIL import ImageDraw

        bg = Image.new("RGB", (240, 180), (60, 50, 70))
        selected = bg.copy()
        ImageDraw.Draw(selected).rectangle((16, 30, 90, 104), outline="cyan", width=2)
        self.assertEqual(ensemble.focus_ring(bg, selected, 30, 50), [16, 30, 75, 75])
        self.assertIsNone(ensemble.focus_ring(bg, selected, 160, 50))
        selected.paste((80, 100, 120), (16, 30, 91, 105))
        self.assertIsNone(ensemble.focus_ring(bg, selected, 30, 50))

    def test_focus_and_target_judged_separately(self):
        state = dict(selection={"selected_row": 2, "rows": [["11..42"], ["20..52"]]}, items={}, view="editor")
        with patch.object(
            ensemble.discovery, "decide", return_value=dict(target_row=1, key="delete")
        ) as model:
            self.assertFalse(ensemble.predict("x", state, {"effect": "remove first"}, [])["actions"])
            self.assertNotIn("selected_row", model.call_args.args[1])
            state["selection"]["selected_row"] = 1
            self.assertEqual(
                ensemble.predict("x", state, {"effect": "remove first"}, [])["actions"], [["key", "delete"]]
            )

    def test_empty_key_can_replan_but_must_confirm_row(self):
        state = dict(selection={"selected_row": 2, "rows": [["11..42"], ["20..52"]]}, items={}, view="editor")
        for row in (1, 2):
            replies = [dict(target_row=2, key=""), dict(target_row=row, key="delete")]
            with patch.object(ensemble.discovery, "decide", side_effect=replies):
                answer = ensemble.predict("x", state, {"effect": "remove second"}, [])
            self.assertEqual(bool(answer["actions"]), row == 2)

    def test_in_place_checkpoint(self):
        state = dict(view="editor", new_undo=True, items={"44": "Button Save @67,21"})
        self.assertIsNone(ensemble.pending_save(dict(state, imported=True)))
        self.assertIsNone(ensemble.pending_save(dict(state, view="popup")))
        self.assertIsNone(ensemble.pending_save(dict(state, new_undo=False)))
        self.assertEqual(ensemble.pending_save(state)["actions"], [["click", "44"]])
        state["items"]["12"] = "Button Save @700,150"
        self.assertIsNone(ensemble.pending_save(state))

    def test_absolute_editor_binding(self):
        target = Path("delivery/cut.test").resolve()
        self.assertTrue(ensemble.bound_copy("*" + target.as_posix() + " - Editor", target))
        self.assertFalse(ensemble.bound_copy(target.as_posix() + ".bak", target))
        self.assertFalse(ensemble.bound_copy("cut.test", target))

    def test_elided_bound_title(self):
        p = Path("test_work_area/experiment_01843529/delivery/production.mlt").resolve()
        label = "…" + p.as_posix()[-48:] + "* - Editor"
        self.assertTrue(ensemble.bound_copy(label, p))
        self.assertFalse(ensemble.bound_copy(label.replace("01843529", "01843528"), p))
        self.assertFalse(ensemble.bound_copy("…delivery/production.mlt", p))
        self.assertFalse(ensemble.bound_copy(label.replace(".mlt", ".mlt.bak"), p))

    def test_resolve_shortcut_and_reject_ambiguous_or_unsafe_archive(self):
        versions = ["a/view.exe", "b/view.exe"]
        d = {"exe": "view.exe"}
        with self.assertRaises(ValueError):
            ensemble.discovery.select_member(versions, d)
        self.assertEqual(ensemble.discovery.select_member(versions, dict(d, shortcut=versions[0])), Path(versions[0]))
        with tempfile.TemporaryDirectory() as root:
            archive = Path(root) / "test.zip"
            with ensemble.zipfile.ZipFile(archive, "w") as z:
                z.writestr("view.exe", "invalid")
                z.writestr("../escape.txt", "test")
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                ensemble.discovery.preflight(archive, d)
            with patch.object(ensemble, "candidates", return_value={"bad": d}), patch.object(
                ensemble, "package", return_value=archive
            ), patch.object(ensemble, "elect") as vote:
                pool, plan, selected = ensemble.choose(Path(root), "", ["f"], [], {})
                vote.assert_not_called()
                self.assertEqual((pool, selected), ({}, {}))
                self.assertIn("bad", plan["rejected"])

    def test_row_constraints_and_loop_detection(self):
        rows = list("abcdef")
        self.assertEqual(ensemble.selection(rows, [2, 3, 6]), list("bcf"))
        self.assertEqual(ensemble.cuts(6, [2, 3, 6]), [[3, 5], [0, 1]])
        for ids in (None, [], [1, 1], [2, 1], [True], [7], list(range(1, 7))):
            self.assertIsNone(ensemble.selection(rows, ids))
        event = dict(before="x", after="y", actions=["a"])
        self.assertFalse(ensemble.stalled([event, dict(event, after="z")]))
        self.assertTrue(ensemble.stalled([event, dict(event, after="z"), event]))

    def test_rollback_needs_a_real_change_and_restored_file(self):
        rows = ["old", "kept"]
        with tempfile.TemporaryDirectory() as root:
            d = Path(root) / "delivery"
            d.mkdir()
            p = d / "part.txt"
            for altered, restored in ((True, True), (False, True), (True, False)):
                p.write_text("old\nkept", "utf8")
                steps = []

                def input_event(app, keys, event):
                    event["actions"].extend(keys)
                    if "delete" in keys and altered:
                        p.write_text("wrong", "utf8")
                    if "ctrl+z" in keys and restored:
                        p.write_text("old\nkept", "utf8")

                with patch.object(ensemble.gui, "GetWindowText", return_value=p.name), patch.object(
                    ensemble, "target", return_value=3
                ), patch.object(ensemble, "guarded_input", side_effect=input_event), patch.object(
                    ensemble, "matching_editor", return_value=7
                ), patch.object(ensemble, "replace_selection", return_value=False), patch.object(
                    ensemble.roam, "render", return_value=Image.new("RGB", (1, 1))
                ), patch.object(ensemble.time, "sleep"), patch.object(
                    ensemble, "focus_child", side_effect=ValueError("Stop before typing")
                ), self.assertRaises(ValueError):
                    ensemble.text_commit((p.name, None, 3), (3, None, None, {"key": "v"}), rows, [2], p, steps)
                self.assertEqual(steps[1]["verified_undo"], altered and restored)
                self.assertEqual(steps[1]["restored"], restored)

    def test_geometry_uses_full_document_and_exif(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "opaque.jpg"
            frame = {"aspect": "竖"}
            self.assertIs(ensemble.studio.document_geometry(p, frame), frame)
            image = Image.new("RGB", (31, 19))
            image.save(p)
            self.assertEqual(ensemble.studio.document_geometry(p, frame)["aspect"], "横")
            orientation = image.getexif()
            orientation[274] = 6
            image.save(p, exif=orientation)
            self.assertEqual(ensemble.studio.document_geometry(p, frame)["pixels"], [19, 31])

    def test_memory_ranks_verified_replacement_first(self):
        t = dict(
            steps={"a": [dict(actions=["failed"], mismatch=True), dict(actions=["verified"], written=True)]},
            errors={},
            checks={"a": {"ok": True}},
            objectives={"a": {"effect": "keep"}},
            software={"a": "second"},
            plan={"choices": {"a": ["first", "second"]}},
        )
        with patch.object(ensemble.discovery, "decide", return_value={"lessons": {}}) as reason:
            memo = ensemble.learn(t)
        self.assertEqual(memo["plan"]["choices"]["a"], ["second", "first"])
        self.assertNotIn("failed", str(reason.call_args.args[1]))
        self.assertEqual(t["plan"]["choices"]["a"][0], "first")

    def test_temporary_enumeration_failure_is_bounded(self):
        transient = ensemble.gui.error(2, "EnumWindows", "transient")
        with patch.object(ensemble.gui, "EnumWindows", side_effect=[transient, None]) as enum:
            self.assertEqual(ensemble.roam.handles(None), [])
            self.assertEqual(enum.call_count, 2)
        with patch.object(ensemble.gui, "EnumWindows", side_effect=transient) as enum, self.assertRaises(
            ensemble.gui.error
        ):
            ensemble.roam.handles(None)
        self.assertEqual(enum.call_count, 3)

    def test_late_overwrite_does_not_count_as_save(self):
        with tempfile.TemporaryDirectory() as root:
            d = Path(root) / "delivery"
            d.mkdir()
            p = d / "a.png"
            p.write_bytes(b"original")
            prior = ensemble.hashlib.sha256(p.read_bytes()).digest()

            def dialog(proc, layer, path, bridge, report):
                if layer == 3:
                    path.write_bytes(b"result")

            with patch.object(ensemble.roam, "handles", side_effect=[[2], [2], [1], [3], [1]]), patch.object(
                ensemble.gui, "GetClassName", return_value="#32770"
            ), patch.object(ensemble.roam, "children", return_value=[]), patch.object(
                ensemble.roam, "file_edit", return_value=True
            ), patch.object(ensemble.gui, "IsWindowEnabled", return_value=True), patch.object(
                ensemble.relay, "dialog", side_effect=dialog
            ) as confirm, patch.object(ensemble.time, "sleep"):
                ensemble.confirm_save_copy(None, 1, p, None, {}, prior)
            self.assertEqual(confirm.call_count, 2)
            self.assertEqual(p.read_bytes(), b"result")

    def test_exclude_console_entrypoint(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "x.exe"
            header = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0" + bytes(88)
            p.write_bytes(header + b"\x03\0")
            with self.assertRaisesRegex(ValueError, "GUI executable"):
                ensemble.gui_binary(p)
            p.write_bytes(header + b"\x02\0")
            self.assertEqual(ensemble.gui_binary(p), p)

    def test_generic_rotation_must_have_one_matching_sibling(self):
        resolve = ensemble.studio.directed_command
        a = {str(i): ("Tools > " + label, i) for i, label in enumerate(
            ["Rotation", "Rotate Right", "Rotate Left", "Rotate Right 180"]
        )}
        self.assertEqual(resolve(a["0"], "顺时针转90度", a), a["1"])
        self.assertEqual(resolve(a["0"], "90 degrees counterclockwise", a), a["2"])
        self.assertEqual(resolve(a["0"], "顺时针转45度", a), a["0"])
        self.assertEqual(resolve(a["0"], "转90度", a), a["0"])
        a["4"] = ("Tools > Rotate 90 CW", 4)
        self.assertEqual(resolve(a["0"], "顺时针转90度", a), a["0"])

    def test_contradictory_text_lesson_cannot_propagate(self):
        t = dict(
            steps={"x": [dict(actions=["pick"], verified=True, written=True)], "y": []},
            errors={}, checks={"x": {"ok": True}}, objectives={"x": {"effect": "keep matches"}},
            software={"x": "editor"},
        )
        replies = [{"lessons": {"x": "remove matches"}}, {"valid": {"x": False}}]
        with patch.object(ensemble.discovery, "decide", side_effect=replies):
            self.assertEqual(ensemble.learn(t)["skills"], [])

    def test_overwrite_requires_current_save_and_exact_filename(self):
        with tempfile.TemporaryDirectory() as root:
            d = Path(root) / "delivery"
            d.mkdir()
            p = d / "test.png"
            p.write_bytes(b"old")
            rows = [dict(kind="Text", name="test.png 已存在。\r\n要替换它吗?")]
            confirm = ensemble.studio.confirm_bound_copy
            self.assertTrue(confirm(rows, p, True))
            self.assertFalse(confirm(rows, p, False))
            self.assertFalse(confirm([dict(kind="Text", name="other." + rows[0]["name"])], p, True))
            self.assertFalse(confirm(rows * 2, p, True))

    def test_compiled_filter_join_and_sort(self):
        p = ensemble.proof
        tables = {
            "values": [["id", "a", "b"], ["r", "9", "3"], ["s", "8.4", "2.8"], ["t", "5", "2"]],
            "ledger": [["3", "s+r"], ["6", "s+t"], ["12", "s"]],
        }
        rules = {
            "ledger": {"header": 0, "and": [[2, "allin", "values", 1]], "sort": [1, "desc", "number"]},
            "values": {"header": 1, "and": [[["/", 2, 3], ">=", 3]]},
        }
        ids = p.evaluate(tables, rules)
        self.assertEqual(ids, {"values": [1, 2, 3], "ledger": [3, 1]})
        spec = {k: {"keep": [1]} for k in ids}
        audit = dict(keep=ids, images={}, filters=rules)
        changed = ensemble.reconcile_objectives(spec, audit, tables)
        self.assertEqual(changed["ledger"]["proposed"], [1])
        self.assertTrue(spec["ledger"]["ordered"])
        self.assertIsNone(ensemble.selection(tables["ledger"], [3, 1]))
        self.assertEqual(ensemble.selection(tables["ledger"], [3, 1], True), [["12", "s"], ["3", "s+r"]])
        self.assertIsNone(ensemble.selection(tables["ledger"], [1, 1], True))

    def test_no_executable_predicates_and_no_circular_joins(self):
        p = ensemble.proof
        rows = {"x": [["a", "1"]]}
        for condition in ([1, "in", "x", 1], [0, "==", "a"], [1, "exec", "1"], [True, "==", "a"]):
            with self.assertRaises(ValueError):
                p.evaluate(rows, {"x": {"header": 0, "and": [condition]}})
        self.assertEqual(p.fields('x,"a,b",y'), ["x", "a,b", "y"])
        self.assertEqual(p.number("08:30"), 510)
        with self.assertRaises(ValueError):
            p.number("nan")

    def test_clock_boundary_with_join(self):
        p = ensemble.proof
        tables = {"x": [["G", "08:59"], ["B", "09:00"]], "y": [["B", "yes"], ["G", "yes"], ["B", "no"]]}
        filters = {"x": {"header": 0, "and": [[2, ">=", "09:00"]]},
                   "y": {"header": 0, "and": [[2, "==", "yes"], [1, "in", "x", 1]]}}
        self.assertEqual(p.evaluate(tables, filters), {"x": [2], "y": [1]})

    def test_compare_actual_asymmetric_pixels(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "a.png", Path(d) / "b.png"
            im = Image.new("RGB", (19, 8))
            im.putpixel((0, 1), (5, 7, 9))
            im.save(src)
            im.transpose(Image.Transpose.ROTATE_90).save(dst)
            self.assertFalse(ensemble.proof.image_matches(src, dst, ["cw"]))
            self.assertTrue(ensemble.proof.image_matches(src, dst, ["ccw"]))

    def test_bad_gui_package_refills_from_untried_metadata(self):
        raw = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0" + bytes(88)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pool = {}
            for name, kind in (("console", 3), ("gui", 2)):
                p = root / (name + ".zip")
                with ensemble.zipfile.ZipFile(p, "w") as z:
                    z.writestr("test.exe", raw + kind.to_bytes(2, "little"))
                key = ensemble.hashlib.sha256(p.read_bytes()).hexdigest()
                p.rename(root / (key + ".zip"))
                pool[name] = dict(exe="test.exe", url="https://example.org/test.zip", digest=key)
            with patch.object(ensemble, "elect", side_effect=lambda pool, *_: {"choices": {"x": [next(iter(pool))]}}):
                result = ensemble.prepare(root, pool, [dict(goal="test", names=["x"])])
            self.assertFalse(result["fetch"]["console"]["eligible"])
            self.assertTrue(result["fetch"]["gui"]["eligible"])
            self.assertEqual(len(result["rounds"]), 2)

    def test_image_election_cannot_fall_back_to_plain_text(self):
        pool = {"writer": {"desc": "Text editor"}, "canvas": {"desc": "Photo editor"}}
        with patch.object(ensemble.discovery, "decide", return_value={"choices": {
            "x.bmp": ["writer", "canvas"], "y.txt": ["writer"]
        }}):
            plan = ensemble.elect(pool, "edit", ["x.bmp", "y.txt"])
        self.assertEqual(plan["choices"], {"x.bmp": ["canvas"], "y.txt": ["writer"]})
        self.assertFalse(ensemble.appropriate("x.BMP", pool["writer"]))
        self.assertTrue(ensemble.appropriate("x.md", pool["writer"]))

    def test_paragraph_join_is_lossless(self):
        text = ['key ""', 'value "Language: X"', '', 'key "a"', 'value "A"', '',
                'key "b"', 'value "B"', '', 'key "c"', 'value "C"']
        answer = {"filters": {
            "list": {"header": 1, "and": [[2, "==", "yes"]]},
            "body": {"header": 0, "and": [[1, "in", "list", 1]]},
        }}
        with patch.object(ensemble.discovery, "decide", return_value=answer):
            result = ensemble.proof.derive("", {"list": ["id,show", "a,yes", "b,no", "c,yes"], "body": text}, {})
        self.assertEqual(result["keep"]["body"], [1, 2, 3, 4, 5, 9, 10, 11])
        self.assertEqual(result["headers_adjusted"]["body"]["detected"], 1)
        self.assertFalse(ensemble.proof.records(text[:-1])[1])

    def test_header_cannot_bypass_constraints(self):
        rows = [["J1", "R5", "X"], ["J2", "P4", "Y"], ["J4", "D3", "X"], ["J9", "Z8", "Y"]]
        proof = ensemble.proof
        ids, adjusted = proof.check_records({"data": rows}, {"data": {"header": 1, "and": [[3, "==", "Y"]]}},
                                            {"data": []})
        self.assertEqual((ids["data"], adjusted["data"]["detected"]), ([2, 4], 0))
        self.assertIsNone(proof.header_hint([["id", "unit", "status"]] + rows))

    def test_unanswered_nomination_finds_plain_editor(self):
        pool = {"a": {"desc": "Code editor"}, "b": {"desc": "Terminal text editor"}}
        with patch.object(ensemble.discovery, "decide", return_value={"choices": {}}):
            self.assertEqual(ensemble.elect(pool, "", ["a.md"])["choices"]["a.md"], ["a"])

    def test_resolve_single_architecture_variant(self):
        with patch.dict(ensemble.os.environ, {"PROCESSOR_ARCHITECTURE": "AMD64"}):
            select = ensemble.discovery.select_member
            self.assertEqual(select(["App.exe"], {"exe": "App64.exe"}), Path("App.exe"))
            with self.assertRaises(ValueError):
                select(["a/App.exe", "b/App.exe"], {"exe": "App64.exe"})

    def test_image_binding_needs_pixel_agreement(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "sample.png"
            photo = Image.effect_noise((360, 250), 65).convert("RGB")
            photo.save(p)
            frame = Image.new("RGB", (640, 480))
            frame.paste(photo, (130, 104))
            self.assertTrue(ensemble.picture_bound(p, frame))
            frame.paste("white", (130, 104, 380, 354))
            self.assertFalse(ensemble.picture_bound(p, frame))

    def test_custom_copies_reject_changed_sources_and_missing_proof(self):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root)
            (out / "inputs").mkdir()
            (out / "delivery").mkdir()
            a = out / "inputs" / "a.csv"
            b = out / "inputs" / "b.txt"
            for src in [a, b]:
                src.write_text("key\n01\n02", "utf8")
            with self.assertRaises(ValueError):
                stagebench.custom_sources([a, a])
            self.assertEqual(list(stagebench.custom_sources([a, b])), [a.name, b.name])
            n = a.name
            (out / "delivery" / n).write_text("key\n02", "utf8")
            trace = dict(steps={n: [dict(written=True)]})
            original = {n: stagebench.digest(a)}
            self.assertFalse(stagebench.check_copies(out, trace, [n], original)[n]["ok"])
            trace["audit"] = dict(keep={n: [1, 3]}, filters={n: {}})
            self.assertTrue(stagebench.check_copies(out, trace, [n], original)[n]["ok"])
            alias = out / "inputs" / ".."
            self.assertTrue(stagebench.check_copies(alias, trace, [n], original)[n]["ok"])
            a.write_text("key\n03\n02", "utf8")
            self.assertFalse(stagebench.check_copies(out, trace, [n], original)[n]["ok"])

    def test_media_fallback_and_controls_evidence(self):
        pool = {
            "a": {"desc": "Photo editor"},
            "b": {"desc": "Cross-platform sound editor"},
            "c": {"desc": "Animated taskbar and photo wallpaper"},
        }
        with patch.object(ensemble.discovery, "decide", return_value={"choices": {}}):
            self.assertEqual(ensemble.elect(pool, "", ["p.png", "s.wav"])["choices"],
                             {"p.png": ["a"], "s.wav": ["b"]})
        sample = "Rotate Left".encode("utf-16-le") + b" Save As "
        self.assertEqual(ensemble.signal_probe(sample), ["geometry", "save"])

    def test_version_scoped_memory_ranks_and_keeps_failed_editors(self):
        pool = {name: {"desc": "Text editor", "version": "2"} for name in ("a", "b")}
        memory = {"capabilities": {"b": {"2": {".csv": dict(written=2, unbound=0, failed=0)}}}}
        order = ensemble.rank_candidates(pool, "next.tsv", ["a"], memory)
        self.assertEqual(order, ["b", "a"])
        pool["b"]["version"] = "3"
        self.assertEqual(ensemble.rank_candidates(pool, "next.tsv", ["a"], memory), ["a", "b"])
        self.assertEqual(ensemble.rank_candidates(pool, "next.bmp", ["a"], memory), [])

    def test_canvas_feedback_before_and_after_rotation(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / "sample.bmp"
            source = Image.effect_noise((380, 280), 75).convert("RGB")
            source.save(p)
            picture = source.transpose(Image.Transpose.ROTATE_90)
            items = {"3": ("Rotate left", 0, 0, "command", 10)}
            self.assertEqual(ensemble.canvas_probe(p, source, items, ["ccw"])["visible"], "source")
            observed = ensemble.canvas_probe(p, picture, items, ["ccw"])
            self.assertEqual(observed["visible"], "target")
            self.assertEqual(observed["controls"], {"3": "Rotate left"})
            self.assertNotIn("visible", ensemble.canvas_probe(p, picture, items, ["cw"]))

    def test_single_portable_requires_digest_and_confirmed_name(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            entry = dict(url="https://example.org/setup.exe", exe="setup.exe", portable=True, version="1",
                         manifest="https://raw.githubusercontent.com/microsoft/winget-pkgs/master/test.yaml",
                         desc="Text editor", digest="0"*64)
            with patch.object(ensemble, "catalog", return_value={}):
                with self.assertRaises(ValueError):
                    ensemble.candidates(path, [], {"unsafe": entry})
                entry.update(url="https://example.org/test.exe", exe="test.exe")
                info = ensemble.candidates(path, [], {"single": entry})["single"]
            self.assertTrue(info["single"])
            ensemble.package(path, info).write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "Changed portable"):
                ensemble.unpack(path, info, path / "worker")


class TextRecoveryTests(unittest.TestCase):
    def exercise(self, first, *, mode="parallel", blocked=False, title="sheet.csv"):
        from contextlib import ExitStack
        from unittest.mock import Mock

        name = "sheet.csv"
        source, expected = ["n", "5"], ["n,squared", "5,25"]
        ids = [1, 2]
        audit = dict(keep={name: ids}, filters={name: {}}, images={}, rows={name: expected})
        pool = {k: dict(version="1", desc="Text editor") for k in ("a", "b")}
        plan = dict(choices={name: ["a", "b"]}, reused=False)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ("inputs", "delivery"):
            (root / folder).mkdir()
            (root / folder / name).write_text("\n".join(source), "utf8")

        def screen(app, *args):
            h = app[2]
            state = first if h == 7 and first and (blocked or not shown) else "editor"
            shown.append(state)
            info = dict(key=str(len(shown)), title=name, items={}, view="popup" if state == "popup" else "editor")
            if state == "grid":
                info["grid"] = [{"index": "1"}]
            return (9 if state == "popup" else h, None, {}, info)

        def commit(app, state, rows, keep, path, *args):
            self.assertEqual(state[0], app[2])
            self.assertEqual((rows, keep, state[3]["computed_rows"]), (source, ids, expected))
            path.write_text("\n".join(expected), "utf8")

        shown = []
        with ExitStack() as stack:
            def mock(obj, key, **kwargs):
                return stack.enter_context(patch.object(obj, key, **kwargs))

            mock(ensemble.roam, "private_desktop")
            mock(ensemble.panels, "build")
            mock(ensemble.panels, "Bridge")
            mock(ensemble, "ocr")
            mock(ensemble, "draft", return_value={name: {}})
            mock(ensemble.proof, "derive", return_value=audit)
            mock(ensemble, "choose", return_value=(pool, plan, {name: "a"}))
            mock(ensemble, "start", return_value=(Mock(), 0))
            mock(ensemble, "load_window", side_effect=[7, 8])
            mock(ensemble.gui, "GetClassName", return_value="Test")
            mock(ensemble.gui, "GetWindowText", side_effect=lambda h: title if h == 7 else name)
            mock(ensemble.gui, "IsWindowEnabled", return_value=True)
            mock(ensemble.relay, "active")
            mock(ensemble, "target", side_effect=lambda p, h: 9 if blocked and h == 7 else h)
            mock(ensemble, "matching_editor", return_value=None)
            probe = mock(ensemble.trialedit, "probe", return_value={"control": True})
            mock(ensemble, "neighbors", return_value=[])
            mock(ensemble, "screen", side_effect=screen)
            mock(ensemble, "observe", return_value={})
            mock(ensemble, "predict", return_value={"actions": []})
            action = mock(ensemble, "act", side_effect=ValueError("Unsafe fallback"))
            write = mock(ensemble, "text_commit", side_effect=commit)
            req = dict(names=[name], work=str(root / "delivery"), goal="square", cache=str(root), mode=mode, exclude=[])
            result = ensemble.run(root, req, None)
            self.assertEqual(result["errors"], {})
            action.assert_not_called()
            write.assert_called_once()
            self.assertEqual(result["verified_rows"], {name: True})
            return write.call_args.args[0][2], probe.call_count

    def test_popup_closes_before_edit(self):
        self.assertEqual(self.exercise("popup"), (7, 1))

    def test_blocked_modal_switches_and_reprobes(self):
        self.assertEqual(self.exercise("popup", mode="serial", blocked=True), (8, 2))

    def test_grid_and_changed_filename_never_receive_text(self):
        self.assertEqual(self.exercise("grid"), (8, 2))
        self.assertEqual(self.exercise("editor", title="other.csv"), (8, 2))
        self.assertEqual(self.exercise("editor", title=r"Z:\another\sheet.csv"), (8, 2))
