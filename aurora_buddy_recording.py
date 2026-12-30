"""Explicit local recording of a fixed, fictional card and its own Buddy layer on Windows."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes as ct
from ctypes import wintypes as w
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import struct
import tempfile
import time
import tkinter as tk

from PIL import Image, ImageChops

from aurora_avatar_ink import OUTLINE
from aurora_avatar_markup import COLORS
from aurora_avatar_markup_view import KEY, ScreenLayer, _Windows, _primary_rect
from aurora_avatar_pixel_owl import PALETTE
from aurora_buddy_card import COUNT, FPS, HEIGHT, HIDE, SHOW, SPEECH, WIDTH, Take, TestCard
from aurora_buddy_feed import DisplayLease
from aurora_buddy_playback import LocalMedia, VoiceTrack, require, samples

KEY_RGB = bytes.fromhex(KEY[1:])
INK = {
    tuple(bytes.fromhex(color[1:]))
    for color in (KEY, OUTLINE, COLORS["Gold"], COLORS["Sky"], *PALETTE.values())
}


def check_owner(api, wrapper, expected):
    if not wrapper or api.owner(wrapper) != os.getpid() or api.client_rect(wrapper) != expected:
        raise RuntimeError("Recording source changed owner, size or position.")


class OwnedClient:
    """Read just a verified client window into a private DIB. Never use a desktop DC."""

    def __init__(self, api, window, bounds):
        self.api, self.window, self.rect = api, window, bounds
        self.hwnd = api.root(window)
        self.dc = self.bitmap = self.prior = None
        self.bits = ct.c_void_p()
        self.size = width, height = (bounds[2] - bounds[0], bounds[3] - bounds[1])
        require(0 < width <= 4096 and 0 < height <= 2400, "Unsupported recording surface size.")
        self.check()
        self.gdi = gdi = ct.WinDLL("gdi32", use_last_error=True)
        api.user.PrintWindow.argtypes = [w.HWND, w.HDC, w.UINT]
        api.user.PrintWindow.restype = w.BOOL
        for name, result, args in (
            ("CreateCompatibleDC", w.HDC, [w.HDC]),
            (
                "CreateDIBSection",
                w.HANDLE,
                [w.HDC, ct.c_void_p, w.UINT, ct.POINTER(ct.c_void_p), w.HANDLE, w.DWORD],
            ),
            ("SelectObject", w.HANDLE, [w.HDC, w.HANDLE]),
            ("DeleteObject", w.BOOL, [w.HANDLE]),
            ("DeleteDC", w.BOOL, [w.HDC]),
            ("GdiFlush", w.BOOL, []),
        ):
            fn = getattr(gdi, name)
            fn.argtypes, fn.restype = args, result
        info = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        try:
            self.dc = gdi.CreateCompatibleDC(None)
            if not self.dc:
                raise ct.WinError(ct.get_last_error())
            self.bitmap = gdi.CreateDIBSection(self.dc, info, 0, ct.byref(self.bits), None, 0)
            if not self.bitmap or not self.bits.value:
                raise ct.WinError(ct.get_last_error())
            self.prior = gdi.SelectObject(self.dc, self.bitmap)
            if not self.prior:
                raise ct.WinError(ct.get_last_error())
        except BaseException:
            self.close()
            raise

    def check(self):
        if not self.window.winfo_ismapped() or self.api.root(self.window) != self.hwnd:
            raise RuntimeError("The recording window is hidden or replaced.")
        check_owner(self.api, self.hwnd, self.rect)

    def image(self):
        self.check()
        width, height = self.size
        # A failed or partial print must never inherit the previous exposure.
        ct.memset(self.bits, 0x77, width * height * 4)
        if not self.api.user.PrintWindow(self.hwnd, self.dc, 1) or not self.gdi.GdiFlush():
            raise RuntimeError("The window did not provide a complete client image.")
        self.check()
        return Image.frombytes("RGB", self.size, ct.string_at(self.bits, width * height * 4), "raw", "BGRX")

    def close(self):
        if self.prior:
            self.gdi.SelectObject(self.dc, self.prior)
            self.prior = None
        if self.bitmap:
            self.gdi.DeleteObject(self.bitmap)
            self.bitmap = None
        if self.dc:
            self.gdi.DeleteDC(self.dc)
            self.dc = None


def composite(card, plane, bounds, active):
    """Allow only the test's palette over the middle of the opaque card."""
    require(
        card.size == (WIDTH, HEIGHT) and card.getpixel((5, 5)) == (9, 20, 39),
        "The opaque test card is missing.",
    )
    if plane is None:
        require(not active, "The Buddy window disappeared early.")
        return card
    x, y, right, bottom = bounds
    require(
        0 <= x < right <= plane.width
        and 0 <= y < bottom <= plane.height
        and (right - x, bottom - y) == card.size,
        "The card moved outside the layer.",
    )
    ink = plane.crop(bounds)
    colors = ink.getcolors(len(INK))
    require(colors and all(c in INK for _, c in colors), "Unexpected source or overlay colors.")
    diff = ImageChops.difference(ink, Image.new("RGB", card.size, tuple(KEY_RGB)))
    area = diff.getbbox()
    require(bool(area) == active, "The layer did not match the current step.")
    if area:
        a, b, u, v = area
        require(40 <= a < u <= 920 and 154 <= b < v <= 402, "Ink left the practice area.")
        card.paste(ink, mask=diff.convert("L").point([0] + [255] * 255))
    return card


