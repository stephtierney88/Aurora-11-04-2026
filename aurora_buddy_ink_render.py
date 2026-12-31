"""The same transparent RGBA frame for the native desktop and headless previews."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
from functools import lru_cache
import math
from pathlib import Path
from weakref import ref

from PIL import Image, ImageDraw

from aurora_avatar_effects import animated, location, paint_effect, particle_share
from aurora_avatar_ink import _paint_mark
from aurora_avatar_markup import COLORS
from aurora_avatar_pixel_owl import HEIGHT, WIDTH, draw_owl, sprite
from aurora_avatar_raster import Raster
from aurora_buddy_lesson import BOLD, font
from aurora_buddy_dial_render import paint_dial
from aurora_buddy_gear_render import paint_gears
from aurora_buddy_projection import Trail
from aurora_buddy_route_preview import paint as paint_route
from aurora_buddy_flow_render import paint as paint_flow

ASSETS = Path(__file__).resolve().parent / "assets" / "little_buddy"


def halo_frame(elapsed, reduced=False):
    """Windows Portal's three-second breathing cycle and fading outside ring."""
    if reduced:
        return 0.8, 0.0, 0.0
    phase = (elapsed / 3.0) % 1
    return (
        0.75 - 0.25 * math.cos(math.tau * phase),
        1 + 5 * phase,
        math.sin(math.pi * phase) * (1 - phase),
    )


def halo(draw, box, color, elapsed, scale, reduced):
    amount, reach, fade = halo_frame(elapsed, reduced)
    a, b, c, d = box

    def ring(offset, width, alpha):
        pad = round(offset * scale)
        draw.rounded_rectangle(
            (a - pad, b - pad, c + pad, d + pad),
            radius=round(8 * scale) + pad,
            outline=color + f"{round(alpha):02x}",
            width=max(1, round(width * scale)),
        )

    for i in range(4, 0, -1):
        ring(4 + 2 * i, 2.3, (96 - 16 * i) * amount)
    ring(4, 1.7, 232 * amount)
    if fade:
        ring(5 + reach * 2, 1.4, 246 * fade)


def load_png(path, *, atlas=False):
    """Read a bounded, single-frame PNG explicitly supplied by the launcher."""
    p = Path(path)
    if p.suffix.lower() != ".png" or not p.is_file() or p.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Use a local PNG up to 8 MiB.")
    with Image.open(p, formats=["PNG"]) as src:
        if (
            getattr(src, "n_frames", 1) != 1
            or src.width * src.height > 4194304
            or max(src.size) > 4096
            or (atlas and src.size != (960, 640))
        ):
            raise ValueError("Use one PNG up to four megapixels and 4096 on either side.")
        return src.convert("RGBA")


def _inside(x, lo, hi):
    return max(lo, min(x, hi))


def _overlap(first, second):
    x, y, a, b = first
    u, v, c, d = second
    return max(0, min(a, c) - max(x, u)) * max(0, min(b, d) - max(y, v))


def glove_layout(mark, options, size, scale, avoid=()):
    """Offset only the painted hand. The admitted position and gaze stay at the target."""
    w, h = size
    x, y = mark.points[0] * w / 1000, mark.points[1] * h / 1000
    gap = options.gap * scale if options else 0
    angle = options.angle if options else mark.effect.angle
    angles = (35, 145, 215, 325, 45, 135, 225, 315, 0, 90, 180, 270) if angle is None else (angle,)
    unit = max(7, mark.effect.size * scale)
    best = None
    # Envelope around the existing stick sprite, in Brush coordinates.
    hull = ((.30, -.26), (.30, .26), (-.87, -.48), (-1.49, -.25),
            (-1.46, .64), (-.67, .71), (-2.54, .88), (-2.54, .52))
    for direction in angles:
        dx, dy = math.cos(math.radians(direction)), -math.sin(math.radians(direction))
        room = gap
        if angle is None:
            # Move the hand a little farther back at an edge. Keep even the
            # animated tip rays in view where geometry allows.
            for distance, component in ((x, -dx), (w - x, dx), (y, -dy), (h - y, dy)):
                if component > .25:
                    room = max(room, (unit * .42 + 3 - distance) / component)
        tx, ty = x - dx * room, y - dy * room
        xs = [tx + unit * (a * dx - b * dy) for a, b in hull]
        ys = [ty + unit * (a * dy + b * dx) for a, b in hull]
        bounds = min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2
        outside = (bounds[2] - bounds[0]) * (bounds[3] - bounds[1]) - _overlap(bounds, (0, 0, w, h))
        penalty = max(0, outside) * 3 + sum(_overlap(bounds, box) for box in avoid)
        # Moving across a pixel can change the last few bits of two equal
        # overlap areas. Keep the first choice on subpixel ties.
        if best is None or penalty < best[0] - 1e-7:
            best = penalty, direction, tx, ty, bounds
        if penalty < .01:
            break
    _, direction, tx, ty, bounds = best
    if options:
        mark = replace(mark, points=(tx * 1000 / w, ty * 1000 / h),
                       effect=replace(mark.effect, angle=direction))
    return mark, bounds


