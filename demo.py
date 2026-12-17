"""Local fixtures. No access to files outside the single sample page."""
import os
import subprocess
import tempfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"
APP = "FastDeskSample.exe"
TITLES = ["FastDesk Demo A", "FastDesk Demo B"]
CASES = [
    ("stock", {"sku": "SKU-073"}, "SKU-073 · 库存 43 件"),
    ("draft", {"warehouse": "杭州仓", "qty": "12"}, "杭州仓 · 12 件 · 未提交"),
]


@contextmanager
def webpage():
    page = (FIXTURES / "index.html").read_bytes()

    class Demo(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Demo) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            worker.join()


@contextmanager
def windows(*args):
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = {"reports": "Reports.cs", "unseen": "Unseen.cs"}.get(args[0] if args else "", "Windows.cs")
    with tempfile.TemporaryDirectory(prefix="fd-test-") as temp:
        exe = Path(temp) / APP
        subprocess.run([compiler, "/nologo", "/codepage:65001", "/target:winexe", f"/out:{exe}",
                        FIXTURES / source], check=True, timeout=15)
        with subprocess.Popen([exe, *args]) as proc:
            try:
                yield proc
            finally:
                if proc.poll() is None:
                    proc.terminate()


async def lookup_ready(proc, title="FastDesk Lookup"):
    import asyncio
    import native
    import win32gui
    for _ in range(50):
        try:
            window = native.Window({"app": APP, "title": title})
            info = window.inspect()
            if window.identity[1] == proc.pid and info["buttons"] and (
                    title != "FastDesk Lookup" or len(info["fields"]) == 2):
                return window
        except (RuntimeError, win32gui.error):
            pass
        await asyncio.sleep(0.05)
    raise RuntimeError("Lookup test window did not start")


if __name__ == "__main__":
    import sys
    import time
    with windows() if "windows" in sys.argv else webpage() as fixture:
        print(fixture.pid if hasattr(fixture, "pid") else fixture, flush=True)
        time.sleep(170 if "windows" in sys.argv else 300)
