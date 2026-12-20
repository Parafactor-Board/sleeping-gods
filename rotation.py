"""Clockwise quarter turns. Saved locations and animation paths stay in original map space."""

from PIL import Image


def size(w, h, turns):
    return (h, w) if turns % 2 else (w, h)


def point(x, y, turns, w=1, h=1):
    return ((x, y), (h - y, x), (w - x, h - y), (y, w - x))[turns % 4]


def rect(bounds, turns, w=1, h=1):
    x, y, width, height = bounds
    a, b = point(x, y, turns, w, h)
    c, d = point(x + width, y + height, turns, w, h)
    return min(a, c), min(b, d), abs(c - a), abs(d - b)


def image(source, turns):
    method = (None, Image.Transpose.ROTATE_270, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_90)[turns % 4]
    return source if method is None else source.transpose(method)
