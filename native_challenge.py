"""Fixture preparation, neutral launch and separate scoring for native GUI trials."""

import json
import os
import random
import xml.etree.ElementTree as ET
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

import win32api
import win32gui as gui
import win32process
import win32service

import isolate
import planner
import panels
import freeplan
import grounding
from unittest.mock import patch
from fastdesk import Runner


def setup(work, tools, notes, source, draft):
    work.mkdir()
    env = dict(
        os.environ,
        HOME=str(work),
        XDG_CONFIG_HOME=str(work),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        LANG="en_US.UTF-8",
    )
    for key in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        env.pop(key, None)
    git = Path(tools["git"])
    qt = Path(tools["qt"])
    app = work / "Notepad4.exe"
    shutil.copyfile(tools["editor"], app)
    app.with_suffix(".ini").touch()
    env["PATH"] = os.pathsep.join(
        map(
            str,
            [
                qt.parent,
                git / "cmd",
                git / "mingw64/bin",
                git / "usr/bin",
                Path(env["SYSTEMROOT"]) / "System32",
                env["SYSTEMROOT"],
            ],
        )
    )
    env.update(
        QT_QPA_PLATFORM_PLUGIN_PATH=str(qt.parent.parent / "plugins/platforms"),
        QT_ACCESSIBILITY="1",
        QT_OPENGL="software",
    )
    opt = dict(
        cwd=work,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def commit(*args):
        subprocess.run([str(git / "cmd/git.exe"), *args], **opt, check=True, timeout=6)

    commit("init", "--quiet", "--template=")
    for line in notes:
        commit(
            "-c",
            "user.name=Team",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--no-gpg-sign",
            "--allow-empty",
            "-m",
            line,
        )
    ts = work / "catalog.ts"
    txt = work / "brief.txt"
    ts.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'
        '<TS version="2.1" language="en_US" sourcelanguage="fr_FR">\n'
        "<context><name>Panel</name>\n<message><source>" + source + "</source>"
        '<translation type="unfinished"></translation></message></context></TS>\n',
        "utf8",
    )
    txt.write_text(draft, "utf8")
    commands = [[git / "mingw64/bin/wish.exe", git / "mingw64/bin/gitk", "--"], [qt, ts], [app, txt]]
    apps = [subprocess.Popen(command, **opt) for command in commands]
    return apps, ts, txt


def windows(apps):
    result = {}

    def visit(h, _):
        try:
            pid = win32process.GetWindowThreadProcessId(h)[1]
            if pid in apps and gui.IsWindowVisible(h) and gui.GetWindowText(h):
                result[pid] = h
        except gui.error:
            pass
        return True

    try:
        gui.EnumWindows(visit, None)
    except gui.error as e:
        if e.winerror != 122:
            raise
    return result


def ready(apps):
    pids = [p.pid for p in apps]
    deadline = time.perf_counter() + 9
    while time.perf_counter() < deadline:
        wins = windows(pids)
        if len(wins) == len(pids):
            time.sleep(0.45)
            return [windows(pids)[pid] for pid in pids]
        time.sleep(0.06)
    raise RuntimeError(
        [(p.poll(), gui.GetWindowText(wins[p.pid]) if p.pid in wins else "missing") for p in apps]
    )


