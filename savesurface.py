"""Handle an image Save As with a separate, format-only prompt."""

import os
import re
import tempfile
import time
from pathlib import Path

import win32file
import win32gui as gui

import proof
import relay
import roam
import seek


def _format_button(rows, labels, suffix):
    """Accept a format chooser, never a generic confirmation or an overwrite."""
    allowed = {"format", "格式", suffix.casefold(), "ok", "确定", "cancel", "取消"}
    words = [s.strip().casefold() for s in labels]
    texts = [r["name"].strip().casefold() for r in rows if r["kind"] == "Text"]
    buttons = [r for r in rows if r["kind"] == "Button" and r["enabled"]]
    ok = [r for r in buttons if r["name"].casefold() in ("ok", "确定")]
    if any(b["name"].casefold() not in ("ok", "确定", "cancel", "取消", "close", "关闭") for b in buttons):
        raise ValueError("Unexpected format action")
    if (texts not in (["format"], ["格式"]) or words.count(suffix.casefold()) != 1
            or texts[0] not in words or not set(words) <= allowed
            or any(r["kind"] in ("Edit", "Document", "CheckBox", "RadioButton") or r.get("write") for r in rows)
            or len(ok) != 1 or not any(r["name"].casefold() in ("cancel", "取消") for r in buttons)):
        raise ValueError("Ambiguous image format prompt")
    return ok[0]


def _output(requested):
    """The selected extension can be appended to the full file name."""
    folder = requested.parent
    if folder.resolve() != folder or folder.is_junction() or folder.is_symlink():
        raise ValueError("Changed export directory")
    files = list(folder.iterdir())
    names = (requested.name, requested.name + requested.suffix)
    if (len(files) != 1 or files[0].name not in names or files[0].resolve() != files[0]
            or not files[0].is_file() or files[0].is_symlink() or files[0].stat().st_nlink != 1):
        raise ValueError("Ambiguous image export")
    return files[0]


def _writer_closed(path):
    """An editor may re-enable its window while its encoder is still writing."""
    try:
        handle = win32file.CreateFile(str(path), win32file.GENERIC_READ, win32file.FILE_SHARE_READ,
                                      None, win32file.OPEN_EXISTING, win32file.FILE_FLAG_OPEN_REPARSE_POINT, None)
    except win32file.error as exc:
        if exc.winerror in (2, 32, 33):
            return False
        raise
    handle.Close()
    return True


def resume_picker(app, bridge, path, picker, log):
    """Save can open a picker instead of writing in place. Avoid overwriting an existing name."""
    name = app[0]
    ops = log.get("audit", {}).get("images", {}).get(name)
    events = log.get("steps", {}).get(name, [])
    if not ops or not events or events[-1].get("matched") != "visual":
        return False
    event = events[-1]
    start = max((i + 1 for i, step in enumerate(events) if step.get("editor")), default=0)
    if (not event.get("commit") or event.get("predicted", {}).get("before") != "target"
            or not any(step.get("preview_verified") for step in events[start:-1])):
        raise ValueError("Unverified image save")
    export(app, bridge, path, ops, event, None, picker=picker)
    event["resumed_save"] = True
    return True


