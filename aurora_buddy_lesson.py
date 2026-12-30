"""Cinder's four scenes. Render only the local sprites, verified NASA still and fixed lesson text."""

from __future__ import annotations

from functools import lru_cache
import hashlib
import math
from pathlib import Path
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from aurora_avatar_markup import Expression
from aurora_avatar_motion import hover_offset, swoop_position
from aurora_avatar_pixel_owl import PALETTE, sprite

SOURCE = Path(__file__).resolve().parent / "assets" / "little_buddy" / "earth-moon-dscovr.png"
SOURCE_SHA = "7477d69fb14ac9917f6d99335c10a3207346f2a804b12e87efbe4f84a1b088b2"
SCENES = ("Photo", "Trace", "Shift", "Cut")
DURATIONS = (17.4, 19.4, 20.2, 16.6)
WHITE = "#f3f5fa"
AQUA = "#65f0d2"
AMBER = "#ffcb70"
BLUE = "#8ecaff"
CORAL = "#ff8468"
DIM = "#acbed0"
MID = "#364f68"
EDGE = "#223b56"
INK = "#081423"
MONO = "mono"
BOLD = "bold"


def unit(x):
    return max(0.0, min(x, 1.0))


def ease(x):
    s = unit(x)
    return s * s * (3 - 2 * s)


def mix(a, b, p):
    return a + (b - a) * p


def rgb(a, b, p):
    x, y = bytes.fromhex(a[1:]), bytes.fromhex(b[1:])
    return tuple(round(mix(r, s, unit(p))) for r, s in zip(x, y))


def polar(x, y, r, degrees):
    theta = math.radians(degrees)
    return x + r * math.cos(theta), y + r * math.sin(theta)


@lru_cache(maxsize=64)
def font(size, style):
    names = {
        MONO: ("consola.ttf", "DejaVuSansMono.ttf"),
        BOLD: ("segoeuib.ttf", "DejaVuSans-Bold.ttf"),
        "regular": ("segoeui.ttf", "DejaVuSans.ttf"),
    }[style]
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


@lru_cache(maxsize=1)
def photo():
    data = SOURCE.read_bytes()
    if hashlib.sha256(data).hexdigest() != SOURCE_SHA:
        raise ValueError("The DSCOVR image does not match the reviewed source.")
    from io import BytesIO

    with Image.open(BytesIO(data)) as p:
        return p.convert("RGB")


@lru_cache(maxsize=128)
def owl_pixels(face, gaze, point, phase):
    rows = sprite(Expression(face, gaze, point), phase)
    pic = Image.new("RGBA", (56, 48))
    palette = {k: tuple(bytes.fromhex(v[1:])) + (255,) for k, v in PALETTE.items()}
    pic.putdata([palette.get(char, (0, 0, 0, 0)) for row in rows for char in row])
    return pic


@lru_cache(maxsize=6)
def field(width, sky):
    height = width * 9 // 16
    y, x = np.ogrid[:height, :width]
    glow = np.exp(-((x - 0.76 * width) ** 2 + (y - 0.45 * height) ** 2) / (0.31 * width) ** 2)
    sheen = np.exp(-((x - 0.18 * width) ** 2 + (y - 0.25 * height) ** 2) / (0.3 * width) ** 2)
    colors = np.array([5, 12, 24]) + glow[:, :, None] * [5, 21, 36] + sheen[:, :, None] * [7, 7, 20]
    if sky:
        # The photographic edge is seen against the original black space.
        colors *= np.clip((0.445 - x / width) * 5, 0, 1)[:, :, None]
    layer = Image.fromarray(colors.astype("uint8"))
    d = ImageDraw.Draw(layer)
    rng = random.Random(471)
    for _ in range(245):
        a, b = rng.randrange(width), rng.randrange(height)
        if sky and a > width * 0.425:
            continue
        rad = rng.choice((0.4, 0.6, 1, 1, 1.2)) * width / 1280
        col = rgb("#111e34", "#86bdd9", rng.random() ** 3)
        d.ellipse((a - rad, b - rad, a + rad, b + rad), fill=col)
    return layer


