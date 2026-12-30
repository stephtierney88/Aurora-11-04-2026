"""Procedural test pixels and operator readout for visual tracking practice.

Geometry is private to the scene, scorer and explicit selection. Never paint a
guide, measurement or forecast into the tracker's input.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from aurora_avatar_raster import render_overlay
from aurora_buddy_targets import Rect

SIZE = (960, 540)
FPS = 20
COUNT = 120
COVER_AT = 46
UNCOVER_AT = 76
CASES = ("flight", "cover", "twins")
MINT = "#68eed3"
ICE = "#8fdaff"
GOLD = "#ffcf74"
WHITE = "#f1f7ff"
MUTED = "#a4bdd9"
LILAC = "#cfb8ff"


@lru_cache(maxsize=14)
def _font(size, bold):
    for family in (("segoeuib.ttf", "segoeui.ttf"), ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(family[0 if bold else 1], size)
        except OSError:
            continue
    return ImageFont.load_default()


def _text(draw, x, y, text, size, color, bold=False, anchor="lm"):
    draw.text((x, y), text, font=_font(size, bold), fill=color, anchor=anchor)


def _star(p, x, y, r, paint):
    k = r * 0.28
    p.polygon(
        [
            (x, y - r),
            (x + k, y - k),
            (x + r, y),
            (x + k, y + k),
            (x, y + r),
            (x - k, y + k),
            (x - r, y),
            (x - k, y - k),
        ],
        fill=paint,
    )


@lru_cache(maxsize=1)
def _sky():
    w, h = SIZE
    y, x = np.ogrid[:h, :w]
    rgb = np.full((h, w, 3), (7, 16, 34), dtype=np.float32)
    for a, b, r, light in (
        (700, 320, 360, (24, 27, 63)),
        (100, 390, 265, (5, 50, 65)),
        (690, 130, 460, (2, 13, 24)),
    ):
        rgb += np.exp(-((x - a) ** 2 + (y - b) ** 2) / r**2)[:, :, None] * light
    im = Image.fromarray(rgb.astype(np.uint8))
    d = ImageDraw.Draw(im)
    rng = random.Random(426)
    for _ in range(195):
        u, v = rng.randrange(0, w), rng.randrange(105, 367)
        d.ellipse((u, v, u + 1, v + 1), fill=rng.choice(("#445379", "#465f7d", "#637697")))
    for u, v, r in (
        (68, 182, 5),
        (255, 145, 4),
        (485, 145, 4),
        (774, 121, 3),
        (886, 182, 5),
        (554, 333, 3),
    ):
        _star(d, u, v, r, "#9cabda")
    for n, color in enumerate(("#253c5a", "#172c4b", "#10203b")):
        path = [
            (i, 326 + 17 * n + 24 * math.sin(i / 103.0 + 3 * n) + 8 * math.sin(i / 24.0 + n))
            for i in range(0, w + 6, 6)
        ]
        d.polygon([(0, h), *path, (w, h)], fill=color)
    for idx in range(44):
        u = rng.randrange(0, w)
        v = 372 + rng.randrange(-6, 12)
        b = rng.randrange(10, 40)
        d.rectangle((u, v - b, u + 20, v), fill="#0b192c")
        d.polygon([(u - 3, v - b), (u + 10, v - b - 7), (u + 23, v - b)], fill="#0b192c")
        for j in range(2):
            if rng.random() < 0.65:
                d.rectangle((u + 4 + j * 7, v - b + 5, u + 6 + j * 7, v - b + 9), fill="#a37756")
    d.rectangle((0, 378, w, h), fill="#091527")
    d.line((42, 378, 918, 378), fill="#2b425e")
    return im


@lru_cache(maxsize=2)
def _lamp(twin):
    """A small faceted lantern with a bright central emblem and colored glass."""
    size = 136
    y, x = np.ogrid[:size, :size]
    glow = "#ffac52" if twin else "#e780cf"
    radius = (x - 68) ** 2 + (y - 66) ** 2
    halo = Image.new("RGBA", (size, size), glow)
    halo.putalpha(Image.fromarray((np.exp(-radius / 975.0) * 124).astype(np.uint8)))
    im = Image.new("RGBA", (size * 3, size * 3))
    d = ImageDraw.Draw(im)
    dark, hot, edge, center = (
        ("#692735", "#e56130", "#ffb54d", "#fff1a9")
        if twin
        else ("#472049", "#9b467d", "#ff95aa", "#ffddbd")
    )

    def pts(values):
        return [(3 * (u + 68), 3 * (v + 68)) for u, v in values]

    def box(a, b, c, e):
        return [3 * (n + 68) for n in (a, b, c, e)]

    d.ellipse(box(-5, -43, 5, -33), outline=GOLD, width=4)
    d.line(pts([(0, 32), (0, 43)]), fill=GOLD, width=4)
    for i in range(-2, 3):
        d.line(pts([(i, 42), (i * 2, 53 - abs(i))]), fill=edge, width=4)
    d.ellipse(box(-3, 38, 3, 44), fill=GOLD)
    for r, color in ((30, dark), (28, hot), (21, edge), (12, center)):
        d.rounded_rectangle(box(-r, -28, r, 28), radius=3 * min(r, 20), fill=color)
    for k in range(-16, 18, 8):
        d.line(pts([(-26, k), (26, k)]), fill=hot, width=2)
    for k in (-33, 26):
        d.rounded_rectangle(box(-16, k, 16, k + 7), radius=6, fill=dark, outline=GOLD, width=3)
        d.line(pts([(-10, k + 3), (10, k + 3)]), fill=edge, width=3)
    d.polygon(pts([(0, -18), (16, 0), (0, 18), (-16, 0)]), fill=dark, outline=center, width=3)
    if twin:
        _star(d, 204, 204, 34, center)
    else:
        d.ellipse(box(-7, -7, 7, 7), outline=center, width=7)
    halo.alpha_composite(im.resize((size, size), Image.Resampling.LANCZOS))
    return halo


@dataclass(frozen=True)
class Scene:
    pixels: Image.Image
    star: Rect
    other: Rect
    covered: bool


def _box(x, y):
    return Rect(x - 32, y - 36, x + 32, y + 36)


def scene(case, index):
    """Render one clean input frame, with truth kept separately for evaluation."""
    if case not in CASES or type(index) is not int or not 0 <= index < COUNT:
        raise ValueError("Choose a frame from a known synthetic scene.")
    t = index / (COUNT - 1)
    x = round(346 + 480 * t)
    y = round(227 - 48 * math.sin(math.tau * t))
    u = round(826 - 480 * t)
    v = y if case == "twins" else 305
    im = _sky().copy()
    im.paste(_lamp(case == "twins"), (u - 68, v - 68), _lamp(case == "twins"))
    im.paste(_lamp(True), (x - 68, y - 68), _lamp(True))
    covered = case == "cover" and COVER_AT <= index < UNCOVER_AT
    if covered:
        d = ImageDraw.Draw(im)
        d.rounded_rectangle(
            (x - 45, y - 55, x + 45, y + 61), 12, fill="#162239", outline="#6a7c99", width=2
        )
        for i in range(4):
            d.line((x - 26, y + 7 + 9 * i, x + 26, y - 19 + 9 * i), fill="#344965", width=4)
    return Scene(im, _box(x, y), _box(u, v), covered)


def render(sample, board, case, index, reading, *, waiting=False):
    """Post-process only the presentation copy. Predictions never position the guide."""
    im = render_overlay(board, SIZE, background=sample.pixels) if board else sample.pixels.convert("RGBA")
    d = ImageDraw.Draw(im)
    _star(d, 50, 34, 10, MINT)
    _text(d, 71, 34, "A U R O R A    /    L I T T L E   B U D D Y", 13, MINT, True)
    _text(d, 918, 34, "Visual practice    /    Synthetic frames", 15, MUTED, False, "rm")
    title = {
        "flight": "Follow the selected lantern",
        "cover": "When the lantern disappears",
        "twins": "When two lanterns look alike",
    }[case]
    _text(d, 42, 80, title, 33, WHITE, True)
    _text(d, 918, 81, f"{index+1:03d}  /  {COUNT}", 16, ICE, True, "rm")
    active = reading.get("bounds") is not None and not waiting
    prediction = reading.get("prediction")
    if waiting:
        state = "Ready"
        caption = "Choose a scene to follow the star, or pick either lantern."
    elif active:
        state = "Tracking"
        caption = "The gold arrow and the corners follow the measured image."
    else:
        state = "Released"
        caption = reading.get("reason", "Select a visible lantern to start again.")
    color = MINT if active or waiting else GOLD
    d.ellipse((43, 406, 52, 415), fill=color)
    _text(d, 64, 410, state, 21, color, True)
    _text(d, 199, 411, caption, 16, WHITE)
    d.line((42, 439, 918, 439), fill="#273e56")
    labels = [
        (42, "Image match", f"{reading['confidence']:.0%}" if active else "—", ICE),
        (212, "Position uncertainty", f"± {reading['uncertainty_px']:.1f} px" if active else "—", ICE),
        (462, "Forecast  /  100 ms", "—", LILAC),
        (760, "Scene time", f"{index/FPS:.2f} s", WHITE),
    ]
    if active and prediction:
        a, b, c, e = reading["bounds"]
        u, v = prediction["center"]
        labels[2] = (462, "Forecast  /  100 ms", f"{u-(a+c)/2:+.0f} x   {v-(b+e)/2:+.0f} y  px", LILAC)
    for x, label, value, ink in labels:
        _text(d, x, 461, label, 14, MUTED)
        _text(d, x, 487, value, 18, ink, True)
    d.rounded_rectangle((42, 515, 918, 519), radius=2, fill="#273956")
    d.rounded_rectangle((42, 515, 42 + round(876 * (index + 1) / COUNT), 519), radius=2, fill=color)
    return im
