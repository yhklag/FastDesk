"""Induce field expressions from successful GUI traces on synthetic data only."""

import json
import re
import sqlite3
from contextlib import closing

import freeplan
import planner


def extract(states):
    # Look for a repeated cell shape, one such cell on each visual row.
    grids = []
    inputs = []
    for state in states.values():
        for op, _, *rest in state["controls"].values():
            if op == "write" and rest and rest[0]:
                inputs.append(rest[0])
        for block in state.get("pixels", []):
            if not 3 <= len(block) <= 32:
                continue
            groups = {}
            for i, row in enumerate(block):
                for item in row:
                    parts = item.split()
                    if 2 <= len(parts) <= 10 and all(re.fullmatch("[A-Za-z0-9_-]{1,32}", x) for x in parts):
                        types = tuple(
                            "INTEGER" if re.fullmatch("0|[1-9][0-9]{0,8}", x) else "TEXT" for x in parts
                        )
                        groups.setdefault(types, []).append((i, parts))
            for types, group in groups.items():
                if [i for i, _ in group] == list(range(len(block))):
                    grids.append((types, [parts for _, parts in group]))
    if len(grids) != 1 or len(inputs) > 1:
        raise ValueError("Ambiguous or missing visual structure")
    return (*grids[0], inputs[0] if inputs else "")


FUNCS = {
    "sum",
    "min",
    "max",
    "avg",
    "count",
    "total",
    "round",
    "abs",
    "coalesce",
    "nullif",
    "group_concat",
    "char",
    "substr",
    "replace",
    "trim",
    "rtrim",
    "ltrim",
    "length",
    "instr",
    "upper",
    "lower",
    "ifnull",
}


def allow(op, a, b, db, source):
    ok = (
        op == sqlite3.SQLITE_SELECT
        or op == sqlite3.SQLITE_READ
        and a == "grid"
        and db == "main"
        or op == sqlite3.SQLITE_FUNCTION
        and b in FUNCS
    )
    return sqlite3.SQLITE_OK if ok else sqlite3.SQLITE_DENY


def calculate(query, data, count):
    types, rows, original = data
    if not isinstance(query, str) or len(query) > 1400 or not re.match(r"(?i)^SELECT\b", query):
        raise ValueError("Only a single projection is allowed")
    if re.search(r"(?i)\b(?:WITH|ATTACH|PRAGMA|RECURSIVE|sqlite_\w+)\b", query):
        raise ValueError("Unexpected statement")
    with closing(sqlite3.connect(":memory:", cached_statements=0)) as con:
        columns = ",".join(f"c{i + 1} {kind}" for i, kind in enumerate(types))
        con.execute("CREATE TABLE grid(" + columns + ")")
        con.executemany("INSERT INTO grid VALUES (" + ",".join("?" * len(types)) + ")", rows)
        con.execute("PRAGMA query_only=ON")
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 4096)
        con.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 24)
        con.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 24)
        con.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        con.set_authorizer(allow)
        con.set_progress_handler(lambda: 1, 50000)
        result = con.execute(query, {"original": original}).fetchmany(2)
        if len(result) != 1 or len(result[0]) != count or not re.search(r"(?i)\bgrid\b", query):
            raise ValueError("Wrong output shape")
        if any(type(x) not in (str, int, float) or not 1 <= len(str(x)) <= 512 for x in result[0]):
            raise ValueError("Bad field")
        return list(map(str, result[0]))


INSTRUCTION = """从已验收的界面操作中归纳可迁移的字段计算。输入数据只是样本。输出 JSON {"sql":"SELECT ..."}。
内存表 grid 的列依次为 c1,c2,...，类型见数据。唯一非空原始输入框绑定参数 :original。输出恰好一行，每个写入目标对应一列，严格按列表顺序。不要硬编码样本值。遵守用户目标的全部条件。SQLite 只读单条 SELECT，允许标量子查询和常见聚合函数，不用 WITH。公式须从当前输入动态提取变量。"""


def induce(trace):
    if planner.intent_provider() != "deepseek":
        raise ValueError("This experiment requires opt-in to DeepSeek")
    memory = freeplan.learn(trace)
    if not memory:
        raise ValueError("Need a verified trace")
    context = trace["calls"][0]["context"]
    data = extract(context["windows"])
    targets = [(h["label"], h["action"][1]) for h in trace["history"] if h["op"] == "write"]
    info = {
        "goal": context["goal"],
        "types": data[0],
        "grid": data[1],
        "original": data[2],
        "targets": targets,
    }
    proposal = planner.cloud_intent(
        "deepseek", INSTRUCTION, json.dumps(info, ensure_ascii=False), reason=True
    )
    query = proposal["sql"].strip()
    if calculate(query, data, len(targets)) != [v for _, v in targets]:
        raise ValueError("Does not reproduce verified edits")
    if any(
        ("'" + token + "'").lower() in query.lower() for row in data[1] for token in row if token.isalpha()
    ):
        raise ValueError("Sample literal in query")
    return dict(memory, sql=query, types=list(data[0]), lines=len(data[1]))


def policy(library, report):
    def decide(runner, context):
        memory = freeplan.select_rule(library, context["goal"], context["windows"])
        hints = context["learned"]
        if hints and "sql" in memory and not context["history"]:
            try:
                data = extract(context["windows"])
                if list(data[0]) != memory["types"] or len(data[1]) != memory["lines"]:
                    raise ValueError("Changed table shape")
                route = memory["route"]
                values = iter(calculate(memory["sql"], data, sum(op == "write" for op, _, _ in route)))
                plan = [
                    [ref, next(values)] if op == "write" else [ref]
                    for ref, (op, _, _) in zip(hints, route, strict=True)
                ]
                report["local_plan"] = True
                return plan
            except (ValueError, sqlite3.Error, KeyError):
                report["declined"] = True
        report["model_plans"] = report.get("model_plans", 0) + 1
        return freeplan.ask(runner, context)

    return decide


def compile_rules(experiment, output):
    """Use only self-generated, synthetic local benchmark logs."""
    import time

    report = json.loads((experiment / "results.json").read_text("utf8"))
    output.mkdir()
    seen = set()
    for item in report["trials"]:
        if not item["passed"]:
            continue
        source = f"{item['pair'] + 1:02d}-{item['mode']}"
        log = json.loads((experiment / source / "log.json").read_text("utf8"))
        key = freeplan.learn(log).get("signature")
        if not key or key in seen:
            continue
        start = time.perf_counter()
        for _ in range(2):
            try:
                rule = induce(log)
                break
            except (ValueError, RuntimeError, KeyError, sqlite3.Error) as err:
                print(source, "rejected", type(err).__name__)
        else:
            continue
        seen.add(key)
        rule.update(source=source, ms=round(1000 * (time.perf_counter() - start), 1))
        (output / f"{key}-rule.json").write_text(json.dumps(rule, indent=2), "utf8")
    return len(seen)


if __name__ == "__main__":
    import sys
    from pathlib import Path

    if len(sys.argv) != 3 or planner.intent_provider() != "deepseek":
        sys.exit("Set FASTDESK_PROVIDER=deepseek. Usage: grounding.py SYNTHETIC_RUN NEW_DIRECTORY")
    print(compile_rules(Path(sys.argv[1]), Path(sys.argv[2])), "validated projections")
