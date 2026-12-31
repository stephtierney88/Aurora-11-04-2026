"""Read-only route preview. Project only authored geometry, never desktop pixels."""

from __future__ import annotations

from dataclasses import dataclass
import math

from PIL import ImageDraw

from aurora_avatar_routes import build, envelope, profile_of
from aurora_buddy_lesson import BOLD, font


def crosses(plan, rect):
    """Test the polyline against a rectangle expanded by the avatar's safety margins."""
    if not rect:
        return False
    plan = plan.guide
    x, y, u, v = rect
    mx, my = envelope(plan.size)
    box = ((x - mx, u + mx), (y - my, v + my))
    for a, b in zip(plan.samples, plan.samples[1:] or plan.samples):
        lo, hi = 0.0, 1.0
        for start, end, (left, right) in zip(a, b, box):
            if start == end:
                if not left <= start <= right:
                    break
            else:
                t, s = (left - start) / (end - start), (right - start) / (end - start)
                lo, hi = max(lo, min(t, s)), min(hi, max(t, s))
                if lo > hi:
                    break
        else:
            return True
    return False


@dataclass(frozen=True)
class Preview:
    plan: object
    selected: int
    ms: int
    pace: str
    generation: int
    region: tuple
    knob: str = "p"
    cursor: bool = False
    flow: bool = False

    def current(self, ink):
        return (
            ink.board.listening
            and ink.board.visible
            and ink.link.generation == self.generation
            and ink.link.viewport == self.plan.size
            and ink.region == self.region
        )


def prepare(ink, command, size, selected=-1, *, origin=None, knob="p", cursor=False):
    if command.tool != "route":
        raise ValueError("Enter a route first.")
    if origin is None:
        origin = ink.board.character_frame(size)[0]
    points = ink.route_points(command, size=size)
    curve, pace, ms = command.value[:3]
    plan = build(origin, points, size, curve, ink.route_handles(command, size=size))
    plan = plan.timed(profile_of(command.value), pace, ms, ink.region)
    return Preview(plan, selected, ms, pace, ink.link.generation, ink.region, knob, cursor)


def paint(image, preview):
    """Scale from physical monitor coordinates even when the overlay is rendered at half size."""
    draw = ImageDraw.Draw(image)
    path = preview.plan.guide
    w, h = image.size
    width, height = path.size
    scale = min(w / 1280, h / 720)
    line = max(1, round(1.45 * scale))
    dark, mint, gold = "#061728", "#79ffe1", "#ffce78"

    def point(p):
        return round(p[0] * w / width), round(p[1] * h / height)

    def circle(x, y, r, color, border, stroke):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color, outline=border, width=stroke)

    spacing = 13 * min(width / 1280, height / 720)
    for p in (() if preview.flow else path.dots(spacing)):
        x, y = point(p)
        circle(x, y, max(2, round(3.5 * scale)), mint, dark, line)
    # Hollow chevrons show direction on each leg, independent of the chosen pace.
    if path.length and not preview.flow:
        for left, right in zip(path.arrivals, path.arrivals[1:]):
            if right - left < 5 * spacing:
                continue
            middle = (left + right) / 2 / path.length
            x, y = point(path.at(middle))
            a, b = point(path.at(middle - 0.35 * spacing / path.length))
            angle = math.atan2(y - b, x - a)
            arms = [
                (x - round(10 * scale * math.cos(angle + t)), y - round(10 * scale * math.sin(angle + t)))
                for t in (-0.62, 0.62)
            ]
            for color, weight in ((dark, 4 * line), (mint, 2 * line)):
                draw.line([arms[0], (x, y), arms[1]], fill=color, width=weight, joint="curve")
    face = font(max(9, round(14 * scale)), BOLD)
    selected = preview.selected
    if selected >= 0 and path.controls:
        for j, k in enumerate(("a", "b")):
            x, y = point(path.controls[2 * selected + j])
            source = point(path.stops[selected + j])
            color = gold if preview.knob == k else "#add5ff"
            r = max(8, round(14 * scale))
            for tint, thickness in ((dark, line * 3), (color, line)):
                draw.line((source, (x, y)), fill=tint, width=thickness)
            diamond = [(x - r, y), (x, y - r), (x + r, y), (x, y + r)]
            draw.polygon(diamond, fill=dark, outline=color, width=line)
            draw.text((x, y), k.upper(), anchor="mm", fill=color, font=face)
    if selected >= 0 and preview.cursor:
        spot = (
            path.stops[1 + selected]
            if preview.knob == "p"
            else path.controls[2 * selected + (preview.knob == "b")]
        )
        x, y = point(spot)
        r = max(13, round(24 * scale))
        for sx, sy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            pts = (
                (x + sx * (r - 4 * line), y + sy * (r - 4 * line)),
                (x + sx * (r + 5 * line), y + sy * (r + 5 * line)),
            )
            draw.line(pts, fill=dark, width=4 * line)
            draw.line(pts, fill=gold, width=2 * line)
    for i, p in enumerate(path.stops[1:]):
        x, y = point(p)
        color = gold if i == selected and preview.knob == "p" else mint
        r = max(8, round((15 if i == preview.selected else 13) * scale))
        circle(x, y, r + line, dark, dark, line)
        circle(x, y, r, dark, color, 2 * line)
        draw.text((x, y), str(i + 1), anchor="mm", fill=color, font=face)
