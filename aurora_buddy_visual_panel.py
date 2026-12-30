"""Opt-in interactive visual practice, confined to an owned local card."""

from __future__ import annotations

from contextlib import ExitStack
import sys
import time
import tkinter as tk

from PIL import Image, ImageTk

from aurora_buddy_bubble import button
from aurora_buddy_feed import DisplayLease
from aurora_buddy_targets import TargetLost
from aurora_buddy_vision import PixelFrame
from aurora_buddy_visual_practice import VisualPass
from aurora_buddy_visual_scene import CASES, COUNT, FPS, SIZE, scene, render


class VisualPractice:
    """Track a selected patch for one pass. A click is a new, explicit selection."""

    def __init__(self, root, *, clock=time.perf_counter):
        self.root, self.clock = root, clock
        self.run = self.timer = None
        self.closed = False
        self.case, self.index, self.direction = "flight", 0, 1
        self.frame = scene(self.case, self.index)
        scale = min(
            1.0, (root.winfo_screenwidth() - 40) / SIZE[0], (root.winfo_screenheight() - 160) / SIZE[1]
        )
        if scale < 0.74:
            raise ValueError("Give the practice card at least 752 × 560 pixels of space.")
        self.size = tuple(round(v * scale) for v in SIZE)
        root.title("Little Buddy   /   Visual practice   ·   Esc to close")
        root.resizable(False, False)
        root.configure(bg="#101f38")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.canvas = tk.Canvas(
            root, width=self.size[0], height=self.size[1], highlightthickness=0, bd=0, bg="#091527"
        )
        self.canvas.pack()
        self.image = self.canvas.create_image(0, 0, anchor="nw")
        self.canvas.bind("<Button-1>", self._pick)
        self.toolbar = tk.Frame(root, bg="#101f38")
        self.toolbar.pack(fill="x")
        self.cases = []
        for n, name in enumerate(CASES, 1):
            b = button(self.toolbar, f"{n}  {name.title()}", lambda k=name: self.start(k), accent=n == 1)
            b.pack(side="left", padx=(9, 0), pady=9)
            self.cases.append(b)
            root.bind(str(n), lambda _, k=name: self.start(k))
        self.stop_button = button(self.toolbar, "Stop", self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=(9, 0))
        self.right = button(self.toolbar, "Pick right", lambda: self.pick(1))
        self.left = button(self.toolbar, "Pick left", lambda: self.pick(0))
        for b in (self.right, self.left):
            b.pack(side="right", padx=(0, 9))
        self.hint = tk.Label(
            root,
            text="Select a scene or click a lantern.  Left / Right selects after release.  Esc closes.",
            font=("Segoe UI", -13),
            fg="#c9dcf5",
            bg="#101f38",
        )
        self.hint.pack(pady=(0, 9))
        root.bind("<Escape>", lambda _: self.close())
        root.bind("<Left>", lambda _: self.pick(0))
        root.bind("<Right>", lambda _: self.pick(1))
        root.bind("<FocusOut>", self._leave, add="+")
        self._show({}, waiting=True)

    def _show(self, reading, *, waiting=False):
        board = self.run.guide.board if self.run else None
        image = render(self.frame, board, self.case, self.index, reading, waiting=waiting)
        if self.size != SIZE:
            image = image.resize(self.size, Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(image, master=self.root)
        self.canvas.itemconfigure(self.image, image=self.photo)
        can_pick = not self.run or self.run.done
        for b in self.cases:
            b.configure(state="normal" if can_pick else "disabled")
        for b in (self.left, self.right):
            b.configure(state="normal" if can_pick else "disabled")
        self.stop_button.configure(state="normal" if self.run else "disabled")

    def _leave(self, event):
        if event.widget is self.root and self.run and self.root.focus_displayof() is None:
            self.stop("Focus lost. Select a lantern again.")

    def start(self, case):
        if self.closed or case not in CASES or self.run and not self.run.done:
            return
        self._retire()
        self.case, self.index = case, 0
        self.frame = scene(case, 0)
        self._select(self.frame.star)

    def _pick(self, event):
        if self.closed or self.run and not self.run.done:
            return
        x, y = event.x * SIZE[0] / self.size[0], event.y * SIZE[1] / self.size[1]
        hits = [
            r
            for r in (self.frame.star, self.frame.other)
            if r.left <= x < r.right and r.top <= y < r.bottom
        ]
        if len(hits) == 1:
            self._select(hits[0])

    def pick(self, index):
        if self.closed or self.run and not self.run.done:
            return
        self._select(sorted((self.frame.star, self.frame.other), key=lambda box: box.left)[index])

    def _select(self, box):
        # The operator can crop either visible lantern. Only this first box crosses into the tracker.
        if (
            self.frame.covered
            and abs(box.left - self.frame.star.left) < 77
            and abs(box.top - self.frame.star.top) < 97
            or self.case == "twins"
            and abs(self.frame.star.left - self.frame.other.left) <= 120
        ):
            self.hint.configure(text="Wait until the lanterns are clearly visible and separated.")
            return
        self._retire()
        # A new selection must not rewind a moving scene into the same obstacle.
        if self.index == 0:
            self.direction = 1
        elif self.index == COUNT - 1:
            self.direction = -1
        self.run = VisualPass(clock=self.clock)
        self.hint.configure(text="Following pixels only.  Stop releases the guide.  Esc closes practice.")
        self.tick(self.run, selection=box)

    def tick(self, run, *, selection=None):
        if self.closed or run is not self.run:
            return
        self.timer = None
        start = self.clock()
        try:
            if selection is None:
                if not 0 <= self.index + self.direction < COUNT:
                    self.stop("Pass complete. Select a lantern or start another scene.")
                    return
                self.index += self.direction
                self.frame = scene(self.case, self.index)
            if not run.done:
                packet = PixelFrame(
                    run.source.view, run.source.count + 1, self.clock(), SIZE, self.frame.pixels.tobytes()
                )
                run.offer(packet, selection=selection)
                if run.done:
                    self.hint.configure(
                        text="Guide released. Click a clear lantern or use Left / Right to select again."
                    )
            self._show(run.reading)
            delay = round(1000 * (1 / FPS - (self.clock() - start)))
            self.timer = self.root.after(max(1, delay), lambda: self.tick(run))
        except (TargetLost, RuntimeError, OSError, ValueError):
            self.stop("Tracking interrupted. Select again when ready.")

    def _retire(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.run:
            self.run.close()
            self.run = None

    def stop(self, message="Stopped. Select a lantern to start a fresh pass."):
        self._retire()
        self._show(dict(reason=message))
        self.hint.configure(text="Pick left or right, or press 1, 2 or 3 for a new scene.  Esc closes.")

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._retire()
        self.root.quit()


def launch():
    try:
        with ExitStack() as stack:
            for name in ("buddy", "visual"):
                lock = DisplayLease(name)
                lock.acquire()
                stack.callback(lock.close)
            root = tk.Tk()
            stack.callback(root.destroy)
            root.withdraw()
            card = VisualPractice(root)
            stack.callback(card.close)
            root.deiconify()
            root.mainloop()
        return 0
    except (ValueError, RuntimeError, tk.TclError, OSError) as exc:
        print(f"Visual practice unavailable. {exc}", file=sys.stderr)
        return 2
