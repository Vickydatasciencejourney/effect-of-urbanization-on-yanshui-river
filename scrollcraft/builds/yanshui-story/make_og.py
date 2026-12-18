"""Draw dashboard/og.png, the 1200 x 630 picture shown when the site link is shared.

It uses the 2020 built-up map and the basin outline from docs/data, so the picture is real data.

    .venv/bin/python scrollcraft/builds/yanshui-story/make_og.py
"""

import base64
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "docs" / "data"
OUT = ROOT / "dashboard" / "og.png"
FONTS = Path("/System/Library/Fonts/Supplemental")

NIGHT, LAND, BUILT, INK, SOFT = (11, 21, 19), (22, 41, 36), (232, 104, 60), (230, 238, 234), (163, 182, 174)
COLS, ROWS, WEST, NORTH, STEP = 201, 151, 120.06, 23.18, 0.002


def main():
    overlays = json.loads((DATA / "overlays.json").read_text(encoding="utf-8"))
    ring = json.loads((DATA / "basin_outline.json").read_text(encoding="utf-8"))["features"][0]["geometry"]["coordinates"][0]
    share = np.frombuffer(base64.b64decode(overlays["built_up"]["2020"]), dtype="u1").reshape(ROWS, COLS).astype(float)
    share[share == 255] = 0

    # Map at 3.4 px per square, longitude squeezed by cos(23 degrees).
    width, height = round(COLS * 3.4 * 0.92), round(ROWS * 3.4)
    outline = [((lon - WEST) / STEP * width / COLS, (NORTH - lat) / STEP * height / ROWS) for lon, lat in ring]
    inside = Image.new("L", (width, height), 0)
    ImageDraw.Draw(inside).polygon(outline, fill=255)
    weight = np.clip(share / 60, 0, 1)
    weight = np.array(Image.fromarray((weight * 255).astype("u1")).resize((width, height), Image.BILINEAR)) / 255
    mask = np.array(inside) / 255
    weight = weight * (0.35 + 0.65 * mask)
    base = np.where(mask[..., None] > 0, LAND, NIGHT)
    pixels = base + (np.array(BUILT) - base) * weight[..., None]
    map_image = Image.fromarray(pixels.astype("u1"), "RGB")
    ImageDraw.Draw(map_image).line(outline + outline[:1], fill=INK, width=3)

    card = Image.new("RGB", (1200, 630), NIGHT)
    card.paste(map_image.filter(ImageFilter.SMOOTH), (1200 - width - 20, (630 - height) // 2))
    draw = ImageDraw.Draw(card)
    title = ImageFont.truetype(str(FONTS / "Georgia.ttf"), 66)
    italic = ImageFont.truetype(str(FONTS / "Georgia Italic.ttf"), 66)
    small = ImageFont.truetype(str(FONTS / "Georgia.ttf"), 26)
    draw.text((64, 70), "Tainan, Taiwan · 1975 to 2025", font=small, fill=SOFT)
    draw.text((64, 150), "Tainan's city", font=title, fill=INK)
    draw.text((64, 228), "doubled. What did", font=title, fill=INK)
    draw.text((64, 306), "the", font=title, fill=INK)
    draw.text((64 + draw.textlength("the ", font=title), 306), "Yanshui River", font=italic, fill=(103, 211, 169))
    draw.text((64, 384), "do?", font=title, fill=INK)
    draw.text((64, 520), "Built-up land in 2020, from satellite maps", font=small, fill=SOFT)
    draw.rectangle((64, 503, 88, 511), fill=BUILT)
    card.save(OUT, optimize=True)
    print(OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
