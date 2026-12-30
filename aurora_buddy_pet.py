"""Pet cues for the local Chrome field guide. Only accepted topic and flight picks can act."""

from __future__ import annotations

import math
from pathlib import Path

from aurora_buddy_harbor import wrap
from aurora_buddy_lesson_controls import mmss
from aurora_buddy_playback import require
from aurora_buddy_show import FACTS, NAMES, Desk, HOLD

PAGE = Path(__file__).resolve().parent / "assets" / "little_buddy" / "field-guide.html"


def browser_point(x, y, rect, screen):
    """A checked CSS viewport translated by the host to physical pixels."""
    a, b, c, d = rect
    w, h = screen
    require(0 <= a < c <= w and 0 <= b < d <= h, "Browser lies outside the display.")
    require(
        all(type(v) in (int, float) and math.isfinite(v) for v in (x, y))
        and 0 <= x <= c - a
        and 0 <= y <= d - b,
        "Choose a point on the page.",
    )
    return round((a + x) * 1000 / w), round((b + y) * 1000 / h)


def speech_placement(at, screen, limits):
    """Fit the bubble beside the owl, respecting the reserved band above the flight area."""
    w, h = screen
    x, y = round(at[0] * w / 1000), round(at[1] * h / 1000)
    a, b, c, d = limits
    require(0 <= a < c <= w and 0 <= b < d <= h, "Bubble outside display.")
    scale = max(0.45, min(w / 1280, h / 720))
    width = min(c - a, round(238 * scale))
    height = min(d - b, round(67 * scale))
    gap = round(57 * scale)
    side = 1 if x + gap + width <= c else -1
    left = max(a, min(c - width, x + gap if side > 0 else x - gap - width))
    top = max(b, min(d - height, y - height // 2))
    return left, top, left + width, top + height, side


def paint_bubble(canvas, desk, bounds):
    """All glyphs share the non-activating projection. No hit regions are added."""
    canvas.delete("pet-speech")
    desk.bubble.advance()
    size = canvas.winfo_width(), canvas.winfo_height()
    pos, pose = desk.board.character_frame(size)
    x, y, u, v, side = speech_placement(pos, size, bounds)
    scale = (u - x) / 714
    color = "#87efdb"
    k = {"tags": ("pet-speech",)}
    height = v - y
    cy = round(y + height * 0.5)
    edge = x if side > 0 else u
    r = max(6, round(14 * scale))
    canvas.create_rectangle(
        x, y, u, v, fill="#0c2039", outline=color, width=max(1, round(3 * scale)), **k
    )
    canvas.create_polygon(
        edge, cy - r, edge - side * r, cy, edge, cy + r, fill=color, outline=color, **k
    )
    pad = round(26 * scale)
    canvas.create_text(
        x + pad,
        y + round(33 * scale),
        anchor="w",
        text="CINDER    /    LITTLE BUDDY",
        fill=color,
        font=("Segoe UI", -max(10, round(23 * scale)), "bold"),
        **k,
    )
    pt = max(11, round(34 * scale))
    # Reserve the last column for the blue next-section indicator.
    lines = wrap(desk.bubble.text, max(1, u - x - 3 * pad), pt)
    for i, line in enumerate(lines[:3]):
        canvas.create_text(
            x + pad,
            y + round((79 + i * 42) * scale),
            anchor="w",
            text=line,
            fill="#ffffff",
            font=("Segoe UI", -pt, "bold"),
            **k,
        )
    if not desk.bubble.done:
        canvas.create_polygon(
            u - 2 * pad,
            v - pad - r,
            u - pad,
            v - pad,
            u - 2 * pad,
            v - pad + r,
            fill="#62baff",
            outline="",
            **k,
        )


class PetSession:
    """The page sends no commands or text. Validate each step against the last displayed choice."""

    def __init__(self, desk):
        self.desk = desk
        self.revision = 0
        self.started = False
        self.finished = False
        self.flew = False
        self.last_choice = None
        self.visible = None
        self.refs = set()

    def view(self, ms):
        d = self.desk
        d.update(ms)
        phase = (
            "Start"
            if not self.started
            else (
                "Done"
                if self.finished or d.state == "wrapping"
                else "Finish" if not d.timer.left else "Ready" if d.choices() else "Read"
            )
        )
        options = d.choices() if phase == "Ready" else []
        token = (phase, tuple(options), self.flew, len(d.received))
        if token != self.visible:
            self.revision += 1
            self.visible = token
        return dict(
            phase=phase,
            version=self.revision,
            count=len(d.received),
            clock=mmss(d.timer.left),
            wait=mmss(max(0, d.ready - ms)),
            flown=self.flew,
            fact=FACTS[d.received[-1]][:3] if d.received else None,
            options=[[i, FACTS[i][0], NAMES[i]] for i in options],
        )

    def accept(self, event, ms, rect, screen):
        d = self.desk
        d.update(ms)
        if not isinstance(event, dict) or set(event) != {"id", "version", "action", "value"}:
            return False
        key, vs, action, value = (event[k] for k in ("id", "version", "action", "value"))
        if type(key) is not int or key in self.refs or not 1 <= key <= 4096 or len(self.refs) >= 256:
            return False
        self.refs.add(key)
        if not self.visible or type(vs) is not int or vs != self.revision or self.finished:
            return False
        phase, options, _, _ = self.visible
        if phase == "Start" and action == "start" and value is None and not self.started:
            d.state = "arming"
            self.started = True
            require(d.timer.start(ms), "Clock already set.")
            d.events.append(["clock", ms])
            d.state = "show"
            d.say("Hi! I’m Cinder. Pick a topic on the page.")
        elif (
            phase == "Ready"
            and action == "topic"
            and type(value) is int
            and value in options
            and value in d.choices()
        ):
            tx, ty = browser_point((rect[2] - rect[0]) * 0.5, (rect[3] - rect[1]) * 0.389, rect, screen)
            name, metric, detail, sentence = FACTS[value]
            d.events.append(["topic", ms, value])
            d.received.append(value)
            d.ready = ms + HOLD
            d.say(sentence)
            d.visual(f"pet{value}", self.actions(value, tx, ty))
            self.last_choice = value
            self.flew = False
        elif (
            phase == "Read"
            and action == "fly"
            and not self.flew
            and d.state == "show"
            and ms < d.ready
            and type(value) is list
            and len(value) == 2
        ):
            tx, ty = browser_point(*value, rect, screen)
            if not 0.51 <= value[1] / (rect[3] - rect[1]) <= 0.99:
                return False
            self.flew = True
            d.flights += 1
            d.events.append(["fly", ms, tx, ty])
            d.visual(
                f"fly{d.flights}",
                [
                    ("move", "swoop", tx, ty, 2200, -52, 8, d.flights),
                    ("face_set", ("wink", "cheer", "happy", "love")[d.flights % 4]),
                ],
            )
        elif phase == "Finish" and action == "finish" and value is None and d.state == "finish":
            d.wrap(False)
            self.finished = True
        else:
            return False
        self.visible = None
        return True

    @staticmethod
    def actions(index, tx, ty):
        left, right = tx - 83, tx + 83
        start, end = tx - 145, tx + 145
        a, b = ty - 42, ty + 42
        # All offsets are checked by parse_cue before the visual mailbox admits them.
        plans = [
            [
                ("move", "swoop", tx + 158, ty + 129, 2480, -44, 7, 45),
                ("glove", left, ty, "stick", "Sky", 59, 78, 3, 30),
            ],
            [
                ("pulse", right, ty, "ripple", "Gold", 63, 82, 3, 0),
                ("glove", right, ty + 10, "tap", "Mint", 57, 87, 3, 40),
            ],
            [("pulse", start, b, "comet", "Rainbow", 45, 90, 2, 0, end, b)],
            [("scope", right, ty, "diamond", "Sky", 53), ("move", "orbit", right, ty, 76, 3270)],
            [("brackets", left, a, right, b)],
            [("glove", left, ty, "stick", "Sky", 65, 80, 3, 24)],
            [("pulse", start, b, "sweep", "Mint", 35, 84, 2, 56, end, b)],
            [("move", "orbit", tx, ty + 65, 72, 3610), ("scope", right, ty, "orbit", "Sky", 32)],
            [("arc_arrow", start, b, left, ty, "Gold", 6)],
            [("cloud", right + 49, ty, "fireflies", "Rainbow", 74, 87, 3, 0)],
            [("pulse", left, b, "arc", "Gold", 37, 75, 2, 57, right, b)],
            [("corners", left, a, right, b)],
            [("move", "figure8", tx, ty + 102, 96, 3150)],
            [("pointer", left, ty, "wand", "Mint", 60, 76, 4, 21)],
            [("pulse", start, b, "trail", "Sky", 37, 75, 2, 0, end, b)],
            [("heart", right, a, right + 72, b)],
        ]
        return [
            ("face_set", ("curious", "surprised", "cheer", "focused")[index % 4]),
            ("look_at", tx, ty),
            *plans[index],
        ]


def launch():
    """Open the offline guide in an isolated Chrome context. No recording or model startup."""
    from contextlib import ExitStack
    import json
    import tempfile
    import time
    import tkinter as tk
    from aurora_buddy_desktop import Projection
    from aurora_buddy_feed import DisplayLease
    from aurora_buddy_overlay_check import setup

    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError:
        print(
            json.dumps(
                dict(status="stopped", reason="Install Playwright for Python and Google Chrome.")
            )
        )
        return 2
    try:
        api = setup()
        with ExitStack() as stack:
            for name in ("buddy", "visual", "projection"):
                lock = DisplayLease(name)
                lock.acquire()
                stack.callback(lock.close)
            root = tk.Tk()
            stack.callback(root.destroy)
            root.title("Cinder • Pet setup")
            root.configure(bg="#0a192e")
            w, h = root.winfo_screenwidth(), root.winfo_screenheight()
            require(
                w >= 1280 and h >= 870, "This practice page needs at least 1280 by 870 physical pixels."
            )
            choice = []
            root.protocol("WM_DELETE_WINDOW", lambda: choice.append(False))
            root.bind("<Escape>", lambda _: choice.append(False))
            tk.Label(
                root,
                text="Cinder   /   Pet on the desktop",
                fg="#65f0d2",
                bg="#0a192e",
                font=("Segoe UI", -28, "bold"),
            ).pack(padx=34, pady=18)
            tk.Label(
                root,
                text="Opens a local page in a fresh offline Chrome window.\nShows a click-through layer on the primary monitor.\nUse Escape or Hide in the controls to exit.",
                bg="#0a192e",
                fg="white",
                font=("Segoe UI", -19),
            ).pack(padx=30, pady=13)
            tk.Button(
                root,
                text="Show Cinder and minimize setup",
                command=lambda: choice.append(True),
                bg="#65f0d2",
                fg="#081523",
                bd=0,
                padx=22,
                pady=8,
                font=("Segoe UI", -19, "bold"),
            ).pack(pady=24)
            limit = time.monotonic() + 120
            while not choice and time.monotonic() < limit:
                root.update()
                time.sleep(0.025)
            if not choice or not choice[0]:
                return 0
            root.iconify()
            root.update()
            running = [True]
            root.protocol("WM_DELETE_WINDOW", running.clear)
            bar = tk.Toplevel(root)
            bar.title("Cinder · End local guide")
            bar.overrideredirect(True)
            bar.geometry(f"320x56+{w//2-160}+{h-95}")
            bar.attributes("-topmost", True)
            bar.bind("<Escape>", lambda _: running.clear())
            tk.Button(
                bar,
                text="Hide Cinder and close guide",
                command=running.clear,
                bg="#0b2b48",
                fg="white",
                bd=0,
                font=("Segoe UI", -18, "bold"),
            ).pack(fill="both", expand=True)
            profile = stack.enter_context(tempfile.TemporaryDirectory(prefix="cinder-offline-"))
            engine = stack.enter_context(sync_playwright())
            width, height = min(1850, w - 70), min(1140, h - 145)
            left, top = (w - width) // 2, max(12, (h - height - 110) // 2)
            browser = engine.chromium.launch_persistent_context(
                profile,
                channel="chrome",
                chromium_sandbox=True,
                headless=False,
                offline=True,
                accept_downloads=False,
                permissions=[],
                no_viewport=True,
                timeout=14000,
                args=[
                    "--disable-extensions",
                    "--disable-sync",
                    "--no-first-run",
                    "--disable-background-networking",
                    "--force-device-scale-factor=1",
                    f"--window-position={left},{top}",
                    f"--window-size={width},{height}",
                ],
            )
            stack.callback(browser.close)
            browser.route("**/*", lambda route: route.abort())
            page = browser.pages[0]
            page.set_default_timeout(2200)
            page.set_content(PAGE.read_text(encoding="utf8"))
            desk = Desk()
            stack.callback(desk.board.close)
            desk.board.place(max(76, round(1000 * (left - 20) / w)), 500)
            pet = PetSession(desk)
            bar.update()
            layer = Projection(desk, bar)
            stack.callback(layer.close)
            begin = time.monotonic()
            shown = None
            while running:
                bar.update()
                ms = round((time.monotonic() - begin) * 1000) + 1
                if not pet.started and ms > 60000:
                    break
                if (
                    not running
                    or page.is_closed()
                    or len(browser.pages) != 1
                    or page.url != "about:blank"
                    or desk.update(ms)
                ):
                    break
                # Re-read physical bounds each time. Reject scaled, minimized or moved-off-screen pages.
                state = page.evaluate(
                    """() => ({...window.take(),x:screenX,y:screenY,w:innerWidth,
                     h:innerHeight,dx:outerWidth-innerWidth,dy:outerHeight-innerHeight,
                     visible:document.visibilityState==='visible',dpr:devicePixelRatio})"""
                )
                if not state["visible"] or state["escape"]:
                    break
                require(state["dpr"] == 1, "Restore 100% page zoom for the guide.")
                x = state["x"] + state["dx"] / 2
                y = state["y"] + state["dy"] - state["dx"] / 2
                bounds = x, y, x + state["w"], y + state["h"]
                require(
                    0 <= x and 0 <= y and bounds[2] <= w and bounds[3] <= h,
                    "Keep the guide on the primary display.",
                )
                for event in state["events"]:
                    pet.accept(event, ms, bounds, (w, h))
                view = pet.view(ms)
                if view != shown:
                    page.evaluate("(model)=>window.display(model)", view)
                    shown = view
                layer.render()
                paint_bubble(
                    layer.layer.canvas, desk, (12, round(y + state["h"] * 0.36), w - 12, h - 108)
                )
                bar.update_idletasks()
                time.sleep(0.055)
        return 0
    except (OSError, RuntimeError, tk.TclError, ValueError, Error) as exc:
        print(json.dumps(dict(status="stopped", reason=str(exc).splitlines()[0][:160])))
        return 2