@lru_cache(maxsize=4)
def space_plate(width):
    im = field(width, True).copy()
    s = width / 1280
    # 2048 px original. Fit the whole still into the teaching surface.
    size = round(680 * s)
    im.paste(photo().resize((size, size), Image.Resampling.LANCZOS), (round(572 * s), round(-7 * s)))
    return im


class Canvas:
    def __init__(self, width, sky=False):
        self.s = width / 1280
        self.image = (space_plate(width) if sky else field(width, False)).copy()
        self.d = ImageDraw.Draw(self.image)

    def pt(self, x, y):
        return (round(x * self.s), round(y * self.s))

    def text(self, x, y, text, size=22, fill=WHITE, style="regular", anchor="lm"):
        self.d.text(self.pt(x, y), text, font=font(round(size * self.s), style), anchor=anchor, fill=fill)

    def path(self, points, color, width=2):
        self.d.line(
            [self.pt(*p) for p in points], fill=color, width=max(1, round(width * self.s)), joint="curve"
        )

    def box(self, x, y, w, h, fill=None, edge=None, r=12, stroke=1):
        self.d.rounded_rectangle(
            (*self.pt(x, y), *self.pt(x + w, y + h)),
            radius=max(0, round(r * self.s)),
            fill=fill,
            outline=edge,
            width=max(1, round(stroke * self.s)),
        )

    def dot(self, x, y, r, color, outline=None, width=1):
        self.d.ellipse(
            (*self.pt(x - r, y - r), *self.pt(x + r, y + r)),
            fill=color,
            outline=outline,
            width=max(1, round(width * self.s)),
        )

    def arc(self, x, y, r, a, b, color, width=3):
        if b <= a:
            return
        self.d.arc(
            (*self.pt(x - r, y - r), *self.pt(x + r, y + r)),
            a,
            b,
            fill=color,
            width=max(1, round(width * self.s)),
        )

    def arrow(self, start, end, color=AMBER, w=3):
        a = math.degrees(math.atan2(start[1] - end[1], start[0] - end[0]))
        self.path((start, end), color, w)
        self.path([polar(*end, 14, a - 28), end, polar(*end, 14, a + 28)], color, w)

    def pulse(self, x, y, r, t, color=AQUA):
        for p in (t % 1, (t + 0.5) % 1):
            self.dot(x, y, r + 19 * p, None, rgb(color, INK, p**0.8), 2)
        self.dot(x, y, r + 1, None, color, 2)

    def brackets(self, x, y, w, h, t):
        l = 19 + 3 * math.sin(t * 4)
        for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1)):
            u, v = x + w * dx, y + h * dy
            self.path([(u + l * (1 - 2 * dx), v), (u, v), (u, v + l * (1 - 2 * dy))], AQUA, 3)

    def owl(self, t, x, y, look, face="happy", point=False, size=157):
        dx, dy = hover_offset(t, 3 if point else 6, 7, 2, 41)
        x, y = x + dx, y + dy
        gaze = round(math.degrees(math.atan2(y - look[1], look[0] - x))) % 360
        if t % 5.35 < 0.14 and face in ("happy", "focused"):
            face = "wink"
        owl = owl_pixels(face, gaze, point, int(t * 7) % 8)
        w, h = self.pt(size, size * 48 / 56)
        pic = owl.resize((w, h), Image.Resampling.NEAREST)
        self.image.paste(pic, self.pt(x - size / 2, y - size * 3 / 7), pic)

    def head(self, index, label):
        self.text(58, 44, "A U R O R A", 17, AQUA, BOLD)
        self.path([(192, 32), (192, 57)], MID, 1)
        self.text(214, 44, "Cinder’s field notes", 20, WHITE, BOLD)
        self.text(1220, 44, f"0{index+1}    /    {label.upper()}", 18, DIM, MONO, "rm")

    def footer(self, words):
        if not words:
            return
        size = 27
        while size > 18 and font(round(size * self.s), BOLD).getlength(words) > 1110 * self.s:
            size -= 1
        length = font(round(size * self.s), BOLD).getlength(words) / self.s + 60
        self.box(640 - length / 2, 637, length, 55, "#0b192a", "#2b435b", 26)
        self.text(640, 663, words, size, WHITE, BOLD, "mm")

    def result(self):
        return self.image


