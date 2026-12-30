"""The last ferry. A seekable, local Cinder story with actual Aurora ink and effects.

The harbor and the score are authored scenery. Every frame is a pure projection
of the chosen presets and elapsed time. No input, windows or scene discovery.
"""

from __future__ import annotations

import math
import random
from functools import lru_cache

from PIL import Image, ImageDraw

from aurora_avatar_effects import paint_effect
from aurora_avatar_guidance import Aim
from aurora_avatar_ink import _paint_mark
from aurora_avatar_markup import COLORS, Ink, parse_cue, pointer_ink
from aurora_avatar_motion import swoop_position
from aurora_avatar_raster import Raster
from aurora_buddy_lesson import (
    AMBER,
    AQUA,
    BLUE,
    BOLD,
    CORAL,
    DIM,
    INK,
    MONO,
    WHITE,
    Canvas,
    ease,
    font,
    mix,
    polar,
    rgb,
)
from aurora_buddy_speech import Bubble, Reading
from aurora_buddy_tour import DEFAULTS, choices

CHAPTERS = [
    [
        "The last ferry",
        "Hi! I’m Cinder the owl, one of Aurora’s Little Buddies.",
        "I can fly across a scene, look at things, and draw little clues.",
        "See that ferry? It’s making the last trip of the night.",
        "And the lighthouse is dark. Let’s get that light back on!",
    ],
    [
        "Follow my eyes",
        "First, follow my eyes. See the bright star up there?",
        "Now look down at the ferry. Watch what happens when I fly past.",
        "My eyes stay on the boat, even as it moves.",
        "If we lose sight of it, I let go. I won’t guess which boat it was.",
    ],
    [
        "Which buoy?",
        "Three buoys just popped up. Which one has the star?",
        "Four corners frame the whole group. Can you find it before I do?",
        "There! Just two corners are enough to pick it out.",
        "My arrow stops short of the star, so you can still see it.",
    ],
    [
        "Tap without a click",
        "Looks like a button, doesn’t it? Watch for a pulse.",
        "That tap is a drawing. My little glove didn’t click a thing.",
        "I can point with a wand, or wave you over with a hand.",
        "And when you’ve seen the clue, away they go.",
    ],
    [
        "A way through",
        "Oh! Rocks in the channel. Can you spot a gap?",
        "A thin arrow shows the way in. A curved one shows where to turn.",
        "I’ll run my highlighter through the gap, then draw the route.",
        "Now the ferry has a path. I’ll leave the dots and clear the arrows.",
    ],
    [
        "Take flight",
        "The boat has a route. What about me?",
        "Watch the trail behind my wings. I can take the scenic way around.",
        "A little drift makes each flight feel different. I settle right on the mark.",
        "And here’s my best impression of a very serious lighthouse keeper.",
    ],
    [
        "The lantern room",
        "Hmm. A ticket for the lantern room. The print is tiny!",
        "Let’s bring that little symbol closer. It matches our star.",
        "This pretend cabin number can stay under a cover while I point.",
        "The cover is just a drawing. The number is still there underneath.",
    ],
    [
        "Light it up",
        "Here’s a heart for the ferry crew. Let’s move it over a bit.",
        "I can take just the heart away and keep the star in place.",
        "Now, guide that star into the lantern. Ready?",
        "Three, two, one... light!",
    ],
    [
        "Welcome home",
        "There’s the ferry. All the way through, safe and sound.",
        "Look at that reflection! I think this calls for a little celebration.",
        "That’s how I use my eyes, my wings, and a few marks to show you around.",
        "I’m Cinder. Thanks for flying with me!",
    ],
]
SECONDS = 24
TOTAL = SECONDS * len(CHAPTERS)
SIZE = (1280, 720)
STAR = (824, 172)
LIGHT = (1090, 240)
PINK = "#ff89ab"
# Speech starts, in seconds from the start of each scene.
STARTS = (
    (0.3, 5.8, 11.8, 17.8),
    (0.4, 5.8, 11.8, 17.8),
    (1.1, 5.9, 12.85, 17.8),
    (1.0, 5.8, 11.7, 17.8),
    (1.4, 5.75, 11.7, 17.7),
    (1.55, 5.75, 11.7, 17.8),
    (0.25, 5.8, 11.7, 17.8),
    (0.25, 5.75, 11.7, 17.8),
    (0.3, 5.8, 11.75, 17.8),
)


