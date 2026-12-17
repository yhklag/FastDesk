"""Offline checks for visual reasoning, trust boundaries and independent grading."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import relay
import relaybench


class RelayTests(unittest.TestCase):
    def test_register_rotation_and_reject_ambiguous(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            relaybench.make(root, 1, 552)
            with Image.open(root / "map.bmp") as im:
                a = dict(regions=relay.describe(im))
                b = dict(regions=relay.describe(im.transpose(Image.Transpose.ROTATE_90)))
        self.assertEqual(relay.relation(a, b), dict(geometry="逆时针90°", colors="不变"))
        self.assertEqual(relay.relation(b, a)["geometry"], "顺时针90°")
        self.assertFalse(relay.relation(a, dict(regions=b["regions"][:2])))

    def test_conflicting_references_replanned_before_input(self):
        initial = {"file1": dict(regions=[]), "file2": dict(regions=[])}
        plans = [
            {"tasks": {"file1": ["R1"], "file2": ["R2"]}},
            {"tasks": {"file1": ["R1"], "file2": ["调整"]}},
        ]
        with patch.object(relay, "relation", return_value={"geometry": "顺时针90°"}), patch.object(
            relay.discovery, "decide", side_effect=plans
        ):
            plan = relay.reason("file1 对齐 file2，调整 file2", initial)
        self.assertIn("retry", plan)
        self.assertEqual(set(plan["measurements"]), {"file1"})
        self.assertEqual(plan["tasks"]["file2"], ["调整"])

    def test_dominant_foreground(self):
        dark = dict(box=[0, 0, 80, 15], color="#071839", left_to_right=[2, 3, 2, 23, 24, 24])
        background = dict(box=[0, 0, 80, 15], color="#ffffff", left_to_right=[8, 7, 7, 0, 0, 0])
        result = relay.evidence(dict(regions=[dark, background]))
        self.assertEqual(result["dominant_profile"]["thicker_side"], "右")
        self.assertEqual(result["regions"], [dark])
        self.assertNotIn("dominant_profile", relay.evidence(dict(regions=[])))

    def test_recall_before_edit(self):
        t = dict(
            frames=[
                dict(name="a", key="old", regions=[{}]),
                dict(name="b", key="same", regions=[]),
                dict(name="a", key="new", regions=[]),
            ],
            events=[],
        )
        self.assertEqual(relay.recall(t, ["a", "b"]), dict(a={"regions": [{}]}, b={"regions": []}))
        self.assertEqual(t["events"][0]["changed"], ["a"])

    def test_skills_only_from_verified_successes(self):
        self.assertEqual(relay.learn({"passed": False}), {})
        good = dict(
            name="one",
            menu="Image > Convert",
            intent="顺时针旋转九十度",
            delta={"geometry": "顺时针90°"},
            verified=True,
        )
        t = dict(
            passed=True,
            steps=[good, dict(good, verified=False), dict(good, undone=True)],
            plan={},
            software={"one": "previous"},
        )
        memory = relay.learn(t)
        result = relay.retrieve(["顺时针90°", "逆时针90°"], memory)
        self.assertEqual(set(result), {"顺时针90°"})
        self.assertEqual(result["顺时针90°"]["source"], "previous")

    def test_cross_app_uses_live_control(self):
        reference = dict(
            source="previous", intent="变换", menu="Image > Convert", signature={"geometry": "原向"}
        )
        memory = dict(skills=[reference], commit={"previous": "File > Save"})
        labels = {"m9": ("调色 > 转换", 11), "m8": ("文件 > 保存", 123)}
        answer = dict(actions=[["m9", 0]], commit="m8")
        with patch.object(relay.discovery, "decide", return_value=answer) as decide:
            moves, save = relay.bind("two", "new", ["变换"], labels, memory, {}, dict(timeline=[]), 0)
        self.assertEqual(decide.call_count, 1)
        self.assertEqual((moves[0]["id"], save), ("m9", "m8"))
        self.assertEqual(moves[0]["reference"], reference)

    def test_rebind_on_bad_id(self):
        controls = {"m9": ("Image > Convert", 11), "m8": ("File > Save", 123)}
        answers = [dict(actions=[[c, 0]], commit="m8") for c in ["m3", "m9"]]
        t = dict(timeline=[], events=[])
        with patch.object(relay.discovery, "decide", side_effect=answers):
            moves, _ = relay.bind("two", "new", ["变换"], controls, {}, {}, t, 0)
        self.assertEqual(moves[0]["id"], "m9")
        self.assertEqual(t["events"][0]["kind"], "rebind")

    def test_only_edit_or_commit(self):
        for title in (
            "File > Open",
            "Tools > External",
            "Edit > Paste",
            "Edit > Cut",
            "Image > Upload",
            "图像 > 插件",
            "Edit > Delete",
        ):
            self.assertFalse(relay.permitted(title))
            self.assertFalse(relay.persist(title))
        self.assertFalse(relay.permitted("File > Save"))
        self.assertTrue(relay.persist("File > Save"))

    def test_overlaps_not_whole_bind_or_wait(self):
        t = dict(
            steps=[],
            frames=[],
            events=[],
            timeline=[
                dict(stage=kind, start=a, end=b, name=name)
                for kind, a, b, name in (
                    ("reason", 1, 4, "all"),
                    ("explore", 0, 3, "a"),
                    ("bind", 4, 10, "a"),
                    ("model", 5, 8, "a"),
                    ("input", 4, 7, "b"),
                    ("input", 7, 9, "a"),
                )
            ],
        )
        result = relay.metrics(t)
        self.assertEqual(result["overlap_ms"], 5)
        self.assertEqual(result["cross_input_ms"], 2)

    def test_unchanged_delivery_fails(self):
        for v in (0, 1):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                relaybench.make(root, v, 5)
                self.assertFalse(any(r["ok"] for r in relaybench.grade(root, root, v).values()))
