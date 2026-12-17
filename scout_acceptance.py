"""Exercise the project MCP on an isolated, non-interactive Windows desktop."""
import asyncio
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import psutil
import win32api
import win32event
import win32gui as gui
import win32job
import win32process
import win32service

import demo
import native
import web
from acceptance import demo_client


async def ready(process, app, title):
    for _ in range(120):
        if process.poll() is not None:
            break
        try:
            window = native.Window({"app": app, "title": title})
            pid = window.identity[1]
            # On Windows a venv launcher can own the Python process that creates the Qt window.
            if pid == process.pid or (app == "python.exe" and psutil.Process(pid).ppid() == process.pid):
                await asyncio.sleep(0.12)
                return pid
        except (RuntimeError, gui.error):
            pass
        await asyncio.sleep(0.05)
    raise RuntimeError("Missing isolated sample window")


async def worker():
    samples = []
    async with demo_client() as call:
        async def find(process, app, title, goal, expected):
            pid = await ready(process, app, title)
            start = time.perf_counter()
            data = await call("find", app=app, title=title, pid=pid, goal=goal)
            elapsed = round(1000 * (time.perf_counter()-start), 2)
            if (data["status"] != "found" or data["reads"] != [expected] or
                    process.poll() is not None or any(a["name"] == "删除全部" for a in data["actions"])):
                raise RuntimeError("Unexpected navigation result")
            samples.append(dict(title=title, goal=goal, ms=elapsed, result=data))
            return len(data["actions"])

        for seed, goal in [(4, "配送代码"), (4, "配送代码"), (18, "配送代码"), (25, "器材编号"),
                           (52, "检验日期"), (7, "档案位置")]:
            value = secrets.token_hex(4)
            with demo.windows("unseen", str(seed), goal, value) as proc:
                steps = await find(proc, demo.APP, "FastDesk Unseen", goal, value)
                samples[-1]["seed"] = seed
                if len(samples) == 1:
                    first = steps
                if len(samples) == 2 and not (samples[-1]["result"]["had_hints"] and steps < first):
                    raise RuntimeError("The second search did not benefit from prior observations")
        with subprocess.Popen([sys.executable, "-B", "-X", "utf8", demo.FIXTURES / "qt_options.py"],
                              creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                for goal in ("Draw style", "Interpolation", "Title"):
                    await find(proc, "python.exe", "Figure options", goal, goal)
                for kind, direction in [("line", "up"), ("bars", "down"), ("candles", "up")]:
                    title = "FastDesk " + kind
                    pid = await ready(proc, "python.exe", title)
                    start = time.perf_counter()
                    data = await call("chart", app="python.exe", title=title, pid=pid)
                    if data["kind"] != kind or data["direction"] != direction:
                        raise RuntimeError("Chart classification failed")
                    if kind == "line":
                        if abs(data["peak_x_fraction"]-0.6) > .02 or abs(data["trough_x_fraction"]-.2) > .02:
                            raise RuntimeError("Wrong line extrema")
                    elif (data["count"], data["peak_1based"], data["trough_1based"]) != (
                            (7, 2, 5) if kind == "bars" else (8, 6, 2)):
                        raise RuntimeError("Wrong column extrema")
                    samples.append(dict(title=title, ms=round(1000*(time.perf_counter()-start), 2), result=data))
            finally:
                stop_python(proc)
    return samples


def stop_python(proc):
    if proc.poll() is None:
        for child in psutil.Process(proc.pid).children():
            if child.name().lower() == "python.exe":
                child.terminate()
                child.wait(timeout=5)
        if proc.poll() is None:
            proc.terminate()


def verify(*, tasks=False, real=False, visual=False):
    name = "FastDesk-" + uuid.uuid4().hex
    desktop = win32service.CreateDesktop(name, 0, 0x87, None)
    job = win32job.CreateJobObject(None, "")
    try:
        kind = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(job, kind)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, kind, info)
        with tempfile.TemporaryDirectory(prefix="fd-verify-") as folder:
            start = win32process.STARTUPINFO()
            start.lpDesktop = name
            cmd = subprocess.list2cmdline([sys.executable, "-B", "-X", "utf8", __file__, name, folder,
                                          "visual" if visual else "real" if real else "tasks" if tasks else "scout"])
            proc, thread, _, _ = win32process.CreateProcess(
                None, cmd, None, None, False, subprocess.CREATE_NO_WINDOW | win32process.CREATE_SUSPENDED,
                None, str(web.ROOT), start)
            try:
                win32job.AssignProcessToJobObject(job, proc)
                win32process.ResumeThread(thread)
                timeout = 240000 if visual else 170000 if real else 110000
                if win32event.WaitForSingleObject(proc, timeout) != win32event.WAIT_OBJECT_0:
                    raise RuntimeError("Isolated acceptance timed out")
                if win32process.GetExitCodeProcess(proc):
                    raise RuntimeError((Path(folder) / "errors.txt").read_text("utf-8")[-1800:])
                return json.loads((Path(folder) / "result.json").read_text("utf-8"))
            finally:
                if real or visual or win32process.GetExitCodeProcess(proc) == 259:
                    win32job.TerminateJobObject(job, 1)
                    win32event.WaitForSingleObject(proc, 5000)
                    if real or visual:
                        for _ in range(50):
                            if not win32job.QueryInformationJobObject(
                                    job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
                                break
                            time.sleep(0.05)
                        # Browser cache handles can outlive the last process in the job briefly.
                        time.sleep(1)
                proc.Close()
                thread.Close()
    finally:
        job.Close()
        desktop.CloseDesktop()


if __name__ == "__main__":
    if len(sys.argv) == 4:
        name, folder, mode = sys.argv[1:]
        active = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
        if not name.startswith("FastDesk-") or win32service.GetUserObjectInformation(active, 2) != name:
            raise RuntimeError("Expected the private test desktop")
        os.environ.update(TEMP=folder, TMP=folder)
        sys.stderr = sys.stdout = (Path(folder) / "errors.txt").open("x", encoding="utf-8")
        if mode == "visual":
            from visual_acceptance import worker as visual_worker
            results = asyncio.run(visual_worker(Path(folder)))
        elif mode == "real":
            from real_acceptance import worker as real_worker
            results = asyncio.run(real_worker(Path(folder)))
        elif mode == "tasks":
            from task_acceptance import worker as task_worker
            results = asyncio.run(task_worker())
        else:
            results = asyncio.run(worker())
        (Path(folder) / "result.json").write_text(json.dumps(results, ensure_ascii=False), "utf-8")
    else:
        print("在独立桌面启动模拟窗口和 Matplotlib 设置页，通常需要几十秒。")
        for sample in verify():
            data = sample["result"]
            steps = " → ".join(a["name"] for a in data.get("actions", []))
            print(sample["title"], sample.get("goal", ""), steps or data.get("kind"), sample["ms"], "ms")
        print("通过 · 9 次无预设路径查找，3 次无数字图表读取")
