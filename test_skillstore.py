"""Offline checks for opt-in portable memory."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
