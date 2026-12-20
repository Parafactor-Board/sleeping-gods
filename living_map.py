"""Animation renderer. All map-specific artwork and positions come from local user data."""

import json
import math
import time

from PIL import Image, ImageTk

import rotation


def artwork_for(page):
    folder = page.with_suffix("")
    if all((folder / name).is_file() for name in ("terrain.jpg", "scene.json")):
        return folder
    return None


class MovingPatch:
    """Deform a small part of a flattened scan, keeping all four patch edges fixed."""

    def __init__(self, canvas, terrain, origin, bounds, scale, phase, turns, kind):
        self.canvas, self.phase = canvas, phase
        self.kind = kind
        x, y, w, h = bounds
        x0, y0 = max(0, round(x)), max(0, round(y))
        x1, y1 = min(terrain.width, round(x + w)), min(terrain.height, round(y + h))
        self.image = terrain.crop((x0, y0, x1, y1))
        self.turns = turns
        px, py, _, _ = rotation.rect((x0, y0, x1 - x0, y1 - y0), turns, *terrain.size)
        self.item = canvas.create_image(origin[0] + px, origin[1] + py, anchor="nw", tags=kind)
        # Keep the same wind field as the camera moves, even for partially visible trees.
        self.nodes = []
        self.tiles = []
        xs = sorted({0, x1 - x0, *(round(x + w * i / 8) - x0 for i in range(1, 8)
                                   if x0 < x + w * i / 8 < x1)})
        ys = sorted({0, y1 - y0, *(round(y + h * t) - y0 for t in (0.14, 0.32, 0.58, 0.8)
                                   if y0 < y + h * t < y1)})
        for j, v in enumerate(ys):
            for i, u in enumerate(xs):
                fx = max(0, min(1, (u + x0 - x) / w))
                fy = max(0, min(1, (v + y0 - y) / h))
                if kind == "trees":
                    weight = min(1, 6 * fx, 6 * (1 - fx), 7 * fy) * (1 - fy) ** 1.6
                    self.nodes.append((u, v, weight * min(2.6 * scale, w * 0.085), fx * 5 + phase))
                else:
                    weight = math.sin(math.pi * fx) * math.sin(math.pi * fy)
                    self.nodes.append((u, v, weight * min(4 * scale, w * .08), fy * 5 + phase))
                if i and j:
                    k = len(self.nodes) - 1
                    self.tiles.append(((xs[i-1], ys[j-1], u, v), k - len(xs) - 1, k - 1, k, k - len(xs)))

    def move(self, t):
        points = []
        wind = math.sin(1.75 * t + self.phase) + 0.36 * math.sin(3.2 * t + self.phase)
        for u, v, strength, offset in self.nodes:
            if self.kind == "trees":
                dx, dy = wind + .4 * math.sin(2.1 * t + offset), 0
            elif self.kind == "vortex":
                dx, dy = math.sin(3 * t + offset), .4 * math.cos(3 * t + offset)
            else:
                dx = math.sin(.73 * t + self.phase) + .3 * math.sin(t + offset)
                dy = .45 * math.cos(.87 * t + offset)
            points.append((max(0, min(self.image.width, u + strength * dx)),
                           max(0, min(self.image.height, v + strength * dy))))
        mesh = [(rect, points[a] + points[b] + points[c] + points[d]) for rect, a, b, c, d in self.tiles]
        frame = self.image.transform(self.image.size, Image.Transform.MESH, mesh, Image.Resampling.BILINEAR)
        self.photo = ImageTk.PhotoImage(rotation.image(frame, self.turns), master=self.canvas)
        self.canvas.itemconfigure(self.item, image=self.photo)


