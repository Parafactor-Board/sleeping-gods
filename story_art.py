"""Original nautical artwork for the player window. No book or map files are needed."""

from functools import lru_cache
from math import cos, pi, sin
from random import Random

import numpy as np
from PIL import Image, ImageDraw


SEA = "#0d343b"
DEEP = "#092830"
TEAL = "#165660"
GOLD = "#edc47c"
PAPER = "#f8ecd0"
INK = "#233734"
COPPER = "#894221"


def compass(size):
    """Two-tone engraved compass rose, rendered large for smooth points."""
    image = Image.new("RGBA", (240, 240))
    draw = ImageDraw.Draw(image)

    def point(i, radius):
        return 120 + radius * sin(i*pi/32), 120 - radius * cos(i*pi/32)

    for radius, width in ((96, 4), (78, 2), (67, 2)):
        draw.ellipse((120-radius, 120-radius, 120+radius, 120+radius), outline=GOLD, width=width)
    for i in range(64):
        draw.line([point(i, 80 if i % 4 == 0 else 87), point(i, 96)], fill=GOLD, width=2)
    for i in range(0, 64, 8):
        tip = point(i, 74 if i % 16 else 119)
        for side, color in ((-1, "#ffe3a7"), (1, "#bd7a3e")):
            draw.polygon([(120, 120), tip, point(i + side*4, 29)], fill=color)
    draw.ellipse((106, 106, 134, 134), fill=SEA, outline=GOLD, width=4)
    return image.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=1)