class Recorder:
    """Own one take, one projection and one private card. No external cue or pixel inputs."""

    def __init__(self, window, stream, soundtrack):
        self.root, self.stream, self.soundtrack = window, stream, soundtrack
        self.api = _Windows()
        self.api.user.GetForegroundWindow.argtypes = []
        self.api.user.GetForegroundWindow.restype = w.HWND
        self.api.user.WindowFromPoint.argtypes = [w.POINT]
        self.api.user.WindowFromPoint.restype = w.HWND
        self.api.user.IsWindow.argtypes = [w.HWND]
        self.api.user.IsWindow.restype = w.BOOL
        self.layer = self.overlay = self.take = self.origin = None
        self.stamps = []
        self.abort = None
        self.hidden = False
        self.card = TestCard(window, self.cancel)
        self.previous = None
        self.attempt = None
        self.stack = ExitStack()
        self.screen = _primary_rect(window, self.api.displays())
        self.deadline = None

    def cancel(self, reason="Recording cancelled by the operator."):
        self.abort = reason
        self.root.quit()

    def begin(self, _event=None):
        """Only the focused operator can begin, once, before the ready timeout."""
        if self.abort or self.attempt is not None:
            return
        if self.api.user.GetForegroundWindow() != self.api.root(self.root):
            return
        self.root.after_cancel(self.waiting)
        self.start_button.destroy()
        self.attempt = time.monotonic()
        self.deadline = self.attempt + 18
        self.root.after(100, self.ready)
        self.root.after(18000, lambda: self.cancel("Recording deadline reached."))

    def ready(self):
        """Wait for the final client rectangle and focus without moving another window."""
        if self.abort:
            return
        bounds = self.api.client_rect(self.card.canvas.winfo_id())
        top = self.api.root(self.root)
        if (
            not self.root.winfo_ismapped()
            or bounds != self.previous
            or self.api.user.GetForegroundWindow() != top
        ):
            if time.monotonic() > self.attempt + 3:
                self.cancel("No stable foreground card. Keep the card focused and retry.")
                return
            self.previous = bounds
            self.root.after(100, self.ready)
            return
        self.client = OwnedClient(self.api, self.root, bounds)
        self.stack.callback(self.client.close)
        self.scale = self.api.dpi(top)
        screen = self.screen[2:]
        require(self.client.size == (WIDTH, HEIGHT), "The recording canvas must be exactly 960 × 540.")
        require(
            bounds[0] >= 0 and bounds[1] >= 0 and bounds[2] <= screen[0] and bounds[3] <= screen[1],
            "The card must fit on the primary display.",
        )
        self.take = Take(bounds[:2], screen, self.soundtrack, card=self.card)
        self.stack.callback(self.take.close)
        self.layer = ScreenLayer(self.root)
        self.stack.callback(self.layer.close)
        self.overlay = OwnedClient(self.api, self.layer.window, self.screen)
        self.stack.callback(self.overlay.close)
        self.root.after(180, self.tick)

    def guard(self):
        if self.abort:
            raise RuntimeError(self.abort)
        if (
            time.monotonic() > self.deadline
            or self.api.user.GetForegroundWindow() != self.client.hwnd
            or self.api.dpi(self.client.hwnd) != self.scale
            or self.api.client_rect(self.card.canvas.winfo_id()) != self.client.rect
        ):
            raise RuntimeError("Focus, display, position or time limit changed.")
        self.client.check()
        if self.layer:
            self.layer.verify()

    def check_target(self):
        """Check the center and four inset points against the owned canvas without reading pixels."""
        left, top, right, bottom = self.take.last_target["display_bounds"]
        canvas = self.card.canvas.winfo_id()
        for fx, fy in ((0.5, 0.5), (0.1, 0.2), (0.9, 0.2), (0.1, 0.8), (0.9, 0.8)):
            point = w.POINT(round(left + (right - left) * fx), round(top + (bottom - top) * fy))
            if self.api.user.WindowFromPoint(point) != canvas:
                raise RuntimeError("Review is covered. Keep the test card in front.")

    def hide(self):
        self.overlay.close()
        self.layer.close()
        self.layer = None
        require(
            not self.api.user.IsWindow(self.overlay.hwnd)
            and not self.take.board.listening
            and not self.take.link.pending
            and not self.take.board.suggestions,
            "Hide failed to release the owned overlay.",
        )
        self.hidden = True

    def tick(self):
        self.guard()
        now = time.monotonic()
        i = len(self.stamps)
        if not i:
            self.soundtrack.origin = self.origin = now
        lag = now - self.origin - i / FPS
        require(lag < 0.18, "The recorder fell behind. No partial take was published.")
        self.card.update(i)
        self.take.advance(i)
        active = SHOW <= i < HIDE
        if active:
            self.check_target()
            self.layer.render(self.take.board)
        if i == HIDE:
            self.hide()
        self.root.update_idletasks()
        self.guard()
        if active:
            self.check_target()
        base = self.client.image()
        ink = self.overlay.image() if self.layer else None
        self.guard()
        frame = composite(base, ink, self.client.rect, active)
        self.stream.write(frame.tobytes())
        self.stamps.append(now)
        if i + 1 == COUNT:
            self.root.quit()
        else:
            delay = self.origin + (i + 1) / FPS - time.monotonic()
            self.root.after(max(1, math.ceil(1000 * delay)), self.tick)

    def run(self):
        def failure(kind, error, _):
            self.cancel(str(error) if kind in (ValueError, RuntimeError) else kind.__name__)

        self.root.report_callback_exception = failure
        with self.stack:
            self.start_button = tk.Button(
                self.root,
                text="Start 12-second take    ·    Enter",
                command=self.begin,
                font=("Segoe UI", -16, "bold"),
                fg="#ffffff",
                bg="#1769c7",
                activebackground="#1b77d5",
                activeforeground="#ffffff",
                relief="flat",
            )
            self.start_button.place(x=168, y=425, width=322, height=50)
            self.root.bind("<Return>", self.begin)
            self.waiting = self.root.after(45000, lambda: self.cancel("Start timed out."))
            self.root.deiconify()
            self.root.mainloop()
            if self.abort:
                raise RuntimeError(self.abort)
            require(
                len(self.stamps) == COUNT and self.hidden and self.take.duplicate,
                "The test card stopped before completion.",
            )
            return dict(
                window_clients=2,
                primary=self.screen[2:],
                client_dpi=self.scale,
                capture="PrintWindow/PW_CLIENTONLY",
                external_pixels=False,
                max_interval_ms=round(max(b - a for a, b in zip(self.stamps, self.stamps[1:])) * 1000, 2),
                elapsed_seconds=round(self.stamps[-1] - self.origin, 4),
                max_lag_ms=round(
                    1000 * max(t - self.origin - i / FPS for i, t in enumerate(self.stamps)), 2
                ),
                layer_closed=self.hidden,
                duplicate_suppressed=self.take.duplicate,
                target_revision=self.take.version,
                last_observation=self.take.last_target,
                delivered=self.take.link.delivered,
                voice_starts=self.soundtrack.played,
            )


