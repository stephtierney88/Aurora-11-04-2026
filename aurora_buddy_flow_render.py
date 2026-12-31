"""Analytic moving ink. Sample the same physical path at any display scale or time."""

from __future__ import annotations
import math
from random import Random
from PIL import Image, ImageDraw, ImageColor
from aurora_avatar_markup import COLORS
from aurora_buddy_flow import UNITS

DARK = (7, 20, 39, 218)
WHITE = (246, 254, 255, 246)
MAX_TAPS = 1152
MAX_ARROWS = 72


class Path:
    """Arc-length station and unit tangent in a physical viewport. Distances in design pixels."""

    def __init__(self, plan):
        self.plan = plan
        self.unit = min(plan.size[0] / UNITS[0], plan.size[1] / UNITS[1])
        self.length = plan.length / self.unit

    def at(self, station):
        return self.plan.at(station / self.length)

    def frame(self, station):
        center = self.at(station)
        for delta in (0.9, 0.12, 2.0):
            a, b = self.at(station - delta), self.at(station + delta)
            dx, dy = b[0] - a[0], b[1] - a[1]
            n = math.hypot(dx, dy)
            if n > 1e-8:
                return center, (dx / n, dy / n)
        return center, (1.0, 0.0)

    def offset(self, station, value):
        (x, y), (tx, ty) = self.frame(station)
        return x - ty * value * self.unit, y + tx * value * self.unit


def crest(path, station, phase, amp, wavelength):
    # Pin both ends to the wire. The crest travels, the sample station stays put.
    fade = min(1.0, max(0.0, min(station, path.length - station) / (wavelength * 0.25)))
    return amp * fade * math.sin(math.tau * ((station - phase) / wavelength))


def particles(path, phase, opts, budget):
    """A reproducible parcel train. Speed is faster in the middle than the edges."""
    rng = Random(opts["seed"])
    count = min(opts["density"], budget)
    for i in range(count):
        lane = rng.uniform(-1, 1)
        scale = 1.0 - 0.26 * lane * lane
        head = ((i + rng.random() * 0.65) * path.length / count + phase * scale) % path.length
        wiggle = math.sin(head / 32 + lane * 6 + rng.random() * math.tau)
        fade = min(1.0, min(head, path.length - head) / max(0.1, min(18, path.length * 0.13)))
        yield head, opts["spread"] * (0.84 * lane + 0.16 * wiggle), rng.uniform(1.55, 3.55), fade


def stations(path, spacing):
    return max(1, min(MAX_ARROWS, round(path.length / spacing)))


def _box(effect, path, size, margin):
    w, h = size
    x, y, u, v = effect.area[2]
    clip = math.ceil(x * w / 1000), math.ceil(y * h / 1000), u * w // 1000, v * h // 1000
    sx, sy = w / path.plan.size[0], h / path.plan.size[1]
    xx, yy = zip(*path.plan.samples)
    pad = margin * path.unit
    bounds = (
        max(clip[0], math.floor((min(xx) - pad) * sx)),
        max(clip[1], math.floor((min(yy) - pad) * sy)),
        min(clip[2], math.ceil((max(xx) + pad) * sx)),
        min(clip[3], math.ceil((max(yy) + pad) * sy)),
    )
    return bounds


