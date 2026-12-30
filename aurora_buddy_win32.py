"""Owned native buttons inside one Little Buddy canvas, with read-only layout and focus checks."""

from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as w
from dataclasses import dataclass
import os
import secrets

from aurora_avatar_markup_view import _Windows
from aurora_buddy_targets import Rect, TargetLost
from aurora_capture_geometry import physical_pixel_scope

BUTTON_IDS = {"preview": 1001, "review": 1002}
_PROPERTY = "Aurora.LittleBuddy.ControlGeneration"
_CREATE, _DESTROY, _SHOW, _HIDE, _LOCATION, _NAME = 0x8000, 0x8001, 0x8002, 0x8003, 0x800B, 0x800C


@dataclass(frozen=True)
class Control:
    handle: int
    birth: int
    bounds: Rect
    visible: bool
    covered: bool


@dataclass(frozen=True)
class WindowProof:
    pid: int
    window: int
    canvas: int
    client: Rect
    size: tuple[int, int]
    dpi: int
    foreground: bool
    controls: tuple[tuple[str, Control], ...]


class ButtonSurface:
    """Create and verify our own controls only. No access by title or foreign handle."""

    def __init__(self, canvas):
        if os.name != "nt":
            raise RuntimeError("Windows controls are unavailable.")
        self.canvas = canvas
        self.api = _Windows()
        self.user = u = self.api.user
        self.pid = os.getpid()
        self.parent = canvas.winfo_id()
        self.window = self.api.root(canvas)
        self.live = {}
        self.listener = None
        self.changes = 0
        self.dirty = True
        self.closed = False
        self.hook = None
        self._callback = ct.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)(
            self._changed
        )
        for name, args, out in (
            (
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
                    w.LPVOID,
                ),
                w.HWND,
            ),
            ("GetForegroundWindow", (), w.HWND),
            ("GetParent", (w.HWND,), w.HWND),
            ("IsWindowVisible", (w.HWND,), w.BOOL),
            ("IsIconic", (w.HWND,), w.BOOL),
            ("GetWindowRect", (w.HWND, ct.POINTER(w.RECT)), w.BOOL),
            ("GetDlgCtrlID", (w.HWND,), ct.c_int),
            ("GetPropW", (w.HWND, w.LPCWSTR), w.HANDLE),
            ("SetPropW", (w.HWND, w.LPCWSTR, w.HANDLE), w.BOOL),
            ("RemovePropW", (w.HWND, w.LPCWSTR), w.HANDLE),
            ("WindowFromPoint", (w.POINT,), w.HWND),
            ("DestroyWindow", (w.HWND,), w.BOOL),
            ("SetWindowPos", (w.HWND, w.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, w.UINT), w.BOOL),
            (
                "SetWinEventHook",
                (w.DWORD, w.DWORD, w.HMODULE, type(self._callback), w.DWORD, w.DWORD, w.DWORD),
                w.HANDLE,
            ),
            ("UnhookWinEvent", (w.HANDLE,), w.BOOL),
        ):
            f = getattr(u, name)
            f.argtypes, f.restype = args, out
        self._check()
        if u.GetPropW(self.parent, _PROPERTY):
            raise ValueError("A practice surface already owns this canvas.")
        self.cookie = self._tag(self.parent)
        try:
            tid = u.GetWindowThreadProcessId(self.parent, None)
            if not tid:
                raise TargetLost("Cannot verify the practice UI thread.")
            # Out-of-context WinEvents from this process and this thread only.
            self.hook = u.SetWinEventHook(_CREATE, _NAME, None, self._callback, self.pid, tid, 0)
            if not self.hook:
                raise ct.WinError(ct.get_last_error())
            for key in BUTTON_IDS:
                self._create(key)
        except BaseException:
            self.close()
            raise

    def _changed(self, hook, event, hwnd, obj, child, thread, when):
        # Event delivery can be delayed or coalesced. Never trust event payloads as geometry.
        if self.closed or event not in (_CREATE, _DESTROY, _SHOW, _HIDE, _LOCATION, _NAME):
            return
        if hwnd in (self.window, self.parent) or any(hwnd == h for h, _ in self.live.values()):
            self.dirty = True
            self.changes += 1

    def _tag(self, handle):
        cookie = secrets.randbelow(2**30 - 1) + 1
        if not self.user.SetPropW(handle, _PROPERTY, cookie):
            raise ct.WinError(ct.get_last_error())
        return cookie

    def _check(self):
        if (
            self.closed
            or self.canvas.winfo_id() != self.parent
            or not self.window
            or self.api.root(self.canvas) != self.window
            or self.api.owner(self.window) != self.pid
            or self.api.owner(self.parent) != self.pid
            or hasattr(self, "cookie")
            and self.user.GetPropW(self.parent, _PROPERTY) != self.cookie
        ):
            raise TargetLost("The owned practice window changed.")

    def _owns_child(self, handle, cookie):
        return (
            self.user.GetParent(handle) == self.parent
            and self.api.owner(handle) == self.pid
            and self.user.GetPropW(handle, _PROPERTY) == cookie
        )

    def _child(self, key):
        self._check()
        handle, cookie = self.live[key]
        if not self._owns_child(handle, cookie) or self.user.GetDlgCtrlID(handle) != BUTTON_IDS.get(
            key, 1003
        ):
            raise TargetLost("The owned Windows control changed.")
        return handle

    def _create(self, key):
        self._check()
        if key not in (*BUTTON_IDS, "cover") or key in self.live:
            raise ValueError("Control already exists.")
        kind = "STATIC" if key == "cover" else "BUTTON"
        style = 0x50000000 | (0x4 if key == "cover" else 0)  # WS_CHILD | WS_VISIBLE, optional SS_BLACKRECT
        h = self.user.CreateWindowExW(
            0,
            kind,
            key.title(),
            style,
            300 if key == "preview" else 676,
            238,
            190,
            80,
            self.parent,
            BUTTON_IDS.get(key, 1003),
            None,
            None,
        )
        if not h:
            raise ct.WinError(ct.get_last_error())
        try:
            self.live[key] = (h, self._tag(h))
        except BaseException:
            self.user.DestroyWindow(h)
            raise

    def _remove(self, key):
        h = self._child(key)
        self.user.RemovePropW(h, _PROPERTY)
        if not self.user.DestroyWindow(h):
            self.user.SetPropW(h, _PROPERTY, self.live[key][1])
            raise ct.WinError(ct.get_last_error())
        self.live.pop(key)

    def position(self, key, x, y):
        """Move a fixture child in canvas units. Never move a top-level window."""
        handle = self._child(key)
        if not self.user.SetWindowPos(handle, None, x, y, 0, 0, 0x15):  # NOACTIVATE | NOZORDER | NOSIZE
            raise ct.WinError(ct.get_last_error())

    def replace(self, key):
        old = self._child(key)
        ox, oy, _, _ = self.api.client_rect(self.parent)
        x, y, _, _ = self.api.client_rect(old)
        self._remove(key)
        self._create(key)
        self.position(key, x - ox, y - oy)

    def cover(self, key):
        self.uncover()
        ox, oy, _, _ = self.api.client_rect(self.parent)
        x, y, _, _ = self.api.client_rect(self._child(key))
        self._create("cover")
        if not self.user.SetWindowPos(self._child("cover"), None, x - ox, y - oy, 0, 0, 0x11):
            raise ct.WinError(ct.get_last_error())

    def uncover(self):
        if "cover" in self.live:
            self._remove("cover")

    def active(self):
        self._check()
        return bool(
            self.user.GetForegroundWindow() == self.window
            and self.user.IsWindowVisible(self.parent)
            and not self.user.IsIconic(self.window)
        )

    def _clear(self, handle, rect):
        # A static or click-through mask can be skipped by WindowFromPoint.
        # Verify our own cover independently using its physical bounds.
        if "cover" in self.live:
            v = w.RECT()
            if not self.user.GetWindowRect(self._child("cover"), ct.byref(v)):
                return False
            if v.left < rect.right and v.right > rect.left and v.top < rect.bottom and v.bottom > rect.top:
                return False
        for x, y in ((0.5, 0.5), (0.12, 0.2), (0.12, 0.8), (0.88, 0.2), (0.88, 0.8)):
            px, py = rect.at(x, y)
            if self.user.WindowFromPoint(w.POINT(round(px), round(py))) != handle:
                return False
        return True

    def proof(self):
        """Measure client and child edges in one DPI scope and restore the caller's thread."""
        active = self.active()
        size = (self.canvas.winfo_width(), self.canvas.winfo_height())
        dpi = self.api.dpi(self.window)
        if not dpi or min(size) < 2:
            raise TargetLost("Missing window scale or canvas size.")
        controls = []
        with physical_pixel_scope():
            client = Rect(*self.api.client_rect(self.parent))
            for key in BUTTON_IDS:
                h = self._child(key)
                v = w.RECT()
                if not self.user.GetWindowRect(h, ct.byref(v)):
                    raise TargetLost("Missing Windows button bounds.")
                rect = Rect(v.left, v.top, v.right, v.bottom)
                visible = bool(self.user.IsWindowVisible(h))
                controls.append(
                    (
                        key,
                        Control(
                            h,
                            self.live[key][1],
                            rect,
                            visible,
                            not active or not visible or not self._clear(h, rect),
                        ),
                    )
                )
        return WindowProof(
            self.pid, self.window, self.parent, client, size, dpi, active and self.active(), tuple(controls)
        )

    def close(self):
        if self.closed:
            return
        if self.listener is not None:
            self.listener.close()
        self.closed = True
        failed = False
        if self.hook:
            failed = not self.user.UnhookWinEvent(self.hook)
            if not failed:
                self.hook = None
        for h, cookie in tuple(self.live.values()):
            if self._owns_child(h, cookie):
                self.user.RemovePropW(h, _PROPERTY)
                if not self.user.DestroyWindow(h):
                    failed = True
        self.live.clear()
        if self.user.GetPropW(self.parent, _PROPERTY) == self.cookie:
            self.user.RemovePropW(self.parent, _PROPERTY)
        if failed:
            raise RuntimeError("Could not close all owned accessibility resources.")