def export(app, bridge, path, ops, event, trigger, *, picker=None):
    """Use an isolated destination after a live, verified canvas edit."""
    import ensemble as e

    roam.private_desktop()
    name, proc, root = app
    path = Path(path)
    source = path.parent.parent / "inputs" / name
    if (name != path.name or not path.is_absolute() or path.parent.name != "delivery"
            or path.suffix.lower() not in e.RASTER or not ops or source.resolve() != source):
        raise ValueError("Unbound image copy")
    digest = relay.digest(source)

    def unchanged():
        if (path.resolve() != path or source.resolve() != source or path.stat().st_nlink != 1
                or source.stat().st_nlink != 1 or relay.digest(path) != digest or relay.digest(source) != digest):
            raise ValueError("Changed image binding")

    def owned(w):
        relay.active(proc, w)
        if (w == root or gui.GetWindow(w, 4) != root or roam.pid(root) != proc.pid
                or gui.IsWindowEnabled(root) or not gui.IsWindowEnabled(w) or e.target(proc, root) != w):
            raise ValueError("Unbound image save dialog")

    def popup(previous):
        slow_picker = previous == root and event.get("preview_verified")
        started = time.monotonic()
        idle = slow_picker and event.get("method") == "toolbar" and gui.IsWindowEnabled(root)
        for attempt in range(120 if slow_picker else 50):
            time.sleep(.07)
            if proc.poll() is not None:
                break
            available = roam.handles(proc)
            idle = idle and available == [root] and gui.IsWindowEnabled(root)
            if idle and attempt in (10, 35):
                # A repaint can dispatch a pending Save. Observe the owner again on the next poll.
                unchanged()
                relay.active(proc, root)
                preview = roam.render(proc, root)
                event["save_observations"] = event.get("save_observations", 0) + 1
                if gui.IsWindowEnabled(root) and not e.picture_bound(source, preview, ops):
                    raise ValueError("Changed image preview")
                continue
            if idle and attempt == 42:
                unchanged()
                relay.active(proc, root)
                event["retried_save"] = True
                trigger()
                continue
            windows = [w for w in available if w not in (root, previous) and gui.GetWindow(w, 4) == root]
            if len(windows) == 1 and not gui.IsWindowEnabled(root):
                owned(windows[0])
                if slow_picker:
                    event["picker_wait_ms"] = round((time.monotonic() - started) * 1000)
                return windows[0]
        raise ValueError("Missing image save dialog")

    unchanged()
    if picker is None:
        relay.active(proc, root)
        if e.target(proc, root) != root:
            raise ValueError("Unexpected active popup")
    else:
        owned(picker)
        if gui.GetClassName(picker) != "#32770":
            raise ValueError("Unexpected save window")
    if not e.picture_bound(source, roam.render(proc, root), ops):
        # A native modal can cover the canvas between the verified transform and file picker.
        # Recheck the same owned picker. Only a fresh, independently checked export may be committed.
        if (picker is None or event.get("method") != "canvas_context" or not event.get("preview_verified")
                or event.get("preview_ops") != ops):
            raise ValueError("Changed image preview")
        owned(picker)
        unchanged()
        time.sleep(.12)
        if not e.picture_bound(source, roam.render(proc, root), ops):
            event["preview_obscured"] = True
    if picker is None:
        trigger()
        h = popup(root)
    else:
        h = picker
    def confirm_format(h):
        if event.get("format_prompt"):
            raise ValueError("Repeated image format confirmation")
        owned(h)
        frame = roam.render(proc, h)
        rows = bridge.call(h)["rows"]
        button = _format_button(rows, [label for label, _, _ in e.ocr(frame)], path.suffix)
        owned(h)
        unchanged()
        if e.frame_delta(frame, roam.render(proc, h)):
            raise ValueError("Changed image format prompt")
        e.point(proc, h, *seek.center(h, button))
        event.update(format_verified=path.suffix, format_prompt=True)

    if gui.GetClassName(h) != "#32770":
        confirm_format(h)
        h = popup(h)
    time.sleep(.2)
    owned(h)
    title = gui.GetWindowText(h)
    explicit = re.fullmatch(r"(?i)(?:(?:quick )?export|快速导出|导出)\s+\.?"+re.escape(path.suffix[1:]), title)
    if gui.GetClassName(h) != "#32770" or not (explicit or re.fullmatch(
            r"(?i)(?:[\w .-]+ )?(?:save(?: as| image)?|export(?: image)?|exportar imagem|另存为|保存(?:图像)?|导出|別形式で保存|名前を付けて保存)", title)):
        raise ValueError("Unexpected image file picker")
    controls = roam.children(h)
    field = roam.file_edit(h, controls)
    buttons = [b for b, kind, num, _ in controls if kind == "Button" and num == 1 and gui.IsWindowEnabled(b)
               and seek.label(gui.GetWindowText(b)) in ("save", "保存", "export", "导出", "salvar", "exportar")]
    if not field or len(buttons) != 1 or not gui.IsChild(h, field) or roam.pid(field) != proc.pid:
        raise ValueError("Ambiguous image destination")
    if explicit or picker is not None:
        initial = relay.native.read_value(field, 512)
        if (explicit or initial) and Path(initial).name.casefold() != name.casefold():
            raise ValueError("Ambiguous export name")
        if initial:
            event["format_verified"] = path.suffix
    with tempfile.TemporaryDirectory(dir=path.parent.parent) as folder:
        staged = Path(folder) / name
        roam.replace(field, str(staged))
        owned(h)
        unchanged()
        if (not gui.IsChild(h, buttons[0]) or roam.pid(buttons[0]) != proc.pid or not gui.IsWindowEnabled(buttons[0])
                or not gui.IsChild(h, field) or relay.native.read_value(field, 512) != str(staged)
                or staged.resolve() != staged or any(staged.parent.iterdir())):
            raise ValueError("Unconfirmed image export path")
        event["export_path_verified"] = True
        gui.PostMessage(buttons[0], 245, 0, 0)
        followup = None
        for _ in range(55):
            time.sleep(.08)
            if not gui.IsWindowVisible(h) and not gui.IsWindowEnabled(root):
                try:
                    current = e.target(proc, root)
                except ValueError as exc:
                    if str(exc) != "No active editor":
                        raise
                    continue
                if current not in (root, h, followup) and gui.IsWindowEnabled(current):
                    confirm_format(current)
                    event["resumed_after_format"] = True
                    followup = current
                    continue
            if (gui.IsWindowEnabled(root) and not gui.IsWindowVisible(h)
                    and (staged.is_file() or staged.with_name(name + path.suffix).is_file())
                    and _writer_closed(_output(staged))):
                break
        else:
            raise ValueError("Incomplete image export")
        if followup is not None and (gui.IsWindowVisible(followup) or e.target(proc, root) != root):
            raise ValueError("Unresolved image format confirmation")
        output = _output(staged)
        if event.get("preview_obscured") or followup is not None:
            for _ in range(6):
                relay.active(proc, root)
                if gui.IsWindowEnabled(root) and e.picture_bound(source, roam.render(proc, root), ops):
                    event["preview_restored"] = True
                    break
                time.sleep(.1)
            else:
                raise ValueError("Missing post-dialog preview")
        if not e.completed_save(proof.image_matches, source, output, ops) or output != _output(staged):
            raise ValueError("Unexpected exported pixels")
        unchanged()
        os.replace(output, path)
        event.update(export_verified=True, appended_extension=output != staged,
                     staged=True, written=True, saved_digest=relay.digest(path))
