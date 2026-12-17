"""Validate recipes before execution. Only fill values come from the caller."""
import json
import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
RECIPES = ROOT / "workflows"
BROWSER = Path(os.environ["APPDATA"]) / "npm/node_modules/agent-browser/bin/agent-browser-win32-x64.exe"


def recipe(name):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name):
        raise ValueError("Invalid workflow name")
    path = (RECIPES / (name + ".json")).resolve()
    if path.parent != RECIPES or not path.is_file():
        raise ValueError("Unknown workflow")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if set(data) != {"url", "description", "steps"} or not isinstance(data["description"], str):
        raise ValueError("Invalid workflow fields")
    if not isinstance(data["url"], str):
        raise ValueError("Invalid URL")
    url = urlsplit(data["url"])
    if data["url"] != "demo" and (url.scheme != "https" or not url.hostname
            or url.username is not None or not re.fullmatch(r"[a-zA-Z0-9.-]+", url.hostname)
            or "\\" in data["url"]):
        raise ValueError("Use a fixed HTTPS URL without user credentials")
    steps = data["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 24:
        raise ValueError("Expected 1 to 24 steps")
    sizes = {"click": 2, "fill": 3, "wait": 2, "text": 2, "value": 2}
    for step in steps:
        if (not isinstance(step, list) or not step
                or not all(isinstance(x, str) and x.strip() and len(x) <= 300 for x in step)
                or len(step) != sizes.get(step[0]) or step[1].startswith("-")
                or step[1].isdigit()):
            raise ValueError("Invalid operation or selector")
    if steps[-1][0] not in ("text", "value"):
        raise ValueError("A workflow must end with a readback")
    return data


def fields(data):
    return sorted({step[2] for step in data["steps"] if step[0] == "fill"})


def commands(data, values, url):
    if not isinstance(values, dict) or sorted(values) != fields(data):
        raise ValueError(f"Expected fields: {fields(data)}")
    if not all(isinstance(v, str) and len(v) <= 500 and not v.startswith("-")
               and not any(ord(c) < 32 for c in v) for v in values.values()):
        raise ValueError("Expected short single-line text, without leading '-'")
    result = [["open", url]]
    for op, selector, *args in data["steps"]:
        if op == "fill":
            result.append([op, selector, values[args[0]]])
        elif op in ("text", "value"):
            result.append(["get", op, selector])
        else:
            result.append([op, selector])
    return result


def checked_reads(batch, results):
    if not isinstance(results, list):
        raise RuntimeError("Browser returned no step results")
    reads = []
    for i, cmd in enumerate(batch):
        if i >= len(results) or results[i].get("command") != cmd:
            raise RuntimeError(f"Missing or mismatched step {i+1}")
        item = results[i]
        if item.get("success") is not True:
            raise RuntimeError(f"Step {i+1} ({cmd[0]}) failed. Check page state before retrying.")
        if cmd[0] == "get":
            value = item["result"][cmd[1]]
            if not isinstance(value, str) or len(value) > 8000:
                raise RuntimeError("Invalid or excessive readback")
            reads.append(value)
    if len(results) != len(batch):
        raise RuntimeError("Unexpected extra result")
    return reads


class ReferenceBrowser:
    """agent-browser comparison runner for the benchmark."""
    def __init__(self, host):
        self.host = host
        self.session = "fd" + uuid.uuid4().hex[:14]
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_BROWSER_")}
        self.env.update(AGENT_BROWSER_DEFAULT_TIMEOUT="3000", AGENT_BROWSER_IDLE_TIMEOUT_MS="90000")

    def invoke(self, batch=None):
        args = [BROWSER, "--config", ROOT / "browser.json", "--session", self.session,
                "--allowed-domains", self.host, "--json"]
        if batch is None:
            args.append("close")
        else:
            args.extend(["batch", "--bail"])
        # On Windows the daemon can inherit output pipes and hold communicate() open.
        with tempfile.TemporaryFile() as out:
            payload = json.dumps(batch, ensure_ascii=False).encode() if batch else b""
            proc = subprocess.run(args, input=payload, env=self.env, stdout=out,
                                  stderr=subprocess.DEVNULL, timeout=18,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
            out.seek(0)
            raw = out.read(2_000_001)
        if not raw or len(raw) > 2_000_000:
            raise RuntimeError("Missing or oversized browser response")
        result = json.loads(raw)
        if batch is None:
            if proc.returncode or not result.get("success"):
                raise RuntimeError("Browser did not confirm shutdown")
            return
        reads = checked_reads(batch, result)
        if proc.returncode:
            raise RuntimeError("Browser returned an error")
        return reads

    def close(self):
        self.invoke()


class Browser:
    def __init__(self, origin):
        self.origin = origin
        self.driver = self.browser = self.page = None

    async def start(self):
        from playwright.async_api import async_playwright

        self.driver = await async_playwright().start()
        self.browser = await self.driver.chromium.launch()
        context = await self.browser.new_context(accept_downloads=False, service_workers="block")
        context.set_default_timeout(3000)

        async def same_origin(route):
            if urlsplit(route.request.url)[:2] == self.origin:
                await route.continue_()
            else:
                await route.abort()

        await context.route("**/*", same_origin)
        await context.route_web_socket("**/*", lambda ws: ws.close())
        self.page = await context.new_page()

    async def invoke(self, batch):
        if not self.page:
            await self.start()
        reads = []
        for i, (op, *args) in enumerate(batch, 1):
            try:
                if op == "open":
                    response = await self.page.goto(args[0], wait_until="domcontentloaded")
                    if response is None or not response.ok:
                        raise RuntimeError("Navigation failed")
                if urlsplit(self.page.url)[:2] != self.origin or len(self.page.context.pages) != 1:
                    raise RuntimeError("Page target changed")
                if op == "open":
                    continue
                if op == "get":
                    field, selector = args
                    target = self.page.locator(selector)
                    value = await (target.inner_text() if field == "text" else target.input_value())
                    if len(value) > 8000:
                        raise RuntimeError("Excessive readback")
                    reads.append(value)
                elif op == "fill":
                    await self.page.locator(args[0]).fill(args[1])
                elif op == "click":
                    await self.page.locator(args[0]).click()
                elif op == "wait":
                    await self.page.locator(args[0]).wait_for(state="visible")
                else:
                    raise ValueError("Unknown operation")
            except Exception as exc:
                raise RuntimeError(f"Step {i} ({op}): {type(exc).__name__}. Check state before retry.") from None
        return reads

    async def close(self):
        try:
            if self.browser:
                await self.browser.close()
        finally:
            if self.driver:
                await self.driver.stop()
