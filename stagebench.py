"""Native production benchmarks. Fixtures, goals and grading stay outside the agent."""

import hashlib
import json
import shutil
import struct
import sys
import time
import traceback
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

import discovery
import ensemble
import isolate
import seek
import skillstore

GOALS = [
    "交付短片粗剪工程与配音母带。cut.mlt 是开放交换格式的多轨工程。去掉最上方视频轨道上的片段，保留该空轨、其他视频素材和全部独立音轨及起点。voice.wav 需要将整段声音按时间倒放，保持声道、采样率与时长。若原工程视频轨比音频轨多，再把配音峰值降低。按原文件格式覆盖交付副本。",
    "交付音乐排练版和配套的声音线索。score.mid 是多轨演奏记录，去掉其中第一条有音符的乐器轨的全部音符，其余乐器的音高和节奏保持不变。cue.wav 若原演奏有两条以上的发声轨则整段倒放，否则只保留后半段，再做淡入。按原格式更新两个交付副本。",
    "交付演出调度表和串场词。rundown.tsv 是无表头、每行一条、带编号的舞台提示，从第一条到最后一条保持行内文字，整份次序完全倒过来。intro.txt 是逐条独立的播报段落，若原调度表中第一条为灯光提示就删去首段，否则删去末段。其余内容及标点不得改变。两个交付副本都原地更新。",
]
FILES = [["cut.mlt", "voice.wav"], ["score.mid", "cue.wav"], ["rundown.tsv", "intro.txt"]]
GOALS.extend(
    [
        "交付一个干净的展览巡展资料包。manifest.csv 是报名清单，首行为表头，剔除状态为 Withdrawn 的展项，保留其余行的顺序、编号与全部字段。展项编号也是素材包 exhibits.zip 中的条目文件名主干。压缩包必须去掉对应的撤展文件，保留其他文件的名称和原始字节，两份都按原格式原地更新。",
        "交付航拍校样和配套分镜清单。board.svg 中所有图形相对于原有内容整体做左右镜像，保持尺寸和上下方向。shots.csv 是逐镜头清单，剔除图中标牌上标记为 OUT 的编号对应的镜头，其余每一行和顺序不变，首行是表头。两个文件均按原格式覆盖交付副本。",
    ]
)
FILES.extend([["manifest.csv", "exhibits.zip"], ["board.svg", "shots.csv"]])
SOURCES = {
    "libri1.ogg": ("5703-47212-0000.ogg", "a284612b46af0535f7e1873758c4387bb8369f6dbbe192ffdec1f171108f98dd"),
    "libri2.ogg": (
        "3436-172162-0000.ogg",
        "780e482b52f2c8a500356babf60178ce005449cc171a8537eb3ef2961eb3e855",
    ),
    "trumpet.ogg": (
        "sorohanro_-_solo-trumpet-06.ogg",
        "8374466fd3951d24509da6e799b132a0db0bdeda69d99c69d989a6888d3d727d",
    ),
    "cockatoo.mp4": (
        "https://raw.githubusercontent.com/imageio/imageio-binaries/master/images/cockatoo.mp4",
        "5fde35f5a288ca86e216d2dc28188ab64b4560d3021f273faefdf0de80f38aa5",
    ),
}


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def sources(root):
    for n, (url, d) in SOURCES.items():
        p = root / n
        if not p.is_file():
            data = discovery.download(
                url if url.startswith("https://") else "https://librosa.org/data/audio/" + url, 8 << 20
            )
            if hashlib.sha256(data).hexdigest() != d:
                raise ValueError("Unverified recording")
            p.write_bytes(data)
        if digest(p) != d:
            raise ValueError("Changed recording")


def write_audio(root, p, k, offset, seconds):
    import soundfile as sf

    a, sr = sf.read(root / (k + ".ogg"))
    start = int(offset * sr)
    sf.write(p, a[start : start + int(sr * seconds)], sr, subtype="PCM_16")


