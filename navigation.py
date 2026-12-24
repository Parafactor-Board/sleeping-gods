"""Number-driven navigation for a table display without touch input."""

import heapq
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue

import numpy as np
from PIL import Image, ImageOps

import rotation
from library import text
from living_map import artwork_for
from map_locations import scan_locations
from world import regions


def sea_route(image, start, end, *, mask=None):
    """Visual trail only: prefer water, without deciding legal moves or resolving hazards."""
    w, h = mask.size if mask else (min(180, max(2, round(80*image.width/image.height))), 80)
    allowed = np.asarray(mask) if mask else None
    r, g, b = np.asarray(image.resize((w, h)), dtype=np.int16).transpose(2, 0, 1)
    water = (b > r + 24) & (g > r + 15) & (b >= g - 18)

    def cell(point):
        return round(point[0]*(w-1)), round(point[1]*(h-1))

    source, target = cell(start), cell(end)
    if allowed is not None and not all(allowed[y, x] for x, y in (source, target)):
        return []
    queue = [(0, 0, source)]
    costs, previous = {source: 0}, {}
    steps = [(dx, dy, math.hypot(dx, dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
    while queue:
        _, cost, point = heapq.heappop(queue)
        if point == target:
            break
        if cost > costs[point]:
            continue
        for dx, dy, length in steps:
            x, y = point[0]+dx, point[1]+dy
            if not (0 <= x < w and 0 <= y < h):
                continue
            if allowed is not None and not (allowed[y, x] and allowed[point[1], x] and allowed[y, point[0]]):
                continue
            new = cost + length * (1 if water[y, x] else 10)
            if new < costs.get((x, y), math.inf):
                costs[x, y], previous[x, y] = new, point
                heapq.heappush(queue, (new + math.dist((x, y), target), new, (x, y)))
    if target not in costs:
        return []
    path = [end]
    point = target
    while point != source:
        point = previous[point]
        if point != source:
            path.append((point[0]/(w-1), point[1]/(h-1)))
    return [start, *reversed(path)]


def crossing(pages, spreads, start, end):
    """Find adjacent spreads in printed world order, including separately scanned halves."""
    groups = {group[0]: group for group in spreads}
    tiles = [(x, y, w, groups[i]) for x, y, w, _, i in regions(pages) if i is not None]
    first = next((tile for tile in tiles if start in tile[3]), None)
    if not first or end in first[3]:
        return []
    queue = deque([[first]])
    seen = {first}
    while queue:
        path = queue.popleft()
        x, y, width, group = path[-1]
        if end in group:
            return path
        for tile in tiles:
            a, b, span, _ = tile
            adjacent = (y == b and (x+width == a or a+span == x)
                        or abs(y-b) == 1 and x < a+span and a < x+width)
            if adjacent and tile not in seen:
                seen.add(tile)
                queue.append([*path, tile])
    return []


def chart_tile(path, digital, size):
    """Decode a small background, never a full animated scene for each intermediate sheet."""
    art = artwork_for(path) if digital else None
    for source in ([art / "terrain.jpg", path] if art else [path]):
        try:
            with Image.open(source) as im:
                im.draft("RGB", size)
                ImageOps.exif_transpose(im, in_place=True)
                return im.resize(size, Image.Resampling.BILINEAR, reducing_gap=2).convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            if source == path:
                raise


@dataclass
class SailingChart:
    image: Image.Image
    route: list
    departure: tuple
    arrival: tuple
    phase: float = -1.

    def viewport(self, w, h, turns):
        """Ease between the fitted chart and the view of either endpoint, in screen space."""
        iw, ih = rotation.size(*self.image.size, turns)
        region, center, zoom = self.departure if self.phase < 0 else self.arrival
        x, y, rw, rh = rotation.rect(region, turns)
        u, v = rotation.point(*center, turns)
        fit = min(w/iw, h/ih)
        close = min(w/(rw*iw), h/(rh*ih)) * zoom
        mx, my = min(.5, w/(2*rw*iw*close)), min(.5, h/(2*rh*ih*close))
        cx = x + rw * min(1-mx, max(mx, u))
        cy = y + rh * min(1-my, max(my, v))
        t = abs(self.phase)
        # Interpolate screen positions too: a far corner must not leave the frame mid-zoom.
        scale = fit + (close-fit)*t
        width, height = iw*scale, ih*scale
        left = (w-width)/2 - (cx-.5)*iw*close*t
        top = (h-height)/2 - (cy-.5)*ih*close*t
        return left, top, width, height


def sailing_chart(atlas, previous, departure, end):
    path = crossing(atlas.pages, atlas.spreads, previous[0], atlas.ship[0])
    if not path:
        return None
    left, top = min(t[0] for t in path), min(t[1] for t in path)
    cols = max(x+w for x, _, w, _ in path) - left
    rows = max(t[1] for t in path) + 1 - top
    # Keep the mosaic bounded even for a whole-world crossing. Missing corners are impassable.
    image = Image.new("RGB", (int(1024*cols), 548*rows), "#091922")
    mask = Image.new("L", (int(96*cols), 52*rows))
    boxes = []
    for x, y, width, group in path:
        x, y = x-left, y-top
        boxes.append((x/cols, y/rows, width/cols, 1/rows))
        mask.paste(255, (int(x*96), y*52, int((x+width)*96), (y+1)*52))
        size = int(1024*width), 548
        origin = int(x*1024), y*548
        if group == atlas.spread:
            tile = atlas.image.resize(size, Image.Resampling.BILINEAR, reducing_gap=2)
            image.paste(tile, origin)
        else:
            size = size[0]//len(group), size[1]
            for offset, index in enumerate(group):
                tile = chart_tile(Path(atlas.pages[index]), atlas.digital, size)
                image.paste(tile, (origin[0]+offset*size[0], origin[1]))

    def project(box, point):
        x, y, w, h = box
        return x+point[0]*w, y+point[1]*h

    group = path[0][3]
    start = (group.index(previous[0])+previous[1])/len(group), previous[2]
    route = sea_route(image, project(boxes[0], start), project(boxes[-1], end), mask=mask)
    if len(route) < 3:
        return None
    center, zoom = departure or (start, 1.)
    return SailingChart(image, route, (boxes[0], center, zoom), (boxes[-1], end, 2.2))


class Helm:
    def __init__(self, atlas):
        self.atlas = atlas
        self.signature = None
        self.index = {}
        self.results = Queue()
        self.stop = threading.Event()
        self.busy = False
        self.error = ""
        self.timer = None
        self.chart = None
        self.route = self.trail = None
        self.arrival = None
        self.direction = None

    def prepare(self):
        """Keep recognition in memory only, invalidating it when a scan is replaced."""
        files = []
        for path in dict.fromkeys(self.atlas.pages):
            try:
                stat = Path(path).stat()
            except OSError:
                continue
            files.append((path, stat.st_size, stat.st_mtime_ns))
        if files == self.signature and not self.error:
            return
        self.stop.set()
        self.stop = threading.Event()
        self.signature, self.index, self.error = files, {}, ""
        self.busy = bool(files)
        if self.busy:
            threading.Thread(target=self.scan, args=([p for p, _, _ in files], self.stop), daemon=True).start()

    def scan(self, paths, stop):
        try:
            result = scan_locations(paths, stop.is_set)
        except (OSError, ValueError, RuntimeError, Image.DecompressionBombError) as exc:
            result = exc
        self.results.put((stop, result))

    def ready(self):
        while self.busy:
            try:
                stop, result = self.results.get_nowait()
            except Empty:
                return False
            if stop is not self.stop:
                continue
            self.busy = False
            if isinstance(result, Exception):
                self.error = str(result)
            else:
                for item in result:
                    if item.number:
                        self.index.setdefault(item.number, []).append((item.path, item.x, item.y))
        return True

    def destination(self, key):
        """A deliberate manual binding takes priority. Never guess between duplicates."""
        atlas = self.atlas
        manual = [p for p in atlas.narrator.book.locate(key) if p[0] in atlas.pages]
        points = manual or self.index.get(key, [])
        if not atlas.pages:
            return None, text("Előbb nyiss meg egy térképet.", "Open a map first.")
        if not points:
            return None, self.error or text("Nincs ilyen helyszín az atlaszban.", "No such location in the atlas.")
        if len(points) != 1:
            return None, text("Több helyszínnek ez a száma.", "This number matches multiple locations.")
        path, x, y = points[0]
        if path not in atlas.pages or not (0 <= x <= 1 and 0 <= y <= 1):
            return None, text("Megváltozott a térkép.", "Map changed.")
        return (atlas.pages.index(path), x, y), ""

    def sail(self, key):
        target, error = self.destination(key)
        if error:
            return error
        atlas = self.atlas
        index, x, y = target
        previous = atlas.ship
        departure = None
        if previous and previous[0] in atlas.spread and atlas.image:
            departure = rotation.point(atlas.cx, atlas.cy, -atlas.turns), atlas.zoom
        if index not in atlas.spread or atlas.image is None:
            if not atlas.load_page(destination=index):
                return text("A térképlap nem nyitható meg.", "Cannot open the map sheet.")
        self.cancel()
        same = previous and previous[0] in atlas.spread
        start = atlas.ship_point() if same else None
        atlas.ship = [index, x, y]
        atlas.placing = False
        atlas.drag = None
        end = atlas.ship_point()
        if not atlas.map_on.get():
            atlas.map_on.set(True)
            atlas.toggle_map()
        atlas.reset()
        atlas.sound.map_changed(atlas.scene, end)
        atlas.save(text("Hajózás → ", "Sailed to → ") + key)
        self.arrival = tuple(atlas.ship)
        self.direction = None
        if previous and not same:
            try:
                self.chart = sailing_chart(atlas, previous, departure, end)
            except (OSError, ValueError, Image.DecompressionBombError):
                # An unavailable intermediate scan must not block travel to a valid destination.
                self.chart = None
        self.route = (self.chart.route if self.chart else
                      sea_route(atlas.image, start or self.entry_point(previous, end), end))
        self.started = time.monotonic()
        self.tick()
        return ""

    def entry_point(self, previous, end):
        """On another spread, enter from the side facing the previous chart."""
        if not previous:
            return end
        atlas = self.atlas
        centers = {i: (col + width/2, row + .5)
                   for col, row, width, _, i in regions(atlas.pages) if i is not None}
        old = next((spread[0] for spread in atlas.spreads if previous[0] in spread), None)
        if old not in centers or atlas.index not in centers:
            return end
        dx, dy = (a-b for a, b in zip(centers[old], centers[atlas.index]))
        if abs(dx) > abs(dy):
            return (0. if dx < 0 else 1.), end[1]
        return end[0], (0. if dy < 0 else 1.)

    def tick(self):
        self.timer = None
        atlas = self.atlas
        elapsed = time.monotonic() - self.started
        distance = len(self.route)-1
        if self.chart:
            elapsed -= .75
            travel = min(9., 1.5 + .032*distance)
            phase = elapsed/.75 if elapsed < 0 else max(0., (elapsed-travel)/.85)
            phase = min(1., max(-1., phase))
            phase = phase*abs(phase)*(3-2*abs(phase))
            if phase != self.chart.phase:
                self.chart.phase = phase
                atlas.redraw()
        else:
            travel = min(3., .75 + .02*distance) if distance > 1 else 0
        if elapsed < travel or (self.chart and self.chart.phase < 1):
            t = min(1., max(0., elapsed/travel))
            progress = t*t*(3 - 2*t)*distance
            i = min(int(progress), distance-1)
            a, b = self.route[i:i+2]
            position = tuple(x + (y-x)*(progress-i) for x, y in zip(a, b))
            self.trail = [*self.route[:i+1], position]
            # Follow a tangent across several grid cells so the bow doesn't twitch at each step.
            first, last = self.route[max(0, i-4)], self.route[min(distance, i+5)]
            self.direction = last[0]-first[0], last[1]-first[1]
            if not self.chart or self.chart.phase == 0:
                atlas.draw_ship()
        else:
            self.trail = None
            t = 1. if self.chart else min(1., (elapsed-travel)/.65)
            self.chart = None
            atlas.focus_ship(1 + 1.2*t*t*(3 - 2*t))
            if t == 1:
                self.route = None
                atlas.controls()
                return
        self.timer = atlas.after(32, self.tick)

    def cancel(self):
        if self.timer is not None:
            self.atlas.after_cancel(self.timer)
        if self.chart:
            self.chart = None
            self.atlas.redraw()
        self.timer = self.route = self.trail = None
