"""Uniform I/O for trusted stdin filters and offline browser controls. No app profiles."""
import asyncio
import hashlib
import os
import re
import subprocess
from contextlib import AsyncExitStack
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

# Restrict clicks to a small vocabulary of local text edits. This gate grants
# permission to probe, never an interpretation of what the click actually does.
LOCAL = re.compile(r"(?i)(?:sort|upper|lower|title|sentence|reverse|trim|remove|convert|capitalize|"
                   r"add|invert|case|unique|deduplicate|clean|strip|normalize|format|process|encode)"
                   r"[a-z0-9 →←↑↓_-]{0,34}")
DENY = re.compile(r"(?i)account|subscription|online|cloud|file|save|upload|share|clipboard|delete|cookie|history")
LIMIT = 65536


def token(*parts):
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


class Lab:
    def __init__(self, folder):
        self.folder = folder
        self.stack = AsyncExitStack()
        self.labels = {}
        self.ports = {}
        self.locks = {}
        self.failures = []

    def add(self, owner, label, fn):
        key = token(owner, label)
        if key in self.ports:
            raise ValueError("Ambiguous interface")
        lock = self.locks.setdefault(owner, asyncio.Lock())

        async def run(data):
            if not 0 < len(data) <= LIMIT:
                raise ValueError("Bad sample size")
            async with lock:
                return await asyncio.wait_for(fn(data), timeout=5)
        self.ports[key] = run
        self.labels[key] = (owner, label)

    def filter(self, exe):
        # Only fixed, trusted, argument-free executables from the test inventory.
        if not exe.is_absolute() or not exe.is_file() or exe.suffix.lower() != ".exe":
            raise ValueError("Missing trusted local filter: " + exe.name)
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC") if k in os.environ}
        env.update(TEMP=str(self.folder), TMP=str(self.folder), HOME=str(self.folder),
                   PATH=str(exe.parent)+os.pathsep+os.environ["SYSTEMROOT"]+r"\System32", LC_ALL="C")

        async def send(data):
            result = await asyncio.to_thread(
                subprocess.run, [str(exe)], input=data, cwd=self.folder, env=env, timeout=3,
                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            return result.stdout if not result.returncode and len(result.stdout) <= LIMIT else b""

        self.add(exe.name, hashlib.sha256(exe.read_bytes()).hexdigest(), send)

    async def load(self, urls, paths):
        for exe in paths:
            self.filter(exe)
        pw = await self.stack.enter_async_context(async_playwright())
        browser = await pw.chromium.launch(headless=True, chromium_sandbox=True)
        self.stack.push_async_callback(browser.close)
        await asyncio.gather(*(self.open_page(browser, url) for url in urls))

    async def open_page(self, browser, url):
        origin = urlsplit(url)
        if origin.scheme != "https" or origin.username or origin.query or origin.fragment:
            raise ValueError("Expected a public HTTPS application")
        ctx = await browser.new_context(service_workers="block", accept_downloads=False,
                                        viewport={"width": 1600, "height": 1200})
        frozen = False

        async def gate(route):
            request = route.request
            target = urlsplit(request.url)
            if (not frozen and request.method == "GET" and target.scheme == "https"
                    and target.netloc == origin.netloc and request.resource_type in
                    ("document", "script", "stylesheet")):
                await route.continue_()
            else:
                await route.abort()

        await ctx.route("**/*", gate)
        await ctx.route_web_socket("**/*", lambda ws: ws.close())
        page = await ctx.new_page()
        page.set_default_timeout(1800)
        try:
            response = await page.goto(url, wait_until="load", timeout=20000)
            frozen = True
            await ctx.set_offline(True)
            if not response or not response.ok or urlsplit(page.url).netloc != origin.netloc:
                raise ValueError("Unavailable")
            await self.scan(page, url)
        except Exception as exc:
            self.failures.append([origin.netloc, type(exc).__name__])
            await ctx.close()

    async def scan(self, page, url):
        inputs = page.locator("textarea:visible:not([readonly]):not([disabled])")
        if await inputs.count() != 1:
            raise ValueError("Expected one editable text area")
        buttons = page.locator("button:visible:enabled")
        names = [s.strip() for s in await buttons.all_inner_texts()]
        safe = [s for s in names if LOCAL.fullmatch(s) and not DENY.search(s) and names.count(s) == 1]
        outputs = page.locator("textarea[readonly]:visible")
        if await outputs.count() == 1:
            safe.append("")
        if not 1 <= len(safe) <= 20:
            raise ValueError("No bounded text actions")
        for label in safe:
            async def send(data, label=label):
                if b"\0" in data:
                    return b""
                text = data.decode("utf8")
                if urlsplit(page.url).netloc != urlsplit(url).netloc or await inputs.count() != 1:
                    raise ValueError("Interface changed")
                await inputs.fill(text)
                if await inputs.input_value() != text:
                    return b""
                if label:
                    now = [s.strip() for s in await buttons.all_inner_texts()]
                    if now.count(label) != 1:
                        raise ValueError("Control changed")
                    button = buttons.nth(now.index(label))
                    if (await button.inner_text()).strip() != label:
                        raise ValueError("Control changed")
                    await button.click(timeout=1100)
                field = outputs if await outputs.count() == 1 else inputs
                # Some tools debounce. Never accept a previous record merely because
                # a button returned. The engine also checks the entire input bag.
                await asyncio.sleep(.08 if label else .36)
                value = await field.input_value()
                await asyncio.sleep(.04)
                return value.encode() if value == await field.input_value() and len(value) <= LIMIT else b""

            self.add(url, label or "(automatic)", send)