def horizon():
    """Layered inks, cut-paper silhouettes and grain in the colours of the atlas."""
    rng = Random(29)
    stops = [0, 240, 440, 525, 526, 650, 800]
    colors = [(248, 236, 208), (245, 212, 160), (242, 170, 103), (255, 209, 131),
              (124, 198, 185), (48, 145, 143), (12, 69, 80)]
    ramp = np.array([np.interp(np.arange(800), stops, channel) for channel in zip(*colors)]).T
    image = Image.fromarray(ramp.astype("uint8")[:, None, :]).resize((1600, 800))
    d = ImageDraw.Draw(image, "RGBA")
    for radius, alpha in ((154, 24), (119, 50), (86, 240)):
        d.ellipse((1270-radius, 354-radius, 1270+radius, 354+radius), fill=(255, 244, 190, alpha))
    for _ in range(43):
        x, y = rng.randrange(1650), rng.randrange(170, 465)
        span = rng.randrange(50, 320)
        d.polygon([(x-span, y), (x-span*.5, y-6), (x-span*.32, y-15),
                   (x-span*.16, y-4), (x+span*.19, y)], fill=(255, 249, 212, rng.randrange(35, 95)))
    for _ in range(1350):
        x, y = rng.randrange(1600), rng.randrange(526, 800)
        color = (245, 239, 182, 100) if abs(x-1270) < (y-490)*.58 else (170, 236, 217, 60)
        d.line((x, y, x+rng.randrange(4, 57), y-1), fill=color, width=rng.randrange(1, 4))

    def coast(base, heights, ink, trees=False):
        ridge = []
        for x in range(0, 1601, 4):
            p = min(len(heights)-1.001, x*(len(heights)-1)/1600)
            i = int(p)
            y = base - heights[i]*(1-p+i) - heights[i+1]*(p-i)
            y += sin(x/31)*7 + sin(x/11)*4 + rng.uniform(-4, 4)
            if y >= base:
                if ridge:
                    d.polygon([(ridge[0][0], base), *ridge, (x, base)], fill=ink)
                    ridge.clear()
                continue
            ridge.append((x, y))
            if trees and base-y > 24 and rng.random() < .65:
                h = rng.randrange(16, 56)
                for j in range(3):
                    a, b = h*(.10 + j*.045), y-h+j*.28*h
                    d.polygon([(x, b), (x-a, b+h*.53), (x+a, b+h*.53)], fill=ink)
        if ridge:
            d.polygon([(ridge[0][0], base), *ridge, (1600, base)], fill=ink)

    coast(528, [191, 122, 184, 81, 56, 100, 7, 25, 9, 28, 87, 49, 28, 96, 156, 81, 175], "#9b9880")
    coast(535, [175, 69, 97, 42, 20, 60, -14, -48, 32, 12, 62, 106, 118], "#537b72")
    coast(552, [89, 38, 21, -55, -22, -35, -32, -62, -20, 35, 51, 96, 152], "#285952", True)
    for x, y, size in ((110, 270, 26), (171, 255, 19), (201, 300, 11),
                       (1183, 287, 23), (1212, 312, 15), (1491, 215, 18), (1458, 243, 10)):
        d.line([(x-size, y-5), (x-size*.4, y-4), (x, y+4), (x+size*.5, y-7),
                (x+size, y-9)], fill="#354849", width=3, joint="curve")

    # Beacon and near headland.
    dark, red, light = "#143e40", "#a64429", "#fee3ae"
    d.polygon([(1322, 515), (1333, 371), (1360, 371), (1374, 515)], fill=light, outline=dark, width=3)
    for y in (399, 456):
        dx = (y-371)//12
        d.polygon([(1334-dx, y), (1359+dx, y), (1361+dx, y+23), (1332-dx, y+23)], fill=red)
    d.polygon([(1349, 371), (1360, 371), (1374, 515), (1356, 515)], fill=(45, 46, 41, 85))
    d.rectangle((1326, 365, 1367, 377), fill=dark)
    d.rectangle((1334, 340, 1359, 365), fill="#fff2a1", outline=dark, width=4)
    d.polygon([(1326, 340), (1346, 322), (1367, 340)], fill=dark)
    d.line((1346, 311, 1346, 340), fill=dark, width=3)
    coast(583, [-50, -60, -60, -25, -40, -45, -33, -66, -36, 7, 89, 56, 133], dark)
    for _ in range(90):
        x, y = rng.randrange(1210, 1610), rng.randrange(583, 622)
        d.line((x, y, x+rng.randrange(4, 55), y), fill=(15, 60, 61, 85), width=3)

    # A little coastal steamer with brass rails, rigging and a red pennant.
    for _ in range(55):
        x = rng.randrange(82, 391)
        d.line((x, 650 + rng.randrange(46), x+rng.randrange(8, 50), 650 + rng.randrange(46)),
               fill=(13, 63, 70, 35), width=3)
    for i in range(19):
        x, y = 206-i*13, 457-i*6+sin(i*.6)*11
        radius = 8 + i*1.6
        d.ellipse((x-radius, y-radius, x+radius, y+radius), fill=(75, 80, 69, 98-4*i))
    for x, y, left, right in ((130, 434, 53, 238), (303, 349, 183, 409)):
        d.line((x, y, x, 597), fill=DEEP, width=5)
        d.line((left, 591, x, y+32, right, 590), fill=DEEP, width=2)
        d.line((x-31, y+71, x+31, y+71), fill=DEEP, width=4)
        d.polygon([(x-2, y), (x-49, y+10), (x-2, y+19)], fill=red)
    d.line((130, 453, 303, 379), fill=DEEP, width=2)
    d.rectangle((193, 465, 223, 550), fill=red, outline=DEEP, width=4)
    d.rectangle((190, 459, 226, 477), fill=DEEP)
    for x, y, end in ((108, 550, 320), (236, 511, 308)):
        d.rectangle((x, y, end, y+46), fill=light, outline=DEEP, width=4)
        d.rectangle((x-8, y-5, end+8, y+3), fill=DEEP)
        for i in range(x+9, end-8, 17):
            d.rectangle((i, y+9, i+10, y+26), fill=SEA)
    d.line((67, 576, 382, 576), fill=DEEP, width=3)
    for x in range(68, 390, 16):
        d.line((x, 576, x, 602), fill=DEEP, width=2)
    d.polygon([(48, 591), (320, 591), (414, 570), (377, 628), (338, 649), (109, 649)], fill=DEEP)
    d.line([(56, 597), (322, 597), (407, 577)], fill=GOLD, width=4)
    d.polygon([(94, 635), (361, 635), (339, 647), (106, 647)], fill=red)
    for x in range(131, 349, 28):
        d.ellipse((x, 610, x+7, 617), fill=GOLD)
    for _ in range(78):
        x, y = rng.randrange(-35, 399), rng.randrange(644, 675)
        d.line((x, y, x+rng.randrange(5, 48), y), fill=(225, 243, 205, 145), width=2)
    grain = np.random.default_rng(17).normal(0, 3, (800, 1600, 1)).astype(np.int16)
    return Image.fromarray((np.asarray(image) + grain).clip(0, 255).astype("uint8"))


def panorama(width, height, *, fade=False):
    """Keep the horizon and both landmarks visible even on a shallow reading page."""
    source = horizon()
    top = max(0, min(420, 740 - round(1600*height/width)))
    view = source.resize((width, height), Image.Resampling.BILINEAR, box=(0, top, 1600, 800))
    if fade:
        mask = Image.new("L", (1, 256))
        mask.putdata([min(255, round(i*2.6)) for i in range(256)])
        view = Image.composite(view, Image.new("RGB", view.size, PAPER), mask.resize(view.size))
    return view
