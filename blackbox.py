"""Black-box search over observed byte transformations. No labels, paths or executable names."""
import asyncio
import bz2
import hashlib
import heapq
import json
import lzma
import re
import time
import zlib
from collections import Counter
from dataclasses import dataclass

PROBES = (b"  m9K \nbQ7\n\nbQ7\n  m9K \nZZ3\n  a5m\n",
          b"X017\nA008\nK019\nK019\nZ099\nA008\nN003\n")
CODECS = {"gzip": ".gz", "bzip2": ".bz2", "xz": ".xz"}
PROMPT = """只提取最终文件必须满足的属性，不能提供操作或猜测软件。输出JSON {"case":"upper或lower","order":"asc或desc或first","unique":true,"compression":"gzip或bzip2或xz"}。保留重复时unique=false，按首次出现顺序时order=first。"""


def contract(goal, result):
    if not isinstance(result, dict) or set(result) != {"case", "order", "unique", "compression"}:
        raise ValueError("Incomplete objective")
    # Independently check every supported requirement. No model-produced code or tool names.
    options = (("case", {"统一大写": "upper", "统一小写": "lower"}),
               ("order", {"字典升序": "asc", "字典降序": "desc", "首次出现顺序": "first"}),
               ("unique", {"不重复": True, "保留重复": False}),
               ("compression", {k.upper(): k for k in CODECS}))
    for field, choices in options:
        matches = [v for label, v in choices.items() if label in goal]
        if matches != [result[field]] or type(result[field]) is not type(matches[0]):
            raise ValueError("Ambiguous or inconsistent objective")
    if not all(k in goal for k in ("去掉空行", "行首尾无空白", "TXT", "JSON 字符串数组", "压缩包的 SHA256")):
        raise ValueError("Missing requirements")
    return {result["case"], result["order"], "unique" if result["unique"] else "retain",
            "trim", "nonblank", "json", result["compression"], "sha256"}


def unpack(raw):
    if raw.startswith(b"\x1f\x8b"):
        decoder, kind = zlib.decompressobj(31), "gzip"
    elif raw.startswith(b"BZh"):
        decoder, kind = bz2.BZ2Decompressor(), "bzip2"
    elif raw.startswith(b"\xfd7zXZ\0"):
        decoder, kind = lzma.LZMADecompressor(memlimit=64 << 20), "xz"
    else:
        return None, None
    data = decoder.decompress(raw, 65537)
    if len(data) > 65536 or not decoder.eof or decoder.unused_data:
        raise ValueError("Unverified archive")
    return kind, data


@dataclass
class State:
    raw: bytes
    facts: set
    rows: tuple
    files: dict
    path: tuple = ()


def facts(lines, reference):
    # These predicates never produce the artifact. They reject dropped IDs,
    # fabricated rows, extra copies and numeric coercion of leading zeroes.
    ids = [s.strip().casefold() for s in lines if s.strip()]
    bag, original = Counter(ids), Counter(reference)
    if bag.keys() != original.keys() or not bag <= original:
        raise ValueError("Changed identifiers")
    flags = set()
    if all(lines):
        flags.add("nonblank")
    if all(s == s.strip() for s in lines):
        flags.add("trim")
    if all(not s or s.isupper() or s.strip().isdigit() for s in lines):
        flags.add("upper")
    if all(not s or s.islower() or s.strip().isdigit() for s in lines):
        flags.add("lower")
    if all(a <= b for a, b in zip(ids, ids[1:])):
        flags.add("asc")
    if all(a >= b for a, b in zip(ids, ids[1:])):
        flags.add("desc")
    if len(ids) == len(bag):
        flags.add("unique")
    if bag == original:
        flags.add("retain")
    if list(bag) == list(original):
        flags.add("first")
    return flags


def analyze(data, previous, reference, key):
    if not data or len(data) > 65536 or data == previous.raw:
        return None
    history = previous.path + (key,)
    files = dict(previous.files)
    if re.fullmatch(rb"[a-fA-F0-9]{64}(?:[ \t]+\*?-)?\s*", data):
        if data[:64].decode().lower() != hashlib.sha256(previous.raw).hexdigest():
            return None
        files["sha256"] = data
        return State(data, previous.facts | {"sha256"}, previous.rows, files, history)
    kind, contents = unpack(data)
    if kind:
        if contents != previous.raw:
            return None
        files[kind] = data
        return State(data, previous.facts | {kind}, previous.rows, files, history)
    text = data.decode("utf8")
    if text.lstrip().startswith("["):
        rows = json.loads(text)
        if not isinstance(rows, list) or not all(isinstance(v, str) for v in rows):
            return None
        if tuple(rows) != previous.rows:
            return None
        return State(data, previous.facts | {"json"}, previous.rows, dict(files, json=data), history)
    rows = tuple(text.splitlines())
    return State(data, facts(rows, reference), rows, {"txt": data}, history)


