"""A small original brass-and-teak coastal steamer, projected directly onto the atlas."""

from functools import lru_cache
from math import atan2, cos, degrees, hypot, radians, sin, tau
from random import Random

from PIL import Image, ImageColor, ImageDraw, ImageFilter


INK = "#102732"
BRASS = "#efb960"
IVORY = "#ffebbf"
RED = "#db4730"
TEAL = "#206069"
ELEVATION = radians(39)
SCALE = 3
CENTER = 86 * SCALE


def bearing(dx, dy):
    """Compensate for camera foreshortening so the bow follows the on-screen course."""
    angle = degrees(atan2(dy / sin(ELEVATION), dx))
    return round(angle / 5) * 5 % 360


def rounded(x, y, length, width, corner=1):
    a, b = length/2, width/2
    return [(x+u, y+v) for u, v in (
        (-a, -b+corner), (-a+corner, -b), (a-corner, -b), (a, -b+corner),
        (a, b-corner), (a-corner, b), (-a+corner, b), (-a, b-corner))]


def oval(x, y, a, b):
    return [(x+a*cos(i*tau/16), y+b*sin(i*tau/16)) for i in range(16)]


def hull(scale=1):
    # Blunt stern, curved sheer and a narrow, overhanging bow.
    side = [(-47, 0), (-46, -8), (-41, -13), (-32, -15), (15, -15),
            (29, -13), (40, -9), (48, -4), (53, 0)]
    return [(x*scale, y*scale) for x, y in side + [(x, -y) for x, y in side[-2:0:-1]]]


