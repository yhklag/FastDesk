"""Shared temporary Windows desktop and job lifetime for local workers."""
import json
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import win32event
import win32gui
import win32job
import win32process
import win32service


def close_folder_views(desktop):
    """Release folder windows COM opened outside the job on this disposable desktop."""
    try:
        for hwnd in desktop.EnumDesktopWindows():
            if win32gui.GetClassName(hwnd) == "CabinetWClass" and win32gui.IsWindowEnabled(hwnd):
                win32gui.PostMessage(hwnd, 16, 0, 0)
    except win32gui.error:
        pass


def run(script, mode, timeout, cleanup, request=None):
    name = "FastDesk-" + uuid.uuid4().hex
    desktop = win32service.CreateDesktop(name, 0, 0x87, None)
    job = win32job.CreateJobObject(None, "")
    try:
        kind = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(job, kind)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, kind, info)
        with tempfile.TemporaryDirectory(prefix="fd-verify-") as folder:
            if request is not None:
                (Path(folder) / "request.json").write_text(json.dumps(request), "utf-8")
            start = win32process.STARTUPINFO()
            start.lpDesktop = name
            cmd = subprocess.list2cmdline([sys.executable, "-B", "-X", "utf8", script, name, folder, mode])
            proc, thread, _, _ = win32process.CreateProcess(
                None, cmd, None, None, False, subprocess.CREATE_NO_WINDOW | win32process.CREATE_SUSPENDED,
                None, str(Path(script).parent), start)
            try:
                win32job.AssignProcessToJobObject(job, proc)
                win32process.ResumeThread(thread)
                if win32event.WaitForSingleObject(proc, timeout) != win32event.WAIT_OBJECT_0:
                    raise RuntimeError("Isolated worker timed out")
                code = win32process.GetExitCodeProcess(proc)
                if code:
                    report = Path(folder) / "errors.txt"
                    if not report.is_file():
                        raise RuntimeError(f"Isolated worker exited before reporting (0x{code & 0xffffffff:08x})")
                    raise RuntimeError(report.read_text("utf-8")[-1800:])
                return json.loads((Path(folder) / "result.json").read_text("utf-8"))
            finally:
                if cleanup or win32process.GetExitCodeProcess(proc) == 259:
                    win32job.TerminateJobObject(job, 1)
                    win32event.WaitForSingleObject(proc, 5000)
                    if cleanup:
                        for _ in range(50):
                            if not win32job.QueryInformationJobObject(
                                    job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
                                break
                            time.sleep(0.05)
                        close_folder_views(desktop)
                        # Browser cache handles can outlive the last process in the job briefly.
                        time.sleep(1)
                proc.Close()
                thread.Close()
    finally:
        job.Close()
        desktop.CloseDesktop()
