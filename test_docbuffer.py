"""Check ambiguous controls, evidence attribution and release-local retries."""

import unittest
from unittest.mock import Mock, patch

import docbuffer
import ensemble
import skillstore
import trialedit


class ReadbackTests(unittest.TestCase):
    def setUp(self):
        clock = patch.object(docbuffer.time, "sleep")
        clock.start()
        self.addCleanup(clock.stop)
        self.event = dict(method="document_buffer", source_verified=True, buffer_verified=True)
        self.path = Mock()
        self.block = PermissionError("private file name")
        self.content = b"one\ntwo\n"

    def check_disk(self, *reads, bound=lambda: True, **kwargs):
        self.path.read_bytes.side_effect = reads
        return docbuffer._verify_saved(self.path, ["one", "two"], self.event, bound, **kwargs)

    def test_interrupted_read_needs_a_new_stable_pair(self):
        for phase, prefix in (("initial", []), ("confirm", [self.content])):
            with self.subTest(phase=phase):
                self.event.clear()
                self.path.reset_mock()
                self.assertTrue(self.check_disk(*prefix, self.block, self.content, self.content))
                self.assertEqual(self.event["denied_phase"], phase)
                self.assertEqual(self.event["read_denials"], 1)
                self.assertEqual(self.event["stable_reads"], 2)
                self.assertEqual(self.path.read_bytes.call_count, len(prefix) + 3)
                self.assertNotIn("private", str(self.event))

    def test_partial_utf8_does_not_count_as_a_stable_read(self):
        self.assertTrue(self.check_disk(b"one\n\xe6", self.content, self.content))
        self.assertEqual(self.path.read_bytes.call_count, 3)

    def test_acknowledged_notice_is_not_replayed(self):
        def acknowledge(stable):
            self.assertTrue(stable())
            self.event["resumed_save"] = True
        notice = Mock(side_effect=acknowledge)
        data = self.content
        self.assertTrue(self.check_disk(data, data, self.block, data, data, resume=notice))
        notice.assert_called_once()

    def test_notice_requires_fresh_evidence_after_denial(self):
        confirmed = []
        def acknowledge(stable):
            if stable():
                confirmed.append(True)
        data = self.content
        self.assertTrue(self.check_disk(data, self.block, data, data, data, resume=acknowledge))
        self.assertEqual(confirmed, [True])
        self.assertEqual(self.event["denied_phase"], "notice")

    def test_invalid_binding_after_denial_prevents_read(self):
        guard = Mock(side_effect=[True, False])
        with self.assertRaises(ValueError):
            self.check_disk(self.block, self.content, self.content, bound=guard)
        self.assertEqual(self.path.read_bytes.call_count, 1)
        self.assertNotIn("written", self.event)

    def test_source_denial_is_not_a_destination_retry(self):
        with self.assertRaises(PermissionError):
            self.check_disk(self.content, bound=Mock(side_effect=self.block))
        self.path.read_bytes.assert_not_called()
        self.assertNotIn("read_denials", self.event)

    def test_changed_payload_or_lost_control_is_not_recovered(self):
        data = self.content
        for second, valid in ((data.replace(b"\n", b"\r\n"), True), (data, False)):
            with self.assertRaises(ValueError):
                self.check_disk(data, self.block, data, second, confirm=lambda: valid)
            self.assertNotIn("written", self.event)

    def test_save_mismatch_remains_recognizable_to_learning(self):
        with self.assertRaisesRegex(ValueError, "saved content mismatch"):
            self.check_disk(*([b"old"] * 16))
        self.assertNotIn("written", self.event)

    def test_recent_write_evidence_extends_observation_only(self):
        self.event.update(source_verified=True, buffer_verified=True)
        prior = Mock(st_dev=1, st_ino=2, st_mtime_ns=3, st_size=64)
        self.path.stat.return_value = Mock(st_dev=1, st_ino=2, st_mtime_ns=4, st_size=len(self.content), st_nlink=1)
        self.assertTrue(self.check_disk(*([self.block] * 5), self.content, self.content, prior=prior))
        self.assertTrue(self.event["write_progress"])
        self.assertEqual(self.event["stable_reads"], 2)
        self.assertEqual(self.path.read_bytes.call_count, 7)

    def test_extension_never_substitutes_for_readable_bytes(self):
        self.event.update(source_verified=True, buffer_verified=True)
        prior = Mock(st_dev=1, st_ino=2, st_mtime_ns=3, st_size=64)
        self.path.stat.return_value = Mock(st_dev=1, st_ino=2, st_mtime_ns=4, st_size=len(self.content), st_nlink=1)
        with self.assertRaisesRegex(ValueError, "read access denied"):
            self.check_disk(*([self.block] * 16), prior=prior)
        self.assertTrue(self.event["write_progress"])
        self.assertNotIn("written", self.event)
        self.assertEqual(self.path.read_bytes.call_count, 10)

    def test_no_extension_for_stale_foreign_or_wrong_length_output(self):
        prior = Mock(st_dev=1, st_ino=2, st_mtime_ns=3, st_size=64)
        for change in (dict(st_dev=2), dict(st_nlink=2), dict(st_mtime_ns=3), dict(st_size=0), dict(st_size=55)):
            self.event = dict(source_verified=True, buffer_verified=True)
            self.path.reset_mock()
            self.path.stat.return_value = Mock(**dict(dict(st_dev=1, st_ino=2, st_mtime_ns=4,
                                                           st_size=len(self.content), st_nlink=1), **change))
            with self.assertRaisesRegex(ValueError, "read access denied"):
                self.check_disk(*([self.block] * 16), prior=prior)
            self.assertNotIn("write_progress", self.event)
            self.assertEqual(self.path.read_bytes.call_count, 5)

    def test_stable_atomic_replacement_can_extend_but_switching_again_aborts(self):
        prior = Mock(st_dev=1, st_ino=1, st_mtime_ns=2, st_size=22)
        current = Mock(st_dev=1, st_ino=2, st_mtime_ns=3, st_size=len(self.content), st_nlink=1)
        self.path.stat.return_value = current
        self.assertTrue(self.check_disk(*([self.block] * 5), self.content, self.content, prior=prior))
        self.event = dict(source_verified=True, buffer_verified=True)
        other = Mock(st_dev=1, st_ino=4, st_mtime_ns=3, st_size=len(self.content), st_nlink=1)
        self.path.stat.side_effect = [current] * 3 + [other]
        with self.assertRaisesRegex(ValueError, "Changed save result"):
            self.check_disk(*([self.block] * 5), self.content, self.content, prior=prior)
        self.assertNotIn("written", self.event)

    def test_denial_budget_is_bounded_and_specific(self):
        with self.assertRaisesRegex(ValueError, "^Saved output read access denied$"):
            self.check_disk(*([self.block] * 16))
        self.assertEqual(self.path.read_bytes.call_count, 5)
        self.assertTrue(self.event["read_exhausted"])
        self.assertNotIn("written", self.event)
        self.event = dict(learned_recovery=["read_denied"])
        self.assertTrue(self.check_disk(*([self.block] * 5), self.content, self.content))
        self.event = dict(learned_recovery=["read_denied"])
        self.path.reset_mock()
        with self.assertRaises(ValueError):
            self.check_disk(*([self.block] * 16))
        self.assertEqual(self.path.read_bytes.call_count, 10)

    def counts(self, *, error=None, accepted=False, later=False):
        name = "table.csv"
        trace = dict(attempts=[dict(name=name, id="first", version="1", bound=True)],
                     checks={name: dict(ok=accepted)}, software={name: "first"}, steps={name: [self.event]})
        if error:
            trace["runs"] = [dict(name=name, editor="first", error=error)]
        if later:
            trace["attempts"].append(dict(name=name, id="next", version="1", bound=True))
            trace["software"][name] = "next"
            trace["steps"][name].append(dict(self.event, editor="next", read_exhausted=True,
                                                  read_denials=5, denied_phase="initial"))
        memory = dict(capabilities={}, skills=[])
        skillstore._record(memory, trace, {})
        return memory["capabilities"]["first"]["1"][".csv"]

    def test_denied_verification_is_neither_a_success_nor_an_incompatible_editor(self):
        self.event.update(read_denials=5, denied_phase="confirm", read_exhausted=True, reset_copy=True)
        counts = self.counts(error="Saved output read access denied", later=True)
        self.assertEqual(counts["evidence"], {"read_denied": 1})
        self.assertEqual((counts["written"], counts["failed"], counts["uncertain"]), (0, 0, 1))
        self.assertTrue(skillstore._valid([], {"first": {"1": {".csv": counts}}}))
        self.assertEqual(self.counts(error="Access denied")["failed"], 1)

    def test_later_denial_does_not_erase_first_editor_failure(self):
        self.assertEqual(self.counts(error="Saved output read access denied", later=True)["failed"], 1)

    def test_unconfirmed_stage_does_not_clear_a_failure(self):
        self.event.update(read_denials=5, read_exhausted=True, reset_copy=True)
        counts = self.counts(error="Saved output read access denied")
        self.assertEqual(counts["failed"], 1)
        self.assertNotIn("read_denied", counts["evidence"])

    def test_recovered_delay_learned_only_with_external_acceptance(self):
        self.event.update(read_denials=1, denied_phase="initial", stable_reads=2, written=True, verified=True)
        self.assertEqual(self.counts(accepted=True)["evidence"]["read_denied"], 1)
        self.assertNotIn("read_denied", self.counts().get("evidence", {}))
        self.event["stable_reads"] = 1
        self.assertNotIn("read_denied", self.counts(accepted=True).get("evidence", {}))


