"""Bounded Windows qualification of one fixed foreground card and one owned marker process."""

from __future__ import annotations

from contextlib import ExitStack
import ctypes as ct
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk

from PIL import ImageTk
import psutil

from aurora_avatar_markup_view import _Windows, REQUIRED
from aurora_buddy_card import COUNT, FPS, HEIGHT, WIDTH, RETIRE, HIDE, Take
from aurora_buddy_feed import DisplayLease
from aurora_buddy_overlay_marker import FOOTER, OFFSET, SIZE
from aurora_buddy_overlay_scene import card, reference
from aurora_buddy_playback import require
from aurora_buddy_recording import OwnedClient

LIMIT = 45
LAG = 0.18
FRAME_BYTES = WIDTH * HEIGHT * 3


class OutsideArrow:
    """One child, one parent-to-child pipe, one appearance. No external handle selection."""

    def __init__(self, api):
        self.api = api
        self.process = self.handle = self.created = None
        self.shown = self.retired = False

    def prepare(self, hwnd):
        require(self.process is None and not self.retired, "The marker session was already used.")
        require(hwnd and self.api.owner(hwnd) == os.getpid(), "The original card is unavailable.")
        worker = Path(__file__).with_name("aurora_buddy_overlay_marker.py")
        self.process = p = subprocess.Popen(
            [sys.executable, "-I", "-B", str(worker)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.created = psutil.Process(p.pid).create_time()
        print(json.dumps(dict(event="marker", pid=p.pid, created=self.created)), flush=True)
        p.stdin.write((json.dumps([os.getpid(), hwnd]) + "\n").encode("ascii"))

    def poll(self):
        import msvcrt

        p = self.process
        require(p is not None and p.poll() is None, "Marker process ended early.")
        if self.handle is not None:
            return
        count = w.DWORD()
        peek = ct.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
        peek.argtypes = [w.HANDLE, ct.c_void_p, w.DWORD, ct.c_void_p, ct.POINTER(w.DWORD), ct.c_void_p]
        peek.restype = w.BOOL
        require(
            peek(msvcrt.get_osfhandle(p.stdout.fileno()), None, 0, None, ct.byref(count), None),
            "The marker pipe closed.",
        )
        if count.value:
            require(count.value <= 32, "Invalid marker handshake.")
            raw = p.stdout.read(count.value)
            require(raw and raw.endswith(b"\n") and raw.strip().isdigit(), "Invalid marker identity.")
            self.handle = int(raw)
            require(
                0 < self.handle < 2**63 and self.api.owner(self.handle) == p.pid, "Unexpected marker owner."
            )

    def show(self):
        self.poll()
        require(self.handle and not self.shown and not self.retired, "Marker not ready or already shown.")
        self.shown = True
        self.process.stdin.write(b"S")

    def visible(self, rect):
        self.poll()
        h = self.handle
        x, y = rect[0] + OFFSET[0], rect[1] + OFFSET[1]
        require(
            self.shown
            and h
            and self.api.owner(h) == self.process.pid
            and self.api.style(h) & REQUIRED == REQUIRED
            and self.api.keyed(h)
            and self.api.client_rect(h) == (x, y, x + SIZE[0], y + SIZE[1]),
            "Marker ownership, position or transparency changed.",
        )
        return bool(self.api.user.IsWindowVisible(h))

    def close(self):
        if self.retired:
            return
        self.retired = True
        p = self.process
        if p is None:
            return
        try:
            p.stdin.close()
            try:
                p.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                p.terminate()
                p.wait(timeout=2)
        finally:
            p.stdout.close()

    def finish(self):
        self.close()
        require(
            self.shown and self.process.returncode == 0 and not self.api.user.IsWindow(self.handle),
            "The test marker did not close cleanly.",
        )


class CardArea:
    """Copy only this process's foreground card rectangle. The client print alone omits overlays."""

    def __init__(self, api, root, canvas):
        self.api = api
        self.canvas = canvas
        self.hwnd = api.root(root)
        self.outer = api.client_rect(self.hwnd)
        self.rect = api.client_rect(canvas.winfo_id())
        self.displays = api.displays()
        self.dpi = api.dpi(self.hwnd)
        self.child = canvas.winfo_id()
        x, y, r, b = self.rect
        primary = next(box for _, main, box in self.displays if main)
        require(
            (r - x, b - y) == (WIDTH, HEIGHT)
            and self.outer == (x, y, r, b + FOOTER)
            and primary[0] <= x < r <= primary[2]
            and primary[1] <= y < b + FOOTER <= primary[3],
            "Keep the entire card on the primary display.",
        )
        self.guard()
        self.client = OwnedClient(api, root, self.outer)
        self.copy = self.client.gdi.BitBlt
        self.copy.argtypes = [
            w.HDC,
            ct.c_int,
            ct.c_int,
            ct.c_int,
            ct.c_int,
            w.HDC,
            ct.c_int,
            ct.c_int,
            w.DWORD,
        ]
        self.copy.restype = w.BOOL

    def guard(self):
        a = self.api
        require(self.hwnd and a.user.GetForegroundWindow() == self.hwnd, "The card lost focus.")
        require(
            a.owner(self.hwnd) == os.getpid()
            and a.root(self.canvas) == self.hwnd
            and self.canvas.winfo_id() == self.child
            and a.owner(self.child) == os.getpid()
            and self.canvas.winfo_ismapped()
            and a.client_rect(self.hwnd) == self.outer
            and a.client_rect(self.child) == self.rect
            and a.dpi(self.hwnd) == self.dpi
            and a.displays() == self.displays,
            "Card ownership, position or display changed.",
        )
        x, y = self.rect[:2]
        for u, v in (
            (10, 10),
            (WIDTH - 10, 10),
            (WIDTH - 10, HEIGHT - 10),
            (10, HEIGHT - 10),
            (WIDTH // 2, HEIGHT // 2),
        ):
            require(
                a.user.WindowFromPoint(w.POINT(x + u, y + v)) == self.child,
                "An obstruction covers the card.",
            )

    def read(self):
        self.client.check()
        self.guard()
        user = self.api.user
        dc = user.GetDC(None)
        if not dc:
            raise ct.WinError(ct.get_last_error())
        try:
            ct.memset(self.client.bits, 0x77, WIDTH * HEIGHT * 4)
            # SRCCOPY | CAPTUREBLT. No whole-display bitmap or post-capture crop.
            ok = self.copy(self.client.dc, 0, 0, WIDTH, HEIGHT, dc, self.rect[0], self.rect[1], 0x40CC0020)
            require(ok and self.client.gdi.GdiFlush(), "Could not copy the fixed test area.")
            data = ct.string_at(self.client.bits, WIDTH * HEIGHT * 4)
        finally:
            user.ReleaseDC(None, dc)
            ct.memset(self.client.bits, 0, WIDTH * HEIGHT * 4)
        self.guard()
        from PIL import Image

        return Image.frombytes("RGB", (WIDTH, HEIGHT), data, "raw", "BGRX").tobytes()

    def close(self):
        ct.memset(self.client.bits, 0, WIDTH * HEIGHT * 4)
        self.client.close()


def setup():
    require(os.name == "nt", "External overlay qualification requires Windows.")
    api = _Windows()
    for name, args, result in (
        ("SetProcessDpiAwarenessContext", [ct.c_void_p], w.BOOL),
        ("GetForegroundWindow", [], w.HWND),
        ("IsWindow", [w.HWND], w.BOOL),
        ("IsWindowVisible", [w.HWND], w.BOOL),
        ("WindowFromPoint", [w.POINT], w.HWND),
        ("GetDC", [w.HWND], w.HDC),
        ("ReleaseDC", [w.HWND, w.HDC], ct.c_int),
    ):
        fn = getattr(api.user, name)
        fn.argtypes, fn.restype = args, result
    require(
        api.user.SetProcessDpiAwarenessContext(-4), "Open a fresh process for physical pixel coordinates."
    )
    return api


def admitted(area, expected, arrow, deadline, pump):
    """Wait briefly for composition. Discard every mismatched sample in memory."""
    require(len(expected) == FRAME_BYTES, "Missing card pixels.")
    while time.perf_counter() < deadline:
        pump()
        area.guard()
        if arrow is None or arrow.visible(area.rect):
            captured = area.read()
            if captured == expected:
                if arrow is not None:
                    require(arrow.visible(area.rect), "Marker disappeared during sampling.")
                require(time.perf_counter() < deadline, "Capture fell behind.")
                return captured
        time.sleep(0.003)
    raise RuntimeError("The isolated card and expected marker did not match in time.")


class CheckWindow:
    def __init__(self, root, api, *, embedded=False):
        self.root, self.api = root, api
        self.cancelled = False
        self.photo = None
        x = (root.winfo_screenwidth() - WIDTH) // 2
        y = (root.winfo_screenheight() - HEIGHT - FOOTER) // 2
        require(x >= 8 and y >= 60, "The primary screen is too small.")
        if embedded:
            # A reminder must travel with its backdrop, including on a task switch.
            host = tk.Frame(root, bg="#091427", bd=0, highlightthickness=0)
            host.place(relx=0.5, rely=0.5, anchor="center", width=WIDTH, height=HEIGHT + FOOTER)
        else:
            # The sampled client has a separately verified, fixed outer rectangle.
            host = root
            root.title("Aurora 428 · Source check · Esc to cancel")
            root.resizable(False, False)
            root.configure(bg="#091427")
            root.geometry(f"{WIDTH}x{HEIGHT+FOOTER}+{x}+{y}")
        root.bind("<Escape>", self.cancel)
        root.protocol("WM_DELETE_WINDOW", self.cancel)
        c = self.canvas = tk.Canvas(
            host, width=WIDTH, height=HEIGHT, bg="#091427", highlightthickness=0, bd=0
        )
        c.place(x=0, y=0, width=WIDTH, height=HEIGHT)
        tk.Label(
            host, text="Esc cancels  ·  Local test only", bg="#091427", fg="#b5cee9", font=("Segoe UI", -16)
        ).place(x=0, y=HEIGHT, width=WIDTH, height=FOOTER)
        if embedded:
            return
        c.create_text(
            480, 116, text="AURORA   /   SOURCE CHECK", fill="#63f3cd", font=("Segoe UI", -21, "bold")
        )
        c.create_text(
            480,
            207,
            text="Click this card to bring it forward",
            fill="#f2f7ff",
            font=("Segoe UI", -36, "bold"),
        )
        c.create_text(
            480,
            293,
            text="12 seconds  ·  Local test arrow  ·  No audio or Skydive",
            fill="#c6dbff",
            font=("Segoe UI", -23),
        )
        c.create_text(
            480,
            410,
            text="Esc cancels. The check starts once this card has focus.",
            fill="#ffdb93",
            font=("Segoe UI", -21),
        )
        root.attributes("-topmost", True)
        root.deiconify()

    def cancel(self, _event=None):
        self.cancelled = True

    def pump(self):
        self.root.update()
        require(not self.cancelled, "Cancelled by operator.")

    def start(self):
        until = time.perf_counter() + LIMIT
        ready = None
        while time.perf_counter() < until:
            self.pump()
            if self.api.user.GetForegroundWindow() == self.api.root(self.root):
                if ready is None:
                    ready = time.perf_counter()
                if time.perf_counter() - ready >= 0.65:
                    break
            else:
                ready = None
            time.sleep(0.015)
        else:
            raise RuntimeError("The card never received stable focus.")
        self.canvas.delete("all")
        self.slot = self.canvas.create_image(0, 0, anchor="nw")

    def paint(self, image):
        if self.photo is None:
            self.photo = ImageTk.PhotoImage(image, master=self.root)
            self.canvas.itemconfigure(self.slot, image=self.photo)
        else:
            self.photo.paste(image)
        self.root.update_idletasks()


def qualify(raw):
    """A foreground-only take. Validate every byte before any frame reaches the encoder."""
    api = setup()
    with ExitStack() as stack:
        for name in ("buddy", "visual", "projection"):
            lock = DisplayLease(name)
            lock.acquire()
            stack.callback(lock.close)
        stream = stack.enter_context(raw.open("xb"))
        root = tk.Tk()
        stack.callback(root.destroy)
        root.withdraw()
        window = CheckWindow(root, api)
        window.start()
        area = CardArea(api, root, window.canvas)
        stack.callback(area.close)
        child = OutsideArrow(api)
        stack.callback(child.close)
        now = 1000.0
        take = Take((0, 0), (WIDTH, HEIGHT), None, clock=lambda: now, wall=lambda: now, practice=True)
        stack.callback(take.close)
        child.prepare(area.hwnd)
        until = time.perf_counter() + 4
        while child.handle is None:
            window.pump()
            area.guard()
            child.poll()
            require(time.perf_counter() < until, "Timed out starting the marker.")
            time.sleep(0.008)
        require(not api.user.IsWindowVisible(child.handle), "Unexpected initial overlay.")
        start = time.perf_counter()
        stamps = []
        for i in range(COUNT):
            at = start + i / FPS
            while time.perf_counter() < at:
                window.pump()
                time.sleep(min(0.005, max(0, at - time.perf_counter())))
            window.pump()
            area.guard()
            require(time.perf_counter() - at < LAG, "The test fell behind.")
            now = 1000.0 + (i + 1) / FPS
            take.advance(i)
            base = card(i, take.board)
            overlay = RETIRE <= i < HIDE
            if i == RETIRE:
                child.show()
            if i == HIDE:
                child.finish()
            window.paint(base)
            expected = reference(base, overlay)
            try:
                captured = admitted(area, expected, child if overlay else None, at + LAG, window.pump)
            except (ValueError, RuntimeError) as exc:
                raise RuntimeError(f"Frame {i+1} · {exc}") from exc
            stream.write(captured)
            stamps.append(time.perf_counter() - start)
        require(
            take.duplicate
            and take.link.delivered == 8
            and not take.link.pending
            and not take.board.suggestions
            and not take.board.visible
            and child.retired,
            "Incomplete cue, overlay or duplicate check.",
        )
        return dict(
            source="owned foreground card plus separate test marker",
            area=[WIDTH, HEIGHT],
            capture="BitBlt SRCCOPY | CAPTUREBLT",
            dpi=area.dpi,
            external_test_process=True,
            card_pid=os.getpid(),
            marker_pid=child.process.pid,
            marker_created=child.created,
            frames_matched=len(stamps),
            marker_frames=HIDE - RETIRE,
            marker_exited=True,
            duplicate_suppressed=take.duplicate,
            delivered=take.link.delivered,
            elapsed_seconds=round(stamps[-1], 3),
            max_lag_ms=round(max(t - i / FPS for i, t in enumerate(stamps)) * 1000, 2),
            max_interval_ms=round(max(b - a for a, b in zip(stamps, stamps[1:])) * 1000, 2),
        )
