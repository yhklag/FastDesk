"""Resolve named controls at run time. Store only a verified semantic recipe."""
import asyncio
import json
import re
import threading
import time
from urllib.parse import urlsplit

import native
import web

TARGETS = web.ROOT / "targets.json"
SAVED = web.ROOT / "learned"


def target(key):
    data = json.loads(TARGETS.read_text(encoding="utf-8-sig")).get(key)
    if not data or set(data) not in ({"url", "buttons"}, {"app", "title", "buttons"}):
        raise ValueError("Unknown or malformed target")
    if "url" in data:
        url = urlsplit(data["url"])
        if data["url"] != "demo" and (url.scheme != "https" or not url.hostname
                or url.username is not None or url.query or url.fragment or "\\" in data["url"]):
            raise ValueError("Expected a fixed HTTPS page without credentials or query")
    if not isinstance(data["buttons"], list) or not all(isinstance(s, str) for s in data["buttons"]):
        raise ValueError("Invalid action allowlist")
    return data


def saved_path(name):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name):
        raise ValueError("Invalid workflow name")
    path = SAVED / (name + ".json")
    if path.resolve().parent != SAVED or path.is_symlink():
        raise ValueError("Invalid workflow path")
    return path


def load(name):
    path = saved_path(name)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["binding"] != target(data["target"]) or data["button"] not in data["binding"]["buttons"]:
        raise ValueError("Target changed. Review before using this recipe.")
    return data


# Match a field group to its actual button, independent of generated DOM IDs or layout.
async def inventory(page):
    return await page.evaluate("""() => {
      const visible = el => el.checkVisibility() && !el.disabled;
      const name = el => (el.getAttribute('aria-label') || el.labels?.[0]?.innerText ||
                          el.innerText || '').trim();
      const inputs = [...document.querySelectorAll('input,textarea')].filter(el =>
        visible(el) && !el.readOnly && ['text','search','textarea'].includes(el.type));
      const choices = [...document.querySelectorAll('button,[role=button]')].filter(visible);
      const groups = choices.map(b => {
        const container = b.closest('form,article,fieldset,[role=group]') || document.body;
        return {button:name(b), fields:inputs.filter(el => container.contains(el)).map(name)};
      });
      return {fields:inputs.map(name), buttons:choices.map(name), groups};
    }""")


def choose(info, labels, allowed):
    if any(info["fields"].count(k) != 1 for k in labels):
        raise RuntimeError("Missing or ambiguous field")
    groups = info.get("groups", [{"fields": info["fields"], "button": b} for b in info["buttons"]])
    options = [g["button"] for g in groups if sorted(g["fields"]) == sorted(labels)
               and g["button"] in allowed and info["buttons"].count(g["button"]) == 1]
    if len(options) != 1 or info.get("ambiguous"):
        raise RuntimeError("No unambiguous approved action for these fields")
    return options[0]


async def perform_web(page, inputs, button):
    trigger = page.get_by_role("button", name=button, exact=True)
    result = page.locator("output:visible,[role=status]:visible")
    initial = page.url

    def check():
        if page.url != initial or len(page.context.pages) != 1:
            raise RuntimeError("Page has changed")

    if await trigger.count() != 1 or not await trigger.is_enabled() or await result.count():
        raise RuntimeError("Ambiguous button or pre-existing result")
    controls = {}
    for name in inputs:
        box = page.get_by_label(name, exact=True)
        if (await box.count() != 1 or not await box.is_visible() or not await box.is_editable()
                or not await box.evaluate("e => ['text','search','textarea'].includes(e.type)")):
            raise RuntimeError("Field unavailable")
        controls[name] = box
    for name, box in controls.items():
        check()
        await box.fill(inputs[name])
    for name, box in controls.items():
        if await box.input_value() != inputs[name]:
            raise RuntimeError("Input verification failed")
    check()
    choose(await inventory(page), inputs, [button])
    if await result.count():
        raise RuntimeError("Result appeared before click")
    await trigger.click()
    await result.wait_for(state="visible")
    check()
    return (await result.inner_text()).strip()


