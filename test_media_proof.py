"""Local verification of media constraints. No network or desktop interaction."""

import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import proof


def write_wave(path, frames, width=2, rate=22050):
    with wave.open(str(path), "wb") as f:
        f.setparams((len(frames[0]), width, rate, 0, "NONE", ""))
        f.writeframes(b"".join((v + (128 if width == 1 else 0)).to_bytes(width, "little", signed=width != 1)
                               for frame in frames for v in frame))


class MediaProofTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.src, self.dst = Path(root.name) / "raw.wav", Path(root.name) / "done.wav"

    def test_compound_range_still_checks_each_bound(self):
        source = {"x": ["id,top,base", "a,8,4", "a,10,5", "b,10,4", "a,11,4", "a,10,2"]}
        lo, hi = [["-", 2, 3], ">=", 5], [["-", 2, 3], "<=", 7]
        rules = {"header": 1, "and": [[1, "==", "a"], [lo, hi]]}
        with patch.object(proof.discovery, "decide", return_value={"filters": {"x": rules}}):
            audit = proof.derive("", source, {})
            self.assertEqual(audit["keep"], {"x": [1, 3, 5]})
            self.assertEqual(audit["rows"], {})
            rules["and"] = [[lo, hi] * 7]
            with self.assertRaises(ValueError):
                proof.derive("", source, {})

    def test_calculated_predicate_precedes_rounding_and_named_paragraph_join(self):
        source = {
            "numbers": ["code,a,b", "x,7,4", "y,2001,1000", "z,1,3", "w,4,2"],
            "body": ['ref "z"', 'text "Z"', '', 'ref "y"', 'text "Y"', '', 'ref "w"', 'text "W"'],
        }
        rules = {"numbers": {"header": 1, "and": [["result", "<=", 2]], "sort": ["result", "desc", "number"],
                             "compute": {"name": "rate", "insert": 4, "expr": ["/", 2, 3], "places": 1}},
                 "body": {"header": 0, "and": [["ref", "in", "numbers", "code"]]}}
        with patch.object(proof.discovery, "decide", return_value={"filters": rules}):
            audit = proof.derive("rate", source, {})
        self.assertEqual(audit["rows"]["numbers"], ["code,a,b,rate", "w,4,2,2.0", "x,7,4,1.8", "z,1,3,0.3"])
        self.assertEqual(audit["keep"]["body"], [1, 2, 6, 7, 8])
        self.assertEqual(audit["filters"]["body"]["and"], [[1, "in", "numbers", 1]])

    def test_ambiguous_or_undeclared_join_field_is_not_guessed(self):
        for head, header in (("id,id", 1), ("id,item", 0), ("key,item", 1)):
            source = {"flat": [head, "a,T", "b,F"], "copy": ["a", "b"]}
            rules = {"flat": {"header": header, "and": [[2, "==", "T"]]},
                     "copy": {"header": 0, "and": [[1, "in", "flat", "id"]]}}
            with self.subTest(head=head), patch.object(proof.discovery, "decide", return_value={"filters": rules}):
                with self.assertRaisesRegex(ValueError, "Ambiguous join"):
                    proof.derive("", source, {})

    def test_signed_matrix_first_row_is_not_a_header(self):
        source = {"data": ["01 7 -3", "02 -6 4", "03 5 9"]}
        rule = {"header": 1, "and": [], "compute": {"expr": ["-", 3, 2], "replace": 3}}
        with patch.object(proof.discovery, "decide", return_value={"filters": {"data": rule}}):
            audit = proof.derive("", source, {})
        self.assertEqual(audit["rows"]["data"], ["01 7 -10", "02 -6 10", "03 5 4"])
        self.assertEqual(audit["headers_adjusted"]["data"], {"proposed": 1, "detected": 0})

    def test_structured_decision_does_not_accept_truncated_json(self):
        with (patch("planner.os.environ", {"DEEPSEEK_API_KEY": "unit-test-only"}),
              patch("planner.http.client.HTTPSConnection") as connect):
            conn = connect.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.side_effect = [
                b'{"choices":[{"finish_reason":"length","message":{"content":"{}"}}]}',
                b'{"choices":[{"finish_reason":"stop","message":{"content":"{\\"ok\\":true}"}}]}',
            ]
            fallbacks = []
            data = proof.discovery.decide("check", {"tables": {}}, fallbacks)
            self.assertEqual(data, {"ok": True})
            self.assertEqual(fallbacks, ["compact"])
            self.assertGreater(json.loads(conn.request.call_args.args[2])["max_tokens"], 240)

    def test_compute_quoted_cells_filter_and_sort_by_result(self):
        source = {"x": ["id,rate,units,note", '"a,b",1.005,1, ok ', 'z,6,2,"5"" bolt"', "j,3,0,-"]}
        rules = {"header": 1, "and": [[3, ">", 0]], "sort": ["result", "desc", "number"],
                 "compute": {"expr": ["*", 2, 3], "insert": 4, "name": "cost", "places": 2}}
        with patch.object(proof.discovery, "decide", return_value={"filters": {"x": rules}}):
            audit = proof.derive("Insert cost", source, {})
        self.assertEqual(audit["keep"]["x"], [1, 3, 2])
        self.assertEqual(audit["rows"]["x"], ["id,rate,units,cost,note", 'z,6,2,12.00,"5"" bolt"',
                                               '"a,b",1.005,1,1.01, ok '])
        self.assertEqual(source["x"][0], "id,rate,units,note")

    def test_replace_and_insert_in_numeric_records_without_header(self):
        self.assertEqual(proof.fields("untouched plain text"), ["untouched plain text"])
        for sep in (" ", "|", "\t", ","):
            with self.subTest(sep=sep):
                source = {"x": [sep.join(row) for row in (["01", "-7", "2"], ["02", "8", "3"])]}
                rules = {"header": 0, "and": [], "compute": {"expr": ["+", 2, "3.5"], "replace": 2}}
                with patch.object(proof.discovery, "decide", return_value={"filters": {"x": rules}}):
                    audit = proof.derive("add 3.5 to second field", source, {})
                    self.assertEqual(audit["keep"]["x"], [1, 2])
                    self.assertEqual(audit["rows"]["x"], [f"01{sep}-3.5{sep}2", f"02{sep}11.5{sep}3"])
                    rules["compute"] = {"expr": ["/", 2, 3], "insert": 4, "places": 1}
                    audit = proof.derive("", source, {})
                    self.assertEqual(audit["rows"]["x"], [source["x"][0] + sep + "-3.5",
                                                           source["x"][1] + sep + "2.7"])

    def test_repair_relative_position_and_check_header_against_goal(self):
        lines = ["id,start,finish,tint", "x,3,8,P", "y,2,9,Q"]
        goal = "在 finish 后紧接整数列 elapsed，原列均保留"
        spec = dict(header=1, **{"and": []}, compute=dict(expr=["-", 3, 2], name="elapsed", insert=5))
        with patch.object(proof.discovery, "decide", return_value=dict(filters={"x": spec})):
            audit = proof.derive(goal, {"x": lines}, {})
        self.assertEqual(audit["placements_adjusted"], {"x": {"proposed": 5, "required": 4}})
        expected = ["id,start,finish,elapsed,tint", "x,3,8,5,P", "y,2,9,7,Q"]
        self.assertEqual(audit["rows"]["x"], expected)
        self.assertTrue(proof.column_layout_matches(goal, lines, expected))
        for wrong in (["id,start,finish,tint,elapsed", "x,3,8,P,5"], expected[:1] + ["x,3,8,P"],
                      ["id,start,tint,elapsed,finish", "x,3,P,5,8"]):
            self.assertFalse(proof.column_layout_matches(goal, lines, wrong))

    def test_anchors_use_whole_labels_and_reject_conflicts(self):
        header = ["area", "rate", "category"]
        for text in ("在 rate 后插入列 cost", "在 category 前增加整数列 cost", "在 rate 和 category 之间新增 cost",
                     "add cost immediately after rate", "insert column cost before category"):
            with self.subTest(text=text):
                self.assertEqual(proof.insertion_requirement(text, header), ("cost", 2))
        self.assertIsNone(proof.insertion_requirement("在 taxrate 后插入列 cost", header))
        for bad in ("在 rate 后增加列 cost，在 area 后增加列 cost", "在 area 与 category 之间新增 cost"):
            self.assertFalse(proof.column_layout_matches(bad, [",".join(header)], ["area,rate,cost,category"]))
        self.assertFalse(proof.column_layout_matches("在 rate 前增加列 cost", ["rate,rate"], ["cost,rate,rate"]))

    def test_insertion_when_requested_name_comes_first(self):
        header = ["unit", "width", "size", "pack"]
        for goal, idx in [("新增 volume 紧跟 size，固定两位", 3), ("添加列 count 放在 width 左侧", 1),
                          ("插入 tax 置于 pack 列右侧", 4), ("增加 fee 紧接 width", 2)]:
            self.assertEqual(proof.insertion_requirement(goal, header)[1], idx)
        self.assertIsNone(proof.insertion_requirement("新增 fee 紧跟 size_total", header))
        self.assertFalse(proof.column_layout_matches("新增 volume 紧跟 size", [",".join(header)],
                                                     ["unit,width,volume,size,pack"]))

    def test_field_and_literal_are_distinct_even_when_both_in_range(self):
        row = ["1", "21", "9", "3"]
        base = ["/", {"field": 2}]
        self.assertEqual(proof.arithmetic(row, base + [{"field": 4}]), 7)
        for value in (4, "4"):
            self.assertEqual(proof.arithmetic(row, base + [{"literal": value}]), 5.25)
        for wrong in (4, {"field": 4}, {"field": "4"}, {"literal": True}, {"field": 1, "literal": 4}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                proof.arithmetic(row[:3], base + [wrong])
        with self.assertRaises(ValueError):
            proof.arithmetic(row, ["+", {"literal": 2}, "3"])

    def test_relative_position_after_expression_and_precision(self):
        columns = ["batch", "entry", "exit"]
        for clause in ("紧跟 batch", "整数，放在 entry 前", "必须大于 4，整数紧跟 batch"):
            goal = "净值 net 为 exit 减 entry，" + clause
            self.assertEqual(proof.insertion_requirement(goal, columns), ("net", 1))
            self.assertFalse(proof.column_layout_matches(goal, [",".join(columns)], ["batch,entry,net,exit"]))
        self.assertIsNone(proof.insertion_requirement("net 为 exit 减 entry，紧跟 batch_id", columns))
        self.assertIsNone(proof.insertion_requirement("net 为 exit 减 elsewhere，紧跟 batch", columns))
        with self.assertRaises(ValueError):
            proof.insertion_requirement("net 为 exit 减 entry，紧跟 batch", columns + ["batch"])

    def test_repair_declared_insert_and_missing_numeric_replacement(self):
        src = {"series": ["id,arrival,depart", "x,4,7", "y,1,5"], "points": ["1 40", "2 80"]}
        goal = "gap 为 depart 减 arrival，整数紧跟 id。点集第二列换算成每十份。"
        text = {"header": 1, "and": [], "compute": {"expr": ["-", 3, 2], "insert": 4, "name": "gap"}}
        bad = {"header": 0, "and": [[1, ">", 0]]}
        fixed = {"header": 0, "and": [], "compute": {"expr": ["/", 2, "10"], "replace": 2}}
        replies = [{"filters": {"series": dict(text, compute=text["compute"].copy()), "points": r}}
                   for r in (bad, fixed)]
        with patch.object(proof.discovery, "decide", side_effect=replies) as model:
            result = proof.derive(goal, src, {})
        self.assertEqual(result["retries"], 1)
        self.assertEqual(model.call_args.args[1]["required_columns"],
                         {"series": {"name": "gap", "insert": 2}, "points": {"replace": 2}})
        self.assertEqual(result["rows"], {"series": ["id,gap,arrival,depart", "x,3,4,7", "y,4,1,5"],
                                          "points": ["1 4", "2 8"]})

    def test_typed_expression_reuse_needs_independent_named_bound(self):
        rows = {"src": ["size,kind", "4,A", "2,B", "5,C"]}
        calc = {"expr": ["*", {"field": 1}, {"literal": "2"}], "name": "units", "insert": 3}
        for by in (["result"], ["*", 1, 2], "units"):
            rule = {"header": 1, "and": [[["*", 1, 2], "<=", 8]], "compute": calc,
                    "sort": [[[by, "asc", "number"]]]}
            with patch.object(proof.discovery, "decide", return_value={"filters": {"src": rule}}):
                with self.assertRaises(ValueError):
                    proof.derive("units", rows, {})
                verified = proof.derive("units 不超过 8，units 为 size 乘 2", rows, {})
            self.assertEqual(verified["rows"]["src"], ["size,kind,units", "2,B,4", "4,A,8"])
            self.assertEqual(verified["filters"]["src"]["and"], [["result", "<=", 8]])
        self.assertFalse(proof.computed_ref(["*", 1, 3], calc, []))
        self.assertFalse(proof.computed_ref(["*", True, 2], calc, []))

    def test_conditional_media_uses_only_retained_computed_values(self):
        source = {"matrix": ["key,hi,lo", "x,7,9", "y,8,6"]}
        formula = {"name": "delta", "expr": ["-", 2, 3], "insert": 4}
        spec = {"header": 1, "and": [[1, "==", "y"]], "compute": formula}
        for ref in ("result", "delta", 4):
            branch = {"when": ["matrix", "any", ref, "<", 0], "then": ["mirror"], "else": ["cw"]}
            with patch.object(proof.discovery, "decide",
                              return_value={"filters": {"matrix": spec}, "images": {"picture": branch}}):
                self.assertEqual(proof.derive("delta", source, {"picture": {}})["images"]["picture"], ["cw"])
            formula["insert"] = 2
            branch["when"][2] = 4
            with patch.object(proof.discovery, "decide",
                              return_value={"filters": {"matrix": spec}, "images": {"picture": branch}}):
                with self.assertRaisesRegex(ValueError, "Invalid field in media condition"):
                    proof.derive("delta", source, {"picture": {}})
            formula["insert"] = 4

    def test_retry_invalid_compute_requires_explicit_literal(self):
        def response(rhs):
            calc = {"expr": ["/", {"field": 2}, rhs], "replace": 2, "places": 2}
            return {"filters": {"data": {"header": 0, "and": [], "compute": calc}}}

        with patch.object(proof.discovery, "decide",
                          side_effect=[response({"field": 6}), response({"literal": "6"})]) as model:
            result = proof.derive("divide second field by 6", {"data": ["1 15 8", "2 6 7"]}, {})
        self.assertIn("operand_repair", model.call_args.args[1])
        self.assertEqual(result["rows"]["data"], ["1 2.50 8", "2 1.00 7"])
        self.assertEqual(result["retries"], 1)

    def test_compute_is_bounded_and_never_accepts_code_or_free_text(self):
        source = {"x": ["id,value", "a,1", "b,4"]}
        invalid = [{"replace": 2, "expr": expr} for expr in (
            ["exec", 2, "1"], ["*", 2, "x()"], ["*", 2, "=SUM(1)"], ["*", 2, "1e+800"],
            ["+", 2, True], ["+", 2, 0], ["*", 2, "99999999999999999999"], ["+", 2, ["*", 2, 2]],
            ["/", 2, "0"], ["/", 2, "3"], ["+", "1", "2"], "eval(2+2)",
        )]
        invalid.extend({"expr": ["-", 2, "1"], **item} for item in (
            {"replace": True}, {"replace": 3}, {"replace": 1, "places": 10},
            {"insert": 2, "name": "missing"}, {"insert": 2, "name": "=evil"},
            {"insert": 2, "name": "id"}, {"replace": 2, "command": "run"},
            {"insert": 2, "name": "cost", "replace": 2},
        ))
        for calc in invalid:
            rules = {"header": 1, "and": [], "compute": calc}
            with self.subTest(calc=calc), patch.object(proof.discovery, "decide",
                                                      return_value={"filters": {"x": rules}}):
                with self.assertRaises(ValueError):
                    proof.derive("cost =evil id", source, {})

    def test_parse_singleton_order_without_losing_additional_sort_keys(self):
        spec = {"header": 0, "and": [], "sort": [[2, "asc", "number"]]}
        rows = {"data": [["A", "5"], ["B", "1"]]}
        self.assertEqual(proof.evaluate(rows, {"data": spec}), {"data": [2, 1]})
        spec["sort"].append([1, "desc", "text"])
        with self.assertRaises(ValueError):
            proof.evaluate(rows, {"data": spec})

    def test_appended_numeric_sort_uses_rounded_result_on_reordered_columns(self):
        for columns, a, b in ((["label", "x", "y"], 2, 3), (["y", "x", "label"], 2, 1)):
            records = [dict(label="p", x="2", y="6"), dict(label="q", x="3", y="4"),
                       dict(label="r", x="1", y="3"), dict(label="s", x="1", y="2")]
            lines = [",".join(columns)] + [",".join(row[k] for k in columns) for row in records]
            spec = {"header": 1, "and": [[["-", b, a], ">=", 1]],
                    "compute": {"expr": ["/", a, b], "insert": 4, "name": "ratio", "places": 2},
                    "sort": [[4, "desc", "number"]]}
            with patch.object(proof.discovery, "decide", return_value={"filters": {"x": spec}}) as model:
                audit = proof.derive("ratio", {"x": lines}, {})
            model.assert_called_once()
            self.assertEqual(audit["filters"]["x"]["sort"], ["result", "desc", "number"])
            self.assertEqual(audit["rows"]["x"], [lines[0] + ",ratio", lines[2] + ",0.75",
                                                   lines[4] + ",0.50", lines[1] + ",0.33", lines[3] + ",0.33"])

    def test_numeric_sort_alias_does_not_override_or_invent_source_columns(self):
        rows = {"x": ["id,value", "a,9", "b,3"]}
        spec = {"header": 1, "and": [], "sort": [2, "asc", "number"],
                "compute": {"expr": ["-", "10", 2], "insert": 2, "name": "gap"}}
        with patch.object(proof.discovery, "decide", return_value={"filters": {"x": spec}}):
            self.assertEqual(proof.derive("gap", rows, {})["keep"]["x"], [1, 3, 2])
            for field, kind in ((3, "number"), (4, "number"), ("private", "text"), (True, "number")):
                spec["sort"] = [field, "asc", kind]
                with self.assertRaisesRegex(ValueError, "Invalid field in sort.*width 2") as captured:
                    proof.derive("gap", rows, {})
                self.assertNotIn("private", str(captured.exception))
            spec["compute"]["insert"] = 3
            spec["sort"] = [3, "asc", "text"]
            with self.assertRaisesRegex(ValueError, "Invalid field in sort"):
                proof.derive("gap", rows, {})

    def test_invalid_reference_reports_context_and_allows_replanning(self):
        bad = {"header": 1, "and": [[["-", 2, 3], ">", 0]]}
        good = {"header": 1, "and": [[2, ">", 2]]}
        with patch.object(proof.discovery, "decide", side_effect=[{"filters": {"x": bad}},
                                                                {"filters": {"x": good}}]) as model:
            audit = proof.derive("", {"x": ["id,n", "a,4", "b,1"]}, {})
        self.assertEqual(audit["keep"], {"x": [1, 2]})
        self.assertEqual(audit["retries"], 1)
        self.assertEqual(audit["rejected"], ["Invalid field in right operand, int above width, width 2"])
        self.assertIn(audit["rejected"][0], model.call_args.args[1]["invalid"])

    def test_retry_cannot_drop_failed_input(self):
        bad = {"header": 0, "and": [], "compute": {"replace": 2, "expr": ["/", 1, "0"]}}
        with patch.object(proof.discovery, "decide", side_effect=[{"filters": {"x": bad}}, {}]):
            with self.assertRaisesRegex(ValueError, "Cannot validate"):
                proof.derive("", {"x": ["1 0", "2 0"]}, {})

    def test_waveform_preview_both_directions_and_distractors(self):
        import random

        rng = random.Random(4)
        peaks = [rng.randint(3, 40) for _ in range(240)]
        frame = Image.new("RGB", (300, 120), "white")
        for x, value in enumerate(peaks, 30):
            frame.paste("navy", (x, 60 - value, x + 1, 60 + value))
        rows = [(s * p * 400,) for p in peaks for s in (1, -1, 1, -1)]
        write_wave(self.src, rows)
        self.assertEqual(proof.waveform_preview(self.src, frame)["visible"], "source")
        flipped = frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        self.assertEqual(proof.waveform_preview(self.src, flipped)["visible"], "reversed")
        both = Image.new("RGB", (300, 240))
        both.paste(frame)
        both.paste(flipped, (0, 120))
        self.assertEqual(proof.waveform_preview(self.src, both), {})
        self.assertEqual(proof.waveform_preview(self.src, None), {})
        self.assertEqual(proof.waveform_preview(self.src, Image.new("RGB", (300, 120))), {})
        self.assertEqual(proof.waveform_preview(self.src, Image.new("RGB", (4097, 120))), {})
        for wrong in ([(0,)] * len(rows), [(v, v) for (v,) in rows], rows[::2] + rows[1::2]):
            write_wave(self.dst, wrong)
            self.assertEqual(proof.waveform_preview(self.dst, frame), {})
        write_wave(self.dst, rows, width=3)
        self.assertEqual(proof.waveform_preview(self.dst, frame), {})

    def test_reverse_is_frame_order_across_blocks(self):
        rows = [(i - 100, -i, i + 12) for i in range(16387)]
        write_wave(self.src, rows)
        write_wave(self.dst, rows[::-1])
        self.assertTrue(proof.audio_matches(self.src, self.dst, ["reverse"]))
        rows[1] = (0, 0, 0)
        write_wave(self.dst, rows[::-1])
        self.assertFalse(proof.audio_matches(self.src, self.dst, ["reverse"]))

    def test_signed_and_unsigned_pcm_and_channel_order(self):
        rows = [(17, -45), (-7, 0), (2, 3)]
        for width in (1, 2, 3, 4):
            with self.subTest(width=width):
                write_wave(self.src, rows, width)
                write_wave(self.dst, [(-3, 2), (0, -7), (45, 17)], width)
                self.assertTrue(proof.audio_matches(self.src, self.dst, ["reverse", "swap", "invert:1"]))
                self.assertFalse(proof.audio_matches(self.src, self.dst, ["invert:1", "swap", "reverse"]))
                write_wave(self.dst, [(-17, 45), (7, 0), (-2, -3)], width)
                self.assertTrue(proof.audio_matches(self.src, self.dst, ["invert"]))

    def test_invalid_or_lossy_inputs_are_rejected(self):
        write_wave(self.src, [(-32768,), (0,)])
        for candidate in ([(32767,), (0,)], [(-32768,), (0,)]):
            write_wave(self.dst, candidate)
            self.assertFalse(proof.audio_matches(self.src, self.dst, ["invert"]))
        for bad in ([], ["swap"], ["invert:0"], ["invert:2"], ["exec"], ["reverse"] * 5):
            self.assertFalse(proof.audio_matches(self.src, self.src, bad))
        write_wave(self.dst, [(0,), (-32768,)], rate=11025)
        self.assertFalse(proof.audio_matches(self.src, self.dst, ["reverse"]))
        self.src.write_bytes(self.src.read_bytes()[:-1])
        self.assertIsNone(proof.audio_info(self.src))
        self.dst.write_bytes(b"not a wave")
        self.assertIsNone(proof.audio_info(self.dst))

    def test_conditional_media_metadata_and_pixel_check(self):
        p = self.src.with_suffix(".png")
        im = Image.new("RGBA", (9, 16), "green")
        im.putpixel((1, 0), (4, 3, 8, 111))
        im.save(p)
        write_wave(self.src, [(14999, 0), (3, 12)])
        sizes = proof.geometry(p.parent, [p.name, self.src.name])
        answer = dict(
            images={p.name: {"when": [self.src.name, "channels", "==", 2], "then": ["CCW"], "else": ["cw"]}},
            audio={self.src.name: {"when": [p.name, "width", ">", 10], "then": ["swap"], "else": ["reverse"]}},
        )
        with patch.object(proof.discovery, "decide", return_value=answer) as model:
            audit = proof.derive("goal", {}, sizes)
        self.assertEqual(model.call_args.args[1]["originals"][self.src.name],
                         dict(kind="audio", channels=2, bits=16, rate=22050, frames=2))
        self.assertNotIn("14999", str(model.call_args))
        self.assertEqual(audit["audio"], {self.src.name: ["reverse"]})
        self.assertEqual(audit["images"], {p.name: ["ccw"]})
        dst = self.dst.with_suffix(".png")
        im.transpose(Image.Transpose.ROTATE_90).save(dst)
        self.assertTrue(proof.image_matches(p, dst, audit["images"][p.name]))
        self.assertFalse(proof.image_matches(p, dst, ["rotate_cw"]))
        self.assertFalse(proof.image_matches(p, dst, ["unknown"]))

    def test_branch_evaluated_only_on_retained_rows_and_validated_type(self):
        text = {"source": ["item,status", "1,x", "2,y", "3,x"]}
        source = {"chart.png": dict(width=11, height=14)}
        answer = dict(
            filters={"source": {"header": 1, "and": [[1, "!=", "2"]]}},
            images={"chart.png": {"when": ["source", "all", 2, "==", "x"],
                                  "then": ["flip_horizontal"], "else": ["flip_vertical"]}},
        )
        with patch.object(proof.discovery, "decide", side_effect=[{"audio": {"chart.png": ["reverse"]}}, answer]):
            audit = proof.derive("goal", text, source)
        self.assertTrue(audit["branches"]["chart.png"]["met"])
        self.assertEqual(audit["images"]["chart.png"], ["mirror"])
        self.assertEqual(audit["retries"], 1)

    def test_replan_table_quantifier_on_media_and_preserve_condition(self):
        sizes = {"picture": dict(width=24, height=17), "clip": dict(kind="audio", channels=2, rate=32000)}
        branch = {"when": ["clip", "all", 1, ">", 99], "then": ["cw"], "else": ["half"]}
        bad = {"images": {"picture": branch}, "audio": {"clip": ["swap"]}}
        condition = ["and", ["clip", "rate", ">=", 32000], ["clip", "channels", "==", 2]]
        good = dict(bad, images={"picture": dict(branch, when=condition)})
        with patch.object(proof.discovery, "decide", side_effect=[bad, good]) as model:
            audit = proof.derive("", {}, sizes)
        self.assertEqual(audit["images"]["picture"], ["cw"])
        self.assertEqual(audit["retries"], 1)
        self.assertIn("not a table", audit["rejected"][0])
        request = model.call_args.args[1]
        self.assertEqual(request["numeric_fields"]["clip"], ["channels", "rate"])
        self.assertIn("numeric_fields", request["repair"])
        with patch.object(proof.discovery, "decide", side_effect=[bad, dict(good, images={"picture": ["cw"]})]):
            with self.assertRaisesRegex(ValueError, "dropped media condition"):
                proof.derive("", {}, sizes)

    def test_bad_first_input_does_not_release_later_audio_branch(self):
        sizes = {"picture": dict(width=24, height=17), "clip": dict(kind="audio", channels=2, rate=32000)}
        branch = {"when": ["picture", "width", ">", "height"], "then": ["swap"], "else": ["reverse"]}
        bad = {"images": {"picture": {"when": []}}, "audio": {"clip": [branch]}}
        retry = {"images": {"picture": dict(branch, then=["mirror"], **{"else": ["flip"]})},
                 "audio": {"clip": ["swap"]}}
        with patch.object(proof.discovery, "decide", side_effect=[bad, retry]):
            with self.assertRaisesRegex(ValueError, "dropped media condition"):
                proof.derive("", {}, sizes)

    def test_repair_omitted_conditions_and_check_both_arms(self):
        sizes = {"photo": dict(width=100), "clip": dict(kind="audio", channels=2)}
        flat = dict(images={"photo": ["cw"]}, audio={"clip": ["swap"]})
        rule = {"when": ["photo", "width", ">", 90], "then": ["swap"], "else": ["reverse"]}
        good = dict(images={"photo": {"when": ["clip", "channels", "==", 2], "then": ["cw"], "else": ["flip"]}},
                    audio={"clip": rule})
        with patch.object(proof.discovery, "decide", side_effect=[flat, good]) as model:
            audit = proof.derive("若双声道则右转，否则上下翻。若宽逾90则换声道，否则倒放。", {}, sizes)
        self.assertEqual(len(audit["branches"]), 2)
        self.assertEqual(model.call_args.args[1]["minimum_branches"], 2)
        self.assertEqual(audit["retries"], 1)
        sizes["photo"]["width"] = 90
        with patch.object(proof.discovery, "decide", return_value=good):
            self.assertEqual(proof.derive("", {}, sizes)["audio"]["clip"], ["reverse"])
            rule["then"] = ["unknown"]
            with self.assertRaises(ValueError):
                proof.derive("", {}, sizes)

    def test_unknown_media_fields_have_safe_errors(self):
        sizes = {"picture": dict(width=33, height=19)}
        self.assertTrue(proof.media_condition(["picture", "width", ">", ["picture", "height"]],
                                              sizes, {}, {}, {}, {}))
        for when in (["private", "width", ">", 10], ["picture", "private", "==", 3],
                     ["picture", "width", "private", 10], ["picture", "any", 3, "==", "private"]):
            with self.subTest(when=when), self.assertRaises(ValueError) as problem:
                proof.media_condition(when, sizes, {}, {}, {}, {})
            self.assertNotIn("private", str(problem.exception))

    def test_compound_conditions_and_singleton_branch(self):
        sizes = {"a": dict(width=20, height=13), "b": dict(width=21, height=18)}
        when = ["and", ["a", "width", ">", "height"], ["b", "height", "<", "a", "width"]]
        branch = {"when": when, "then": ["ccw"], "else": ["mirror"]}
        answer = {"images": {"a": [branch], "b": branch}}
        with patch.object(proof.discovery, "decide", return_value=answer):
            self.assertEqual(proof.derive("", {}, sizes)["images"], {"a": ["ccw"], "b": ["ccw"]})
            sizes["b"]["height"] = 20
            self.assertEqual(proof.derive("", {}, sizes)["images"], {"a": ["mirror"], "b": ["mirror"]})
            when[0] = "or"
            self.assertEqual(proof.derive("", {}, sizes)["images"], {"a": ["ccw"], "b": ["ccw"]})

    def test_compound_condition_rejects_unknown_and_unbounded_operands(self):
        sizes = {"a": dict(width=20, height=13)}
        good = ["a", "width", ">", 0]
        nested = ["or", good, good]
        for bad in (["or", good, ["a", "height", "==", "other", "width"]],
                    ["or", good, ["a", "height", "==", "a", "missing"]],
                    ["and", *([good] * 5)], ["and", good, ["or", good, nested]]):
            branch = {"when": bad, "then": ["flip"], "else": ["mirror"]}
            with self.subTest(condition=bad), patch.object(proof.discovery, "decide",
                                                          return_value={"images": {"a": branch}}):
                with self.assertRaises(ValueError):
                    proof.derive("", {}, sizes)

    def test_grouped_headers_and_conditional_audio_on_complete_paragraphs(self):
        sizes = {"track": dict(kind="audio", channels=2)}
        for first, header, retained in (("name:X", 0, [4, 5]), ("name:", 1, [1, 2, 3, 4, 5])):
            text = {"cards": [first, "state:no", "", "name:Y", "state:yes"]}
            answer = {"filters": {"cards": {"header": 1 - header, "and": [[2, "==", "yes"]]}},
                      "audio": {"track": [{"when": ["cards", "all", 1, "==", "Y"],
                                           "then": ["swap"], "else": ["invert"]}]}}
            with self.subTest(header=header), patch.object(proof.discovery, "decide", return_value=answer):
                audit = proof.derive("", text, sizes)
                self.assertEqual(audit["keep"]["cards"], retained)
                self.assertEqual(audit["headers_adjusted"]["cards"]["detected"], header)
                self.assertEqual(audit["audio"]["track"], ["swap"])


if __name__ == "__main__":
    unittest.main()
