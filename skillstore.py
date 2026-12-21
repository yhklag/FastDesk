"""Opt-in local history. Store aggregate outcomes and reviewed abstractions only."""

import json
import os
import re
import tempfile
from pathlib import Path


_FORMAT = "fastdesk-skills-v1"
_COUNTS = ("bound", "unbound", "written", "failed", "uncertain")


_CAUSES = {
    "format": r"rejected file|unsupported|read.only",
    "startup": r"no editor window|already running|archive|missing runtime",
    "binding": r"binding|unbound|active editor|focus|stale window|another path|stale child|foreign child",
    "selection": r"selection|trial edit|buffer",
    "effect": r"canvas|pixels|samples|content transformation|unconfirmed edit",
    "commit": r"readback|mismatch|unexpected text|save|destination",
    "navigation": r"step budget|repeated|progress|grounded|modal",
    "wrong_type": r"incompatible file picker",
}


def failure_cause(error):
    return next((k for k, rx in _CAUSES.items() if re.search(rx, str(error), re.I)), "other")


TECHNIQUES = {"soft_break", "layout_keys", "plain_text", "menu_undo", "samples_verified", "tree_checkpoint", "buffer_probe", "wide_pcm",
              "clock_44100", "clock_48000", "clock_96000", "menu_preview", "verified_menu", "native_buffer",
              "context_export", "missed_menu", "missed_surface", "preview_blocked", "import_pending",
              "missing_picker", "buffer_unsaved", "read_denied", "document_buffer", "canvas_panel", "clip_render",
              "lost_after_save", "shortcut_rejected", "value_ignored", "range_rejected", "save_notice", "visual_menu", "native_canvas",
              "pixel_survey", "survey_gap", "saved_gap", "caption_cycle", "native_submenu", "inline_export", "picker_buffer", "numeric_pcm", "menu_cycle", "path_only", "runtime_missing",
              "target_preview", "text_range", "canvas_preview", "editor_deadline", "audio_route", "file_drop", "raster_toolbar"}


def _count(counts, key):
    evidence = counts.setdefault("evidence", {})
    evidence[key] = evidence.get(key, 0) + 1


def _safe_rule(rule):
    # Refuse filenames, paths, numbers, coordinates and literal quoted content.
    return (isinstance(rule, str) and 1 <= len(rule.strip()) <= 145
            and not re.search(r'[\d\\/@=:"\x00-\x1f“”]|\.\w', rule))


def _valid(skills, caps):
    if not isinstance(skills, list) or len(skills) > 24 or not isinstance(caps, dict):
        return False
    for app, versions in caps.items():
        if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,120}", app) or not isinstance(versions, dict):
            return False
        for extensions in versions.values():
            if not isinstance(extensions, dict):
                return False
            for suffix, counts in extensions.items():
                if not re.fullmatch(r"\.\w{1,16}", suffix) or not isinstance(counts, dict):
                    return False
                if set(counts) - {"evidence"} != set(_COUNTS):
                    return False
                evidence = counts.get("evidence", {})
                if not isinstance(evidence, dict) or set(evidence) - set(_CAUSES) - {"other"} - TECHNIQUES:
                    return False
                if any(type(n) is not int or n < 0 for n in [*(counts[k] for k in _COUNTS), *evidence.values()]):
                    return False
    return all(isinstance(s, dict) and set(s) == {"origin", "rule"} and isinstance(s["origin"], str)
               and s["origin"] in caps and _safe_rule(s["rule"]) for s in skills)


def load(path):
    path = Path(path)
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError("Expected a private memory file")
    if not path.exists():
        return dict(skills=[], capabilities={})
    data = json.loads(path.read_text("utf8"))
    if not isinstance(data, dict) or data.get("format") != _FORMAT:
        raise ValueError("Unknown FastDesk memory format")
    if not _valid(data.get("skills"), data.get("capabilities")):
        raise ValueError("Invalid FastDesk memory")
    return dict(skills=data["skills"], capabilities=data["capabilities"])


