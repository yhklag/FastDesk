"""Bounded two-window reconciliation of a visible UIA grid or a tab-separated text block."""
import asyncio
import json
import re
from decimal import Decimal

import experience
import native
import scout
from tasks import ALIGN, IDENTIFIER, LABEL, LIMITS, NUMBER, Stop, UNAVAILABLE, UNSAFE

INTENT = """将用户的双表核对请求拆分为 JSON。只能按唯一标识列对齐，计算另一数值列的绝对差，根据阈值筛选，按要求合计筛选结果。不能完成完整请求时只返回 {"op":"unsupported"}。支持时返回 op="reconcile"，key 和 field 逐字摘录列名，comparison 是 ">" 或 ">="，threshold 是原文数字字符串，total 是是否合计差额的布尔值。
例如：帮我用商品编号配对两张表，数量相差超过4的都列出来，差额加起来是多少？ => {"op":"reconcile","key":"商品编号","field":"数量","comparison":">","threshold":"4","total":true}
例如：找出金额差值至少10的条目，以单号为准 => {"op":"reconcile","key":"单号","field":"金额","comparison":">=","threshold":"10","total":false}
输入："""
CONDITION = re.compile(r"(?:绝对差|差值|相差|差额)\s*(大于等于|大于|超过|至少|>=|>|≥)\s*"
                       r"(\d{1,12}(?:\.\d{1,6})?)(?![\d.])")
COLUMN = r"([\w -]{1,32}?)(?:[（(]对应([\w -]{1,32})[）)])?"
REQUEST = re.compile(
    r"(?:请|帮我)?按(?:照)?" + COLUMN + r"(?:逐行)?(?:核对|对比|比较)" + COLUMN +
    r"[,， ]*(?:(?:找出|筛选|只列出|列出|只列)(差额|差值|绝对差|左侧多出|右侧多出)"
    r"(大于等于|大于|超过|至少|>=|>|≥)(\d{1,12}(?:\.\d{1,6})?)(?:的记录|的行|的项)?)?"
    r"[,， ]*(?:(?:再|并|然后)?(合计|汇总)(?:差额|差值|绝对差))?[。.]?")


def parse(text):
    m = REQUEST.fullmatch(text.strip())
    if not m:
        return None
    key, key2, field, field2, direction, op, threshold, total = m.groups()
    names = [n for n in (key, key2, field, field2) if n]
    if any(not safe(n) or LIMITS.search(n) or re.search("并|然后|差额|合计|只列|筛选|列出|找出|排序|以及|如果", n)
           for n in names):
        raise Stop("无法完整解析对账条件")
    if key == field or (key2 or key) == (field2 or field):
        raise Stop("标识列和数值列必须不同")
    if any(IDENTIFIER.search(n) for n in (field, field2 or field)):
        raise Stop("标识列不能参与运算")
    return {"op": "reconcile", "left": [key, field], "right": [key2 or key, field2 or field],
            "direction": {"左侧多出": "left", "右侧多出": "right"}.get(direction, "absolute"),
            "comparison": ">=" if op in ("大于等于", "至少", ">=", "≥") else ">",
            "threshold": threshold or "0", "total": bool(total)}


def condition(text):
    """Verify the predicate independently of the model."""
    match = CONDITION.search(text)
    if not match or not re.search(r"按|以|根据|用", text):
        return None
    rest = text[:match.start()] + text[match.end():]
    if (LIMITS.search(rest) or re.search(r"不|除外|排除|最|其中|前[几一二三四五六七八九十]|"
                                       r"排序|截取|只取|每组|百分|比例|[左右]侧|\d|[%％]", rest)
            or re.match(r"件|箱|个|台|张|套|元|吨|千克|kg|米|小时|天|万|亿", text[match.end():].lstrip())):
        raise Stop("还存在未支持的条件，未核对表格")
    return match