def project(p, seed):
    doc = ET.Element("mlt", LC_NUMERIC="C", version="7.0.0", producer="main")
    ET.SubElement(
        doc,
        "profile",
        width="640",
        height="360",
        progressive="1",
        sample_aspect_num="1",
        sample_aspect_den="1",
        display_aspect_num="16",
        display_aspect_den="9",
        frame_rate_num="25",
        frame_rate_den="1",
        colorspace="709",
    )

    def prop(e, k, v):
        ET.SubElement(e, "property", name=k).text = str(v)

    bg = ET.SubElement(doc, "producer", id="dark")
    prop(bg, "resource", "black")
    prop(bg, "mlt_service", "color")
    prop(bg, "length", 98)
    bottom = ET.SubElement(doc, "playlist", id="background")
    ET.SubElement(bottom, "entry", producer="dark", **{"in": "0", "out": "97"})
    tracks = [dict(producer="background")]
    for i, (filename, offset, length, begin) in enumerate(
        [
            ("field.mp4", 0, 98, 0),
            ("detail.mp4", seed % 20 + 10, 44, 12 + seed % 15),
            ("narration.wav", 0, 83, 3 + seed % 10),
            ("brass.wav", 0, 50, 16 + seed % 22),
        ]
    ):
        ref = "src" + str(i)
        producer = ET.SubElement(doc, "producer", id=ref)
        prop(producer, "resource", filename)
        prop(producer, "mlt_service", "avformat")
        playlist = ET.SubElement(doc, "playlist", id="seq" + str(i))
        prop(playlist, "shotcut:audio" if i >= 2 else "shotcut:video", 1)
        prop(playlist, "shotcut:name", ["Field", "Detail", "Narration", "Brass"][i])
        if begin:
            ET.SubElement(playlist, "blank", length=str(begin))
        ET.SubElement(playlist, "entry", producer=ref, **{"in": str(offset), "out": str(offset + length - 1)})
        tracks.append(dict(producer=playlist.get("id"), hide="video" if i >= 2 else "audio"))
    tr = ET.SubElement(doc, "tractor", id="main")
    prop(tr, "shotcut", 1)
    for a in tracks:
        ET.SubElement(tr, "track", a)
    for i in range(1, 5):
        e = ET.SubElement(tr, "transition")
        prop(e, "mlt_service", "mix")
        prop(e, "a_track", 0)
        prop(e, "b_track", i)
        prop(e, "always_active", 1)
        prop(e, "sum", 1)
    for i in (1, 2):
        e = ET.SubElement(tr, "transition")
        prop(e, "mlt_service", "frei0r.cairoblend")
        prop(e, "a_track", 0)
        prop(e, "b_track", i)
    ET.ElementTree(doc).write(p, encoding="utf-8", xml_declaration=True)


def midi(p, seed):
    def chunk(kind, body):
        return kind + struct.pack(">I", len(body)) + body

    parts = [
        chunk(b"MThd", struct.pack(">HHH", 1, 4, 96)),
        chunk(b"MTrk", b"\x00\xff\x51\x03\x07\xa1\x20\x00\xff\x2f\x00"),
    ]
    for i, n in enumerate([b"Lead", b"Bass", b"Keys"]):
        data = b"\0\xff\x03" + bytes([len(n)]) + n + bytes([0, 192 + i, [56, 33, 0][i]])
        for j in range(16):
            note = [64, 39, 52][i] + [0, 2, 4, 7, 9, 7, 4, 2][(seed + i + j) % 8]
            data += bytes([0, 144 + i, note, 92, 96, 128 + i, note, 0])
        parts.append(chunk(b"MTrk", data + b"\x00\xff\x2f\x00"))
    p.write_bytes(b"".join(parts))


import csv, zipfile


def write_manifest(out, seed):
    rejected = 1 + seed % 4
    rows = [["Code", "Title", "State"]]
    with zipfile.ZipFile(out / "exhibits.zip", "w") as z:
        for j, title in enumerate(("Reef", "Gorge", "Coast", "Harbor", "Dunes", "Bridge")):
            code = f"P{seed%6+2}{j+1}"
            rows.append([code, title, "Withdrawn" if j == rejected else "Final"])
            z.writestr(
                zipfile.ZipInfo(code + ".txt"),
                f"{title} / exhibit {code}\nEdition {seed} · studio print".encode(),
            )
    with (out / "manifest.csv").open("w", encoding="utf8", newline="") as f:
        csv.writer(f).writerows(rows)