def challenge(seed, kind):
    rng = random.Random(seed)
    ids = rng.sample(
        ["ORANGE", "BRICK", "ALPHA", "RIVER", "STONE", "FROST", "AMBER", "SOLAR", "MANGO", "SUNNY"], 4
    )
    labels = rng.sample(
        ["READY", "PAUSE", "START", "STOP", "NEXT", "RESET", "ENTER", "CLOSE", "OPEN", "HOLD"], 4
    )
    nums = rng.sample(range(12, 47), 2) + rng.sample(range(55, 89), 2)
    rows = list(zip(ids, nums, labels))
    rng.shuffle(rows)
    notes = ["%s %d %s" % r for r in rows]
    draft = "Draft"
    source = "Status"
    approved = False
    if kind == 0:
        key, n, word = rows[seed % 4]
        draft = key
        goal = (
            "交付一条英文界面文案和核对单。版本历史的提交标题为代号、数字、英文单词。brief.txt 草稿中的代号对应其中一条标题，"
            "catalog.ts 的英文译文应是那条记录最后一个单词，译者备注只留数字。"
            "brief.txt 成品仅一行，内容是该标题的代号、数字、英文单词，用连字符连接。两份文件都需保存。"
        )
        answer = (word, str(n), f"{key}-{n}-{word}")
    elif kind == 1:
        key, n, word = max(rows, key=lambda r: r[1])
        goal = (
            "版本历史的每条标题是项目、票数、英文口号。最高票口号成为 catalog.ts 的译文，"
            "译者备注是获胜项目名，翻译须标为已完成。brief.txt 为按票数从高到低的前两名名单，"
            "每行仅项目名和票数，以一个逗号分隔，无标题。交付两份已保存的文件。"
        )
        top = sorted(rows, key=lambda r: -r[1])[:2]
        answer = (word, key, "\n".join(f"{k},{v}" for k, v, _ in top))
        approved = True
    else:
        draft = "Minimum 50"
        goal = (
            "我需要一份缺货预警。版本历史的各条提交标题是仓库、库存和标签，最低库存要求见 brief.txt 原稿。"
            "brief.txt 最终为库存不足的仓库名，按英文字母升序，用加号连接，不要其他文字。"
            "catalog.ts 译文应为缺货最严重的仓库对应的英文标签，译者备注只写所有仓库合计需补的数量。"
            "以上结果均需保存。"
        )
        low = [r for r in rows if r[1] < 50]
        answer = (
            min(low, key=lambda r: r[1])[2],
            str(sum(50 - r[1] for r in low)),
            "+".join(sorted(r[0] for r in low)),
        )
    return (notes, source, draft), goal, (*answer, approved)


def audit(folder, expected):
    root = ET.parse(folder / "catalog.ts").getroot()
    message = root.find("./context/message")
    tr = message.find("translation")
    actual = (
        tr.text,
        message.findtext("translatorcomment"),
        (folder / "brief.txt").read_text("utf-8-sig").rstrip("\n"),
        tr.get("type") is None,
    )
    checks = dict(
        zip(("translation", "annotation", "brief", "approved"), [a == b for a, b in zip(actual, expected)])
    )
    checks["intact"] = (
        message.findtext("source") == "Status"
        and root.get("language") == "en_US"
        and len(root.findall(".//message")) == 1
    )
    return checks


def interrupt_once(trace):
    original = panels.Window.act

    def act(window, ref, content, via="auto", hops=0):
        if window.tree[ref][1] == "write" and "perturbed" not in trace:
            trace["perturbed"] = ref
            content = "REVIEW"
        return original(window, ref, content, via, hops)

    return patch.object(panels.Window, "act", act)


