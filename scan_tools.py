"""Read scans a page at a time. Only completed, user-generated maps enter the local atlas."""

import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from library import page_order, text
from scene_detection import animation_layout
from stitch import stitch


@dataclass(frozen=True)
class Page:
    path: Path
    number: int | None = None

    def read(self, limit):
        if self.number is not None:
            import pypdfium2 as pdf
            with pdf.PdfDocument(self.path) as doc:
                page = doc[self.number]
                bitmap = page.render(scale=min(4, limit / max(page.get_size())), rev_byteorder=True)
                return bitmap.to_pil().convert("RGB")
        with Image.open(self.path) as source:
            source.thumbnail((limit, limit), Image.Resampling.LANCZOS)
            ImageOps.exif_transpose(source, in_place=True)
            return source.convert("RGB")


def read_pages(paths):
    pages = []
    for path in sorted(map(Path, paths), key=page_order):
        if path.suffix.lower() == ".pdf":
            import pypdfium2 as pdf
            with pdf.PdfDocument(path) as doc:
                pages.extend(Page(path, i) for i in range(len(doc)))
        else:
            with Image.open(path) as image:
                image.verify()
            pages.append(Page(path))
    return pages


def group_scans(scans, split):
    """Group passes before numbering pages or pairing them into spreads."""
    if not split:
        return scans
    if len(scans) % 2:
        raise ValueError(text("Laponként két felvétel kell: bal, majd jobb rész.",
                              "Two scans per page required: left, then right."))
    return list(zip(scans[::2], scans[1::2]))


def trim_scanner(image):
    """Discard neutral scanner margins only if a substantial coloured page can be identified."""
    small = image.copy()
    small.thumbnail((600, 600))
    pixels = np.asarray(small)
    colour = (np.ptp(pixels, axis=2) > 24) & (pixels.max(axis=2) > 48)
    rows = np.flatnonzero(colour.mean(axis=1) > .22)
    cols = np.flatnonzero(colour.mean(axis=0) > .22)
    if len(cols) < small.width * .55 or len(rows) < small.height * .55:
        return image
    sx, sy = image.width / small.width, image.height / small.height
    return image.crop((round(cols[0] * sx), round(rows[0] * sy),
                       round((cols[-1] + 1) * sx), round((rows[-1] + 1) * sy)))