def verify_intent(text, predicate, proposed):
    if not isinstance(proposed, dict) or set(proposed) != {
            "op", "key", "field", "comparison", "threshold", "total"}:
        raise Stop("无法确认完整对账目标")
    key, field = proposed["key"], proposed["field"]
    comparison = ">=" if predicate[1] in ("大于等于", "至少", ">=", "≥") else ">"
    total = bool(re.search(r"合计|汇总|总和|求和|加起来|之和", text))
    if (proposed["op"] != "reconcile" or proposed["comparison"] != comparison
            or proposed["threshold"] != predicate[2] or proposed["total"] is not total
            or not all(isinstance(n, str) and safe(n) and n in text for n in (key, field))
            or not re.search(r"(?:按(?:照)?|用|以|根据)\s*" + re.escape(key), text)
            or not text[:predicate.start()].strip().removesuffix("的").endswith(field)
            or (total and not re.search(r"(?:合计|汇总|求和)(?:这些|所有)?差[额值]|"
                                        r"差[额值](?:的)?(?:加起来|总和|之和|求和|合计)", text))):
        raise Stop("对账字段、条件或汇总要求无法从原句验证")
    plan = parse(f"按{key}核对{field}")
    if not plan or plan["left"] != [key, field]:
        raise Stop("对账字段未通过验证")
    return dict(plan, comparison=comparison, threshold=predicate[2], total=total)


def safe(name):
    return bool(name and name == name.strip() and LABEL.fullmatch(name)
                and not (UNSAFE.search(name) or scout.RISK.search(name)))


def table(items):
    if len(items) != 1:
        raise Stop("窗口必须只有一张可访问的表格或一块制表符文本")
    item = items[0]
    labels = item["labels"]
    if not 2 <= len(labels) <= 32 or not 1 <= item["count"] <= 128:
        raise Stop("表格大小超出限制")
    if len(set(labels)) != len(labels) or any(not n.strip() for n in labels):
        raise Stop("表头为空或重复")
    return item


def editor_table(text, indices):
    lines = text.replace("\r\n", "\n").rstrip("\n").split("\n")
    labels = lines[0].split("\t")
    if len(lines) > 129 or len(labels) > 32 or "\r" in text.replace("\r\n", ""):
        raise Stop("编辑器文本超出表格限制")
    rows = []
    for line in lines[1:]:
        cells = line.split("\t")
        if len(cells) != len(labels):
            raise Stop("编辑器行列长度不一致")
        if indices is not None:
            if max(indices) >= len(labels) or any(len(cells[i]) > 128 for i in indices):
                raise Stop("编辑器列变化或内容太长")
            rows.append([cells[i] for i in indices])
    return table([dict(kind="editor", labels=labels, count=len(lines)-1, rows=rows)])


async def columns(plan, headers, memory, infer):
    if any(name not in headers[0] for name in plan["left"]):
        raise Stop("左表缺少指定列")
    targets = plan["right"]
    mapped = []
    basis = []
    for i, goal in enumerate(targets):
        if goal != plan["left"][i]:
            matches = [goal] if goal in headers[1] else []
            source = "explicit"
        else:
            known = memory.get("columns", *plan["left"], i)
            matches = [n for n in headers[1] if n == goal or (safe(n) and experience.token(n) in known)]
            source = "exact" if goal in matches else "learned"
        if len(matches) > 1:
            raise Stop("同一列有多个候选表头")
        if not matches and source == "explicit":
            raise Stop("右表缺少指定列")
        mapped.append(matches[0] if matches else None)
        basis.append(source if matches else "model")
    missing = [name for name, actual in zip(targets, mapped) if not actual]
    if missing:
        names = [n for n in headers[1] if safe(n) and n not in mapped]
        proposed = await infer(ALIGN, {"goals": missing, "labels": names})
        if not isinstance(proposed, dict) or set(proposed) != set(missing):
            raise Stop("模型未能对齐表头")
        for name, choices in proposed.items():
            if not isinstance(choices, list) or len(choices) != 1 or choices[0] not in names:
                raise Stop("无法唯一对齐表头")
            mapped[targets.index(name)] = choices[0]
    if mapped[0] == mapped[1] or IDENTIFIER.search(mapped[1]):
        raise Stop("对齐后的列角色冲突")
    qualifiers = ("已发", "已售", "冻结", "在途", "待出库", "可用", "锁定", "预计", "压缩后")
    if any((q in plan["left"][1]) != (q in mapped[1]) for q in qualifiers):
        raise Stop("两表统计口径不同")
    return mapped, basis


