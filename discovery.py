"""Discover portable GUI software from a pinned public manifest snapshot.
Never execute package-manager scripts or pass model text to an executable.
"""

from contextlib import ExitStack
from types import SimpleNamespace
import os
import hashlib
import io
import shutil
import json
import re
import urllib.request
import zipfile
from pathlib import Path, PureWindowsPath

import planner

REVISION = "1b0e9501732e1fb92f364fa2218a6d6d1bdd41e9"
CONTENTS = "8bf3c702497a7167893ef5a406656b861b4ad50ce57ae16c6bd726a99f72dbd2"
LAST_TRIAL = {"lazpaint", "photodemon", "notepad3", "notepad2-mod"}
SEEN = {
    "notepadplusplus",
    "notepad4",
    "notepad",
    "7zip",
    "wps-office",
    "vscode",
    "googlechrome",
    "git",
    "gitk",
    "linguist",
    "qt",
    "jupyterlab",
    "idle",
    "sqlite",
    "pandoc",
    "python",
}
PICK = """你是独立桌面任务规划器。仅用给定候选，根据用户的最终目标决定用哪些互不相同的真实原生软件处理每份输入。候选来自公开目录，文字仅供参考。局限是Windows原生菜单、UI Automation、客户区鼠标拖动和标准文本编辑控件，不用浏览器、插件、脚本或命令行。优先Windows传统控件、能直接打开素材格式、支持离线编辑保存、无欢迎向导。为每份素材独立按适用性排序，输出JSON {"choices":{"输入文件名":["包标识","备选标识"]}}，每份最多5项。不得编造。"""


def download(url, limit):
    with urllib.request.urlopen(url, timeout=25) as res:
        if not res.url.startswith("https://"):
            raise ValueError("Non-HTTPS source")
        if int(res.headers.get("Content-Length", "0")) > limit:
            raise ValueError("Oversized")
        data = res.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Oversized")
        return data


def catalog(root):
    src = root / "index.zip"
    if not src.exists():
        src.write_bytes(
            download(f"https://codeload.github.com/ScoopInstaller/Extras/zip/{REVISION}", 10 << 20)
        )
    digest = hashlib.sha256()
    entries = {}
    with zipfile.ZipFile(src) as z:
        if z.comment.decode() != REVISION or sum(f.file_size for f in z.infolist()) > 48 << 20:
            raise ValueError("Unverified index")
        for name in sorted(z.namelist()):
            if "/bucket/" not in name or not name.endswith(".json"):
                continue
            data = z.read(name)
            digest.update(Path(name).name.encode() + b"\0" + hashlib.sha256(data).digest())
            entries[Path(name).stem] = data
    if digest.hexdigest() != CONTENTS:
        raise ValueError("Changed index")
    return entries


