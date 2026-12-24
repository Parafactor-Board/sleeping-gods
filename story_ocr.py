"""Offline Hungarian OCR and speech. No game text or file names in command lines."""

import base64
import io
import json
import re
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from library import text
from story_book import CHOICE_LETTERS, LINK
from story_icons import SUMMARY, symbols


def windows(mode):
    return subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(Path(__file__).with_name("story_windows.ps1")), mode],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def speak(message, mode="speak", voice="", speed=1.0):
    parts = [(voice, message)] if isinstance(message, str) else message
    payload = json.dumps(dict(parts=[dict(voice=v, message=m) for v, m in parts], speed=speed))
    process = windows(mode)
    process.stdin.write(payload.encode("ascii") + b"\n")
    process.stdin.close()
    return process


def columns(image):
    """Find the gutter independently on each page, including off-centre scans."""
    gray = image.convert("L")
    w, h = gray.size
    ink = np.asarray(gray)[int(.07*h):int(.85*h)] < 145
    profile = ink.mean(axis=0)
    margin = max(1, w // 100)
    density = np.convolve(profile, np.ones(margin), mode="same")
    start, end = round(w*.40), round(w*.60)
    split = start + int(density[start:end].argmin())
    for left, right in ((round(.01*w), split), (split, round(.99*w))):
        # Include the last lines of both columns, but not the printed page number.
        crop = gray.crop((left, round(.014*h), right, round(.952*h)))
        yield ImageOps.expand(crop, border=30, fill=255)


def recognize(process, image):
    data = io.BytesIO()
    image.save(data, "PNG", compress_level=1)
    try:
        process.stdin.write(base64.b64encode(data.getvalue()) + b"\n")
        process.stdin.flush()
        result = process.stdout.readline()
    except BrokenPipeError:
        result = None
    if not result:
        raise RuntimeError(text("A Windows OCR nem indult el. Ellenőrizd a magyar nyelvi csomagot.",
                                "Windows OCR unavailable. Check the Hungarian language pack."))
    return json.loads(result.decode("utf-8-sig"))


def scan_region(page, box, cancelled):
    """OCR a single selected passage from the source, never from the downscaled preview."""
    if cancelled():
        return None, ""
    image = page.read(3400)
    bounds = tuple(round(value * size) for value, size in zip(box, image.size * 2))
    crop = image.crop(bounds)
    if min(crop.size) < 3:
        raise ValueError(text("Jelölj ki nagyobb területet.", "Select a larger area."))
    if cancelled():
        return None, ""
    gray = ImageOps.autocontrast(crop.convert("L"))
    with windows("ocr") as process:
        try:
            rows = recognize(process, ImageOps.expand(gray, border=30, fill=255))
        finally:
            if process.poll() is None:
                process.terminate()
    rows.sort(key=lambda row: (row["y"], row["x"]))
    return crop, "\n".join(row["t"].strip() for row in rows)


def incomplete_links(body):
    """Ignore a line ending in 'lapozz' if its number continues on the next line."""
    for match in re.finditer(r"(?im)\b(?:lapozz|folytasd)(?:[ \t]+az?)?(?=[ \t]*$)", body):
        if not LINK.match(body, match.start()):
            yield match


def retry_link(process, column, row, cancelled):
    """Use a tight line crop for the reader and require agreement before suggesting a jump."""
    y, h = row["y"], max(1, row["h"])
    line = column.crop((0, max(0, y-h//2), column.width, min(column.height, y+2*h)))
    commands = re.findall(r"(?i)\b(?:lapozz|folytasd)\b", row["t"])
    if len(commands) != 1:
        return line, None  # A different, intact link on the same line is not evidence.
    readings = []
    for image in (line, line.filter(ImageFilter.UnsharpMask(3, 200, 3)), ImageOps.autocontrast(line)):
        if cancelled():
            return None, None
        rows = recognize(process, ImageOps.expand(image, border=30, fill=255))
        # The blurred article "az" is sometimes returned as "űz". Never repair
        # digits or infer a target from another branch or the previous line.
        normalized = " ".join(re.sub(r"(?i)\bűz\b", "az", item["t"]) for item in rows)
        found = list(LINK.finditer(normalized))
        if len(found) == 1 and found[0][0].casefold().startswith(commands[0].casefold()):
            readings.append(found[0][1].upper())
    agreed = len(readings) >= 2 and len(set(readings)) == 1
    return line, readings[0] if agreed else None


def rescan_link(page, current_line, cancelled):
    """Locate exactly one matching row on the source page, not just a similar instruction."""
    def normalized(value):
        return " ".join(value.split()).casefold()

    wanted = normalized(current_line)
    matches = []
    with windows("ocr") as process:
        try:
            for column in columns(page.read(3400)):
                if cancelled():
                    return None, None
                for row in recognize(process, column):
                    if normalized(row["t"]) == wanted:
                        matches.append((column, row))
            if len(matches) != 1:
                return None, None
            column, row = matches[0]
            return retry_link(process, column, row, cancelled)
        finally:
            if process.poll() is None:
                process.terminate()


def heading_bands(image):
    """Single digits beside a section icon are often skipped altogether by Windows OCR."""
    ink = np.asarray(image) < 140
    ink[:, :55] = False
    ink[:, -50:] = False
    ink[:, ink.mean(axis=0) > .38] = False
    active = np.flatnonzero(ink.sum(axis=1) > 4)
    for band in np.split(active, np.flatnonzero(np.diff(active) > 3) + 1):
        if len(band) < 34:
            continue
        top, bottom = int(band[0]), int(band[-1])
        xs = np.flatnonzero(ink[top:bottom+1].sum(axis=0) > 5)
        if len(xs) and xs[0] < 315 and 25 < xs[-1] - xs[0] < 320 and 37 <= bottom-top <= 105:
            yield top, bottom, int(xs[0]), int(xs[-1])


def read_numbers(process, image, bands):
    """Remove the icon, then put isolated numerals in a line of type for the OCR engine."""
    if not bands:
        return {}
    strip = Image.new("L", (610, 95 * len(bands)), 255)
    draw = ImageDraw.Draw(strip)
    try:
        font = ImageFont.truetype("times.ttf", 58)
    except OSError:
        font = ImageFont.load_default(size=48)
    for i, (top, bottom, left, right) in enumerate(bands):
        end = right - round(.90 * (bottom-top+1))
        crop = image.crop((left-4, top-3, max(left+2, end), bottom+4))
        digit = ImageOps.autocontrast(crop).resize((max(1, round(crop.width*48/crop.height)), 48))
        draw.text((20, i*95+10), "Szám:", fill=0, font=font)
        strip.paste(digit, (185, i*95+21))
        draw.text((365, i*95+10), "rész", fill=0, font=font)
    numbers = {}
    for row in recognize(process, strip):
        matches = re.findall(r"\b[FHR]?\d{1,4}\b", row["t"])
        if len(matches) == 1:
            numbers[row["y"] // 95] = matches[0]
    return {band[0]: numbers[i] for i, band in enumerate(bands) if i in numbers}


def mark_summaries(lines, icons):
    """The bold recap can wrap, but the next instruction has a larger line gap."""
    starts = [(x, y, right, bottom) for label, (x, y, right, bottom) in icons if label == "book"]
    previous = None
    for line in lines:
        y = line["y"]
        value = line["t"].strip()
        marker = next((box for box in starts if box[1]-12 <= y < box[3]), None)
        if marker:
            if line["x"] < marker[2]:
                value = re.sub(r"^(?:IQ|\[Q|Q\]|C\))\s+", "", value)
        elif (previous is None or not 29 <= y-previous <= 74 or
              re.match(rf"^(?:#|[{CHOICE_LETTERS}]\.|[A-ZÁÉŐÚÜŰ]{{3,}}\b|Kudarc:|\(?Lapozz|\d+[.,]\d+)", value)):
            previous = None
            yield y, value
            continue
        previous = y
        yield y, SUMMARY + value


def markup(lines, image, process):
    # Preserve an unresolved boundary instead of reading the next story as part of this one.
    entries = []
    icons = list(symbols(image))
    heights = {line["y"]: line["h"] for line in lines}
    for y, value in mark_summaries(sorted(lines, key=lambda row: row["y"]), icons):
        heading = re.fullmatch(r"([FHR]?\d{1,4})[.,]\s*(\d{1,3})", value)
        if heading:
            value = "# " + ".".join(heading.groups())
        elif re.fullmatch(r"F\d{1,4}", value) or (
                heights[y] >= 53 and re.fullmatch(r"[FHR]?\d{1,4}\s*\D{0,2}", value)):
            value = "# " + re.match(r"[FHR]?\d+", value)[0]
        entries.append((y, value))
    bands = list(heading_bands(image))
    # On a skewed page a nearby line can touch the heading band. Use the
    # square's actual position to recover the number on its left.
    authors = [(label, box) for label, box in icons if label != "book"]
    for _, (x, y, right, bottom) in authors:
        if x < 85 or any(abs(top-y) < 25 for top, *_ in bands):
            continue
        left = max(30, x-260)
        ink = np.asarray(image.crop((left, y-6, x-8, bottom+4))) < 140
        xs = np.flatnonzero(ink.sum(axis=0) > 6)
        if len(xs) and xs[0] > 5 and xs[-1]-xs[0] >= 20:
            bands.append((y-6, bottom+4, left+int(xs[0]), right-1))
    numbers = read_numbers(process, image, [b for b in bands if b[1]-b[0] >= 59 and b[3]-b[2] > 70])
    for top, bottom, _, _ in bands:
        nearby = [value for y, value in entries if top-12 <= y <= bottom+5]
        if top in numbers and not any(value.startswith("# ") for value in nearby):
            entries.append((top, "# " + numbers[top]))
        elif not nearby:
            entries.append((top, "# ?"))
    output = []
    for y, value in sorted(entries, key=lambda item: item[0]):
        if value.startswith("# ") and value != "# ?":
            author = next((label for label, box in authors if abs(box[1]-y) < 26), None)
            if author:
                value += f" [{author}]"
        output.append(value)
    return "\n".join(output)


def scan_book(pages, progress, cancelled):
    results = []
    with windows("ocr") as process:
        try:
            for index, page in enumerate(pages):
                if cancelled():
                    return []
                progress(index + 1, len(pages))
                parts = [markup(recognize(process, col), col, process) for col in columns(page.read(3400))]
                results.append("\n".join(parts))
        finally:
            if process.poll() is None:
                process.terminate()
    return results
