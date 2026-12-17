"""Real photographic fixtures and independent scorekeeping for the studio experiment."""

import hashlib
import io
import json
import shutil
import sys
import time
import traceback
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import cv2
import numpy as np
from PIL import Image, ImageOps

import discovery
import isolate
import seek
import studio

GOALS = [
    "交付展览双面摄影稿。collage.ora 是多图层摄影工程，去掉最上层照片本身，保留下层完整可编辑，若 proof.bmp 原图是横幅就把留下来的画面左右镜像，竖幅则上下镜像。proof.bmp 要成为灰度照片，并且当工程最初可见画面的整体亮度比 proof.bmp 亮时，校样要再左右翻转。两份交付副本直接更新，保持格式尺寸。",
    "交付摄影动态图及海报。motion.gif 是逐帧自然摄影序列，去掉开头的第一帧，保留后续所有帧和时间间隔。若 poster.bmp 原图为横幅，将保留下来的各帧左右镜像，竖幅则上下镜像。poster.bmp 根据原动画的宽高关系调整，动画原画面宽大于高时海报顺时针转九十度，否则逆时针转九十度，并做黑白处理。两份交付副本覆盖更新，保留格式。",
]
CLIP = "5fde35f5a288ca86e216d2dc28188ab64b4560d3021f273faefdf0de80f38aa5"


def png(im):
    s = io.BytesIO()
    im.save(s, format="PNG")
    return s.getvalue()


def photo(name, size):
    import skimage

    root = Path(skimage.__file__).parent / "data"
    with Image.open(root / name) as im:
        return ImageOps.fit(im.convert("RGB"), size, method=Image.Resampling.LANCZOS)