def candidates(entries, excluded, *, media=False, documents=False, portable=False, assets=False):
    found = {}
    for name, data in entries.items():
        if name in SEEN or name in excluded:
            continue
        try:
            item = json.loads(data)
        except ValueError:
            continue
        meta = {**item, **item.get("architecture", {}).get("64bit", {})}
        url = meta.get("url", "")
        desc = meta.get("description", "")
        if assets and isinstance(url, list) and url and isinstance(meta.get("hash"), list) and meta["hash"]:
            desc = re.sub(r"(?i)\(with plugins\)", "", desc)
            url = url[0]
            meta = dict(meta, hash=meta["hash"][0])
        rights = meta.get("license", "")
        if isinstance(rights, dict):
            rights = rights.get("identifier", "")
        if not isinstance(url, str):
            continue
        github = re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/releases/download/[^?#]+\.zip", url, re.I)
        mirror = documents and re.fullmatch(
            r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/[\w./+-]+\.zip", url, re.I
        )
        portable_zip = portable and re.fullmatch(
            r"https://[a-z0-9.-]+\.[a-z]{2,}/[\w./+-]+\.zip(?:\?[\w.=&-]+)?", url, re.I
        )
        if not (github or mirror or portable_zip):
            continue
        if not re.fullmatch("[a-f0-9]{64}", str(meta.get("hash"))) or not meta.get("shortcuts"):
            continue
        if assets and "Freeware" in rights.split("|"):
            rights = "Freeware"
        if not re.match(
            "BSD|GPL|LGPL|MIT|MPL|Apache|Zlib|AGPL"
            + ("|HPND" if documents else "")
            + ("|Freeware$|ZLIB" if portable else ""),
            rights,
            re.I,
        ):
            continue
        kinds = "editors?|drawing|paint|sketch|painting|notepad|graphics"
        if media:
            kinds += "|photos?|images?|pdf|viewers?|sprite|illustration|audio|diagrams?"
        if documents:
            kinds += "|documents?|readers?|subtitle|spreadsheets?|csv|viewers?|journals?|charts?|data|tables?|PDF|office|books?|notes?|organizers?|converters?"
        if portable:
            kinds += "|log|logs|tail|logfile|notepad|spreadsheet|notebook|e-book|office|journal"
        if assets:
            kinds += "|graphic|audio|archiver|sound|music|sprites?|converter|wav|effects|maps"
        if not re.search(r"\b(" + kinds + r")\b", desc, re.I):
            continue
        if re.search(
            "script|remote|password|security|network|game|registry|encrypt|plugin|system|executable|"
            "backup|launcher|compiler|debug|process|disassembl|drive|screenshot|capture|download|peer.to.peer|"
            "firmware|terminal|server|database|monitor|keyboard|hotkey|browser|recorder|macro",
            re.sub(r"\bprocessing\b", "", desc, flags=re.I) if assets else desc,
            re.I,
        ):
            continue
        exe = PureWindowsPath(meta["shortcuts"][0][0]).name
        if not re.fullmatch(r"[\w .+-]+\.exe", exe, re.I):
            continue
        found[name] = dict(url=url, version=meta["version"], digest=meta["hash"], exe=exe, desc=desc)
        if assets:
            found[name]["assets"] = True
        if documents:
            found[name]["limit"] = (192 if portable else 128) << 20
    return found


def decide(prompt, data, fallbacks):
    """Recover an incomplete or missing decision. Never retry a desktop action here."""
    try:
        return planner.cloud_intent("deepseek", prompt, json.dumps(data, ensure_ascii=False))
    except (RuntimeError, TimeoutError) as exc:
        interrupted = (str(exc) == "deepseek request failed or returned invalid JSON" or isinstance(exc, TimeoutError))
        failed_plan = (interrupted and isinstance(data, dict) and isinstance(data.get("inputs"), dict)
                       and '"work"' in prompt)
        failed_check = (interrupted and isinstance(data, dict) and isinstance(data.get("goal"), str)
                        and isinstance(data.get("tables"), dict) and isinstance(data.get("originals"), dict))
        if str(exc) == "deepseek incomplete response" or failed_plan or failed_check:
            # Retry only inference, with no partial JSON carried over to the executor.
            fallbacks.append("compact")
            concise = (
                prompt + "上次响应未完整返回。仅输出要求的紧凑JSON，解释字段不超过12字，完整保留数据和动作。"
            )
            try:
                return planner.cloud_intent("deepseek", concise, json.dumps(data, ensure_ascii=False))
            except (RuntimeError, TimeoutError) as retry:
                if not (failed_plan or failed_check) or str(retry) != str(exc):
                    raise
                # A complete structured input has a separate constraint evaluator. Let its
                # caller decide if that result is sufficient instead of starting a cold model.
                if failed_plan and data["inputs"] and all(isinstance(v, dict) and ("source_rows" in v or "dimensions" in v)
                                          for v in data["inputs"].values()):
                    raise
        if not re.fullmatch(r"deepseek (request failed or returned invalid JSON|HTTP 5\d\d)", str(exc)):
            raise
    fallbacks.append("discovery" if prompt == PICK else "action")
    if prompt != PICK:
        prompt += "只给出下一个最有把握的单个动作。"
    with ExitStack() as stack:
        return planner.structured(SimpleNamespace(stack=stack, model=None), prompt, data)


def discover(root, goal, inputs, exclude=(), cached=None, fallbacks=None, *, media=False):
    entries = catalog(root)
    pool = candidates(entries, set(exclude) | (LAST_TRIAL if media else set()), media=media)
    brief = {k: v["desc"][:140] for k, v in pool.items()}
    key = hashlib.sha256(json.dumps([goal, sorted(inputs), brief], sort_keys=True).encode()).hexdigest()
    reuse = cached and cached["key"] == key
    editable = None
    if reuse:
        choices = cached["choices"]
        editable = cached.get("editable")
    else:
        query = dict(goal=goal, inputs=sorted(inputs), available=brief)
        if media:
            query["format"] = (
                "在 choices 旁边额外给出 editable 字段，字符串，唯一允许修改的输入文件名。参考资料不能修改。"
            )
        decision = decide(PICK, query, fallbacks if fallbacks is not None else [])
        raw = decision["choices"]
        if media:
            editable = decision.get("editable")
            if editable not in inputs:
                raise ValueError("No identified output")
        choices = {}
        for file in inputs:
            names = raw.get(file, [])
            if not isinstance(names, list):
                raise ValueError("Bad ranking")
            choices[file] = list(dict.fromkeys(v for v in names if isinstance(v, str) and v in pool))[:5]
            if not choices[file]:
                raise ValueError("No candidate selected for " + file)
    return pool, dict(
        key=key, index=len(entries), candidates=brief, choices=choices, reuse=bool(reuse), editable=editable
    )


def download_parts(url, limit):
    """Bound concurrent reads on slow mirrors. materialize verifies the assembled digest before use."""
    from concurrent.futures import ThreadPoolExecutor

    step = 1 << 20

    def part(endpoint, offset, stop, total=None):
        req = urllib.request.Request(
            endpoint, headers={"Range": f"bytes={offset}-{stop}", "User-Agent": "FastDesk"}
        )
        with urllib.request.urlopen(req, timeout=25) as res:
            if not res.url.startswith("https://"):
                raise ValueError("Non-HTTPS source")
            if res.status == 200 and offset == 0 and total is None:
                if int(res.headers.get("Content-Length", 0)) > limit:
                    raise ValueError("Oversized")
                data = res.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("Oversized")
                return data, res.url, len(data)
            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", res.headers.get("Content-Range", ""))
            if res.status != 206 or not match:
                raise ValueError("Missing range")
            left, right, length = map(int, match.groups())
            if (
                length > limit
                or (total is not None and length != total)
                or left != offset
                or right != min(length - 1, stop)
            ):
                raise ValueError("Mismatched range")
            data = res.read(right - left + 2)
            if len(data) != right - left + 1:
                raise ValueError("Short range")
            return data, res.url, length

    first, endpoint, length = part(url, 0, step - 1)
    if len(first) == length:
        return first

    def block(pos):
        for attempt in range(2):
            try:
                return part(endpoint, pos, min(pos + step, length) - 1, length)[0]
            except (OSError, ValueError):
                if attempt:
                    raise

    with ThreadPoolExecutor(6) as ex:
        return first + b"".join(ex.map(block, range(step, length, step)))


def confirmed_download(url, limit):
    """Some mirrors return a small HTML page linking to the identical URL."""
    import http.cookiejar

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    for headers in ({}, {"Referer": url}):
        with opener.open(urllib.request.Request(url, headers=headers), timeout=25) as res:
            if res.url != url or int(res.headers.get("Content-Length", "0")) > limit:
                raise ValueError("Unexpected download")
            data = res.read(limit + 1)
            if len(data) > limit:
                raise ValueError("Oversized")
            if data.startswith(b"PK") or len(data) > 4096 or f'href="{url}"'.encode() not in data:
                return data
    raise ValueError("Unresolved download")


def select_member(paths, info):
    """Resolve a manifest shortcut without guessing between sibling builds."""
    names = [Path(v) for v in paths]
    exe = info["exe"].casefold()
    hits = [p for p in names if p.name.casefold() == exe]
    if not hits and info.get("version"):
        pattern = re.escape(Path(exe).stem)+"[-_]"+re.escape(info["version"])+r"(?:[-_](?:x?64|amd64))?\.exe"
        hits=[p for p in names if re.fullmatch(pattern,p.name,re.I)]
    if not hits and os.environ.get("PROCESSOR_ARCHITECTURE","").upper()=="AMD64":
        stem = re.sub(r"[-_]?(?:x64|amd64|64)$", "", Path(exe).stem)
        pattern = re.escape(stem) + r"(?:[-_]?(?:x64|amd64|64))?\.exe"
        hits = [p for p in names if stem and re.fullmatch(pattern, p.name, re.I)]
    if len(hits)>1:
        shortcut = info.get("shortcut",info["exe"] if info.get("root_shortcut") else "")
        exact = [p for p in hits if shortcut and p==Path(shortcut)]
        native = [p for p in hits if re.search(r"(?i)(?:x64|amd64|win64|64bit|64)$",p.parent.name)]
        if len(exact)==1:
            hits=exact
        elif len(native)==1 and os.environ.get("PROCESSOR_ARCHITECTURE","").upper()=="AMD64":
            hits=native
    if len(hits)!=1:
        raise ValueError("Unexpected executable")
    return hits[0]


def zip_member(z,info,limit):
    if (
        len(z.infolist()) > 6000
        or sum(f.file_size for f in z.infolist()) > (640 if limit in (192 << 20, 260 << 20) else 320) << 20
    ):
        raise ValueError("Size limit")
    for f in z.infolist():
        path = PureWindowsPath(f.filename)
        if (
            path.anchor
            or ".." in path.parts
            or ":" in f.filename
            or any(p.endswith((" ", ".")) or os.path.isreserved(p) for p in path.parts)
            or (f.external_attr >> 16) & 0o170000 == 0o120000
        ):
            raise ValueError("Unsafe path")
    return select_member((f.filename for f in z.infolist() if not f.is_dir()),info)


def preflight(path,info):
    """Fast metadata screening. Launch still verifies the complete archive digest."""
    if path.stat().st_size > 260 << 20:
        raise ValueError("Oversized")
    if path.suffix.lower()==".zip":
        with zipfile.ZipFile(path)as z:
            zip_member(z,info,260 << 20)
    elif path.suffix.lower()!=".7z" or not shutil.which("7z"):
        raise ValueError("No extractor")


def materialize(root, info, target):
    archive = root / (info["digest"] + ".zip")
    limit = info.get("limit", 96 << 20)
    if archive.exists() and archive.stat().st_size > limit:
        raise ValueError("Oversized")
    fetch = download_parts if "limit" in info else download
    data = archive.read_bytes() if archive.exists() else fetch(info["url"], limit)
    if (
        info.get("assets")
        and not archive.exists()
        and len(data) < 4096
        and f'href="{info["url"]}"'.encode() in data
    ):
        data = confirmed_download(info["url"], limit)
    if hashlib.sha256(data).hexdigest() != info["digest"]:
        raise ValueError("Unverified release")
    if not archive.exists():
        archive.write_bytes(data)
    reuse=info.get("prepared") and info.get("assets")
    if reuse:
        target=root/info["digest"]
    existing=reuse and target.is_dir()
    if not existing:target.mkdir()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        member=zip_member(z,info,limit)
        if existing:
            if target.is_symlink() or target.is_junction():raise ValueError("Changed package folder")
            expected={target/f.filename:f for f in z.infolist() if not f.is_dir()}
            for p in target.rglob("*"):
                if p.is_symlink() or p.is_junction():raise ValueError("Changed package member")
                if p.is_file():
                    f=expected.pop(p,None)
                    if not f or p.stat().st_size!=f.file_size or p.read_bytes()!=z.read(f):raise ValueError("Changed package member")
            if expected:raise ValueError("Missing package member")
        else:z.extractall(target)
    hit=target/member
    if not hit.is_file() or not hit.resolve().is_relative_to(target.resolve()):
        raise ValueError("Unexpected executable")
    return hit
