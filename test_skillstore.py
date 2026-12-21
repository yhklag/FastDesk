"""Offline checks for opt-in portable memory."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ensemble
import skillstore
import stagebench


class SkillStoreTests(unittest.TestCase):
    def test_failed_export_keeps_preview_and_unconfirmed_import_distinct(self):
        t = self.trace
        t["attempts"].append(dict(name="s.wav", id="other", error="Unconfirmed input binding after import",
                                  version="2", **{"import": {"path_verified": True}}))
        t["steps"][self.name] = [dict(preview_verified=True)]
        t["runs"] = [dict(name=self.name, editor="artist", error="Dialog save failed")]
        t["passed"] = False
        skillstore.update(self.path, t, {})
        c = skillstore.load(self.path)["capabilities"]
        self.assertEqual(c["artist"]["1.0"][".bmp"]["evidence"]["preview_blocked"], 1)
        self.assertEqual(c["other"]["2"][".wav"]["evidence"]["import_pending"], 1)
        self.assertNotIn("Private", self.path.read_text("utf8"))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "history.json"
        name = self.name = "Private.BMP"
        self.trace = dict(
            passed=True,
            software={name: "artist"},
            versions={"artist": "1.0"},
            attempts=[dict(name=name, id="artist", bound=True)],
            steps={name: [dict(written=True, actions=["raw secret data"])]},
            checks={name: dict(ok=True)},
            errors={},
        )
        self.lesson = dict(skills=[dict(origin="artist", rule="核对结果再保存", xy=[31, 42])],
                           hints={name: "raw secret data"})

    def test_complete_document_receipt_needs_no_online_lesson(self):
        t = self.trace
        t["plan"] = dict(choices={self.name: ["artist"]})
        step = t["steps"][self.name][0]
        step.update(method="document_buffer", source_verified=True, buffer_verified=True, verified=True,
                    stable_reads=2, dismissed_notice=True, resumed_save=True)
        with patch.object(ensemble.discovery, "decide") as model:
            learned = ensemble.learn(t)
            model.assert_not_called()
        self.assertEqual(learned, skillstore.update(self.path, t, {}))
        self.assertEqual(learned["skills"], [])
        self.assertNotIn("secret", str(learned))
        self.assertNotIn(self.name, str(learned))
        self.assertEqual(learned["capabilities"]["artist"]["1.0"][".bmp"]["evidence"],
                         {"document_buffer": 1, "save_notice": 1})

    def test_incomplete_or_rolled_back_write_never_becomes_a_skill(self):
        step = self.trace["steps"][self.name][0]
        step.update(method="document_buffer", source_verified=True, buffer_verified=True,
                    verified=True, stable_reads=2, dismissed_notice=True, resumed_save=True)
        with patch.object(ensemble.discovery, "decide") as model:
            for bad in (dict(stable_reads=1), dict(buffer_verified=False), dict(resumed_save=False),
                        dict(reset_copy=True), dict(mismatch=True)):
                self.trace["steps"][self.name] = [dict(step, **bad)]
                self.assertEqual(ensemble.learn(self.trace), {})
                caps = skillstore.from_trace(self.trace)["capabilities"]
                self.assertEqual(caps["artist"]["1.0"][".bmp"]["written"], 0)
            self.trace["steps"][self.name] = [step, dict(reset_copy=True)]
            self.assertEqual(ensemble.learn(self.trace), {})
            model.assert_not_called()

    def test_image_helper_never_inherits_audio_undo(self):
        t = self.trace
        t["attempts"][0]["carrier"] = "part.png"
        image = dict(method="native_canvas", predicted=["half"], observed=["half"], stable_reads=2,
                     source_verified=True, written=True, save_verified=True, pixels_verified=True,
                     saved_digest="proof", helper="artist", window="part.png")
        event = dict(matched="pcm_raster", samples_verified=True, confirmed_audio=["reverse"],
                     raster_verified=True, save_verified=True, written=True, raster_digest="proof", raster=image)
        t["steps"][self.name] = [event]
        with patch.object(ensemble.discovery, "decide") as model:
            m = ensemble.learn(t)
            model.assert_not_called()
            record = m["capabilities"]["artist"]["1.0"][".png"]
            self.assertEqual(record["evidence"], {"native_canvas": 1})
            self.assertNotIn("reverse", str(m))
            image["helper"] = "other"
            self.assertFalse(skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".png"]["written"])
            image.update(helper="artist", observed=["mirror"])
            self.assertEqual(ensemble.learn(t), {})
            model.assert_not_called()

    def test_survey_history_is_a_count_only_after_independent_acceptance(self):
        t = self.trace
        step = t["steps"][self.name][0]
        visual = dict(sampled_transition=True, tracked=3, pre_samples=dict(state="source"),
                      post_samples=dict(state="target", survey=[[i, 17, [10, 20, 30, 255]] for i in range(6)]))
        step.update(method="native_canvas", predicted=["half"], observed=["half"], stable_reads=2,
                    source_verified=True, pixels_verified=True, save_verified=True, saved_digest="proof", visual=visual)

        def count():
            caps = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]
            return caps.get("evidence", {}).get("pixel_survey", 0)

        self.assertEqual(count(), 1)
        for change in (dict(sampled_transition=False), dict(tracked=1), dict(pre_samples={}),
                       dict(post_samples=dict(state="conflict")), dict(post_samples=dict(state="target", survey=[]))):
            step["visual"] = dict(visual, **change)
            self.assertEqual(count(), 0)
        step["visual"] = visual
        skillstore.update(self.path, t, {})
        skillstore.update(self.path, t, {})
        caps = skillstore.load(self.path)["capabilities"]["artist"]["1.0"][".bmp"]
        self.assertEqual(caps["evidence"], {"native_canvas": 2, "pixel_survey": 2})
        self.assertNotIn("Private", self.path.read_text("utf8"))
        t["checks"][self.name]["ok"] = False
        self.assertEqual(count(), 0)
        t["checks"][self.name]["ok"] = True
        step["stable_reads"] = 1
        self.assertEqual(count(), 0)

    def test_unconfirmed_live_feedback_is_not_a_failed_write(self):
        t = self.trace
        step = t["steps"][self.name][0]
        step.update(method="native_canvas", written=False, source_verified=True,
                    menu_feedback=dict(dirty=True, undo_after=True),
                    visual=dict(survey_missing=True, pre_samples=dict(state="source")))
        t.update(passed=False, runs=[dict(name=self.name, editor="artist", error="Canvas survey unavailable")],
                 errors={self.name: "Canvas survey unavailable"})
        t["checks"][self.name]["ok"] = False

        def counts():
            return skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]

        c = counts()
        self.assertEqual(c["uncertain"], 1)
        self.assertEqual((c["failed"], c["written"]), (0, 0))
        self.assertEqual(c["evidence"], {"survey_gap": 1})
        for change in (dict(written=True), dict(source_verified=False), dict(visual={}), dict(menu_feedback={})):
            t["steps"][self.name][0] = dict(step, **change)
            self.assertNotIn("survey_gap", counts().get("evidence", {}))

    def test_lost_survey_on_a_carrier_belongs_to_the_confirmed_helper(self):
        t = self.trace
        error = "Canvas survey unavailable"
        attempt = t["attempts"][0]
        attempt.update(helper=True, carrier="image.png", error=error)
        image = dict(method="native_canvas", helper="artist", window="image.png", source_verified=True,
                     menu_feedback=dict(dirty=True, undo_after=True),
                     visual=dict(survey_missing=True, pre_samples=dict(state="source")))
        failed = dict(name=self.name, error=error, raster=image)
        t.update(passed=False, steps={}, runs=[failed], software={})
        t["checks"][self.name]["ok"] = False

        def evidence():
            caps = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"]
            self.assertNotIn(".bmp", caps)
            return caps[".png"].get("evidence", {})

        self.assertEqual(evidence(), {"survey_gap": 1})
        for change in (dict(helper="other"), dict(window="else.png"), dict(written=True)):
            failed["raster"] = dict(image, **change)
            self.assertNotIn("survey_gap", evidence())
        failed["raster"] = image
        t["runs"] = [failed, failed]
        self.assertNotIn("survey_gap", evidence())

    def test_saved_but_unobserved_canvas_is_neither_success_nor_format_failure(self):
        t = self.trace
        error = "Saved canvas feedback missing"
        t.update(passed=False, runs=[dict(name=self.name, editor="artist", error=error)],
                 errors={self.name: error})
        step = t["steps"][self.name][0]
        step.update(method="native_canvas", written=False, source_verified=True, save_dispatched=True, disk_match=True,
                    visual=dict(saved_verified=False, saved_status=['missing', 'missing']))
        for carrier in (False, True):
            if carrier:
                t["attempts"][0].update(helper=True, carrier="clip.png", error=error)
                t.update(steps={}, runs=[dict(name=self.name, error=error, raster=dict(step, helper="artist", window="clip.png"))])
            c = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".png" if carrier else ".bmp"]
            self.assertEqual((c["written"], c["failed"], c["uncertain"]), (0, 0, 1))
            self.assertEqual(c["evidence"], {"saved_gap": 1})

    def test_saved_canvas_contradiction_never_teaches_an_extra_missing_read(self):
        t = self.trace
        error = "Saved canvas feedback conflict"
        t.update(passed=False, runs=[dict(name=self.name, editor="artist", error=error)],
                 errors={self.name: error})
        step = t["steps"][self.name][0]
        step.update(method="native_canvas", written=False, source_verified=True, save_dispatched=True, disk_match=True)
        c = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]
        self.assertEqual((c["written"], c["failed"], c["uncertain"]), (0, 0, 1))
        self.assertNotIn("saved_gap", c.get("evidence", {}))
        step["disk_match"] = False
        c = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]
        self.assertEqual(c["failed"], 1)

    def test_dispatched_survey_requires_positive_post_save_evidence(self):
        t = self.trace
        step = t["steps"][self.name][0]
        step.update(method="native_canvas", predicted=["half"], observed=["half"], stable_reads=2, save_dispatched=True,
                    source_verified=True, written=True, save_verified=True, pixels_verified=True, disk_match=True,
                    saved_digest="proof", visual=dict(sampled_transition=True, saved_status=["missing", "target"],
                                                     saved_verified=True))
        self.assertEqual(skillstore.receipt(step), "native_canvas")
        for visual in (dict(sampled_transition=True), dict(sampled_transition=True, saved_verified=False),
                       dict(sampled_transition=True, saved_status=["conflict", "target"], saved_verified=True)):
            step["visual"] = visual
            self.assertEqual(skillstore.receipt(step), "")

    def test_changed_child_after_dispatch_does_not_teach_format_failure(self):
        t = self.trace
        error = "Changed canvas after save"
        t["checks"][self.name]["ok"] = False
        t.update(passed=False, runs=[dict(name=self.name, editor="artist", error=error)],
                 errors={self.name: error})
        t["steps"][self.name][0].update(method="native_canvas", written=False, source_verified=True, save_dispatched=True)
        c = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]
        self.assertEqual((c["written"], c["failed"], c["uncertain"]), (0, 0, 1))
        self.assertNotIn("saved_gap", c.get("evidence", {}))

    def test_only_verified_marker_can_teach_a_caption_cycle(self):
        t = self.trace
        step = t["steps"][self.name][0]
        visual = dict(clean="a" * 16, dirty="b" * 16, final="a" * 16, model="marked", cycle=True, marker_removed=True)
        step.update(method="native_canvas", predicted=["half"], observed=["half"], stable_reads=2,
                    source_verified=True, written=True, save_verified=True, pixels_verified=True,
                    saved_digest="proof", visual=visual)

        def learned():
            caps = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]
            return caps.get("evidence", {}).get("caption_cycle", 0)

        self.assertEqual(learned(), 1)
        for mismatch in (dict(learned=True), dict(model="clean"), dict(dirty=visual["final"]),
                         dict(marker_removed=False), dict(final=None), dict(cycle=False)):
            step["visual"] = dict(visual, **mismatch)
            self.assertEqual(learned(), 0)
        step.update(visual=visual, stable_reads=1)
        self.assertEqual(learned(), 0)
        step["stable_reads"] = 2
        t["checks"][self.name]["ok"] = False
        self.assertEqual(learned(), 0)

    def test_audio_undo_requires_matching_history(self):
        name = "test.wav"
        step = dict(method="menu", confirmed_audio=["swap"], written=True, samples_verified=True)
        t = dict(software={name: "editor"}, checks={name: dict(ok=True)}, steps={name: [step]},
                 attempts=[dict(name=name, id="editor", bound=True, version="1")])
        for feedback in ("unknown", "swap"):
            step["routes"] = [dict(feedback=feedback)]
            caps = skillstore.from_trace(t)["capabilities"]["editor"]["1"][".wav"]
            self.assertEqual(caps.get("evidence", {}).get("menu_undo", 0), int(feedback == "swap"))

    def test_legacy_import_proof_does_not_certify_disk_write(self):
        t = self.trace
        t["attempts"][0]["import"] = dict(method="observed menu", path_verified=True)
        step = t["steps"][self.name][0]
        step.update(method="document_buffer", source_verified=True, buffer_verified=True)
        counts = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]
        self.assertEqual(counts["evidence"], {"picker_buffer": 1})
        self.assertEqual((counts["written"], counts["uncertain"]), (0, 1))
        step.update(stable_reads=1)
        counts = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]
        self.assertFalse(counts.get("evidence"))

    def test_only_final_write_supplies_verified_techniques(self):
        t = self.trace
        t["attempts"][0]["import"] = dict(method="observed menu", path_verified=True)
        first = dict(method="document_buffer", buffer_verified=True, source_verified=True,
                     written=True, verified=True, stable_reads=1)
        last = dict(plain_text=True, verified=True, written=True)
        t["steps"][self.name] = [first, last]
        for reads in (1, 2):
            first.update(stable_reads=reads)
            counts = skillstore.from_trace(t)["capabilities"]["artist"]["1.0"][".bmp"]
            self.assertEqual(counts["evidence"], {"plain_text": 1})

    def test_reject_explicitly_failed_checks_but_keep_untyped_writes(self):
        step = self.trace["steps"][self.name][0]
        self.assertIsNone(skillstore.receipt(step))
        with patch.object(ensemble.discovery, "decide") as model:
            for flag in ("verified", "pixels_verified", "samples_verified", "save_verified"):
                self.trace["steps"][self.name] = [dict(step, **{flag: False})]
                self.assertEqual(ensemble.learn(self.trace), {})
                self.assertFalse(skillstore.from_trace(self.trace)["capabilities"]["artist"]["1.0"][".bmp"]["written"])
            model.assert_not_called()

    def test_raster_requires_consistent_inner_proof(self):
        image = dict(method="toolbar", helper="artist", window="part.png",
                     pixels_verified=True, save_verified=True, saved_digest="proof")
        event = dict(matched="pcm_raster", samples_verified=True, confirmed_audio=["reverse"],
                     raster_verified=True, save_verified=True, written=True, raster_digest="proof", raster=image)
        self.trace["attempts"][0]["carrier"] = "part.png"
        self.trace["steps"][self.name] = [event]
        for bad in ({}, dict(error="failed"), dict(mismatch=True), dict(reset_copy=True),
                    dict(pixels_verified=False), dict(saved_digest="other")):
            event["raster"] = dict(image, **bad)
            record = skillstore.from_trace(self.trace)["capabilities"]["artist"]["1.0"][".png"]
            self.assertEqual(record["written"], int(not bad))
            self.assertEqual(record.get("evidence", {}).get("raster_toolbar", 0), int(not bad))

    def test_cli_retains_separate_trace_and_history_without_counting_twice(self):
        history = skillstore.update(self.path, self.trace, {})
        (self.root / "trace.json").write_text(json.dumps(self.trace), "utf8")
        lesson = skillstore.from_trace(self.trace)
        caps = lesson["capabilities"]["artist"]
        caps["2.0"] = {".png": caps["1.0"][".bmp"]}
        args = ["stagebench.py", str(self.root), str(self.root / "out"), "--task", "2", "--run-portable",
                "--memory-file", str(self.path), "--learn-from", str(self.root)]
        with patch.object(stagebench.ensemble, "candidates", return_value={"a": {}, "b": {}}), patch.object(
            stagebench.ensemble, "package", return_value=Path(__file__)
        ), patch.object(stagebench, "trial", return_value={}) as run, patch.object(
            stagebench.ensemble, "learn", return_value=lesson
        ), patch("sys.stdout", new_callable=io.StringIO), patch("sys.argv", args):
            stagebench.main()
        merged = run.call_args.args[6]["capabilities"]["artist"]
        self.assertEqual(merged["1.0"], history["capabilities"]["artist"]["1.0"])
        self.assertEqual(merged["2.0"][".png"]["written"], 1)

    def test_only_unstructured_items_reach_online_review(self):
        t = self.trace
        step = t["steps"][self.name][0]
        step.update(method="document_buffer", source_verified=True, buffer_verified=True, verified=True, stable_reads=2)
        t["steps"]["other"] = [dict(pixels_verified=True, actions=["change"], written=True)]
        t["objectives"] = {"other": dict(effect="adjust")}
        t["software"]["other"] = "another"
        t["checks"]["other"] = dict(ok=True)
        replies = [dict(lessons={"other": "wrong", self.name: "injected"}), dict(valid={"other": False})]
        with patch.object(ensemble.discovery, "decide", side_effect=replies) as model:
            learned = ensemble.learn(t)
            self.assertEqual(model.call_count, 2)
            for call in model.call_args_list:
                self.assertEqual(list(call.args[1]), ["other"])
        self.assertEqual(learned["skills"], [])

    def test_store_wrong_picker_separately_from_verified_recovery(self):
        name = self.name
        self.trace["attempts"][0]["signals"] = ["menu"]
        self.trace["steps"][name] = [dict(format_rejected=True, actions=["sensitive title"]),
                                     dict(written=True, preview_verified=True, pixels_verified=True)]
        history = skillstore.update(self.path, self.trace, {})
        stats = history["capabilities"]["artist"]["1.0"][".bmp"]
        self.assertEqual(stats["evidence"], {"verified_menu": 1, "wrong_type": 1})
        self.assertNotIn("sensitive title", json.dumps(history))

    def test_partial_task_transfers_menu_evidence_only_after_pixel_acceptance(self):
        name = self.name
        self.trace.update(passed=False, errors={"other": "not saved"})
        self.trace["steps"][name] = [dict(menu_preview=True, preview_verified=True),
                                     dict(pixels_verified=True, written=True)]
        for accepted in (False, True):
            self.trace["checks"][name]["ok"] = accepted
            data = skillstore.update(self.path, self.trace, self.lesson)
            self.assertEqual(data["skills"], [])
            counts = data["capabilities"]["artist"]["1.0"][".bmp"]
            self.assertEqual(counts["evidence"].get("menu_preview", 0), int(accepted))

    def test_remember_only_confirmed_working_clock(self):
        name = "sound.wav"
        attempt = dict(name=name, id="artist", bound=True, clock={"after": {"rate": 48000}})
        step = dict(written=True, samples_verified=True, confirmed_audio=["swap"],
                    clock_restored={"before": {"rate": 48000}})
        self.trace.update(software={name: "artist"}, checks={name: dict(ok=True)},
                          attempts=[attempt], steps={name: [step]})
        for verified in (False, True):
            step["export_verified"] = verified
            memory = skillstore.update(self.path, self.trace, self.lesson)
            stats = memory["capabilities"]["artist"]["1.0"][".wav"]
            self.assertEqual(stats["evidence"].get("clock_48000", 0), int(verified))

    def test_retry_learns_precision_only_from_verified_result(self):
        name = "test.wav"
        self.trace.update(software={name: "artist"}, checks={name: dict(ok=True)},
                          attempts=[dict(name=name, id="artist", bound=True, promotion=wide) for wide in (False, True)],
                          steps={name: [dict(written=True, demotion=True, confirmed_audio=["reverse"], samples_verified=True)]})
        memory = skillstore.update(self.path, self.trace, self.lesson)
        record = memory["capabilities"]["artist"]["1.0"][".wav"]
        self.assertEqual(record["written"], 1)
        self.assertEqual(record["evidence"].get("wide_pcm"), 1)

    def test_verified_tree_evidence_is_distinct_from_failures(self):
        step = self.trace["steps"][self.name][0]
        step.update(checkpoint_pixels=["half"], pixels_verified=True)
        caps = skillstore.update(self.path, self.trace, self.lesson)["capabilities"]
        self.assertEqual(caps["artist"]["1.0"][".bmp"]["evidence"], {"tree_checkpoint": 1})
        self.trace.update(passed=False, errors={self.name: "Pixels mismatch"})
        self.trace["checks"][self.name]["ok"] = False
        caps = skillstore.update(self.path, self.trace, self.lesson)["capabilities"]
        self.assertEqual(caps["artist"]["1.0"][".bmp"]["evidence"]["tree_checkpoint"], 1)

    def test_records_verified_routes_only_on_success(self):
        self.trace["steps"][self.name][0].update(verified=True, plain_text=True)
        self.trace["steps"][self.name].append(dict(layout_keys=True, verified=False))
        memory = skillstore.update(self.path, self.trace, self.lesson)
        self.assertEqual(memory["capabilities"]["artist"]["1.0"][".bmp"]["evidence"], {"plain_text": 1})
        self.assertEqual(skillstore.load(self.path), memory)
        self.assertEqual(skillstore.failure_cause("Stale child tree"), "binding")

    def test_failure_categories_and_verified_break_only(self):
        self.trace["attempts"].append(dict(id="other", version="2", name=self.name, error="unsupported private data"))
        self.trace["steps"][self.name][0].update(verified=True, separator="shift+enter")
        skillstore.update(self.path, self.trace, self.lesson)
        counts = skillstore.load(self.path)["capabilities"]
        self.assertEqual(counts["other"]["2"][".bmp"]["evidence"], {"format": 1})
        self.assertEqual(counts["artist"]["1.0"][".bmp"]["evidence"], {"soft_break": 1})
        self.assertNotIn("private", self.path.read_text("utf8").lower())
        raw = self.path.read_text("utf8").replace('"soft_break"', '"raw_data"')
        self.path.write_text(raw, "utf8")
        with self.assertRaises(ValueError):
            skillstore.load(self.path)

    def test_history_separates_versions_and_drops_raw_hints(self):
        self.assertEqual(skillstore.load(self.path), dict(skills=[], capabilities={}))
        self.assertFalse(self.path.exists())
        self.lesson["skills"].extend([dict(origin="artist", rule=r"Open C:\Users\Private.BMP"),
                                     dict(origin="artist", rule="Click (31, 42)")])
        for version in ["1.0", "1.0", "2.0"]:
            self.trace["versions"]["artist"] = version
            skillstore.update(self.path, self.trace, self.lesson)
        memory = skillstore.load(self.path)
        self.assertEqual(memory["skills"], [dict(rule="核对结果再保存", origin="artist")])
        versions = memory["capabilities"]["artist"]
        self.assertEqual(versions["1.0"][".bmp"]["written"], 2)
        self.assertEqual(versions["2.0"][".bmp"]["written"], 1)
        self.assertNotRegex(self.path.read_text("utf8"), "Private|secret|xy|31|42")

    def test_incomplete_trial_is_not_negative_evidence_against_untried_editor(self):
        self.trace.update(passed=False, errors={"other.csv": "No compatible editor"})
        self.trace["steps"][self.name] = []
        self.trace["checks"][self.name]["ok"] = False
        self.trace["attempts"].append(dict(name=self.name, id="other", version="3", error="not bound"))
        memory = skillstore.update(self.path, self.trace, self.lesson)
        self.assertFalse(memory["skills"])
        caps = memory["capabilities"]
        self.assertEqual(caps["other"]["3"][".bmp"]["unbound"], 1)
        self.assertEqual(caps["artist"]["1.0"][".bmp"],
                         dict(bound=1, unbound=0, written=0, failed=0, uncertain=1))

    def test_only_verified_winner_can_teach(self):
        name = self.name
        self.trace["attempts"].insert(0, dict(name=name, id="old", bound=True, version="4"))
        self.trace["runs"] = [dict(name=name, editor="old", error="mismatch")]
        self.trace["steps"][name].insert(0, dict(editor="artist", actions=["switch editor"]))
        self.lesson["skills"].append(dict(rule="unsafe rule", origin="old"))
        memory = skillstore.update(self.path, self.trace, self.lesson)
        self.assertEqual(memory["capabilities"]["old"]["4"][".bmp"]["failed"], 1)
        self.assertEqual([s["origin"] for s in memory["skills"]], ["artist"])

    def test_wrong_output_and_interrupted_save(self):
        self.trace["checks"][self.name]["ok"] = False
        memory = skillstore.update(self.path, self.trace, self.lesson)
        self.assertFalse(memory["skills"])
        self.assertEqual(memory["capabilities"]["artist"]["1.0"][".bmp"]["failed"], 1)
        with patch.object(skillstore.os, "replace", side_effect=OSError), self.assertRaises(OSError):
            skillstore.update(self.path, self.trace, self.lesson)
        self.assertEqual(skillstore.load(self.path), memory)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_exhaustion_teaches_negative_evidence(self):
        self.trace.update(passed=False, steps={self.name: []}, checks={},
                          errors={self.name: "Step budget exhausted"})
        data = skillstore.update(self.path, self.trace, self.lesson)
        self.assertEqual(data["skills"], [])
        self.assertEqual(data["capabilities"]["artist"]["1.0"][".bmp"]["failed"], 1)

    def test_never_overwrite_unrelated_files(self):
        self.path.write_text("{}", "utf8")
        with self.assertRaises(ValueError):
            skillstore.update(self.path, self.trace, self.lesson)
        self.assertEqual(self.path.read_text("utf8"), "{}")

    def test_reject_untrusted_fields_and_invalid_counts(self):
        skillstore.update(self.path, self.trace, self.lesson)
        raw = self.path.read_text("utf8")
        for invalid in ['"rule":"Click (31, 42)"', '"actions":["replay"]']:
            data = json.loads(raw)
            data["skills"][0].update(json.loads("{" + invalid + "}"))
            self.path.write_text(json.dumps(data), "utf8")
            with self.assertRaises(ValueError):
                skillstore.load(self.path)
        self.path.write_text(raw.replace('"bound": 1', '"bound": -1'), "utf8")
        with self.assertRaises(ValueError):
            skillstore.load(self.path)

    def test_cli_opt_in_and_repeat(self):
        def trial(root, out, *args):
            out.mkdir()
            (out / "trace.json").write_text(json.dumps(self.trace), "utf8")
            return dict(passed=True)

        with patch.object(stagebench.ensemble, "candidates", return_value={"a": {}, "b": {}}), patch.object(
            stagebench.ensemble, "package", return_value=Path(__file__)
        ), patch.object(stagebench, "trial", side_effect=trial) as run, patch.object(
            stagebench.ensemble, "learn", return_value=self.lesson
        ) as learn, patch("sys.stdout", new_callable=io.StringIO):
            for i in range(3):
                args = ["stagebench.py", str(self.root), str(self.root / str(i)), "--task", "2", "--run-portable"]
                if i:
                    args.extend(["--memory-file", str(self.path)])
                with patch("sys.argv", args):
                    stagebench.main()
                memo = run.call_args.args[6]
                if i < 2:
                    self.assertFalse(memo)
                else:
                    self.assertEqual(memo["capabilities"]["artist"]["1.0"][".bmp"]["written"], 1)
                    self.assertTrue(memo["skills"])
                self.assertEqual(learn.call_count, i)
