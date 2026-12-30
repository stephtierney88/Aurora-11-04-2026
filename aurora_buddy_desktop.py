"""A primary-display flight pad and the shared Windows projection for Cinder.

The controller never reads a screen pixel. The optional projection is separate
from both the controller and the recording desk. No mouse or keyboard synthesis.
"""

from __future__ import annotations

import json
import time
import tkinter as tk
from contextlib import ExitStack
from tkinter import ttk

from aurora_avatar_markup_view import ScreenLayer
from aurora_buddy_feed import DisplayLease
from aurora_buddy_show import Desk
from aurora_buddy_playback import require

MODES = ("Fly", "Pulse", "Trail", "Sweep", "Comet", "Orbit", "Point", "Corners", "Arrow", "Heart")


def map_point(x, y, box):
    """An empty, proportional map of the entire primary monitor. No screenshot required."""
    a, b, c, d = box
    require(c > a and d > b and a <= x <= c and b <= y <= d, "Choose a position inside the map.")
    return round((x - a) * 1000 / (c - a)), round((y - b) * 1000 / (d - b))


class Projection:
    """Share one board with the desk. The host owns the three display leases."""

    def __init__(self, desk, owner, layer_factory=ScreenLayer):
        self.desk = desk
        self.layer = None
        self.serial = 0
        self.tokens = set()
        require(
            not desk.projected and not desk.board.closed,
            "A fresh projection requires an open local board.",
        )
        self.layer = layer_factory(owner)
        try:
            desk.board.arm(desk.mail.snapshot())
        except BaseException:
            self.layer.close()
            raise
        desk.projection_session += 1
        desk.projected = True

    def render(self):
        require(self.layer is not None, "Projection closed.")
        try:
            self.layer.render(self.desk.board)
        except BaseException:
            self.close()
            raise

    def aim(self, ms, mode, x, y, token):
        if not self.layer or token in self.tokens:
            return False
        require(
            mode in MODES and all(type(k) is int and 0 <= k <= 1000 for k in (x, y)),
            "Select a valid drawing mode and position.",
        )
        require(self.serial < 320, "Restart the flight pad to begin a new session.")
        self.layer.verify()
        self.desk.update(ms)
        board = self.desk.board
        width, height = self.layer.rect[2:]
        (a, b), pose = board.character_frame((width, height))
        a, b = round(a), round(b)
        actions = []
        if mode == "Fly":
            actions = [("move", "swoop", x, y, 2060, (-75 if y >= 350 else 55), 7, self.serial)]
        elif mode == "Orbit":
            actions = [("look_at", x, y), ("move", "orbit", x, y, 89, 3000)]
        elif mode == "Point":
            actions = [("point_at", x, y), ("glove", x, y, "stick", "Mint", 57, 72, 4, 30)]
        elif mode == "Arrow":
            actions = [("smart_arrow", "point", x, y, "auto", 30, 144, "Gold", 6), ("look_at", x, y)]
        elif mode in ("Corners", "Heart"):
            actions = [
                (mode.lower(), max(0, x - 65), max(0, y - 83), min(1000, x + 65), min(1000, y + 83)),
                ("look_at", x, y),
            ]
        elif mode == "Pulse":
            actions = [("pulse", x, y, "dot", "Gold", 43, 84, 4, 0), ("look_at", x, y)]
        else:
            actions = [
                (
                    "pulse",
                    a,
                    b,
                    mode.lower(),
                    "Mint" if mode != "Comet" else "Rainbow",
                    39,
                    94,
                    3,
                    -70,
                    x,
                    y,
                ),
                ("look_at", x, y),
            ]
        self.serial += 1
        self.tokens.add(token)
        self.desk.visual(f"desktop{self.desk.projection_session}_{self.serial}", actions)
        return True

    def close(self):
        layer, self.layer = self.layer, None
        if layer:
            self.desk.projected = False
            self.desk.board.disarm()
            layer.close()