def final_steps(steps):
    """Keep the final write and its preparation, never an earlier save or abandoned edit."""
    start = end = 0
    for i, event in enumerate(steps):
        if event.get("editor") or event.get("reset_copy"):
            start = i + int(bool(event.get("reset_copy")))
        if event.get("written") and i >= start:
            start, end = max(start, end), i + 1
    return [e for e in steps[start:end] if e.get("written") or receipt(e) != ""]


def _rejected(step):
    return (any(step.get(k) for k in ("mismatch", "unchanged", "reset_copy", "error"))
            or any(step.get(k) is False for k in ("verified", "pixels_verified", "samples_verified", "save_verified")))


def receipt(step):
    """Return a proven technique, an empty string for bad evidence, or None for unstructured edits."""
    if _rejected(step):
        return ""
    if step.get("method") == "document_buffer":
        ok = (step.get("source_verified") and step.get("buffer_verified") and step.get("verified")
              and step.get("stable_reads") == 2 and step.get("written")
              and (not step.get("dismissed_notice") or step.get("resumed_save")))
        return "document_buffer" if ok else ""
    if step.get("matched") == "pcm_raster":
        image = step.get("raster", {})
        if not isinstance(image, dict) or _rejected(image) or not image.get("pixels_verified"):
            return ""
        if not (step.get("samples_verified") and step.get("confirmed_audio") and step.get("raster_verified")
                and step.get("save_verified") and step.get("written") and step.get("raster_digest")
                and step["raster_digest"] == image.get("saved_digest")):
            return ""
    else:
        image = step
    if image.get("method") == "native_canvas":
        ok = (image.get("source_verified") and image.get("written") and image.get("pixels_verified")
              and image.get("predicted") and image["predicted"] == image.get("observed")
              and image.get("save_verified") and image.get("stable_reads") == 2 and image.get("saved_digest"))
        if image.get("save_dispatched"):
            visual = image.get("visual")
            if not image.get("disk_match") or not isinstance(visual, dict):
                return ""
            if visual.get("sampled_transition"):
                states = visual.get("saved_status")
                if not isinstance(states, list) or not states or visual.get("saved_verified") is not True:
                    return ""
                ok = ok and states[-1] == "target" and ("conflict" not in states or states[-2:] == ["target", "target"])
        return "native_canvas" if ok else ""
    return None


def from_trace(trace):
    """Build the same capability counts as file-backed learning without persisting a plan or labels."""
    memory = dict(skills=[], capabilities={})
    _record(memory, trace, {})
    if not _valid(memory["skills"], memory["capabilities"]):
        raise ValueError("Invalid FastDesk record")
    return memory


