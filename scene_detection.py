"""Find animation regions from the colours and texture of a user's own scan."""

import numpy as np
from PIL import Image, ImageFilter


def _badges(warm):
    """Locate small horizontal hazard badges. Link breaks in the ink before labelling components."""
    cells = np.array(Image.fromarray(warm).filter(ImageFilter.MaxFilter(5)))[::3, ::3].copy()
    h, w = cells.shape
    for y, x in zip(*np.nonzero(cells)):
        if not cells[y, x]:
            continue
        x0 = x1 = int(x)
        y0 = y1 = int(y)
        stack = [(x0, y0)]
        cells[y, x] = False
        while stack:
            a, b = stack.pop()
            x0, x1 = min(x0, a), max(x1, a)
            y0, y1 = min(y0, b), max(y1, b)
            for u, v in ((a-1, b), (a+1, b), (a, b-1), (a, b+1)):
                if 0 <= u < w and 0 <= v < h and cells[v, u]:
                    cells[v, u] = False
                    stack.append((u, v))
        width, height = 3 * (x1 - x0), 3 * (y1 - y0)
        if 42 <= width <= 69 and 15 <= height <= 30 and width >= 1.8 * height:
            yield x0 * 3, y0 * 3, width, height


def _weather(r, g, b, blue, warm):
    """Require both a badge and matching artwork: avoid white mountains and dark rocks."""
    dark = (r < 43) & (g < 80) & (b < 106) & (b > r + 21) & (b > g + 4)
    white = (r > 185) & (g > 188) & (b > 185)
    h, w = r.shape
    for x, y, width, height in _badges(warm):
        if x < 48 or y < 32 or warm[y:y+height, x:x+width].mean() < .4:
            continue
        above = np.s_[max(0, y-68):y, max(0, x-68):x+width]
        if blue[above].mean() < .32:
            continue
        underside = np.s_[max(0, y-52):y, max(0, x-64):x+10]
        spark = white[y+height:y+height+36, max(0, x-58):x]
        if dark[underside].mean() > .04 and 18 <= spark.sum() < 280 and blue[above].mean() > .72:
            # Follow the printed lightning instead of inventing a storm in open water.
            sy, sx = np.nonzero(spark)
            cx = max(0, x-58) + int(np.median(sx))
            top, end = y + height + int(sy.min()), y + height + int(sy.max())
            mid = (top + end) // 2
            yield {"kind": "storm", "bounds": [max(0, x-96), max(0, y-55), 110, min(y, 55)],
                   "rain": [max(0, x-68), y+height, 55, min(26, h-y-height)],
                   "bolt": [[cx+5, top], [cx-2, mid], [cx+2, mid], [cx-9, end]]}
        elif white[above].mean() > .16:
            _, xx = np.nonzero(white[above])
            cx = max(0, x-68) + int(np.median(xx))
            left, right = max(0, cx-52), min(w, cx+52)
            yield {"kind": "mist", "bounds": [left, max(0, y-62), right-left, min(y, 62)]}
        elif blue[above].mean() > .8 and .025 < white[above].mean() < .12:
            # A narrow white funnel over water, not a broad bank of fog.
            yy, xx = np.nonzero(white[above])
            cx = min(x - 18, max(0, x-68) + int(np.median(xx)))
            if xx.std() < 27 and 6 < yy.std() < 21 and cx >= 34:
                yield {"kind": "vortex", "bounds": [cx-34, max(0, y-52), 50, min(88, h-y+52)]}


def animation_layout(image):
    w = 1024 if image.width >= image.height else 512
    h = max(1, round(w * image.height / image.width))
    layout = {"grid": [w, h], "water": [], "forests": [], "weather": []}
    if h > 4096:
        return layout
    r, g, b = np.asarray(image.resize((w, h)), dtype=np.int16).transpose(2, 0, 1)
    blue = (b > r + 28) & (g > r + 19) & (b >= g - 20)
    warm = (r > b + 30) & (r > g + 9) & (r > 100)
    green = (g > r + 9) & (g > b + 7) & (g < 120) & (r < 78) & (b < 75)
    foliage = green & (g-r > 15) & (g-b > 12) & (r < 40) & (b < 40)
    weather = list(_weather(r, g, b, blue, warm))
    layout["weather"] = weather
    blocked = warm.copy()
    for region in weather:
        x, y, width, height = region["bounds"]
        blocked[y:y+height+42, x:x+width] = True

    # Leave space for the entire moving glint, not just its centre. A textured green
    # tile must also have dark foliage; greenish ice and uniform hills aren't trees.
    water, forests = [], []
    for y in range(0, h-31, 32):
        for x in range(0, w-31, 32):
            tile = np.s_[y:y+32, x:x+32]
            if blocked[tile].any():
                continue
            if blue[tile].mean() > .985 and g[tile].std() < 10 and b[tile].std() < 10:
                water.append([x+16, y+16])
            elif (green[tile].mean() > .68 and foliage[tile].mean() > .25
                  and g[tile].mean() < 89 and g[tile].std() > 12):
                forests.append([x, y, 32, 32])
    rng = np.random.default_rng(0)
    rng.shuffle(water)
    rng.shuffle(forests)
    layout["water"] = water[:42]
    layout["forests"] = forests[:22]
    return layout
