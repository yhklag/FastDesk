"""Exercise fastdesk_review on three unmodified Qt applications using disposable documents."""
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import win32gui
import win32process
from PIL import Image, ImageDraw, ImageFont

from acceptance import demo_client
from scout_acceptance import verify

GOAL = "各找一条 Batch=642 且 Status=Approved 的记录，读取 Amount，合计并标出超过 130 的窗口"
BIN = Path(os.environ.get("QT_BIN", Path(sys.base_prefix) / "Library/bin"))
APPS = ("assistant", "designer", "linguist")


def records(index, amount, stale):
    batch = 715 if stale else 642
    items = [(297, "Approved", 380), (batch, "Draft", 570), (840, "Final", 300),
             (750, "Approved", 218), (870, "Draft", 410)]
    if stale:
        items[stale-1] = (batch, "Draft", 999)
    if index:
        items[index-1] = (batch, "Approved", amount)
    return items


def cards(folder, items):
    folder.mkdir()
    font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts/arialbd.ttf"), 34)
    for i, (batch, state, qty) in enumerate(items):
        im = Image.new("RGB", (540, 364), "white")
        pen = ImageDraw.Draw(im)
        pen.rectangle((12, 12, 524, 350), outline="#7085aa", width=3)
        for j, value in enumerate([f"Batch: {batch}", f"Status: {state}", f"Amount: {qty}", f"Sheet: {i+1}"]):
            pen.text((55, 30+j*79), value, font=font, fill="#122040")
        im.save(folder / f"report-{i}.png")


def documents(folder, sets):
    help_dir = folder / "help"
    namespace = "org.example.reports." + uuid.uuid4().hex
    cards(help_dir, sets[0])
    toc = ""
    for i in range(len(sets[0])):
        (help_dir / f"bill{i}.html").write_text(
            f'<html><head><title>Section {i+1}</title></head><body><img src="report-{i}.png"></body></html>',
            "utf-8")
        toc += f'<section title="Report {i+1}" ref="bill{i}.html"/>'
    (help_dir / "test.qhp").write_text(
        f'<QtHelpProject version="1.0"><namespace>{namespace}</namespace><virtualFolder>doc</virtualFolder>'
        f'<filterSection><toc>{toc}</toc><files><file>*.html</file><file>*.png</file></files></filterSection>'
        '</QtHelpProject>', "utf-8")
    url = f"qthelp://{namespace}/doc/bill0.html"
    (help_dir / "test.qhcp").write_text(
        '<QHelpCollectionProject version="1.0"><assistant><title>Shipment checks</title>'
        f'<startPage>{url}</startPage><cacheDirectory base="collection">cache</cacheDirectory></assistant>'
        '<docFiles><generate><file><input>test.qhp</input>'
        '<output>test.qch</output></file></generate><register><file>test.qch</file></register>'
        '</docFiles></QHelpCollectionProject>', "utf-8")
    subprocess.run([BIN / "qhelpgenerator.exe", "test.qhcp", "-o", "test.qhc"], cwd=help_dir,
                   capture_output=True, check=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)

    form = folder / "form" / "review.ui"
    cards(form.parent, sets[1])
    tabs = "".join(
        f'<widget class="QWidget" name="page{i}"><attribute name="title"><string>{title}</string></attribute>'
        f'<layout class="QVBoxLayout" name="box{i}"><item><widget class="QLabel" name="image{i}">'
        f'<property name="pixmap"><pixmap>report-{i}.png</pixmap></property></widget></item></layout></widget>'
        for i, title in enumerate(("North", "South", "Harbor", "Transit", "Depot")))
    form.write_text(
        '<ui version="4.0"><class>Review</class><widget class="QWidget" name="Review">'
        '<property name="geometry"><rect><x>0</x><y>0</y><width>820</width><height>560</height></rect></property>'
        '<widget class="QTabWidget" name="pages"><property name="geometry">'
        '<rect><x>135</x><y>20</y><width>660</width><height>500</height></rect></property>'
        f'{tabs}</widget></widget></ui>', "utf-8")

    catalog = folder / "sample.ts"
    messages = "".join(
        f'<context><name>Group {i+1}</name><message><source>Batch: {b} | Status: {s} | Amount: {q}</source>'
        f'<translation>货运单{i+1}</translation></message></context>' for i, (b, s, q) in enumerate(sets[2]))
    catalog.write_text(
        '<?xml version="1.0" encoding="utf-8"?><!DOCTYPE TS><TS version="2.1" language="zh_CN" sourcelanguage="en_US">'
        f'{messages}</TS>', "utf-8")
    return [["-collectionFile", help_dir / "test.qhc", "-showUrl", url], [form], [catalog]]


