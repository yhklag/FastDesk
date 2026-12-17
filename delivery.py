"""Local, bounded goal planner for CSV revisions and independently checked reports."""
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import experience
import isolate
import planner
from editors import Editors
from exports import export_report, export_pdf

PROMPT = """你是本地制表规划器。只输出一行 JSON。根据目标与实际列确定每个字段。不要猜。
格式 {"key":"唯一标识列","revision":"版本列","filter":"筛选列","value":"保留的精确值","product":["新列名","乘数列名","另一个乘数列名"],"sort":"排序列名","direction":"asc或desc","total":"合计列名","group":"分类小计的分组列，没有就填空字符串","title":"标题","format":"docx或html","csv":true,"pdf":false}。同时需要PDF则pdf=true。若无乘法要求 product=[]。不需要另交CSV则csv=false。升序/从小到大用asc，降序/从大到小用desc。Word是docx。只能使用给定列名和目标。"""
LABEL = re.compile(r"[A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff]{0,19}")
CELL = re.compile(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff -]{0,48}")
INT = re.compile(r"(?:0|[1-9][0-9]{0,7})")
FIELDS = set("key revision filter value product sort direction total group title format csv pdf".split())
ROUTE = """以最终交付物为目标，根据需求和当前可用操作规划最短方案。只返回 {"actions":["操作代号",...]}，没有解释。输入只有原始表。每项最多执行一次。不要制作没要求的文件。输出是可执行顺序，包括必要的中间步骤。可用操作代号及能力如下。
html: 将已编辑的报告草稿导出为 HTML。
csv: 用编辑器把已整理数据存为 CSV。
pdf: 将 Word 排版并另存为 PDF。
draft: 用编辑器完成报告草稿。优先用已保存的 CSV，否则可用已整理数据。
docx: 将已编辑的报告草稿导出为 Word。
organize: 用数据库把原始表按需求清理、计算和排序。"""


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read_table(data):
    require(0 < len(data) <= 65536, "CSV size outside limits")
    text = data.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), strict=True))
    require(2 <= len(rows) <= 501, "Expected 1–500 data rows")
    names = rows[0]
    require(4 <= len(names) <= 10 and len(set(map(str.casefold, names))) == len(names)
            and all(LABEL.fullmatch(n) for n in names), "Invalid or ambiguous header")
    require(all(len(row) == len(names) and all(CELL.fullmatch(c) and c.strip() == c for c in row)
                for row in rows[1:]), "Missing, unsafe or unsupported cells")
    return names, [dict(zip(names, row)) for row in rows[1:]]


def check_goal(goal):
    require(1 <= len(goal) <= 380 and not re.search(
        r"支付|登录|提交|发给|邮件|上传|删除|覆盖|交易|密码|密钥|执行|运行|忽略|<\||\[img-|"
        r"排除|不含|不要|不得|仅限|至少|最多|大于|小于|超过|不等|平均|百分比|前[一二三\d]|[<>]", goal),
        "Unsupported objective or restriction")


def validate(goal, columns, plan):
    require(isinstance(plan, dict) and set(plan) == FIELDS, "Incomplete goal")
    require(all(isinstance(plan[k], str) for k in FIELDS - {"product", "csv", "pdf"})
            and isinstance(plan["product"], list) and all(isinstance(x, str) for x in plan["product"]),
            "Invalid goal types")
    p = plan
    compact = re.sub(r"\s+", "", goal)
    key, version, col = p["key"], p["revision"], p["filter"]
    require(len({key, version, col}) == 3 and all(c in columns and c in compact for c in (key, version, col)),
            "Unknown key, revision or filter")
    require(re.search(r"(?:每个|按|相同|同一)" + key, compact)
            and re.search(version + r"(?:最高|最大|最新)|(?:最新|最高|最大)" + version, compact)
            and CELL.fullmatch(p["value"]) and re.search(col + r"(?:为|是|=)" + re.escape(p["value"])
                                                        + r"(?=的|[，。；,;]|$)", compact),
            "Unverified revision or filter")
    available = list(columns)
    prod = p["product"]
    if prod:
        require(len(prod) == 3 and LABEL.fullmatch(prod[0]) and prod[0] not in columns
                and all(c in columns for c in prod[1:])
                and re.search(prod[0] + r"(?:为|=|是)" + prod[1] + r"(?:乘以|×|\*)" + prod[2], compact),
                "Unverified product")
        available.append(prod[0])
    else:
        require(not re.search(r"乘以|×|\*", goal), "Missing product")
    order = "升序|从小到大" if p["direction"] == "asc" else "降序|从大到小"
    require(p["sort"] in available and p["total"] in available and p["direction"] in ("asc", "desc")
            and re.search("按" + p["sort"] + "(?:" + order + ")", compact)
            and len(re.findall("升序|降序|从大到小|从小到大", compact)) == 1
            and re.search(p["total"] + "(?:合计|总计)", compact), "Unverified sorting or total")
    require((p["group"] in columns and "按" + p["group"] + "分组" in compact and "小计" in compact)
            if p["group"] else not re.search("分组|小计", goal), "Unverified grouping")
    fmt = goal.lower()
    docx, html = bool(re.search("docx|word", fmt)), "html" in fmt
    require(docx != html and p["format"] == ("docx" if docx else "html") and p["pdf"] is ("pdf" in fmt)
            and (not p["pdf"] or docx) and p["csv"] is ("csv" in fmt)
            and LABEL.fullmatch(p["title"]) and re.findall("《([^》]+)》", goal) == [p["title"]]
            and "明细" in goal, "Unverified outputs or title")
    return p