def csv_rows(p):
    with p.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def exhibition(src, work):
    rows = csv_rows(src / "manifest.csv")
    drop = next(r for r in rows if r[-1] == "Withdrawn")
    idx = drop[0] + ".txt"
    checks = {}
    try:
        ok = csv_rows(work / "manifest.csv") == [r for r in rows if r != drop]
    except (OSError, UnicodeError, csv.Error):
        ok = False
    checks["manifest.csv"] = dict(ok=ok)
    try:
        with zipfile.ZipFile(src / "exhibits.zip") as a, zipfile.ZipFile(work / "exhibits.zip") as b:
            expected = sorted(n for n in a.namelist() if n != idx)
            ok = sorted(b.namelist()) == expected and all(
                b.getinfo(n).file_size == a.getinfo(n).file_size and b.read(n) == a.read(n) for n in expected
            )
    except (zipfile.BadZipFile, OSError, KeyError, RuntimeError):
        ok = False
    checks["exhibits.zip"] = dict(ok=ok)
    return checks


def board(out, seed):
    rows = [["ID", "Place", "Take"]] + [
        [f"F{seed%7+2}{i+1}", name, str(i + 3)]
        for i, name in enumerate(("Foothill", "Port", "East Bay", "Cape", "Lake", "Hill"))
    ]
    key = rows[2 + seed % 4][0]
    with (out / "shots.csv").open("w", encoding="utf8", newline="") as f:
        csv.writer(f).writerows(rows)
    (out / "board.svg").write_text(
        f"""<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360">
    <g>
      <rect width="640" height="360" fill="#f6e8cf"/>
      <circle cx="469" cy="142" r="90" fill="#e6733d"/>
      <path d="M0 221 L190 70 L309 187 L389 101 L535 207 L640 159 V360 H0Z" fill="#1b7175"/>
      <path d="M0 285 Q185 199 280 268 T640 260 V360 H0Z" fill="#112d46"/>
      <path d="M0 338 C160 318 230 361 370 307 S595 336 640 296" stroke="#90d7cc" stroke-width="7" fill="none"/>
      <text x="25" y="50" font-size="36" font-family="Arial" fill="#142341">OUT {key}</text>
    </g></svg>""",
        "utf8",
    )


def check_board(src, work):
    import fitz

    import math

    def raster(data):
        with fitz.open(stream=data, filetype="svg") as doc:
            pix = doc[0].get_pixmap()
            return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).astype(float)

    target = ET.parse(src / "board.svg").find(".//{http://www.w3.org/2000/svg}text").text.split()[-1]
    check = csv_rows(work / "shots.csv") == [r for r in csv_rows(src / "shots.csv") if r[0] != target]
    # The open curve in board() has two oblique butt caps. Its visual bounds
    # extend by different amounts beyond the page at the two endpoints.
    left = -3.5 * 20 / math.hypot(160, 20)
    right = 640 + 3.5 * 40 / math.hypot(45, 40)
    original = (src / "board.svg").read_bytes()
    reference = original.replace(b"<g>", f'<g transform="matrix(-1,0,0,1,{left+right},0)">'.encode(), 1)
    if reference == original:
        raise ValueError("Missing fixture group")
    a, b = raster(reference), raster((work / "board.svg").read_bytes())
    error = float(abs(a - b).mean()) if a.shape == b.shape else None
    result = ET.parse(work / "board.svg").getroot()
    page = ET.fromstring(original)
    same_size = all(result.get(k) == page.get(k) for k in ("width", "height", "viewBox"))
    return {
        "shots.csv": dict(ok=check),
        "board.svg": dict(ok=same_size and error is not None and error < 0.05, mae=error),
    }


def make(root, out, task, seed):
    out.mkdir()
    if task == 3:
        return write_manifest(out, seed)
    if task == 4:
        return board(out, seed)
    if not task:
        for n in ("field", "detail"):
            shutil.copyfile(root / "cockatoo.mp4", out / (n + ".mp4"))
        write_audio(root, out / "brass.wav", "trumpet", 0, 4)
        write_audio(root, out / "narration.wav", "libri2", seed % 3, 5)
        project(out / "cut.mlt", seed)
        write_audio(root, out / "voice.wav", "libri1", seed % 7, 4 + seed % 2)
    elif task == 1:
        midi(out / "score.mid", seed)
        write_audio(root, out / "cue.wav", "libri2", seed % 6, 5 + seed % 2)

    else:
        cards = ["灯光", "返听", "主唱", "吹奏", "转场", "摄影", "配乐", "字幕", "终场"]
        if seed % 2:
            cards[0], cards[3] = cards[3], cards[0]
        rows = [f"{label}\tC{seed+10:02d}-{j:03d}\t{3*j+seed:02d}s" for j, label in enumerate(cards)]
        notes = [
            "开场报幕。",
            "第一幕，夏日的树林。",
            "第二幕，远处的鸟鸣。",
            "第三幕，独奏。",
            "第四幕，清晨的微风。",
            "嘉宾返场。",
            "谢幕与致辞。",
        ]
        (out / "rundown.tsv").write_bytes("\r\n".join(rows).encode())
        (out / "intro.txt").write_bytes("\r\n".join(notes).encode())


