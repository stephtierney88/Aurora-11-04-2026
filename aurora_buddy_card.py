"""Owned, fictional Little Buddy recording card. No screen reading or input injection."""

from __future__ import annotations

import math
import random
import time
import tkinter as tk

from aurora_avatar_markup import MarkupBoard
from aurora_buddy import Companion
from aurora_buddy_audio import Voice
from aurora_buddy_bubble import rounded
from aurora_buddy_link import DirectLink
from aurora_buddy_targets import (
    CoordinateMap,
    Element,
    Identity,
    Rect,
    Snapshot,
    TargetLost,
    TargetRegistry,
)

WIDTH, HEIGHT = 960, 540
FPS, SECONDS = 20, 12
COUNT = FPS * SECONDS
SHOW, FOLLOW, RETIRE, HIDE = 25, 85, 150, 200
SPEECH = ((SHOW, "look"), (FOLLOW, "here"), (RETIRE, "nice"))
BLUE, BASE, MINT = "#1769c7", "#091427", "#63f3cd"
PROMPTS = (
    ("READY", "Which one is Review?"),
    ("POINT", "On the right. The arrow stops short of the button."),
    ("FOLLOW", "Same button. Watch the arrow and corners follow it."),
    ("REMOVE", "Just the arrow goes away. The corners stay."),
    ("HIDE", "All clear. The two buttons are still here."),
)


def target_y(frame):
    """Exactly one up/down pass, then settle at the original center."""
    if FOLLOW < frame < RETIRE:
        return 278 - round(44 * math.sin(math.tau * (frame - FOLLOW) / (RETIRE - FOLLOW)))
    return 278


def progress(frame):
    return 48 + round(864 * (frame + 1) / COUNT)


def phase(frame):
    return sum(frame >= cut for cut in (SHOW, FOLLOW, RETIRE, HIDE))