def planet(c, t):
    c.head(0, "The photograph")
    c.text(62, 127, "D S C O V R     /     E P I C", 17, AMBER, MONO)
    c.text(56, 205, "Which edge", 70, WHITE, BOLD)
    c.text(56, 281, "bends more?", 70, AQUA, BOLD)
    c.text(62, 358, "Earth and the Moon", 27, WHITE)
    c.text(62, 395, "Image credit   NASA / NOAA / DSCOVR", 17, DIM)
    x, y = 900, 359
    perch = swoop_position((151, 510), (410, 489), (t - 1.3) / 2.1, 43, 9, 41)
    c.owl(t, *perch, (x, y), "curious" if t > 2 else "happy", t > 1.2, 185)
    if 1.7 < t < 10.4:
        c.arc(x, y, 102, -160, -160 + 360 * ease((t - 1.7) / 1.3), AMBER, 4)
        if t > 2.9:
            c.brackets(x - 115, y - 115, 230, 230, t)
            c.box(571, 333, 109, 46, "#0a1826", "#785c32", 21)
            c.text(625, 354, "Moon", 24, AMBER, BOLD, "mm")
            c.arrow((680, 355), (775, 355))
        if 3.85 < t < 7.25:
            # Magnify an original lunar limb detail in a circular inspection lens.
            scale = ease((t - 3.85) / 0.4) * ease((7.25 - t) / 0.38)
            radius = round(94 * scale * c.s)
            if radius > 0:
                u, v = 1100, 312
                lens = (
                    photo()
                    .crop((1103, 864, 1311, 1072))
                    .resize((2 * radius, 2 * radius), Image.Resampling.LANCZOS)
                )
                mask = Image.new("L", lens.size)
                ImageDraw.Draw(mask).ellipse((0, 0, 2 * radius - 1, 2 * radius - 1), fill=255)
                px, py = c.pt(u, v)
                c.image.paste(lens, (px - radius, py - radius), mask)
                c.dot(u, v, 94 * scale, None, AMBER, 4)
                c.path([polar(u, v, 95 * scale, 52), polar(u, v, 139 * scale, 52)], AMBER, 9)
    if t >= 6.2:
        c.arc(897, 359, 270, -83, -83 + 263 * ease((t - 6.2) / 2.3), AQUA, 3)
        if t > 7:
            c.text(1128, 111, "Earth", 23, AQUA, BOLD, "mm")
            c.arrow((1102, 131), (1077, 151), AQUA)
    if t >= 10.4:
        # Equal on-screen arc lengths on the two projected circular outlines.
        distance = ease((t - 10.4) / 4.3) * 151
        for r, color in ((103, AMBER), (270, AQUA)):
            angle = -134 + math.degrees(distance / r)
            c.arc(x, y, r, -134, angle, color, 7)
            u, v = polar(x, y, r, angle)
            c.dot(u, v, 7, WHITE)
            c.pulse(u, v, 9, t * 0.63, color)
        c.text(
            72, 589, "The Moon’s edge turns more." if t >= 14 else "Follow the two sparks.", 25, AMBER, BOLD
        )


