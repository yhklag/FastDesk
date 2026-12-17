"""Disposable local editors. No global keystrokes, user notebooks or editor profiles."""
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from contextlib import ExitStack

import psutil


class Unusable(RuntimeError):
    pass


def idle_edit(path, original, text):
    # Host the real IDLE editor on the worker's private desktop. Find the editor
    # by its visible contents and the Save command by the live Tk menu tree.
    from idlelib.pyshell import PyShellFileList
    from tkinter import Tk

    def walk(root):
        for child in root.winfo_children():
            yield child
            yield from walk(child)

    root = Tk(className="Idle")
    root.withdraw()
    try:
        editor = PyShellFileList(root).open(str(path))
        root.update()
        controls = list(walk(root))
        boxes = [b for b in controls if b.winfo_class() == "Text" and b.winfo_viewable()
                 and b.get("1.0", "end-1c") == original and b.cget("state") == "normal"]
        saves = [(m, i) for m in controls if m.winfo_class() == "Menu"
                 for i in range((m.index("end") or 0)+1) if m.type(i) == "command"
                 and m.entrycget(i, "label") == "Save" and m.entrycget(i, "state") == "normal"]
        if not editor or len(boxes) != 1 or len(saves) != 1:
            raise Unusable("no_unique_editor_or_save")
        box, (menu, index) = boxes[0], saves[0]
        box.delete("1.0", "end")
        box.insert("1.0", text)
        root.update()
        if box.get("1.0", "end-1c") != text:
            raise Unusable("draft_changed")
        menu.invoke(index)
        root.update()
        editor.close()
        return "Text / Save"
    finally:
        root.destroy()


def stop(process):
    if process.poll() is None:
        process.terminate()
    process.wait(timeout=5)


class Editors:
    def __init__(self, folder):
        self.folder = folder
        self.docs = folder / "documents"
        self.docs.mkdir()
        self.stack = ExitStack()
        self.browser = None
        self.page = None

    def start_lab(self):
        from playwright.sync_api import sync_playwright
        self.token = secrets.token_hex(24)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        self.base = f"http://127.0.0.1:{port}"
        config = self.folder / "profile"
        env = dict(os.environ, JUPYTER_TOKEN=self.token, JUPYTER_NO_CONFIG="1",
                   JUPYTER_CONFIG_DIR=str(config), JUPYTER_DATA_DIR=str(config / "data"),
                   JUPYTER_RUNTIME_DIR=str(config / "runtime"), IPYTHONDIR=str(config / "ip"),
                   JUPYTERLAB_SETTINGS_DIR=str(config / "settings"), JUPYTERLAB_WORKSPACES_DIR=str(config / "ws"))
        proc = psutil.Popen([sys.executable, "-I", "-B", "-m", "jupyterlab", "--core-mode", "--no-browser",
                            "--ServerApp.ip=127.0.0.1", "--ServerApp.port_retries=0",
                            f"--ServerApp.port={port}", f"--ServerApp.root_dir={self.docs}",
                            "--LabApp.check_for_updates_class=jupyterlab.handlers.announcements.NeverCheckForUpdate"],
                           env=env, cwd=self.docs, creationflags=subprocess.CREATE_NO_WINDOW,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.stack.callback(stop, proc)
        for _ in range(160):
            if proc.poll() is not None:
                raise Unusable("lab_unavailable")
            # Under a venv the launcher may have one Python child.
            if any(c.status == "LISTEN" and c.laddr == ("127.0.0.1", port)
                   for p in [proc, *proc.children()] for c in p.net_connections(kind="tcp")):
                break
            time.sleep(.1)
        else:
            raise Unusable("no_local_listener")
        self.process = proc
        pw = self.stack.enter_context(sync_playwright())
        self.browser = pw.chromium.launch(headless=True)
        self.stack.callback(self.browser.close)

    def lab_edit(self, path, original, text):
        if not self.browser:
            self.start_lab()
        if self.process.poll() is not None:
            raise Unusable("lab_exited")
        page = self.page
        if page is None:
            ctx = self.browser.new_context(accept_downloads=False, service_workers="block")
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.base+"/") else r.abort())
            page = ctx.new_page()
            page.set_default_timeout(8000)
        try:
            if self.page is None:
                page.goto(f"{self.base}/lab/workspaces/{path.stem}/tree/{path.name}?token={self.token}",
                          wait_until="domcontentloaded")
            else:
                page.get_by_role("menuitem", name="File", exact=True).click()
                page.get_by_text("Open from Path…", exact=True).click()
                page.get_by_text("Open Path", exact=True).wait_for()
                box = page.locator("input:visible")
                box.fill(path.name)
                box.press("Enter")
            page.locator('[role=tab].jp-mod-current').filter(has_text=path.name).wait_for()
            page.locator("[contenteditable=true]:visible, canvas:visible").first.wait_for()
            areas = page.locator("[contenteditable=true]:visible")
            if not areas.count() and page.locator("canvas:visible").count():
                self.page = page
                raise Unusable("canvas_without_editable_text")
            if areas.count() != 1:
                raise Unusable("no_unique_editor")
            page.get_by_text(original.strip(), exact=True).first.wait_for(timeout=2500)
            if areas.inner_text().strip() != original.strip():
                raise Unusable("wrong_document")
            areas.click()
            areas.press("Control+a")
            page.keyboard.insert_text(text)
            areas.press("End")
            dirty = page.locator('[role=tab].jp-mod-current.jp-mod-dirty').filter(has_text=path.name)
            dirty.wait_for(timeout=2000)
            page.get_by_role("menuitem", name="File", exact=True).click()
            items = page.locator('[role="menuitem"]:visible')
            choices = []
            for index, label in enumerate(items.all_inner_texts()):
                action, *keys = label.split("\t")
                if re.fullmatch(r"Save (?:\w+ )?File", action.strip()) and "Ctrl+S" in keys:
                    choices.append((index, action.strip()))
            if len(choices) != 1:
                raise Unusable("no_unique_save")
            index, action = choices[0]
            item = items.nth(index)
            if item.inner_text().split("\t")[0].strip() != action:
                raise Unusable("menu_changed")
            item.click()
            # Keep dispatching browser events while the local save request completes.
            dirty.wait_for(state="detached", timeout=4000)
            self.page = page
            return "contenteditable / " + action
        except Exception as exc:
            if not isinstance(exc, Unusable) or str(exc) != "canvas_without_editable_text":
                self.page = None
                page.context.close()
            raise

    def edit(self, suffix, original, expected, trace, preferred=None):
        options = {"JupyterLab": self.lab_edit, "IDLE": idle_edit}
        for app in sorted(options, key=lambda a: a != preferred):
            # Each attempt gets a fresh draft. A late save can never replace a
            # verified checkpoint or the file being edited by another program.
            path = self.docs / ("draft" + secrets.token_hex(6) + suffix)
            path.write_text(original, "utf8", newline="\n")
            event = dict(app=app, kind=suffix, hint=app == preferred)
            trace.append(event)
            start = time.perf_counter()
            try:
                event["control"] = options[app](path, original, expected)
                saved = path.read_text("utf-8-sig")
                if saved != expected:
                    raise Unusable("saved_content_differs")
                event["status"] = "verified"
                return saved, app
            except Unusable as exc:
                event.update(status="replan", reason=str(exc))
            except Exception as exc:
                # Driver errors can contain private temporary URLs.
                event.update(status="replan", reason=type(exc).__name__)
            finally:
                event["ms"] = round((time.perf_counter()-start)*1000, 2)
        raise Unusable("no_verified_editor")
