"""Opt-in waypoint input. Never change the click-through style of the main layer."""

from __future__ import annotations

import math
import re
import secrets
import tkinter as tk

from aurora_buddy_live_ink import percent


def origin_pixels(panel):
    bar = panel.bar
    pose = bar.ink.board.character_frame(panel.size())[0] if bar.layer else bar.ink.board.avatar_at
    return tuple(k * n / 1000 for k, n in zip(pose, panel.size()))


def relative(panel, x, y, *, clamp=False):
    w, h = panel.size()
    a, b, c, d = panel.bar.ink.region
    xy = ((x * 1000 / w - a) * 1000 / (c - a), (y * 1000 / h - b) * 1000 / (d - b))
    if not clamp and not all(-1e-6 <= v <= 1000 + 1e-6 for v in xy):
        return None
    return tuple(max(0, min(1000, round(v))) for v in xy)


def control_xy(panel, draft, handle):
    """Return a region-relative handle. Unplaced handles divide the chord in thirds."""
    slot = 2 * draft.index + int(handle == "b")
    for i, x, y in draft.handles:
        if i == slot:
            return x, y
    if not draft.index and panel.flow.kind:
        try:
            origin = percent(panel.flow.source_x.get()),percent(panel.flow.source_y.get())
        except ValueError:
            origin = (0,0)
    else:
        origin = relative(panel,*origin_pixels(panel),clamp=True)
    start = (
        draft.points[draft.index - 1] if draft.index else origin
    )
    u = 1 if handle == "a" else 2
    return tuple(round((a * (3 - u) + b * u) / 3) for a, b in zip(start, draft.points[draft.index]))


def targets(preview):
    """The only projected hit candidates. No path, avatar, or background listener."""
    if not preview:
        return {}
    plan = preview.plan
    out = {("p", i): p for i, p in enumerate(plan.stops[1:])}
    k = preview.selected
    if k >= 0 and plan.controls:
        out["a", k], out["b", k] = plan.controls[2 * k : 2 * k + 2]
    return out


def in_bar(panel, x, y, radius):
    if not panel.keep:
        return False
    a, b, c, d = panel.keep
    return a - radius <= x <= c + radius and b - radius - round(38 * panel.bar.factor) <= y <= d + radius


def clip_grip(window, radius, diamond):
    """Use a solid Win32 region for both paint and hit-testing. The OS owns it on success."""
    import ctypes as ct
    from ctypes import wintypes as wt

    user = ct.WinDLL("user32", use_last_error=True)
    gdi = ct.WinDLL("gdi32", use_last_error=True)
    for dll, name, args, result in (
        (user, "GetAncestor", (wt.HWND, wt.UINT), wt.HWND),
        (user, "SetWindowRgn", (wt.HWND, wt.HANDLE, wt.BOOL), ct.c_int),
        (gdi, "CreateEllipticRgn", (ct.c_int,) * 4, wt.HANDLE),
        (gdi, "CreatePolygonRgn", (ct.POINTER(wt.POINT), ct.c_int, ct.c_int), wt.HANDLE),
        (gdi, "DeleteObject", (wt.HANDLE,), wt.BOOL),
    ):
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
    hwnd = user.GetAncestor(window.winfo_id(), 2)
    if not hwnd:
        raise ct.WinError(ct.get_last_error())
    r = radius
    if diamond:
        vertices = (wt.POINT * 4)((r, 0), (2 * r, r), (r, 2 * r), (0, r))
        region = gdi.CreatePolygonRgn(vertices, 4, 1)
    else:
        region = gdi.CreateEllipticRgn(0, 0, r * 2 + 1, r * 2 + 1)
    if not region:
        raise ct.WinError(ct.get_last_error())
    if not user.SetWindowRgn(hwnd, region, True):
        error = ct.get_last_error()
        gdi.DeleteObject(region)
        raise ct.WinError(error)
    return hwnd


