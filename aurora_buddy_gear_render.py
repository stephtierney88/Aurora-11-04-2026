"""Illustrate a connected or separated pair without loading a 3D renderer."""

from __future__ import annotations

from functools import lru_cache
import math

import numpy as np
from PIL import Image, ImageChops, ImageDraw

from aurora_buddy_dial_render import dial_box
from aurora_buddy_lesson import AQUA, AMBER, BOLD, DIM, MONO, WHITE, font
from aurora_buddy_gears import SIDES


def outline(teeth):
    """Involute flanks in module units, 20° pressure angle and a small running clearance."""
    pitch = teeth / 2
    pressure = math.radians(20)
    base, tip, root = pitch*math.cos(pressure), pitch+1, pitch-1.25
    full = math.tau/teeth
    half = full/4 - .025/pitch
    offset = half + math.tan(pressure)-pressure

    def point(angle, radius):
        return radius*math.cos(angle), radius*math.sin(angle)

    flank = []
    for step in range(8):
        radius = max(base, root) + (tip-max(base, root))*step/7
        alpha = math.acos(base/radius)
        flank.append((offset-(math.tan(alpha)-alpha), radius))
    for tooth in range(teeth):
        center = full*tooth
        yield point(center-full/2, root)
        yield point(center-flank[0][0], root)
        for a, r in flank:
            yield point(center-a, r)
        yield point(center, tip)
        for a, r in reversed(flank):
            yield point(center+a, r)
        yield point(center+flank[0][0], root)


@lru_cache(maxsize=8)
def _wheel(side, teeth, radius):
    """Cache only static geometry and metal color, never poses or application pixels."""
    # Supersample the silhouette. Keep the light fixed while the teeth pass through it.
    r = max(12, radius)
    dim = 2*(r+3)
    center = dim/2
    pitch = r*teeth/(teeth+2)
    mask = Image.new("L", (dim*2, dim*2))
    pen = ImageDraw.Draw(mask)
    scale = 4*pitch/teeth
    pen.polygon([(dim+x*scale, dim-y*scale) for x,y in outline(teeth)], fill=255)
    count = 5 if side == "a" else 6
    for n in range(count):
        angle = math.tau*n/count
        polygon = []
        for ring, span in ((.40, .56), (.71, .75)):
            for i in (range(13) if ring < .5 else reversed(range(13))):
                a = angle + (i/6-1)*math.pi*span/count
                polygon.append((dim+2*pitch*ring*math.cos(a), dim+2*pitch*ring*math.sin(a)))
        pen.polygon(polygon, fill=0)
    y, x = (np.indices((dim, dim), dtype=np.float32)+.5-center)/pitch
    distance = np.hypot(x, y)
    glow = .52 - .17*x - .20*y + .13*np.cos(3*np.arctan2(y, x)+.65)
    glow += .025*np.sin(140*distance) + .16*(distance > .9)
    lo, hi = ((6, 78, 92), (125, 255, 220)) if side == "a" else ((125, 56, 20), (255, 224, 134))
    color = np.array(lo)+np.clip(glow[:, :, None], 0, 1)*(np.array(hi)-np.array(lo))
    tile = Image.fromarray(color.astype("uint8"))
    return mask, tile