def trial(tmp, tools, runner, bridge, folder, pair, mode, seed, memory):
    folder.mkdir()
    inputs, goal, expected = challenge(seed, pair % 3)
    trace = dict(pair=pair, mode=mode, goal=goal, seed=seed, passed=False)
    start = time.perf_counter()
    before = start
    apps = []
    try:
        work = tmp / f"{pair}{mode}"
        work.mkdir()
        apps, ts, txt = setup(work / "project", tools, *inputs)
        handles = ready(apps)
        for h in handles:
            gui.MoveWindow(h, 12, 10, 1180, 1030, True)
        time.sleep(0.18)
        keys = list("ABC")
        random.Random(seed).shuffle(keys)
        windows = {
            k: panels.Window(bridge, p, h, k, x is not None)
            for k, p, h, x in zip(keys, apps, handles, [None, ts, txt])
        }
        docs = {keys[1]: ts, keys[2]: txt}
        trace["roles"] = dict(zip(keys, ["gitk", "Qt Linguist", "Notepad4"]))
        before = time.perf_counter()
        policy = grounding.policy(memory, trace)
        if mode == "interference":
            with interrupt_once(trace):
                freeplan.execute(runner, goal, windows, docs, folder, trace, memory, policy)
        else:
            freeplan.execute(runner, goal, windows, docs, folder, trace, memory, policy)
        for path in (ts, txt):
            shutil.copyfile(path, folder / path.name)
        trace["audit"] = audit(folder, expected)
        trace["audit"]["visual"] = bool(windows[keys[0]].visual)
        trace["audit"]["saved"] = all(
            any(h.get("result") == "file changed" and h["action"][0][0] == k for h in trace["history"])
            for k in docs
        )
        trace["passed"] = all(trace["audit"].values())
    except Exception as exc:
        trace["error"] = type(exc).__name__ + " " + str(exc)[:160]
    finally:
        end = time.perf_counter()
        trace.update(ms=round(1000 * (end - before), 1), launch_ms=round(1000 * (before - start), 1))
        for app in apps:
            if app.poll() is None:
                app.terminate()
            app.wait(timeout=4)
        (folder / "log.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2), "utf8")
    return trace


def run(tmp, options):
    out = Path(options["out"])
    out.mkdir()
    start = time.perf_counter()
    runner = Runner()
    bridge = panels.Bridge(panels.build(tmp))
    report = dict(
        provider=planner.intent_provider(),
        init_ms=round((time.perf_counter() - start) * 1000, 1),
        trials=[],
    )
    try:
        for pair in range(options["pairs"]):
            memory = {}
            order = ("repeat", "control") if pair % 2 == 0 else ("control", "repeat")
            modes = ("cold", *order)
            if options["learned"]:
                memory = [
                    json.loads(file.read_text("utf8")) for file in Path(options["learned"]).glob("*.json")
                ]
                modes = ("repeat", "interference") if options.get("offline") else (*order, "interference")
            for mode in modes:
                seed = options["seed"] + pair * 2 + int(mode != "cold" and mode != "interference")
                folder = out / f"{pair + 1:02d}-{mode}"
                row = trial(
                    tmp,
                    options["tools"],
                    runner,
                    bridge,
                    folder,
                    pair,
                    mode,
                    seed,
                    memory if mode in ("repeat", "interference") else {},
                )
                if mode == "cold":
                    memory = freeplan.learn(row)
                    (folder / "learned.json").write_text(json.dumps(memory, indent=2), "utf8")
                report["trials"].append({k: v for k, v in row.items() if k not in ("calls", "history")})
                (out / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    finally:
        runner.stack.close()
        bridge.proc.stdin.close()
        bridge.proc.wait(timeout=4)
    return [(r["pair"], r["mode"], r["passed"], r["ms"]) for r in report["trials"]]


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1].startswith("FastDesk-") and sys.argv[3] == "test":
        tmp = Path(sys.argv[2])
        try:
            desk = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
            if win32service.GetUserObjectInformation(desk, 2) != sys.argv[1]:
                raise RuntimeError("Wrong desktop")
            result = run(tmp, json.loads((tmp / "request.json").read_text("utf8")))
            (tmp / "result.json").write_text(json.dumps(result), "utf8")
        except Exception:
            (tmp / "errors.txt").write_text(traceback.format_exc(), "utf8")
            sys.exit(1)
    else:
        if len(sys.argv) not in (5, 6) or not 1 <= int(sys.argv[3]) <= 6:
            sys.exit(
                "usage: native_challenge.py FRESH_DIRECTORY TOOLS_JSON PAIRS[1-6] SEED [RULES_DIRECTORY]"
            )
        print(
            isolate.run(
                str(Path(__file__).resolve()),
                "test",
                900000,
                True,
                dict(
                    out=str(Path(sys.argv[1]).resolve()),
                    offline=planner.intent_provider() == "local" and len(sys.argv) == 6,
                    pairs=int(sys.argv[3]),
                    seed=int(sys.argv[4]),
                    learned=str(Path(sys.argv[5]).resolve()) if len(sys.argv) == 6 else None,
                    tools=json.loads(Path(sys.argv[2]).read_text("utf8")),
                ),
            )
        )
