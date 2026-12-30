"""One fixed no-activation marker. The stand-in process owns no capture or input route."""

from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as w
import json
import os
import sys
import time

from PIL import Image, ImageDraw

# Relative to the single 960 x 540 test client. No supplied image or target coordinates.
OFFSET = 532, 246
SIZE = 126, 64
FOOTER = 32
KEY = (1, 2, 3)
RED = (255, 59, 48)


def marker():
    image = Image.new("RGB", SIZE, KEY)
    pen = ImageDraw.Draw(image)
    pen.line([(12, 32), (113, 32)], fill=RED, width=7)
    pen.ellipse((9, 29, 15, 35), fill=RED)
    pen.polygon([(87, 13), (119, 32), (87, 51), (95, 32)], fill=RED)
    return image


def _read(data):
    if len(data) >= 180 or not data.endswith(b"\n"):
        raise ValueError("Missing owner handshake")
    parent, hwnd = json.loads(data)
    if type(parent) is not int or parent != os.getppid() or type(hwnd) is not int or not 0 < hwnd < 2**63:
        raise ValueError("Unexpected parent")
    return parent, hwnd


def run():
    """The parent owns this child's private pipe and controls one show and one hide."""
    import msvcrt
    from PIL import ImageWin

    peek = ct.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
    peek.argtypes = [w.HANDLE, ct.c_void_p, w.DWORD, ct.c_void_p, ct.POINTER(w.DWORD), ct.c_void_p]
    peek.restype = w.BOOL
    pipe = msvcrt.get_osfhandle(sys.stdin.fileno())

    def pending():
        count = w.DWORD()
        if not peek(pipe, None, 0, None, ct.byref(count), None):
            return -1
        return count.value

    handshake_deadline = time.monotonic() + 3
    while pending() == 0 and time.monotonic() < handshake_deadline:
        time.sleep(0.01)
    count = pending()
    if not 0 < count < 180:
        return 2
    parent, card = _read(sys.stdin.buffer.read(count))
    u = ct.WinDLL("user32", use_last_error=True)
    for name, args, result in (
        ("SetProcessDpiAwarenessContext", [ct.c_void_p], w.BOOL),
        (
            "CreateWindowExW",
            [
                w.DWORD,
                w.LPCWSTR,
                w.LPCWSTR,
                w.DWORD,
                ct.c_int,
                ct.c_int,
                ct.c_int,
                ct.c_int,
                w.HWND,
                w.HMENU,
                w.HINSTANCE,
                ct.c_void_p,
            ],
            w.HWND,
        ),
        ("GetWindowThreadProcessId", [w.HWND, ct.POINTER(w.DWORD)], w.DWORD),
        ("GetClientRect", [w.HWND, ct.POINTER(w.RECT)], w.BOOL),
        ("ClientToScreen", [w.HWND, ct.POINTER(w.POINT)], w.BOOL),
        ("SetLayeredWindowAttributes", [w.HWND, w.DWORD, w.BYTE, w.DWORD], w.BOOL),
        ("GetForegroundWindow", [], w.HWND),
        ("ShowWindow", [w.HWND, ct.c_int], w.BOOL),
        ("GetDC", [w.HWND], w.HDC),
        ("ReleaseDC", [w.HWND, w.HDC], ct.c_int),
        ("UpdateWindow", [w.HWND], w.BOOL),
        ("DestroyWindow", [w.HWND], w.BOOL),
        ("PeekMessageW", [ct.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT], w.BOOL),
        ("DispatchMessageW", [ct.POINTER(w.MSG)], ct.c_ssize_t),
    ):
        f = getattr(u, name)
        f.argtypes, f.restype = args, result
    if not u.SetProcessDpiAwarenessContext(-4):
        raise OSError("Physical pixel coordinates unavailable.")

    def position():
        pid = w.DWORD()
        p, r = w.POINT(), w.RECT()
        if not (
            u.GetWindowThreadProcessId(card, ct.byref(pid))
            and pid.value == parent
            and u.GetClientRect(card, ct.byref(r))
            and (r.right, r.bottom) == (960, 540 + FOOTER)
            and u.ClientToScreen(card, ct.byref(p))
            and u.GetForegroundWindow() == card
        ):
            raise ValueError("Original foreground card unavailable.")
        return p.x + OFFSET[0], p.y + OFFSET[1]

    xy = position()
    # WS_EX_LAYERED | TRANSPARENT | NOACTIVATE | TOOLWINDOW | TOPMOST.
    window = u.CreateWindowExW(
        0x080800A8, "STATIC", "Aurora marker", 0x80000000, *xy, *SIZE, None, None, None, None
    )
    if not window:
        raise ct.WinError(ct.get_last_error())
    try:
        if not u.SetLayeredWindowAttributes(window, 0x030201, 255, 1):
            raise ct.WinError(ct.get_last_error())
        dib = ImageWin.Dib(marker())
        print(window, flush=True)
        deadline = time.monotonic() + 11
        while pending() == 0 and time.monotonic() < deadline:
            time.sleep(0.008)
        if pending() != 1 or sys.stdin.buffer.read(1) != b"S" or position() != xy:
            return 2
        u.ShowWindow(window, 4)
        u.UpdateWindow(window)
        msg = w.MSG()
        deadline = time.monotonic() + 5
        while pending() == 0 and time.monotonic() < deadline and position() == xy:
            while u.PeekMessageW(ct.byref(msg), window, 0, 0, 1):
                u.DispatchMessageW(ct.byref(msg))
            dc = u.GetDC(window)
            if not dc:
                raise ct.WinError(ct.get_last_error())
            try:
                dib.draw(ImageWin.HDC(dc), (0, 0, *SIZE))
            finally:
                u.ReleaseDC(window, dc)
            time.sleep(0.018)
        return 0 if pending() < 0 else 2
    finally:
        u.DestroyWindow(window)


if __name__ == "__main__":
    try:
        sys.exit(run())
    except (ValueError, OSError, TypeError):
        sys.exit(2)