class TestCard:
    """The two drawn buttons have no actions. The title bar and Escape cancel."""

    def __init__(self, root, cancel, *, practice=False):
        self.window = root
        root.title(
            "Little Buddy   /   Local practice     ·     Esc to close"
            if practice
            else "Aurora   /   Little Buddy recording     ·     Esc to cancel"
        )
        root.resizable(False, False)
        height = HEIGHT + (64 if practice else 0)
        x = (root.winfo_screenwidth() - WIDTH) // 2
        y = (root.winfo_screenheight() - height) // 2 - 10
        if x < 12 or y < 42:
            raise ValueError("Use a primary display with room for the entire 960 × 540 test card.")
        root.geometry(f"{WIDTH}x{height}+{x}+{y}")
        root.protocol("WM_DELETE_WINDOW", cancel)
        root.bind("<Escape>", lambda e: cancel())
        self.canvas = c = tk.Canvas(
            root, width=WIDTH, height=HEIGHT, bg=BASE, bd=0, highlightthickness=0, takefocus=False
        )
        c.pack()
        self.step = None
        self.y = 278
        self.controls = {}
        # A static, opaque background is distinct from the real click-through window.
        self.spark(58, 43, 13, MINT)
        self.text(85, 43, "A U R O R A     /     L I T T L E   B U D D Y", 13, "#cee3f8", True)
        c.create_oval(676, 38, 685, 47, fill=MINT if practice else "#fd8895", outline="")
        self.text(
            696, 42, "PRACTICE" if practice else "LOCAL TAKE", 13, MINT if practice else "#f2bbbf", True
        )
        self.time = self.text(913, 42, "00:00 / 00:12", 15, "#c5d5ef", anchor="e", mono=True)
        self.heading = self.text(46, 105, "Find the Review button", 39, "#f5f7ff", True)
        self.text(914, 109, "Lantern Night", 18, "#96adc9", anchor="e")
        rounded(c, 39, 154, 882, 248, 24, fill="#112442", outline="#2b4465", width=2)
        rng = random.Random(117)
        for _ in range(80):
            x, y = rng.randrange(59, 898), rng.randrange(174, 373)
            r = rng.choice((1, 1, 1.5))
            c.create_oval(x - r, y - r, x + r, y + r, fill=rng.choice(("#38556c", "#29405f")), outline="")
        for x, y, r in ((84, 200, 6), (269, 350, 4), (495, 213, 5), (610, 358, 5), (884, 193, 4)):
            self.spark(x, y, r, "#53778e")
        self.button(300, "Preview", "#253b5a", "#456084")
        self.button(676, "Review", BLUE, "#4c9af6", review=True)
        rounded(c, 48, 434, 106, 32, 12, fill="#133438", outline="")
        self.tag = self.text(101, 449, "", 13, MINT, True, anchor="center")
        self.copy = self.text(174, 449, "", 21, "#ecf4ff")
        c.create_rectangle(48, 494, 912, 499, fill="#273953", outline="")
        self.bar = c.create_rectangle(48, 494, 52, 499, fill=MINT, outline="")
        self.update(0)

    def text(self, x, y, text, size, color, bold=False, *, anchor="w", mono=False, tags=()):
        return self.canvas.create_text(
            x,
            y,
            text=text,
            fill=color,
            anchor=anchor,
            tags=tags,
            font=("Consolas" if mono else "Segoe UI", -size, "bold" if bold else "normal"),
        )

    def spark(self, x, y, r, color):
        q = r * 0.24
        self.canvas.create_polygon(
            x,
            y - r,
            x + q,
            y - q,
            x + r,
            y,
            x + q,
            y + q,
            x,
            y + r,
            x - q,
            y + q,
            x - r,
            y,
            x - q,
            y - q,
            fill=color,
            outline="",
        )

    def button(self, x, label, fill, edge, review=False):
        key = "review" if review else "preview"
        tags = (key,)
        c, y = self.canvas, self.y
        rounded(c, x, y - 40, 190, 80, 16, fill=fill, outline=edge, width=2, tags=tags)
        icon = "#ffffff" if review else "#b1c6dc"
        if review:
            c.create_oval(x + 28, y - 11, x + 50, y + 11, outline=icon, width=2, tags=tags)
            c.create_line(x + 33, y, x + 38, y + 5, x + 46, y - 5, fill=icon, width=2, tags=tags)
        else:
            c.create_polygon(x + 29, y - 10, x + 45, y, x + 29, y + 10, fill=icon, tags=tags)
        self.text(x + 63, y - 1, label, 25, icon, True, tags=tags)
        self.controls[key] = label, c.find_withtag(key)

    def elements(self):
        """Measure original Tk items after layout. Neither the label nor the frame number selects a control."""
        c = self.canvas
        for key, (label, parts) in self.controls.items():
            if c.find_withtag(key) != parts or c.itemcget(parts[-1], "text") != label:
                continue
            if any(c.itemcget(part, "state") == "hidden" for part in parts):
                continue
            xy = c.coords(parts[0])
            xs, ys = xy[::2], xy[1::2]
            bounds = Rect(min(xs), min(ys), max(xs), max(ys))
            text_box = c.bbox(parts[-1])
            if not text_box or not (
                bounds.left <= text_box[0] < text_box[2] <= bounds.right
                and bounds.top <= text_box[1] < text_box[3] <= bounds.bottom
            ):
                continue
            # Only the registered button parts and Buddy's own paint may cover the button.
            stack = c.find_overlapping(*bounds.xyxy)
            if parts[0] not in stack:
                continue
            covered = any(
                item not in parts and "ink" not in c.gettags(item)
                for item in stack[stack.index(parts[0]) + 1 :]
                if c.itemcget(item, "state") != "hidden"
            )
            yield Element(key, "button", f"canvas:{parts[0]}", bounds, obscured=covered)

    def update(self, frame):
        c = self.canvas
        next_y = target_y(frame)
        c.move("review", 0, next_y - self.y)
        self.y = next_y
        c.coords(self.bar, 48, 494, progress(frame), 499)
        if frame % FPS == 0:
            c.itemconfigure(self.time, text=f"00:{frame//FPS:02d} / 00:{SECONDS:02d}")
        if phase(frame) != self.step:
            self.step = phase(frame)
            tag, caption = PROMPTS[self.step]
            c.itemconfigure(self.tag, text=tag)
            c.itemconfigure(self.copy, text=caption)
            if c.bbox(self.copy)[2] > 918:
                raise RuntimeError("Caption does not fit the test card.")


