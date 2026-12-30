"""Read-only geometry for one client explicitly chosen by a local drag. No title or pixel reads."""

from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import os

from aurora_buddy_window import Client, Rect, TargetLost

# A failed unhook must never leave Windows with a freed callback.
_RETAINED = {}


class PickedClient:
    """UI-thread owner. WinEvent hints invalidate a pick even between two render ticks."""

    def __init__(self, layer, x, y, *, child=False):
        if os.name != "nt":
            raise OSError("Window binding requires Windows.")
        layer.verify()
        self.api, self.controller = layer.api, layer.controller
        self.child = child
        self.leaf = None
        self.invalid = False
        self.hooks = []
        u = self.user = ct.WinDLL("user32", use_last_error=True)
        event = ct.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
        for name, inputs, output in (
            ("WindowFromPoint", (wt.POINT,), wt.HWND),
            ("GetAncestor", (wt.HWND, wt.UINT), wt.HWND),
            ("GetWindowRect", (wt.HWND, ct.POINTER(wt.RECT)), wt.BOOL),
            ("GetWindowThreadProcessId", (wt.HWND, ct.POINTER(wt.DWORD)), wt.DWORD),
            ("GetForegroundWindow", (), wt.HWND),
            ("GetShellWindow", (), wt.HWND),
            ("GetDesktopWindow", (), wt.HWND),
            ("IsWindowVisible", (wt.HWND,), wt.BOOL),
            ("IsIconic", (wt.HWND,), wt.BOOL),
            ("SetWinEventHook", (wt.DWORD, wt.DWORD, wt.HMODULE, event, wt.DWORD, wt.DWORD, wt.DWORD), wt.HANDLE),
            ("UnhookWinEvent", (wt.HANDLE,), wt.BOOL),
        ):
            f = getattr(u, name)
            f.argtypes, f.restype = inputs, output
        self.handle = self._at(x, y)
        self.top = u.GetAncestor(self.handle, 2) if self.handle else None
        if self.top in (None, 0, layer.window, layer.controller, u.GetShellWindow(), u.GetDesktopWindow()):
            raise TargetLost("Drag onto content in a different application window.")
        self.pid, self.thread = self._owner()
        self.parent = u.GetAncestor(self.handle, 1)
        if child and (self.handle == self.top or not self.parent
                      or self._owner(self.top) != (self.pid, self.thread)):
            raise TargetLost("No distinct native control here. Drag without Shift for the window.")
        self.callback = event(self._event)
        try:
            # Out-of-context callbacks run on this UI thread. The foreground
            # hook tests identity only. Object events are confined to the chosen thread.
            for lo, hi, pid, thread in ((3, 3, 0, 0), (0x8001, 0x8003, self.pid, self.thread)):
                hook = u.SetWinEventHook(lo, hi, None, self.callback, pid, thread, 0)
                if not hook:
                    raise OSError("Could not verify window lifetime.")
                self.hooks.append(hook)
            sample = self.read()
            sample.bounds.fraction(x, y)
            if not self.exposed(x, y) or not sample.foreground:
                raise TargetLost("Choose the visible client area while Cinder is in front.")
        except BaseException:
            self.close()
            raise

    def _at(self, x, y):
        hwnd = self.user.WindowFromPoint(wt.POINT(round(x), round(y)))
        if not hwnd or self.child:
            return hwnd
        return self.user.GetAncestor(hwnd, 2)

    def _owner(self, handle=None):
        pid = wt.DWORD()
        tid = self.user.GetWindowThreadProcessId(handle or self.handle, ct.byref(pid))
        if not pid.value or not tid:
            raise TargetLost("Window owner changed.")
        return pid.value, tid

    def watch_object(self, x, y):
        """Keep the original hit surface as well as the top-level WinEvent fence."""
        leaf = self.user.WindowFromPoint(wt.POINT(x, y))
        if (self.child or self.leaf or not leaf or self.user.GetAncestor(leaf, 2) != self.top
                or self._owner(leaf) != (self.pid, self.thread)):
            raise TargetLost("Choose an object owned by the visible client.")
        self.leaf = leaf
        self.leaf_parent = self.user.GetAncestor(leaf, 1)

    def frame(self, *, leaf=False):
        """Outer edges in physical pixels for comparison with accessibility bounds."""
        handle = self.leaf if leaf else self.top
        box = wt.RECT()
        if not handle or not self.user.GetWindowRect(handle, ct.byref(box)):
            raise TargetLost("Window frame unavailable.")
        return Rect(box.left, box.top, box.right, box.bottom)

    def _event(self, hook, code, hwnd, obj, child, thread, timestamp):
        if code == 3:
            if hwnd not in (self.controller, self.top):
                self.invalid = True
        elif hwnd and hwnd in (self.handle, self.top, self.leaf) and not obj and not child and code in (0x8001, 0x8003):
            self.invalid = True

    def read(self):
        if (self.invalid or not self.hooks or self._owner() != (self.pid, self.thread)
                or not self.user.IsWindowVisible(self.handle) or self.user.IsIconic(self.top)
                or self.user.GetAncestor(self.handle, 2) != self.top
                or self.user.GetAncestor(self.handle, 1) != self.parent):
            raise TargetLost("The original window is no longer available.")
        rect = self.bounds = Rect(*self.api.client_rect(self.handle))
        if self.leaf and (self._owner(self.leaf) != (self.pid, self.thread)
                          or self.user.GetAncestor(self.leaf, 2) != self.top
                          or self.user.GetAncestor(self.leaf, 1) != self.leaf_parent
                          or not self.user.IsWindowVisible(self.leaf)):
            raise TargetLost("Object host changed.")
        if self.child:
            if self._owner(self.top) != (self.pid, self.thread):
                raise TargetLost("The control's owner changed.")
            outer = Rect(*self.api.client_rect(self.top))
            outer.fraction(rect.left, rect.top)
            outer.fraction(rect.right, rect.bottom)
        dpi = self.api.dpi(self.handle)
        return Client(rect, "picked", dpi, self.user.GetForegroundWindow() in (self.top, self.controller),
                      scope="control" if self.child else "window")

    def exposed(self, x, y):
        a, b, c, d = self.bounds.xyxy
        x, y = min(c-1, max(a, x)), min(d-1, max(b, y))
        if self.leaf:
            return not self.invalid and self.user.WindowFromPoint(wt.POINT(round(x), round(y))) == self.leaf
        return not self.invalid and self._at(x, y) == self.handle

    def close(self):
        self.invalid = True
        while self.hooks:
            hook = self.hooks.pop()
            if not self.user.UnhookWinEvent(hook):
                _RETAINED[hook] = self.callback
        self.callback = None
