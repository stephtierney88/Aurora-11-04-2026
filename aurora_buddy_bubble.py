"""A floating paragraph reader with independent glass opacity and crisp controls."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

KEY = "#090d18"
INK = "#f2fbff"
BLUE = "#84dbff"
NIGHT = "#0c1931"
EDGE = "#519dea"


def button(parent, title, callback, *, accent=False, **kw):
    """Compact, focusable controls shared by the companion and its reader."""
    return tk.Button(parent, text=title, command=callback, font=("Segoe UI", -13, "bold"),
                     bd=0, relief="flat", padx=9, pady=5, takefocus=True, cursor="hand2",
                     highlightthickness=1, highlightbackground="#294561",
                     highlightcolor="#8beaff", fg=BLUE if not accent else "#ffffff",
                     bg="#132942" if not accent else "#1563ad",
                     activeforeground="#ffffff", activebackground="#155c99", **kw)


def rounded(canvas, x, y, w, h, radius, **kw):
    r = min(radius, w / 2, h / 2)
    return canvas.create_polygon(x+r,y, x+w-r,y, x+w,y, x+w,y+r, x+w,y+h-r,
                                 x+w,y+h, x+w-r,y+h, x+r,y+h, x,y+h, x,y+h-r,
                                 x,y+r, x,y, x+r,y, smooth=True, splinesteps=20, **kw)


def _outlined(canvas, x, y, text, size, *, color=INK, weight="normal", width=0):
    options = dict(text=text, font=("Segoe UI", -size, weight), anchor="nw",
                   width=width, justify="left", tags="copy")
    for dx, dy in ((0, 1), (1, 0), (-1, 0), (0, -1)):
        canvas.create_text(x+dx, y+dy, fill="#030916", **options)
    return canvas.create_text(x, y, fill=color, **options)


def placement(owner_rect, screen):
    """Place the tail near Cinder, preferring usable room above or below."""
    x, y, w, h = owner_rect
    sw, sh = screen
    bw, bh = min(sw - 8, max(410, min(560, w))), min(224, sh - 8)
    left = min(max(4, x), sw - bw - 4)
    if y >= bh + 12:
        return left, y - bh - 4, bw, bh, "down"
    if y + h + bh + 6 <= sh:
        return left, y + h + 3, bw, bh, "up"
    if x + w + bw + 6 <= sw or x >= bw + 6:
        return (x + w + 3 if x + w + bw + 6 <= sw else x - bw - 3,
                min(max(4, y), sh - bh - 4), bw, bh, "side")
    return left, min(max(4, y - bh), sh - bh - 4), bw, bh, "side"


class SpeechWindow:
    """Both layers are children of the controller. No grabs, hooks or forced focus."""
    def __init__(self, host):
        self.host = host
        self.visible = self.closed = False
        self.layout = self.last = None
        self.body_height = 0
        self.opacity = .43
        self.glass = tk.Toplevel(host, bg=KEY)
        self.front = tk.Toplevel(host, bg=KEY)
        for window in (self.glass, self.front):
            window.withdraw()
            window.overrideredirect(True)
            window.transient(host)
            window.bind("<Escape>", host.hide)
            window.bind("<KeyPress>", host.shortcut, add="+")
            window.bind("<MouseWheel>", self._wheel)
            window.protocol("WM_DELETE_WINDOW", host.dismiss)
        self.layered = self.front.tk.call("tk", "windowingsystem") == "win32"
        if self.layered:
            for window in (self.glass, self.front):
                window.attributes("-transparentcolor", KEY)
        self.plate = tk.Canvas(self.glass, bg=KEY, bd=0, highlightthickness=0)
        self.plate.pack(fill="both", expand=True)
        self.panel = tk.Canvas(self.front, bg=KEY, bd=0, highlightthickness=0)
        self.panel.pack(fill="both", expand=True)
        self.copy = tk.Canvas(self.panel, bg=KEY, bd=0, highlightthickness=0,
                              yscrollincrement=12, takefocus=True)
        self.scroll = ttk.Scrollbar(self.panel, orient="vertical", command=self._scroll)
        self.copy.configure(yscrollcommand=self.scroll.set)
        self.controls = {}
        for key, label in (("back", "◀"), ("pause", "II  Pause"), ("section", "▶  Section"),
                           ("all", "▶▶  All"), ("replay", "↺")):
            self.controls[key] = button(self.panel, label, lambda k=key: host.control(k),
                                        accent=key == "section")
        self.dismiss_button = button(self.panel, "×", host.dismiss)
        for window in (self.glass, self.panel, self.copy):
            window.bind("<Button-1>", lambda e: self.copy.focus_set(), add="+")
        for key, direction in (("Prior", -1), ("Next", 1), ("Up", -1), ("Down", 1)):
            self.front.bind("<"+key+">", lambda e, d=direction: self._scroll("scroll", d, "pages"))

    def _wheel(self, event):
        return self._scroll("scroll", -3 if event.delta > 0 else 3, "units")

    def _scroll(self, *args):
        bubble = self.host.buddy.bubble
        if bubble and not bubble.done and not bubble.paused:
            self.host.control("pause")
        self.copy.yview(*args)
        return "break"

    def position(self):
        h = self.host
        coords = placement((h.winfo_rootx(), h.winfo_rooty(), h.winfo_width(), h.winfo_height()),
                           (h.winfo_screenwidth(), h.winfo_screenheight()))
        if self.layout == coords:
            return
        self.layout = coords
        self.last = None
        x, y, width, height, tail = coords
        for window in (self.glass, self.front):
            window.geometry(f"{width}x{height}+{x}+{y}")
        top = 13 if tail == "up" else 1
        bottom = height - 13 if tail == "down" else height - 1
        self.plate.delete("all")
        self.panel.delete("all")
        rounded(self.plate, 1, top, width-2, bottom-top, 24, fill=NIGHT, outline="#91d6ff", width=2)
        if tail != "side":
            edge, tip = (bottom-2, height-1) if tail == "down" else (top+2, 1)
            self.plate.create_polygon(69, edge, 90, edge, 77, tip, fill=NIGHT, outline="")
        self.dismiss_button.place(x=width-48, y=top+7, width=31, height=27)
        self.body_height = bottom - top - 94
        self.copy.place(x=17, y=top+39, width=width-49, height=self.body_height)
        sizes = (38, 86, 120, 83, 40)
        x = (width - sum(sizes) - 4 * 5) // 2
        for b, size in zip(self.controls.values(), sizes):
            b.place(x=x, y=bottom-41, width=size, height=32)
            x += size+5

    def show(self, frame, bubble, opacity):
        if self.closed:
            return
        self.position()
        if not self.visible or self.opacity != opacity:
            self.opacity = opacity
            if self.layered:
                self.glass.attributes("-alpha", opacity)
            else:
                self.front.attributes("-alpha", max(.86, opacity))
        label = "Full reply" if bubble.full else f"{frame.section} / {frame.count}   ·   {frame.state}"
        key = bubble, frame.section, frame.caption, label, bubble.paused, bubble.full
        if key != self.last:
            self._render(key, frame, bubble, label)
            self.last = key
        if not self.visible:
            if self.layered:
                self.glass.deiconify()
            self.front.deiconify()
            self.front.lift(self.glass if self.layered else self.host)
            self.visible = True

    def _render(self, key, frame, bubble, label):
        _, _, width, height, tail = self.layout
        top = 13 if tail == "up" else 1
        bottom = height - 13 if tail == "down" else height - 1
        self.panel.delete("copy")
        self.panel.delete("bar")
        _outlined(self.panel, 19, top+11, "CINDER    /    " + label, 13, color=BLUE, weight="bold")
        p = 1. if bubble.full else (bubble.index + bubble.count / len(bubble.part)) / len(bubble.parts)
        self.panel.create_line(20, bottom-49, width-20, bottom-49, fill="#223951", width=2, tags="bar")
        self.panel.create_line(20, bottom-49, 20+(width-40)*p, bottom-49, fill=EDGE, width=2, tags="bar")
        if not self.last or self.last[:3] != key[:3] or self.last[-1] != bubble.full:
            self.copy.delete("copy")
            _outlined(self.copy, 3, 1, frame.caption, 17, width=width-58)
            bounds = self.copy.bbox("copy")
            end = max(self.body_height, bounds[3]+4 if bounds else 0)
            self.copy.configure(scrollregion=(0, 0, width-49, end))
            if end > self.body_height:
                self.scroll.place(x=width-30, y=top+38, width=14, height=self.body_height)
            else:
                self.scroll.place_forget()
            self.copy.yview_moveto(0 if bubble.full or not bubble.automatic and bubble.revealed else 1)
        self.controls["pause"].configure(text="▶  Play" if bubble.paused else "II  Pause",
                                         state="disabled" if bubble.done else "normal")
        self.controls["section"].configure(text="▶  Next" if bubble.revealed else "▶|  Section",
                                           state="disabled" if bubble.done else "normal")
        self.controls["all"].configure(state="disabled" if bubble.full else "normal")
        self.controls["back"].configure(state="normal" if bubble.full or bubble.index else "disabled")

    def hide(self):
        self.visible = False
        self.last = None
        if not self.closed:
            self.front.withdraw()
            self.glass.withdraw()
            self.copy.delete("copy")

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.last = None
        for window in (self.front, self.glass):
            if window.winfo_exists():
                window.destroy()