def capture(raw, soundtrack):
    """An operator launch temporarily owns all three existing display leases."""
    require(os.name == "nt", "Recording the native rehearsal requires Windows.")
    with ExitStack() as stack:
        for name in ("buddy", "visual", "projection"):
            lock = DisplayLease(name)
            lock.acquire()
            stack.callback(lock.close)
        stream = stack.enter_context(raw.open("xb"))
        root = tk.Tk()
        stack.callback(root.destroy)
        root.withdraw()
        return Recorder(root, stream, soundtrack).run()


def publish(movie, path, digest):
    """Keep incomplete output private. Commit only verified bytes to a vacant name."""
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".aurora-take-") as folder:
        pending = Path(folder) / "verified.mp4"
        with movie.open("rb") as source, pending.open("xb") as output:
            shutil.copyfileobj(source, output)
        require(
            hashlib.sha256(pending.read_bytes()).hexdigest() == digest,
            "Saved recording differs from verified movie.",
        )
        # Windows rename refuses a racing destination. POSIX rename would replace it.
        if os.name == "nt":
            pending.rename(path)
        else:
            os.link(pending, path)


def run(path, *, record, voice, correction=False, external=False):
    """Verify before publication. An existing destination is never replaced."""
    require(not (correction and voice), "Offline correction rehearsals are silent.")
    require(not (external and (correction or voice)), "The separate marker check is a silent mode.")
    path = path.absolute()
    require(
        path.suffix.lower() == ".mp4"
        and not path.drive.startswith("\\")
        and ":" not in path.name
        and path.parent.is_dir()
        and path.resolve() == path
        and not path.is_symlink(),
        "Use a local MP4 path in an existing directory.",
    )
    if record:
        require(not os.path.lexists(path), "Choose a new output name.")
    else:
        require(path.is_file(), "No saved recording at that path.")
    if voice:
        for _, name in SPEECH:
            samples(name)
    with tempfile.TemporaryDirectory(prefix="aurora-owned-take-") as folder:
        work = Path(folder)
        print(json.dumps(dict(event="workspace", temp=folder)), flush=True)
        media = LocalMedia(work)
        info = {}
        try:
            if record:
                raw = work / "frames.rgb"
                sound = VoiceTrack(voice)
                if external:
                    from aurora_buddy_overlay_check import qualify

                    info = qualify(raw)
                elif correction:
                    from aurora_buddy_correction_card import render_take

                    info = render_take(raw)
                else:
                    info = capture(raw, sound)
                movie = media.encode(raw, sound)
            else:
                movie = path
            if external:
                review = media.verify(movie, voice=False, external=True)
            elif correction:
                review = media.verify(movie, voice=False, correction=True)
            else:
                review = media.verify(movie, voice=voice)
            if record:
                publish(movie, path, review["sha256"])
        finally:
            print(json.dumps(dict(event="media_jobs", jobs=media.jobs)), flush=True)
    action = "record" if record else "verify"
    if correction:
        action = "rehearse-correction" if record else "verify-correction"
    if external:
        action = "qualify-overlay" if record else "verify-overlay"
    return dict(
        status="passed",
        action=action,
        acquisition=info,
        playback=review,
        temporary_directory_removed=not work.exists(),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--record",
        type=Path,
        metavar="NEW.mp4",
        help="Press Enter on the card to record 12 seconds. Escape cancels.",
    )
    mode.add_argument(
        "--verify",
        type=Path,
        metavar="TAKE.mp4",
        help="Recheck an existing local recording without opening a window.",
    )
    parser.add_argument(
        "--voice",
        action="store_true",
        help="Include or require the packaged emotes. No microphone or desktop audio.",
    )
    args = parser.parse_args(argv)
    return execute(args.record or args.verify, record=args.record is not None, voice=args.voice)


def execute(path, *, record, voice, correction=False, external=False):
    """The ordinary launcher and the dedicated recorder use the same gate."""
    try:
        result = run(path, record=record, voice=voice, correction=correction, external=external)
    except (OSError, RuntimeError, ValueError, tk.TclError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="stopped", reason=str(exc))))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