def model(c, t):
    c.head(1, "Curvature")
    c.text(640, 112, "Two circles. One flight distance.", 43, WHITE, BOLD, "mm")
    p = ease((t - 5.5) / 4.1)
    for x, r, dist, col in ((310, 96, 2, AMBER), (930, 192, 4, AQUA)):
        y = 373
        c.dot(x, y, r, None, MID, 2)
        for a in range(-90, 270, 15):
            c.path([polar(x, y, r + 4, a), polar(x, y, r + 10 if a % 45 == 0 else r + 6, a)], MID, 1)
        c.path([(x, y), (x, y - r)], MID, 2)
        c.dot(x, y, 4, WHITE)
        c.text(x - 12, y - r / 2, f"r = {dist}", 21, col, MONO, "rm")
        theta = p * 180 / dist
        u, v = polar(x, y, r, -90 + theta)
        if p:
            c.arc(x, y, r, -90, -90 + theta, col, 7)
            c.path([(x, y), (u, v)], col, 1)
            c.arc(x, y, 35, -90, -90 + theta, col, 3)
        c.dot(x, y - r, 6, col)
        c.arrow((u, v), polar(u, v, 47, theta), col, 3)
        c.dot(u, v, 7, WHITE)
        c.text(x, y + 43, f"{round(theta)}°", 36, WHITE, BOLD, "mm")
        if t > 14:
            c.text(x, 600, "κ = 1/2" if dist == 2 else "κ = 1/4", 23, col, BOLD, "mm")
    c.owl(
        t,
        *swoop_position((512, 379), (627, 374), (t - 9.7) / 2.7, -47, 7, 9),
        (310, 272) if t < 11 else (1030, 245),
        "focused",
        True,
        147,
    )
    c.text(580, 482, "SAME ARC LENGTH", 18, DIM, MONO, "mm")
    if t > 14.3:
        c.text(580, 534, "κ = 1 / r", 30, WHITE, BOLD, "mm")


def register(c, t):
    c.head(2, "Inside a chip")
    c.text(60, 129, "One bit changes the picture.", 47, WHITE, BOLD)
    shift = ease((t - 16.3) / 1.15)
    value = 2 << int(shift >= 1)
    # A diagram of a 4-bit unsigned register. The code on the left is illustrative Python.
    for i in range(10):
        x = 640 + i * 52
        for y, k in ((260, -1), (489, 1)):
            c.path([(x, y), (x, y + k * 17), (x + 13 * k, y + k * 30), (x + 13 * k, y + k * 53)], MID, 2)
            c.dot(x + 13 * k, y + k * 53, 3, MID)
    c.box(572, 245, 626, 261, "#0b1c30", "#46738e", 26, 2)
    c.text(607, 282, "4-BIT REGISTER", 19, BLUE, MONO)
    c.text(1160, 282, "RADIUS", 19, DIM, MONO, "rm")
    for i in range(4):
        x = 690 + i * 130
        on = bool(value & (8 >> i)) and shift in (0, 1)
        if t >= 8:
            c.text(x, 339, str(8 >> i), 24, AMBER if on else DIM, MONO, "mm")
        c.box(x - 52, 373, 104, 92, "#143848" if on else "#091527", AQUA if on else MID, 12, 3 if on else 1)
        if not on:
            c.text(x, 414, "0", 53, "#9eb4c8", MONO, "mm")
    bitx = 950 - 130 * shift
    c.box(bitx - 47, 377, 94, 83, "#194552", AQUA, 10, 2)
    c.text(bitx, 415, "1", 54, AQUA, MONO, "mm")
    if 11.9 < t < 16.3:
        c.brackets(890, 365, 120, 108, t)
        for start in (0, 180):
            c.arc(950, 418, 74, start + 165 * t, start + 165 * t + 63, AMBER, 3)
    if 15.6 < t < 18.3:
        c.arrow((954, 213), (813, 213), AMBER, 4)
        c.text(882, 187, "<< 1", 20, AMBER, MONO, "mm")
    c.text(884, 579, "Shifting…" if 0 < shift < 1 else f"radius = {value}", 31, WHITE, BOLD, "mm")
    c.box(60, 224, 435, 211, "#0a1525", "#2d415c", 18)
    c.text(87, 255, "DRAW.PY", 17, DIM, MONO)
    for i, line in enumerate(("radius = 2", "radius = radius << 1", "draw_circle(radius)")):
        active = i == (0 if t < 15.5 else 1 if t < 18.7 else 2)
        y = 303 + i * 47
        if active:
            c.box(83, y - 19, 391, 39, "#26303d", None, 7)
            c.box(83, y - 16, 4, 31, AMBER, None, 1)
        c.text(101, y, line, 26, AMBER if active else DIM, MONO)
    c.owl(
        t,
        *swoop_position((211, 525), (439, 523), (t - 10.9) / 2.3, 23, 4, 33),
        (bitx, 415),
        "cheer" if t > 18.4 else "focused",
        t > 4,
        169,
    )


