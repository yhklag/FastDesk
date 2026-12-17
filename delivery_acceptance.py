"""Integration checks using real programs and disposable input, with no expected data in tool requests."""
import csv
import hashlib
import json
import statistics
import sys
from pathlib import Path
from unittest.mock import patch

import delivery
import isolate

ORDERS = """编号,品名,数量,版本,状态,单价
H04,纸盒,11,1,已验收,5
H02,水杯,5,1,已验收,12
H03,水杯,4,1,已验收,14
H01,灯具,3,2,已验收,86
H03,水杯,4,2,待验收,14
H05,水杯,13,1,已验收,6
H01,灯具,22,1,已验收,86
H02,水杯,8,2,已验收,12
H06,纸盒,2,1,退回,35
"""
STOCK = """仓库,修订,货号,进度,件数
东仓,1,C3,已入库,9
西仓,3,C1,已入库,21
东仓,2,C2,待入库,10
西仓,1,C2,已入库,40
东仓,1,C4,已入库,6
西仓,2,C1,已入库,65
"""
FIRST = "交付一份整理好的 CSV 和题为《到货核对》的 Word 报告及其 PDF 版。每个编号以版本最高的记录为准，只保留状态为已验收的行，金额为数量乘以单价，按金额降序排列，报告含明细、按品名分组的小计和金额合计。"
SECOND = "给我题为《入库明细》的 HTML 报告和 CSV。每个货号只认最新修订，只要进度为已入库的记录，按件数从小到大排列。报告含明细和件数总计。"
THIRD = "只需要题为《华东入库》的 Word 报告。每个货号以最新修订为准，进度为已入库，按件数降序，含明细、按仓库分组的小计和件数总计。"


def exercise(engine, output):
    samples = []
    output.mkdir()
    orders = output / "orders.csv"
    stock = output / "stock.csv"
    orders.write_text(ORDERS, "utf-8-sig")
    stock.write_text(STOCK, "utf-8-sig")

    def trial(name, source, goal, total, ids, extensions, reuse=True):
        target = output / name
        before = source.read_bytes()
        result = engine.execute(source, target, goal, reuse=reuse)
        samples.append({"case": name, "report": result})
        if source.read_bytes() != before:
            raise RuntimeError("Source changed")
        if result["status"] != "verified" or result["total"] != total or result["rows"] != len(ids):
            raise RuntimeError(json.dumps(samples[-1], ensure_ascii=False))
        if set(f.suffix for f in target.iterdir()) != set(extensions):
            raise RuntimeError("Unexpected outputs")
        for path in target.iterdir():
            if hashlib.sha256(path.read_bytes()).hexdigest() != result["sha256"][path.name]:
                raise RuntimeError("Bad published hash")
        if ".csv" in extensions:
            with (target / "details.csv").open(encoding="utf-8-sig", newline="") as stream:
                data = list(csv.DictReader(stream))
            key = "货号" if source == stock else "编号"
            if [r[key] for r in data] != ids:
                raise RuntimeError("Incorrect order after deduplication")
        return result

    original = (orders, FIRST, 487, ["H01", "H02", "H05", "H04"], [".csv", ".docx", ".pdf"])
    first = trial("cold", *original)
    drivers = {t["app"] for t in first["trace"] if t["status"] == "verified"}
    if (not {"IDLE", "JupyterLab", "SQLite", "Pandoc", "WPS Writer"} <= drivers
            or not any(s.get("reason") == "canvas_without_editable_text" for s in first["trace"])):
        raise RuntimeError("Required GUI discovery and cross-application path not exercised")
    for i in range(3):
        for enabled in ((False, True) if i != 1 else (True, False)):
            r = trial(("reuse" if enabled else "control") + str(i+1), *original, reuse=enabled)
            if r["model_calls"] != 2*int(not enabled):
                raise RuntimeError("Unexpected plan reuse")

    # A hot plan must still recompute the selection, order and totals from fresh rows.
    changed = output / "changed.csv"
    changed.write_text(ORDERS.replace("H05,水杯,13", "H05,水杯,7"), "utf-8-sig")
    hot = trial("changed", changed, FIRST, 451, ["H01", "H02", "H04", "H05"], original[-1])
    if hot["model_calls"]:
        raise RuntimeError("Expected same-schema plan reuse")

    # Different schema, data and outputs test the scope of cached knowledge.
    moved = trial("transfer", stock, SECOND, 36, ["C4", "C3", "C1"], [".csv", ".html"])
    if not moved["model_calls"] or not any(s.get("hint") for s in moved["trace"]):
        raise RuntimeError("Expected a new goal with transferable editor experience")

    # Damage one saved intermediate file, without changing the agent or its goal.
    normal = engine.editors.lab_edit
    def damage(path, original, expected):
        action = normal(path, original, expected)
        path.write_text("Incomplete draft\n", "utf8")
        return action

    with patch.object(engine.editors, "lab_edit", damage):
        fixed = trial("recovery", stock, THIRD, 36, ["C1", "C3", "C4"], [".docx"])
    if (not any(s.get("reason") == "saved_content_differs" for s in fixed["trace"])
            or not any(s["app"] == "IDLE" and s["status"] == "verified" for s in fixed["trace"])
            or sum(s["app"] == "SQLite" for s in fixed["trace"]) != 1):
        raise RuntimeError("Did not recover just the damaged step")
    trial("relearned", stock, THIRD, 36, ["C1", "C3", "C4"], [".docx"])

    conflict = output / "conflict.csv"
    conflict.write_text(STOCK+"西仓,3,C1,已入库,88\n", "utf8")
    failed = engine.execute(conflict, output / "rejected", THIRD)
    if failed.get("reason") != "Conflicting revisions" or (output / "rejected").exists():
        raise RuntimeError("Ambiguous source accepted")
    samples.append(dict(case="conflict", report=failed))
    medians = {label: statistics.median(s["report"]["ms"] for s in samples if s["case"].startswith(label))
               for label in ("control", "reuse")}
    result = dict(samples=samples, medians_ms=medians)
    (output / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf8")
    return result


def verify(output):
    return isolate.run(delivery.__file__, "check", 300000, True, {"output": str(output.absolute())})


if __name__ == "__main__":
    result = verify(Path(sys.argv[1]))
    for sample in result["samples"]:
        r = sample["report"]
        print(sample["case"], r["status"], r["ms"], "ms", r.get("total", r.get("reason")))
    print("Median ms", result["medians_ms"])
