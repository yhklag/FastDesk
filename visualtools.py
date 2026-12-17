"""Local inspection of owner-drawn tool groups and swatches."""

import base64
import hashlib
import io
import json
from itertools import groupby

from PIL import Image, ImageDraw

import planner
import vision


def groups(frame, boxes):
    for x, y, w, h in sorted(set(map(tuple, boxes))):
        if not (50 <= w <= 240 and h > frame.height * 0.55 and 0 <= x <= frame.width - w):
            continue
        tiles = sorted(
            {
                (a, b, s, d)
                for a, b, s, d in boxes
                if 18 <= s == d <= 72 and x <= a <= x + w - s and y <= b <= y + h - d
            },
            key=lambda t: (t[1], t[0]),
        )
        if len(tiles) >= 4:
            yield (x, y, w, h), tiles


def drawing_tiles(frame, group):
    (x, y, w, h), tiles = group
    strip = frame.crop((x, y, x + w, y + h)).resize((3 * w, 3 * h))
    for line in vision.recognize(strip)["lines"]:
        if line["score"] < 0.93 or line["text"].strip().lower() not in (
            "绘图",
            "画图",
            "绘画",
            "绘制",
            "drawing",
            "paint",
            "draw",
            "painting",
        ):
            continue
        bottom = y + max(p[1] for p in line["box"]) / 3
        row = [t for t in tiles if -1 <= t[1] - bottom < t[2] / 2]
        if row:
            return [t for t in tiles if t[1] in (row[0][1], row[0][1] + row[0][2])][:10]
    return []


def identify(frame, tiles, known):
    if not tiles:
        return {}
    sheet = Image.new("RGB", (128 * min(4, len(tiles)), 148 * ((len(tiles) + 3) // 4)), "white")
    draw = ImageDraw.Draw(sheet)
    for i, (x, y, w, h) in enumerate(tiles):
        a, b = (i % 4) * 128, (i // 4) * 148
        sheet.paste(frame.crop((x, y, x + w, y + h)).resize((110, 110)), (a + 9, b + 4))
        draw.text((a + 55, b + 115), str(i + 1), "black", font_size=26)
    digest = hashlib.sha256(sheet.tobytes()).hexdigest()
    if digest in known:
        choice = known[digest]
    else:
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        with planner.private_server() as (_, port):
            response = planner.request(
                port,
                "generate",
                {
                    "model": planner.MODEL,
                    "stream": False,
                    "format": "json",
                    "think": False,
                    "images": [base64.b64encode(buf.getvalue()).decode("ascii")],
                    "raw": True,
                    "prompt": '<|im_start|>user\n[img-0]Which numbered icon is a sharpened pencil? Which is a paint brush? Return JSON {"pencil":number,"brush":number}. Use the printed integer under each icon. Use 0 if absent or uncertain.<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n',
                    "options": {"temperature": 0, "num_predict": 50},
                },
            )
        choice = json.loads(response["response"])
    out = {}
    for name in ("pencil", "brush"):
        n = choice.get(name)
        if type(n) is int and 0 < n <= len(tiles):
            x, y, w, h = tiles[n - 1]
            out[name] = (x + w // 2, y + h // 2)
    if len(set(out.values())) != len(out):
        return {}
    known[digest] = {k: choice[k] for k in out}
    return out


def swatches(frame, boxes):
    # Require a row of regularly sized, flat color cells. Hit the interior only.
    for x, y, w, h in boxes:
        if not (
            8 <= h <= 38
            and w >= 6 * h
            and x >= 0
            and y >= 0
            and x + w <= frame.width
            and y + h <= frame.height
        ):
            continue
        strip = frame.crop((x, y, x + w, y + h)).convert("RGB")
        cells = []
        start = 0
        for rgb, run in groupby(strip.getpixel((i, h // 2)) for i in range(w)):
            length = len(list(run))
            mid = start + length // 2
            if (
                0.4 * h <= length <= 1.6 * h
                and strip.getpixel((mid, h // 3)) == strip.getpixel((mid, 2 * h // 3)) == rgb
            ):
                cells.append((rgb, (x + mid, y + h // 2)))
            start += length
        if len(set(c for c, p in cells)) >= 6 and sum(max(c) - min(c) > 55 for c, p in cells) >= 3:
            return {"#%02x%02x%02x" % c: p for c, p in cells}
    return {}