def label_box(size, center, dimensions, keep_clear, gap, model_rect=None):
    """Try nearby positions first, moving farther out for a cluster of labels."""
    w, h = size
    bw, bh = dimensions
    x, y = center
    obstacles = tuple(dict.fromkeys(keep_clear))

    def clamp(a, b):
        return round(_inside(a, 4, w - bw - 4)), round(_inside(b, 4, h - bh - 4))

    def score(candidate):
        a, b = candidate
        padded = a - 3, b - 3, a + bw + 3, b + bh + 3
        penalty = sum(_overlap(padded, obj) for obj in obstacles)
        length = math.hypot(x - _inside(x, a, a + bw), y - _inside(y, b, b + bh))
        return penalty, length

    if model_rect is not None:
        # Prefer one edge along the moving model. The leader can rotate
        # through its entire arc without sending the text from side to side.
        for edge in (model_rect[1] - bh - 8, model_rect[3] + 8):
            a, b = clamp(x - bw / 2, edge)
            if not score((a, b))[0]:
                return a, b, a + bw, b + bh
    lefts = (x + gap, x - bw - gap, x - bw / 2)
    tops = (y - bh - gap, y + gap, y - bh / 2)
    candidates = dict.fromkeys(clamp(a, b) for a in lefts for b in tops)
    best = min(candidates, key=score)
    if score(best)[0]:
        # At a corner several labels can share one anchor. Stack beside the
        # edges of occupied plates without assuming a fixed number of lines.
        for a, b, c, d in obstacles:
            for other in lefts:
                candidates[clamp(other, b - bh - 6)] = None
                candidates[clamp(other, d + 6)] = None
            for other in tops:
                candidates[clamp(a - bw - 6, other)] = None
                candidates[clamp(c + 6, other)] = None
        best = min(candidates, key=score)
    a, b = best
    return a, b, a + bw, b + bh


def bubble_box(size, center, dimensions, keep_clear):
    """Prefer a readable side with low overlap. The pet and its targets have priority."""
    x, y = center
    w, h = size
    bw, bh = dimensions
    gap = max(24, round(min(w / 1280, h / 720) * 55))
    def candidate(left, top):
        a, b = round(_inside(left, 6, w - bw - 6)), round(_inside(top, 6, h - bh - 6))
        q = a, b, a + bw, b + bh
        overlap = sum(_overlap(q, t) for t in keep_clear)
        overlap += 20 * _overlap(
            q, (x - gap * 0.86, y - gap * 0.86, x + gap * 0.86, y + gap * 0.86)
        )
        distance = math.hypot(x - _inside(x, a, a + bw), y - _inside(y, b, b + bh))
        return overlap * 12 + distance, q, overlap

    candidates = [candidate(left, top) for left, top in (
        (x + gap, y - bh / 2),
        (x - gap - bw, y - bh / 2),
        (x - bw / 2, y - gap - bh),
        (x - bw / 2, y + gap),
        (w / 2 - bw / 2, h - bh - 16),
        (w / 2 - bw / 2, 16),
    )]
    if all(row[2] for row in candidates):
        # An edited label can occupy the center of the only free strip.
        # Keep the usual layout when possible, then try both ends and the pet's axis.
        for edge in (6, h - bh - 6):
            for left in (6, x - bw / 2, w - bw - 6):
                candidates.append(candidate(left, edge))
    return min(candidates, key=lambda row: row[0])[1]


