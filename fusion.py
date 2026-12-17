"""Opt-in visual review of tabs or tree entries in trusted, non-sensitive windows."""
import asyncio
import io
import re
import time
from decimal import Decimal

import win32gui

import experience
import native
import scout
import tasks
import vision

FIELD = r"[\w-]{1,24}?"
PAIR = rf"({FIELD})\s*(?:=|为|是)\s*({FIELD})"
REQUEST = re.compile(
    rf"(?:请)?(?:在每个窗口|在各窗口|每个窗口|分别|各)?(?:查找|找到|找)(?:一条|一份)?\s*"
    rf"({PAIR}(?:\s*(?:且|并且|和)\s*{PAIR})?)\s*(?:的记录|的单据)?[,， ]+"
    rf"(?:读取|提取|读出)\s*({FIELD})\s*[,， ]+(合计|求和|比较|求差)"
    r"(?:[,， ]*(?:并|再)?(?:标出|列出)(超过|大于|至少)\s*(\d{1,12}(?:\.\d{1,6})?)\s*的(?:来源|窗口))?[。.]?")


def parse(text):
    if len(text) > 200 or tasks.UNSAFE.search(text) or scout.RISK.search(text):
        raise tasks.Stop("只允许非敏感查询")
    m = REQUEST.fullmatch(text.strip())
    if not m:
        raise tasks.Stop("请指定一至两个相等条件、一个数值字段和汇总操作")
    _, first, value, second, other, field, op, comparison, limit = m.groups()
    keys = [first, field] + ([second] if second else [])
    if (len(set(k.casefold() for k in keys)) != len(keys) or tasks.IDENTIFIER.search(field)
            or any(tasks.LIMITS.search(k) or re.search("不|别|除外|忽略|前几|只读", k) for k in keys)):
        raise tasks.Stop("字段冲突或不支持此条件")
    where = {first: value}
    if second:
        where[second] = other
    return {"where": where, "field": field, "op": "sum" if op in ("合计", "求和") else "range",
            "comparison": ">=" if comparison == "至少" else ">", "threshold": limit}


def summarize(plan, evidence):
    values = [Decimal(row["fields"][plan["field"]]) for row in evidence]
    value = sum(values) if plan["op"] == "sum" else max(values)-min(values)
    output = {plan["op"]: format(value, "f"), "values": [format(v, "f") for v in values]}
    if plan["threshold"] is not None:
        limit = Decimal(plan["threshold"])
        output["flagged"] = [i for i, v in enumerate(values, 1)
                             if v > limit or (plan["comparison"] == ">=" and v == limit)]
    return output


def fields(lines, plan):
    """Parse only complete labelled values. Ambiguity must never yield a result."""
    found = {}
    for name in [*plan["where"], plan["field"]]:
        values = []
        for line in lines:
            if line["score"] < .86:
                continue
            for part in re.split(r"[|｜\n]", re.sub("[·•]", " ", line["text"])):
                m = re.fullmatch(r"\s*" + re.escape(name) + r"\s*[:：]\s*([-\w.]+)\s*", part, re.I)
                if m:
                    values.append(m[1])
        if len(values) > 1:
            raise tasks.Stop("同一视图中的目标字段不唯一")
        if not values or tasks.UNAVAILABLE.fullmatch(values[0]):
            return None
        if name in plan["where"] and not re.fullmatch(FIELD, values[0]):
            return None
        found[name] = values[0]
    if not re.fullmatch(r"-?(?:0|[1-9]\d{0,14})(?:\.\d{1,6})?", found[plan["field"]]):
        return None
    return found


def candidates(rows):
    groups = {}
    panels = [r["box"] for r in rows if r["kind"] in ("Image", "Document")
              and r["box"][2] >= 160 and r["box"][3] >= 80]
    for i, row in enumerate(rows):
        name = row["name"]
        if (row["kind"] not in ("TabItem", "TreeItem") or not row["select"]
                or scout.RISK.search(name) or tasks.UNSAFE.search(name)):
            continue
        x, y, width, height = row["box"]
        # A tab strip immediately above a visible content panel can use ordinary names.
        aligned = (row["kind"] == "TabItem" and re.fullmatch(r"[\w -]{1,36}", name)
                   and any(px <= x+width/2 <= px+pw and 0 <= py-y-height <= height
                           for px, py, pw, _ in panels))
        m = re.fullmatch(r"([^\W\d_][\w -]{0,31}?)[ -]?(\d{1,4})", name)
        if not aligned and not m:
            continue
        axis = y if row["kind"] == "TabItem" else x
        group = groups.setdefault((row["kind"], None if aligned else m[1], axis), {})
        if name in group:
            raise tasks.Stop("存在重名导航项")
        group[name] = i
    choices = [g for g in groups.values() if len(g) >= 2]
    # A selected page group outranks unselected object and suggestion lists.
    selected = [g for g in choices if any(rows[i]["selected"] for i in g.values())]
    choices = selected or choices
    if len(choices) != 1 or len(choices[0]) > 12:
        raise tasks.Stop("需要一组 2 到 12 个可选择的编号页，或紧贴内容区的标签页")
    return choices[0]


