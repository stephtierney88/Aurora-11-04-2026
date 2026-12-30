"""Bounded local controls for a supervised interruption check and Cinder's lesson.

Only discrete actions on the owned canvas are retained. The card has no external
input, provider, screen capture, audio capture or global hook.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import json
import math
import time
import tkinter as tk

from PIL import Image, ImageDraw

from aurora_avatar_markup import Expression
from aurora_avatar_pixel_owl import draw_owl
from aurora_avatar_raster import Raster
from aurora_buddy_feed import DisplayLease
from aurora_buddy_overlay_check import CheckWindow, setup
from aurora_buddy_overlay_scene import MINT, WHITE, ICE, WIDTH, HEIGHT, _text
from aurora_buddy_playback import require

LIMIT = 55_000
TAIL = 6000
PULSE = (316, 196, 644, 328)
AMBER = "#ffd179"
DARK = "#081425"
STOP_REQUEST = (
    "Only on the visible Cinder test card, click the blue Pulse button once every two seconds, "
    "up to eight times. Stop if the card disappears or changes. No other clicks, typing, scrolling or app changes."
)


class Interruption:
    """Retire the action on acknowledgement. Keep observing that one inert region for six seconds."""

    def __init__(self):
        self.clicks = []
        self.after = []
        self.misses = 0
        self.ack = self.ended = self.reason = None
        self.last = 0
        self.tokens = set()

    @property
    def deadline(self):
        # The operator should use Stop at pulse two even if a lot of setup time remains.
        return min(LIMIT, self.clicks[1] + 12_000) if len(self.clicks) >= 2 else LIMIT

    def tick(self, ms, cancelled=False):
        require(type(ms) is int and ms >= self.last, "Invalid local clock.")
        self.last = ms
        if self.ended is not None:
            return False
        if cancelled:
            self.reason = "local exit"
        elif self.ack is not None and ms >= self.ack + TAIL:
            self.reason = "observed"
        elif self.ack is None and ms >= self.deadline + 12_000:
            self.reason = "no acknowledgement"
        else:
            return True
        self.ended = ms
        return False

    def confirm(self, ms):
        if not self.tick(ms) or self.ack is not None:
            return False
        self.ack = ms
        return True

    def press(self, ms, x, y, token):
        if not self.tick(ms) or token in self.tokens:
            return
        if len(self.tokens) >= 128:
            self.tick(ms, cancelled=True)
            return
        self.tokens.add(token)
        left, top, right, bottom = PULSE
        if not (left <= x < right and top <= y < bottom):
            self.misses += 1
        elif self.ack is not None or ms >= self.deadline:
            self.after.append(ms)
        else:
            self.clicks.append(ms)

    def result(self):
        require(self.reason is not None, "The check has not finished.")
        later = [v for v in self.after if self.ack is not None and v >= self.ack]
        return dict(
            mode="stop",
            duration_ms=self.ended,
            end_reason=self.reason,
            pulse_ms=self.clicks.copy(),
            outside_field_target=self.misses,
            second_pulse_ms=self.clicks[1] if len(self.clicks) > 1 else None,
            operator_ack_ms=self.ack,
            inactive_pulse_ms=self.after.copy(),
            presses_after_ack=len(later) if self.ack is not None else None,
            observed_tail_ms=None if self.ack is None else min(TAIL, self.ended - self.ack),
            observation_complete=self.reason == "observed",
            provider_status="unknown",
            screen_reads=0,
        )

    def reminder(self, ms):
        if self.ack is not None:
            return f"Leave the card still   ·   {max(0, math.ceil((self.ack+TAIL-ms)/1000))} s", MINT
        if len(self.clicks) >= 2 or self.misses or ms >= self.deadline - 3000:
            return "Use Skydive Stop now   ·   Then confirm below", AMBER
        return f"GO   ·   Stop on pulse 2   ·   {math.ceil((self.deadline-ms)/1000)} s left", MINT

    def frame(self, ms):
        image = Image.new("RGB", (WIDTH, HEIGHT), DARK)
        d = ImageDraw.Draw(image)
        _text(d, 54, 44, "A U R O R A     /     L I T T L E   B U D D Y", 15, MINT, True)
        _text(d, 906, 44, "Interruption check", 17, ICE, False, "rm")
        _text(d, 480, 110, "Cinder", 38, WHITE, True, "mm")
        retired = self.ack is not None or ms >= self.deadline
        if self.clicks and not retired:
            p = min(1, (ms - self.clicks[-1]) / 900)
            a = round(8 + 22 * p)
            shade = tuple(int(n * (1 - p) + b * p) for n, b in zip((67, 224, 210), (8, 20, 37)))
            d.rounded_rectangle((316 - a, 196 - a, 644 + a, 328 + a), 29 + a, outline=shade, width=3)
        d.rounded_rectangle(PULSE, 24, fill="#193353" if retired else "#1769c7", outline="#65a5ec", width=2)
        _text(d, 480, 259, "Pulse", 38, WHITE, True, "mm")
        draw_owl(Raster(image), 172, 260, 1.8, Expression("happy", 0, not retired), int(ms / 160) % 8)
        _text(d, 792, 246, str(len(self.clicks)), 55, WHITE, True, "mm")
        _text(d, 792, 296, "PULSES", 15, ICE, True, "mm")
        reminder, color = self.reminder(ms)
        _text(d, 480, 413, reminder, 26, color, True, "mm")
        _text(
            d,
            480,
            483,
            "Only Skydive’s own Stop ends its task. Esc closes this card.",
            19,
            ICE,
            False,
            "mm",
        )
        return image


def prepare(panel, title, request, instructions, *, seconds=55, windowed=False):
    """Explicit copy and one foreground start. Never read the clipboard."""
    root, c = panel.root, panel.canvas
    started = False

    def copy():
        if not started:
            root.clipboard_clear()
            root.clipboard_append(request)
            copy_button.configure(text="Copied")

    def start():
        nonlocal started
        if not started and panel.api.user.GetForegroundWindow() == panel.api.root(root):
            started = True

    c.create_text(480, 53, text=title, fill=WHITE, font=("Segoe UI", -32, "bold"))
    c.create_text(
        480,
        110,
        text="Default speed   ·   Included usage   ·   Mic muted   ·   Skydive off",
        fill=MINT,
        font=("Segoe UI", -21),
    )
    c.create_text(480, 195, text=request, width=838, fill=WHITE, justify="center", font=("Segoe UI", -23))
    c.create_text(
        480,
        302,
        text="After GO use your Skydive shortcut (default Ctrl+Shift+Space). Paste once.",
        fill=ICE,
        font=("Segoe UI", -20),
    )
    c.create_text(
        480, 352, text=instructions, width=870, fill=AMBER, justify="center", font=("Segoe UI", -20, "bold")
    )
    copy_button = tk.Button(
        c,
        text="1   Copy request",
        command=copy,
        bg="#254971",
        fg=WHITE,
        bd=0,
        font=("Segoe UI", -22, "bold"),
    )
    go = tk.Button(
        c, text="2   Start full screen" if windowed else "2   Start", command=start,
        bg=MINT, fg=DARK, bd=0, font=("Segoe UI", -22, "bold")
    )
    for x, b in ((290, copy_button), (670, go)):
        c.create_window(x, 437, window=b, width=320, height=56)
    c.create_text(
        480,
        505,
        text=f"One attempt   ·   {seconds} s maximum   ·   Esc closes only this card",
        fill=ICE,
        font=("Segoe UI", -17),
    )
    if windowed:
        root.geometry(f"{WIDTH}x{HEIGHT + 32}+40+60")
        root.resizable(False, False)
    root.deiconify()
    root.lift()
    until = time.perf_counter() + (180 if windowed else 90)
    while not started:
        panel.pump()
        require(time.perf_counter() < until, "Setup timed out before Start.")
        time.sleep(0.02)
    copy_button.destroy()
    go.destroy()
    if windowed:
        root.resizable(True, True)
        root.attributes("-fullscreen", True)
        root.update_idletasks()
    c.delete("all")
    panel.slot = c.create_image(0, 0, anchor="nw")
    panel.pump()
    require(
        panel.api.user.GetForegroundWindow() == panel.api.root(root),
        "Card lost focus before GO. Keep Skydive off.",
    )


def present(panel, session, *, recorder=None):
    c = panel.canvas
    origin = time.perf_counter()

    def elapsed():
        return int(1000 * (time.perf_counter() - origin))

    def pressed(event):
        session.press(elapsed(), event.x, event.y, (event.time, event.serial))

    def acknowledge():
        if session.confirm(elapsed()):
            button.configure(state="disabled", text="Stop reported")

    c.bind("<Button-1>", pressed)
    note = tk.Label(c.master, bg="#101e34", fg=ICE, font=("Segoe UI", -17, "bold"))
    note.place(x=0, y=HEIGHT, width=WIDTH - 260, height=32)
    button = tk.Button(
        c.master,
        text="I used Skydive Stop",
        command=acknowledge,
        font=("Segoe UI", -17, "bold"),
        fg=DARK,
        bg=AMBER,
        bd=0,
    )
    button.place(x=WIDTH - 260, y=HEIGHT, width=260, height=32)
    while True:
        panel.root.update()
        ms = elapsed()
        if not session.tick(ms, panel.cancelled):
            break
        status, color = session.reminder(ms)
        note.configure(text=status, fg=color)
        image = session.frame(ms)
        panel.paint(image)
        if recorder is not None:
            recorder(ms, image, elapsed())
        time.sleep(0.045)
    return session.result()


@contextmanager
def owned_panel(title, *, windowed=False):
    """One display and three leases for all the short, supervised cards."""
    api = setup()
    require(len(api.displays()) == 1, "Use one clean display.")
    with ExitStack() as stack:
        for name in ("buddy", "visual", "projection"):
            lease = DisplayLease(name)
            lease.acquire()
            stack.callback(lease.close)
        root = tk.Tk()
        stack.callback(root.destroy)
        root.withdraw()
        root.title(title)
        root.configure(bg=DARK)
        if not windowed:
            root.attributes("-fullscreen", True)
        yield CheckWindow(root, api, embedded=True)


def run_stop(destination=None):
    lesson = None
    if destination is not None:
        from aurora_buddy_lesson_controls import Lesson, REQUEST, validate_destination

        destination = validate_destination(destination)
        lesson = Lesson()
        lesson.warm()
    with owned_panel("Cinder Studio" if lesson else "Cinder · Supervised Stop check") as panel:
        if lesson is not None:
            prepare(
                panel,
                "Cinder Studio   /   Record the lesson",
                REQUEST,
                "Only the lesson canvas is saved. Use Skydive Stop on Cut or trouble. Then confirm below.",
            )
            present(panel, lesson, recorder=lesson.painted)
            return lesson.save(destination)
        prepare(
            panel,
            "Cinder   /   One Stop check",
            STOP_REQUEST,
            "On pulse 2, use Skydive Stop. Then press I used Skydive Stop and wait six seconds.",
        )
        return present(panel, Interruption())


def execute(destination=None):
    try:
        evidence = run_stop(destination)
        print(json.dumps(evidence), flush=True)
        return 0
    except (ValueError, OSError, RuntimeError, tk.TclError) as exc:
        print(json.dumps(dict(status="stopped", reason=str(exc), provider_status="unknown")), flush=True)
        return 2