def run():
    """Local-only controls. Close or hide the layer before releasing ownership."""
    from aurora_buddy_overlay_check import setup

    try:
        setup()
        with ExitStack() as owned:
            for part in ("buddy", "visual"):
                lease = DisplayLease(part)
                lease.acquire()
                owned.callback(lease.close)
            root = tk.Tk()
            owned.callback(root.destroy)
            root.title("Cinder  /  Desktop flight")
            root.attributes("-topmost", True)
            desk = Desk()
            owned.callback(desk.board.close)
            lease = DisplayLease("projection")
            layer = None
            started = time.monotonic()
            selected = tk.StringVar(root, "Fly")
            status = tk.StringVar(root, "Projection off. Show the layer, then click the map.")
            w, h = root.winfo_screenwidth(), root.winfo_screenheight()
            scale = min(488 / w, 320 / h)
            size = round(w * scale), round(h * scale)
            holder = ttk.Frame(root, padding=12)
            holder.pack()
            ttk.Label(holder, text="Primary display   ·   Click a destination").pack(anchor="w")
            pad = tk.Canvas(holder, width=size[0], height=size[1], bg="#0c203a", highlightthickness=0)
            pad.pack(pady=8)
            for i in range(1, 8):
                x, y = round(size[0] * i / 8), round(size[1] * i / 8)
                pad.create_line(x, 0, x, size[1], fill="#29415c")
                pad.create_line(0, y, size[0], y, fill="#29415c")
            row = ttk.Frame(holder)
            row.pack()
            ttk.Combobox(row, state="readonly", values=MODES, textvariable=selected, width=10).pack(
                side="left"
            )

            def hide(*_):
                nonlocal layer
                inst, layer = layer, None
                if inst:
                    try:
                        inst.close()
                    finally:
                        lease.close()
                pad.delete("actor")
                status.set("Projection off. Press Show to begin a fresh session.")

            def show():
                nonlocal layer
                if layer:
                    return
                try:
                    lease.acquire()
                    try:
                        layer = Projection(desk, root)
                    except BaseException:
                        lease.close()
                        raise
                    status.set("On screen. Escape here hides Cinder and every mark.")
                except (tk.TclError, ValueError, OSError, RuntimeError) as error:
                    status.set(str(error))

            def now():
                return round((time.monotonic() - started) * 1000)

            def choose(event):
                if not layer:
                    return
                try:
                    x, y = map_point(event.x, event.y, (0, 0, *size))
                    if layer.aim(now(), selected.get(), x, y, (event.time, event.serial)):
                        status.set(f"{selected.get()}   ·   {x}, {y}   ·   Escape here to hide")
                except (tk.TclError, ValueError, OSError, RuntimeError) as error:
                    hide()
                    status.set(str(error))

            def refresh():
                if layer:
                    try:
                        desk.update(now())
                        layer.render()
                        (x, y), _ = desk.board.character_frame((w, h))
                        x, y = x * size[0] / 1000, y * size[1] / 1000
                        pad.delete("actor")
                        pad.create_oval(
                            x - 5, y - 5, x + 5, y + 5, fill="#ffd174", outline="white", tags="actor"
                        )
                    except (tk.TclError, ValueError, OSError, RuntimeError) as error:
                        hide()
                        status.set(str(error))
                root.after(68 if layer else 180, refresh)

            owned.callback(hide)
            for caption, action in (("Show", show), ("Hide all", hide), ("Close", root.quit)):
                ttk.Button(row, text=caption, command=action).pack(side="left", padx=3)
            ttk.Label(holder, textvariable=status, wraplength=460).pack(pady=(9, 0))
            pad.bind("<Button-1>", choose)
            root.bind("<Escape>", hide)
            root.protocol("WM_DELETE_WINDOW", root.quit)
            refresh()
            root.mainloop()
        return 0
    except (tk.TclError, OSError, RuntimeError, ValueError) as exc:
        print(json.dumps(dict(status="stopped", reason=str(exc))))
        return 2
