"""Locate printed story circles in the user's original scans, independently of display rotation."""

import math
import re
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from story_ocr import recognize, windows


@dataclass
class Location:
    path: str
    x: float
    y: float
    crop: Image.Image
    number: str = ""


def circles(image):
    """Vote for a red circular rim around pale paper; ignore rectangular hazards and page arrows."""
    h = 760
    w = round(image.width * h / image.height)
    if not 40 <= w <= 3000:
        return
    r, g, b = np.asarray(image.resize((w, h)), dtype=np.int16).transpose(2, 0, 1)
    red = (r > 95) & (r > g + 65) & (r > b + 55) & (g < 112)
    paper = (r > 180) & (g > 138) & (r > b + 38)
    ys, xs = np.nonzero(red[:, :-24] & red[:, 24:] & ~red[:, 12:-12])
    xs += 12
    valid = (xs >= 18) & (xs < w-18) & (ys >= 18) & (ys < h-18)
    xs, ys = xs[valid], ys[valid]
    if not len(xs):
        return
    # The two red pixels above can be on a chord. Test nearby centres as well.
    mask = np.zeros((h, w), dtype=bool)
    for dy in range(-8, 9):
        mask[ys+dy, xs] = True
    mask[:17] = mask[-17:] = False
    ys, xs = np.nonzero(mask & ~red)
    best = np.zeros(len(xs), dtype=int)
    radii = np.zeros_like(best)
    angles = np.arange(32) * math.tau / 32
    for radius in (13, 14, 15, 12):
        score = np.zeros_like(best)
        for angle in angles:
            dx, dy = math.cos(angle), math.sin(angle)
            score += 2 * red[ys+round(dy*radius), xs+round(dx*radius)]
            score += paper[ys+round(dy*9), xs+round(dx*9)]
        radii[score > best] = radius
        best = np.maximum(best, score)
    found = []
    good = np.flatnonzero(best >= 75)
    for i in good[np.argsort(-best[good])]:
        x, y = int(xs[i]), int(ys[i])
        if any((x-a)**2 + (y-b)**2 < 24**2 for a, b, _ in found):
            continue
        if paper[y-7:y+8, x-7:x+8].mean() < .43:
            continue
        found.append((x, y, int(radii[i])))
    for x, y, radius in sorted(found, key=lambda p: (p[1], p[0])):
        yield (x+.5)/w, (y+.5)/h, radius/h


def locate(path):
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    for x, y, radius in circles(image):
        cx, cy, size = x*image.width, y*image.height, radius*image.height*1.35
        crop = image.crop((round(cx-size), round(cy-size), round(cx+size), round(cy+size)))
        yield Location(str(path), x, y, crop.resize((144, 144), Image.Resampling.LANCZOS))


def read_labels(process, items):
    """Guard digits stop OCR from reading an isolated 1 as a letter or dropping it."""
    strip = Image.new("L", (430, 92*len(items)), 255)
    draw = ImageDraw.Draw(strip)
    try:
        font = ImageFont.truetype("times.ttf", 54)
    except OSError:
        font = ImageFont.load_default(size=45)
    y, x = np.ogrid[-72:72, -72:72]
    for i, item in enumerate(items):
        r, g, _ = np.asarray(item.crop, dtype=np.int16).transpose(2, 0, 1)
        digits = np.clip((r-100)*4, 0, 255).astype(np.uint8)
        digits[(r-g > 60) | (x*x + y*y > 49**2) | (abs(y) > 27)] = 255
        tile = Image.fromarray(digits)
        tile = tile.crop(ImageOps.invert(tile).getbbox())
        top = i*92
        draw.text((80, top+13), "88", fill=0, font=font)
        strip.paste(tile, (138, top+46-tile.height//2))
        draw.text((140+tile.width, top+13), "88", fill=0, font=font)
    for row in recognize(process, strip):
        index = row["y"] // 92
        match = re.fullmatch(r"88([1-9][0-9]{0,3})88", "".join(row["t"].split()))
        if match and 0 <= index < len(items):
            items[index].number = match[1]


def scan_locations(paths, cancelled):
    items = []
    for path in paths:
        if cancelled():
            return []
        items.extend(locate(path))
    if items and not cancelled():
        with windows("ocr") as process:
            try:
                for start in range(0, len(items), 24):
                    if cancelled():
                        return []
                    read_labels(process, items[start:start+24])
            finally:
                if process.poll() is None:
                    process.terminate()
    return items