def mlt(p):
    doc = ET.parse(p)
    profile = doc.find("profile")
    fps = int(profile.get("frame_rate_num")) / int(profile.get("frame_rate_den"))

    def frames(v):
        if ":" not in v:
            return int(v)
        h, m, s = v.split(":")
        return round((int(h) * 3600 + int(m) * 60 + float(s)) * fps)

    media = {}
    for e in [*doc.iter("producer"), *doc.iter("chain")]:
        file = e.findtext("property[@name='resource']")
        if file:
            media[e.get("id")] = file
    result = []
    for tr in list(doc.iter("tractor"))[-1].findall("track"):
        playlist = doc.find(f"playlist[@id='{tr.get('producer')}']")
        if playlist.get("id") == "background":
            continue
        start = 0
        clips = []
        for e in playlist:
            if e.tag == "blank":
                start += frames(e.get("length"))
            elif e.tag == "entry":
                src = media[e.get("producer")]
                f = frames(e.get("in", "0"))
                end = frames(e.get("out"))
                if (p.parent / src).resolve().parent != p.parent.resolve():
                    raise ValueError("External reference")
                clips.append([Path(src).name, start, f, end])
                start += end + 1 - f
        result.append([playlist.get("id"), tr.get("hide"), clips])
    return fps, result


def grade(src, work, task):
    if task == 3:
        return exhibition(src, work)
    if task == 4:
        return check_board(src, work)
    checks = {}
    if task == 0:
        fps, expected = mlt(src / "cut.mlt")
        actual, tracks = mlt(work / "cut.mlt")
        top = [t for t in expected if t[1] == "audio"][-1]
        top[2].clear()
        ok = (
            actual == fps
            and tracks == expected
            and all(digest(p) == digest(work / p.name) for p in src.iterdir() if p.name not in FILES[task])
        )
        checks["cut.mlt"] = dict(ok=ok, tracks=tracks)
    if task in (0, 1):
        import soundfile as sf

        name = FILES[task][1]
        x, sr = sf.read(src / name, always_2d=True)
        y, rate = sf.read(work / name, always_2d=True)
        ok = x.shape == y.shape and sr == rate and sf.info(work / name).format == "WAV"
        err = None
        if ok:
            if task == 0:
                err = float(abs(x[::-1] - y).max())
                ok = err < 0.0002
            else:
                k = len(x) // 6
                ratios = [
                    np.linalg.norm(y[i : i + k]) / max(np.linalg.norm(x[::-1][i : i + k]), 0.001)
                    for i in range(0, 6 * k, k)
                ]
                ok = bool(
                    ratios[0] < 0.35
                    and ratios[-1] > 0.7
                    and np.min(np.diff(ratios)) >= -0.04
                    and np.corrcoef(x[::-1].ravel(), y.ravel())[0, 1] > 0.7
                )
        checks[name] = dict(ok=ok, rate=rate, samples=len(y), max_error=err)
        if task == 1:
            if digest(src / "score.mid") == digest(work / "score.mid"):
                checks["score.mid"] = dict(ok=False)
                return checks
            import mido

            def played(path):
                mid = mido.MidiFile(path)
                notes = {}
                for track in mid.tracks:
                    t = 0
                    for m in track:
                        t += m.time
                        if m.type in ("note_on", "note_off"):
                            notes.setdefault(m.channel, []).append(
                                (t / mid.ticks_per_beat, m.note, m.type == "note_on" and m.velocity > 0)
                            )
                return notes

            before = played(src / "score.mid")
            del before[min(before)]
            checks["score.mid"] = dict(ok=played(work / "score.mid") == before)
    if task == 2:

        def lines(p):
            return p.read_text("utf-8-sig").splitlines()

        first = lines(src / "rundown.tsv")
        second = lines(src / "intro.txt")
        checks["rundown.tsv"] = dict(ok=lines(work / "rundown.tsv") == first[::-1])
        checks["intro.txt"] = dict(
            ok=lines(work / "intro.txt") == (second[1:] if first[0].startswith("灯光") else second[:-1])
        )
    return checks