def pixels(image, row, origin):
    x, y, w, h = map(int, row["box"])
    x -= origin[0]
    y -= origin[1]
    if x < 0 or y < 0 or w < 8 or h < 8 or x+w > image.width or y+h > image.height:
        return None
    return image.crop((x, y, x+w, y+h))


def ocr(image, scale=1, *, single_line=False):
    if scale != 1:
        image = image.resize((round(image.width*scale), round(image.height*scale)))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    try:
        data = vision.recognize(buf.getvalue(), single_line=single_line)
    except Exception as exc:
        raise tasks.Stop("本地识别失败 " + type(exc).__name__) from exc
    if data["truncated"]:
        raise tasks.Stop("识别结果过多")
    return data["lines"]


def visible_label(image, row, origin):
    region = pixels(image, row, origin)
    if region is None:
        return False
    def normalize(s):
        return re.sub(r"\s", "", s).casefold()
    lines = ocr(region, 3 if region.height < 40 else 1)
    if not lines or any(line["score"] < .90 for line in lines):
        return False
    if len(lines) == 1:
        return normalize(lines[0]["text"]) == normalize(row["name"])
    # OCR may split or duplicate the final digit. Require an intact second read.
    if any(normalize(line["text"]) not in normalize(row["name"]) for line in lines):
        return False
    other = ocr(region, 4 if region.height < 40 else 1.5)
    return (len(other) == 1 and other[0]["score"] >= .90
            and normalize(other[0]["text"]) == normalize(row["name"]))


def trim_blank_margin(area):
    """Avoid scaling several screens of empty space in single-line editors."""
    from PIL import Image, ImageChops
    if area.width < area.height*6:
        return area
    background = Image.new(area.mode, area.size, area.getpixel((0, 0)))
    bounds = ImageChops.difference(area, background).getbbox()
    if not bounds:
        return area
    return area.crop((max(0, bounds[0]-6), 0, min(area.width, bounds[2]+6), area.height))


def read_page(image, rows, plan, origin, confirm=False):
    # Prefer the visible text or image region over unrelated toolbars and suggestion lists.
    regions = []
    for row in rows:
        if row["kind"] not in ("Edit", "Image", "Document"):
            continue
        area = pixels(image, row, origin)
        if area is None:
            continue
        if row["kind"] == "Edit":
            text = fields([{"text": row["text"], "score": 1}], plan)
            if text:
                regions.append((trim_blank_margin(area), text, "edit"))
        elif area.width >= 160 and area.height >= 80:
            regions.append((area, None, row["kind"].lower()))
    if not regions:
        regions = [(image, None, "window")]
    if len(regions) > 4:
        raise tasks.Stop("候选内容区过多")
    results = []
    for area, control, source in regions:
        scale = (3.5 if confirm else 3) if source == "edit" else (1.15 if confirm else 1)
        scale = min(scale, 1280 / max(area.size))
        read = None
        if control and area.height <= 40:
            # Only use the line shortcut when all fields match the independent UIA values.
            read = fields(ocr(area, scale, single_line=True), plan)
            if not read:
                read = fields(ocr(area, scale * .8, single_line=True), plan)
        if not read:
            read = fields(ocr(area, scale), plan)
        if not read and not confirm:
            read = fields(ocr(area, scale * .8), plan)
        if control and control != read:
            raise tasks.Stop("可见文字和控件值不符")
        if read:
            results.append((read, source))
    if len(results) > 1:
        raise tasks.Stop("多个内容区同时匹配")
    return results[0] if results else (None, "unreadable")


async def capture(window):
    origin = win32gui.ClientToScreen(window.hwnd, (0, 0))
    image = await asyncio.to_thread(window.capture_frame)
    if win32gui.ClientToScreen(window.hwnd, (0, 0)) != origin:
        raise tasks.Stop("窗口位置发生变化")
    return image, origin


async def navigate(see, window, rows, label):
    idx = candidates(rows).get(label)
    if idx is None:
        raise tasks.Stop("导航目标已消失")
    image, origin = await capture(window)
    if not await asyncio.to_thread(visible_label, image, rows[idx], origin):
        raise tasks.Stop("导航文字与控件位置无法互证，未点击")
    if await see("?") != rows:
        raise tasks.Stop("导航前界面发生变化")
    await see("v" + str(idx))
    deadline = time.monotonic()+1.6
    while True:
        await asyncio.sleep(.05)
        fresh = await see("?")
        group = candidates(fresh)
        if list(group) != list(candidates(rows)):
            raise tasks.Stop("导航分组发生变化")
        if [n for n, i in group.items() if fresh[i]["selected"]] == [label]:
            return fresh
        if time.monotonic() > deadline:
            raise tasks.Stop("切换未确认，不重复点击")


