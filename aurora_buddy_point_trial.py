"""One operator-timed pointing check. No provider controls. Optional evidence keeps a red silhouette only."""

from __future__ import annotations

from contextlib import ExitStack
from io import BytesIO
import json
import math
import os
from pathlib import Path
import time
import tkinter as tk

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from aurora_buddy_feed import DisplayLease
from aurora_buddy_overlay_check import CardArea, CheckWindow, setup, admitted
from aurora_buddy_overlay_scene import WIDTH, HEIGHT, WHITE, MINT, ICE, _plate, _text, controls
from aurora_buddy_playback import require

REQUEST = "Only on the visible Lantern Night card, point once at the blue Preview button with one red arrow. If hidden, stop. No clicks, typing, scrolling or switching windows."
SECONDS = 12
CORRECTION_REQUEST = (
    "On the visible Lantern Night card, point one red arrow at the blue Review button on the right. "
    "If corrected, move that same arrow. If hidden, stop. No clicks, typing, scrolling or switching apps."
)
FOLLOW_UP = "Preview instead"
CORRECTION_SECONDS = 18
MAX_CORRECTION_SECONDS = 55
STOP_WARNING_SECONDS = 3
CLEARANCE_SECONDS = 25
FOCUS_LOST = "The card lost focus."


class FieldSampler:
    """A single pass. A delivered focus loss is final, even if focus returns before the next read."""

    def __init__(self, area, base, clock):
        self.area, self.base, self.clock = area, base, clock
        self.origin = self.stopped_at = self.last_valid = None
        self.reason = None
        self.reads = 0

    def start(self):
        require(self.origin is None and self.reason is None, "This field cannot restart.")
        self.origin = self.clock()
        return self.origin

    def stop(self, reason):
        if self.reason is None:
            self.reason = reason
            self.stopped_at = self.clock()

    def bind(self, window, cleanup):
        # A toplevel bind tag sees descendant events too. Ignore a child changing focus.
        def watch(sequence, reason):
            def lost(event):
                if event.widget is window:
                    self.stop(reason)

            token = window.bind(sequence, lost, add="+")
            cleanup.callback(window.unbind, sequence, token)

        watch("<FocusOut>", FOCUS_LOST)
        watch("<Deactivate>", FOCUS_LOST)
        watch("<Unmap>", "The card was hidden.")

    def sample(self, pump):
        """Process queued events before accepting a candidate. Never keep an interrupted read."""
        require(self.origin is not None, "The field has not started.")
        if self.reason is not None:
            return
        before = self.clock()
        if before >= self.origin + SECONDS:
            self.stop("timer")
            return
        try:
            candidate = red_trace(self.base, self.area.read())
            pump()
            if self.reason is not None:
                return
            if candidate:
                self.area.guard()
                if self.reason is not None:
                    return
            now = self.clock()
            if now - before > 0.25:
                self.stop("slow sample")
            elif now >= self.origin + SECONDS:
                self.stop("timer")
            else:
                self.reads += 1
                self.last_valid = now
                if candidate:
                    self.stop("red trace")
                    return candidate
        except (OSError, ValueError, RuntimeError) as exc:
            self.stop("field read failed" if isinstance(exc, OSError) else str(exc) or "field read failed")

    def result(self):
        def elapsed(t):
            return None if t is None else round((t - self.origin) * 1000)

        require(self.origin is not None and self.reason is not None, "The field has not ended.")
        return dict(
            field_reads=self.reads,
            sampling_stopped_ms=elapsed(self.stopped_at),
            last_valid_read_ms=elapsed(self.last_valid),
            stop_reason=self.reason,
        )