def custom_sources(paths):
    sources = {}
    for p in paths:
        if (not p.is_file() or p.is_symlink() or p.stat().st_nlink != 1
                or p.stat().st_size > 52 << 20 or p.name.startswith("-")):
            raise ValueError("Expected ordinary single-link local input files")
        if not ensemble.lines_for_edit(p) and not ensemble.proof.geometry(p.parent, [p.name]):
            raise ValueError("Expected small UTF-8 data or a single lossless image")
        sources[p.name] = p
    if len({n.casefold() for n in sources}) != 2:
        raise ValueError("Supply two distinct input names")
    return sources


def check_copies(out, trace, names, original):
    checks = {}
    audit = trace.get("audit", {})
    for n in names:
        before, after = out / "inputs" / n, out / "delivery" / n
        ok = False
        if (after.is_file() and not after.is_symlink() and after.stat().st_nlink == 1
                and after.resolve().parent == out.resolve() / "delivery" and digest(before) == original[n]
                and digest(after) != original[n] and any(e.get("written") for e in trace["steps"][n])):
            if n in audit.get("keep", {}):
                rows = ensemble.lines_for_edit(before)
                expected = audit.get("rows", {}).get(n) or ensemble.selection(
                    rows, audit["keep"][n], bool(audit["filters"][n].get("sort"))
                )
                actual = after.read_text("utf-8-sig").splitlines() if after.stat().st_size <= 16384 else []
                ok = (actual == expected and ensemble.proof.column_layout_matches(
                    trace.get("goal", ""), rows, actual))
            elif n in audit.get("images", {}):
                ok = ensemble.proof.image_matches(before, after, audit["images"][n])
            elif n in audit.get("audio", {}):
                ok = ensemble.proof.audio_matches(before, after, audit["audio"][n])
        checks[n] = dict(ok=ok)
    return checks


def trial(root, out, task, seed, mode, exclude=(), memory=None, additional=None, goal=None, inputs=None):
    out.mkdir()
    if goal:
        task = None
        names = list(inputs)
        (out / "inputs").mkdir()
        for n, p in inputs.items():
            shutil.copyfile(p, out / "inputs" / n)
    else:
        goal, names = GOALS[task], FILES[task]
        make(root, out / "inputs", task, seed)
    shutil.copytree(out / "inputs", out / "delivery")
    x = dict(
        cache=str(root / "packages"),
        additional=additional or {},
        work=str(out / "delivery"),
        exclude=list(exclude),
        goal=goal,
        names=names,
        mode=mode,
        task=task,
        seed=seed,
        memory=memory or {},
    )
    tag = dict(
        task=task,
        seed=seed,
        mode=mode,
        exclude=sorted(exclude),
        memory=memory or {},
        inputs={p.name: digest(p) for p in (out / "inputs").iterdir()},
        engine=digest(Path(ensemble.__file__)),
        additional=additional or {},
    )
    x["original"] = tag["inputs"]
    (out / "trial.json").write_text(json.dumps(tag, ensure_ascii=False, indent=1), "utf8")
    start = time.perf_counter()
    try:
        result = isolate.run(str(Path(__file__).resolve()), "run", 140000, True, x)
    except Exception as e:
        result = dict(passed=False, error=str(e)[-320:])
    result["wall_ms"] = seek.ms(start)
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), "utf8")
    return result


import planner


