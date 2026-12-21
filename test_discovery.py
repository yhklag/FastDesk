"""Offline tests. No package download, native process launch or cloud model."""

import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image, ImageDraw

import discovery
import fieldtest
import roam
import visualtools
import wander


def manifest():
    return json.dumps(
        dict(
            description="Offline drawing editor",
            license="MIT",
            version="1",
            url="https://github.com/example/editor/releases/download/v1/editor.zip",
            hash="f" * 64,
            shortcuts=[["Editor.exe", "Editor"]],
            post_install="not a command that should ever run",
        )
    ).encode()


class DiscoveryTests(unittest.TestCase):
    def test_candidate_exclusions_and_model_choice(self):
        data = manifest()
        entries = {"a": data, "b": data, "notepad": data, "web": data.replace(b"drawing", b"browser")}
        with (
            patch.object(discovery, "catalog", return_value=entries),
            patch.object(
                discovery.planner,
                "cloud_intent",
                return_value={"choices": {"x.png": ["fake", "a", "b", "a"]}},
            ) as model,
        ):
            pool, decision = discovery.discover(None, "final", ["x.png"], ["a"])
            self.assertEqual(list(pool), ["b"])
            self.assertEqual(decision["choices"], {"x.png": ["b"]})
            self.assertNotIn("post_install", pool["b"])
            self.assertTrue(discovery.discover(None, "final", ["x.png"], ["a"], decision)[1]["reuse"])
            self.assertFalse(discovery.discover(None, "final", ["x.png"], ["b"], decision)[1]["reuse"])
            self.assertEqual(model.call_count, 2)

    def test_tampered_index_with_right_comment(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            with ZipFile(root / "index.zip", "w") as z:
                z.comment = discovery.REVISION.encode()
                z.writestr("mock/bucket/example.json", manifest())
            with self.assertRaisesRegex(ValueError, "Changed index"):
                discovery.catalog(root)

    def test_archive_scope_and_hash(self):
        for member in ("folder/Editor.exe", "../extra", "D:/other", "sub/x:stream", "AUX"):
            with self.subTest(member=member), TemporaryDirectory() as d:
                root = Path(d)
                buf = io.BytesIO()
                with ZipFile(buf, "w") as f:
                    f.writestr(member, b"not executable")
                digest = hashlib.sha256(buf.getvalue()).hexdigest()
                archive = root / (digest + ".zip")
                info = dict(digest=digest, exe="Editor.exe")
                archive.write_bytes(b"tampered")
                with self.assertRaisesRegex(ValueError, "Unverified release"):
                    discovery.materialize(root, info, root / "staging")
                archive.write_bytes(buf.getvalue())
                if member.endswith(".exe"):
                    self.assertEqual(discovery.materialize(root, info, root / "staging").name, "Editor.exe")
                else:
                    with self.assertRaisesRegex(ValueError, "Unsafe path"):
                        discovery.materialize(root, info, root / "staging")

    def test_bad_plan_retries_inference_without_using_partial_output(self):
        invalid = RuntimeError("deepseek request failed or returned invalid JSON")
        attempts = []
        with (patch.object(discovery.planner, "cloud_intent", side_effect=[invalid, {"work": {}}]) as model,
              patch.object(discovery.planner, "structured") as local):
            data = {"inputs": {"x": {"source_rows": {}}}}
            self.assertEqual(discovery.decide('{"work":{}}', data, attempts), {"work": {}})
            self.assertEqual(attempts, ["compact"])
            self.assertEqual(model.call_args_list[0].args[2], model.call_args_list[1].args[2])
            self.assertNotEqual(model.call_args_list[0].args[1], model.call_args_list[1].args[1])
            local.assert_not_called()
        with (patch.object(discovery.planner, "cloud_intent", side_effect=invalid) as model,
              patch.object(discovery.planner, "structured", return_value={}) as local):
            discovery.decide("actions", data, [])
            model.assert_called_once()
            local.assert_called_once()

    def test_retry_interrupted_constraint_inference_once(self):
        request = {"goal": "inspect", "tables": {}, "originals": {"x": {}}}
        for error in (RuntimeError("deepseek request failed or returned invalid JSON"), TimeoutError()):
            attempts = []
            with (patch.object(discovery.planner, "cloud_intent", side_effect=[error, {"accepted": True}]) as model,
                  patch.object(discovery.planner, "structured", side_effect=TimeoutError()) as local):
                self.assertEqual(discovery.decide("constraints", request, attempts), {"accepted": True})
                self.assertEqual(model.call_count, 2)
                self.assertEqual(model.call_args_list[0].args[2], model.call_args_list[1].args[2])
                self.assertEqual(attempts, ["compact"])
                local.assert_not_called()

    def test_doubly_interrupted_check_preserves_independent_fallback(self):
        error = RuntimeError("deepseek request failed or returned invalid JSON")
        request = {"goal": "inspect", "tables": {"x": []}, "originals": {}}
        with (patch.object(discovery.planner, "cloud_intent", side_effect=error) as model,
              patch.object(discovery.planner, "structured", return_value={"keep": {}}) as local):
            self.assertEqual(discovery.decide("constraints", request, []), {"keep": {}})
            self.assertEqual(model.call_count, 2)
            local.assert_called_once()

    def test_local_recovery_only_for_unavailable_decision(self):
        attempts = []
        with (
            patch.object(discovery.planner, "cloud_intent", side_effect=RuntimeError("deepseek HTTP 503")),
            patch.object(discovery.planner, "structured", return_value={"actions": [["x"]]}) as local,
        ):
            self.assertEqual(discovery.decide("prompt", {}, attempts), {"actions": [["x"]]})
            local.assert_called_once()
        self.assertEqual(attempts, ["action"])
        with patch.object(discovery.planner, "cloud_intent", side_effect=RuntimeError("deepseek HTTP 401")):
            with self.assertRaisesRegex(RuntimeError, "401"):
                discovery.decide("prompt", {}, attempts)
        self.assertEqual(attempts, ["action"])

    def test_input_switcher_is_not_the_document(self):
        # Windows can host an input method flyout in the same PID as the editor.
        def visit(callback, arg):
            for h in (1, 2):
                callback(h, arg)

        with (
            patch.object(roam, "pid", return_value=10),
            patch.multiple(
                roam.gui,
                EnumWindows=visit,
                IsWindowVisible=lambda h: True,
                IsWindowEnabled=lambda h: True,
                IsIconic=lambda h: False,
                GetClassName=lambda h: "Shell_InputSwitchTopLevelWindow" if h == 1 else "Editor",
                GetWindowRect=lambda h: (0, 0, 640, 480),
            ),
        ):
            self.assertEqual(roam.handles(SimpleNamespace(pid=10)), [2])

    def test_menu_scope(self):
        self.assertTrue(roam.permitted("File > Save As"))
        self.assertTrue(roam.permitted("文档 > 编码 > 设置文档为 > UTF-8 带签名(S)"))
        for command in (
            "Tools > Run",
            "File > Open",
            "File > Delete",
            "File > Reload > UTF-8",
            "File > Save to cloud",
        ):
            self.assertFalse(roam.permitted(command))

    def test_stale_or_ambiguous_experience(self):
        self.assertEqual(wander.learn({"passed": False}), {})
        values = {"Btext": "BATCH123", "Ablue": "2", "Ared": "2"}
        self.assertIsNone(wander.symbolize("BATCH123/2", values))
        self.assertEqual(wander.symbolize("BATCH123/{Ablue}", values), "{Btext}/{Ablue}")
        labels = {"Xd6": "file name", "Xb5": "save"}
        examples = [dict(layout=["file name", "save"], steps=[["file name", "new.txt"], ["save"]])]
        self.assertEqual(wander.rebind(labels, examples, "give new.txt"), [["Xd6", "new.txt"], ["Xb5"]])
        self.assertIsNone(wander.rebind(labels, examples, "old.txt"))
        self.assertIsNone(wander.rebind({"Xb5": "save"}, examples, "new.txt"))
        self.assertFalse(wander.modal_context({"x": dict(popup=True, controls={"a": "ok", "b": "ok"})}))

    def test_verified_binding_omits_source_and_failed_attempts(self):
        trace = dict(
            goal="combine",
            passed=True,
            discovery={},
            variables={"Avalue": "LOT8", "Bred": "3"},
            plans=[dict(state="state", modal={}, index=1)],
            events=[
                dict(step=["Aw3", "bad"], segment=1, error="invalid"),
                dict(step=["Aw3", "LOT8/{Bred}"], segment=1),
            ],
        )
        learned = wander.learn(trace)
        self.assertEqual(learned["binding"], "{Avalue}/{Bred}")
        self.assertNotIn("LOT8", json.dumps(learned))
        self.assertNotIn("bad", json.dumps(learned))

    def test_visual_relocation(self):
        def read(x):
            image = Image.new("RGB", (360, 250), "white")
            draw = ImageDraw.Draw(image)
            draw.ellipse((x - 13, 18, x + 13, 44), fill="#ef1821")
            draw.rectangle((190, 120, 213, 143), fill="#175cdc")
            found, _ = roam.regions(image)
            return {(r["color"], r["shape"]): r["point"] for r in found}

        self.assertEqual(read(40)[("red", "round")], [40, 31])
        self.assertEqual(read(150)[("red", "round")], [150, 31])
        self.assertIn(("blue", "rectangle"), read(150))
        self.assertEqual(roam.regions(Image.new("RGB", (300, 200), "black")), ([], None))

    def test_swatches_require_color_variation(self):
        image = Image.new("RGB", (200, 50), "gray")
        boxes = [[20, 20, 80, 10]]
        self.assertFalse(visualtools.swatches(image, boxes))
        draw = ImageDraw.Draw(image)
        for i, c in enumerate(("red", "green", "yellow", "white", "black", "orange", "blue", "purple")):
            draw.rectangle((20 + i * 10, 20, 29 + i * 10, 29), fill=c)
        self.assertEqual(visualtools.swatches(image, boxes)["#000000"], (65, 25))

    def test_missing_stroke_and_incorrect_encoding_are_failures(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            truth = fieldtest.prepare(root, 147, 0)
            (root / "result.txt").write_text(truth[-1], "utf8")
            audit = fieldtest.check(root, truth)
            self.assertTrue(audit["original"] and audit["report"])
            self.assertFalse(audit["image"] or audit["format"])
            (root / "note.txt").write_text("changed", "ascii")
            self.assertFalse(fieldtest.check(root, truth)["original"])


if __name__ == "__main__":
    unittest.main()