def initial(data):
    rows = tuple(data.decode("utf8").splitlines())
    if (not 1 <= len(rows) <= 500 or len(data) > 32768
            or not all(re.fullmatch("[ A-Za-z0-9-]{0,64}", line) for line in rows)):
        raise ValueError("Expected short synthetic ID lines")
    reference = [s.strip().casefold() for s in rows if s.strip()]
    if not reference:
        raise ValueError("Empty data")
    return State(data, facts(rows, reference), rows, {"txt": data}), reference


async def attempt(port, key, state, reference):
    try:
        raw = await asyncio.wait_for(port(state.raw), timeout=40)
        return analyze(raw, state, reference, key)
    except Exception:
        # An unusable candidate is never a reason to accept its output.
        return None


async def discover(ports, memory, report):
    async def probe(key, port):
        gains = set()
        for data in PROBES:
            # Distinct tags prevent a previous control's unchanged result panel
            # from looking like evidence for a new action.
            tag = str(int(hashlib.sha256(key.encode()).hexdigest()[:10], 16)).encode()
            data = re.sub(rb"\w+", lambda m: m[0]+tag, data)
            before, ids = initial(data)
            after = await attempt(port, key, before, ids)
            if after is not None:
                gains.update(after.facts - before.facts)
        return key, gains

    prior = memory.get("effects", {})
    unseen = [(key, fn) for key, fn in ports.items() if key not in prior]
    learned = dict(await asyncio.gather(*(probe(key, fn) for key, fn in unseen)))
    report["probes"] = len(unseen)*len(PROBES)
    report["reused"] = len(ports)-len(unseen)
    return {key: learned.get(key, set(prior.get(key, ()))) for key in ports}


def experience(report):
    """Store only verified state/action associations. Never store raw inputs or outputs."""
    if report.get("status") != "passed":
        return {}
    path = report["solution"]
    decisions = {}
    for step in report["attempts"]:
        parent = step["parent"]
        if path[:len(parent)+1] == parent + [step["port"]] and step.get("gained"):
            decisions[step["need"]] = [step["port"], step["gained"]]
    return {"effects": report["observations"], "decisions": decisions}


async def solve(ports, memory, data, goal, report, budget=60, *, reserve=None):
    """Choose edges by measured gains. Only real outputs can enter the frontier."""
    start, ids = initial(data)
    effects = await discover(ports, memory, report)
    missing = goal.difference(start.facts, *effects.values())
    if missing and reserve:
        # A missing effect is evidence for exploring new programs. The callback
        # receives no records, goal, or hint about which action to try.
        more = await reserve()
        unseen = {k: fn for k, fn in more.items() if k not in ports}
        scan = {}
        effects.update(await discover(unseen, memory, scan))
        ports = {**ports, **unseen}
        report["reserve"] = dict(missing=sorted(missing), added=len(unseen),
                                 remaining=sorted(goal.difference(start.facts, *effects.values())))
        report["probes"] += scan["probes"]
        report["reused"] += scan["reused"]
    report["observations"] = {k: sorted(v) for k, v in effects.items()}
    trace = report["attempts"] = []
    archive = next(iter(goal & CODECS.keys()))
    frontier, visited = [], {data}
    sequence = 0

    def expand(node):
        nonlocal sequence
        need = goal - node.facts
        signature = ",".join(sorted(need))
        prior, desired = memory.get("decisions", {}).get(signature, [None, []])
        for key, observed in effects.items():
            gain = need & observed
            if not gain:
                continue
            sequence += 1
            # Prefer an observed transition, then a different port with the same
            # measured effect. Every candidate still has to work on today's input.
            preference = 0 if key == prior else 1 if gain.intersection(desired) else 2
            priority = (len(goal - (node.facts | gain)), preference, len(node.path), sequence)
            heapq.heappush(frontier, (priority, key, node, signature))

    expand(start)
    while frontier and len(trace) < budget:
        priority, key, node, signature = heapq.heappop(frontier)
        then = time.perf_counter()
        child = await attempt(ports[key], key, node, ids)
        step = dict(port=key, parent=list(node.path), need=signature,
                    basis=("experience", "transfer", "explore")[priority[1]],
                    ms=round(1000*(time.perf_counter()-then), 2))
        trace.append(step)
        if child is None or child.raw in visited:
            step["decision"] = "reject"
            continue
        visited.add(child.raw)
        step.update(gained=sorted(child.facts-node.facts), lost=sorted(node.facts-child.facts))
        if ("retain" in goal and "retain" not in child.facts) or (
                "first" in goal and "first" not in child.facts):
            step["decision"] = "wrong_records_or_order"
            continue
        # Reject inconsistent deliverables after observing what the unknown
        # action produced. Neither button labels nor an operation order are inputs.
        missing = goal - child.facts
        if (("json" in child.files and missing - {archive, "sha256"})
                or (archive in child.files and child.files.get("json") != unpack(child.files[archive])[1])
                or ("sha256" in child.files and child.files.get(archive) != node.raw)):
            step["decision"] = "inconsistent_artifact"
            continue
        if goal <= child.facts and {"txt", "json", archive, "sha256"} <= child.files.keys():
            step["decision"] = "verified"
            report["solution"] = list(child.path)
            return child.files
        step["decision"] = "explore"
        expand(child)
    raise ValueError("No verified solution within the action budget")
