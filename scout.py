"""Discover text in an explicitly targeted window without an application profile."""
import asyncio
import json
import re
import subprocess
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import win32api
import win32gui as gui

import experience
import native
import web


def compile_probe(runner):
    if runner.probe is None:
        framework = Path(win32api.GetWindowsDirectory()) / "Microsoft.NET/Framework64/v4.0.30319"
        folder = runner.stack.enter_context(tempfile.TemporaryDirectory(prefix="fd-uia-"))
        exe = Path(folder) / "UIProbe.exe"
        refs = ["/r:" + str(framework / "WPF" / (name + ".dll"))
                for name in ("UIAutomationClient", "UIAutomationTypes", "WindowsBase")]
        subprocess.run([framework / "csc.exe", "/nologo", "/codepage:65001", "/out:" + str(exe),
                        "/r:System.Web.Extensions.dll", *refs, web.ROOT / "UIProbe.cs"],
                       creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.PIPE,
                       check=True, timeout=10)
        runner.probe = exe
    return runner.probe


@asynccontextmanager
async def session(runner, window, *, table=False, visual=False):
    exe = compile_probe(runner)
    foreground = gui.GetForegroundWindow()
    mode = ["table"] if table else ["visual"] if visual else []
    proc = await asyncio.create_subprocess_exec(
        exe, *map(str, (*window.identity, foreground)), *mode,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, limit=512000, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        async def observe(command=None):
            window.check()
            if gui.GetForegroundWindow() != foreground:
                raise RuntimeError("Foreground changed during search")
            if command is not None:
                proc.stdin.write((command + "\n").encode("ascii"))
                await proc.stdin.drain()
            line = await proc.stdout.readline()
            if not line:
                raise RuntimeError("Window probe exited")
            result = json.loads(line)
            if isinstance(result, dict):
                raise RuntimeError(result["error"])
            window.check()
            if gui.GetForegroundWindow() != foreground:
                raise RuntimeError("Foreground changed during search")
            return result

        yield observe
    finally:
        proc.stdin.close()
        if proc.returncode is None:
            proc.kill()
        await proc.wait()


RISK = re.compile(r"删除|清空|提交|发送|支付|下单|交易|授权|确认|购买|注销|退出|安装|重置|密码|密钥|"
                  r"delete|remove|clear|submit|send|pay|order|trade|authoriz|confirm|purchase|"
                  r"logout|sign out|install|reset|password|secret", re.I)


def match(rows, goal):
    found = []
    for row in rows:
        if row["kind"] != "Text":
            continue
        pieces = re.split(r"[：:]", row["name"], maxsplit=1)
        heading = pieces[0].strip()
        plain = re.sub(r"[\(（]&?[A-Za-z][\)）]$", "", heading).strip()
        if goal.casefold() in (heading.casefold(), plain.casefold()):
            found.append(pieces[-1].strip() or heading)
    if len(found) > 1:
        raise RuntimeError("Ambiguous goal on current page")
    if not found:
        tabs = [r for r in rows if r["kind"] in ("TreeItem", "TabItem")
                and r["name"].casefold() == goal.casefold()]
        if len(tabs) == 1 and tabs[0]["selected"]:
            return tabs[0]["name"]
    return found[0] if found and found[0] else None


def choose(rows, goal, visited, hints):
    options = []
    for i, row in enumerate(rows):
        kind, name = row["kind"], row["name"]
        if kind not in ("TabItem", "TreeItem") or len(name) > 100 or RISK.search(name):
            continue
        key = kind, name
        if row["selected"]:
            visited.add(("s", row["id"]))
        verb = "e" if row["expand"] else "s"
        if (verb, row["id"]) in visited or (verb == "s" and not row["select"]):
            continue
        if sum((r["kind"], r["name"]) == key for r in rows) != 1:
            continue
        # Prefer a previous hit, then descend into the newly visible branch.
        overlap = len(set(goal.casefold()) & set(name.casefold()))
        preferred = key in hints or (bool(hints) and experience.token(*key) in hints)
        priority = (name.casefold() == goal.casefold(), preferred, kind == "TreeItem", verb == "e",
                    ("e", row["id"]) not in visited, overlap, -i)
        options.append((priority, verb, i))
    if options:
        _, verb, index = max(options)
        return verb, index


async def search(observe, goal, hints, *, reader=None, resume=False):
    rows = await observe("?") if resume else await observe()
    actions, visited = [], set()
    while True:
        value = await reader(rows) if reader else match(rows, goal)
        if value is not None:
            # A confirmed selection already has two identical post-action snapshots.
            # Re-read after a custom reader, which may have awaited model inference.
            if actions and reader is None:
                fresh = after
            else:
                await asyncio.sleep(0.04)
                fresh = await observe("?")
            if rows != fresh or (not reader and value != match(fresh, goal)):
                raise RuntimeError("Readback changed during verification")
            keep = {(r["kind"], r["name"]) for r in rows if r["selected"] or
                    ("e", r["id"]) in visited}
            return {"status": "found", "reads": [value], "actions": actions}, keep
        step = choose(rows, goal, visited, hints)
        if step is None or len(actions) >= 16:
            return {"status": "limit" if step else "not_found", "reads": [], "actions": actions}, set()
        verb, index = step
        row = rows[index]
        visited.add((verb, row["id"]))
        actions.append({"op": "expand" if verb == "e" else "select",
                        "role": row["kind"], "name": row["name"]})
        after = await observe(verb + str(index))
        deadline = time.monotonic() + 1.5
        while True:
            await asyncio.sleep(0.04)
            current = await observe("?")
            same = [r for r in current if r["id"] == row["id"] and r["name"] == row["name"]]
            if len(same) == 1 and current == after and current != rows:
                if (verb == "s" and same[0]["selected"]) or (verb == "e" and not same[0]["expand"]):
                    rows = current
                    break
            if time.monotonic() >= deadline:
                raise RuntimeError("Unconfirmed selection. No repeat.")
            after = current


async def locate(runner, observe, app, title, goal, memory, *, resume=False):
    hints = runner.hints.get((app, title, goal), set()) | memory.get("route", goal)
    data, keep = await search(observe, goal, hints, resume=resume)
    data["had_hints"] = bool(hints)
    return data, keep


def remember_route(runner, memory, app, title, goal, keep):
    if keep:
        key = app, title, goal
        if key not in runner.hints and len(runner.hints) >= 32:
            runner.hints.pop(next(iter(runner.hints)))
        runner.hints[key] = keep
        memory.put(("route", goal), [experience.token(*item) for item in keep])


async def find(runner, app, title, goal, pid=None, remember=False):
    goal = goal.strip()
    if not 1 <= len(goal) <= 100 or RISK.search(goal) or any(ord(c) < 32 for c in goal):
        raise ValueError("Expected a non-sensitive label to find")
    async with runner.lock, asyncio.timeout(32):
        start = time.perf_counter()
        window = native.Window({"app": app, "title": title})
        if pid is not None and window.identity[1] != pid:
            raise RuntimeError("Process does not match")
        memory = experience.Hints(remember)
        async with session(runner, window) as observe:
            data, keep = await locate(runner, observe, app, title, goal, memory)
        remember_route(runner, memory, app, title, goal, keep)
        if keep:
            memory.save()
        data["elapsed_ms"] = round(1000 * (time.perf_counter() - start), 2)
        return data
