"""Opt-in, bounded hints. No window titles, data values, coordinates or executable commands."""
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

import adaptive


def token(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


class Hints:
    def __init__(self, enabled):
        folder = Path(os.environ.get("FASTDESK_MEMORY_DIR") or adaptive.SAVED / "experience")
        self.path = folder / "hints-v1.json" if enabled else None
        self.entries = {}
        if self.path is None:
            return
        # Windows can expand an 8.3 alias without redirecting the directory.
        if ".." in self.path.parts:
            raise ValueError("Unsafe experience path")
        self.path = self.path.absolute()
        for part in [*reversed(self.path.parents), self.path]:
            try:
                attrs = part.lstat().st_file_attributes
            except FileNotFoundError:
                continue
            if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Unsafe experience path")
        self.path = self.path.resolve()
        if self.path.exists():
            if self.path.stat().st_size > 163840:
                raise ValueError("Experience file too large")
            data = json.loads(self.path.read_text("utf-8"))
            if not isinstance(data, dict) or len(data) > 128:
                raise ValueError("Invalid experience file")
            for k, items in data.items():
                if (not isinstance(items, list) or len(items) > 16 or
                        any(not isinstance(h, str) or not re.fullmatch("[0-9a-f]{64}", h)
                            for h in [k, *items])):
                    raise ValueError("Invalid experience entry")
            self.entries = data

    def get(self, *key):
        return set(self.entries.get(token(*key), []))

    def put(self, key, values):
        if self.path is None or not values:
            return
        digest = token(*key)
        self.entries.pop(digest, None)
        self.entries[digest] = sorted(set(values))[:16]
        if len(self.entries) > 128:
            self.entries.pop(next(iter(self.entries)))

    def save(self):
        if self.path is None or not self.entries:
            return
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as f:
            json.dump(self.entries, f, separators=(",", ":"))
        try:
            os.replace(f.name, self.path)
        finally:
            if os.path.exists(f.name):
                os.unlink(f.name)
