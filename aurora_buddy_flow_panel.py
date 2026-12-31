"""Flow controls inside Route. All committed commands go through the existing Live Ink entry."""

from __future__ import annotations

from dataclasses import replace
import math
import tkinter as tk
from tkinter import ttk

from aurora_avatar_markup import COLORS
from aurora_buddy_flow import STYLES, FIELDS, LIMITS
from aurora_buddy_ink_guide import next_id
from aurora_buddy_live_ink import project
from aurora_buddy_route_preview import Preview


def decimal(v):
    return f"{v/10:g}"


class FlowPanel:
    def __init__(self, panel, small, button):
        self.p = panel
        bar = panel.bar
        self.button, self.font = button, small
        self.kind = ""
        self.target = ""
        self.freeze = False
        self.base_ms = "3800"
        self.flow_ms = str(LIMITS["ms"][0])
        self.start_time = None
        self.edit_tick = None
        self.options = {}
        self.tabs = {}
        self.controls = {}
        self.selection = ""
        self.active = ()
        self.current = None
        self.preview_item = None
        self.top = tk.Frame(panel.frame, bg="#102a40")
        self.top.pack(fill="x", padx=bar.pad, pady=(0, 4))
        for name in ("", *STYLES):
            self.tabs[name] = self.make(self.top, name.title() or "Flight", lambda k=name: self.switch(k))
        self.status = tk.Label(self.top, font=small, fg="#bcd6ec", bg="#102a40", anchor="e", width=1)
        self.status.pack(side="right", padx=5, expand=True, fill="x")
        self.settings = tk.Frame(panel.frame, bg="#0a182b")
        self.source_x = self.field(self.settings, "Start X %", "12", 5)
        self.source_y = self.field(self.settings, "Y %", "52", 5)
        self.speed = self.field(self.settings, "Speed", "110", 5)
        self.color = tk.StringVar(bar.root, "Mint")
        self.palette = ttk.Combobox(
            self.settings,
            values=tuple(COLORS),
            textvariable=self.color,
            state="readonly",
            font=small,
            width=7,
        )
        self.palette.pack(side="left", padx=(3, 5))
        self.color.trace_add("write", self.changed)
        names = {
            "width": "Width",
            "density": "Count",
            "spacing": "Spacing",
            "amp": "Height",
            "wavelength": "Length",
            "seed": "Seed",
            "spread": "Spread",
            "trail": "Trail",
        }
        self.rows = {}
        for mode, fields in FIELDS.items():
            row = self.rows[mode] = tk.Frame(self.settings, bg="#0a182b")
            for field in fields:
                self.options[mode, field] = self.field(row, names[field], str(LIMITS[field][0]), 4)
        self.band = tk.Frame(bar.root, bg="#11364a")
        self.info = tk.Label(self.band, font=small, bg="#11364a", fg=bar.mint, anchor="w", width=1)
        self.info.pack(side="left", fill="x", expand=True, padx=bar.pad)
        self.update_tabs()

    def make(self, host, text, fn):
        b = self.button(host, text, fn)
        b.configure(font=self.font, padx=7, pady=3)
        b.pack(side="left", padx=(0, 3))
        return b

    def field(self, row, label, value, width):
        var = tk.StringVar(self.p.bar.root, value)
        tk.Label(row, text=label, font=self.font, bg="#0a182b", fg="#bcd6ec").pack(side="left", padx=(3, 2))
        box = tk.Entry(
            row, textvariable=var, bg="#edf6ff", fg="#061328", relief="flat", width=width, font=self.font
        )
        box.pack(side="left", ipady=3, padx=(0, 4))
        var.trace_add("write", self.changed)
        return var

    def update_tabs(self):
        for k, b in self.tabs.items():
            b.configure(bg="#176255" if k == self.kind else "#234361")
        for f in self.rows.values():
            f.pack_forget()
        if self.kind:
            self.settings.pack(fill="x", after=self.top, padx=self.p.bar.pad, pady=(0, 5))
            self.rows[self.kind].pack(side="left")
        else:
            self.settings.pack_forget()
        self.status.configure(
            text=(
                "Flight moves Cinder. Flows leave Cinder in place."
                if not self.kind
                else (
                    "Edit " + self.target + "   ·   Deadline stays fixed"
                    if self.target
                    else "Preview only   ·   Speed in px/s at 720p"
                )
            )
        )

    def changed(self, *_):
        if self.freeze:
            return
        self.p.typed()

    def reset(self):
        self.freeze = True
        try:
            self.target = self.kind = ""
            self.start_time = self.edit_tick = self.preview_item = None
            self.p.bar.ink.flows.preview = None
            self.base_ms = "3800"
            self.flow_ms = str(LIMITS["ms"][0])
            self.color.set("Mint")
            self.speed.set("110")
            self.source_x.set("12")
            self.source_y.set("52")
            for (_, name), var in self.options.items():
                var.set(str(LIMITS[name][0]))
            self.update_tabs()
        finally:
            self.freeze = False

    def switch(self, kind, *, config=None):
        p = self.p
        if p.drag or p.bar.done:
            return
        if kind == self.kind and config is None:
            return
        p.motion.show(False, reposition=False)
        self.freeze = True
        p.updating = True
        try:
            if not self.kind:
                self.base_ms = p.ms.get()
            elif not self.target:
                self.flow_ms = p.ms.get()
            self.kind = kind
            self.edit_tick = None
            if not kind:
                self.target = ""
            p.bar.ink.flows.preview = None
            self.preview_item = None
            self.start_time = p.bar.ink.clock()
            if config is not None:
                coords, style, self.target = config
                self.source_x.set(decimal(coords[0]))
                self.source_y.set(decimal(coords[1]))
                self.speed.set(str(style.speed))
                self.color.set(style.color)
                for key, val in style.values().items():
                    self.options[kind, key].set(str(val))
                if style.duration:
                    self.flow_ms = str(style.duration)
            p.ms.set(self.base_ms if not kind else "fixed" if self.target else self.flow_ms)
            self.update_tabs()
        finally:
            self.freeze = p.updating = False
        p.last = None
        p.fill()
        if p.visible():
            p.bar.position()

    def load(self, coords, style, target=""):
        from aurora_buddy_route_panel import Draft

        p = self.p
        p.reset(Draft(tuple(zip(coords[2::2], coords[3::2])), 0, style.handles), style.curve)
        self.switch(style.kind, config=(coords, style, target))

    def identity(self):
        if not self.kind:
            return ()
        return (
            self.kind,
            self.target,
            self.source_x.get(),
            self.source_y.get(),
            self.speed.get(),
            self.color.get(),
            *(self.options[self.kind, k].get() for k in FIELDS[self.kind]),
        )

    def command(self, coords, curve, ms):
        kind = self.kind
        head = "flow " + (f"edit {self.target} " if self.target else "") + kind

        def numeric(s, signed=False):
            if not s.isascii() or not (s[1:] if signed and s.startswith("-") else s).isdigit() or len(s) > 6:
                raise ValueError("Use one whole number per effect setting.")
            return s

        from aurora_buddy_live_ink import percent

        start = " ".join(decimal(percent(v.get())) for v in (self.source_x, self.source_y))
        if not coords:
            raise ValueError("Click the map to add the first destination.")
        if self.color.get() not in COLORS:
            raise ValueError("Select a color.")
        body = f"{head} {start} {coords} curve={curve} speed={numeric(self.speed.get(),True)}"
        for name in FIELDS[kind]:
            body += f" {name}={numeric(self.options[kind,name].get())}"
        if not self.target:
            body += " ms=" + numeric(ms)
        return body + " @" + self.color.get().lower()

    def preview(self, cmd, draft, *, remember=False):
        p = self.p
        ink = p.bar.ink
        item = ink.flows.prepare(ink, cmd, project, size=p.size(), preview=True)
        if not self.target:
            item = replace(item, start=self.start_time)
        if remember:
            self.preview_item = item
        return Preview(
            item.plan,
            draft.index,
            item.style.duration,
            "even",
            ink.link.generation,
            ink.region,
            p.knob,
            p.grips.mode == "virtual",
            True,
        )

    def refresh(self, ready):
        p = self.p
        locked = bool(p.drag)
        for b in self.tabs.values():
            b.configure(state="disabled" if locked else "normal")
        p.time_field.configure(state="disabled" if self.kind and self.target else "normal")
        flow = p.bar.ink.flows
        flow.preview = self.preview_item if ready and self.kind and p.preview and p.projection.get() else None
        if self.kind:
            p.controls["pace"].configure(text="Flow speed")
            p.controls["fly"].configure(text="Update flow" if self.target else "Start flow")
            if p.preview:
                p.summary.configure(
                    text=f"{self.kind.title()}   ·   {p.preview.plan.length:.0f} px   ·   {self.speed.get()} px/s"
                )
                p.hint.configure(
                    text=(
                        "Choose Show to project the flow."
                        if not ready
                        else (
                            "Still sample only. Steady is on."
                            if p.bar.ink.board.reduced
                            else (
                                "Edit the bend with A and B. No flight."
                                if p.bezier.get()
                                else "Drag a point. Start X and Y set the source."
                            )
                        )
                    )
                )
        else:
            p.controls["fly"].configure(text="Fly once")

    def accepted(self, cmd):
        p = self.p
        self.selection = cmd.value.key or cmd.key
        if p.visible() and self.kind and (cmd.value.style or self.target.partition("@")[0] == cmd.value.key):
            p.close()
            self.switch("")

    def action(self, op, expected):
        p, bar = self.p, self.p.bar
        ink = bar.ink
        if bar.done or bar.expired() or not bar.layer:
            return
        ink.tick(dispatch=False)
        live = ink.flows.live
        if live.get(expected.key) is not expected or self.current is not expected:
            bar.feedback("Flow changed. Choose it again.", True)
            self.sync()
            return
        if op == "next":
            ids = list(live)
            self.selection = ids[(ids.index(expected.key) + 1) % len(ids)]
            self.sync()
            return
        if op == "edit":
            if not p.visible():
                p.toggle()
            self.load(expected.coords, expected.style, expected.ref)
            bar.feedback("Edit the live path, then Update flow. The original timer keeps running.")
            return
        if op == "stop" and p.visible() and self.target.partition("@")[0] == expected.key:
            p.close(reset=True)
        if op == "stop" and len(ink.used) >= 320:
            ink.flows.live.pop(expected.key, None)
            self.sync()
            return
        bar.issue(f"{next_id(ink.used)} flow {op} {expected.ref}")

    def sync(self):
        bar = self.p.bar
        bank = bar.ink.flows
        items = bank.live
        if self.selection not in items:
            self.selection = next(reversed(items), "")
        current = items.get(self.selection)
        signature = tuple(v.ref for v in items.values()), self.selection, bar.compact
        if self.active != signature:
            old = bool(self.current)
            self.active, self.current = signature, current
            for b in self.controls.values():
                b.destroy()
            self.controls.clear()
            if current:
                self.band.pack(after=bar.head, fill="x", padx=bar.pad, pady=(0, 3))
                verbs = [
                    ("resume", "Resume") if current.paused else ("pause", "Pause"),
                    ("reverse", "Reverse"),
                    ("stop", "Stop flow"),
                ]
                if not bar.compact:
                    verbs.insert(0, ("edit", "Edit"))
                if len(items) > 1:
                    verbs.insert(0, ("next", "Next"))
                for op, title in verbs:
                    b = self.controls[op] = self.make(
                        self.band, title, lambda k=op, old=current: self.action(k, old)
                    )
                    if op == "stop":
                        b.configure(bg="#873348")
            else:
                self.band.pack_forget()
            if old != bool(current) and not bar.done:
                bar.position()
        if current:
            left = max(0, math.ceil(current.until - bar.ink.clock()))
            txt = f"{current.ref}  ·  {current.style.kind.title()}  ·  {current.style.speed}  ·  {left} s"
            if current.layer in bar.ink.board.layers.hidden:
                txt += "  ·  Hidden"
            if len(items) > 1:
                txt += f"  ·  {list(items).index(current.key)+1}/{len(items)}"
            if self.info["text"] != txt:
                self.info.configure(text=txt)
