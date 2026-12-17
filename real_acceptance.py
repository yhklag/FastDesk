"""Opt-in Windows integration test. Uses installed programs with synthetic data on a private desktop."""
import asyncio
import json
import os
import statistics
import subprocess
import time
import winreg
import zipfile
from contextlib import contextmanager
from pathlib import Path

import win32gui
import win32process

from acceptance import demo_client
from scout_acceptance import verify


def installed(name):
    key = r"Software\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + name
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            path = Path(winreg.QueryValue(hive, key).strip('"'))
        except OSError:
            continue
        if path.name.lower() == name.lower() and path.is_file():
            return path
    raise RuntimeError("Required program not found in App Paths: " + name)


def launch(*args):
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


@contextmanager
def properties(name):
    proc = launch(Path(os.environ["WINDIR"]) / "System32/rundll32.exe", "shell32.dll,Control_RunDLL", name)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=5)


async def target(proc, name, fragment):
    for _ in range(140):
        if proc.poll() is not None:
            break
        titles = []

        def collect(hwnd, _):
            if win32process.GetWindowThreadProcessId(hwnd)[1] == proc.pid and win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if fragment in title:
                    titles.append(title)

        try:
            win32gui.EnumWindows(collect, None)
        except win32gui.error:
            pass
        if len(titles) == 1:
            await asyncio.sleep(0.35)
            return dict(app=name, title=titles[0], pid=proc.pid)
        await asyncio.sleep(0.10)
    raise RuntimeError("Expected a unique isolated window for " + name)


async def navigation(results, memory):
    goals = ["指针", "指针选项", "滚轮"]
    for batch in [False, True]:
        timings = []
        async with demo_client(memory) as call:
            for _ in range(4):
                with properties("main.cpl") as proc:
                    spec = await target(proc, "rundll32.exe", "鼠标")
                    start = time.perf_counter()
                    if batch:
                        row = await call("task", instruction="依次查找" + "、".join(goals), windows=[spec])
                        if row.get("result") != dict(zip(goals, goals)) or row["model_calls"]:
                            raise RuntimeError("Unexpected batch navigation: " + str(row))
                        paths = [s["path"] for s in row["steps"]]
                    else:
                        paths = []
                        for goal in goals:
                            item = await call("find", **spec, goal=goal)
                            if item["reads"] != [goal]:
                                raise RuntimeError("Unexpected single navigation")
                            paths.append(item["actions"])
                    timings.append(round(1000 * (time.perf_counter()-start), 2))
                    if [[a["name"] for a in path] for path in paths] != [[g] for g in goals]:
                        raise RuntimeError("Unequal navigation workload")
        results.append({"app": "Windows Mouse", "mode": "batch" if batch else "separate",
                        "calls_ms": timings, "warm_median_ms": statistics.median(timings[1:])})

    for attempt in range(2):
        async with demo_client(memory) as call:
            with properties("main.cpl") as proc:
                spec = await target(proc, "rundll32.exe", "鼠标")
                row = await call("find", **spec, goal="选择指针移动速度", remember=True)
                if (row["status"] != "found" or "选择指针移动速度" not in row["reads"][0]
                        or row["had_hints"] != bool(attempt)):
                    raise RuntimeError("Verified route not recovered: " + str(row))
                results.append({"app": "Windows Mouse", "mode": "restart" if attempt else "discover",
                                "route": [a["name"] for a in row["actions"]], "ms": row["elapsed_ms"]})
    with properties("intl.cpl") as proc:
        spec = await target(proc, "rundll32.exe", "区域")
        async with demo_client(memory) as call:
            row = await call("find", **spec, goal="非 Unicode 程序中所使用的当前语言")
            if row["status"] != "found" or not any(a["name"] == "管理" for a in row["actions"]):
                raise RuntimeError("Regional dialog exploration failed")
            results.append({"app": "Windows Region", "mode": "discover",
                            "route": [a["name"] for a in row["actions"]], "ms": row["elapsed_ms"]})