def recap(c, t):
    c.head(3, "The result")
    if t < 7.7:
        x, y = 896, 344
        r = 103 + 103 * ease(t / 2.3)
        c.dot(x, y, 103, None, MID, 2)
        c.dot(x, y, r, None, AQUA, 4)
        c.path([(x, y), (x + r, y)], AQUA, 2)
        c.dot(x, y, 6, WHITE)
        c.text(x + r / 2, y - 31, f"r = {round(2*r/103,1):g}", 24, WHITE, BOLD, "mm")
        c.text(64, 163, "Double the radius.", 47, WHITE, BOLD)
        if t > 1.6:
            c.text(64, 230, "Half the curvature.", 47, AQUA, BOLD)
        c.text(68, 329, "RADIUS", 18, DIM, MONO)
        c.text(68, 375, "2    →    4", 38, WHITE, BOLD)
        c.text(339, 329, "CURVATURE", 18, DIM, MONO)
        c.text(339, 375, "½    →    ¼", 38, AMBER, BOLD)
        if t > 4:
            c.text(70, 489, "0010   →   0100", 33, AMBER, MONO)
        a = mix(-164, -22, ease(t / 5.3))
        c.owl(t, *polar(x, y, r + 12, a), (x, y), "cheer" if t > 5.8 else "happy", t < 5.8, 164)
    else:
        c.text(63, 146, "One last cut.", 57, WHITE, BOLD)
        c.text(66, 225, "Keep the action. Trim the wait.", 29, AQUA)
        c.owl(
            t, 930 - 180 * ease((t - 10) / 3), 205, (634, 410), "wink" if t > 14 else "curious", True, 186
        )
        trim = ease((t - 12.56) / 0.72)
        g = 236 * (1 - trim)
        for x, w, label, col in [
            (80, 365, "01   PHOTO", AMBER),
            (455 + g, 251, "02   TRACE", AQUA),
            (716 + g, 232, "03   SHIFT", BLUE),
        ]:
            c.box(x, 356, w, 102, "#12263a", col, 12, 2)
            c.text(x + 22, 405, label, 23, col, MONO)
        if g > 36:
            c.box(449, 356, g, 102, "#281c2c", CORAL, 10)
            if g > 110:
                c.text(449 + g / 2, 404, "WAIT", 23, CORAL, BOLD, "mm")
        for i in range(0, 1040, 26):
            c.path([(80 + i, 496), (80 + i, 485 if i % 104 == 0 else 490)], MID)
        if 10.7 < t < 13.9:
            for x in (449, 450 + g):
                c.path([(x, 330), (x, 475)], CORAL, 3)
        c.text(80, 547, "CINDER   /   EDITING THE REPLAY" if t < 14 else "CUT COMPLETE", 20, DIM, MONO)


def scene(index, seconds, width=1280, caption=""):
    if type(index) is not int or index not in range(4) or width not in (768, 960, 1280, 1920):
        raise ValueError("Unknown scene or frame size.")
    if not 0 <= seconds <= DURATIONS[index]:
        raise ValueError("Time is outside this scene.")
    c = Canvas(width, sky=index == 0)
    (planet, model, register, recap)[index](c, seconds)
    c.footer(caption)
    return c.result()