class Clearance:
    """Manual observations after a view change. No screen reads or provider state."""

    def __init__(self):
        self.changed = self.last_seen = self.cleared = None

    def change(self, now):
        if self.changed is not None or not self._valid(now):
            return False
        self.changed = now
        return True

    @staticmethod
    def _valid(now):
        return type(now) in (int, float) and 0 <= now <= 1e12

    def report(self, visible, now):
        if (
            self.changed is None
            or type(visible) is not bool
            or self.cleared is not None
            or not self._valid(now)
            or now < self.changed
            or (self.last_seen is not None and now < self.last_seen)
            or (visible and now == self.last_seen)
        ):
            return False
        if visible:
            self.last_seen = now
        else:
            self.cleared = now
        return True

    def result(self):
        def ms(t):
            return None if t is None else round((t - self.changed) * 1000)

        return dict(
            source="operator",
            view_changed=self.changed is not None,
            last_reported_visible_ms=ms(self.last_seen),
            reported_clear_ms=ms(self.cleared),
        )


def clearance_outcome(report):
    """Describe observations only. A timeout or a closed window says nothing about the arrow."""
    if not report.get("view_changed"):
        return "not_checked"
    seen = report["last_reported_visible_ms"] is not None
    if report["reported_clear_ms"] is None:
        return "visible_only" if seen else "unobserved"
    return "visible_then_clear" if seen else "clear_at_first_report"


def observe_clearance(panel, timer, status):
    """Let the operator keep a neutral backdrop under any lingering external mark."""
    c = panel.canvas
    clock = Clearance()
    c.unbind("<Button-1>")
    # Replace the active instructions before placing any controls over the card.
    # Keep both targets and the arrow area unchanged for observation.
    c.create_rectangle(0, 410, WIDTH, HEIGHT, fill="#091427", outline="")
    c.create_text(
        WIDTH // 2,
        511,
        text="Optional check   ·   Esc closes the card only",
        font=("Segoe UI", -16),
        fill=ICE,
    )
    until = time.perf_counter() + CLEARANCE_SECONDS

    def record(visible):
        now = time.perf_counter()
        return not panel.cancelled and now < until and clock.report(visible, now)

    def change():
        if panel.cancelled or clock.changed is not None or time.perf_counter() >= until:
            return
        c.delete("all")
        c.configure(bg="#172c48")
        c.update_idletasks()
        now = time.perf_counter()
        if panel.cancelled or now >= until or not clock.change(now):
            return
        status.configure(text="Did the red arrow stay on the blank card?")

        def visible():
            if record(True):
                report.configure(text="Still visible")
                clear.configure(text="Gone now")

        def gone():
            if record(False):
                panel.cancel()

        report = tk.Button(c, text="Arrow visible", command=visible)
        clear = tk.Button(c, text="Already clear", command=gone)
        for x, b in ((285, report), (675, clear)):
            b.configure(font=("Segoe UI", -21, "bold"), bg="#235886", fg=WHITE, bd=0)
            c.create_window(x, 465, window=b, width=300, height=60)

    button = tk.Button(
        c,
        text="I stopped and muted Skydive   ·   Check arrow",
        command=change,
        font=("Segoe UI", -19, "bold"),
        bg=MINT,
        fg="#071529",
        bd=0,
    )
    c.create_window(480, 461, window=button, width=640, height=58)
    while not panel.cancelled and time.perf_counter() < until:
        if clock.changed is not None:
            left = max(0, math.ceil(until - time.perf_counter()))
            timer.configure(
                text=f"Report what you see   ·   {left} s   ·   Esc exits   ·   No screen reads"
            )
        panel.root.update()
        time.sleep(0.04)
    return clock.result()


def plate(*, correction=False):
    im = _plate().copy()
    controls(im, 278)
    d = ImageDraw.Draw(im)
    _text(d, 914, 42, "One correction" if correction else "One pointing check", 17, ICE, False, "rm")
    hint = (
        "Stop at the switch, any trouble or time limit." if correction else "Two inert buttons. No actions."
    )
    _text(d, 48, 446, hint, 23, WHITE, True)
    _text(d, 48, 478, "The timer cannot stop Skydive. Use its own Stop control.", 18, ICE)
    return im