def _record(memory, trace, lesson):
    successful = set()
    failures = {(r["name"], r["editor"]): r["error"] for r in trace.get("runs", []) if r.get("editor") and r.get("error")}
    attempts = trace.get("attempts", [])
    last_bound = {(a["name"], a["id"]): i for i, a in enumerate(attempts) if a.get("bound")}
    for i, attempt in enumerate(attempts):
        name, app = attempt["name"], attempt["id"]
        version = str(attempt.get("version") or trace.get("versions", {}).get(app, ""))
        # A raster carrier is an observed PNG capability, not native WAV support.
        ext = Path(attempt.get("carrier") or name).suffix.lower()
        caps = memory["capabilities"].setdefault(app, {}).setdefault(version, {})
        counts = caps.setdefault(ext, dict.fromkeys(_COUNTS, 0))
        if not attempt.get("bound"):
            counts["unbound" if attempt.get("error") else "uncertain"] += 1
            if attempt.get("error"):
                cause = failure_cause(attempt["error"])
                _count(counts, cause)
                if attempt["error"] == "Missing runtime dependency at startup":
                    _count(counts, "runtime_missing")
                if str(attempt["error"]).startswith("Editor deadline"):
                    _count(counts, "editor_deadline")
                if attempt.get("import", {}).get("method") == "no unique open control":
                    _count(counts, "missing_picker")
                if cause == "binding" and attempt.get("import", {}).get("path_verified"):
                    _count(counts, "import_pending")
                    if attempt.get("surfaces"):
                        _count(counts, "path_only")
                if cause in ("binding", "startup") and attempt.get("signals"):
                    signals = attempt["signals"]
                    _count(counts, "missed_menu" if "menu" in signals else "missed_surface")
            continue
        counts["bound"] += 1
        opened = attempt.get("import", {})
        if opened.get("method") == "file drop" and opened.get("path_verified"):
            _count(counts, "file_drop")
        if i != last_bound[name, app]:
            counts["uncertain"] += 1
            continue
        final = trace.get("software", {}).get(name) == app
        events = trace.get("steps", {}).get(name, [])
        # A previous editor may have saved a wrong file before the switch.
        current = final_steps(events)
        begin = next((j for j, e in enumerate(events) if e.get("editor") == app), 0)
        for e in events[begin:]:
            if e.get("editor") and e["editor"] != app:
                break
            if e.get("format_rejected"):
                _count(counts, "wrong_type")
                break
        last = current[-1] if current else None
        written = final and last is not None and receipt(last) != ""
        if written and last.get("matched") == "pcm_raster":
            image = last.get("raster", {})
            written = (image.get("helper") == app and bool(attempt.get("carrier"))
                       and image.get("window") == attempt["carrier"])
        check = trace.get("checks", {}).get(name, {}).get("ok")
        exhausted = final and trace.get("errors", {}).get(name) == "Step budget exhausted"
        # An intermediate result is a lead for the next attempt, not a successful write.
        if not (written and check is True):
            first = next((r["id"] for r in attempts if r.get("bound") and r["name"] == name), None)
            segment = []
            owner = first
            for e in events:
                owner = e.get("editor") or owner
                if owner == app:
                    segment.append(e)
            reason = failures.get((name, app), "")
            end = segment[-1] if segment else {}
            if (attempt.get("helper") and attempt.get("carrier")
                    and attempt.get("error")):
                # A failed helper leaves its receipt on the run, apart from the main editor.
                matches = [r["raster"] for r in trace.get("runs", [])
                           if r.get("name") == name and r.get("error") == attempt["error"]
                           and isinstance(r.get("raster"), dict) and r["raster"].get("helper") == app
                           and r["raster"].get("window") == attempt["carrier"]]
                if len(matches) == 1:
                    reason, end = attempt["error"], matches[0]
            if (reason and end.get("method") == "native_canvas" and end.get("source_verified")
                    and end.get("save_dispatched") and not end.get("written")
                    and (end.get("disk_match") or reason == "Changed canvas after save")):
                counts["uncertain"] += 1
                visual = end.get("visual")
                if (reason == "Saved canvas feedback missing" and isinstance(visual, dict)
                        and visual.get("saved_status") in (["missing"] * 2, ["missing"] * 3)):
                    _count(counts, "saved_gap")
                continue
            if (reason == "Canvas survey unavailable" and end.get("method") == "native_canvas"
                    and end.get("source_verified") and not end.get("written")
                    and isinstance(end.get("visual"), dict) and end["visual"].get("survey_missing") is True
                    and isinstance(end.get("menu_feedback"), dict) and end["menu_feedback"].get("undo_after")
                    and end["menu_feedback"].get("dirty")):
                # No save was dispatched. A missing sensor reply does not disprove format support.
                counts["uncertain"] += 1
                _count(counts, "survey_gap")
                continue
            if (reason == "Saved output read access denied" and end.get("method") == "document_buffer"
                    and end.get("source_verified") and end.get("buffer_verified") and not end.get("written")
                    and end.get("read_exhausted") and end.get("read_denials")
                    and end.get("denied_phase") in ("initial", "notice", "confirm")):
                # The write outcome is unknown. Do not infer that this editor cannot edit the format.
                counts["uncertain"] += 1
                _count(counts, "read_denied")
                continue
            for e in segment:
                if e.get("method") != "document_buffer" or not e.get("source_verified"):
                    continue
                if e.get("range_rejected"):
                    _count(counts, "range_rejected")
                elif (e.get("buffer_verified") and e.get("reset_copy") and e.get("commands")
                        and "stale window" in reason):
                    _count(counts, "lost_after_save")
                elif (e.get("buffer_verified") and "ctrl+s" in e.get("actions", [])
                      and "saved content mismatch" in reason):
                    _count(counts, "shortcut_rejected")
                elif (not e.get("buffer_verified") and not e.get("range_input")
                      and "Unconfirmed value replacement" in reason):
                    _count(counts, "value_ignored")
            if any(e.get("visible") == "target" and e.get("before") != e.get("after")
                   and e.get("after") and not e.get("ineffective") for e in segment):
                _count(counts, "target_preview")
            if any(e.get("text_range") and e.get("source_verified") for e in segment):
                _count(counts, "text_range")
        if (name, app) in failures or (written and check is False) or exhausted:
            counts["failed"] += 1
            reason = failures.get((name, app), "step budget" if exhausted else "readback")
            _count(counts, failure_cause(reason))
            if "deadline" in reason:
                _count(counts, "editor_deadline")
            if "Repeated menu path" in reason:
                _count(counts, "menu_cycle")
            for e in events[begin:]:
                if e.get("editor") and e["editor"] != app:
                    break
                if e.get("buffer_verified") and not e.get("written"):
                    _count(counts, "buffer_unsaved")
                    break
                if e.get("preview_verified") and not e.get("pixels_verified"):
                    _count(counts, "preview_blocked")
                    break
        elif (final and last and check is True and name not in trace.get("errors", {})
              and not _rejected(last) and last.get("method") == "document_buffer"
              and last.get("source_verified") and last.get("buffer_verified")
              and opened.get("method") == "observed menu" and opened.get("path_verified")
              and "stable_reads" not in last and "verified" not in last and not last.get("dismissed_notice")):
            # Older traces can prove import into the buffer without proving a stable save.
            _count(counts, "picker_buffer")
            counts["uncertain"] += 1
        elif written and check is True and name not in trace.get("errors", {}):
            counts["written"] += 1
            technique = receipt(last)
            if technique == "document_buffer":
                if last.get("read_denials"):
                    _count(counts, "read_denied")
                if opened.get("method") == "observed menu" and opened.get("path_verified"):
                    _count(counts, "picker_buffer")
                if last.get("resumed_save"):
                    _count(counts, "save_notice")
                if last.get("menu_save"):
                    _count(counts, "visual_menu")
            if technique == "native_canvas":
                _count(counts, technique)
                visual = last.get("raster", last).get("visual") or {}
                if (isinstance(visual, dict) and visual.get("sampled_transition") is True
                        and visual.get("tracked") == 3 and isinstance(visual.get("pre_samples"), dict)
                        and visual["pre_samples"].get("state") == "source" and isinstance(visual.get("post_samples"), dict)
                        and visual["post_samples"].get("state") == "target"
                        and isinstance(visual["post_samples"].get("survey"), list)
                        and len(visual["post_samples"]["survey"]) == 6):
                    _count(counts, "pixel_survey")
                if (isinstance(visual, dict) and visual.get("cycle") is True
                        and visual.get("marker_removed") is True and visual.get("model") == "marked"
                        and not visual.get("learned")
                        and all(re.fullmatch(r"[0-9a-f]{16}", str(visual.get(k, ""))) for k in ("clean", "dirty", "final"))
                        and visual["dirty"] not in (visual["clean"], visual["final"])):
                    _count(counts, "caption_cycle")
            if any(e.get("raster", e).get("method") == "toolbar" and e.get("raster", e).get("pixels_verified")
                   for e in current):
                _count(counts, "raster_toolbar")
            if any(e.get("text_range") and e.get("buffer_verified") for e in current):
                _count(counts, "text_range")
            if any(e.get("method") == "canvas_preview" and e.get("history_verified") and e.get("pixels_verified")
                   for e in current):
                _count(counts, "canvas_preview")
            if any(e.get("matched") == "pcm_route" and e.get("samples_verified") for e in current):
                _count(counts, "audio_route")
            for method, proof in (("document_buffer", "buffer_verified"), ("canvas_panel", "pixels_verified"),
                                  ("clip render", "samples_verified")):
                if any(e.get("method") == method and e.get(proof) and e.get("written") for e in current):
                    _count(counts, method.replace(" ", "_"))
            for method in ("inline_export", "native_submenu"):
                if any(e.get("method") == method and e.get("preview_verified") and e.get("pixels_verified")
                       and e.get("written") for e in current):
                    _count(counts, method)
            if any(e.get("matched") == "numeric_pcm" and e.get("samples_verified") and e.get("written")
                   and e.get("arithmetic", {}).get("samples_verified") for e in current):
                _count(counts, "numeric_pcm")
            if any(e.get("method") == "canvas_context" and e.get("preview_verified") and e.get("pixels_verified")
                   and e.get("export_verified") for e in current):
                _count(counts, "context_export")
            if {"menu", "axes_menu"}.intersection(attempt.get("signals", [])) and any(
                    (e.get("native_passes") and e.get("samples_verified")) or
                    (e.get("preview_verified") and e.get("pixels_verified")) for e in current):
                _count(counts, "verified_menu")
            if "native_buffer" in attempt.get("signals", []) and attempt.get("probe", {}).get("control"):
                _count(counts, "native_buffer")
            for method in ("plain_text", "layout_keys"):
                if any(e.get("written") and e.get("verified") and e.get(method) for e in current):
                    _count(counts, method)
            if any(e.get("verified") and e.get("separator") == "shift+enter" for e in current):
                _count(counts, "soft_break")
            if (ext == ".wav" and last.get("samples_verified") and last.get("confirmed_audio")
                    and last.get("matched") != "pcm_raster"):
                _count(counts, "samples_verified")
                if (last.get("method") == "menu" and last.get("confirmed_audio")
                        and [r.get("feedback") for r in last.get("routes", [])] == last["confirmed_audio"]):
                    _count(counts, "menu_undo")
                rate = attempt.get("clock", {}).get("after", {}).get("rate")
                if rate in (44100, 48000, 96000) and any(
                    e.get("clock_restored", {}).get("before", {}).get("rate") == rate
                    and e.get("samples_verified") and e.get("export_verified") for e in current
                ):
                    _count(counts, f"clock_{rate}")
                if ext == ".wav" and attempt.get("promotion") and any(e.get("demotion") and e.get("samples_verified") for e in current):
                    _count(counts, "wide_pcm")
            if any(e.get("checkpoint_pixels") and e.get("pixels_verified") for e in current):
                _count(counts, "tree_checkpoint")
            if (any((e.get("menu_preview") or e.get("angle_trial")) and e.get("preview_verified")
                    for e in current)
                    and any(e.get("pixels_verified") for e in current)):
                _count(counts, "menu_preview")
            if attempt.get("probe", {}).get("trial") == "verified":
                _count(counts, "buffer_probe")
            successful.add(app)
        else:
            # Another input could have prevented this editor from even attempting a save.
            counts["uncertain"] += 1

    if trace.get("passed") is not True or trace.get("errors"):
        return
    for item in lesson.get("skills", []):
        origin, rule = item.get("origin"), item.get("rule")
        if origin not in successful or not _safe_rule(rule):
            continue
        skill = dict(origin=origin, rule=rule.strip())
        if skill not in memory["skills"]:
            memory["skills"].append(skill)
    memory["skills"] = memory["skills"][-24:]


def update(path, trace, lesson):
    """Merge one completed trial outside the worker and atomically publish its history."""
    path = Path(path)
    memory = load(path)
    _record(memory, trace, lesson)
    if not _valid(memory["skills"], memory["capabilities"]):
        raise ValueError("Invalid FastDesk record")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(dict(format=_FORMAT, **memory), ensure_ascii=False, indent=2), "utf8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return memory
