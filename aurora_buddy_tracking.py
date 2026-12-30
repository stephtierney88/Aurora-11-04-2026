"""A single local Little Buddy card. No provider, live input, desktop overlay, speech or capture."""

from __future__ import annotations

from contextlib import ExitStack
import sys
import time
import tkinter as tk

from aurora_avatar_markup_view import paint
from aurora_buddy_bubble import button, rounded
from aurora_buddy_card import BASE, COUNT, FPS, HEIGHT, HIDE, MINT, SHOW, WIDTH, Take, TestCard
from aurora_buddy_feed import DisplayLease
from aurora_buddy_targets import TargetLost


class TrackingPractice:
    """The operator starts each short pass. Every run has a fresh source and cue epoch."""

    def __init__(self, root, *, clock=time.monotonic, wall=time.time):
        self.root, self.clock, self.wall = root, clock, wall
        self.take = self.timer = None
        self.card = TestCard(root, self.close, practice=True)
        self.canvas = self.card.canvas
        strip = tk.Frame(root, bg="#101f38")
        strip.pack(fill="both", expand=True)
        self.start_button = button(strip, "Track Review", self.start, accent=True)
        self.cover_button = button(strip, "Cover Review", self.cover, state="disabled")
        self.stop_button = button(strip, "Stop", self.stop, state="disabled")
        for b in (self.start_button, self.cover_button, self.stop_button):
            b.pack(side="left", padx=(12, 0), pady=10)
        self.state = tk.Label(
            strip,
            bg=strip["bg"],
            fg=MINT,
            anchor="w",
            justify="left",
            font=("Segoe UI", -14, "bold"),
            wraplength=435,
        )
        self.state.pack(side="left", padx=18, fill="x", expand=True)
        tk.Label(strip, text="Esc   Close", fg="#adc1dc", bg=strip["bg"], font=("Segoe UI", -13)).pack(
            side="right", padx=16
        )
        self.state.configure(text="Ready  ·  12 seconds on this card only")
        self.canvas.itemconfigure(self.card.copy, text="Track Review, then cover it to test what happens.")
        root.bind("<Return>", lambda _: self.start() if self.take is None else None)
        root.bind("<FocusOut>", self._leave, add="+")

    def _leave(self, event):
        if event.widget is self.root and self.take is not None:
            self.stop("Focus lost. Bring the card forward and track again.")

    def foreground(self):
        widget = self.root.focus_displayof()
        return self.root.winfo_viewable() and widget is not None and widget.winfo_toplevel() is self.root

    def start(self):
        if self.take is not None:
            return
        if not self.foreground():
            self.state.configure(text="Bring this card forward to start.")
            return
        self.canvas.delete("cover")
        self.card.step = None
        self.card.update(0)
        self.take = Take(
            (0, 0), (WIDTH, HEIGHT), None, clock=self.clock, wall=self.wall, card=self.card, practice=True
        )
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.stop_button.focus_set()
        self.state.configure(text="Starting  ·  Looking for the button on this card", fg=MINT)
        self.started = self.clock()
        self.tick()

    def cover(self):
        """Occlude the real control, letting the next observation retire the guide."""
        if self.take and SHOW <= self.take.frame < HIDE:
            self.cover_button.configure(state="disabled")
            rounded(self.canvas, 650, 175, 240, 205, 20, fill="#243551", outline="#879ab7", tags="cover")
            self.card.text(770, 278, "Covered", 19, "#ebf4ff", True, anchor="center", tags="cover")

    def tick(self):
        self.timer = None
        take = self.take
        if take is None:
            return
        i = take.frame + 1
        try:
            if not self.foreground():
                self.stop("Focus lost. Bring the card forward and track again.")
                return
            if self.clock() - self.started - i / FPS >= 0.5:
                self.stop("Practice fell behind. Track again when ready.")
                return
            if (self.canvas.winfo_width(), self.canvas.winfo_height()) != (WIDTH, HEIGHT):
                self.stop("Canvas size changed. Reopen the card.")
                return
            self.card.update(i)
            take.advance(i)
            paint(self.canvas, take.board)
            if take is not self.take:
                return
            if SHOW <= i < HIDE:
                if i == SHOW:
                    self.cover_button.configure(state="normal")
                self.state.configure(text=f"Tracking Review  ·  Button  ·  Guide revision {take.version}")
            if i == HIDE:
                self.cover_button.configure(state="disabled")
                self.state.configure(text="Guide released  ·  Finishing practice")
            if i + 1 == COUNT:
                self.stop("Complete  ·  Track again for a new pass.", complete=True)
                return
            delay = self.started + (i + 1) / FPS - self.clock()
            self.timer = self.root.after(max(1, round(1000 * delay)), self.tick)
        except TargetLost as exc:
            self.stop(str(exc))
        except (RuntimeError, ValueError, tk.TclError):
            self.stop("The card changed. Track again when ready.")

    def stop(self, message="Stopped  ·  Local practice is idle", *, complete=False):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.take:
            self.take.close()
            self.take = None
        self.canvas.delete("ink")
        self.canvas.delete("foreground")
        self.canvas._aurora_frame = None
        if complete:
            self.canvas.itemconfigure(self.card.time, text="00:12 / 00:12")
        self.canvas.itemconfigure(self.card.tag, text="DONE" if complete else "STOPPED")
        self.canvas.itemconfigure(self.card.copy, text="Select Track Review to start a fresh pass.")
        self.start_button.configure(state="normal")
        self.cover_button.configure(state="disabled")
        self.stop_button.configure(state="disabled")
        self.state.configure(text=message, fg=MINT if complete else "#ffce94")

    def close(self):
        self.stop()
        self.root.quit()


def launch():
    """Hold only the existing local controller and visual leases while this window is open."""
    try:
        with ExitStack() as stack:
            for name in ("buddy", "visual"):
                lease = DisplayLease(name)
                lease.acquire()
                stack.callback(lease.close)
            root = tk.Tk()
            stack.callback(root.destroy)
            root.withdraw()
            root.configure(bg=BASE)
            session = TrackingPractice(root)
            stack.callback(session.stop)
            root.deiconify()
            root.mainloop()
            return 0
    except (tk.TclError, OSError, RuntimeError, ValueError) as exc:
        print(f"Local practice unavailable. {exc}", file=sys.stderr)
        return 2
