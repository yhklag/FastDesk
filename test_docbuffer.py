"""Check ambiguous controls, evidence attribution and release-local retries."""

import unittest

import docbuffer
import ensemble
import skillstore
import trialedit


class DocumentTests(unittest.TestCase):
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