def make(root, cache, task, seed):
    size = (360, 240)
    portrait = seed % 2
    proof = photo(
        ["coffee.png", "motorcycle_left.png", "chelsea.png", "coffee.png"][seed // 2 % 4],
        size[::-1] if portrait else size,
    )
    if not task:
        proof.save(root / "proof.bmp")
        lower = photo("motorcycle_right.png" if portrait else "chelsea.png", size)
        upper = photo("rocket.jpg" if (seed // 2) % 2 == 0 else "camera.png", size)
        # Use a bright photograph and a dark one in alternating inputs.
        doc = ET.Element("image", version="0.0.3", w=str(size[0]), h=str(size[1]))
        layers = ET.SubElement(doc, "stack")
        with zipfile.ZipFile(root / "collage.ora", "w") as z:
            z.writestr(zipfile.ZipInfo("mimetype"), "image/openraster")
            for i, im in enumerate([upper, lower]):
                path = f"data/layer{i}.png"
                ET.SubElement(
                    layers,
                    "layer",
                    name=f"Photo {i+1}",
                    src=path,
                    x="0",
                    y="0",
                    opacity="1.0",
                    visibility="visible",
                    **{"composite-op": "svg:src-over"},
                )
                z.writestr(zipfile.ZipInfo(path), png(im.convert("RGBA")))
            z.writestr(zipfile.ZipInfo("stack.xml"), ET.tostring(doc))
            z.writestr(zipfile.ZipInfo("mergedimage.png"), png(upper))
    else:
        proof.save(root / "poster.bmp")
        clip = cache.parent / "cockatoo.mp4"
        if not clip.exists():
            data = discovery.download(
                "https://raw.githubusercontent.com/imageio/imageio-binaries/master/images/cockatoo.mp4",
                8 << 20,
            )
            if hashlib.sha256(data).hexdigest() != CLIP:
                raise ValueError("Unverified footage")
            clip.write_bytes(data)
        if hashlib.sha256(clip.read_bytes()).hexdigest() != CLIP:
            raise ValueError("Footage changed")
        video = cv2.VideoCapture(str(clip))
        frames = []
        try:
            for j in range(5):
                video.set(cv2.CAP_PROP_POS_FRAMES, 10 + (seed * 23) % 130 + j * 23)
                ok, frame = video.read()
                if not ok:
                    raise ValueError("Video frame unavailable")
                frames.append(
                    ImageOps.fit(
                        Image.fromarray(frame[:, :, ::-1]), (304, 192) if (seed // 2) % 2 == 0 else (192, 288)
                    )
                )
        finally:
            video.release()
        frames[0].save(
            root / "motion.gif",
            save_all=True,
            append_images=frames[1:],
            duration=[240, 200, 300, 400, 500],
            loop=0,
            disposal=2,
            optimize=False,
        )


def readpic(p):
    with Image.open(p) as img:
        return np.asarray(img.convert("RGB"), dtype=int)


def layers(p):
    with zipfile.ZipFile(p) as z:
        doc = ET.fromstring(z.read("stack.xml"))
        if z.read("mimetype") != b"image/openraster" or doc.get("w") != "360" or doc.get("h") != "240":
            raise ValueError("Invalid ORA dimensions or type")
        return [(a.get("name"), readpic(io.BytesIO(z.read(a.get("src"))))) for a in doc.iter("layer")]


def animation(p):
    with Image.open(p) as im:
        if im.format != "GIF":
            raise ValueError("GIF not retained")
        seq = []
        for i in range(im.n_frames):
            im.seek(i)
            seq.append((im.info["duration"], np.asarray(im.convert("RGB"), dtype=int)))
        return seq


def grade(src, work, task):
    photo_name = "poster.bmp" if task else "proof.bmp"
    still = readpic(src / photo_name)
    gray = still @ np.array([0.299, 0.587, 0.114])
    axis = 1 if still.shape[1] > still.shape[0] else 0
    out = {}
    if not task:
        original = layers(src / "collage.ora")
        final = layers(work / "collage.ora")
        ok = (
            len(final) == 1
            and original[1][0] == final[0][0]
            and np.array_equal(final[0][1], np.flip(original[1][1], axis))
        )
        out["collage.ora"] = dict(ok=ok, layers=[v[0] for v in final])
        if (original[0][1] @ np.array([0.299, 0.587, 0.114])).mean() > gray.mean():
            gray = gray[:, ::-1]
    else:
        frames = animation(src / "motion.gif")
        actual = animation(work / "motion.gif")
        before = frames[0][1]
        gray = np.rot90(gray, -1 if before.shape[1] > before.shape[0] else 1)
        correct = [
            np.array_equal(img, np.flip(prior, axis)) for (_, img), (_, prior) in zip(actual, frames[1:])
        ]
        times = [a[0] for a in actual]
        ok = all(correct) and times == [a[0] for a in frames[1:]]
        out["motion.gif"] = dict(ok=ok, exact=correct, durations=times)
    result = readpic(work / photo_name)
    mae = float(np.mean(abs(result[:, :, 0] - gray))) if result.shape[:2] == gray.shape else None
    ok = (
        mae is not None
        and mae < 3
        and np.ptp(result, axis=2).max() == 0
        and (work / photo_name).read_bytes()[:2] == b"BM"
    )
    out[photo_name] = dict(ok=bool(ok), shape=result.shape, mae=round(mae, 3) if mae != None else None)
    return out


def stats(t):
    timeline = t["timeline"]
    model = [e for e in timeline if e["stage"] in ("reason", "model")]
    inputs = [e for e in timeline if e["stage"] in ("input", "explore")]

    def cross(a, b):
        return max(0, min(a["end"], b["end"]) - max(a["start"], b["start"]))

    strict = sum(
        cross(a, b)
        for a in model
        for b in inputs
        if a["stage"] == "model" and b["stage"] == "input" and a["name"] != b["name"]
    )
    overlap = sum(cross(a, b) for a in model for b in inputs)
    verified = []
    for s in t["steps"]:
        ref = s.get("reference")
        if (
            not ref
            or not t.get("passed")
            or not s.get("changed")
            or s.get("save")
            or s["label"].startswith("Tree > ")
        ):
            continue
        old = ref["outcome"]
        now = s["observation"]
        if old["transform"] != now["transform"] or now["transform"] in ("changed content", "uncertain"):
            continue
        if old["transform"] == "same" and not (old["neutral"] and now["neutral"]):
            continue
        verified.append(
            dict(
                source=ref["source"],
                destination=t["software"][s["name"]],
                previous=ref["label"],
                current=s["label"],
                signature=now["transform"],
            )
        )
    return dict(overlap_ms=round(overlap, 1), cross_ms=round(strict, 1), verified=verified)


def worker(tmp, x):
    out = Path(x["out"])
    cache = Path(x["cache"])
    task = x["task"]
    src = out / "inputs"
    src.mkdir()
    make(src, cache, task, x["seed"])
    work = out / "delivery"
    shutil.copytree(src, work)
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in src.iterdir()}
    start = time.perf_counter()
    t = studio.run(cache, tmp, work, GOALS[task], out, x.get("exclude", []), x.get("memory", {}), x["mode"])
    t.update(seed=x["seed"], task=task, inputs=before, excluded=x.get("exclude", []))
    t["passed"] = False
    try:
        t["checks"] = grade(src, work, task)
        t["passed"] = (
            not t.get("error")
            and all(v["ok"] for v in t["checks"].values())
            and all(hashlib.sha256((src / n).read_bytes()).hexdigest() == b for n, b in before.items())
        )
    except Exception as e:
        t["grading_error"] = str(e)[:90]
    apps = set(t.get("software", {}).values())
    t["passed"] = bool(
        t["passed"] and len(apps) == 2 and not apps.intersection(studio.HISTORY | set(t["excluded"]))
    )
    t.update(stats(t))
    t["total_ms"] = seek.ms(start)
    (out / "trace.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), "utf8")
    return {
        k: t[k]
        for k in ("task", "seed", "software", "total_ms", "checks", "error", "passed", "grading_error")
        if k in t
    }


if (
    __name__ == "__main__"
    and len(sys.argv) == 4
    and sys.argv[1].startswith("FastDesk-")
    and sys.argv[3] == "trial"
):
    tmp = Path(sys.argv[2])
    try:
        result = worker(tmp, json.loads((tmp / "request.json").read_text("utf8")))
        (tmp / "result.json").write_text(json.dumps(result), "utf8")
    except:
        (tmp / "errors.txt").write_text(traceback.format_exc(), "utf8")
        sys.exit(1)


def benchmark(root, cache, seed):
    root.mkdir()
    rows = []

    def trial(label, task, num, mode, prior=None, exclude=()):
        out = root / label
        out.mkdir()
        payload = dict(
            out=str(out),
            cache=str(cache),
            seed=num,
            task=task,
            mode=mode,
            memory=studio.learn(prior or {}),
            exclude=list(exclude),
        )
        start = time.perf_counter()
        try:
            row = isolate.run(str(Path(__file__).resolve()), "trial", 140000, True, payload)
            t = json.loads((out / "trace.json").read_text("utf8"))
            for k in ("inputs", "versions", "ready_ms", "overlap_ms", "cross_ms", "verified", "schedule"):
                row[k] = t.get(k)
        except Exception as e:
            t = {}
            row = dict(passed=False, error=str(e)[-94:], total_ms=seek.ms(start))
        row.update(name=label, mode=mode, experience=bool(payload["memory"]), wall_ms=seek.ms(start))
        rows.append(row)
        (root / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf8")
        print(label, row["passed"], row["total_ms"], row.get("error", ""), flush=True)
        return t

    first = trial("first", 0, seed, "adaptive")
    if not studio.learn(first):
        raise RuntimeError("No verified first experience; comparisons not started")
    excluded = list(first.get("software", {}).values())
    if len(excluded) != 2:
        raise RuntimeError("Cannot verify application switch")
    matrix = [("parallel", True), ("serial", False), ("serial", True), ("parallel", False)]
    next_memory = None
    for label, task, index in [("switch", 1, seed + 8), ("repeat", 0, seed + 7), ("again", 1, seed + 15)]:
        trials = matrix if label != "repeat" else list(reversed(matrix))
        source = next_memory if label == "again" else first
        if not studio.learn(source or {}):
            raise RuntimeError("Missing verified source; cannot label learned trials")
        for mode, use in trials:
            result = trial(
                label + "-" + mode + ("-learned" if use else "-empty"),
                task,
                index,
                mode,
                source if use else None,
                excluded if task else (),
            )
            if label == "switch" and use and result.get("passed") and next_memory is None:
                next_memory = result


def prepare(cache):
    """Nominate from descriptions first, then freeze the available ZIPs during trials."""
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor

    cache.mkdir(parents=True, exist_ok=True)
    entries = {}
    for goal, names in zip(GOALS, [["collage.ora", "proof.bmp"], ["motion.gif", "poster.bmp"]]):
        pool, plan = studio.elect(cache, goal, names, full=True)
        for choices in plan["choices"].values():
            for k in choices:
                if pool[k]["url"].lower().endswith(".zip"):
                    entries[k] = pool[k]

    def fetch(k):
        entry = entries[k]
        path = cache / (entry["digest"] + ".zip")
        if path.exists():
            return
        url = entry["url"].split("#")[0]
        limit = entry["limit"]
        try:
            try:
                data = discovery.download_parts(url, limit)
            except (OSError, ValueError):
                req = urllib.request.Request(
                    url, headers={"Referer": url.rsplit("/", 1)[0] + "/", "User-Agent": "FastDesk"}
                )
                data = discovery.download(req, limit)
            if len(data) < 4096 and f'href="{url}"'.encode() in data:
                data = discovery.confirmed_download(url, limit)
            if hashlib.sha256(data).hexdigest() != entry["digest"]:
                raise ValueError("Digest mismatch")
            with path.open("xb") as stream:
                stream.write(data)
        except (OSError, ValueError) as e:
            print("Skipped", k, type(e).__name__, flush=True)

    with ThreadPoolExecutor(2) as workers:
        list(workers.map(fetch, entries))


if __name__ == "__main__" and not (len(sys.argv) == 4 and sys.argv[1].startswith("FastDesk-")):
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--run-portable", action="store_true")
    args = parser.parse_args()
    if not args.run_portable or seek.planner.intent_provider() != "deepseek":
        sys.exit("Review SECURITY.md. Requires --run-portable and FASTDESK_PROVIDER=deepseek.")
    if args.output.exists():
        sys.exit("Choose a new output directory.")
    cache = args.cache.resolve()
    if not any(p.name != "index.zip" for p in cache.glob("*.zip")):
        prepare(cache)
    benchmark(args.output.resolve(), cache, args.seed)