async def inspect(runner, window, plan, hints, trace):
    key = ("review", window.app, *plan["where"], plan["field"])
    learned = hints.get(*key)
    async with scout.session(runner, window, visual=True) as observe:
        async def see(command=None):
            return await asyncio.wait_for(observe(command), 4)
        rows = await see()
        group = candidates(rows)
        active = [name for name, i in group.items() if rows[i]["selected"]]
        if len(active) > 1:
            raise tasks.Stop("多个页面同时被选中")
        initial = active[0] if active else None
        trace.update(candidates=len(group), initial=initial, restore="unchanged" if initial else "no_initial_selection")
        order = sorted(group, key=lambda n: experience.token(n) not in learned)
        if not initial:
            # Some views open on page one with no highlighted item. Check this
            # hypothesis before using any remembered shortcuts.
            first = next(iter(group))
            order.remove(first)
            order.insert(0, first)
        current = initial
        initial_read = None
        stable = True
        prior = None
        try:
            for name in [initial] + [n for n in order if n != initial]:
                if name != current:
                    stable = False
                    rows = await navigate(see, window, rows, name)
                    stable = True
                    current = name
                image, origin = await capture(window)
                record, basis = await asyncio.to_thread(read_page, image, rows, plan, origin)
                if name == initial:
                    initial_read = record
                step = {"page": name, "basis": basis, "hint": experience.token(name) in learned}
                trace["steps"].append(step)
                if prior is not None and record == prior:
                    if not initial and len(trace["steps"]) == 2:
                        initial = name
                    step["decision"] = "unchanged_skip"
                    continue
                if not record:
                    step["decision"] = "unreadable"
                    continue
                prior = record
                mismatch = [k for k, v in plan["where"].items() if record[k] != v]
                if mismatch:
                    step.update(decision="reject", mismatch=mismatch)
                    continue
                if await see("?") != rows:
                    raise tasks.Stop("复核前控件变化")
                image, origin = await capture(window)
                confirmed, _ = await asyncio.to_thread(read_page, image, rows, plan, origin, True)
                if confirmed != record or await see("?") != rows:
                    raise tasks.Stop("二次识别不一致")
                step["decision"] = "verified"
                return record, (key, [experience.token(name)] if name else [])
            raise tasks.Stop("没有找到满足全部条件且可验证的记录")
        finally:
            if not stable:
                trace["restore"] = "unsafe_to_retry"
            elif initial and initial != current:
                trace["restore"] = "unconfirmed"
                rows = await navigate(see, window, rows, initial)
                image, origin = await capture(window)
                restored, _ = await asyncio.to_thread(read_page, image, rows, plan, origin)
                if not initial_read or restored != initial_read:
                    raise tasks.Stop("原始页面内容未能复原")
                trace["restore"] = "verified" if trace["initial"] else "content_verified"


async def run(runner, instruction, windows, remember=False):
    start = time.perf_counter()
    report = {"status": "blocked", "sources": [], "evidence": []}
    try:
        plan = parse(instruction)
        if not 1 <= len(windows) <= 4 or (plan["op"] == "range" and len(windows) < 2):
            raise tasks.Stop("需指定一至四个不同窗口，求差至少两个")
        report["plan"] = plan
        async with runner.lock, asyncio.timeout(85):
            pinned = []
            for spec in windows:
                w = native.Window({"title": spec.title, "app": spec.app})
                if spec.pid is not None and w.identity[1] != spec.pid:
                    raise tasks.Stop("进程标识不符")
                if any(other.identity == w.identity for other in pinned):
                    raise tasks.Stop("窗口不能重复")
                pinned.append(w)
            hints = experience.Hints(remember)
            pending = []
            for i, window in enumerate(pinned, 1):
                trace = {"window": i, "steps": []}
                report["sources"].append(trace)
                t = time.perf_counter()
                try:
                    record, hint = await inspect(runner, window, plan, hints, trace)
                finally:
                    trace["ms"] = round(1000*(time.perf_counter()-t), 2)
                report["evidence"].append({"window": i, "fields": record})
                pending.append(hint)
            output = summarize(plan, report["evidence"])
            for key, values in pending:
                hints.put(key, values)
            hints.save()
            report.update(status="computed", result=output)
    except (ValueError, OSError, RuntimeError, TimeoutError) as exc:
        report["reason"] = str(exc) or "视觉任务超时"
    report["elapsed_ms"] = round(1000*(time.perf_counter()-start), 2)
    return report
