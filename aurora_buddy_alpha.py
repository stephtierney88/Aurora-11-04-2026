"""Per-pixel primary Windows layer. Only uploads Aurora's own RGBA bitmap."""

from __future__ import annotations

import ctypes as ct
import os
import struct

from aurora_avatar_markup_view import REQUIRED, _Windows, _primary_rect


class AlphaLayer:
    """One transparent, non-activating owned popup. No desktop DC or screen reads."""

    def __init__(self, owner):
        if os.name != "nt":
            raise OSError("Live projection needs Windows. Use --headless for PNGs.")
        from ctypes import wintypes as w

        self.owner = owner
        self.api = api = _Windows()
        self.controller = api.root(owner)
        if not owner.winfo_ismapped() or api.owner(self.controller) != os.getpid():
            raise OSError("Show the owned controls before opening a layer.")
        self.displays = api.displays()
        self.rect = _primary_rect(owner, self.displays)
        self.dpi = api.dpi(self.controller)
        self.size = width, height = self.rect[2:]
        if width * height > 18000000:
            raise OSError("The primary display exceeds this layer's bitmap limit.")
        self.window = self.dc = self.bitmap = self.prior = self.bounds = None
        self.user = u = api.user
        self.gdi = g = ct.WinDLL("gdi32", use_last_error=True)
        self.bits = ct.c_void_p()
        ptr = ct.c_void_p
        for dll, name, args, result in [
            (u, "GetForegroundWindow", [], w.HWND),
            (
                u,
                "CreateWindowExW",
                (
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
                    ptr,
                ),
                w.HWND,
            ),
            (
                u,
                "UpdateLayeredWindow",
                (w.HWND, w.HDC, ptr, ptr, w.HDC, ptr, w.DWORD, ptr, w.DWORD),
                w.BOOL,
            ),
            (u, "GetWindow", (w.HWND, w.UINT), w.HWND),
            (u, "ShowWindow", (w.HWND, ct.c_int), w.BOOL),
            (u, "DestroyWindow", (w.HWND,), w.BOOL),
            (u, "IsWindowVisible", (w.HWND,), w.BOOL),
            (g, "CreateCompatibleDC", (w.HDC,), w.HDC),
            (g, "CreateDIBSection", (w.HDC, ptr, w.UINT, ptr, w.HANDLE, w.DWORD), w.HBITMAP),
            (g, "SelectObject", (w.HDC, w.HGDIOBJ), w.HGDIOBJ),
            (g, "DeleteObject", (w.HGDIOBJ,), w.BOOL),
            (g, "DeleteDC", (w.HDC,), w.BOOL),
            (g, "GdiFlush", (), w.BOOL),
            (g, "SetStretchBltMode", (w.HDC, ct.c_int), ct.c_int),
            (g, "StretchDIBits", (w.HDC, *([ct.c_int] * 8), ptr, ptr, w.UINT, w.DWORD), ct.c_int),
        ]:
            fn = getattr(dll, name)
            fn.argtypes, fn.restype = args, result
        try:
            # WS_POPUP and WS_EX_TOPMOST. Never add styles to another app's window.
            self.window = u.CreateWindowExW(
                REQUIRED | 8,
                "STATIC",
                "Cinder | transparent ink",
                0x80000000,
                0,
                0,
                1,
                1,
                self.controller,
                None,
                None,
                None,
            )
            if not self.window:
                raise ct.WinError(ct.get_last_error())
            self.verify()
            self.dc = g.CreateCompatibleDC(None)
            if not self.dc:
                raise ct.WinError(ct.get_last_error())
            header = struct.pack(
                "<IiiHHIIiiII", 40, width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0
            )
            self.bitmap = g.CreateDIBSection(self.dc, header, 0, ct.byref(self.bits), None, 0)
            if not self.bitmap or not self.bits.value:
                raise ct.WinError(ct.get_last_error())
            self.prior = g.SelectObject(self.dc, self.bitmap)
            if not self.prior or self.prior == ct.c_void_p(-1).value:
                self.prior = None
                raise ct.WinError(ct.get_last_error())
        except BaseException:
            self.close()
            raise

    def _owned(self):
        return (
            self.window
            and self.api.owner(self.window) == os.getpid()
            and self.user.GetWindow(self.window, 4) == self.controller
        )

    def verify(self):
        api = self.api
        if (
            not self.owner.winfo_ismapped()
            or api.root(self.owner) != self.controller
            or api.owner(self.controller) != os.getpid()
            or not self._owned()
            or api.style(self.window) & REQUIRED != REQUIRED
        ):
            raise OSError("Lost the owner or click-through window.")
        if (
            api.displays() != self.displays
            or _primary_rect(self.owner, self.displays) != self.rect
            or api.dpi(self.controller) != self.dpi
        ):
            raise OSError("Display geometry changed. Reopen the layer.")
        if self.bounds and (
            not self.user.IsWindowVisible(self.window)
            or api.client_rect(self.window) != self.bounds
        ):
            raise OSError("Layer hidden, moved or resized.")

    def present(self, image, *, scale=1):
        """Copy only the active bounding box into the reusable premultiplied BGRA DIB."""
        from ctypes import wintypes as w

        self.verify()
        if (
            image.mode != "RGBA"
            or scale not in (1, 2)
            or (image.width * scale, image.height * scale) != self.size
        ):
            raise ValueError("Frame does not match the display.")
        crop = image.getbbox() or (0, 0, 1, 1)
        bounds = tuple(i * scale for i in crop)
        a, b, c, d = bounds
        width, height = c - a, d - b
        if not self.gdi.GdiFlush():
            raise ct.WinError(ct.get_last_error())
        region = image.crop(crop)
        if scale == 1 and width * 5 >= self.size[0] * 4:
            pixels = region.tobytes("raw", "BGRa", 4 * self.size[0])
            if len(pixels) != 4 * self.size[0] * height:
                raise ValueError("Invalid pixel stride.")
            ct.memmove(self.bits, pixels, len(pixels))
        else:
            # Pack narrow crops without paying the full monitor stride on every row.
            # The same copy handles 2x expansion after premultiplication.
            pixels = region.tobytes("raw", "BGRa")
            src = struct.pack(
                "<IiiHHIIiiII", 40, region.width, -region.height, 1, 32, 0, len(pixels), 0, 0, 0, 0
            )
            if not self.gdi.SetStretchBltMode(self.dc, 3):
                raise ct.WinError(ct.get_last_error())
            copied = self.gdi.StretchDIBits(
                self.dc,
                0,
                0,
                width,
                height,
                0,
                0,
                region.width,
                region.height,
                pixels,
                src,
                0,
                0x00CC0020,
            )
            if abs(copied) != region.height or not self.gdi.GdiFlush():
                raise OSError("Could not transfer the local display bitmap.")
        top = w.POINT(a, b)
        size = w.SIZE(width, height)
        zero = w.POINT(0, 0)
        blend = (ct.c_ubyte * 4)(0, 0, 255, 1)
        if not self.user.UpdateLayeredWindow(
            self.window,
            None,
            ct.byref(top),
            ct.byref(size),
            self.dc,
            ct.byref(zero),
            0,
            ct.byref(blend),
            2,
        ):
            raise ct.WinError(ct.get_last_error())
        if not self.bounds:
            self.user.ShowWindow(self.window, 4)  # SW_SHOWNOACTIVATE
        self.bounds = bounds
        self.verify()

    def close(self):
        if self._owned():
            self.user.ShowWindow(self.window, 0)
            self.user.DestroyWindow(self.window)
        self.window = None
        if self.dc and self.prior:
            self.gdi.SelectObject(self.dc, self.prior)
        if self.bitmap:
            self.gdi.DeleteObject(self.bitmap)
        if self.dc:
            self.gdi.DeleteDC(self.dc)
        self.bitmap = self.prior = self.dc = self.bounds = None