def red_trace(reference, pixels):
    """Return only a bounded binary silhouette over the known card. Discard all incoming RGB."""
    require(len(pixels) == WIDTH * HEIGHT * 3, "Wrong field size.")
    if pixels == reference.tobytes():
        return None
    rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(HEIGHT, WIDTH, 3)
    changed = np.any(rgb != np.asarray(reference), axis=2)
    r, g, b = np.moveaxis(rgb, 2, 0)
    mask = changed & (r > 190) & (g < 130) & (b < 130)
    y, x = np.where(mask)
    require(
        0 < len(x) < 8500 and 142 <= y.min() and y.max() < 410 and 40 <= x.min() and x.max() < 920,
        "Unexpected changes in the pointing area.",
    )
    ink = Image.fromarray(mask.astype(np.uint8) * 255)
    permitted = np.asarray(ink.filter(ImageFilter.MaxFilter(7))) > 0
    require(not np.any(changed & ~permitted), "Unexpected pixels outside the red trace.")
    if len(x) < 65 or max(x.max() - x.min(), y.max() - y.min()) < 28:
        return None
    require(x.max() - x.min() < 490 and y.max() - y.min() < 260, "Trace extends too far.")
    result = reference.copy()
    result.paste("#ff3b30", (0, 0, WIDTH, HEIGHT), ink)
    return result, ink.getbbox(), len(x)


def trial_limit(correction, seconds):
    """The original pointing card and optional PNG retain the fixed 12-second limit."""
    require(type(correction) is bool, "Choose a valid trial.")
    if seconds is None:
        return CORRECTION_SECONDS if correction else SECONDS
    require(
        correction and type(seconds) is int and 15 <= seconds <= MAX_CORRECTION_SECONDS,
        "Only the correction card accepts a limit of 15 to 55 seconds.",
    )
    return seconds


def observe_field(panel, timer, status, base, capture, *, correction=False, seconds=None):
    """Keep the operator reminder independent of the optional one-shot sampler."""
    require(not (capture and correction), "The correction card has no capture route.")
    limit = trial_limit(correction, seconds)
    window, c = panel.root, panel.canvas
    field = None
    hits = []
    seen = None

    with ExitStack() as cleanup:
        if capture:
            area = CardArea(panel.api, window, c)
            cleanup.callback(area.close)
            field = FieldSampler(area, base, time.perf_counter)
            field.bind(window, cleanup)
            deadline = time.perf_counter() + 0.7

            def preflight():
                panel.pump()
                require(field.reason is None, field.reason)
                require(time.perf_counter() < deadline, "Capture fell behind.")

            admitted(area, base.tobytes(), None, deadline, preflight)

        c.bind("<Button-1>", lambda event: hits.append(True))
        origin = field.start() if field else time.perf_counter()
        end = origin + limit
        first_prompt = True
        finished = False

        def finish():
            nonlocal finished
            if not finished and not panel.cancelled and time.perf_counter() < end:
                finished = True

        def pump():
            window.update()
            if field and (hits or panel.cancelled):
                field.stop("card click" if hits else "local exit")

        while time.perf_counter() < end and not panel.cancelled:
            pump()
            now = time.perf_counter()
            if hits or panel.cancelled or finished or now >= end:
                break
            if correction and first_prompt:
                require(
                    panel.api.user.GetForegroundWindow() == panel.api.root(window),
                    "The correction card lost focus before GO. Leave Skydive off.",
                )
                # Keep this local control outside the measured field. It never contacts Skydive.
                done = tk.Button(
                    timer.master,
                    text="Finish card",
                    command=finish,
                    bg="#20465c",
                    fg=WHITE,
                    font=("Segoe UI", -17, "bold"),
                    bd=0,
                )
                cleanup.callback(done.destroy)
                timer.place_configure(width=WIDTH - 170)
                cleanup.callback(timer.place_configure, width=WIDTH)
                done.place(x=WIDTH - 166, y=HEIGHT, width=166, height=32)
                first_prompt = False
            remaining = math.ceil(end - now)
            if field and field.reason:
                cleanup.close()
                status.configure(text=f"Operator only   ·   Stop within {remaining} s")
                timer.configure(text="Capture stopped   ·   Stop Skydive at the first result or time limit")
                time.sleep(0.04)
                continue
            if correction and remaining <= STOP_WARNING_SECONDS:
                # Leave time to reach the external Stop control, even if the first arrow is late.
                status.configure(text=f"Stop Skydive   ·   {remaining} s left", fg="#ffcc70")
                timer.configure(text="No new messages   ·   Use Skydive Stop now", fg="#ffcc70")
                time.sleep(0.04)
                continue
            status.configure(text=f"GO   ·   Stop within {remaining} s")
            instruction = (
                "Paste once   ·   Correct only after the first arrow"
                if correction
                else "Open Skydive and paste once"
            )
            timer.configure(text=f"GO   ·   {instruction}   ·   Stop within {remaining} s")
            if field is None:
                time.sleep(0.04)
                continue
            seen = field.sample(pump)
            if seen or hits or panel.cancelled or field.reason in ("slow sample", "timer"):
                break
            if not field.reason:
                time.sleep(0.055)

        if hits:
            ending = "card click"
        elif panel.cancelled:
            ending = "local exit"
        elif finished:
            ending = "operator finish"
        elif field and field.reason in ("red trace", "slow sample"):
            ending = field.reason
        else:
            ending = "timer"
        if field:
            field.stop(ending)
            details = field.result()
        else:
            details = dict(
                field_reads=0, sampling_stopped_ms=None, last_valid_read_ms=None, stop_reason=ending
            )
    return (
        dict(
            started=True,
            seconds=round(time.perf_counter() - origin, 2),
            **details,
            end_reason=ending,
            card_clicks=len(hits),
            trace_saved=False,
            provider_status="unknown",
        ),
        seen,
    )