def check_actions(proposal, p):
    actions = proposal.get("actions") if isinstance(proposal, dict) else None
    require(isinstance(actions, list) and all(isinstance(a, str) for a in actions), "Invalid actions")
    required = {"organize", "draft", p["format"]} | {k for k in ("csv", "pdf") if p[k]}
    require(len(actions) == len(required) and set(actions) == required, "Missing or unrequested action")
    needs = {"csv": "organize", "draft": "organize", "html": "draft", "docx": "draft", "pdf": "docx"}
    for i, action in enumerate(actions):
        require(action not in needs or needs[action] in actions[:i], "Unmet action prerequisite")
    return actions


def transform(binary, columns, rows, p):
    """SQLite performs the edit. A separate Python calculation checks every row."""
    key, rev, prod = p["key"], p["revision"], p["product"]
    numeric = {rev, p["sort"], p["total"], *prod[1:]} & set(columns)
    latest = {}
    seen = set()
    for row in rows:
        require(all(INT.fullmatch(row[c]) for c in numeric), "Expected nonnegative whole numbers")
        pair = row[key], int(row[rev])
        require(pair not in seen, "Conflicting revisions")
        seen.add(pair)
        if row[key] not in latest or pair[1] > int(latest[row[key]][rev]):
            latest[row[key]] = row
    expected = [dict(r) for r in latest.values() if r[p["filter"]] == p["value"]]
    require(expected, "No matching latest records")
    for row in expected:
        if prod:
            row[prod[0]] = str(int(row[prod[1]]) * int(row[prod[2]]))
    sign = -1 if p["direction"] == "desc" else 1
    expected.sort(key=lambda r: (sign*int(r[p["sort"]]), r[key]))

    # Only generated identifiers and fixed operators reach the SQL grammar.
    ref = {name: f"c{i}" for i, name in enumerate(columns)}
    names = ",".join(ref.values())
    values = ",".join("(" + ",".join("'" + r[k].replace("'", "''") + "'" for k in columns) + ")" for r in rows)
    extra = ""
    if prod:
        ref[prod[0]] = "amount"
        extra = f",CAST({ref[prod[1]]} * {ref[prod[2]]} AS TEXT) AS amount"
    order = "DESC" if sign < 0 else "ASC"
    sql = (f"WITH raw({names}) AS (VALUES {values}), ranked AS (SELECT *, ROW_NUMBER() OVER "
           f"(PARTITION BY {ref[key]} ORDER BY CAST({ref[rev]} AS INTEGER) DESC) AS n FROM raw), "
           f"kept AS (SELECT {names}{extra} FROM ranked WHERE n=1 AND {ref[p['filter']]}='{p['value']}') "
           f"SELECT * FROM kept ORDER BY CAST({ref[p['sort']]} AS INTEGER) {order}, {ref[key]};")
    result = subprocess.run([binary, "-batch", "-bail", "-init", "NUL", "-json", ":memory:"],
                            input=sql.encode(), capture_output=True, check=True, timeout=8,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    actual = [{k: r[v] for k, v in ref.items()} for r in json.loads(result.stdout)]
    require(actual == expected, "Independent row check failed")
    return actual


def serialize(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def report(rows, p):
    table = [list(rows[0]), *[list(row.values()) for row in rows]]
    lines = ["# " + p["title"], "", " | ".join(table[0]), " | ".join(["---"] * len(table[0]))]
    lines.extend(" | ".join(row) for row in table[1:])
    total = sum(int(row[p["total"]]) for row in rows)
    tail = []
    if p["group"]:
        groups = defaultdict(int)
        for row in rows:
            groups[row[p["group"]]] += int(row[p["total"]])
        tail = [f"{k} 小计 {v}" for k, v in sorted(groups.items())]
    tail.append(f"{p['total']}合计 {total}")
    expected = [p["title"], *[c for row in table for c in row], *tail]
    return "\n".join(lines) + "\n\n" + "\n\n".join(tail) + "\n", expected, total


class Delivery:
    def __init__(self, folder, runner, remember=False):
        self.runner = runner
        self.editors = Editors(folder)
        self.routes = {}
        self.plans = {}
        self.hints = experience.Hints(remember)
        for suffix in (".csv", ".md"):
            prior = self.hints.get("delivery", suffix)
            for name in ("JupyterLab", "IDLE"):
                if experience.token(name) in prior:
                    self.routes[suffix] = name

    def execute(self, source, destination, goal, *, reuse=True):
        start = time.perf_counter()
        trace = []
        result = {"status": "blocked", "trace": trace}

        def timed(app, fn, *args):
            t = time.perf_counter()
            value = fn(*args)
            trace.append(dict(app=app, status="verified", ms=round(1000*(time.perf_counter()-t), 2)))
            return value

        pending = {}
        def edit(ext, original, text):
            preferred = self.routes.get(ext) if reuse else None
            saved, app = self.editors.edit(ext, original, text, trace, preferred)
            pending[ext] = app
            return saved

        try:
            require(not os.path.lexists(destination) and destination.parent.is_dir(), "Output must be a new directory")
            require(source.suffix.lower() == ".csv" and source.is_file() and source.stat().st_size <= 65536,
                    "Expected a small CSV")
            check_goal(goal)
            data = source.read_bytes()
            cols, rows = read_table(data)
            cache = (goal, tuple(cols))
            prior = self.plans.get(cache) if reuse else None
            result["model_calls"] = 0
            if prior is None:
                result["model_calls"] += 1
                plan = timed("local planner", planner.structured, self.runner, PROMPT, dict(goal=goal, columns=cols))
                validate(goal, cols, plan)
                result["model_calls"] += 1
                proposal = timed("action planner", planner.structured, self.runner, ROUTE, dict(goal=goal))
            else:
                plan, proposal = prior
                validate(goal, cols, plan)
            p = result["plan"] = plan
            actions = result["actions"] = check_actions(proposal, p)
            sqlite, pandoc = shutil.which("sqlite3.exe"), shutil.which("pandoc.exe")
            require(sqlite and pandoc, "SQLite CLI and Pandoc are required")
            with tempfile.TemporaryDirectory(dir=destination.parent, prefix="fd-output-") as temp:
                stage = Path(temp) / "verified"
                stage.mkdir()
                doc = stage / ("report." + p["format"])
                outputs = {doc.name}
                for action in actions:
                    if action == "organize":
                        ordered = timed("SQLite", transform, sqlite, cols, rows, p)
                    elif action == "csv":
                        saved = edit(".csv", serialize(rows), serialize(ordered))
                        output = stage / "details.csv"
                        output.write_text(saved, "utf-8-sig", newline="\n")
                        require(output.read_text("utf-8-sig") == saved, "CSV mismatch")
                        ordered = list(csv.DictReader(io.StringIO(saved)))
                        outputs.add(output.name)
                    elif action == "draft":
                        markdown, expected, total = report(ordered, p)
                        draft = edit(".md", "Draft\n", markdown)
                    elif action in ("docx", "html"):
                        timed("Pandoc", export_report, pandoc, draft, doc, expected)
                    elif action == "pdf":
                        timed("WPS Writer", export_pdf, doc, expected)
                        outputs.add("report.pdf")
                require(data == source.read_bytes(), "Source changed")
                require({f.name for f in stage.iterdir()} == outputs, "Unexpected or missing files")
                hashes = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in stage.iterdir()}
                require(not os.path.lexists(destination), "Output appeared during execution")
                stage.rename(destination)  # Windows rename fails if the destination already exists.
            result.update(status="verified", rows=len(ordered), total=total, sha256=hashes)
            if reuse:
                self.routes.update(pending)
                self.plans[cache] = p, proposal
                for suffix, app in pending.items():
                    self.hints.put(("delivery", suffix), [experience.token(app)])
                try:
                    self.hints.save()
                except OSError:
                    result["warning"] = "Editor preferences not saved"
        except Exception as exc:
            result["reason"] = str(exc)[:180] if type(exc) in (ValueError, RuntimeError) else type(exc).__name__
        result["ms"] = round(1000*(time.perf_counter()-start), 2)
        return result


def run(source, output, goal, remember=False):
    request = dict(source=str(Path(source).absolute()), output=str(Path(output).absolute()),
                   goal=goal, remember=remember)
    return isolate.run(__file__, "deliver", 125000, True, request)


def worker():
    import asyncio
    import sys
    import win32api
    import win32service
    from fastdesk import Runner

    name, location, mode = sys.argv[1:]
    desktop = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
    if not name.startswith("FastDesk-") or win32service.GetUserObjectInformation(desktop, 2) != name:
        raise RuntimeError("Expected private desktop")
    folder = Path(location)
    sys.stderr = sys.stdout = (folder / "errors.txt").open("x", encoding="utf-8")
    home = folder / "home"
    home.mkdir()
    os.environ.update(HOME=str(home), USERPROFILE=str(home), TEMP=location, TMP=location)
    args = json.loads((folder / "request.json").read_text("utf8"))
    runner = Runner()
    engine = Delivery(folder, runner, args.get("remember", False))
    try:
        if mode == "check":
            from delivery_acceptance import exercise
            result = exercise(engine, Path(args["output"]))
        elif mode == "deliver":
            result = engine.execute(Path(args["source"]), Path(args["output"]), args["goal"])
        else:
            raise ValueError("Unknown mode")
        (folder / "result.json").write_text(json.dumps(result), "utf8")
    finally:
        engine.editors.stack.close()
        asyncio.run(runner.close())


if __name__ == "__main__":
    worker()
