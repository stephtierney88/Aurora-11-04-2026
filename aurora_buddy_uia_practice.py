"""Windows UI Automation practice. All drawing stays on the owned local card."""

from __future__ import annotations

from contextlib import ExitStack
import json
import os
import secrets
import sys
import time
import tkinter as tk

from aurora_avatar_markup_view import paint
from aurora_buddy_bubble import button
from aurora_buddy_card import BASE, WIDTH, HEIGHT, MINT, TestCard
from aurora_buddy_feed import DisplayLease
from aurora_buddy_guide import PracticeGuide
from aurora_buddy_targets import TargetLost, TargetRegistry
from aurora_buddy_uia import UiaTargets
from aurora_buddy_win32 import BUTTON_IDS, ButtonSurface

DURATION = 9.0
RECHECK = 0.16


class WindowsPractice:
    """Only operator selection starts a guide. No input, desktop overlay or screen capture."""

    def __init__(self, root):
        self.root = root
        self.clock = time.perf_counter
        self.guide = self.timer = self.surface = self.action = None
        self.last = None
        self.closed = False
        self.results = []
        self.card = TestCard(root, self.close, practice=True)
        # Short visual cue for people with a browser card or another window open.
        # Ownership still depends on the actual handles and control lifetimes.
        self.badge = f"Windows UIA {secrets.randbelow(10000):04d}"
        root.title(f"{self.badge}   /   Little Buddy practice   ·   Esc to close")
        self.c = self.card.canvas
        self.c.delete("preview", "review")
        self.card.controls.clear()
        self.c.itemconfigure(self.card.heading, text="Follow a Windows button")
        self.c.itemconfigure(self.card.time, text=self.badge)
        strip = tk.Frame(root, bg="#101f38")
        strip.pack(fill="both", expand=True)
        self.starts = [
            button(strip, "Track " + key.title(), lambda k=key: self.start(k), accent=key == "review")
            for key in ("review", "preview")
        ]
        self.actions = [
            button(strip, name.title(), lambda n=name: self.change(n))
            for name in ("move", "cover", "replace")
        ]
        self.end = button(strip, "Stop", self.stop)
        for b in self.starts + self.actions + [self.end]:
            b.pack(side="left", padx=(10, 0), pady=10)
        self.info = tk.Label(
            strip, bg=strip["bg"], fg="#bdcde5", justify="right", anchor="e", font=("Segoe UI", -13)
        )
        self.info.pack(side="right", padx=13)
        self._state("READY", "Choose Track Review or Track Preview to start.")
        self._controls()
        root.bind(
            "<Return>", lambda e: self.start("review") if self.guide is None and e.widget is root else None
        )
        root.bind("<FocusOut>", self._leave, add="+")

    def open(self):
        """Create native children only when Tk has committed the actual canvas handle."""
        if not self.closed and self.surface is None:
            self.surface = ButtonSurface(self.c)
            self._controls()

    def _state(self, tag, message, detail="Card only   ·   Esc closes"):
        self.c.itemconfigure(self.card.tag, text=tag, fill="#ffce94" if tag == "STOPPED" else MINT)
        self.c.itemconfigure(self.card.copy, text=message, font=("Segoe UI", -18))
        if self.c.bbox(self.card.copy)[2] > 922:
            self.c.itemconfigure(self.card.copy, font=("Segoe UI", -15))
        self.info.configure(text=detail)

    def _controls(self):
        for b in self.starts:
            b.configure(state="normal" if self.surface and not self.guide else "disabled")
        for b in self.actions:
            b.configure(state="normal" if self.guide and self.last and not self.action else "disabled")
        self.end.configure(state="normal" if self.guide else "disabled")

    def _leave(self, event):
        if self.guide and event.widget is self.root and not self.surface.active():
            self.stop("Focus lost. Bring this card forward and select again.")

    def _clear(self):
        self.c.delete("ink")
        self.c.delete("foreground")
        self.c._aurora_frame = None

    def start(self, key):
        if self.closed or self.guide or key not in BUTTON_IDS or self.surface is None:
            return
        try:
            if not self.surface.active():
                self._state("READY", "Bring this window forward and select a button.")
                return
            self.surface.uncover()
            for k in BUTTON_IDS:
                self.surface.position(k, 676 if k == "review" else 300, 238)
            self.last = None
            self.action = None
            self.moved = False
            self.started = None
            self.next_read = 0.0
            self.c.coords(self.card.bar, 48, 494, 49, 499)
            self.c.itemconfigure(self.card.heading, text=f"Follow the {key.title()} button")
            self._state("STARTING", "Checking the window and both accessible buttons…")
            registry = TargetRegistry(clock=self.clock)
            source = UiaTargets(self.surface, registry)
            try:
                self.guide = PracticeGuide(source, key, (WIDTH, HEIGHT), clock=self.clock)
            except BaseException:
                source.close()
                raise
            self._controls()
            self._schedule()
        except (ValueError, RuntimeError, OSError, tk.TclError):
            self.stop("Could not start the local Windows reader. Check the card and retry.")

    def change(self, action):
        """Fixture operations wait for a completed read. No concurrent requests or blind retry."""
        if self.guide and self.last and not self.action and action in ("move", "cover", "replace"):
            self.action = action
            self._controls()

    def _apply(self):
        key = self.guide.target
        self._clear()
        if self.action == "move":
            self.moved = not self.moved
            self.surface.position(
                key,
                (676 if key == "review" else 300) - (40 if self.moved else 0),
                194 if self.moved else 238,
            )
        elif self.action == "cover":
            self.surface.cover(key)
        elif self.action == "replace":
            self.surface.replace(key)
        self.next_read = 0.0
        self.action = None

    def _schedule(self):
        self.timer = self.root.after(15, self.tick)

    def tick(self):
        self.timer = None
        guide = self.guide
        if self.closed or guide is None:
            return
        try:
            source = guide.source
            now = self.clock()
            if not self.surface.active():
                raise TargetLost("Focus lost. Bring this card forward and select again.")
            if self.started is not None:
                elapsed = now - self.started
                if elapsed >= DURATION:
                    self.stop("Pass complete. Select a button for a new pass.", complete=True)
                    return
                self.c.coords(self.card.bar, 48, 494, 48 + 864 * elapsed / DURATION, 499)
            frame = source.poll()
            if frame:
                if self.last is None:
                    self.last = guide.start()
                    self.started = now
                else:
                    self.last = guide.update()
                if self.guide is not guide:
                    return
                self._controls()
                self._state(
                    "TRACKING",
                    f"{guide.target.title()} found. Try Move, Cover or Replace.",
                    f"Guide {self.last['mark_revision']}   ·   {source.received} samples   ·   Esc closes",
                )
                paint(self.c, guide.board)
                self.next_read = now + RECHECK
            if source.reader.ready and source.reader.pending is None:
                if self.action:
                    self._apply()
                if self.surface.dirty or now >= self.next_read:
                    source.request()
            if self.last and (not guide.board.listening or not guide.board.visible or guide.board.dragging):
                raise TargetLost("Operator control changed. Select the button again.")
            self._schedule()
        except TargetLost as exc:
            self.stop(str(exc))
        except (RuntimeError, OSError, ValueError, tk.TclError):
            self.stop("The window or reader changed. Select again.")

    def stop(self, message="Stopped. Select a button to start again.", *, complete=False):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        guide, self.guide = self.guide, None
        if guide:
            source = guide.source
            guide.close()
            self.results.append(
                dict(
                    target=guide.target,
                    reason=message,
                    measurements=source.received,
                    duplicate_suppressed=guide.duplicate_suppressed,
                    delivered=guide.link.delivered,
                    guide_revision=self.last["mark_revision"] if self.last else 0,
                    pending=len(guide.link.pending),
                    metrics=source.metrics,
                    reader_exited=source.reader.process.poll() is not None,
                )
            )
            del self.results[:-16]
        self.action = None
        self._clear()
        self._controls()
        self._state("DONE" if complete else "STOPPED", message)

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.stop("Practice closed.")
        finally:
            if self.surface:
                self.surface.close()
            self.root.quit()


def launch():
    """Own a local controller and visual lease. Only the visible operator can start a pass."""
    if os.name != "nt":
        print("Windows accessibility practice requires Windows.", file=sys.stderr)
        return 2
    try:
        with ExitStack() as stack:
            for name in ("buddy", "visual"):
                lock = DisplayLease(name)
                lock.acquire()
                stack.callback(lock.close)
            root = tk.Tk()
            stack.callback(root.destroy)
            root.withdraw()
            root.configure(bg=BASE)
            session = WindowsPractice(root)
            stack.callback(session.close)
            root.deiconify()
            root.update_idletasks()
            session.open()
            root.mainloop()
            print(
                json.dumps(
                    dict(
                        source="windows.uia",
                        surface="practice",
                        passes=session.results,
                        display_confirmed=False,
                    )
                )
            )
        return 0
    except (ValueError, RuntimeError, tk.TclError, OSError) as exc:
        print(f"Windows practice unavailable. {exc}", file=sys.stderr)
        return 2
