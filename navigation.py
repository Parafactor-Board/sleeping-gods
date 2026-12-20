"""Number-driven navigation for a table display without touch input."""

import heapq
import math
import threading
import time
from pathlib import Path
from queue import Empty, Queue

import numpy as np
from PIL import Image

from library import text
from map_locations import scan_locations
from world import regions


def sea_route(image, start, end):
    """Visual trail only: prefer water, without deciding legal moves or resolving hazards."""
    w, h = min(180, max(2, round(80*image.width/image.height))), 80
    r, g, b = np.asarray(image.resize((w, h)), dtype=np.int16).transpose(2, 0, 1)
    water = (b > r + 24) & (g > r + 15) & (b >= g - 18)

    def cell(point):
        return round(point[0]*(w-1)), round(point[1]*(h-1))

    source, target = cell(start), cell(end)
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
            new = cost + length * (1 if water[y, x] else 10)
            if new < costs.get((x, y), math.inf):
                costs[x, y], previous[x, y] = new, point
                heapq.heappush(queue, (new + math.dist((x, y), target), new, (x, y)))
    path = [end]
    point = target
    while point != source:
        point = previous[point]
        if point != source:
            path.append((point[0]/(w-1), point[1]/(h-1)))
    return [start, *reversed(path)]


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
        self.route = sea_route(atlas.image, start or self.entry_point(previous, end), end)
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
        travel = min(3., .75 + .02*distance) if distance > 1 else 0
        if elapsed < travel:
            t = elapsed/travel
            progress = t*t*(3 - 2*t)*distance
            i = min(int(progress), distance-1)
            a, b = self.route[i:i+2]
            position = tuple(x + (y-x)*(progress-i) for x, y in zip(a, b))
            self.trail = [*self.route[:i+1], position]
            # Follow a tangent across several grid cells so the bow doesn't twitch at each step.
            first, last = self.route[max(0, i-4)], self.route[min(distance, i+5)]
            self.direction = last[0]-first[0], last[1]-first[1]
            atlas.draw_ship()
        else:
            self.trail = None
            t = min(1., (elapsed-travel)/.65)
            atlas.focus_ship(1 + 1.2*t*t*(3 - 2*t))
            if t == 1:
                self.route = None
                atlas.controls()
                return
        self.timer = atlas.after(32, self.tick)

    def cancel(self):
        if self.timer is not None:
            self.atlas.after_cancel(self.timer)
        self.timer = self.route = self.trail = None
