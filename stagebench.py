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

GOALS = [
    "交付短片粗剪工程与配音母带。cut.mlt 是开放交换格式的多轨工程。去掉最上方视频轨道上的片段，保留该空轨、其他视频素材和全部独立音轨及起点。voice.wav 需要将整段声音按时间倒放，保持声道、采样率与时长。若原工程视频轨比音频轨多，再把配音峰值降低。按原文件格式覆盖交付副本。",
    "交付音乐排练版和配套的声音线索。score.mid 是多轨演奏记录，去掉其中第一条有音符的乐器轨的全部音符，其余乐器的音高和节奏保持不变。cue.wav 若原演奏有两条以上的发声轨则整段倒放，否则只保留后半段，再做淡入。按原格式更新两个交付副本。",
    "交付演出调度表和串场词。rundown.tsv 是无表头、每行一条、带编号的舞台提示，从第一条到最后一条保持行内文字，整份次序完全倒过来。intro.txt 是逐条独立的播报段落，若原调度表中第一条为灯光提示就删去首段，否则删去末段。其余内容及标点不得改变。两个交付副本都原地更新。",
]
FILES = [["cut.mlt", "voice.wav"], ["score.mid", "cue.wav"], ["rundown.tsv", "intro.txt"]]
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


def make(root, out, task, seed):
    out.mkdir()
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


def trial(root, out, task, seed, mode, exclude=(), memory=None):
    out.mkdir()
    make(root, out / "inputs", task, seed)
    shutil.copytree(out / "inputs", out / "delivery")
    x = dict(
        cache=str(root / "packages"),
        work=str(out / "delivery"),
        exclude=list(exclude),
        goal=GOALS[task],
        names=FILES[task],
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
    )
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
    with planner.private_server() as (p, port):
        t = ensemble.run(scope, x, port)
    t["total_ms"] = seek.ms(start)
    try:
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
    parser.add_argument("--task", type=int, choices=range(3), default=0)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--mode", choices=["serial", "parallel"], default="parallel")
    parser.add_argument("--exclude-trial", type=Path, action="append", default=[])
    parser.add_argument("--learn-from", type=Path)
    a = parser.parse_args()
    root = a.root.resolve()
    (root / "packages").mkdir(parents=True, exist_ok=True)
    pool = ensemble.catalog(root / "packages")

    def read(p):
        return json.loads((p / "trace.json").read_text("utf8"))

    excluded = set(k for p in a.exclude_trial for k in read(p)["software"].values())
    if not a.run_portable:
        plan = ensemble.elect(
            {k: v for k, v in pool.items() if k not in excluded}, GOALS[a.task], FILES[a.task]
        )
        packages = {k: pool[k] for choices in plan["choices"].values() for k in choices}
        print(json.dumps(packages, indent=2))
        if a.prepare_portable:
            for name, meta in packages.items():
                dest = ensemble.package(root / "packages", meta)
                if dest.exists():
                    if digest(dest) != meta["digest"]:
                        raise ValueError("Changed archive")
                    continue
                try:
                    data = discovery.download_parts(meta["url"].split("#")[0], 260 << 20)
                except Exception as exc:
                    print(name, type(exc).__name__, file=sys.stderr)
                    continue
                if hashlib.sha256(data).hexdigest() != meta["digest"]:
                    raise ValueError("Archive hash mismatch")
                with dest.open("xb") as f:
                    f.write(data)
        return
    if (
        sum(k not in excluded and ensemble.package(root / "packages", m).is_file() for k, m in pool.items())
        < 2
    ):
        parser.error("Prepare verified archives first")
    if a.task != 2:
        sources(root)
    memo = ensemble.learn(read(a.learn_from)) if a.learn_from else {}
    print(
        json.dumps(
            trial(root, a.output.resolve(), a.task, a.seed, a.mode, excluded, memo),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__" and not (len(sys.argv) == 4 and sys.argv[1].startswith("FastDesk-")):
    main()