@contextmanager
def opened(folder, positions, amounts, stale=(0, 0, 0)):
    folder.mkdir()
    docs = documents(folder, [records(*args) for args in zip(positions, amounts, stale, strict=True)])
    processes = {}
    try:
        for app, args in zip(APPS, docs, strict=True):
            processes[app] = subprocess.Popen([BIN / (app + ".exe"), *args], stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                               creationflags=subprocess.CREATE_NO_WINDOW)
        time.sleep(2)
        handles = {}
        def collect(hwnd, _):
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) and win32gui.IsWindowEnabled(hwnd):
                handles.setdefault(pid, []).append(hwnd)

        win32gui.EnumWindows(collect, None)
        specs = []
        for app, proc in processes.items():
            if proc.poll() is not None or len(handles.get(proc.pid, [])) != 1:
                raise RuntimeError("Expected one ready test window for " + app)
            hwnd, = handles[proc.pid]
            if app != "designer":
                win32gui.MoveWindow(hwnd, 40, 40, 1120, 800, True)
            specs.append(dict(pid=proc.pid, app=app+".exe", title=win32gui.GetWindowText(hwnd)))
        time.sleep(.5)
        yield specs
    finally:
        for proc in processes.values():
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)


async def worker(folder):
    # Only the instruction and pinned window identities cross into FastDesk.
    memory = folder / "memory"
    samples = []
    async def trial(call, name, specs, expected, remember=True):
        start = time.perf_counter()
        revised = name in ("moved", "relearned", "missing")
        goal = GOAL.replace("642", "715") if revised else GOAL
        result = await call("review", windows=specs, instruction=goal, remember=remember)
        elapsed = round(1000*(time.perf_counter()-start), 2)
        samples.append(dict(name=name, ms=elapsed, report=result))
        if expected:
            answer = dict(sum=str(sum(expected)), values=list(map(str, expected)),
                          flagged=[i for i, v in enumerate(expected, 1) if v > 130])
            fields = [dict(Batch="715" if revised else "642", Status="Approved", Amount=str(v)) for v in expected]
            if (result["status"] != "computed" or result.get("result") != answer
                    or [row["fields"] for row in result["evidence"]] != fields):
                raise RuntimeError(json.dumps(samples[-1], ensure_ascii=False))
        elif result["status"] != "blocked" or "result" in result:
            raise RuntimeError("Incorrect aggregate for missing target")
        for trace in result["sources"]:
            if trace["restore"] not in ("verified", "content_verified"):
                raise RuntimeError("Unverified return to initial content")
            if name in ("reuse", "moved", "relearned"):
                decision = "reject" if name == "moved" else "verified"
                if not any(s["hint"] and s["decision"] == decision for s in trace["steps"]):
                    raise RuntimeError("Expected evidence of hint use or rejection")
        return result

    initial = (4, 3, 4)
    amounts = (126, 154, 143)
    with opened(folder / "first", initial, amounts) as specs:
        async with demo_client(memory) as call:
            await trial(call, "first", specs, amounts)
            await trial(call, "control", specs, amounts, False)
            await trial(call, "reuse", specs, amounts)

    moved = (5, 4, 2)
    changed = (136, 124, 174)
    with opened(folder / "changed", moved, changed, initial) as specs:
        async with demo_client(memory) as call:
            await trial(call, "moved", specs, changed)
            await trial(call, "relearned", specs, changed)
    path = memory / "hints-v1.json"
    before = path.read_bytes()
    with opened(folder / "absent", (3, 0, 2), amounts, moved) as specs:
        async with demo_client(memory) as call:
            negative = await trial(call, "missing", specs[:2], None)
            if (len(negative["evidence"]) != 1 or len(negative["sources"]) != 2
                    or len(negative["sources"][1]["steps"]) != 5 or path.read_bytes() != before):
                raise RuntimeError("Incomplete negative control or unwanted learning")
    return samples


if __name__ == "__main__":
    for sample in verify(visual=True):
        report = sample["report"]
        print(sample["name"], sample["ms"], "ms", report["status"], report.get("result", report.get("reason")))