def lines():
    for n, (title, *words) in enumerate(CHAPTERS):
        for start, end, line in zip(STARTS[n], (*STARTS[n][1:], SECONDS), words):
            yield n * SECONDS + start, n * SECONDS + end - 0.08, line


def star(d, x, y, r, color=AMBER, points=5):
    d.polygon(
        [polar(x, y, r if i % 2 == 0 else 0.45 * r, -90 + 180 * i / points) for i in range(points * 2)],
        fill=color,
    )


def window(d, x, y, w, h, light):
    d.rectangle((x - 2, y - 2, x + w + 2, y + h + 2), fill="#15243b")
    d.rectangle((x, y, x + w, y + h), fill=light)
    d.line((x + w // 2, y, x + w // 2, y + h), fill="#75536a", width=1)


@lru_cache(maxsize=2)
def harbor(sky):
    """Immutable background in the same 1280 by 720 drawing space as the tools."""
    sunset = sky == "Sunset"
    rng = random.Random(732)
    im = Image.new("RGB", SIZE)
    d = ImageDraw.Draw(im)
    stops = [
        (0, "#080f24"),
        (100, "#172549" if sunset else "#0d2141"),
        (315, "#934970" if sunset else "#235477"),
        (418, "#ffaf67" if sunset else "#4aa8af"),
        (419, "#1d5266"),
        (560, "#09243d"),
        (720, "#070e21"),
    ]
    for (a, col), (b, next_col) in zip(stops, stops[1:]):
        for y in range(a, b):
            d.line((0, y, 1280, y), fill=rgb(col, next_col, (y - a) / (b - a)))
    for i in range(190):
        x, y = rng.randrange(1280), rng.randrange(63, 343)
        color = rng.choice(("#6d99bd", "#40648a", "#88bed0", "#bac7ee"))
        if i % 11 == 0:
            star(d, x, y, 4, color, 4)
        else:
            d.rectangle((x, y, x + 1, y + 1), color)
    x, y = 168, 202
    d.ellipse((x - 68, y - 68, x + 68, y + 68), "#ffe1a7" if sunset else "#c4f6f8")
    for u, v, r in [(26, -21, 13), (-33, 9, 9), (2, 39, 15), (17, 21, 6), (-11, -39, 6)]:
        d.ellipse((x + u - r, y + v - r, x + u + r, y + v + r), "#f9ce98" if sunset else "#a5e3ea")
    for x, y, w in [(48, 239, 182), (223, 182, 113), (500, 240, 170), (880, 214, 128), (34, 305, 90)]:
        for j in range(4):
            off = rng.randrange(-45, 45)
            d.rectangle(
                (x + off, y + j * 4, x + off + w - j * 27, y + j * 4 + 3),
                "#c37a81" if sunset else "#457796",
            )
    for level, col in enumerate(("#424267" if sunset else "#21486a", "#152e4d", "#12243d")):
        for x in range(-85, 1350, 85):
            top = rng.randint(261 + level * 49, 305 + level * 52)
            d.polygon(
                [(x - 140, 418), (x - 50, top + 26), (x - 20, top + 35), (x, top), (x + 105, 418)], col
            )
    for x in range(-8, 1280, 36):
        y = 399 - rng.randrange(0, 37)
        d.rectangle((x, y, x + 34, 419), "#132439")
        d.polygon([(x - 5, y), (x + 12, y - 13), (x + 39, y)], "#0e1f36")
        for offset in (5, 21):
            if rng.random() > 0.31:
                window(d, x + offset, y + 6, 6, 7, rng.choice(["#ffb374", "#ffdb85", "#9cdcdc"]))
    d.line((0, 418, 1280, 418), "#73a6b1", 2)
    for j in range(280):
        x, y = rng.randrange(1280), rng.randrange(424, 558)
        d.line(
            (x, y, x + rng.randrange(4, 35), y),
            fill=rng.choice(["#163d57", "#36607a", "#204363"]),
            width=2,
        )
    # The light and reflection are added independently of the unlit tower.
    d.polygon(
        [
            (942, 448),
            (983, 403),
            (1020, 400),
            (1056, 381),
            (1134, 386),
            (1200, 412),
            (1280, 418),
            (1280, 461),
            (978, 461),
        ],
        "#08152a",
    )
    d.polygon([(990, 412), (1025, 385), (1117, 369), (1190, 405), (1150, 397), (1060, 399)], "#2b5161")
    d.polygon([(1047, 392), (1066, 264), (1114, 264), (1137, 392)], "#efe2c4")
    d.polygon([(1092, 264), (1114, 264), (1137, 392), (1104, 392)], "#9fb6be")
    for y in [280, 338]:
        w = 25 + int((y - 264) * 0.15)
        d.polygon([(1090 - w, y), (1090 + w, y), (1094 + w, y + 22), (1086 - w, y + 22)], "#c55057")
    window(d, 1086, 313, 10, 14, AMBER)
    d.rounded_rectangle((1080, 365, 1100, 394), 6, fill="#192944")
    d.rectangle((1051, 258, 1129, 269), "#14223b")
    d.rectangle((1061, 220, 1119, 258), "#182944", outline="#8393b0", width=3)
    d.polygon([(1046, 221), (1090, 188), (1134, 221)], "#cd5a60")
    d.line((1090, 183, 1090, 163), "#193251", 4)
    d.ellipse((1085, 159, 1095, 169), fill=AMBER)
    for x in range(1051, 1132, 13):
        d.line((x, 249, x, 260), "#17223d", 3)
    d.line((1050, 248, 1130, 248), "#17223d", 3)
    return im


def ferry(d, x, y, sec):
    def points(seq):
        return [(x + u, y + v) for u, v in seq]

    for i in range(4):
        p = (sec * 0.45 + i / 4) % 1
        cx, cy = x - 33 - 37 * p, y - 54 - 23 * p
        r = 3 + 5 * p
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=rgb("#b9dee3", "#416185", p))
    d.rectangle((x - 38, y - 52, x - 25, y - 25), "#9d414f")
    d.rectangle((x - 40, y - 55, x - 23, y - 48), "#122442")
    d.rectangle((x - 43, y - 27, x + 44, y - 8), "#ffe0ac")
    d.rectangle((x - 12, y - 45, x + 31, y - 28), "#d2e9e8")
    d.rectangle((x - 16, y - 48, x + 34, y - 44), "#ae515e")
    d.line((x + 8, y - 49, x + 8, y - 72), "#d0eddf", 2)
    d.polygon(points([(9, -71), (34, -66), (9, -59)]), fill=CORAL)
    for i in range(5):
        window(d, x - 38 + i * 17, y - 24, 10, 11, AMBER)
    window(d, x - 6, y - 41, 29, 9, "#7ce8fb")
    d.polygon(points([(-62, -10), (71, -14), (50, 10), (-46, 10)]), fill="#09203b")
    d.line(points([(-55, -4), (64, -8)]), fill=CORAL, width=4)
    for i in range(3):
        d.line(
            (x - 72 + i * 9, y + 11 + i * 5, x + 55 - i * 12, y + 11 + i * 5),
            fill=["#86e6eb", "#4f97b1", "#326c88"][i],
            width=2,
        )
    star(d, x + 43, y - 29, 10, "#fff690", 4)


def voyage(n, t):
    return mix(166, 851, ease((n * 24 + t) / 216)), 472 + 5 * math.sin(t * 2.1)


def light(c, sec):
    d = c.d
    # The glow spreads from the lamp. Composite only synthetic scenery.
    x, y = LIGHT
    end = 218 + 68 * math.sin(sec * 0.83)
    layer = Image.new("RGBA", SIZE)
    mask = ImageDraw.Draw(layer)
    mask.polygon([(x, y - 6), (0, end - 100), (0, end + 104), (x, y + 6)], (255, 234, 133, 47))
    for r in range(66, 7, -6):
        mask.ellipse((x - r, y - r, x + r, y + r), (255, 205, 89, 112 - r))
    c.image.paste(layer, (0, 0), layer)
    d.rectangle((1068, 226, 1112, 254), fill="#fff3ae")
    star(d, x, y, 36, WHITE, 4)
    for i in range(12):
        x = 1090 + math.sin(i * 6.4 + sec * 3) * 14
        y = 465 + i * 7
        w = 15 + 3 * i + 12 * math.sin(i + sec * 2)
        d.line((x - w, y, x + w, y), fill=rgb(AMBER, "#163657", i / 14), width=3)


def buoy(c, x, y, symbol):
    c.dot(x, y, 62, "#0a1930", BLUE, 3)
    c.dot(x, y, 49, "#174369", "#526f8e", 2)
    if symbol == 0:
        c.dot(x, y, 26, BLUE)
        c.dot(x + 11, y - 9, 23, "#174369")
    elif symbol == 1:
        star(c.d, x, y, 34, AMBER)
    else:
        c.path([(x, y - 29), (x + 24, y), (x, y + 29), (x - 24, y), (x, y - 29)], PINK, 7)
    c.path([(x - 58, y + 57), (x + 58, y + 57)], "#bc4b64", 12)
    c.path([(x - 41, y + 65), (x + 41, y + 65)], "#ffe1ac", 5)


def norm(coords):
    return tuple(round(v * 1000 / n) for v, n in zip(coords, (1280, 720) * 2))


def flight(start, end, s, sign=-1, seed=7):
    return swoop_position(start, end, s, sign * 76, 9, seed)


class Harbor(Canvas):
    """Draw world space at the Buddy pad's native aspect ratio."""

    def __init__(self, sky, seconds, *, lit=False, boat=None, show_star=True):
        self.s = 1
        self.image = harbor(sky).copy()
        self.d = ImageDraw.Draw(self.image)
        for i in range(12):
            x, y = (i * 733 + 54) % 1240 + 20, 93 + (i * 49) % 206
            star(self.d, x, y, 3 + 1.8 * math.sin(2 * seconds + i), BLUE, 4)
        if show_star:
            star(self.d, *STAR, 28 + 3 * math.cos(seconds * 2), AMBER)
            star(self.d, *STAR, 13, WHITE)
        for i in range(20):
            x, y = 156 + math.sin(i * 6.7 + seconds * 2) * 24, 424 + 6 * i
            w = 13 + 4 * math.sin(i + seconds * 3)
            self.path([(x - w, y), (x + w, y)], "#80bbb9", 2)
        if lit:
            light(self, seconds)
        if boat:
            ferry(self.d, *boat, seconds)

    def actor(self, at, pose, sec, width=182):
        from aurora_buddy_lesson import owl_pixels

        pic = owl_pixels(pose.face, pose.gaze, pose.pointing, int(sec * 6) % 8)
        ratio = width / 56
        height = round(ratio * 48)
        pic = pic.resize((width, height), Image.Resampling.NEAREST)
        self.image.paste(pic, (round(at[0] - width / 2), round(at[1] - height / 2)), pic)

    def ink(self, marks, sec):
        pen = Raster(self.image)
        pen.d = ImageDraw.Draw(self.image, "RGBA")
        for mark in marks:
            if mark.effect:
                paint_effect(pen, mark, *SIZE, 1, sec, False, COLORS.get(mark.color, mark.color), ())
            else:
                _paint_mark(pen, mark, *SIZE, 1, int(sec * 2) % 2 == 0, now=sec)


def wrap(words, limit, size):
    lines = [""]
    for word in words.split():
        text = (lines[-1] + " " + word).strip()
        if font(size, BOLD).getlength(text) > limit:
            lines.append(word)
        else:
            lines[-1] = text
    return lines


def _ink(name, *xy, paint="Gold", width=5, **properties):
    return Ink(1, name, norm(xy), paint, width, **properties)


def _effect(name, x, y, style, t, *, color="Gold", size=60, rate=4, angle=0):
    _, _, args = parse_cue(("demo", name, *norm((x, y)), style, color, size, 80, rate, angle))
    return pointer_ink(1, name, args, t)


def _greet(c, t, x, y):
    a = flight((-102, 307), (313, 302), t / 2.25, -1)
    c.owl(t, *a, (676, 249), "wink" if 3.1 < t < 3.8 else "happy", False, 252)
    if t > 1.1:
        c.text(479, 230, "The last ferry", 65, WHITE, BOLD)
        c.text(484, 296, "with Cinder the owl", 34, AQUA, BOLD)
    if 2.7 < t < 5.9:
        c.ink([_effect("glove", 442, 259, "wave", 2.7, size=52)], t)


def _intro(c, t, x, y):
    if t < 6:
        _greet(c, t, x, y)
    else:
        pos = flight((313, 302), (677, 295), (t - 6) / 4.7, -1)
        if t >= 11:
            pos = flight((677, 295), (470, 255), (t - 11) / 3, 1)
        aim = LIGHT if t > 17.7 else (x, y - 29) if t > 11 else STAR
        c.owl(t, *pos, aim, "surprised" if t > 17.8 else "curious", True, 211)
        if t < 11:
            c.ink([_effect("scope", *STAR, "orbit", 6, size=77, color="Mint")], t)
        elif t > 17.8:
            c.ink([_ink("brackets", 1012, 145, 1168, 404, paint="Sky", motion="breathe")], t)
        else:
            c.ink([_ink("smart_arrow", x - 65, y - 51, x + 65, y + 7, aim=Aim(315, 12, 100))], t)


def _eyes(c, t, x, y):
    if t < 6:
        point = STAR
        c.ink([_effect("scope", *STAR, "orbit", 0, color="Mint", size=83)], t)
    else:
        point = x, y - 27
        if t < 19:
            c.ink([_ink("brackets", x - 78, y - 84, x + 79, y + 14, paint="Sky")], t)
    a = flight((477, 285), (796, 306), (t - 8) / 4.5, -1)
    if t > 12.5:
        a = flight((796, 306), (205, 298), (t - 12.5) / 4.9, -1, 4)
    if t >= 19:
        c.box(x - 108, 383, 216, 130, "#183654", "#7395ad", 23, 2)
        c.text(x, 448, "Out of view", 21, DIM, BOLD, "mm")
        point = (a[0] + 2, a[1])
    c.owl(t, *a, point, "confused" if t > 19 else "focused", t < 8, 221)
    c.box(482, 76, 316, 45, "#0e2539", "#366080", 21, 2)
    c.text(640, 97, "Gaze released" if t > 19 else "Gaze locked", 22, AQUA, BOLD, "mm")


def _find(c, t):
    c.owl(t, 234, 290, (760, 314), "wink" if 13 < t < 13.7 else "curious", t > 13, 198)
    for i, x in enumerate((516, 760, 1004)):
        y = round(314 + 5 * math.sin(2 * t + i) + 271 * (1 - ease((t - i * 0.31) / 1.2)))
        buoy(c, x, y, i)
    if 5.75 < t < 12.75:
        c.ink([_ink("corners", 420, 206, 1099, 417, paint="Sky", motion="breathe", size=66)], t)
    elif t >= 12.75:
        marks = [_ink("brackets", 674, 225, 845, 399, paint="Mint", motion="breathe")]
        if t > 17.7:
            marks.append(_ink("smart_arrow", 691, 246, 829, 380, aim=Aim(270, 10, 106)))
        c.ink(marks, t)


def _tap(c, t, signal):
    c.owl(
        t,
        259,
        305,
        (755, 296),
        "happy" if t < 12 else "wink" if 18.7 < t < 19.5 else "cheer",
        t < 7,
        202,
    )
    buoy(c, 755, 299, 1)
    marks = []
    if 3.35 < t < 11.7:
        marks.append(_effect("pulse", 755, 299, signal.lower(), 3.35, size=112, color="Mint", rate=3))
    if 5.78 < t < 11.7:
        marks.append(_effect("glove", 719, 336, "tap", 5.8, size=105, color="Sky", angle=28))
    if 11.7 <= t < 14:
        marks.append(_effect("pointer", 711, 349, "wand", 11.7, size=94, color="Gold", angle=32))
    if 14 <= t < 19.4:
        marks.append(_effect("glove", 571, 198, "wave", 14, size=91, angle=10))
    if t > 17.8:
        c.text(755, 110, "Visual cues only", 27, WHITE, BOLD, "mm")
    c.ink(marks, t)


def _channel(c, t):
    c.owl(t, 224, 303, (681, 332), "surprised" if t < 3.5 else "focused", t > 6, 198)
    c.box(389, 103, 824, 409, "#103c55", "#478e9d", 25, 3)
    c.text(420, 141, "THE CHANNEL   /   MAP", 18, AQUA, MONO)
    for a in range(9):
        for b in range(3):
            c.dot(442 + a * 89, 211 + b * 115, 2, "#39788c")
    for x, y, sz in [
        (576, 223, 57),
        (650, 230, 38),
        (783, 204, 31),
        (697, 414, 76),
        (940, 369, 61),
        (1025, 375, 33),
    ]:
        for r, color in [(sz + 13, "#20546b"), (sz, "#0a263e"), (0.75 * sz, "#476e84")]:
            c.d.polygon(
                [polar(x, y, r * (0.79 + 0.1 * math.sin(i)), i * 45) for i in range(8)], fill=color
            )
    marks = []
    if 5.7 < t < 21:
        marks.append(_ink("stick_arrow", 460, 411, 616, 326, paint="Gold", width=6))
    if 8.5 < t < 21:
        marks.append(_ink("arc_arrow", 782, 282, 1017, 189, paint="Sky", width=6))
    if 11.65 < t < 21:
        delta = round(217 * ease((t - 11.8) / 1.65))
        if delta:
            marks.append(_ink("highlighter", 596, 315, 596 + delta, 315, paint="Mint", width=12))
    c.ink(marks, t)
    num = round(24 * ease((t - 15.55) / 2.55))
    for j in range(num):
        p = j / 23.0
        x = 468 + p * 609
        y = 434 - p * 232 - 36 * math.sin(p * 6.28)
        c.dot(x, y, 5, WHITE)
    if 0 < num < 24:
        c.ink([_effect("pointer", round(x), round(y), "quill", 15.55, color="Gold", angle=223)], t)
    star(c.d, 1090, 198, 22, AMBER)


def _spin(c, t, path):
    p = ease((t - 1.8) / 10.1)

    def route(v):
        if path == "Swoop":
            if v < 0.5:
                return flight((294, 315), (815, 294), 2 * v, -1)
            return flight((815, 294), (294, 315), 2 * v - 1, 1)
        a = math.tau * v
        return (568 - 274 * math.cos(a), 293 + 104 * math.sin(2 * a))

    a = route(p)
    if t < 14:
        for j in range(61):
            v = p - j / 180
            if v <= 0:
                break
            c.dot(*route(v), max(1, 5 - j / 14), rgb(AQUA, "#366581", j / 61))
        c.text(636, 101, path, 30, WHITE, BOLD, "mm")
    if t >= 12:
        star(c.d, 765, 280, 14, AMBER)
        a = flight((294, 315), (765, 280), (t - 12.45) / 3.6, -1, 66)
    if t > 17.8:
        a = (765, 280)
        c.box(130, 206, 407, 150, INK, "#43617b", 24, 2)
        c.text(163, 252, "ON DUTY", 22, AQUA, MONO)
        c.text(163, 301, "Very serious.", 35, WHITE, BOLD)
    face = "happy" if t < 17.8 else "focused" if t < 22 else "goofy"
    c.owl(t, *a, LIGHT, face, False, 204 if t < 17.8 else 264)


def _ticket(c, t):
    c.owl(t, 221, 304, (707, 330), "curious" if t < 11 else "focused", True, 194)
    c.box(401, 128, 741, 350, "#ffedcb", "#fbb454", 28, 5)
    c.text(451, 187, "LANTERN ROOM", 36, INK, BOLD)
    c.text(1093, 187, "PASS   01", 22, "#365066", MONO, "rm")
    c.path([(450, 232), (1091, 232)], "#c8ad84", 2)
    c.text(453, 295, "CABIN", 18, "#465a60", MONO)
    c.text(450, 355, "A  0  7", 44, INK, BOLD)
    c.text(449, 431, "FICTIONAL TICKET", 16, "#6a6058", MONO)
    c.dot(961, 329, 59, "#34516b", INK, 3)
    star(c.d, 961, 329, 19, AMBER)
    if 5.6 < t < 12.1:
        piece = c.image.crop((921, 289, 1001, 369)).resize((194, 194), Image.Resampling.LANCZOS)
        mask = Image.new("L", (194, 194))
        ImageDraw.Draw(mask).ellipse((1, 1, 192, 192), fill=255)
        c.image.paste(piece, (860, 228), mask)
        c.dot(957, 325, 96, None, AMBER, 6)
        c.path([(1023, 395), (1075, 449)], "#b27831", 15)
    if 11.8 < t < 21.8:
        c.ink(
            [
                _ink("blackout", 442, 315, 627, 398, paint="Ink"),
                _ink("filled_arrow", 722, 384, 881, 350, paint="Mint", width=7),
            ],
            t,
        )


def _light(c, t):
    c.owl(t, 233, 288, LIGHT, "love" if t < 6 else "cheer" if t > 22 else "curious", t > 7, 219)
    x, y = flight((787, 327), LIGHT, (t - 12.25) / 4.3, -1, 13)
    star(c.d, x, y, 31, AMBER)
    star(c.d, x, y, 13, WHITE)
    if t < 7.5:
        x = 428 + round(90 * ease((t - 3) / 1.5))
        c.ink(
            [_ink("heart", x, 235, x + 191, 405, paint="Pink", width=7, motion="draw", started=0.55)], t
        )
    if 17.8 < t < 22.84:
        number = 3 if t < 19.1 else 2 if t < 20.2 else 1
        c.text(646, 250, str(number), 100, AMBER, BOLD, "mm")
    if t >= 22.84:
        c.ink([_effect("pulse", *LIGHT, "beacon", 22.84, size=106, color="Gold")], t)


def _home(c, t, x, y, finale):
    a = flight((250, 300), (611, 279), t / 4, -1)
    c.owl(
        t,
        *a,
        (x, y) if t < 6 else (1038, 356),
        "cheer" if t < 16 else "love" if t < 21 else "wink",
        t < 9,
        214,
    )
    if t < 5.2:
        c.ink([_ink("brackets", x - 76, y - 82, x + 78, y + 20, paint="Sky", motion="breathe")], t)
    if 5.7 < t < 8.7:
        c.ink([_effect("scope", 1090, 498, "orbit", 5.8, color="Gold", size=61)], t)
    if t > 8.8:
        marks = [
            (
                _effect("cloud", 882, 292, "fireflies", 8.8, size=102, color="Rainbow")
                if finale == "Fireflies"
                else _ink("heart", 789, 197, 963, 348, paint="Pink", motion="draw", started=8.8)
            )
        ]
        if 12 < t < 17:
            marks.append(_effect("pointer", 414, 226, "quill", 12, angle=45, color="Gold"))
        if t > 18:
            marks.append(_effect("glove", 422, 227, "wave", 18, color="Mint", size=70))
        c.ink(marks, t)
    if t > 19:
        c.text(631, 108, "See you around!", 37, WHITE, BOLD, "mm")


def chapter(n, t, presets):
    sky, path, signal, finale = choices(presets)
    boat = voyage(n, t)
    c = Harbor(
        sky,
        t,
        lit=n == 8 or n == 7 and t >= 22.84,
        boat=boat if n != 4 else None,
        show_star=n not in (2, 3, 5, 6, 7),
    )
    if n == 0:
        _intro(c, t, *boat)
    elif n == 1:
        _eyes(c, t, *boat)
    elif n == 2:
        _find(c, t)
    elif n == 3:
        _tap(c, t, signal)
    elif n == 4:
        _channel(c, t)
    elif n == 5:
        _spin(c, t, path)
    elif n == 6:
        _ticket(c, t)
    elif n == 7:
        _light(c, t)
    else:
        _home(c, t, *boat, finale)
    return c


def frame(seconds, presets=DEFAULTS):
    """Each frame can be previewed independently without replaying earlier cues."""
    if type(seconds) not in (float, int) or not 0 <= seconds < TOTAL:
        raise ValueError("Choose a time within the tour.")
    n = int(seconds // SECONDS)
    t = seconds - n * SECONDS
    c = chapter(n, t, presets)
    c.d.rectangle((0, 0, 1280, 60), fill="#061125")
    star(c.d, 43, 29, 12, AQUA, 4)
    c.text(69, 29, "CINDER    /    LITTLE BUDDY", 19, AQUA, BOLD)
    c.text(1234, 29, f"{n+1:02}    /    {CHAPTERS[n][0].upper()}", 21, WHITE, MONO, "rm")
    c.box(43, 567, 1194, 120, "#0f233a", "#38758d", 24, 2)
    c.text(83, 625, "Cinder", 27, AQUA, BOLD)
    c.path([(201, 595), (201, 657)], "#456486", 2)
    i = max((j for j, value in enumerate(STARTS[n]) if value <= t), default=0)
    text = CHAPTERS[n][i + 1]
    if t >= STARTS[n][i]:
        b = Bubble(text, Reading(rate=24), clock=lambda: 0)
        b.clock = lambda: t - STARTS[n][i]
        b.advance()
        words = wrap(b.text, 917, 29)
        for row, line in enumerate(words):
            c.text(235, 625 + 37 * row - 18 * (len(words) - 1), line, 29, WHITE, BOLD)
        if not b.done:
            c.d.polygon(((1185, 615), (1202, 627), (1185, 639)), fill=BLUE)
    c.path([(60, 705), (1220, 705)], "#233954", 4)
    c.path([(60, 705), (60 + 1160 * seconds / TOTAL, 705)], AQUA, 4)
    return c.result()
