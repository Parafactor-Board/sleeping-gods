"""Clickable index for a user's own Wandering Sea overview and numbered atlas pages."""

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image, ImageTk

from library import printed_numbers, spread_indices, text

# First page of each spread, from north to south. The corners contain the title and legend.
ROWS = ((None, 18, None), (14, 16, 22), (12, 2, 4), (6, 8, 10), (24, 26, 28))
LAST_PAGE = 29
EXTRA_SPREADS = tuple(n for n in range(2, LAST_PAGE, 2) if not any(n in row for row in ROWS))
NAVY, GOLD = "#102532", "#ffd078"


def import_overview(source, destination):
    """Align the printed grid once, keeping the user's artwork outside the plugin."""
    import numpy as np
    from scan_tools import Page

    source = Path(source)
    image = Page(source, 0 if source.suffix.lower() == ".pdf" else None).read(2400)
    if image.height > image.width:
        image = image.transpose(Image.Transpose.ROTATE_270)
    ink = np.asarray(image.convert("L")) < 128

    def line(profile, expected, margin, minimum):
        start = max(0, round((expected - margin) * len(profile)))
        end = round((expected + margin) * len(profile))
        if start < end and len(profile) >= 100:
            peak = start + int(profile[start:end].argmax())
            if profile[peak] >= minimum:
                return peak
        raise ValueError(text("Nem látszik az áttekintő rácsa. A Kóborló-tenger teljes lapját válaszd.",
                              "Grid not found. Select the full Wandering Sea overview sheet."))

    # Locate the four long vertical rules and the four horizontal row separators.
    vertical, horizontal = ink.mean(axis=0), ink.mean(axis=1)
    xs = [line(vertical, x, .06, .32) for x in (.13, .396, .66, .925)]
    ys = [line(horizontal, y, .07, .2) for y in (.215, .415, .61, .81)]
    step = round((ys[-1] - ys[0]) / 3)
    ys = [max(0, ys[0] - step), *ys, min(image.height, ys[-1] + step)]
    # Normalise unequal scanner margins so drawing and hit testing share a regular grid.
    width = (xs[-1] - xs[0]) // 3
    result = Image.new("RGB", (3 * width, 5 * step))
    for row in range(5):
        for col in range(3):
            left, right = xs[col], xs[col + 1]
            # The title and handwritten legend extend past the outer grid lines.
            if row == 0 and col == 0:
                left = max(0, left - width // 12)
            if row == 0 and col == 2:
                right = min(image.width, right + width // 6)
            box = left, ys[row], right, ys[row + 1]
            tile = image.resize((width, step), Image.Resampling.LANCZOS, box=box)
            result.paste(tile, (col * width, row * step))
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(".tmp")
    result.save(tmp, format="JPEG", quality=95, subsampling=0)
    tmp.replace(destination)
    return result


def regions(pages):
    """Resolve by printed page number, never by the current file list position."""
    indices = {}
    for group in spread_indices(pages):
        numbers = printed_numbers(pages[group[0]])
        if len(group) == 2:
            indices.setdefault((numbers[0], numbers[0] + 1), group[0])
        elif numbers:
            indices[numbers[0], numbers[-1]] = group[0]
    for row, starts in enumerate(ROWS):
        for col, first in enumerate(starts):
            if first is None:
                continue
            pair = first, first + 1
            if pair in indices or not any((n, n) in indices for n in pair):
                yield col, row, 1, f"{first}–{first+1}", indices.get(pair)
            else:
                for offset, number in enumerate(pair):
                    yield col + offset / 2, row, .5, str(number), indices.get((number, number))


def inventory_regions(items):
    """Draw one spread per cell, retaining both list targets for separate scans."""
    indices = {}
    for index, item in enumerate(items):
        numbers = (item,) if isinstance(item, int) else printed_numbers(item)
        for number in numbers:
            indices.setdefault(number, index)
    for row, starts in enumerate((*ROWS, EXTRA_SPREADS)):
        for col, first in enumerate(starts):
            if first is None:
                continue
            left, right = indices.get(first), indices.get(first + 1)
            if left == right:
                yield col, row, 1, f"{first}–{first+1}", left
            elif (left is not None and right is not None
                  and isinstance(items[left], int) == isinstance(items[right], int)):
                yield col, row, 1, f"{first}–{first+1}", (left, right)
            else:
                # Only half a scan is present, or only one page is in the checked range.
                yield col, row, .5, str(first), left
                yield col + .5, row, .5, str(first + 1), right


class WorldMap(ctk.CTkFrame):
    def __init__(self, parent, path, select, *, inventory=False):
        super().__init__(parent, fg_color="transparent")
        self.path, self.select = path, select
        self.inventory = inventory
        self.imported = False
        self.missing = set()
        self.image = self.photo = None
        self.tiles = list(regions([]))
        self.current = self.hovered = None
        try:
            with Image.open(path) as source:
                self.image = source.convert("RGB")
        except (OSError, Image.DecompressionBombError):
            pass

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=(2, 10))
        ctk.CTkButton(bar, text=text("Áttekintő betöltése…", "Load overview…"),
                      command=self.choose).pack(side="right")
        self.status = ctk.CTkLabel(bar, text="", anchor="w", font=ctk.CTkFont(weight="bold"))
        self.status.pack(side="left", fill="x", expand=True, padx=6)
        self.canvas = tk.Canvas(self, bg="#091922", highlightthickness=0, width=1, height=1)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Map>", lambda event: self.draw())
        self.canvas.bind("<Configure>", lambda event: self.draw())
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", lambda event: self.highlight(None))
        self.canvas.bind("<Button-1>", self.click)

    def choose(self):
        path = filedialog.askopenfilename(parent=self, title=text("A Kóborló-tenger", "The Wandering Sea"),
                                          filetypes=[(text("Áttekintő", "Overview"), "*.pdf *.png *.jpg *.jpeg *.webp")])
        if not path:
            return
        try:
            image = import_overview(path, self.path)
        except Exception as error:
            messagebox.showerror(text("Nem sikerült betölteni", "Cannot load overview"), str(error), parent=self)
            return
        self.imported = True
        self.set_overview(image)

    def set_overview(self, image):
        self.image = image
        self.draw()

    def refresh(self, pages, index):
        if self.inventory:
            self.tiles = list(inventory_regions(pages))
            self.missing = {i for i, item in enumerate(pages) if isinstance(item, int)}
        else:
            self.tiles = list(regions(pages))
        self.current = index
        if self.winfo_ismapped():
            self.draw()

    def available(self):
        return self.image is not None and any(not self.is_missing(tile) for tile in self.tiles)

    def is_missing(self, tile):
        target = tile[-1]
        index = target[0] if isinstance(target, tuple) else target
        return index is None or index in self.missing

    def is_selected(self, tile):
        target = tile[-1]
        if isinstance(target, tuple):
            return self.current in target
        return target is not None and target == self.current

    def draw(self):
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        c.delete("all")
        self.photo = None
        if not self.image:
            self.status.configure(text=text("Világtérkép", "World map"))
            c.create_text(w/2, h/2, fill="white", font=("Segoe UI", 12), justify="center",
                          text=text("Töltsd be „A Kóborló-tenger” áttekintő lapját PDF-ből vagy képből.",
                                    "Load the Wandering Sea overview from a PDF or image."), width=max(1, w-50))
            return
        map_height = h - 54 if self.inventory else h
        if w < 6 or map_height < 10:
            return
        scale = min(w / self.image.width, map_height / self.image.height)
        thumb = self.image.resize((round(self.image.width * scale), round(self.image.height * scale)),
                                  Image.Resampling.LANCZOS, reducing_gap=2)
        self.left, self.top = (w - thumb.width) // 2, (map_height - thumb.height) // 2
        self.tw, self.th = thumb.width / 3, thumb.height / 5
        for tile in self.tiles:
            if tile[1] < len(ROWS) and self.is_missing(tile):
                x, y, right, bottom = self.bounds(tile)
                thumb.paste(NAVY, (x-self.left, y-self.top, right-self.left, bottom-self.top),
                            Image.new("L", (right-x, bottom-y), 155 if self.inventory else 115))
        self.photo = ImageTk.PhotoImage(thumb, master=c)
        c.create_image(self.left, self.top, image=self.photo, anchor="nw")
        if self.inventory:
            c.create_text(w/2, h-44, text=text("További oldalak", "Other pages"), fill="#c6d7df",
                          font=("Segoe UI", 9))
        for tile in self.tiles:
            *_, label, index = tile
            selected = self.is_selected(tile)
            x, y, right, bottom = self.bounds(tile)
            if selected:
                c.create_rectangle(x+3, y+3, right-3, bottom-3, outline=NAVY, width=7)
                c.create_rectangle(x+3, y+3, right-3, bottom-3, outline=GOLD, width=3)
            if self.inventory:
                missing = self.is_missing(tile)
                if right - x >= 44:
                    label = ("×  " if missing else "✓  ") + label
                fill = "#ffbc81" if missing else "#93e2be"
                ink, outline, padding, size = NAVY, NAVY, 4, 9
            else:
                if index is None and right-x > 125:
                    label += text(" · hiányzik", " · missing")
                fill = GOLD if selected else NAVY
                ink = NAVY if selected else "white" if index is not None else "#d1d9de"
                outline, padding, size = NAVY if selected else "", 7, 10
            center = (x + right) // 2
            caption = c.create_text(center, bottom-17, text=label, font=("Segoe UI", size, "bold"), fill=ink)
            a, b, d, e = c.bbox(caption)
            badge = c.create_rectangle(a-padding, b-1, d+padding, e+1, fill=fill, outline=outline)
            c.tag_lower(badge, caption)
        self.highlight(None)

    def bounds(self, tile):
        col, row, width, *_ = tile
        if row == len(ROWS):
            w, h = self.tw, self.canvas.winfo_height()
            start = (self.canvas.winfo_width() - len(EXTRA_SPREADS) * w) / 2
            return round(start + col * w), h-32, round(start + (col + width) * w), h
        return (self.left + round(col * self.tw), self.top + round(row * self.th),
                self.left + round((col + width) * self.tw), self.top + round((row + 1) * self.th))

    def hit(self, event):
        if self.photo:
            for tile in self.tiles:
                x, y, right, bottom = self.bounds(tile)
                if x <= event.x < right and y <= event.y < bottom:
                    return tile

    def hover(self, event):
        tile = self.hit(event)
        if tile != self.hovered:
            self.highlight(tile)

    def highlight(self, tile):
        self.hovered = tile
        c = self.canvas
        c.delete("hover")
        c.configure(cursor="hand2" if tile and (self.inventory or tile[-1] is not None) else "")
        if not self.image:
            return
        if self.inventory:
            hint = text("✓ Megvan     × Hiányzik", "✓ Available     × Missing")
            if tile:
                state = text("Hiányzik", "Missing") if self.is_missing(tile) else text("Megvan", "Available")
                hint = text("{}. oldal · {}", "Page {} · {}").format(tile[-2], state)
                x, y, right, bottom = self.bounds(tile)
                c.create_rectangle(x+3, y+3, right-3, bottom-3, outline="white", width=2, tags="hover")
            self.status.configure(text=hint)
            return
        if tile and tile[-1] is None:
            hint = text("{}. oldal · nincs az atlaszban", "Page {} · not in atlas").format(tile[-2])
        elif tile:
            x, y, right, bottom = self.bounds(tile)
            c.create_rectangle(x+4, y+4, right-4, bottom-4, outline="white", width=2, tags="hover")
            hint = text("{}. oldal megnyitása", "Open page {}").format(tile[-2])
        elif not self.available():
            hint = text("A Vezérlés fülön nyisd meg a saját atlaszodat.",
                        "Open your atlas on the Controls tab.")
        else:
            hint = text("Kattints a megjelenítendő térképrészre.", "Click a region to display it.")
        self.status.configure(text=hint)

    def click(self, event):
        tile = self.hit(event)
        if tile and (self.inventory or tile[-1] is not None):
            target = tile[-1]
            if isinstance(target, tuple):
                left, _, right, _ = self.bounds(tile)
                target = target[0] if event.x < (left + right) / 2 else target[1]
            self.select(target)
