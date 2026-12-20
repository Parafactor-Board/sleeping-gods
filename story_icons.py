"""Printed story symbols. Work in the same column coordinates as the offline OCR."""

import numpy as np
from PIL import Image, ImageFilter

AUTHORS = {"Laukat": "Malorie & Ryan Laukat", "Asplund": "Brenna Asplund"}
SUMMARY = "[könyv] "


def components(mask):
    """Bounding boxes of connected ink runs, including tilted or blurred outlines."""
    edges = np.diff(np.pad(mask, ((0, 0), (1, 1))), axis=1)
    ys, xs = np.nonzero(edges)
    active = []
    pos = 0
    for y in range(mask.shape[0]):
        row = []
        while pos < len(ys) and ys[pos] == y:
            x, right = int(xs[pos]), int(xs[pos+1])
            pos += 2
            box = [x, y, right, y+1]
            for start, end, prev in active:
                if start > right:
                    break
                if end < x or prev is box:
                    continue
                if box[1] < y:
                    for run in active + row:
                        if run[2] is box:
                            run[2] = prev
                prev[:] = min(prev[0], box[0]), min(prev[1], box[1]), max(prev[2], box[2]), y+1
                box = prev
            row.append([x, right, box])
        for _, _, box in active:
            if box[3] == y and box[2]-box[0] >= 28:
                yield tuple(box)
                box[3] = -1
        active = row


def candidates(column):
    # The story PDF is rendered at 3400 px on the long side. Both symbols occur
    # near the left edge of either column, even on scans shifted towards the spine.
    gray = column.crop((0, 0, min(540, column.width), column.height))
    pixels = np.asarray(gray, dtype=np.int16)
    paper = np.asarray(gray.filter(ImageFilter.BoxBlur(18)), dtype=np.int16)
    mask = (pixels < 195) & (pixels < paper - 20)
    for x, y, right, bottom in components(mask):
        width, height = right-x, bottom-y
        if 54 <= width <= 78 and 54 <= height <= 78 and abs(width-height) < 9:
            kind = "author"
        elif 37 <= width <= 55 and 26 <= height <= 42 and 1.18 <= width/height <= 1.6:
            kind = "book"
        else:
            continue
        yield kind, (x, y, right, bottom), mask[y:bottom, x:right]


def classify(kind, mask):
    """Test the outline and the interior, not just the size of a printed character."""
    tile = Image.fromarray(mask.astype("uint8") * 255).resize((20, 20), Image.Resampling.BOX)
    ink = np.asarray(tile) / 255
    top, bottom = ink[:3].mean(axis=1).max(), ink[-3:].mean(axis=1).max()
    left, right = ink[:, :3].mean(axis=0).max(), ink[:, -3:].mean(axis=0).max()
    if kind == "book":
        # Two blank facing pages, with a common baseline and a gutter between them.
        if (mask.shape[1] >= 43 and min(left, right) >= .47 and bottom > .6 and
                .25 < top < .75 and max(ink[3:14, 3:8].mean(), ink[3:14, 12:17].mean()) < .17):
            return "book"
    elif min(top, bottom, left, right) >= .61 and .16 < ink[3:17, 3:17].mean() < .45:
        # The spiral fills the lower left and crosses the centre. The two tilted
        # blocks leave the middle clear. Do not attribute an ambiguous scan.
        middle = ink[3:16, 8:12].mean(axis=0).max()
        corner = ink[8:18, 2:11].mean()
        if middle > .30 and corner > .30:
            return "Laukat"
        if middle < .18 and corner < .30 and ink[3:14, 12:17].mean() > .3:
            return "Asplund"
    return None


def symbols(column):
    for kind, box, mask in candidates(column):
        label = classify(kind, mask)
        if label:
            yield label, box
