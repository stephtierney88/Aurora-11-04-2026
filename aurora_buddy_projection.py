"""Plots of *observed* model-space points. No prediction, desktop pixels or saved history."""

from __future__ import annotations

from collections import deque
import math
from functools import lru_cache
from PIL import Image, ImageDraw

from aurora_buddy_lesson import BOLD, font

_PLANES = {"xy": (0, 1, "#61eed2"), "xz": (0, 2, "#ffcd70"), "yz": (1, 2, "#98baff")}


def _place(size, scale, count, avoid):
    """Keep all views the same size and prefer an edge clear of the model and controller."""
    width, height = size
    gap = max(4, round(11*scale))
    candidates = []
    for vertical in (True, False):
        cols, rows = (1, count) if vertical else (count, 1)
        side = min(round((202 if count == 3 else 280)*scale),
                   (width-(cols+1)*gap)//cols, (height-(rows+1)*gap)//rows)
        if side < 68:
            continue
        w, h = cols*(side+gap)-gap, rows*(side+gap)-gap
        for x in (width-gap-w, gap, (width-w)//2):
            for y in ((height-h)//2, height-gap-h, gap):
                cover = sum(max(0, min(x+w, c)-max(x, a))*max(0, min(y+h, d)-max(y, b))
                            for a,b,c,d in avoid)
                score = (cover / (w*h), -side)
                boxes = tuple((x+(i%cols)*(side+gap), y+(i//cols)*(side+gap), side)
                              for i in range(count))
                candidates.append((score, boxes))
    return min(candidates, key=lambda pair: pair[0])[1] if candidates else ()


@lru_cache(maxsize=12)
def _face(pixels):
    return font(pixels, BOLD)


class Trail:
    """A single bounded ring buffer per compositor. Sample by model age, never paint frequency."""

    def __init__(self):
        self.trace = self.reduced = None
        self.points = deque(maxlen=512)
        self.scale = 0.
        self.gap = False

    def observe(self, model, frame):
        selected = model.trace if model else None
        if self.trace is not selected or (frame and frame.reduced != self.reduced):
            self.points.clear()
            self.trace, self.reduced = selected, frame.reduced if frame else None
            self.scale = 0.
            self.gap = False
        if not selected:
            return False
        if frame is None or frame.probe is None or frame.settings is not model:
            self.gap = True
            return False
        age, point = model.elapsed(frame.sampled), frame.probe
        if self.points and age < self.points[-1][0]:
            return False
        while self.points and self.points[0][0] < age-selected.seconds:
            self.points.popleft()
        # A pause or repeated upload may show the same observation many times.
        if self.points and age == self.points[-1][0]:
            if point == self.points[-1][1]:
                return True
            self.points.pop()
            self.gap = True
        extent = max(abs(v) for v in point)
        self.scale = max(self.scale, .05, math.ceil(extent*20)/20)
        # Keep the latest endpoint even at more than 24 frames/s.
        if len(self.points) > 1 and age - self.points[-2][0] < 1/24 and not self.points[-1][2]:
            self.points.pop()
        jump = self.gap or bool(self.points and age-self.points[-1][0] >= .55)
        self.points.append((age, point, jump))
        self.gap = False
        return True

    def paint(self, canvas, size, scale, plane, avoid):
        """One common scale and origin. The pink dot is the very same point in each plot."""
        planes = tuple(_PLANES) if plane == "all" else (plane,)
        bounds = []
        for key, (left, top, edge) in zip(planes, _place(size, scale, len(planes), avoid)):
            u, v, color = _PLANES[key]
            side = 2*edge if edge <= 280 else edge
            tile = Image.new("RGBA", (side, side))
            draw = ImageDraw.Draw(tile)
            x = y = 0
            cx, cy, radius = x+side//2, y+round(side*.555), round(side*.365)
            step = radius / self.scale
            width = max(1, round(side/75))
            panel = (x, y, x+side-1, y+side-1)
            bounds.append((left, top, left+edge, top+edge))
            draw.rounded_rectangle(panel, radius=side//12, fill=(8,20,38,234), outline="#34536e", width=max(1,width//2))
            face = _face(max(9, round(side*.075)))
            draw.text((x+side*.09, y+side*.085), key.upper(), font=face, fill=color, anchor="lm")
            draw.text((x+side*.91, y+side*.085), f"{self.trace.seconds:g} s",
                      font=face, fill="#abc2d5", anchor="rm")
            for sign in (-1,1):
                cut = sign*radius//2
                draw.line((cx+cut,cy-radius,cx+cut,cy+radius), fill="#182f47", width=1)
                draw.line((cx-radius,cy+cut,cx+radius,cy+cut), fill="#182f47", width=1)
            draw.line((cx-radius,cy,cx+radius,cy),fill="#42617a",width=max(1,width//2))
            draw.line((cx,cy-radius,cx,cy+radius),fill="#42617a",width=max(1,width//2))
            draw.text((cx+radius+side*.05,cy),key[0],font=face,fill="#a8c3d7",anchor="mm")
            draw.text((cx,cy-radius-side*.048),key[1],font=face,fill="#a8c3d7",anchor="mm")
            line = []
            for _, point, jump in self.points:
                if jump:
                    if len(line)>1:
                        draw.line(line, fill=color, width=width, joint="curve")
                    line = []
                px, py = round(cx+point[u]*step), round(cy-point[v]*step)
                line.append((px,py))
            if len(line)>1:
                draw.line(line, fill=color, width=width, joint="curve")
            dot = max(3, round(side*.027))
            draw.ellipse((px-dot,py-dot,px+dot,py+dot),fill="#ff689d",outline="white",width=max(1,dot//3))
            if side != edge:
                tile = tile.resize((edge, edge), Image.Resampling.LANCZOS)
            canvas.alpha_composite(tile, (left, top))
        return bounds
