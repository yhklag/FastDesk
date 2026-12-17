"""Offline regression checks. Never launch an app or request a model."""

import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import discovery
import seek


class Response(io.BytesIO):
    def __init__(self, data, offset, total):
        super().__init__(data)
        self.status = 206
        self.url = "https://example.org/archive.zip"
        self.headers = {"Content-Range": f"bytes {offset}-{len(data)+offset-1}/{total}"}


class DesktopTests(TestCase):
    def test_parts_order_and_length(self):
        payload = b"A" * (1 << 20) + b"B" * 872

        def serve(req, timeout):
            start, end = map(int, req.get_header("Range").removeprefix("bytes=").split("-"))
            return Response(payload[start : end + 1], start, len(payload))

        with patch.object(discovery.urllib.request, "urlopen", serve):
            self.assertEqual(discovery.download_parts("https://example.org/a.zip", len(payload)), payload)
            with self.assertRaises(ValueError):
                discovery.download_parts("https://example.org/a.zip", 99)

    def test_reject_inconsistent_range(self):
        with patch.object(discovery.urllib.request, "urlopen", return_value=Response(b"abc", 1, 4)):
            with self.assertRaises(ValueError):
                discovery.download_parts("https://example.org/a.zip", 99)

    def test_versioned_name_must_be_unique_and_match(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, names in enumerate(
                [["Desk-2.9-64.exe"], ["Desk-3.exe"], ["Desk-2.9-64.exe", "Desk-2.9.exe"]]
            ):
                data = io.BytesIO()
                with ZipFile(data, "w") as z:
                    for n in names:
                        z.writestr(n, b"not executable")
                digest = hashlib.sha256(data.getvalue()).hexdigest()
                (root / (digest + ".zip")).write_bytes(data.getvalue())
                info = dict(digest=digest, exe="Desk.exe", version="2.9")
                if not i:
                    self.assertEqual(discovery.materialize(root, info, root / str(i)).name, names[0])
                else:
                    with self.assertRaises(ValueError):
                        discovery.materialize(root, info, root / str(i))

    def test_nested_custom_text_area_requires_unique_bounds(self):
        box = dict(kind="Custom", enabled=True, write=False, box=[0, 0, 100, 100])
        pane = dict(box, box=[0, 20, 100, 80])
        d = dict(rows=[box, box, pane], size=[100, 100])
        self.assertIsNone(seek.editor_row(d))
        d["rows"].append(dict(kind="Text", name="Ln: 8 Col: 4"))
        self.assertEqual(seek.editor_row(d), pane)
        d["rows"].append(dict(box, box=[0, 0, 80, 70]))
        self.assertIsNone(seek.editor_row(d))

    def test_table_drops_list_wrappers_and_status_strip(self):
        rows = [
            dict(kind="Text", box=[j * 30, i * 17, 26, 14], name=str(i * 4 + j))
            for i in range(4)
            for j in range(4)
        ]
        rows.append(dict(kind="ListItem", name="duplicate row", box=[0, 0, 120, 14]))
        rows.extend(dict(kind="Text", name="noise", box=[i * 25, 100, 22, 12]) for i in range(3))
        clean = seek.table_rows(dict(rows=rows))
        self.assertEqual(len(clean), 4)
        self.assertEqual(clean[0], ["0", "1", "2", "3"])

    def test_wrong_window_does_not_receive_text(self):
        with patch.object(seek.roam, "pid", return_value=0), patch.object(seek.native, "send") as sent:
            with self.assertRaises(ValueError):
                seek.act(
                    seek.SimpleNamespace(pid=42), 1, None, ("document", 8, "body"), "abc", Path("out.txt"), {}
                )
            sent.assert_not_called()

    def test_never_bind_unverified_experience(self):
        self.assertEqual(seek.learn(dict(passed=False)), {})
        self.assertFalse(seek.allowed("Open"))
        self.assertFalse(seek.allowed("Save"))
        self.assertFalse(seek.allowed("Print"))

    def test_rebind_late_menu_on_a_different_toolkit(self):
        t = dict(
            moves=[
                ["menu", "File > Save As", "", ".txt"],
                ["destination", "file name", "$output", ".txt"],
                ["confirm", "save", "", ".txt"],
            ]
        )
        current = {"x": ("popup", {}, "File")}
        self.assertFalse(seek.rebind(t, False, current, {}, [], ".txt"))
        state = dict(edited=True)
        self.assertFalse(seek.rebind(t, False, current, state, [], ".csv"))
        self.assertEqual(seek.rebind(t, False, current, state, [], ".txt"), [["x", ""]])
        current["x"] = ("popup", {}, "Save As ...")
        self.assertEqual(seek.rebind(t, False, current, state, [], ".txt"), [["x", ""]])
        current["y"] = current["x"]
        self.assertFalse(seek.rebind(t, False, current, state, [], ".txt"))
        dialog = {"t": ("destination", 12, "file name"), "b": ("confirm", 13, "save")}
        self.assertEqual(
            seek.rebind(t, False, dialog, dict(edited=True, saving=True), [], ".txt"),
            [["t", "$output"], ["b", ""]],
        )

    def test_resolve_conflicting_drafts_from_visible_evidence(self):
        def reply(prompt, data, _):
            if "drafts" in data:
                return {"content": "correct"}
            if prompt == seek.ASK:
                return {"content": "wrong", "actions": []}
            return {"content": "correct"}

        trace = {"calls": 0}
        with patch.object(discovery, "decide", reply):
            _, value = seek.checked_plan({"sources": {"e": "observation"}, "goal": "task"}, trace)
        self.assertEqual(value, "correct")
        self.assertEqual(trace["calls"], 3)