def checked_hint(button, info, allowed):
    groups = info.get("groups", [{"button": b, "fields": info["fields"]} for b in info["buttons"]])
    matches = [g["fields"] for g in groups if g["button"] == button]
    if len(matches) != 1 or not matches[0] or not all(matches[0]):
        raise RuntimeError("Suggestion did not match one form")
    labels = matches[0]
    if len(set(labels)) != len(labels) or choose(info, labels, allowed) != button:
        raise RuntimeError("Suggestion did not match available controls")
    return {"fields": labels, "button": button}


def local_hint(goal, info, allowed):
    # A literal name, or a split verb/object such as 生成…预览, must identify one form.
    if not goal.strip() or len(goal) > 300:
        raise ValueError("Expected a short goal")
    hits = [b for b in info["buttons"] if b and (b in goal or
            len(b) >= 4 and goal.startswith(b[:2]) and goal.endswith(b[2:]))]
    if len(hits) == 1 and hits[0] in allowed and not re.search("不要|取消|勿|禁止|别|不想|无需", goal):
        return {**checked_hint(hits[0], info, allowed), "source": "controls"}


def advice(runner, png, goal, info, allowed):
    from planner import suggest
    button, stats = suggest(runner, png, goal)
    return {**stats, **checked_hint(button, info, allowed), "source": "vision"}


async def task(runner, key, inputs=None, expected=None, *, vision=False, goal=None, force_model=False,
               save=None, replay=None):
    async with runner.lock:
        start = time.perf_counter()
        spec = target(key)
        if save is not None:
            path = saved_path(save)
            if path.exists() or (web.RECIPES / path.name).exists():
                raise ValueError("Workflow name already exists")
            if not expected or not expected.strip():
                raise ValueError("Learning needs an exact non-empty expected result")
        if inputs is not None:
            if not 1 <= len(inputs) <= 10 or any(not k.strip() or not v.strip() or len(v) > 500
                    or any(ord(c) < 32 for c in v) for k, v in inputs.items()):
                raise ValueError("Expected 1 to 10 named text fields")
            if replay and (replay["binding"] != spec or sorted(inputs) != replay["inputs"]):
                raise ValueError("Target or input names changed")
        async with asyncio.timeout(43):
            if "url" in spec:
                browser, url = await runner.prepare(spec["url"])
                await browser.invoke([["open", url]])
                page = browser.page
                if page.url != url:
                    raise RuntimeError("Unexpected page redirect")
                info = await inventory(page)
            else:
                window = native.Window(spec)
                info = window.inspect()
            if inputs is None:
                hint = local_hint(goal, info, spec["buttons"]) if goal and not force_model else None
                if vision or (goal and not hint):
                    if "url" in spec:
                        if await page.locator("input[type=password]:visible").count():
                            raise RuntimeError("Sensitive input visible")
                        png = await page.screenshot()
                    else:
                        png = window.capture()
                if vision:
                    from vision import recognize
                    info["vision"] = await asyncio.to_thread(recognize, png)
                if goal:
                    info["suggestion"] = hint or await asyncio.to_thread(
                        advice, runner, png, goal, info, spec["buttons"])
                return {**info, "approved_buttons": spec["buttons"]}
            button = choose(info, inputs, spec["buttons"])
            if replay and button != replay["button"]:
                raise RuntimeError("Action changed")
            if "url" in spec:
                value = await perform_web(page, inputs, button)
            else:
                stop = threading.Event()
                try:
                    value = await asyncio.to_thread(window.perform, inputs, button, stop)
                finally:
                    stop.set()
        if not value or len(value) > 8000 or (expected is not None and value != expected):
            raise RuntimeError("Result verification failed. Check state before retrying.")
        if save is not None:
            data = {"target": key, "binding": spec, "inputs": sorted(inputs), "button": button}
            SAVED.mkdir(exist_ok=True)
            with path.open("x", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        return {"status": "verified" if expected is not None else "read", "reads": [value],
                "saved": save, "button": button, "elapsed_ms": round((time.perf_counter()-start)*1000, 2)}