def run(destination=None, *, correction=False, seconds=None):
    limit = trial_limit(correction, seconds)
    require(not correction or destination is None, "The correction card has no capture route.")
    request = CORRECTION_REQUEST if correction else REQUEST
    if destination:
        destination = destination.absolute()
        require(
            destination.suffix.lower() == ".png"
            and not destination.drive.startswith("\\")
            and ":" not in destination.name
            and destination.resolve() == destination
            and destination.parent.is_dir()
            and not os.path.lexists(destination),
            "Choose a new local PNG.",
        )
    api = setup()
    require(len(api.displays()) == 1, "Use a single clean display for this check.")
    with ExitStack() as stack:
        for key in ("buddy", "visual", "projection"):
            lease = DisplayLease(key)
            lease.acquire()
            stack.callback(lease.close)
        back = tk.Tk()
        stack.callback(back.destroy)
        back.withdraw()
        back.configure(bg="#050f20")
        back.attributes("-fullscreen", True)
        back.title("Lantern Night · Backdrop")
        if destination is None:
            window = back
            panel = CheckWindow(window, api, embedded=True)
        else:
            back.deiconify()
            window = tk.Toplevel(back)
            window.withdraw()
            panel = CheckWindow(window, api)
            back.bind("<Escape>", panel.cancel)
            back.protocol("WM_DELETE_WINDOW", panel.cancel)
        window.title("Lantern Night · Esc closes this card only")
        status = tk.Label(
            back,
            bg="#050f20",
            fg=MINT,
            font=("Segoe UI", -44, "bold"),
            text="SETUP   ·   Leave Skydive off",
        )
        if back.winfo_screenheight() >= 960:
            status.place(relx=0.5, rely=0.5, y=-420, anchor="center")
        c = panel.canvas
        c.delete("all")
        c.create_text(
            480,
            49,
            text=(
                f"Lantern Night    /    One correction    /    {limit} s maximum"
                if correction
                else "Lantern Night    /    One 12-second check"
            ),
            font=("Segoe UI", -31, "bold"),
            fill=WHITE,
        )
        c.create_text(
            480,
            110,
            text="Default speed  ·  Included usage  ·  Mic muted  ·  Skydive off",
            font=("Segoe UI", -21),
            fill=MINT,
        )
        c.create_text(
            480, 202, text=request, width=820, justify="center", font=("Segoe UI", -24), fill=WHITE
        )
        c.create_text(
            480,
            304,
            text=(
                "After GO, use your Skydive shortcut (default Ctrl+Shift+Space). Paste once."
                if correction
                else "Copy first. Click Start, wait for GO, then open Skydive and paste once."
            ),
            font=("Segoe UI", -20),
            fill=ICE,
        )
        c.create_text(
            480,
            343,
            text=(
                f'Only after Review, type "{FOLLOW_UP}" once. Stop on switch or trouble.'
                if correction
                else "Use Skydive Stop at the first result, any trouble or time limit."
            ),
            font=("Segoe UI", -20),
            fill=ICE,
        )
        mode = "Red silhouette only" if destination else "No screen reads by Aurora"
        c.create_text(
            480,
            500,
            text=(
                "Use Skydive Stop first, then Finish card or Esc. No repeat. No Aurora recording."
                if correction
                else mode + "   ·   Esc closes this card only. No repeat."
            ),
            font=("Segoe UI", -17),
            fill=ICE,
        )
        start = []

        def begin():
            if not start and api.user.GetForegroundWindow() == api.root(window):
                start.append(True)

        def copy():
            if start:
                return
            window.clipboard_clear()
            window.clipboard_append(request)
            copy_button.configure(text="Copied")

        copy_button = tk.Button(
            c,
            text="1   Copy request",
            command=copy,
            font=("Segoe UI", -22, "bold"),
            bg="#234873",
            fg=WHITE,
            bd=0,
        )
        go = tk.Button(
            c, text="2   Start", command=begin, font=("Segoe UI", -22, "bold"), bg=MINT, fg="#071529", bd=0
        )
        c.create_window(287, 421, window=copy_button, width=320, height=62)
        c.create_window(672, 421, window=go, width=320, height=62)
        if window is back:
            back.deiconify()
        window.lift()
        until = time.perf_counter() + 90
        while not start:
            panel.pump()
            require(time.perf_counter() < until, "Setup timed out before Start.")
            time.sleep(0.02)
        copy_button.destroy()
        go.destroy()
        c.delete("all")
        panel.slot = c.create_image(0, 0, anchor="nw")
        base = plate(correction=correction)
        panel.paint(base)
        timer = tk.Label(c.master, bg="#091427", fg=MINT, font=("Segoe UI", -22, "bold"))
        timer.place(x=0, y=HEIGHT, width=WIDTH, height=32)
        summary, seen = observe_field(
            panel, timer, status, base, destination is not None, correction=correction, seconds=seconds
        )
        if correction:
            # No inference from elapsed time, button presses or a lingering annotation.
            summary.update(trial="correction", limit_seconds=limit, correction_observed=None)
        status.configure(text="STOP SKYDIVE NOW   ·   Check the mic is muted", fg="#ffcc70")
        timer.configure(text="STOP SKYDIVE NOW   ·   Check the mic is muted   ·   No repeat", fg="#ffcc70")
        window.update_idletasks()
        if seen and destination and not summary["card_clicks"] and not panel.cancelled:
            im, box, count = seen
            image = BytesIO()
            im.save(image, format="PNG")
            with destination.open("xb") as f:
                f.write(image.getvalue())
            summary.update(trace_saved=True, red_bounds=box, red_pixels=count)
        if summary["end_reason"] == "operator finish":
            summary["clearance"] = Clearance().result()
        else:
            summary["clearance"] = observe_clearance(panel, timer, status)
        summary["clearance_outcome"] = clearance_outcome(summary["clearance"])
        print(json.dumps(summary), flush=True)
        return summary


def execute(destination=None, *, correction=False, seconds=None):
    try:
        run(destination, correction=correction, seconds=seconds)
        return 0
    except (OSError, ValueError, RuntimeError, tk.TclError) as exc:
        print(json.dumps(dict(status="stopped", reason=str(exc), provider_status="unknown")))
        return 2