def _fill_punches(side):
    """Only fill a regular column of black binding holes, not isolated dark artwork."""
    dark = side.max(axis=2) < 32
    height, width = dark.shape
    # Ignore a solid black scanner edge immediately beside the binding.
    inset = max(1, width // 10)
    column = inset + int(dark[:, inset:-inset].mean(axis=0).argmax())
    edges = np.flatnonzero(np.diff(dark[:, column], prepend=False, append=False))
    runs = edges.reshape(-1, 2)
    runs = runs[runs[:, 1] - runs[:, 0] >= 3]
    if len(runs) < 8:
        return False
    pitch = np.median(np.diff(runs.mean(axis=1)))
    diameter = np.median(runs[:, 1] - runs[:, 0])
    if not (3 <= diameter < width * .6 and 1.2 * diameter < pitch < 3 * diameter):
        return False
    if np.mean(abs(np.diff(runs.mean(axis=1)) - pitch) < pitch * .15) < .75:
        return False
    circles = []
    for start, end in runs:
        if not .65 * diameter <= end - start <= 1.4 * diameter:
            continue
        row = dark[(start + end) // 2]
        x0 = column
        x1 = column
        while x0 > 0 and row[x0 - 1]:
            x0 -= 1
        while x1 + 1 < width and row[x1 + 1]:
            x1 += 1
        if not .7 * diameter <= x1 - x0 + 1 <= 1.5 * diameter:
            continue
        circles.append(((x0 + x1) / 2, (start + end - 1) / 2, x1 - x0 + 1))
    if len(circles) < 6:
        return False
    # A dark forest may merge with a punched hole. Infer the missing positions
    # from the regular row, but only touch them if the centre is actually dark.
    xs, ys, sizes = np.asarray(circles).T
    slots = np.rint((ys - ys[len(ys)//2]) / pitch)
    origin = np.median(ys - slots * pitch)
    regular = abs(ys - (origin + slots * pitch)) < .2 * pitch
    if regular.sum() < 6:
        return False
    step, origin = np.polyfit(slots[regular], ys[regular], 1)
    slope, offset = np.polyfit(ys[regular], xs[regular], 1)
    radius = max(diameter, np.median(sizes)) * .7 + 1
    for cy in np.arange(origin % step, height, step):
        cx = offset + slope * cy
        if not radius <= cx < width-radius or not radius <= cy < height-radius:
            continue
        r = max(1, int(radius * .35))
        mid_x, mid_y = round(cx), round(cy)
        # Reflections through a few holes can make the scanner bed look grey.
        core = side[mid_y-r:mid_y+r, mid_x-r:mid_x+r]
        if ((core.max(axis=2) < 60) & (np.ptp(core, axis=2) < 25)).mean() < .8:
            continue
        a, b = max(0, int(cx - radius)), min(width - 1, int(cx + radius) + 1)
        top, bottom = max(0, int(cy - radius)), min(height, int(cy + radius) + 1)
        patch = side[top:bottom, a:b+1]
        y, x = np.ogrid[top:bottom, a:b+1]
        weight = np.clip((radius - np.hypot(x - cx, y - cy)) / (radius * .15), 0, 1)
        horizontal = np.linspace(patch[:, 0], patch[:, -1], b - a + 1, axis=1)
        vertical = np.linspace(patch[0], patch[-1], bottom - top)
        blend = (horizontal + vertical) / 2
        patch += (blend - patch) * weight[:, :, None]
    return True


def repair_binding_edges(image):
    """A single sheet can have a punched binding on either edge."""
    width = image.width // 16
    if width < 8:
        return
    for x in (0, image.width - width):
        box = (x, 0, x + width, image.height)
        strip = np.array(image.crop(box), dtype=np.float32)
        if _fill_punches(strip if x == 0 else strip[:, ::-1]):
            image.paste(Image.fromarray(strip.astype(np.uint8)), box)


def _balance_water(strip, radius):
    """Match water tones across a scan boundary without blurring routes or shores."""
    red, green, blue = strip.transpose(2, 0, 1)
    water = (green > red + 19) & (blue > red + 28) & (blue >= green - 20)
    near = max(1, radius // 12)
    left = slice(radius - 3*near, radius - near)
    right = slice(radius + near, radius + 3*near)
    valid = (water[:, left].mean(1) > .8) & (water[:, right].mean(1) > .8)
    if not valid.any():
        return
    delta = np.median(strip[:, right], axis=1) - np.median(strip[:, left], axis=1)
    delta[~valid] = 0
    # Smooth only the exposure correction, never the underlying painted details.
    kernel = np.hanning(min(len(strip), 4 * near + 1))
    if kernel.sum() == 0:
        return
    kernel /= kernel.sum()
    for channel in delta.T:
        channel[:] = np.convolve(channel, kernel, mode="same")
    fade = .5 + .5 * np.cos(np.linspace(0, np.pi, radius))
    weight = water * np.concatenate((fade[::-1], -fade))
    strip += weight[:, :, None] * np.clip(delta[:, None, :] / 2, -24, 24)


def repair_gutter(image, join):
    """Reduce a scanner's binding shadow without stretching either page or changing labels."""
    radius = min(join, image.width - join) // 16
    if radius < 8:
        return
    bounds = (join - radius, 0, join + radius, image.height)
    strip = np.array(image.crop(bounds), dtype=np.float32)
    # Work from the spine outwards. Estimate each side's exposure separately: land
    # on one page and sea on the other must not be forced to the same colour.
    bridge = max(2, round(radius * .13))
    widths = []
    for side in (strip[:, :radius][:, ::-1], strip[:, radius:]):
        _fill_punches(side)
        # Scanner borders can be a few pixels inside the edge after an AI pass.
        border = np.flatnonzero((side[:, :bridge].max(axis=2) < 35).mean(axis=0) > .85)
        if border.size:
            side[:, :border[-1]+1] = side[:, border[-1]+1:border[-1]+2]
        luma = side.mean(axis=2)
        profile = np.median(luma, axis=0)
        reference = np.median(profile[radius//2:])
        if reference < 15:
            widths.append(0)
            continue
        edge = np.median(profile[:bridge])
        shadow = edge < reference * .85
        if shadow:
            fade = np.linspace(1, 0, radius) ** 1.5
            gain = 1 + fade * np.clip(reference / np.maximum(profile, 1) - 1, 0, .45)
            side *= gain[None, :, None]
        widths.append(2 * bridge if shadow else bridge if abs(profile[0] - profile[bridge]) > 18 else 0)
    _balance_water(strip, radius)
    if not any(widths):
        image.paste(Image.fromarray(np.clip(strip, 0, 255).astype(np.uint8)), bounds)
        return

    # Replace the narrow row of punched holes, feathering into the corrected sides.
    # Keep warm printed numbers and badges on the original pixels.
    left, right = (max(2, n) for n in widths)
    band = strip[:, radius-left:radius+right]
    ink = (band[:, :, 0] > 115) & (band[:, :, 0] > band[:, :, 1] * 1.65)
    # Do not drag a red number ring into the gutter, or stretch an island across
    # a channel. On mismatched rows only repair the damaged edge on its own side.
    protected = ink.any(axis=1) | (np.abs(band[:, 0] - band[:, -1]).max(axis=1) > 65)
    for side, label in ((band[:, :left][:, ::-1], ink[:, :left]), (band[:, left:], ink[:, left:])):
        n = side.shape[1]
        if n > bridge:
            fade = np.clip(1.4 - np.arange(n) * 1.6 / n, 0, 1)
            repair = protected & ~label.any(axis=1)
            side[repair] += (side[repair, -1:] - side[repair]) * fade[None, :, None] * .8
    t = np.linspace(0, 1, band.shape[1], dtype=np.float32)[None, :, None]
    blend = band[:, :1] * (1-t) + band[:, -1:] * t
    weight = np.minimum(1, 5 * np.minimum(t, 1-t))
    band[~protected] += (blend[~protected] - band[~protected]) * weight
    image.paste(Image.fromarray(np.clip(strip, 0, 255).astype(np.uint8)), bounds)


def assemble(pages, trim=True, limit=3400):
    return _assemble(pages, trim, limit)[0]


def _assemble(pages, trim, limit):
    def read(page):
        image = page.read(limit)
        return trim_scanner(image) if trim else image

    images = []
    for page in pages:
        if isinstance(page, tuple):
            a, b = page
            try:
                images.append(stitch(read(a), read(b)))
            except ValueError as exc:
                def label(p):
                    return f"{p.path.name} · {p.number + 1}" if p.number is not None else p.path.name
                raise ValueError(f"{label(a)} + {label(b)}: {exc}") from exc
        else:
            images.append(read(page))
    if len(images) == 1:
        if trim:
            repair_binding_edges(images[0])
        return images[0], None
    return join_images(*images, trim=trim, limit=limit)


def join_images(left, right, *, trim=True, limit=3400):
    """Use the same spine treatment for new scans and separately saved atlas pages."""
    ratios = [im.width / im.height for im in (left, right)]
    h = max(1, min(left.height, right.height, int(limit * 1.6 / sum(ratios))))
    widths = [max(1, round(h * r)) for r in ratios]
    result = Image.new("RGB", (sum(widths), h))
    result.paste(left.resize((widths[0], h), Image.Resampling.LANCZOS), (0, 0))
    result.paste(right.resize((widths[1], h), Image.Resampling.LANCZOS), (widths[0], 0))
    if trim:
        repair_gutter(result, widths[0])
    return result, widths[0] if trim else None


def enhance(scan):
    """Non-generative offline mode: suppress scan grain without rewriting numbers."""
    image = ImageOps.autocontrast(scan, cutoff=0.2, preserve_tone=True)
    image = ImageEnhance.Color(image).enhance(1.08)
    return image.filter(ImageFilter.UnsharpMask(radius=1.6, percent=65, threshold=5))


class PageNumberError(ValueError):
    def __init__(self, index, message):
        super().__init__(message)
        self.index = index


def page_numbers(values, *, allow_blank=False):
    """Keep original sheet indices for validation, even when a sheet is skipped."""
    numbers = []
    seen = set()
    for i, value in enumerate(values):
        raw = str(value).strip()
        if allow_blank and not raw:
            numbers.append(None)
            continue
        if not raw.isdecimal() or len(raw) > 4 or not 1 <= int(raw) <= 9999:
            raise PageNumberError(i, text("A(z) {}. laphoz adj meg egy oldalszámot 1 és 9999 között.",
                                          "Enter a page number from 1 to 9999 for sheet {}.").format(i + 1))
        number = int(raw)
        if number in seen:
            raise PageNumberError(i, text("Többször megadott oldalszám: {}.",
                                          "Duplicate page number: {}.").format(number))
        seen.add(number)
        numbers.append(number)
    return numbers


def page_batches(numbers, pairs):
    """Keep unmatched sheets separate: 5, 6, 7, 8, 9, 10 → 5 | 6–7 | 8–9 | 10."""
    batches = []
    i = 0
    while i < len(numbers):
        paired = (pairs and numbers[i] % 2 == 0 and i + 1 < len(numbers)
                  and numbers[i+1] == numbers[i] + 1)
        end = i + (2 if paired else 1)
        batches.append(range(i, end))
        i = end
    return batches


def plan(pages, pairs, start, folder):
    if not pages:
        raise ValueError(text("Válassz fájlt.", "Select scans."))
    if pairs and len(pages) < 2:
        raise ValueError(text("Az összefűzéshez legalább két oldal kell.", "Joining requires at least two pages."))
    values = range(start, start + len(pages)) if isinstance(start, int) else start
    numbers = page_numbers(values, allow_blank=True)
    if len(numbers) != len(pages):
        raise ValueError(text("A lapok és a számozási mezők száma eltér.", "Sheet and number field counts differ."))
    # Skip whole logical sheets (including both passes) before forming spreads.
    pages = [page for page, number in zip(pages, numbers) if number is not None]
    numbers = [number for number in numbers if number is not None]
    jobs = []
    for batch in page_batches(numbers, pairs):
        key = "-".join(f"{numbers[i]:02d}" for i in batch)
        dest = folder / f"{key}.jpg"
        if dest.exists() or dest.with_suffix("").exists():
            raise FileExistsError(text("Már létezik: {}. Adj meg másik oldalszámot.",
                                       "Already exists: {}. Choose a different page number.").format(key))
        jobs.append((dest, [pages[i] for i in batch]))
    return jobs


def build_map(dest, pages, trim, transform=enhance, *, spine_repair=None):
    scan, join = _assemble(pages, trim, 3400)
    dest.parent.mkdir(parents=True, exist_ok=True)
    layers = dest.with_suffix("")
    if dest.exists() or layers.exists():
        raise FileExistsError(dest)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".build-") as tmp:
        work = Path(tmp)
        scan.save(work / "scan.jpg", quality=95, subsampling=0)
        if join is not None and spine_repair is not None:
            terrain = spine_repair(scan, join, transform)
        else:
            terrain = transform(scan)
            if trim and len(pages) == 1:
                repair_binding_edges(terrain)
        output = work / "layers"
        output.mkdir()
        terrain.save(output / "terrain.jpg", quality=95, subsampling=0)
        (output / "scene.json").write_text(json.dumps(animation_layout(terrain)), encoding="utf-8")
        # Publish the visible page last. A failed request never leaves a selectable half-built map.
        output.rename(layers)
        try:
            (work / "scan.jpg").rename(dest)
        except OSError:
            layers.rename(output)
            raise