class DocumentTests(unittest.TestCase):
    def test_managed_document_requires_one_focusable_pane(self):
        view = dict(id=0, kind="Document", enabled=True, focusable=True)
        self.assertEqual(docbuffer.document([view]), view)
        for rows in ([view, view], [dict(view, enabled=False)], [dict(view, focusable=False)],
                     [dict(view, kind="Text")]):
            self.assertIsNone(docbuffer.document(rows))

    def test_filename_decoration_does_not_allow_a_different_filename(self):
        before = "[input.csv] - Editor"
        self.assertTrue(trialedit.marked_title(before, "[input.csv *] - Editor"))
        self.assertTrue(trialedit.marked_title(before, "*" + before))
        for after in ("[other.csv *] - Editor", "[input.csv *] - Other", "[input*.csv] - Editor",
                      "[input.csv **] - Editor", "[input.csv *] - Editor / input.csv"):
            self.assertFalse(trialedit.marked_title(before, after))

    def test_localized_mnemonics_still_require_unambiguous_save(self):
        save = ("文件(F) > 保存(S)", 2, True)
        self.assertEqual(trialedit.save_command([save]), save[:2])
        self.assertIsNone(trialedit.save_command([save, ("File > Save", 3, True)]))
        self.assertIsNone(trialedit.save_command([("文件(F) > 另存为(A)", 2, True)]))

    def test_edit_mode_requires_unique_enabled_button(self):
        row = dict(kind="Button", name="切换到编辑模式 (F2)", enabled=True)
        self.assertEqual(docbuffer.button([row], mode=True), row)
        self.assertIsNone(docbuffer.button([row, row], mode=True))
        self.assertIsNone(docbuffer.button([dict(row, enabled=False)], mode=True))
        self.assertIsNone(docbuffer.button([row]))

    def test_save_is_in_place_only(self):
        row = dict(kind="Button", name="Save As", enabled=True)
        self.assertIsNone(docbuffer.button([row]))
        self.assertIsNone(trialedit.save_command([("File > Save All", 4, True)]))
        self.assertEqual(trialedit.save_command([("Fichier > Enregistrer", 5, True)])[1], 5)
        self.assertTrue(docbuffer.field_kind("WindowsForms10.Scintilla.app.0.1234"))
        self.assertFalse(docbuffer.field_kind("scintillaPreview"))

    def test_unsaved_buffer_is_not_success(self):
        memory = dict(capabilities={}, skills=[])
        attempt = dict(id="failed", version="1", name="a.csv", bound=True)
        trace = dict(attempts=[attempt], runs=[dict(name="a.csv", editor="failed", error="save mismatch")],
                     steps={"a.csv": [dict(method="document_buffer", buffer_verified=True)]})
        skillstore._record(memory, trace, {})
        counts = memory["capabilities"]["failed"]["1"][".csv"]
        self.assertEqual(counts["evidence"]["buffer_unsaved"], 1)
        self.assertEqual(counts["written"], 0)
        pool = {k: dict(desc="", version="1", signals=["editable_mode"]) for k in ("failed", "new")}
        result, reason = ensemble.responsive_order("x.csv", list(pool), pool, [], memory)
        self.assertEqual(result, ["new", "failed"])
        self.assertIn("buffer_unsaved", reason["evidence"])
        pool["failed"]["version"] = "2"
        self.assertEqual(ensemble.responsive_order("x.csv", list(pool), pool, [], memory)[0][0], "failed")

    def test_missing_picker_changes_ties_in_another_editor(self):
        memory = dict(capabilities={}, skills=[])
        attempt = dict(id="other", version="1", name="s.csv", error="unbound")
        attempt["import"] = dict(method="no unique open control")
        skillstore._record(memory, dict(attempts=[attempt]), {})
        pool = {k: dict(desc="", version="1", signals=s) for k, s in (("a", []), ("b", ["menu"]))}
        order, reason = ensemble.responsive_order("x.tsv", list(pool), pool, [], memory)
        self.assertEqual(order, ["b", "a"])
        self.assertTrue(reason["transferred"])

    def test_audio_signal_needs_both_operations(self):
        sample = b"Import Audio, Export Audio, Swap Channels"
        self.assertNotIn("channel_edit", ensemble.signal_probe(sample))
        self.assertIn("channel_edit", ensemble.signal_probe(sample + b" Invert Polarity"))
