"""Align two overlapping flatbed passes of one page at the same DPI."""

import numpy as np
from PIL import Image, ImageFilter

from library import text


def _details(image):
    gray = image.convert("L")
    return np.asarray(gray, dtype=np.float32) - np.asarray(gray.filter(ImageFilter.GaussianBlur(2)))


def _phase(a, b, shape):
    spectrum = np.fft.rfft2(a, s=shape, axes=(0, 1)) * np.fft.rfft2(b, s=shape, axes=(0, 1)).conj()
    return _peak(spectrum, shape)


def _peak(spectrum, shape):
    spectrum /= np.maximum(abs(spectrum), 1e-6)
    peak = np.fft.irfft2(spectrum, s=shape, axes=(0, 1))
    y, x = map(int, np.unravel_index(peak.argmax(), shape))
    return x, y, peak[y, x]


def suggest_pairs(images):
    """Propose only unambiguous mutual matches. Keep every other scan for manual review."""
    shape = (256, 256)
    samples = []
    spectra = []
    for image in images:
        thumb = image.copy()
        thumb.thumbnail((128, 128), Image.Resampling.LANCZOS)
        samples.append(thumb)
        spectra.append(np.fft.rfft2(_details(thumb), s=shape, axes=(0, 1)))
    candidates = [[] for _ in images]
    for i, a in enumerate(samples):
        for j in range(i+1, len(samples)):
            b = samples[j]
            x, y, score = _peak(spectra[i] * spectra[j].conj(), shape)
            dx = x if x < 128 else x - 256
            dy = min(y, 256 - y)
            left, right = (a, b) if dx > 0 else (b, a)
            overlap = left.width - abs(dx)
            if (dx == 0 or dy > .1 * min(a.height, b.height)
                    or not .15 * min(a.width, b.width) <= overlap < right.width):
                continue
            candidates[i].append((score, j, dx))
            candidates[j].append((score, i, -dx))
    best = {}
    for i, matches in enumerate(candidates):
        if not matches:
            continue
        matches.sort(reverse=True)
        score, j, dx = matches[0]
        if score >= .10 and (len(matches) == 1 or score > matches[1][0] * 1.5):
            best[i] = (j, dx)
    pairs = []
    for i, (j, dx) in best.items():
        if i < j and best.get(j) == (i, -dx):
            pairs.append((i, j) if dx > 0 else (j, i))
    matched = {i for pair in pairs for i in pair}
    return pairs, [i for i in range(len(images)) if i not in matched]


def _offset(left, right):
    # Phase correlation gives the translation even when the two passes differ in exposure.
    scale = min(1, 640 / max(*left.size, *right.size))

    def sample(image):
        w, h = (max(1, round(side * scale)) for side in image.size)
        return image.resize((w, h), Image.Resampling.LANCZOS)

    a, b = _details(sample(left)), sample(right)
    h, w = a.shape
    width, height = b.size
    shape = tuple((n + 63) // 64 * 64 for n in (h + height, w + width))
    dx, y, score = _phase(a, _details(b), shape)
    # A degree of skew can hide the translation peak. Check the two coarse
    # rotations on the thumbnail, then verify with the full-resolution patches.
    rotation = 0
    if score < .06:
        for degrees in (-1, 1):
            candidate = _phase(a, _details(b.rotate(degrees, Image.Resampling.BILINEAR)), shape)
            if candidate[2] > max(.06, score):
                dx, y, score = candidate
                rotation = degrees
    dy = y if y < h else y - shape[0]
    overlap = w - dx
    if (dx <= 0 or not .15 * min(w, width) <= overlap < width
            or abs(dy) > .10 * min(h, height) or score < .025):
        return None

    # Refine on independent patches. A small rotation can shift the top and
    # bottom in opposite directions by several pixels at scanner resolution.
    if rotation:
        right = right.rotate(rotation, Image.Resampling.BICUBIC)
    dx, dy = round(dx / scale), round(dy / scale)
    common = min(left.width - dx, right.width)
    top, bottom = max(0, -dy), min(left.height - dy, right.height)
    radius = min(192, common // 3, (bottom - top) // 6)
    if radius < 8:
        return None
    matches = []
    for y in np.linspace(top + radius, bottom - radius, 5, dtype=int):
        for x in np.linspace(radius, common - radius, 3, dtype=int):
            a = _details(left.crop((dx+x-radius, dy+y-radius, dx+x+radius, dy+y+radius)))
            b = _details(right.crop((x-radius, y-radius, x+radius, y+radius)))
            u, v, strength = _phase(a, b, a.shape)
            u, v = (n if n < radius else n - 2 * radius for n in (u, v))
            if strength > max(.03, 3 / radius) and max(abs(u), abs(v)) <= 5 / scale:
                matches.append((x - right.width / 2, y - right.height / 2, u, v))
    if len(matches) < 4:
        return None
    # Rigid fit only: no scale changes or warping of printed symbols.
    x, y, u, v = np.asarray(matches).T
    cx, cy = x - x.mean(), y - y.mean()
    angle = np.sum(cx * v - cy * u) / max(1, np.sum(cx**2 + cy**2))
    tx, ty = np.median(u + angle * y), np.median(v - angle * x)
    error = np.hypot(u + angle * y - tx, v - angle * x - ty)
    angle -= np.radians(rotation)
    if abs(angle) > .025 or np.median(error) > 2:
        return None
    return dx + round(tx), dy + round(ty), angle


def stitch(left, right):
    offset = _offset(left, right)
    if offset is None:
        left, right = right, left
        offset = _offset(left, right)
    if offset is None:
        raise ValueError(text("Nem illeszthető a két felvétel. Azonos felbontás és legalább 25% közös "
                              "képrészlet kell. Ellenőrizd, hogy ugyanazt a lapot mutatják-e.",
                              "Cannot align scans. Check that both show the same page at the same DPI "
                              "with at least 25% shared detail."))
    dx, dy, angle = offset
    if abs(angle) * max(right.size) > 1:
        # Extend edge colours into the tiny corners exposed by straightening.
        pad = int(abs(angle) * max(right.size)) + 2
        extended = Image.fromarray(np.pad(np.asarray(right), ((pad, pad), (pad, pad), (0, 0)), mode="edge"))
        right = extended.rotate(-np.degrees(angle), Image.Resampling.BICUBIC).crop(
            (pad, pad, right.width + pad, right.height + pad))
    top, bottom = max(0, dy), min(left.height, dy + right.height)
    result = Image.new("RGB", (dx + right.width, bottom - top))
    result.paste(left, (0, -top))
    # Feather only a narrow strip in the overlap so fine print stays sharp.
    middle = (left.width + dx) // 2
    radius = max(1, (left.width - dx) // 12)
    mask = Image.new("L", right.size, 255)
    mask.paste(0, (0, 0, middle - dx - radius, right.height))
    ramp = Image.fromarray(np.linspace(0, 255, 2 * radius, dtype=np.uint8)[None, :])
    mask.paste(ramp.resize((2 * radius, right.height)), (middle - dx - radius, 0))
    result.paste(right, (dx, dy - top), mask)
    return result