def wrapped(text, face, width):
    """Wrap long words too. Only the currently displayed section is laid out."""
    lines = []
    for word in text.split():
        if lines and face.getlength(lines[-1] + " " + word) <= width:
            lines[-1] += " " + word
            continue
        while word and face.getlength(word) > width:
            n = 1
            while n < len(word) and face.getlength(word[: n + 1]) <= width:
                n += 1
            lines.append(word[:n])
            word = word[n:]
        if word:
            lines.append(word)
    return lines or [""]


class InkPainter:
    def __init__(self, size, image=None):
        self.size = size
        self.scale = max(0.44, min(size[0] / 1280, size[1] / 720))
        self.asset = load_png(image) if image else None
        self.sheet = None
        self.frames = OrderedDict()
        self._sprite_pixels = 0
        self._caption = None
        self._layout = None
        self._labels = {}
        self._model_bitmap = None
        self._model_key = None
        self._model_size = None
        self._model_left = 0
        self.rate_deadline = None
        self._owls = OrderedDict()
        self._last_paint = None
        self._grid = None
        self._grid_area = None
        self.trail = Trail()
        self.frame = Image.new("RGBA", size)

    def _owl(self, px, py, pose, phase):
        """Cache the actual pixel rows, including all eye, pointing and wing variations."""
        unit = max(1, round(2 * self.scale))
        width, height = WIDTH * unit, HEIGHT * unit
        key = sprite(pose, phase)
        tile = self._owls.get(key)
        if tile is None:
            # Raster rectangles include their last pixel. The owl palette
            # is fully opaque over a transparent tile, so the mask is binary.
            tile = Image.new("RGBA", (width + 1, height + 1))
            draw_owl(Raster(tile), width // 2, height // 2, self.scale, pose, phase)
            limit = min(24, 1_048_576 // (tile.width * tile.height))
            if limit:
                while len(self._owls) >= limit:
                    self._owls.popitem(last=False)
                self._owls[key] = tile
        else:
            self._owls.move_to_end(key)
        self.frame.paste(tile, (px - width // 2, py - height // 2), tile)

    def _picture(self, mark, kind, now, reduced, size=None):
        if kind == "orrery":
            if self.sheet is None:
                self.sheet = load_png(ASSETS / "orrery.png", atlas=True)
            idx = 0 if reduced else int(mark.effect.elapsed(now, False) * 14) % 24
        else:
            if self.asset is None:
                return
            idx = "user"
        limit = min(*self.size, round((size or (99 if kind == "orrery" else 280)) * self.scale))
        key = idx, limit, bool(size)
        if key not in self.frames:
            if kind == "orrery":
                x, y = idx % 6 * 160, idx // 6 * 160
                sprite = self.sheet.crop((x, y, x + 160, y + 160)).resize(
                    (limit, limit), Image.Resampling.LANCZOS
                )
            elif size and max(self.asset.size) < limit:
                ratio = limit / max(self.asset.size)
                dims = tuple(max(1, round(axis * ratio)) for axis in self.asset.size)
                sprite = self.asset.resize(dims, Image.Resampling.LANCZOS)
            else:
                sprite = self.asset.copy()
                sprite.thumbnail((limit, limit), Image.Resampling.LANCZOS)
            self.frames[key] = sprite
            self._sprite_pixels += sprite.width * sprite.height
            while len(self.frames) > 1 and (len(self.frames) > 48 or self._sprite_pixels > 12_000_000):
                _, retired = self.frames.popitem(last=False)
                self._sprite_pixels -= retired.width * retired.height
        self.frames.move_to_end(key)
        sprite = self.frames[key]
        x, y = location(mark, now, reduced)
        x = round(x * self.size[0] / 1000) - sprite.width // 2
        y = round(y * self.size[1] / 1000) - sprite.height // 2
        self.frame.alpha_composite(
            sprite,
            (
                _inside(x, 0, self.size[0] - sprite.width),
                _inside(y, 0, self.size[1] - sprite.height),
            ),
        )

    def _draw_grid(self, canvas, region):
        w, h = self.size
        a, b, c, d = [round(p * (w if i % 2 == 0 else h) / 1000) for i, p in enumerate(region)]
        color = (78, 221, 236, 93)
        f = font(max(11, round(11 * self.scale)), BOLD)
        for n in range(11):
            x, y = round(a + (c - a) * n / 10), round(b + (d - b) * n / 10)
            canvas.line((x, b, x, d), fill=color)
            canvas.line((a, y, c, y), fill=color)
            if 0 < n < 10:
                for anchor in [(x, b + 16), (a + 24, y)]:
                    canvas.text(
                        anchor,
                        str(n * 10),
                        anchor="mm",
                        font=f,
                        fill="#e5fffa",
                        stroke_width=2,
                        stroke_fill="#092336",
                    )

    def _caption_box(self, bubble, draw, where, avoid):
        scale = self.scale
        full = "".join(bubble.part)
        if full != self._caption:
            pad = round(14 * scale)
            face = font(max(13, round(17 * scale)), BOLD)
            width = min(round(326 * scale), self.size[0] - 2 * pad - 18)
            lines = wrapped(full, face, width)
            step = round(face.size * 1.4) if hasattr(face, "size") else round(26 * scale)
            self._layout = (
                pad,
                face,
                lines,
                step,
                width + 2 * pad,
                round(34 * scale) + pad + len(lines) * step,
            )
            self._caption = full
        pad, face, lines, step, bw, bh = self._layout
        box = bubble_box(self.size, where, (bw, bh), avoid)
        a, b, c, d = box
        draw.rounded_rectangle(
            box, radius=pad, outline="#77f3ce", width=max(1, round(1.4 * scale)), fill="#0a1b30ee"
        )
        draw.text(
            (a + pad, b + round(9 * scale)),
            "CINDER    /    LITTLE BUDDY",
            font=font(max(9, round(11 * scale)), BOLD),
            fill="#74efd6",
        )
        count = len("".join(bubble.text.split()))
        for i, line in enumerate(lines):
            visible = ""
            for ch in line:
                if count <= 0:
                    break
                visible += ch
                if not ch.isspace():
                    count -= 1
            draw.text(
                (a + pad, b + round(29 * scale) + i * step), visible, font=face, fill="#f1f7ff"
            )
        if not bubble.done:
            t = max(3, round(4 * scale))
            draw.polygon(
                [(c - 4 * t, d - 4 * t), (c - 4 * t, d - 2 * t), (c - 2 * t, d - 3 * t)],
                fill="#6ec6ff",
            )

    def _translucent(self, mark, position, board, now, blink):
        """Composite a translucent stroke over earlier art without punching through it."""
        w, h = self.size
        x, y, u, v = position
        pad = math.ceil(max(28, mark.width * 2) * self.scale) + 4
        a, b = max(0, min(x, u) - pad), max(0, min(y, v) - pad)
        rw, rh = min(w, max(x, u) + pad) - a, min(h, max(y, v) + pad) - b
        tile = Raster(Image.new("RGBA", (rw, rh)))
        pts = tuple(
            (n * (h if i % 2 else w) - 1000 * (b if i % 2 else a)) / (rh if i % 2 else rw)
            for i, n in enumerate(mark.points)
        )
        if mark.cue_id in board.halos:
            halo(
                tile.d,
                (x - a, y - b, u - a, v - b),
                COLORS[mark.color],
                now - board.halos[mark.cue_id],
                self.scale,
                board.reduced,
            )
        _paint_mark(
            tile,
            replace(mark, points=pts),
            rw,
            rh,
            self.scale,
            blink,
            now=None if board.reduced else now,
        )
        self.frame.alpha_composite(tile.image, (a, b))

    def _label(self, draw, mark, text, anchor, avoid, size=16, model_rect=None):
        """Fit text into its own opaque plate without reading the windows underneath."""
        w, h = self.size
        scale = self.scale * size / 16
        pad = max(5, round(9 * scale))
        color = COLORS[mark.color]
        dark = "#0a192b"
        pen = max(1, round(1.6 * scale))
        item = self._labels.get(mark.cue_id)
        if item is None or item[:2] != (text, (color, size)):
            face = font(max(11, round(16 * scale)), BOLD)
            width = max(1, min(w - 2 * pad - 12, round(252 * scale)))
            lines = wrapped(text, face, width)
            step = math.ceil(getattr(face, "size", 16) * 1.38)
            bw = min(w - 8, math.ceil(max(face.getlength(line) for line in lines)) + 2 * pad)
            bh = min(h - 8, step * len(lines) + pad)
            tile = Image.new("RGBA", (bw, bh))
            canvas = ImageDraw.Draw(tile)
            canvas.rounded_rectangle((0, 0, bw - 1, bh - 1), radius=pad, fill=dark,
                                     outline=color, width=pen)
            for i, line in enumerate(lines):
                canvas.text((pad, pad / 2 + (i + .5) * step), line,
                            anchor="lm", font=face, fill="#f7fbff")
            item = text, (color, size), tile, None, None
        _, _, tile, previous, box = item
        placement = anchor, tuple(avoid), model_rect
        if placement != previous:
            box = label_box(self.size, anchor, tile.size, avoid, max(10, round(17 * scale)), model_rect)
            self._labels[mark.cue_id] = text, (color, size), tile, placement, box
        a, b, c, d = box
        x, y = anchor
        end = _inside(x, a + pad, c - pad), _inside(y, b + pad // 2, d - pad // 2)
        for shade, stroke in [(dark, pen + 3), (color, pen)]:
            draw.line((x, y, *end), fill=shade, width=stroke)
        radius = max(3, round(4 * scale))
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color, outline=dark)
        return box

    def _focus(self, draw, where, model):
        x, y = where
        s = self.scale
        r = round(15 * s)
        for color, n in (("#092238", 5), ("#ffe196", 2)):
            draw.ellipse((x - r, y - r, x + r, y + r), outline=color, width=max(1, round(n * s)))
        tip = model.focus.upper()
        label = font(max(11, round(12 * s)), BOLD)
        length = round(label.getlength(tip) + 24 * s)
        end = x + round(69 * s) if x < self.size[0] / 2 else x - round(69 * s)
        top = y - round(54 * s) if y > self.size[1] * 0.34 else y + round(54 * s)
        left = _inside(end if end > x else end - length, 4, self.size[0] - length - 4)
        draw.line((x, y, end, top), fill="#ffe196", width=max(1, round(2 * s)))
        box = left, top - round(13 * s), left + length, top + round(13 * s)
        draw.rounded_rectangle(box, round(5 * s), fill="#ffdb83")
        draw.text((left + length / 2, top), tip, font=label, fill="#061728", anchor="mm")
        return box

    def paint(self, ink, *, model_frame=None, grid=False, avoid=(), changes_only=False):
        """Reuse the framebuffer. Native callers may request None for an unchanged pose."""
        w, h = self.size
        presenting = ink.playback.current is not None
        if not presenting:
            ink.tick()
        now = ink.clock()
        board = ink.board
        reduced = board.reduced
        if model_frame is not None and not model_frame.matches(ink.model, now, reduced):
            model_frame = None
        # Repaint all live ink. A just-changed drive can keep its last color tile
        # briefly, never its observations, focus, trail, captions or gaze targets.
        self.rate_deadline = None
        previous = self._model_key
        holding = (
            changes_only and model_frame is None and previous is not None
            and not reduced and not previous.reduced and 0 <= now - previous.sampled < .16
            and ink.links.same_rig(previous.settings)
        )
        if holding:
            self.rate_deadline = previous.sampled + .16
        viewport = ink.model.viewport(self.size, now, reduced) if model_frame is not None or holding else None
        ink.links.observe(model_frame, self.size, now)
        if presenting:
            # An arriving caption must see this frame's projection, including
            # an absent or stale packet, before deciding whether to play.
            ink.tick()
        projected = ink.links.snapshot(now)
        marks = board.marks(projected=projected, moment=now)
        (cx, cy), pose = board.character_frame(self.size, projected=projected, moment=now)
        px, py = round(cx * w / 1000), round(cy * h / 1000)
        phase = 0 if reduced else int(now * 6) % 8
        avoid = list(avoid)
        # Evaluate expiry, actual projected geometry and movement even when
        # no pixels need uploading. Never remember a caption or a permission.
        state = None
        route = ink.route_preview
        if route is not None and not route.current(ink):
            route = None
        dial = ink.dial
        moving_dial = dial and not (dial.paused or reduced)
        flows = ink.flows.visible(ink, now)
        # Share the original particle ceiling with clouds and trails.
        budget = particle_share(marks, sum(f.style.kind == "particles" for f in flows))
        motion_frame = int(now * 24) if not reduced and any(not f.paused for f in flows) else None
        if changes_only and not moving_dial and ink.buddy.bubble is None and (reduced or not any(
            m.cue_id not in board.labels
            and (animated(m) or m.cue_id in board.halos or m.tool == "blink_line")
            for m in marks
        )):
            state = (
                ref(ink), ink.link.generation, len(ink.used), ink.region, grid, tuple(avoid),
                reduced, viewport, marks, board.visible, px, py, pose, phase,
                ink.links.focus_gaze, bool(board.motion.watch), dial, ink.dial_preview, route, flows, motion_frame,
            )
            if model_frame is self._model_key and state == self._last_paint:
                return None
        self._last_paint = None
        if grid:
            if self._grid_area != ink.region:
                self._grid = Image.new("RGBA", self.size)
                self._draw_grid(ImageDraw.Draw(self._grid), ink.region)
                self._grid_area = ink.region
            self.frame.paste(self._grid)
        else:
            self.frame.paste((0, 0, 0, 0), (0, 0, w, h))
        canvas = Raster(self.frame)
        d = canvas.d
        target = None
        model_rect = None
        if model_frame is not None or holding:
            a, b, width, height = viewport
            if not holding and (self._model_key is not model_frame or self._model_size != (width, height)):
                self._model_bitmap, self._model_left = model_frame.tile((width, height))
                self._model_size = width, height
                self._model_key = model_frame
            at = a + self._model_left, b
            if grid:
                self.frame.alpha_composite(self._model_bitmap, at)
            else:
                self.frame.paste(self._model_bitmap, at)
            model_rect = (a, b, a + width, b + height)
            if ink.model.trace:
                # A wide model tile may have transparent gutters on both sides.
                # Let speech use those gutters instead of covering a plot.
                bounds = model_frame.bitmap.getbbox()
                if bounds:
                    bw, bh = model_frame.bitmap.size
                    x, y, u, v = bounds
                    model_rect = (a + math.floor(x*width/bw) - 6, b + math.floor(y*height/bh) - 6,
                                  a + math.ceil(u*width/bw) + 6, b + math.ceil(v*height/bh) + 6)
            avoid.append(model_rect)
            target = model_frame.anchor(self.size, now) if not holding else None
            if target:
                avoid.append(self._focus(d, target, ink.model))
        else:
            self._model_key = self._model_bitmap = None
        for current_flow in flows:
            paint_flow(self.frame, current_flow, now, reduced, budget)
        if dial:
            # A rotor's diagram refers to the displayed model sample, including a slow render.
            waiting = dial.kind == "rotor" and model_frame is None
            sample = dial.at if waiting else now
            if model_frame is not None and dial.rpm:
                sample = model_frame.sampled
            reserved = list(avoid)
            if board.visible:
                pad = round(55 * self.scale)
                reserved.append((px-pad, py-pad, px+pad, py+pad))
            if dial.kind == "gears":
                avoid.append(paint_gears(self.frame, dial, sample, reduced, reserved, ink.dial_preview))
            else:
                avoid.append(paint_dial(d, self.size, dial, sample, reduced, reserved, ink.dial_preview, waiting))
        if self.trail.observe(ink.model, model_frame):
            keep = list(avoid)
            if board.visible:
                pad = round(62 * self.scale)
                keep.append((px-pad, py-pad, px+pad, py+pad))
            avoid.extend(self.trail.paint(self.frame, self.size, self.scale, ink.model.plane, keep))
        visible = {m.cue_id for m in marks}
        for key in self._labels.keys() - visible:
            del self._labels[key]
        label_avoid = list(avoid)
        if board.visible:
            gap = round(56 * self.scale)
            label_avoid.append((px - gap, py - gap, px + gap, py + gap))
        gloves = {}
        for mark in marks:
            if mark.tool == "glove":
                adjusted, bounds = glove_layout(
                    mark, board.gloves.get(mark.cue_id), self.size, self.scale, avoid
                )
                gloves[mark.cue_id] = adjusted
                label_avoid.append(bounds)
                avoid.append(bounds)
            if board.labels:
                x, y = mark.points[:2]
                x, y = round(x * w / 1000), round(y * h / 1000)
                radius = max(5, round(11 * self.scale))
                label_avoid.append((x - radius, y - radius, x + radius, y + radius))
        # Draw all leader lines below the plates, so a later line cannot
        # cross earlier lettering. Plates still follow the normal layer order.
        for mark in marks:
            if mark.cue_id in board.labels:
                x, y = mark.points
                anchor = (min(w - 1, round(x * w / 1000)), min(h - 1, round(y * h / 1000)))
                group = mark.cue_id.rsplit("_", 1)[0][4:]
                box = self._label(d, mark, board.labels[mark.cue_id], anchor, label_avoid,
                                  board.sizes.get(mark.cue_id, 16),
                                  model_rect if model_rect and ink.links.on_model(group) else None)
                avoid.append(box)
                label_avoid.append(box)
        blink = reduced or int(now * 2) % 2 == 0
        for m in marks:
            pos = tuple(round(v * (h if i % 2 else w) / 1000) for i, v in enumerate(m.points))
            x, y = pos[:2]
            avoid.append(
                pos
                if len(pos) == 4 and m.tool in ("corners", "heart", "ellipse", "highlight")
                else (x - 32, y - 32, x + 32, y + 32)
            )
            if m.cue_id in board.labels:
                _, _, tile, _, box = self._labels[m.cue_id]
                self.frame.alpha_composite(tile, box[:2])
            elif m.cue_id in board.halos or m.tool in ("heart", "highlight", "highlighter"):
                self._translucent(m, pos, board, now, blink)
            elif m.cue_id in board.pictures:
                self._picture(m, board.pictures[m.cue_id], now, reduced, board.sizes.get(m.cue_id))
            elif m.tool == "spotlight" and m.cue_id in board.sizes:
                ratio = board.sizes[m.cue_id] / 52
                _paint_mark(canvas, replace(m, width=m.width / ratio), w, h, self.scale * ratio, blink)
            elif m.effect:
                paint_effect(
                    canvas,
                    gloves.get(m.cue_id, m),
                    w,
                    h,
                    self.scale,
                    now,
                    reduced,
                    COLORS.get(m.color, m.color),
                    (),
                    budget=budget,
                )
            else:
                _paint_mark(canvas, m, w, h, self.scale, blink, now=None if reduced else now)
        if (
            model_frame is self._model_key
            and model_frame is not None
            and ink.model.origin
            and ink.model.focus == "none"
        ):
            target = a + width / 2, b + height / 2
        if target and not board.motion.watch and ink.links.focus_gaze:
            pose = replace(
                pose, gaze=round(math.degrees(math.atan2(py - target[1], target[0] - px))) % 360
            )
        if route is not None:
            paint_route(self.frame, route)
        if board.visible:
            self._owl(px, py, pose, phase)
        else:
            px, py = w // 2, h - 1
        if ink.buddy.bubble:
            self._caption_box(ink.buddy.bubble, d, (px, py), avoid)
        else:
            self._caption = self._layout = None
        self._last_paint = state
        return self.frame