class Grip:
    """One short-lived, visible Tk button with a transparent perimeter."""

    def __init__(self, owner, key, size):
        panel = owner.panel
        self.owner, self.key, self.size = owner, key, size
        self.color = self.center = None
        self.win = win = tk.Toplevel(panel.bar.root)
        try:
            win.withdraw()
            win.title(f"Cinder route handle {key[0].upper()}{key[1]+1}")
            win.overrideredirect(True)
            win.transient(panel.bar.root)
            win.attributes("-topmost", True)
            blank = "#05182a"
            win.configure(bg=blank)
            self.pad = pad = tk.Canvas(
                win,
                width=2 * size + 1,
                height=2 * size + 1,
                highlightthickness=0,
                bd=0,
                bg=blank,
                cursor="fleur",
            )
            pad.pack()
            pad.bind("<ButtonPress-1>", lambda e: owner.begin(self, e.x_root, e.y_root))
            pad.bind("<B1-Motion>", lambda e: owner.drag_to(self, e.x_root, e.y_root))
            pad.bind("<ButtonRelease-1>", lambda e: owner.end(self, e.x_root, e.y_root))
            pad.bind("<ButtonPress-3>", lambda _: owner.off())
            win.bind("<Escape>", lambda _: owner.off())
            win.protocol("WM_DELETE_WINDOW", owner.off)
        except BaseException:
            win.destroy()
            raise

    def place(self, center, selected):
        win, pad, r = self.win, self.pad, self.size
        kind, index = self.key
        col = "#ffce78" if selected else "#79ffe1" if kind == "p" else "#acd3ff"
        if col != self.color:
            pad.delete("all")
            style = dict(fill=col, outline="#05182a", width=max(2, r // 8))
            if kind == "p":
                pad.create_oval(1, 1, r * 2 - 1, r * 2 - 1, **style)
            else:
                pad.create_polygon(r, 1, r * 2 - 1, r, r, 2 * r - 1, 1, r, **style)
            pad.create_text(
                r,
                r,
                text=str(index + 1) if kind == "p" else kind.upper(),
                fill="#05182a",
                font=("Segoe UI", -max(10, round(r * 0.94)), "bold"),
            )
            self.color = col
        if center != self.center:
            x, y = center
            win.geometry(f"{r*2+1}x{r*2+1}+{x-r}+{y-r}")
            if self.center is None:
                # Tk creates the Win32 wrapper at first map. Clip that outer
                # window before returning to the event loop.
                win.deiconify()
                win.lift()
                win.update_idletasks()
                self.hwnd = clip_grip(win, r, kind != "p")
            self.center = center


class Handles:
    """Separate user opt-ins for OS handles and a non-native tagged cursor."""

    def __init__(self, panel):
        self.panel = panel
        self.mode = "off"
        self.buttons = {}
        self.press = self.binding = self.token = self.ticket = None
        self.deadline = 0.0
        self.native = tk.BooleanVar(panel.bar.root, False)
        self.virtual = tk.BooleanVar(panel.bar.root, False)

    def disable(self):
        self.mode = "off"
        self.native.set(False)
        self.virtual.set(False)
        self.binding = self.token = self.ticket = None
        if self.press:
            self.panel.knob = "p"
            self.panel.draft = self.press[1]
            self.panel.drag = self.press = None
        self.drop()

    def drop(self, keep=()):
        for key in list(self.buttons):
            if key not in keep:
                self.buttons.pop(key).win.destroy()

    def off(self):
        self.disable()
        self.panel.last = None
        self.panel.fill()

    def toggle(self, mode):
        panel, bar = self.panel, self.panel.bar
        enabled = (self.native if mode == "native" else self.virtual).get()
        self.disable()
        if (
            enabled
            and mode in ("native", "virtual")
            and self.available()
            and not panel.drag
            and not panel.held
            and panel.preview
        ):
            self.mode = mode
            self.native.set(mode == "native")
            self.virtual.set(mode == "virtual")
            self.binding = panel.surface(), len(bar.ink.used)
            self.deadline = bar.ink.clock() + 60
            panel.map.focus_set()
        panel.last = None
        panel.refresh()

    def available(self):
        panel, bar = self.panel, self.panel.bar
        return (
            not bar.done
            and not bar.compact
            and bar.layer is not None
            and panel.visible()
            and not panel.motion.opened
            and panel.projection.get()
            and panel.owner == panel.surface()
            and bar.ink.board.visible
            and bar.ink.board.listening
            and not bar.ink.board.dragging
            and not bar.ink.active_route
            and not bar.ink.scenes.current
            and not bar.pending_object
            and not bar.ink.window.tag
        )

    def focused(self):
        try:
            layer = self.panel.bar.layer
            foreground = layer.user.GetForegroundWindow()
            return bool(
                foreground
                and (
                    foreground == layer.controller
                    or any(foreground == getattr(item, "hwnd", None) for item in self.buttons.values())
                )
            )
        except (tk.TclError, KeyError, AttributeError):
            return False

    def valid(self):
        p = self.panel
        return (
            self.mode != "off"
            and self.available()
            and p.bar.ink.clock() < self.deadline
            and self.binding == (p.surface(), len(p.bar.ink.used))
            and (self.mode != "native" or self.focused())
        )

    def tick(self):
        p = self.panel
        if self.mode != "off" and not self.valid():
            self.off()
        left = max(0, math.ceil(self.deadline - p.bar.ink.clock()))
        label = "Click-through"
        if self.mode == "native":
            count = len(self.buttons)
            label = (
                f"Drag solid handles ({count})   ·   {left}s"
                if count
                else f"Move the bar to reveal handles   ·   {left}s"
            )
        elif self.mode == "virtual":
            label = f"Virtual   ·   Click-through   ·   {left}s"
        if p.mode_label.cget("text") != label:
            p.mode_label.configure(text=label)

    def draw(self, preview):
        p = self.panel
        if self.mode != "native":
            self.drop()
            return
        # No new native windows while pressed. The old widget owns the
        # button release even when a provisional position is invalid.
        if self.press:
            return
        if not preview:
            self.drop()
            return
        size = max(12, round(15 * min(p.size()[0] / 1280, p.size()[1] / 720)))
        kept = []
        try:
            for key, (x, y) in targets(preview).items():
                if (
                    x < size
                    or y < size
                    or x + size >= p.size()[0]
                    or y + size >= p.size()[1]
                    or in_bar(p, x, y, size + 5)
                    or relative(p, x, y) is None
                ):
                    continue
                handle = self.buttons.get(key)
                if not handle:
                    self.buttons[key] = handle = Grip(self, key, size)
                handle.place((round(x), round(y)), key == (p.knob, p.draft.index))
                kept.append(key)
            self.drop(kept)
        except (tk.TclError, OSError):
            self.disable()
            p.bar.feedback("Desktop handles unavailable. Use the small map.", True)

    def begin(self, grip, x, y):
        p = self.panel
        if (
            self.mode != "native"
            or self.press
            or p.drag
            or not self.valid()
            or self.buttons.get(grip.key) is not grip
            or p.bar.expired()
        ):
            return
        try:
            p.bar.layer.verify()
        except (OSError, tk.TclError, ValueError):
            self.off()
            return
        kind, index = grip.key
        if grip.key not in targets(p.preview):
            return
        self.press = grip, p.draft, (x, y), (grip.center[0] - x, grip.center[1] - y)
        p.knob = kind
        p.draft = p.draft.select(index)
        p.drag = p.draft, p.surface(), len(p.bar.ink.used), (x, y)
        p.fill()

    def candidate(self, grip, x, y):
        p = self.panel
        if not self.press or self.press[0] is not grip or not p.drag or not self.valid():
            return None
        if in_bar(p, x, y, 0):
            return None
        dx, dy = self.press[3]
        return relative(p, x + dx, y + dy)

    def drag_to(self, grip, x, y):
        point = self.candidate(grip, x, y)
        if point is None:
            return
        p = self.panel
        p.draft = p.adjust(p.drag[0], point)
        p.fill()
        if self.press and self.press[0] is grip:
            pos = targets(p.preview).get(grip.key)
            if pos and not in_bar(p, *pos, grip.size + 5):
                grip.place(tuple(round(n) for n in pos), True)

    def end(self, grip, x, y):
        if not self.press or self.press[0] is not grip:
            return
        p = self.panel
        point = self.candidate(grip, x, y)
        _, old, pressed, _ = self.press
        original = p.drag[0] if p.drag else old
        self.press = p.drag = None
        p.draft = original
        p.last = None
        if point is None or p.bar.expired():
            p.knob, p.draft = "p", old
            p.fill()
            return
        try:
            p.bar.layer.verify()
            changed = original if math.dist(pressed, (x, y)) < 2 else p.adjust(original, point)
            p.checked(changed)
        except (ValueError, tk.TclError, OSError):
            p.bar.feedback("Drop cancelled. Stay inside the safe route area.", True)
            p.fill()
            return
        p.commit(lambda: changed)

    def status(self):
        """A single-use revision. No command text, speech, file or desktop content."""
        p = self.panel
        if (
            self.mode != "virtual"
            or not self.valid()
            or p.drag
            or p.held
            or not p.preview
            or p.bar.expired()
            or p.draft != p.candidate()
        ):
            self.token = self.ticket = None
            return {}
        stamp = p.identity()
        if self.ticket != stamp:
            self.ticket, self.token = stamp, secrets.token_hex(12)
        return {
            "route_cursor": dict(
                token=self.token,
                points=len(p.draft.points),
                bezier=p.bezier.get(),
                selected=p.knob + str(p.draft.index + 1),
            )
        }

    def offer(self, request):
        """Only a locally armed, visible draft accepts a named cursor edit."""
        p = self.panel
        if (
            type(request) is not dict
            or set(request) != {"token", "target", "x", "y"}
            or self.mode != "virtual"
            or not self.status()
            or request["token"] != self.token
            or type(request["target"]) is not str
            or not re.fullmatch("[pab][1-8]", request["target"])
        ):
            raise ValueError("Inactive or outdated virtual cursor.")
        target = request["target"]
        idx = int(target[1]) - 1
        if target[0] != "p" and not p.bezier.get():
            raise ValueError("Enable Bézier first.")
        point = percent(str(request["x"])), percent(str(request["y"]))
        draft = p.draft.select(idx)
        changed = draft.change(point) if target[0] == "p" else draft.control(target[0], point)
        p.checked(changed)
        p.bar.layer.verify()
        self.token = self.ticket = None
        p.knob = target[0]
        p.commit(lambda: changed)