def worker(tmp, x):
    start = time.perf_counter()
    out = Path(x["work"]).parent
    # A compact random marker keeps the whole scope visible even in a narrow path field.
    import secrets

    scope = tmp / ("run-" + secrets.token_hex(5))
    scope.mkdir()
    originals = x.get("original") or {n: digest(out / "inputs" / n) for n in x["names"]}
    with planner.private_server() as (p, port):
        t = ensemble.run(scope, {k: v for k, v in x.items() if k not in ("task", "seed")}, port)
    t["total_ms"] = seek.ms(start)
    try:
        if x["task"] is None:
            t["checks"] = check_copies(out, t, x["names"], originals)
        else:
            t["checks"] = grade(out / "inputs", out / "delivery", x["task"])
    except Exception as exc:
        t["check_error"] = type(exc).__name__
        t["checks"] = {}
    t["passed"] = (
        len(t["checks"]) == len(x["names"]) and all(v["ok"] for v in t["checks"].values()) and not t["errors"]
    )
    (out / "trace.json").write_text(json.dumps(t, ensure_ascii=False, indent=1), "utf8")
    return dict(
        passed=t["passed"],
        files=[n for n, c in t["checks"].items() if c["ok"]],
        ms=t["total_ms"],
        apps=t["software"],
        errors=t["errors"],
        actions={n: [r["actions"] for r in steps] for n, steps in t["steps"].items()},
    )


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1].startswith("FastDesk-"):
    tmp = Path(sys.argv[2])
    try:
        x = json.loads((tmp / "request.json").read_text("utf8"))
        val = worker(tmp, x)
        (tmp / "result.json").write_text(json.dumps(val, ensure_ascii=False), "utf8")
    except Exception:
        (tmp / "errors.txt").write_text(traceback.format_exc(), "utf8")
        sys.exit(1)


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--prepare-portable", action="store_true")
    actions.add_argument("--run-portable", action="store_true")
    objectives = parser.add_mutually_exclusive_group()
    objectives.add_argument("--task", type=int, choices=range(len(FILES)), default=0)
    objectives.add_argument("--goal", help="Final goal for two disposable copies")
    parser.add_argument("--inputs", nargs=2, type=Path, metavar=("FILE1", "FILE2"))
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--mode", choices=["serial", "parallel"], default="parallel")
    parser.add_argument("--exclude-trial", type=Path, action="append", default=[])
    parser.add_argument("--learn-from", type=Path)
    parser.add_argument("--memory-file", type=Path, help="Load and update private skill history on a portable run")
    parser.add_argument("--catalog", type=Path, help="Additional reviewed portable release metadata (JSON)")
    a = parser.parse_args()
    if (a.goal is None) != (a.inputs is None) or (a.goal is not None and not a.goal.strip()):
        parser.error("Supply --goal and two --inputs together")
    try:
        inputs = custom_sources(a.inputs) if a.goal else None
    except (ValueError, OSError) as err:
        parser.error(str(err))
    goal, names = (a.goal, list(inputs)) if inputs else (GOALS[a.task], FILES[a.task])
    if a.run_portable and a.output.exists():
        parser.error("Choose a new output directory")
    if a.memory_file:
        if not a.run_portable or a.memory_file.resolve().is_relative_to(a.output.resolve()):
            parser.error("--memory-file requires --run-portable and a path outside its output directory")
        try:
            memory = skillstore.load(a.memory_file)
        except (ValueError, OSError) as err:
            parser.error(str(err))
    root = a.root.resolve()
    (root / "packages").mkdir(parents=True, exist_ok=True)
    additional = json.loads(a.catalog.read_text("utf8")) if a.catalog else {}
    pool = ensemble.candidates(root / "packages", (), additional)

    def read(p):
        return json.loads((p / "trace.json").read_text("utf8"))

    excluded = set(k for p in a.exclude_trial for k in read(p)["software"].values())
    if not a.run_portable:
        available = {k: v for k, v in pool.items() if k not in excluded}
        if a.prepare_portable:
            job = dict(goal=goal, names=names)
            result = ensemble.prepare(root / "packages", available, [job])
        else:
            plan = ensemble.elect(available, goal, names)
            result = {k: pool[k] for choices in plan["choices"].values() for k in choices}
        print(json.dumps(result, indent=2))
        return
    if (
        sum(k not in excluded and ensemble.package(root / "packages", m).is_file() for k, m in pool.items())
        < 2
    ):
        parser.error("Prepare verified archives first")
    if not inputs and a.task < 2:
        sources(root)
    memo = ensemble.learn(read(a.learn_from)) if a.learn_from else {}
    if a.memory_file and any(memory.values()):
        # A supplied trace may already be in the history. Prefer aggregate counts for matching keys.
        caps = memo.setdefault("capabilities", {})
        for app, versions in memory["capabilities"].items():
            for version, extensions in versions.items():
                caps.setdefault(app, {}).setdefault(version, {}).update(extensions)
        memo.setdefault("skills", []).extend(memory["skills"])
    result = trial(root, a.output.resolve(), a.task, a.seed, a.mode, excluded, memo, additional, a.goal, inputs)
    if a.memory_file and (a.output / "trace.json").is_file():
        trace = read(a.output)
        lesson = {}
        if result.get("passed") and trace.get("passed") and not trace.get("errors"):
            try:
                lesson = ensemble.learn(trace)
            except (RuntimeError, ValueError, KeyError, TypeError):
                print("Lesson unavailable. Retaining capability counts only.", file=sys.stderr)
        skillstore.update(a.memory_file, trace, lesson)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__" and not (len(sys.argv) == 4 and sys.argv[1].startswith("FastDesk-")):
    main()
