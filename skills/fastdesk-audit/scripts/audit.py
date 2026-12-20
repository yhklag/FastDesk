"""Offline checks for flat deliveries and FastDesk receipts. No execution or writes."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import stat
from statistics import median
import sys


def checked(path):
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("link")
    return path


def regular(path):
    info = checked(path).lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("not a regular independent file")
    return path


def present(path):
    try:
        path.lstat()  # Count dangling links as invalid records rather than missing directories.
    except FileNotFoundError:
        return False
    return True


def inventory(root):
    result = {}
    for file in checked(root).iterdir():
        with regular(file).open("rb") as stream:
            result[file.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    if not result:
        raise ValueError("empty")
    return result


def receipt(directory):
    path = checked(directory) / "outside.json"
    raw = json.loads(regular(path).read_text("utf-8"))
    request = path.with_name("request.json")
    identity = "unverified_no_request"
    if present(request):
        task = json.loads(regular(request).read_text("utf-8"))
        for key, field in (("case", "tag"), ("label", "case"), ("mode", "mode")):
            if not isinstance(task[key], str) or not task[key].strip() or task[key] != raw[field]:
                raise ValueError("request mismatch")
        identity = "matched"
    src = inventory(directory / "inputs")
    dst = inventory(directory / "delivery")
    checks = raw["checks"]
    if type(raw["wall_ms"]) not in (int, float):
        raise ValueError("invalid duration")
    seconds = raw["wall_ms"] / 1000
    if (src != raw["inputs"] or dst != raw["outputs"] or set(dst) != set(src)
            or not isinstance(checks, dict) or not set(checks) <= set(src)
            or not math.isfinite(seconds) or seconds < 0):
        raise ValueError("invalid record or disk mismatch")
    apps = raw["apps"]
    count = sum(dst[n] != src[n] and checks.get(n, {}).get("ok") is True for n in src)
    bound = {(a["name"], a["id"]) for a in raw["attempts"] if a.get("bound") is True}
    ok = (raw["passed"] is True and raw["intact"] is True and not raw.get("errors")
          and count == len(src) and set(apps) == set(src) and len(set(apps.values())) == len(src)
          and all((n, apps[n]) in bound for n in src))
    return dict(ok=ok, files=count, expected=len(src), seconds=seconds, bound=len(bound), identity=identity)


def inspect(root):
    def marked(p):
        return present(p / "request.json") or present(p / "outside.json")

    root = checked(root)
    single = marked(root)
    folders = [p for p in sorted(root.iterdir()) if checked(p).is_dir()
               and not (single and p.name in {"inputs", "delivery"}) and marked(p)]
    mixed = single and bool(folders)
    if single:
        folders.insert(0, root)
    if not folders:
        raise ValueError("no records")
    results = {}
    for folder in folders:
        name = "." if mixed and folder == root else folder.name
        try:
            results[name] = receipt(folder)
        except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError, RecursionError) as err:
            results[name] = dict(ok=False, incomplete=type(err).__name__)
    rows = list(results.values())
    timed = [r["seconds"] for r in rows if "seconds" in r]
    good = [r["seconds"] for r in rows if r["ok"]]
    return dict(ok=not mixed and len(good) == len(rows), mixed=mixed, passed=len(good), trials=len(rows),
                missing_or_invalid=len(rows) - len(timed), files=sum(r.get("files", 0) for r in rows),
                checked_files=sum(r.get("expected", 0) for r in rows),
                median=median(timed) if timed else None, success_median=median(good) if good else None,
                results=results)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["compare", "runs"])
    parser.add_argument("root", type=Path)
    parser.add_argument("expected", nargs="?", type=Path)
    args = parser.parse_args()
    if (args.mode == "compare") != bool(args.expected):
        parser.error("compare requires two directories, runs requires one")
    try:
        if args.mode == "runs":
            report = inspect(args.root)
        else:
            if checked(args.root).samefile(checked(args.expected)):
                raise ValueError("same directory")
            a, b = inventory(args.root), inventory(args.expected)
            report = dict(ok=a == b, differences=sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k)))
    except (OSError, ValueError) as err:
        report = dict(ok=False, error=type(err).__name__)
    print(json.dumps(report, ensure_ascii=True))
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