class Steamer:
    """Orthographic camera. Build the model from the waterline up, culling back faces."""

    def __init__(self, angle):
        self.ca, self.sa = cos(radians(angle)), sin(radians(angle))
        self.image = Image.new("RGBA", (CENTER*2, CENTER*2))
        self.draw = ImageDraw.Draw(self.image)

    def project(self, x, y, z=0):
        u = x*self.ca - y*self.sa
        v = (x*self.sa + y*self.ca)*sin(ELEVATION) - z*cos(ELEVATION)
        return CENTER + SCALE*u, CENTER + SCALE*v

    def line(self, points, color, width=1):
        self.draw.line([self.project(*p) for p in points], color, max(1, round(width*SCALE)), joint="curve")

    def face(self, points, color, edge=None):
        self.draw.polygon([self.project(*p) for p in points], fill=color, outline=edge)

    def solid(self, ring, bottom, top, color, lid=None, base=None):
        """Loft two deck profiles; light each wall from the upper left of the display."""
        base = base or ring
        rgb = ImageColor.getrgb(color)
        for i, (x, y) in enumerate(ring):
            a, b = ring[i-1]
            dx, dy = x-a, y-b
            front = dy*self.sa - dx*self.ca
            if front <= 0:
                continue
            normal_x = dy*self.ca + dx*self.sa
            light = .55 + .53*max(0, (.54*front - .84*normal_x)/hypot(dx, dy))
            tint = tuple(min(255, round(value*light)) for value in rgb)
            self.face([(*base[i-1], bottom), (*base[i], bottom), (x, y, top), (a, b, top)], tint)
        self.face([(*p, top) for p in ring], lid or color)

    def water(self, moving):
        shadow = [self.project(x+1, y, -4) for x, y in hull(1.04)]
        self.draw.polygon(shadow, fill=(0, 19, 29, 178))
        self.image = self.image.filter(ImageFilter.GaussianBlur(3*SCALE))
        self.draw = ImageDraw.Draw(self.image)
        for side in (-1, 1):
            for i in range(3):
                wake = [(x, side*(y+i*.95), 0) for x, y in
                        ((52, 1), (43, 8), (30, 14), (10, 17), (-12, 17.8), (-37, 16))]
                if moving:
                    wake.extend([(-54, side*(18+2*i), 0), (-75, side*(20+3*i), 0)])
                self.line(wake[i:len(wake)-i], (206, 255, 241, 215-i*75), 1.5-i*.25)
            if moving:
                rng = Random(57)
                for _ in range(120):
                    t = rng.random()
                    x, y = -41-35*t, side*rng.uniform(0, 10+10*t)
                    self.line([(x, y), (x-5, y+side*t)], (226, 255, 242, int(200*(1-t))), rng.uniform(.4, 2))

    def deck(self):
        self.solid(hull(.92), 0, 3.5, "#bd4431", base=hull(.87))
        self.solid(hull(), 3.5, 12, "#19435a", base=hull(.92))
        self.solid(hull(), 12, 13.6, BRASS, "#ffda83")
        self.solid(hull(.966), 13.6, 14.8, INK, "#b97640")
        for y in range(-12, 13, 3):
            self.line([(-42+abs(y)*.5, y, 15), (48-abs(y)*1.65, y, 15)], "#e7a85e", .6)
        for side in (-1, 1):
            if side*self.ca > 0:
                for x in range(-28, 17, 7):
                    u, v = self.project(x, side*14.75, 8)
                    self.draw.ellipse((u-3, v-3, u+3, v+3), fill=IVORY)
        rail = hull(.955)
        for x, y in rail:
            self.line([(x, y, 15), (x, y, 18)], INK, .75)
        self.line([(*p, 18) for p in rail+[rail[0]]], IVORY, .85)
        for x in (-36, 32):
            self.solid(rounded(x, 0, 10, 13), 15, 18, "#874124", "#d69a50")
            for y in (-4, 4):
                self.line([(x-5, y, 18.2), (x+5, y, 18.2)], INK, .9)

    def cabin(self, x, length, width, z):
        ring = rounded(x, 0, length, width, 2)
        self.solid(ring, z, z+4, IVORY)
        self.solid(ring, z+4, z+10, "#143744")
        for side in (-1, 1):
            if side*self.ca > 0:
                for k in range(0, int(length)-3, 6):
                    a = x-length/2 + 2+k
                    self.line([(a, side*width/2, z+4), (a, side*width/2, z+10)], IVORY, 1.3)
            if side*self.sa > 0:
                for y in (-5, 0, 5):
                    self.line([(x+side*length/2, y, z+4), (x+side*length/2, y, z+10)], IVORY, 1.1)
        roof = rounded(x, 0, length+3, width+3, 2)
        self.solid(roof, z+10, z+11.5, IVORY)
        self.solid(roof, z+11.5, z+13, INK, TEAL)
        self.line([(*p, z+13) for p in roof+[roof[0]]], BRASS, .75)
        if z > 15:
            self.solid(rounded(x, 0, 10, 9), z+13, z+14, INK, "#418081")
            self.line([(x, -4.5, z+14), (x, 4.5, z+14)], BRASS, .8)

    def funnel(self):
        for base, top, radius, color in ((28, 31, 7, INK), (31, 43, 5.8, RED),
                                         (43, 45, 5.8, IVORY), (45, 50, 6.3, INK)):
            self.solid(oval(-9, 0, radius, radius), base, top, color)
        self.face([(*p, 50) for p in oval(-9, 0, 4.5, 4.5)], "#080f19", "#657179")

    def mast(self, x, height):
        self.line([(x-12, 0, 18), (x, 0, height-5), (x+14, 0, 18)], INK, .65)
        self.line([(x, 0, 16), (x, 0, height)], INK, 1.8)
        self.line([(x, 0, 16), (x, 0, height)], BRASS, .7)
        self.line([(x, -7, height-10), (x, 7, height-10)], INK, 1.3)
        self.face([(x, 0, height), (x-13, 3, height-3), (x, 0, height-7)], RED, "#992622")

    def render(self, length, moving):
        self.water(moving)
        self.deck()
        # Paint the far mast and boats before the bridge, then the near ones.
        near = 1 if self.ca > 0 else -1
        masts = [(-39, 40), (32, 57)]
        if self.sa < 0:
            masts.reverse()
        self.mast(*masts[0])
        self.cabin(-3, 46, 17, 15)
        for side in (-near, near):
            if side == near:
                if self.sa > 0:
                    self.funnel()
                self.cabin(12, 15, 15, 28)
                if self.sa <= 0:
                    self.funnel()
            y = side*11
            self.solid(oval(-11, y, 10, 3.3), 24, 28, RED, IVORY)
            self.face([(*p, 28) for p in oval(-11, y, 7, 2)], "#ac552b")
        self.mast(*masts[1])
        size = round(2*CENTER*length/(100*SCALE))
        return self.image.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=96)
def ship_image(length, angle, moving):
    return Steamer(angle).render(length, moving)


@lru_cache(maxsize=96)
def steam(length, drift, frame):
    """A small, independently animated plume. Its origin sits on the funnel rim."""
    size = length
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    for i in reversed(range(6)):
        t = (i + frame/12)/6
        x = size*(.5 - drift*.28*t + .022*sin(12*t))
        y = size*(.47 - .36*t)
        radius = size*(.027 + .073*t)
        draw.ellipse((x-radius, y-radius, x+radius, y+radius),
                     fill=(248, 239, 211, int(164*(1-t))))
    return image.filter(ImageFilter.GaussianBlur(size*.018))


def chimney(length, angle):
    ca, sa = cos(radians(angle)), sin(radians(angle))
    return -.09*ca*length, (-.09*sa*sin(ELEVATION) - .5*cos(ELEVATION))*length