async def worker(folder):
    memory = folder / "memory"
    results = []
    await navigation(results, memory)
    archive = folder / "sample.zip"
    with zipfile.ZipFile(archive, "w") as output:
        for name, size in [("Alpha", 12), ("Beta", 5), ("Gamma", 8), ("Delta", 40), ("Echo", 18)]:
            output.writestr(name + ".txt", b"A"*size)
    first = folder / "manifest.txt"
    first.write_text("文件名\t字节数\nGamma.txt\t11\nAlpha.txt\t12\nEcho.txt\t12\nBeta.txt\t19\nDelta.txt\t40\n",
                     encoding="utf-8-sig")
    second = folder / "revised.txt"
    second.write_text("字节数\t文件名\n4\tBeta.txt\n12\tAlpha.txt\n11\tEcho.txt\n40\tDelta.txt\n11\tGamma.txt\n",
                      encoding="utf-8-sig")
    profile = folder / "code"
    (profile / "User").mkdir(parents=True)
    (profile / "User/settings.json").write_text(json.dumps({
        "workbench.startupEditor": "none", "editor.accessibilitySupport": "on",
        "telemetry.telemetryLevel": "off", "update.mode": "none"}), encoding="utf-8")
    # The outer job owns all three processes, including renderer children.
    seven = launch(installed("7zFM.exe"), archive)
    chrome = launch(installed("chrome.exe"), "--user-data-dir="+str(folder/"chrome"),
                    "--disable-background-networking", "--disable-sync", "--no-first-run",
                    "--no-default-browser-check", "--disable-extensions", "--force-renderer-accessibility",
                    "--disable-features=Translate", "--app="+first.as_uri())
    code = launch(installed("Code.exe"), "--user-data-dir", profile, "--extensions-dir", folder/"extensions",
                  "--disable-extensions", "--disable-telemetry", "--new-window", "--force-renderer-accessibility", second)
    left = await target(seven, "7zFM.exe", archive.name)
    right = await target(chrome, "chrome.exe", first.name)
    revised = await target(code, "Code.exe", second.name)
    third = folder / "third.txt"
    third.write_text("文件名\t字节数\nEcho.txt\t18\nDelta.txt\t40\nBeta.txt\t7\nAlpha.txt\t4\nGamma.txt\t2\n",
                     encoding="utf-8-sig")
    npp = Path(os.environ["ProgramFiles"]) / "Notepad++/notepad++.exe"
    settings = folder / "npp"
    settings.mkdir()
    # Avoid an updater taking focus in the disposable, unattended profile.
    (settings / "config.xml").write_text(
        '<NotepadPlus><GUIConfigs><GUIConfig name="noUpdate">yes</GUIConfig></GUIConfigs></NotepadPlus>',
        encoding="utf-8")
    editor = launch(npp, "-multiInst", "-noSession", "-noPlugin", "-settingsDir="+str(settings), third)
    alternative = await target(editor, npp.name, third.name)
    await asyncio.sleep(1)
    for app, spec, expected in [
            ("Chrome", right, {"Beta.txt": "14", "Echo.txt": "6"}),
            ("VS Code", revised, {"Echo.txt": "7"}),
            ("Notepad++", alternative, {"Alpha.txt": "8", "Gamma.txt": "6"})]:
        async with demo_client(memory) as call:
            for attempt in range(2):
                start = time.perf_counter()
                row = await call("task", instruction="按名称核对大小，只列差额大于3的记录并合计差额",
                                 windows=[left, spec], remember=True)
                ms = round(1000*(time.perf_counter()-start), 2)
                output = row.get("result", {})
                expected_basis = "model" if app == "Chrome" and not attempt else "learned"
                align = next((s for s in row["steps"] if s["action"] == "align"), {})
                if (row["status"] != "computed" or output["checked"] != 5
                        or row["model_calls"] != int(expected_basis == "model")
                        or {r["key"]: r["gap"] for r in output["rows"]} != expected
                        or output["total_gap"] != str(sum(map(int, expected.values())))
                        or align.get("basis") != [expected_basis]*2):
                    raise RuntimeError("Reconciliation failed on " + app + ": " + str(row))
                results.append({"app": "7-Zip + " + app, "mode": expected_basis, "ms": ms,
                                "model_calls": row["model_calls"], "steps": row["steps"], "result": output})
            if app == "Chrome":
                goal = "用名称对齐两边的文件，把大小相差至少3的列出来，再合计差额。"
                row = await call("task", instruction=goal, windows=[left, spec], remember=True)
                if (row["status"] != "computed" or row["plan_basis"] != "model"
                        or row["result"]["total_gap"] != "23" or len(row["result"]["rows"]) != 3):
                    raise RuntimeError("Inclusive threshold failed: " + str(row))
                results.append({"app": "7-Zip + Chrome", "mode": "natural", "ms": row["elapsed_ms"],
                                "model_calls": row["model_calls"], "steps": row["steps"], "result": row["result"]})
    return results


if __name__ == "__main__":
    print(json.dumps(verify(real=True), indent=2, ensure_ascii=False))