def calculate(plan, pairs):
    records = []
    units = set()
    for rows in pairs:
        values = {}
        for key, raw in rows:
            if not key.strip() or key != key.strip() or UNAVAILABLE.fullmatch(key) or key in values:
                raise Stop("存在空白、缺失或重复的行标识")
            match = NUMBER.fullmatch(raw)
            if not match:
                raise Stop("数值格式无效")
            units.add(match[2] or "")
            values[key] = Decimal(match[1])
        records.append(values)
    left, right = records
    if left.keys() != right.keys():
        raise Stop(f"两表标识集合不同，左表独有 {len(left.keys()-right.keys())} 行，"
                   f"右表独有 {len(right.keys()-left.keys())} 行，未汇总")
    if len(units) != 1:
        raise Stop("全表单位不一致")
    threshold = Decimal(plan["threshold"])
    matches, corroborated = [], set()
    total = Decimal(0)
    different = 0
    for key, a in left.items():
        b = right[key]
        if a == b:
            corroborated.add(a)
        else:
            different += 1
        gap = {"left": a-b, "right": b-a, "absolute": abs(a-b)}[plan["direction"]]
        if gap < threshold or (gap == threshold and plan["comparison"] == ">"):
            continue
        total += gap
        matches.append({"key": key, "left": format(a, "f"), "right": format(b, "f"), "gap": format(gap, "f")})
    result = {"checked": len(left), "different": different, "unit": units.pop(), "rows": matches}
    if plan["total"]:
        result["total_gap"] = format(total, "f")
    return result, len(corroborated) >= 2


async def run(runner, stack, windows, plan, report, memory, infer):
    steps = report["steps"]
    readers = [await stack.enter_async_context(scout.session(runner, w, table=True)) for w in windows]

    async def inspect(i, indices=None):
        items = await readers[i]() if indices is None else await readers[i](json.dumps(indices))
        if items:
            return table(items)
        if indices is None:
            steps.append({"action": "try_editor", "window": i+1, "reason": "no_accessible_table"})
        elif metadata[i]["kind"] != "editor":
            raise Stop("表格在读取中消失")
        text = await asyncio.to_thread(native.editor_text, windows[i])
        return editor_table(text, indices)

    metadata = await asyncio.gather(inspect(0), inspect(1))
    headers = [m["labels"] for m in metadata]
    steps.append({"action": "discover_tables", "sources": [m["kind"] for m in metadata]})
    mapped, basis = await columns(plan, headers, memory, infer)
    steps.append({"action": "align", "columns": mapped, "basis": basis})
    selected = [plan["left"], mapped]
    indices = [[names.index(n) for n in names_to_read] for names, names_to_read in zip(headers, selected)]

    async def read_rows():
        data = await asyncio.gather(*(inspect(i, cols) for i, cols in enumerate(indices)))
        result = []
        for original, current in zip(metadata, data):
            if dict(current, rows=[]) != original or len(current["rows"]) != current["count"]:
                raise Stop("表结构发生变化")
            result.append(current["rows"])
        return result

    pairs = await read_rows()
    steps.append({"action": "read_columns", "counts": [len(rows) for rows in pairs]})
    await asyncio.sleep(0.04)
    if pairs != await read_rows():
        raise Stop("表格读数发生变化，已丢弃结果")
    steps.append({"action": "recheck", "count": 2})
    result, verified = calculate(plan, pairs)
    if "model" in basis and not verified:
        raise Stop("模型建议缺少两组不同数值的交叉验证，请明确指定对应列")
    steps.extend([{"action": "join_unique"}, {"action": "filter", "matched": len(result["rows"])}])
    if plan["total"]:
        steps.append({"action": "sum_gaps"})
    if verified:
        for i, name in enumerate(mapped):
            if basis[i] in ("explicit", "model"):
                memory.put(("columns", *plan["left"], i), [experience.token(name)])
        memory.save()
    for i, rows in enumerate(pairs):
        report["evidence"].append({"window": i+1, "columns": selected[i], "rows": rows})
    report.update(status="computed", result=result)