class LivingMap:
    def __init__(self, canvas, folder=None, *, layout=None):
        self.canvas = canvas
        if layout is None:
            layout = json.loads((folder / "scene.json").read_text(encoding="utf-8"))
        if not isinstance(layout, dict):
            raise ValueError("Invalid scene")
        self.grid = layout.get("grid", (1024, 587))
        self.forests = layout.get("forests", [])
        self.water = layout.get("water", [])
        self.weather = layout.get("weather", [])
        self.storms = [region for region in self.weather if region.get("rain") or region.get("bolt")]
        if layout.get("rain") or layout.get("bolt"):
            self.storms.append(layout)  # Existing atlases with separate cloud sprites.
        marks = folder / "marks.png" if folder else None
        self.marks = Image.open(marks).convert("RGBA") if marks and marks.is_file() else None
        self.clouds = [(Image.open(folder / file).convert("RGBA"), *box)
                       for file, box in zip(("storm.png", "mist.png"), layout.get("clouds", []))]
        self.sprites = []
        self.canopies = []
        self.vapours = []
        self.timer = None
        self.elapsed = 0
        self.last = time.monotonic()

    def stop(self):
        if self.timer is not None:
            self.canvas.after_cancel(self.timer)
            self.timer = None

    def draw(self, viewport, terrain, box, show_marks, playing, trees, turns=0):
        """Only rebuild raster layers after a viewport change, never for an animation tick."""
        self.stop()
        c = self.canvas
        self.left, self.top, width, height = viewport
        self.sx, self.sy = width / self.grid[0], height / self.grid[1]
        self.turns = turns
        size = terrain.size
        self.sprites.clear()
        swidth, sheight = c.winfo_width(), c.winfo_height()
        self.virtual_size = cw, ch = rotation.size(swidth, sheight, turns)
        self.canopies.clear()
        self.vapours.clear()
        tw, th = rotation.size(*size, turns)
        origin = (swidth + 1) // 2 - tw // 2, (sheight + 1) // 2 - th // 2
        regions = [(r["kind"], r["bounds"]) for r in self.weather]
        if trees:
            regions.extend(("trees", bounds) for bounds in self.forests)
        for kind, (x, y, w, h) in regions:
            px = min(self.left, 0) + x * self.sx
            py = min(self.top, 0) + y * self.sy
            sw, sh = w * self.sx, h * self.sy
            if round(px + sw) <= 0 or round(py + sh) <= 0 or round(px) >= size[0] or round(py) >= size[1]:
                continue
            if sw >= 2 and sh >= 2:
                group = self.canopies if kind == "trees" else self.vapours
                group.append(MovingPatch(c, terrain, origin, (px, py, sw, sh), self.sx, x * .021, turns, kind))
        for i, (image, x, y, w, h) in enumerate(self.clouds):
            px, py = self.left + x * self.sx, self.top + y * self.sy
            sw, sh = max(1, round(w * self.sx)), max(1, round(h * self.sy))
            # Keep a small margin for drift, but don't allocate a giant off-screen cloud at 12×.
            margin = math.ceil(8 * self.sx)
            x0, y0 = max(0, int(-px) - margin), max(0, int(-py) - margin)
            x1, y1 = min(sw, int(cw - px) + margin), min(sh, int(ch - py) + margin)
            if x1 <= x0 or y1 <= y0:
                continue
            crop = image.crop((int(x0 * image.width / sw), int(y0 * image.height / sh),
                               math.ceil(x1 * image.width / sw), math.ceil(y1 * image.height / sh)))
            sprite = rotation.image(crop.resize((x1 - x0, y1 - y0)), turns)
            photo = ImageTk.PhotoImage(sprite, master=c)
            item = c.create_image(0, 0, image=photo)
            self.sprites.append((item, photo, i, px + (x0 + x1) / 2, py + (y0 + y1) / 2))
        self.overlay = None
        if show_marks and self.marks:
            layer = self.marks.resize(size, Image.Resampling.BILINEAR, box=box)
            self.overlay = ImageTk.PhotoImage(rotation.image(layer, turns), master=c)
            c.create_image(swidth / 2, sheight / 2, image=self.overlay, tags="marks")
        self.last = time.monotonic()
        self.tick(playing)

    def point(self, x, y):
        return rotation.point(self.left + x * self.sx, self.top + y * self.sy, self.turns, *self.virtual_size)

    def tick(self, playing=True):
        c = self.canvas
        self.timer = None
        now = time.monotonic()
        self.elapsed += now - self.last
        self.last = now
        t = self.elapsed
        c.delete("weather")
        for patch in self.canopies + self.vapours:
            patch.move(t)
        for item, _, i, x, y in self.sprites:
            dx = (4 + 2*i) * math.sin(t * (0.39 - i * 0.13))
            dy = math.sin(t * 0.64 + i)
            c.coords(item, *rotation.point(x + dx * self.sx, y + dy * self.sy, self.turns, *self.virtual_size))
        for i, (x, y) in enumerate(self.water):
            phase = t * (1.3 + 0.15 * (i % 3)) + i * 2.4
            light = (math.sin(phase) + 1) / 2
            if light < 0.2:
                continue
            x += 4 * math.sin(phase * 0.4)
            y += 1.5 * math.cos(phase)
            color = ("#24788f", "#3995a7", "#78c5ce", "#b4e6df")[int(light * 3.99)]
            for dx, dy, length in ((0, 0, 5), (3, 2, 2.5), (-5, -1.7, 1.6)):
                u, v = x + dx, y + dy
                span = length * light
                c.create_line(*self.point(u - span, v), *self.point(u, v - 0.65), *self.point(u + span, v),
                              smooth=True, width=max(1, 0.75 * self.sy), fill=color, tags="weather")
        for i, storm in enumerate(self.storms):
            self.draw_storm(storm, t + i * 2.4)
        c.tag_raise("marks")
        c.tag_raise("ship")
        if playing:
            self.timer = c.after(50, self.tick)

    def draw_storm(self, storm, t):
        c = self.canvas
        if storm.get("rain"):
            rx, ry, rw, rh = storm["rain"]
            for i in range(13):
                phase = (i * 0.39 + t * 1.45) % 1
                x, y = rx + (i * 17) % rw - phase * 9, ry + phase * rh
                c.create_line(*self.point(x, y), *self.point(x - 1.5, y + 4),
                              fill="#629caa", width=max(1, self.sx * 0.6), tags="weather")
        flash = t % 7
        if storm.get("bolt") and (flash < 0.18 or 0.28 < flash < 0.42):
            bolt = [self.point(x, y) for x, y in storm["bolt"]]
            for width, color in ((3, "#87cbd9"), (1.3, "#fffcd6")):
                c.create_line(*bolt, fill=color, width=max(1, width * self.sx), tags="weather")