def _place(image, side, teeth, pos, radius, angle):
    template, face = _wheel(side, teeth, radius)
    mask = template.rotate(angle, resample=Image.Resampling.BILINEAR).resize(face.size, Image.Resampling.BOX)
    shift = max(1, round(face.width/154))
    x, y = (v-face.width//2 for v in pos)
    image.paste("#050d1e", (x, y+shift*3, x+face.width, y+face.width+shift*3), mask)
    shadow = "#104f61" if side == "a" else "#8c4317"
    image.paste(shadow, (x, y+shift, x+face.width, y+face.width+shift), mask)
    image.paste(face, (x,y), mask)
    edge = ImageChops.subtract(mask, ImageChops.offset(mask, shift, shift))
    image.paste("#baffee" if side == "a" else "#ffedbe", (x, y, x+face.width, y+face.height), edge)


def format_rate(rate):
    """Round only for the legend. Exact gain and the unrounded rate are in status."""
    return f"{float(rate):+.2f}".rstrip("0").rstrip(".").replace("-", "−") if rate else "0"


def paint_gears(image, pair, now, reduced, avoid, preview):
    box, scale = dial_box(image.size, "gears", avoid)
    if scale < .25:
        return box
    draw = ImageDraw.Draw(image)
    def u(n):
        return max(1, round(n*scale))

    def xy(x, y):
        return box[0]+round(x*scale), box[1]+round(y*scale)

    def text(x, y, value, color=WHITE, height=14, style=BOLD, anchor="mm"):
        draw.text(xy(x, y), value, font=font(u(height), style), fill=color, anchor=anchor)

    def circle(x, y, r, fill, outline=None, width=1):
        draw.ellipse((*xy(x-r, y-r), *xy(x+r, y+r)), fill, outline, width=u(width))

    def polar(x, y, radius, degrees):
        a = math.radians(degrees)
        return x+radius*math.cos(a), y-radius*math.sin(a)

    link = pair.link
    active = pair.selected
    rates = pair.rates(preview)
    _, angles = pair.sample(now, reduced)
    a, b = pair.a.teeth, pair.b.teeth
    gap = 0 if link else 32
    module = min((392-gap)/(a+b+2), 194/(max(a,b)+2))
    spread = (a+b)*module/2+gap
    center_a = 362-spread/2+(a-b)*module/4
    center_b = center_a+spread
    draw.rounded_rectangle(box, radius=u(22), fill="#0a192e", outline="#42627f", width=u(1.4))
    for y in (52, 294):
        draw.line((xy(22,y),xy(702,y)), fill="#29445e", width=u(1))
    for x in range(164, 565, 16):
        for y in range(74, 286, 16):
            circle(x,y,.7,"#18304a")
    text(23, 26, "Linked gears" if link else "Independent gears", height=18, anchor="lm")
    if link:
        exact = link.gain
        text(362, 26, f"{active.upper()}  →  {pair.other.upper()}    ·    −{abs(exact)}×", AQUA, 17)
    state = ("PREVIEW" if preview is not None else "STEADY" if reduced else "PAUSED" if pair.paused
             else "RUNNING" if any(rates.values()) else "AT REST")
    text(700, 26, state, AMBER if preview is not None else DIM, 15, MONO, "rm")

    y = 177
    for side, x, caption_x, hue in (("a",center_a,80,AQUA), ("b",center_b,644,AMBER)):
        gear = pair.gear(side)
        label = side.upper()
        if not gear.born:
            text(caption_x, 144, f"{label}  MISSING", DIM, 15, MONO)
            text(x, y, "Removed", DIM, 14)
            continue
        rpm, angle = rates[side], angles[side]
        radius = module*gear.teeth/2
        pos = xy(x, y)
        _place(image, side, gear.teeth, pos, u(radius+module), angle)
        hub = max(12, .28*radius)
        circle(x, y, radius*.78, None, "#123446" if side=="a" else "#854a22")
        circle(x, y, hub+3, "#071226", hue, 1.5)
        circle(x, y, hub, "#133247" if side=="a" else "#482e20", "#526373")
        text(x, y-.5, label, WHITE, min(21, hub*1.25))
        marker = polar(x,y,.82*radius,angle)
        circle(*marker, max(3.5,.07*radius), "#061326")
        circle(*marker, max(2.,.047*radius), WHITE)
        if rpm and not reduced and not pair.paused:
            sign = 1 if rpm>0 else -1
            points = [polar(x,y,radius+module+9,90+sign*i) for i in range(-30,31,2)]
            draw.line([xy(*p) for p in points], hue, width=u(2))
            end = points[-1]
            tail = polar(*end, 9, 30*sign + (0 if sign==1 else 180))
            draw.polygon((xy(*end), *(xy(*polar(*tail, 4, 30*sign+v)) for v in (90, -90))), fill=hue)
        role = ("DRIVER" if side == active else "OUTPUT") if link else ("CONTROL" if side == active else "FREE")
        text(caption_x, 111, f"{label}  /  {role}", hue, 14, MONO)
        rate = format_rate(rpm)
        text(caption_x, 152, rate, WHITE, 32 if len(rate)<6 else 25)
        text(caption_x, 180, "RPM", DIM, 14, MONO)
        text(caption_x, 217, f"{gear.teeth} teeth", hue, 16)
        direction = "Counterclockwise" if rpm>0 else "Clockwise" if rpm<0 else "Stationary"
        text(caption_x, 243, direction, DIM, 13, "regular")

    if preview is not None:
        note = "Preview only. Release on the slider to apply both speeds." if link else "Preview only. Release to apply this speed."
    elif link:
        speed = format_rate(rates[active])
        out = format_rate(rates[pair.other])
        op = "=" if rates[pair.other].denominator in (1,2,4,5,10,20,25,50,100) else "≈"
        note = f"{pair.other.upper()}  =  −({speed} × {pair.gear(active).teeth} / {pair.gear(pair.other).teeth})  {op}  {out} RPM"
    elif len(rates) == 2:
        note = f"Adjusting {active.upper()} only. Link the gears to transfer motion."
    else:
        note = "Link released. Restore the missing gear to reconnect."
    text(362, 320, note, WHITE, 16, MONO if link and preview is None else "regular")
    return box