def paint(image, effect, now, reduced, budget):
    plan = effect.plan
    path = Path(plan)
    if path.length < 1e-6:
        return
    style = effect.style
    opts = style.values()
    width = opts.get("width", 3)
    radius = max(opts.get("amp", 0), opts.get("spread", 0)) + width * 2 + 18
    a, b, c, d = _box(effect, path, image.size, radius)
    if c <= a or d <= b:
        return
    # Work in the clipped footprint. Avoid supersampling large or already dense canvases.
    iw, ih = image.size
    aa = 2 if (c - a) * (d - b) < 210000 and min(iw / 1280, ih / 720) < 1.55 else 1
    tile = Image.new("RGBA", ((c - a) * aa, (d - b) * aa))
    draw = ImageDraw.Draw(tile)
    sx, sy = iw / plan.size[0], ih / plan.size[1]
    unit = path.unit * min(sx, sy) * aa

    def px(p):
        return (p[0] * sx - a) * aa, (p[1] * sy - b) * aa

    def line(pts, col, thick):
        draw.line(pts, fill=col, width=max(1, round(thick * unit)), joint="curve")

    def disk(p, r, col):
        x, y = p
        r = max(0.55, r * unit)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=col)

    def tip(station, r, col, stroke):
        point, (tx, ty) = path.frame(station)
        end = px(point)
        dx, dy = tx * direction, ty * direction

        def wing(k):
            return end[0] - (dx + k * dy * 0.59) * r * unit, end[1] - (dy - k * dx * 0.59) * r * unit

        for color, pad in ((DARK, 2.5), (col, 0)):
            line((wing(-1), end, wing(1)), color, stroke + pad)

    def edge(p, r, col):
        disk(p, r + 1.3, DARK)
        disk(p, r, col)

    rgb = ImageColor.getrgb(COLORS[style.color])
    tint = (*rgb, 244)
    # Ink is a dark swatch, so use a pale halo behind it.
    background = (233, 247, 255, 220) if style.color == "Ink" else DARK
    direction = 1 if style.speed > 0 else -1
    phase = 0.0 if reduced else effect.phase(now)
    base = [px(p) for p in plan.samples]
    line(base, background, 2.9)
    line(base, (*rgb, 139), 1.1)

    if style.kind == "stream":
        n = stations(path, opts["spacing"])
        period = path.length / n
        count = max(3, min(42, math.ceil(period / 5)))
        for i in range(n):
            head = (phase + (i + 0.82) * period) % path.length
            tail = min(path.length, max(0.0, head - direction * period * 0.63))
            pts = [px(path.at(tail + (head - tail) * j / count)) for j in range(count + 1)]
            line(pts, background, width + 2.25)
            line(pts, tint, width)
            tip(head, min(7 + width, period * 0.32), tint, max(1.5, width * 0.76))
    elif style.kind == "particles":
        for head, lane, r, fade in particles(path, phase, opts, budget):
            for k in range(6, 0, -1) if opts["trail"] else ():
                station = head - direction * opts["trail"] * k / 6
                if 0 <= station <= path.length:
                    disk(
                        px(path.offset(station, lane)), r * (1 - k * 0.10), (*rgb, round(fade * (7 - k) * 29))
                    )
            if fade > 0.02:
                point = px(path.offset(head, lane))
                disk(point, r + 1, (*background[:3], round(fade * 203)))
                disk(point, r, (*rgb, round(fade * 255)))
                disk(point, r * 0.42, (*WHITE[:3], round(fade * 234)))
    else:
        amplitude, wavelength = opts["amp"], opts["wavelength"]
        taps = min(MAX_TAPS, max(12, math.ceil(path.length / min(4.0, wavelength / 22))))

        def wave(s):
            return px(path.offset(s, crest(path, s, phase, amplitude, wavelength)))

        pts = [wave(i * path.length / taps) for i in range(taps + 1)]
        n = min(64, max(2, round(path.length / (wavelength / 4))))
        markers = []
        for i in range(1, n):
            s = i * path.length / n
            point = wave(s)
            line((px(path.at(s)), point), (*rgb, 160), 1.5)
            markers.append(point)
        line(pts, background, width + 2.25)
        line(pts, tint, width)
        for point in markers:
            edge(point, 2.15, WHITE)
    if reduced and path.length >= 30:
        tip(path.length * 0.51, 10, tint, 3)
    edge(base[0], 3.4, tint)
    edge(base[-1], 3.4, tint)
    if aa > 1:
        tile = tile.reduce(2)
    image.alpha_composite(tile, (a, b))