class Take:
    """Only fixed, local cues. Own both channels for this take, including duplicate IDs."""

    def __init__(
        self, origin, screen, soundtrack, *, clock=time.monotonic, wall=time.time, card=None, practice=False
    ):
        self.origin, self.screen = origin, screen
        self.scale = min(screen[0] / 1280, screen[1] / 720)
        if not 0.70 <= self.scale <= 1.55:
            raise ValueError("Use the rehearsal at a logical display scale between 0.70 and 1.55.")
        self.card, self.clock = card, clock
        self.mapping = CoordinateMap(
            "tk-client" if card is not None else "fixture",
            "practice" if practice else "primary",
            Rect(0, 0, WIDTH, HEIGHT),
            Rect(*origin, origin[0] + WIDTH, origin[1] + HEIGHT),
            Rect(0, 0, *screen),
        )
        self.registry = TargetRegistry(clock=clock)
        self.view = self.registry.open(
            "aurora.native" if card is not None else "simulation", "little-buddy", "lantern-night"
        )
        self.target = Identity(self.view, "button", "review")
        self.last_target = None
        self.frame = -1
        self.board = MarkupBoard(clock=clock, wall=wall, continuous=True)
        self.board.character = "Cinder owl"
        self.board.place(*self.point(122, 278))
        self.buddy = Companion(clock=clock, wall=wall, voice=Voice(clock=clock, backend=soundtrack))
        self.buddy.sound(soundtrack.enabled if soundtrack is not None else False)
        self.link = DirectLink(self.buddy, self.board, clock=clock, wall=wall)
        self.link.viewport = screen
        self.link.arm()
        self.link.change_surface(not practice)
        self.version = 1
        self.duplicate = False

    def point(self, x, y):
        return list(self.mapping.point(x, y))

    def bounds(self, y):
        return self.point(676, y - 40) + self.point(866, y + 40)

    def deliver(self, rows):
        result = self.link.submit({"cues": rows})
        if any(r["decision"] != "scheduled" for r in result):
            raise RuntimeError("Unexpected replay during the take.")
        decisions = self.link.advance()
        if len(decisions) != len(rows) or any(
            r["decision"] not in ("accepted", "started") for r in decisions
        ):
            raise RuntimeError("A rehearsal cue was not delivered.")

    def _observe(self, frame, foreground):
        if self.card is not None:
            elements = tuple(self.card.elements())
        else:
            # Headless rehearsal only. A missing native item never falls back here.
            y = target_y(frame)
            elements = (Element("review", "button", "script", Rect(676, y - 40, 866, y + 40)),)
        self.registry.publish(
            Snapshot(self.view, frame + 1, self.clock(), self.mapping, elements, foreground)
        )
        if frame == SHOW:
            return self.registry.acquire(self.target, frame + 1)
        status = self.link.status()
        if "button" not in status["targets"]:
            raise TargetLost(status["target_notice"] or "Review tracking stopped.")
        self.last_target = status["targets"]["button"]
        self.version = self.last_target["mark_revision"]

    def advance(self, frame, *, foreground=True):
        """Move the same target by revision, without refreshing the arrow or its lifetime."""
        if type(frame) is not int or frame < 0 or frame < self.frame:
            raise ValueError("Out-of-order rehearsal frame.")
        if frame == self.frame:
            return
        previous, self.frame = self.frame, frame
        if frame >= HIDE and previous < HIDE:
            self.registry.close(self.view)
            self.link.change_surface(False)
            self.link.disarm()
            self.buddy.hide()
            self.board.show_character(False)
            return
        if frame >= HIDE:
            return
        self.buddy.advance()
        if frame >= SHOW:
            try:
                selection = self._observe(frame, foreground)
            except (ValueError, tk.TclError):
                self.registry.close(self.view)
                self.board.prune()
                raise
        rows = []
        # Visibility is an operator action. Keep its cutoff separate from the
        # next offers even when multiple calls see the same wall-clock tick.
        if frame == SHOW - 1:
            self.board.show_character(True)
        if frame == SHOW:

            def unit(n):
                return round(n / self.scale)

            rows = [
                dict(
                    id="button",
                    visual=[
                        "shape",
                        dict(
                            kind="corners",
                            color="Sky",
                            width=unit(5),
                            padding=unit(10),
                            size=unit(22),
                            points=list(selection.acquired.normalized),
                        ),
                    ],
                    hold_ms=12000,
                ),
                dict(
                    id="guide",
                    visual=[
                        "smart_arrow",
                        "mark",
                        "button@1",
                        "auto",
                        unit(14),
                        unit(104),
                        "Gold",
                        unit(6),
                    ],
                    hold_ms=12000,
                ),
                dict(id="eyes", visual=["point_at", "button@1"], hold_ms=12000),
                dict(
                    id="flight",
                    visual=["move", "figure8", *self.point(159, 278), unit(51), 2800],
                    hold_ms=12000,
                ),
            ]
        if frame == RETIRE:
            rows.append(dict(id="retire", visual=["dismiss", "guide@1"]))
        for at, name in SPEECH:
            if frame == at:
                rows.append(dict(id=f"say{at}", emote=name))
        if rows:
            self.deliver(rows)
        if frame == SHOW:
            self.link.bind_target("button@1", selection)
            self.last_target = self.link.status()["targets"]["button"]
            self.duplicate = all(r["decision"] == "duplicate" for r in self.link.submit({"cues": rows}))
            if not self.duplicate or self.link.pending:
                raise RuntimeError("Repeated input scheduled a gesture.")

    def close(self):
        self.registry.close(self.view)
        self.link.close()
        self.buddy.close()
        self.board.close()
