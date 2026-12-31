"""Clocked illustration of one simulated path. Draw only into the owner's RGBA surface."""

from __future__ import annotations

import math

from aurora_buddy_dial import HISTORY, HORIZON
from aurora_buddy_lesson import AQUA, AMBER, BOLD, DIM, MONO, WHITE, font, rgb


def dial_box(size, kind, avoid=()):
    """Try the open side, then the other corners. Never reposition an existing drawing."""
    w, h = size
    factor = min(w / 1280, h / 720)
    if kind == "rotor":
        factor = min(factor, w / 1350)
    elif kind == "gears":
        factor = min(factor, 3.)
    panel = (724, 346) if kind == "gears" else (506, 280)
    width, height = (round(v*factor) for v in panel)
    pad = max(1, round(44 * factor))
    left = pad if kind == "rotor" else (w-width)//2
    top = round(.38*h-height/2)
    candidates = [(left, top), (left, round(.12*h)), (left, pad), (left, h-height-pad)]
    if kind != "rotor":
        candidates.extend((x, y) for x in (pad, w-width-pad) for y in (pad, h-height-pad))

    def overlap(pos):
        x, y = pos
        return sum(max(0, min(x+width, c)-max(x, a)) * max(0, min(y+height, d)-max(y, b))
                   for a, b, c, d in avoid)

    x, y = min(candidates, key=overlap)
    return (x, y, x+width, y+height), factor


def paint_dial(draw, size, dial, now, reduced, avoid, preview=None, waiting=False):
    """The filled bead follows committed state. A drag changes only the dotted forecast."""
    box, scale = dial_box(size, dial.kind, avoid)
    if scale < .25:
        return box
    left, top = box[:2]

    def u(n):
        return max(1, round(n * scale))

    def xy(x, y):
        return left + round(x * scale), top + round(y * scale)

    def dot(pos, radius, fill, outline=None, width=1):
        x, y = pos
        r = u(radius)
        draw.ellipse((x-r, y-r, x+r, y+r), fill, outline, width=u(width))

    def text(x, y, value, color, height=15, style=BOLD, anchor="lm"):
        draw.text(xy(x, y), value, font=font(u(height), style), fill=color, anchor=anchor)

    def point(angle, radius=88):
        a = math.radians(angle)
        return xy(132 + radius*math.cos(a), 139 - radius*math.sin(a))

    age, angle = dial.sample(now, reduced)
    speed = dial.rpm if preview is None else preview
    delta = speed * 6 * HORIZON
    forecast = angle + delta
    rotor = dial.kind == "rotor"
    accent = AMBER if preview is not None else AQUA
    state = ("LOADING" if waiting else "PREVIEW" if preview is not None else "STEADY" if reduced
             else "PAUSED" if dial.paused else "STOPPED" if not speed else "RUNNING")
    draw.rounded_rectangle(box, radius=u(22), fill="#0a192e", outline="#42627f", width=u(1.3))
    dot(xy(132, 139), 113, "#0e213b", "#243f60")
    for n in range(60):
        main = n % 5 == 0
        draw.line([point(6*n, 101), point(6*n, 109 if main else 104)],
                  fill="#84adc5" if main else "#405b79", width=u(1.7 if main else .8))
    dot(xy(132, 139), 88, "#0b192e", "#355571", 1.6)
    dot(xy(132, 139), 74, None, "#233957")
    # Split at rate changes as well as at a fixed time interval, including reversals.
    for start, end in dial.trace(age):
        steps = max(1, math.ceil(abs(end-start)/3))
        for i in range(steps):
            a, b = start+(end-start)*i/steps, start+(end-start)*(i+1)/steps
            draw.line([point(a), point(b)], fill=rgb("#147c81", AQUA, (i+1)/steps), width=u(5))
    if delta:
        steps = max(1, math.ceil(abs(delta)/6))
        for i in range(1, steps):
            dot(point(angle + delta*i/steps, 74), 1.65, AMBER)
        dot(point(forecast, 74), 6, "#0b192e", AMBER, 2.5)
    bead = point(angle)
    dot(bead, 12, "#154b56")
    dot(bead, 8, AQUA, WHITE, 2)
    text(132, 106, state, accent, 13, MONO, "mm")
    text(132, 138, str(speed).replace("-", "−"), WHITE, 37, BOLD, "mm")
    text(132, 170, "RPM", DIM, 14, MONO, "mm")
    text(263, 44, "Rotor speed" if rotor else "Orbital speed", WHITE, 24)
    direction = "Counterclockwise" if speed > 0 else "Clockwise" if speed < 0 else "At rest"
    text(264, 78, direction, accent, 17)
    draw.line([xy(264, 103), xy(479, 103)], fill="#28425c", width=u(1))
    dot(xy(270, 128), 4.5, AQUA)
    text(284, 128, "Simulated trail", WHITE)
    text(284, 151, f"Last {HISTORY:g} s", DIM, 14, "regular")
    dot(xy(270, 185), 4.5, None, AMBER, 2)
    text(284, 185, "Prediction", WHITE)
    text(284, 208, f"{abs(delta):g}° in the next {HORIZON:g} s", AMBER, 15, "regular")
    text(264, 249, "If played at this speed" if waiting or dial.paused or reduced or preview is not None
         else "At constant speed", DIM, 14, "regular")
    return box
