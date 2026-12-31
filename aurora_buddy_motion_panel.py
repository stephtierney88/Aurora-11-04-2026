"""Local Route motion editor. A preview and its scrubber never deliver a cue."""

from __future__ import annotations

import math
import re
import tkinter as tk
from tkinter import ttk

import aurora_avatar_dynamics as dynamics
from aurora_avatar_pixel_owl import draw_owl

NAVY, TILE, PANEL = "#0a182b", "#071524", "#112942"
MINT, GOLD, TEXT, DIM = "#82f4d3", "#ffd280", "#eff8ff", "#b9cee2"
BLUE, GRID = "#a6d3ff", "#244362"
TRACES = (MINT, GOLD, BLUE, "#f9a8c3")
OFF = "Off"
MODE = ("Even", "Ease ends", "Bézier")
PRESETS = {
    "Float": "timing=28,0,69,100 band1=wave,y,15,1.2 band2=wave,normal,4,3,45",
    "Gravel": (
        "timing=25,0,72,100 band1=ripple,y,12,228 band2=grain,y,9,33 "
        "band3=bump,y,-42,58,6 seed=37 spring=3.1,0.38,bands"
    ),
    "Spring": "timing=17,0,63,100 band1=bump,normal,-35,63,4 spring=2.1,0.28,body",
}
DEFAULT_BANDS = (
    ("y", "10", "1.2", "0"),
    ("y", "5", "3", "0"),
    ("normal", "4", "2", "0"),
    ("x", "3", "4", "0"),
)
LABELS = {"wave": "Hz", "noise": "Hz", "ripple": "px", "grain": "px", "bump": "%"}
HINTS = {
    "wave": "Wave · ± px sets size. Hz counts cycles per second. ° shifts the start.",
    "noise": "Noise · Higher Hz shakes faster. Seed changes the pattern.",
    "ripple": "Ripple · More px between crests makes a longer roll. ° shifts the start.",
    "grain": "Grain · Shorter spacing in px makes finer texture. Seed changes the pattern.",
    "bump": "Bump  ·  center and half-width in % of the trip. Negative Y lifts.",
}


def default_rows():
    return tuple((OFF, *v) for v in DEFAULT_BANDS)


def rows(profile):
    result = list(default_rows())
    if profile:
        for b in profile.bands:
            result[b.slot - 1] = (
                b.kind.title(),
                b.axis,
                dynamics.decimal(b.amount),
                dynamics.decimal(b.rate),
                dynamics.decimal(b.phase),
            )
    return tuple(result)


class MotionPanel:
    """A single draft in the Route drawer, with an independent local edit history."""

    def __init__(self, panel):
        self.p = panel
        self.bar = bar = panel.bar
        self.small = panel.small
        self.root = bar.root
        self.frame = tk.Frame(panel.frame, bg=NAVY)
        self.tab = self.button(panel.flow.top, "Motion…", self.toggle)
        self.tab.pack(side="left", before=panel.flow.status, padx=(8, 0))
        self.ready = self.opened = self.freeze = False
        self.drag = self.started = self.preview = self.layout = None
        self.at = 0.0
        self.selected = 0
        self.last = self.cursor_key = None
        self.undo = []
        self.redo = []
        self.stored = self.defaults("even")
        self.status = ""

    def button(self, host, text, fn, accent=False):
        b = self.p.factory(host, text, fn, accent)
        b.configure(font=self.small, padx=7, pady=3)
        return b

    def label(self, host, text="", *, color=DIM, **kwargs):
        return tk.Label(host, text=text, font=self.small, bg=host["bg"], fg=color, bd=0, **kwargs)

    def box(self, host, var, width=5):
        field = tk.Entry(
            host,
            width=width,
            textvariable=var,
            bg="#eef7ff",
            fg=NAVY,
            font=self.small,
            justify="center",
            relief="flat",
            disabledbackground=PANEL,
            disabledforeground="#8196ac",
        )
        field.bind("<Return>", lambda e: self.focus_chart())
        return field

    def choice(self, host, var, values, width):
        return ttk.Combobox(
            host,
            textvariable=var,
            values=values,
            width=width,
            font=self.small,
            state="readonly",
            takefocus=True,
        )

    def focus_chart(self):
        self.chart.focus_set()
        return "break"

    def build(self):
        if self.ready:
            return
        f = self.frame
        self.time_vars = [tk.StringVar(self.root) for _ in range(4)]
        self.layers = [[tk.StringVar(self.root) for _ in range(5)] for _ in range(dynamics.SLOTS)]
        self.rate, self.ratio, self.scope, self.seed = [tk.StringVar(self.root) for _ in range(4)]
        self.mode = tk.StringVar(self.root)
        self.fields = []
        self.band_titles = []
        self.include = [tk.BooleanVar(self.root, False) for _ in self.layers]
        self.checks = []
        s = self.bar.factor
        preset = tk.Frame(f, bg=NAVY)
        preset.pack(fill="x", pady=(0, 4))
        self.label(preset, "Flight motion  ", color=MINT).pack(side="left")
        self.examples = {}
        for title in (*PRESETS, "Reset motion"):
            b = self.button(preset, title, lambda k=title: self.example(k))
            b.pack(side="left", padx=(0, 3))
            self.examples[title] = b
        self.back = self.button(preset, "Back to path", self.toggle)
        self.back.pack(side="right")
        self.label(preset, "   Time ms").pack(side="left", padx=4)
        self.ms_entry = self.box(preset, self.p.ms, 6)
        self.ms_entry.pack(side="left", ipady=3)
        self.label(preset, "   Seed").pack(side="left", padx=4)
        self.seed_field = self.box(preset, self.seed, 5)
        self.seed_field.pack(side="left", ipady=3)
        self.compare_button = self.button(preset, "See layers", self.compare)
        self.compare_button.pack(side="left", padx=(12, 3))
        self.by_distance = tk.BooleanVar(self.root, False)
        self.last_view = "Path"
        self.distance = tk.Checkbutton(
            preset,
            text="By distance",
            variable=self.by_distance,
            command=self.inspect,
            font=self.small,
            bg=NAVY,
            fg=TEXT,
            selectcolor=TILE,
            activebackground=PANEL,
            activeforeground=TEXT,
            disabledforeground="#8196ac",
            bd=0,
            padx=2,
            pady=1,
        )
        self.distance.pack(side="left")

        body = tk.Frame(f, bg=NAVY)
        body.pack(fill="x")
        body.columnconfigure(0, weight=1, uniform="plots")
        body.columnconfigure(1, weight=1, uniform="plots")
        title = tk.Frame(body, bg=PANEL)
        title.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.label(title, "  Timing", color=MINT).pack(side="left")
        self.paces = []
        for i, label in enumerate(MODE):
            b = self.button(title, label, lambda k=i: self.set_pace(k))
            b.configure(padx=4)
            b.pack(side="left", padx=(3, 0))
            self.paces.append(b)
        heading = tk.Frame(body, bg=PANEL)
        heading.grid(row=0, column=1, sticky="nsew", padx=(0, 4))
        self.view = tk.StringVar(self.root, "Path")
        self.views = self.choice(
            heading, self.view, ("Path", "Layers", "Speed", "Accel", "Offset X", "Offset Y"), 9
        )
        self.views.pack(side="left", padx=(4, 1))
        self.views.bind("<<ComboboxSelected>>", self.inspect)
        self.play = self.button(heading, "Play", self.toggle_play)
        self.play.pack(side="right")
        self.reading = self.label(heading, width=1, color=GOLD)
        self.reading.pack(side="left", expand=True, fill="x")
        self.chart = tk.Canvas(
            body,
            bg=TILE,
            height=round(122 * s),
            width=round(190 * s),
            takefocus=True,
            cursor="crosshair",
            highlightthickness=1,
            highlightbackground=GRID,
            highlightcolor=MINT,
        )
        self.path = tk.Canvas(
            body,
            bg=TILE,
            height=round(122 * s),
            width=round(190 * s),
            highlightthickness=1,
            highlightbackground=GRID,
        )
        for j, canvas in enumerate((self.chart, self.path)):
            canvas.grid(row=1, column=j, sticky="nsew", padx=(0, 4))
            canvas.bind("<Configure>", lambda _: self.paint())
        self.chart.bind("<ButtonPress-1>", self.press)
        self.chart.bind("<B1-Motion>", self.move)
        self.chart.bind("<ButtonRelease-1>", self.release)
        self.chart.bind("<KeyPress>", self.nudge)
        for event in ("<FocusOut>", "<Unmap>", "<ButtonPress-3>"):
            self.chart.bind(event, self.cancel)
        line = tk.Frame(body, bg=PANEL)
        line.grid(row=2, column=0, sticky="nsew", padx=(0, 4))
        self.numbers = []
        for i, var in enumerate(self.time_vars):
            if i % 2 == 0:
                self.label(line, "AB"[i // 2], color=GOLD if i == 0 else BLUE).pack(side="left", padx=(5, 3))
            entry = self.box(line, var, 5)
            entry.pack(side="left", ipady=3, padx=(0, 2))
            entry.bind("<FocusIn>", lambda _, k=i: self.select_handle(k // 2))
            self.numbers.append(entry)
        self.slider = ttk.Scale(body, from_=0, to=1, command=self.scrub)
        self.slider.grid(row=2, column=1, sticky="ew", padx=5, pady=3)
        self.label(body, "A and B  ·  time %, distance %", color=DIM).grid(row=3, column=0, pady=2)
        self.speed = self.label(body, width=1, color=TEXT)
        self.speed.grid(row=3, column=1, sticky="ew", pady=2)

        right = tk.Frame(body, bg=PANEL, padx=4, pady=3)
        right.grid(row=0, column=2, rowspan=4, sticky="nsew")
        for j, name in enumerate(("Use", "Layer", "Axis", "± px", "Rate", "Unit", "° / ± %")):
            self.label(right, name, color=MINT).grid(row=0, column=j, padx=2, pady=3)
        for i, variables in enumerate(self.layers):
            check = tk.Checkbutton(
                right,
                text=str(i + 1),
                variable=self.include[i],
                command=lambda k=i: self.toggle_layer(k),
                font=self.small,
                bg=PANEL,
                fg=TRACES[i],
                activeforeground=TRACES[i],
                selectcolor=TILE,
                activebackground=TILE,
                disabledforeground="#8196ac",
                bd=0,
                padx=2,
                pady=1,
            )
            check.grid(row=i + 1, column=0, sticky="w")
            self.checks.append(check)
            widgets = []
            for j, (var, width) in enumerate(zip(variables, (7, 7, 5, 5, 5))):
                if j < 2:
                    field = self.choice(
                        right,
                        var,
                        (OFF,) + tuple(k.title() for k in dynamics.KINDS) if j == 0 else dynamics.AXES,
                        width,
                    )
                    if j == 0:
                        field.bind("<<ComboboxSelected>>", lambda _, k=i: self.pick_kind(k))
                else:
                    field = self.box(right, var, width)
                field.bind("<FocusIn>", lambda _, k=i: self.help(k), add="+")
                field.grid(
                    row=1 + i, column=1 + j + (j == 4), padx=2, pady=2, ipady=0 if j < 2 else 3, sticky="ew"
                )
                widgets.append(field)
            self.fields.append(widgets)
            unit = self.label(right, width=3)
            unit.grid(row=i + 1, column=5)
            self.band_titles.append(unit)
        group = tk.Frame(right, bg=PANEL)
        group.grid(row=5, column=0, columnspan=7, sticky="ew", padx=2, pady=(4, 1))
        self.label(group, "Spring", color=MINT).pack(side="left", padx=(0, 4))
        self.select_spring = self.choice(group, self.scope, (OFF, "Body", "Bands"), 6)
        self.select_spring.pack(side="left")
        self.select_spring.bind("<<ComboboxSelected>>", self.spring_hint)
        self.spring_fields = []
        for name, v in (("Hz", self.rate), ("Damping", self.ratio)):
            self.label(group, name).pack(side="left", padx=(6, 2))
            field = self.box(group, v, 5)
            field.pack(side="left", ipady=3)
            field.bind("<FocusIn>", self.spring_hint)
            self.spring_fields.append(field)
        bottom = tk.Frame(f, bg=NAVY)
        bottom.pack(fill="x", pady=(4, 0))
        self.action = self.button(bottom, "Fly once", self.p.fly, True)
        self.action.pack(side="right")
        self.action.bind("<ButtonPress-1>", self.p.arm, add="+")
        self.action.bind("<ButtonRelease-1>", self.p.released, add="+")
        self.write = self.button(bottom, "Draft line", self.p.write)
        self.write.pack(side="right", padx=4)
        self.note = self.label(bottom, width=1, anchor="w")
        self.note.pack(side="left", fill="x", expand=True)
        self.ready = True
        self.restore(self.stored)
        for field in [*self.time_vars, self.seed, self.scope, self.rate, self.ratio]:
            field.trace_add("write", self.changed)
        for j, values in enumerate(self.layers):
            for k, var in enumerate(values):
                if k == 0:
                    continue
                var.trace_add("write", self.changed)

    def defaults(self, pace, profile=None):
        controls = profile.timing if profile and profile.timing else (2500, 0, 7500, 10000)
        spring = profile.spring if profile else ()
        hz, z, scope = spring or (300, 45, "off")
        inputs = rows(profile)
        return (
            {"even": 0, "ease": 1, "bezier": 2}[pace],
            tuple(map(dynamics.decimal, controls)),
            inputs,
            str(profile.seed if profile else dynamics.DEFAULT_SEED),
            scope.title(),
            dynamics.decimal(hz),
            dynamics.decimal(z),
            tuple(row[0] != OFF for row in inputs),
        )

    def values(self):
        if not self.ready:
            return self.stored
        return (
            MODE.index(self.mode.get()),
            tuple(v.get() for v in self.time_vars),
            tuple(tuple(v.get() for v in group) for group in self.layers),
            self.seed.get(),
            self.scope.get(),
            self.rate.get(),
            self.ratio.get(),
            tuple(v.get() for v in self.include),
        )

    def restore(self, state):
        self.stored = state
        mode, controls, settings, seed, scope, hz, z, included = state
        self.p.even.set(mode == 0)
        if not self.ready:
            return
        self.freeze = True
        try:
            self.mode.set(MODE[mode])
            for var, v in zip(self.time_vars, controls):
                var.set(v)
            for group, values in zip(self.layers, settings):
                for var, v in zip(group, values):
                    var.set(v)
            for var, value in zip(self.include, included):
                var.set(value)
            self.seed.set(seed)
            self.scope.set(scope)
            self.rate.set(hz)
            self.ratio.set(z)
        finally:
            self.freeze = False

    def settings(self):
        mode, controls, settings, seed, scope, hz, z, included = self.values()
        options = []

        def number(value):
            if not re.fullmatch(r"-?(?:[0-9]{1,4}(?:\.[0-9]{1,2})?|\.[0-9]{1,2})", value):
                raise ValueError("Complete the motion fields with numbers of up to two decimal places.")
            return value

        if mode == 2:
            options.append("timing=" + ",".join(map(number, controls)))
        else:
            options.append("pace=" + ("even" if self.p.even.get() else "ease"))
        seeded = False
        for i, (kind, axis, amount, freq, phase) in enumerate(settings, 1):
            if kind == OFF or not included[i - 1]:
                continue
            seeded |= kind in ("Noise", "Grain")
            options.append(f"band{i}={kind.lower()},{axis},{number(amount)},{number(freq)},{number(phase)}")
        if seeded:
            options.append("seed=" + number(seed))
        if scope == "Bands" and not any(s.startswith("band") for s in options):
            raise ValueError("Tick a layer under Use or change Spring from Bands to Off.")
        if scope != OFF:
            options.append(f"spring={number(hz)},{number(z)},{scope.lower()}")
        return " ".join(options)

    def reset(self, pace="even", profile=None):
        self.drag = self.started = None
        self.undo.clear()
        self.redo.clear()
        self.at = 0.0
        self.status = ""
        self.restore(self.defaults(pace, profile))
        self.last = self.cursor_key = None

    def toggle(self):
        self.show(not self.opened)

    def show(self, show, *, reposition=True):
        p = self.p
        if (
            show == self.opened
            or show
            and (self.bar.done or p.drag or p.held or p.flow.kind or not p.visible())
        ):
            return
        if show:
            try:
                d = p.candidate() if p.draft.points else p.draft
            except ValueError as exc:
                self.bar.feedback(str(exc), True)
                return
            if d != p.draft:
                p.commit(lambda: d)
            self.build()
            p.grips.disable()
            p.inputs.pack_forget()
            p.body.pack_forget()
            self.frame.pack(fill="x", padx=self.bar.pad, pady=(0, self.bar.pad))
            self.tab.configure(bg="#176255")
            self.status = "Try Float → See layers → Play. Show enables Fly once."
        else:
            self.cancel()
            self.frame.pack_forget()
            self.tab.configure(bg="#234361")
            p.inputs.pack(before=p.flow.top, fill="x", padx=self.bar.pad, pady=(0, 4))
            p.body.pack(fill="x", padx=self.bar.pad, pady=(0, self.bar.pad))
        self.opened = show
        self.started = self.preview = self.cursor_key = None
        p.last = p.held = None
        if reposition and not self.bar.done:
            p.refresh()
            self.bar.position()

    def remember(self, state):
        if state != self.stored:
            self.undo = self.undo[-39:] + [self.stored]
            self.redo.clear()
        self.stored = state

    def changed(self, *_):
        if self.freeze or not self.opened:
            return
        self.started = None
        if self.drag is None:
            self.remember(self.values())
        self.p.typed()

    def edit(self, state):
        if self.drag or not self.opened:
            return
        self.remember(state)
        self.restore(state)
        self.started = None
        self.p.last = None
        self.p.typed()

    def history(self, direction):
        if self.drag:
            return
        src, dst = (self.undo, self.redo) if direction < 0 else (self.redo, self.undo)
        if src:
            dst.append(self.stored)
            self.restore(src.pop())
            self.started = self.p.last = None
            self.p.typed()

    def example(self, name):
        opts = dict(v.split("=", 1) for v in PRESETS.get(name, "").split())
        profile = dynamics.parse(opts)
        self.status = {
            "Float": "1 sways slowly. 2 adds a tremor. Untick 2 under Use to compare.",
            "Gravel": "1 rolls, 2 rattles, 3 jumps at 58%. Try See layers → By distance.",
            "Spring": "Body responds to bends and changes of speed. Less damping gives more bounce.",
        }.get(name, "Original even flight. Path and duration retained.")
        self.edit(self.defaults("bezier" if profile else "even", profile))

    def set_pace(self, i):
        self.status = "The graph plots distance against time. Steeper means faster."
        self.edit((i, *self.values()[1:]))

    def fallback(self):
        # Even/Ease remains usable after closing the motion drawer.
        i = 0 if self.values()[0] == 2 or not self.p.even.get() else 1
        self.restore((i, *self.values()[1:]))
        self.p.last = None
        self.p.refresh()

    def select_handle(self, k):
        self.selected = k
        self.paint()

    def help(self, i):
        name = self.layers[i][0].get().lower()
        self.status = HINTS.get(name, "Choose a band type. The last field is phase or bump half-width.")
        if self.preview:
            self.note.configure(text=self.status)

    def pick_kind(self, i):
        v = self.layers[i]
        kind = v[0].get()
        if kind != self.stored[2][i][0]:
            defaults = {
                "Wave": ("10", "2", "0"),
                "Ripple": ("12", "180", "0"),
                "Noise": ("6", "4", "0"),
                "Grain": ("6", "45", "0"),
                "Bump": ("-32", "55", "6"),
            }
            self.freeze = True
            try:
                self.include[i].set(kind != OFF)
                if kind in defaults:
                    for var, value in zip(v[2:], defaults[kind]):
                        var.set(value)
            finally:
                self.freeze = False
        self.help(i)
        self.changed()

    def toggle_layer(self, i):
        active = self.include[i].get()
        self.status = (
            f"Layer {i+1} is in the flight."
            if active
            else f"Layer {i+1} muted. Tick it to restore its settings."
        )
        self.changed()

    def spring_hint(self, _=None):
        self.status = "Body reacts to turns and bands. Bands filters only layers. Damping 1 is critical."
        if self.preview:
            self.note.configure(text=self.status)

    def bounds(self):
        return 23, 16, max(12, self.chart.winfo_width() - 41), max(12, self.chart.winfo_height() - 37)

    def xy(self, t, s):
        x, y, w, h = self.bounds()
        return x + t * w, y + (1.0 - s) * h

    def handles(self):
        try:
            return dynamics.timing_points(",".join(v.get() for v in self.time_vars))
        except ValueError:
            return (2500, 0, 7500, 10000)

    def stamp(self):
        return self.p.surface(), len(self.bar.ink.used), self.bar.line.get(), self.p.ms.get()

    def press(self, event):
        if not self.opened or self.drag or self.p.held:
            return
        self.chart.focus_set()
        h = self.handles()
        distances = [math.dist(self.xy(a / 10000, b / 10000), (event.x, event.y)) for a, b in (h[:2], h[2:])]
        if min(distances) > max(14, round(12 * self.bar.factor)):
            left, _, width, _ = self.bounds()
            self.scrub((event.x - left) / width)
            return
        self.selected = distances.index(min(distances))
        self.status = "A shapes takeoff. B shapes landing. Steeper means faster."
        self.drag = self.stored, self.stamp()
        self.started = None
        self.paint()

    def modify(self, x, y):
        h = list(self.handles())
        i = self.selected * 2
        h[i] = min(h[2] - 500, max(500, x)) if i == 0 else max(h[0] + 500, min(9500, x))
        h[i + 1] = min(h[3], max(0, y)) if i == 0 else max(h[1], min(10000, y))
        state = (2, tuple(map(dynamics.decimal, h)), *self.values()[2:])
        if self.drag:
            self.restore(state)
            self.stored = self.drag[0]
            self.p.typed()
        else:
            self.edit(state)

    def move(self, event):
        if not self.drag:
            return
        if self.drag[1] != self.stamp():
            self.cancel()
            return
        x, y, w, h = self.bounds()
        self.modify(round(1000 * (event.x - x) / w) * 10, round(1000 * (1 - (event.y - y) / h)) * 10)

    def release(self, event):
        if not self.drag:
            return
        if (
            self.drag[1] != self.stamp()
            or not 0 <= event.x < self.chart.winfo_width()
            or not 0 <= event.y < self.chart.winfo_height()
        ):
            self.cancel()
            return
        self.move(event)
        self.drag = None
        self.changed()
        self.p.last = None
        self.p.refresh()

    def cancel(self, _=None):
        if self.drag:
            old = self.drag[0]
            self.drag = None
            self.restore(old)
            self.p.last = None
            if self.opened and self.p.visible() and not self.bar.done:
                self.p.refresh()

    def nudge(self, event):
        if self.drag or not self.opened:
            return
        if event.keysym.lower() in ("a", "b"):
            self.select_handle(int(event.keysym.lower() == "b"))
            return "break"
        delta = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, 1), "Down": (0, -1)}.get(event.keysym)
        if delta:
            k = 10 if event.state & 1 else 100
            i = 2 * self.selected
            a, b = self.handles()[i : i + 2]
            self.modify(a + delta[0] * k, b + delta[1] * k)
            return "break"

    def sync(self):
        if not self.opened:
            return
        if self.drag and self.drag[1] != self.stamp():
            self.cancel()
        if self.started is None or not self.preview:
            return
        if self.bar.ink.board.reduced:
            self.started = None
        else:
            self.at = min(1.0, max(0.0, (self.bar.ink.clock() - self.started) * 1000 / self.preview.ms))
            if self.at >= 1:
                self.started = None
        self.show_time()

    def scrub(self, value):
        if self.freeze or not self.opened:
            return
        self.started = None
        self.at = min(1.0, max(0.0, float(value)))
        self.show_time()

    def toggle_play(self):
        if not self.preview or not self.opened or self.drag or self.bar.ink.board.reduced:
            return
        if self.started is None:
            if self.at >= 1.0:
                self.at = 0.0
            self.started = self.bar.ink.clock() - self.at * self.preview.ms / 1000
        else:
            self.started = None
        self.show_time()

    def refresh(self, preview, error):
        enabled = not self.p.flow.kind
        mode, _, bands, _, scope, _, _, included = self.values()
        active = mode == 2 or any(row[0] != OFF and on for row, on in zip(bands, included)) or scope != OFF
        self.tab.configure(
            text="Motion ✓" if active else "Motion…",
            state="normal" if enabled and not self.p.drag else "disabled",
        )
        if enabled:
            self.p.flow.status.configure(
                text=(
                    "Timing changes speed. Use mixes layers. Play previews here."
                    if self.opened
                    else (
                        "Custom flight · Motion to edit"
                        if active
                        else "Flight moves Cinder. Flows leave Cinder in place."
                    )
                )
            )
        if not self.opened:
            return
        self.preview = preview
        valid = preview is not None and not self.drag
        reduced = self.bar.ink.board.reduced
        if not valid or reduced:
            self.started = None
        armed = valid and bool(self.bar.layer) and not reduced
        self.action.configure(state="normal" if armed else "disabled", bg=MINT if armed else "#234361")
        self.write.configure(state="normal" if valid and self.p.can_draft() else "disabled")
        self.play.configure(state="normal" if valid and not reduced else "disabled")
        for i, b in enumerate(self.paces):
            b.configure(bg="#176255" if mode == i else "#234361")
        for box in self.numbers:
            box.configure(state="normal" if mode == 2 else "disabled")
        for i, row in enumerate(bands):
            self.checks[i].configure(state="normal" if row[0] != OFF else "disabled")
            enabled = row[0] != OFF and included[i]
            self.fields[i][1].configure(state="readonly" if enabled else "disabled")
            for field in self.fields[i][2:]:
                field.configure(state="normal" if enabled else "disabled")
            self.band_titles[i].configure(text=LABELS.get(row[0].lower(), ""))
        for field in self.spring_fields:
            field.configure(state="normal" if scope != OFF else "disabled")
        self.seed_field.configure(
            state=(
                "normal"
                if any(row[0] in ("Noise", "Grain") and on for row, on in zip(bands, included))
                else "disabled"
            )
        )
        note = (
            "Steady · Scrub here or turn off Steady to fly."
            if reduced
            else self.status or "Choose Show to fly. Play and scrub work here without Show."
        )
        self.note.configure(text=error if not preview else note, fg=GOLD if not preview or reduced else DIM)
        self.paint()

    def scale_values(self, plan, t):
        """Physical speed/acceleration. Offsets are relative to the unshaken centerline."""
        view = self.view.get()
        if view in ("Speed", "Accel"):
            speed, acc = self.clock.rates(t)
            seconds = self.preview.ms / 1000.0
            return speed * plan.length / seconds if view == "Speed" else acc * plan.length / (seconds**2)
        if not plan.motion:
            return 0.0
        s = self.clock.progress(t)
        point = plan.motion.point(plan, t, progress=s)
        base = plan.at(s)
        i = int(view == "Offset Y")
        return (point[i] - base[i]) / plan.motion.scale

    def graph_point(self, t, value):
        x, y, w, h, lower, upper = self.layout
        return x + t * w, y + h * (upper - value) / (upper - lower)

    def draw_scope(self, plan, width, height):
        view = self.view.get()
        ticks = max(80, min(width - 16, 360))
        trace = [self.scale_values(plan, i / ticks) for i in range(ticks + 1)]
        low, high = min(0.0, min(trace)), max(0.0, max(trace))
        if high - low < 1.0:
            high = low + 1.0
        self.layout = (9, 24, width - 18, height - 37, low, high)
        mini = self.path
        for j in range(5):
            x, y = self.graph_point(j / 4, low)
            mini.create_line(x, 24, x, y, fill=GRID)
        mini.create_line(*self.graph_point(0, 0), *self.graph_point(1, 0), fill="#587293", width=1)
        title = {
            "Speed": "Path speed · px/s",
            "Accel": "Path acceleration · px/s²",
            "Offset X": "Offset · + right · ref px",
            "Offset Y": "Offset · + down · ref px",
        }[view]
        mini.create_text(8, 3, text=title, font=self.small, fill=DIM, anchor="nw")
        mini.create_line(
            *[p for i, z in enumerate(trace) for p in self.graph_point(i / ticks, z)], fill=MINT, width=2
        )
        for stop in plan.arrivals[1:-1]:
            t = self.clock.arrival(stop / plan.length) if plan.length else 0.0
            x, y = self.graph_point(t, low)
            mini.create_line(x, y + 2, x, y + 6, fill=GOLD, width=2)

    def compare(self):
        """Open the input traces without seeking, editing or delivering the draft."""
        if self.view.get() == "Layers":
            self.view.set(self.last_view)
        else:
            self.last_view = self.view.get()
            self.view.set("Layers")
        self.inspect()

    def draw_layers(self, plan, width, height):
        """One lane per numbered slot, on a shared scale before mixing and spring response."""
        mini = self.path
        by_distance = self.by_distance.get()
        count = dynamics.SLOTS
        lane = height / count
        track = plan.motion
        bands = {v.slot: v for v in track.profile.bands} if track else {}
        magnitude = max([1.0] + [abs(v.amount) / 100 for v in bands.values()])
        left = round(width * 0.25)
        end = width - round(width * 0.21)
        self.layout = left, end, lane, lane * 0.4 / magnitude
        self.inputs = {}
        for i, color in enumerate(TRACES, 1):
            layer = bands.get(i)
            y = (i - 0.5) * lane
            name = self.layers[i - 1][0].get()
            state = name if layer or name == OFF else "Muted"
            mini.create_text(
                5, y, anchor="w", text=f"{i}  {state}", fill=color if layer else DIM, font=self.small
            )
            mini.create_line(left, y, end, y, fill=GRID)
            if not layer or not track.stations:
                continue
            samples = dynamics.band_samples(track, layer, plan.length)
            self.inputs[i] = samples
            last = len(samples) - 1
            marks = []
            for j, value in enumerate(samples):
                u = track.stations[j] if by_distance else j / last
                marks.extend((left + (end - left) * u, y - self.layout[3] * value))
            mini.create_line(*marks, fill=color, width=2, tags=(f"band{i}",))
        if not self.inputs:
            mini.create_text(
                (left + end) / 2,
                height / 2,
                text="Try Float or Gravel" if not bands else "Choose a longer path",
                fill=GOLD,
                font=self.small,
            )

    def layer_cursor(self, t, progress):
        mini = self.path
        left, end, lane, gain = self.layout
        u = progress if self.by_distance.get() else t
        x = left + (end - left) * u
        mini.create_line(x, 2, x, mini.winfo_height() - 2, fill=TEXT, dash=(3, 3), tags="cinder")
        for slot, samples in self.inputs.items():
            k = t * (len(samples) - 1)
            j = min(int(k), len(samples) - 2)
            value = samples[j] + (samples[j + 1] - samples[j]) * (k - j)
            y = lane * (slot - 0.5)
            z = y - gain * value
            mini.create_oval(x - 3, z - 3, x + 3, z + 3, fill=TRACES[slot - 1], outline=NAVY, tags="cinder")
            mini.create_text(
                mini.winfo_width() - 5,
                y,
                anchor="e",
                text=f"{value:+.1f}",
                fill=TRACES[slot - 1],
                font=self.small,
                tags="cinder",
            )

    def inspect(self, _=None):
        self.paint()
        if self.view.get() == "Path":
            self.status = "Scrub below the map. The dotted line shows the original path."
        elif self.view.get() == "Layers":
            self.status = (
                "Bumps stay put by distance. Time waves stretch with speed."
                if self.by_distance.get()
                else "Wave repeats by time. Ripple repeats by distance. Try muting a row."
            )
        elif self.view.get() in ("Speed", "Accel"):
            self.status = "Nominal rate along the path. The vibration is separate."
        else:
            self.status = "Displacement from the base path after the spring and landing taper."
        if self.preview and not self.bar.ink.board.reduced:
            self.note.configure(text=self.status)

    def paint(self):
        if not self.opened or self.bar.done:
            return
        graph = self.chart
        mini = self.path
        self.cursor_key = self.layout = None
        for c in (graph, mini):
            c.delete("all")
        layers = self.view.get() == "Layers"
        self.compare_button.configure(
            text="Back to plot" if layers else "See layers", bg="#176255" if layers else "#234361"
        )
        self.distance.configure(state="normal" if layers else "disabled")
        self.reading.configure(text="")
        self.speed.configure(text="")
        if not self.preview:
            self.play.configure(text="Play")
            for c in (graph, mini):
                c.create_text(
                    c.winfo_width() / 2,
                    c.winfo_height() / 2,
                    text="Check the settings below",
                    font=self.small,
                    fill=GOLD,
                )
            return
        plan = self.preview.plan
        self.clock = plan.motion.clock if plan.motion else dynamics.timing(self.preview.pace, None)
        x, y, w, h = self.bounds()
        for j in range(5):
            t = j * 0.25
            graph.create_line(*self.xy(t, 0.0), *self.xy(t, 1.0), fill=GRID)
            graph.create_line(*self.xy(0.0, t), *self.xy(1.0, t), fill=GRID)
        graph.create_line(*self.xy(0.0, 0.0), *self.xy(1.0, 1.0), fill="#446378", dash=(3, 4))
        graph.create_text(x - 3, y + h + 1, anchor="ne", text="0", font=self.small, fill=DIM)
        graph.create_text(x + 1, 2, anchor="nw", text="Distance ↑", font=self.small, fill=DIM)
        graph.create_text(x + w, y + h + 2, anchor="ne", text="Time →", font=self.small, fill=DIM)
        graph.create_line(
            *[p for i in range(65) for p in self.xy(i / 64, self.clock.progress(i / 64))], fill=MINT, width=2
        )
        self.chart_handles = []
        handles = self.handles()
        for i, (a, b) in enumerate((handles[:2], handles[2:])):
            px, py = self.xy(a / 10000, b / 10000)
            self.chart_handles.append((px, py))
            color = (GOLD if i == 0 else BLUE) if self.mode.get() == MODE[2] else "#92abc3"
            graph.create_line(*self.xy(i, i), px, py, fill=color, width=1, dash=(3, 2))
            radius = max(8, round(8.5 * self.bar.factor))
            graph.create_oval(
                px - radius,
                py - radius,
                px + radius,
                py + radius,
                fill=color,
                outline=TEXT if i == self.selected else NAVY,
                width=2,
                tags="handle",
            )
            graph.create_text(px, py, text="AB"[i], font=self.small, fill=TILE, tags="handle")
        # Fit the entire projected trace, including an origin outside the selected region.
        path = plan.guide
        width = mini.winfo_width()
        height = mini.winfo_height()
        if min(width, height) < 50:
            return
        if self.view.get() != "Path":
            if layers:
                self.draw_layers(plan, width, height)
            else:
                self.draw_scope(plan, width, height)
            self.show_time()
            return
        W, H = plan.size
        points = plan.samples + path.samples
        lowx, highx = min(p[0] for p in points), max(p[0] for p in points)
        lowy, highy = min(p[1] for p in points), max(p[1] for p in points)
        zoom = min((width - 62) / max(W * 0.18, highx - lowx), (height - 55) / max(H * 0.18, highy - lowy))
        self.layout = ((width - (lowx + highx) * zoom) / 2, (height - (lowy + highy) * zoom) / 2, zoom)
        for j in range(1, 4):
            mini.create_line(width * j / 4, 0, width * j / 4, height, fill=GRID)
            mini.create_line(0, height * j / 4, width, height * j / 4, fill=GRID)
        if len(plan.samples) > 1 and plan.trace:
            mini.create_line(*[p for xy in plan.samples for p in self.local(xy)], fill="#8da6c2", dash=(3, 3))
        if len(path.samples) > 1:
            mini.create_line(*[p for xy in path.samples for p in self.local(xy)], fill=MINT, width=2)
        for i, stop in enumerate(path.stops):
            a, b = self.local(stop)
            mini.create_oval(a - 3, b - 3, a + 3, b + 3, fill=GOLD if i else TEXT, outline=NAVY)
        self.show_time()

    def local(self, pixel):
        x, y, unit = self.layout
        return x + pixel[0] * unit, y + pixel[1] * unit

    def show_time(self):
        if not self.preview or self.layout is None:
            return
        state = self.at if self.started is None else int(self.at * self.preview.ms * 0.024)
        key = (state, self.started is None)
        if key == self.cursor_key:
            return
        self.cursor_key = key
        plan = self.preview.plan
        t = self.at
        s = self.clock.progress(t)
        seconds = self.preview.ms / 1000
        speed, acc = self.clock.rates(t)
        self.play.configure(text="Play" if self.started is None else "Pause")
        self.reading.configure(text=f"{seconds*t:.2f} s   {s*100:.0f}%")
        self.speed.configure(
            text=f"Path   {speed*plan.length/seconds:.0f} px/s   {acc*plan.length/seconds**2:+.0f} px/s²"
        )
        self.freeze = True
        try:
            self.slider.set(t)
        finally:
            self.freeze = False
        graph = self.chart
        graph.delete("cursor")
        x, y = self.xy(t, s)
        graph.create_line(
            *self.xy(t, 0.0), x, y, *self.xy(0.0, s), fill="#cfe7ff", dash=(3, 3), tags="cursor"
        )
        look = min(0.075, 0.13 / max(1.0, speed))
        graph.create_line(
            *self.xy(max(0, t - look), max(0, s - speed * look)),
            *self.xy(min(1, t + look), min(1, s + speed * look)),
            fill=GOLD,
            width=2,
            tags="cursor",
        )
        graph.create_oval(x - 4, y - 4, x + 4, y + 4, fill="white", outline=NAVY, tags="cursor")
        graph.tag_raise("handle")
        mini = self.path
        mini.delete("cinder")
        if self.view.get() != "Path":
            if self.view.get() == "Layers":
                self.speed.configure(
                    text="Inputs before spring · px by " + ("distance" if self.by_distance.get() else "time")
                )
                self.layer_cursor(t, s)
                return
            z = self.scale_values(plan, t)
            a, b = self.graph_point(t, z)
            mini.create_line(a, 24, a, mini.winfo_height() - 12, fill=BLUE, dash=(2, 2), tags="cinder")
            mini.create_oval(a - 4, b - 4, a + 4, b + 4, fill=GOLD, outline=NAVY, tags="cinder")
            mini.create_text(
                mini.winfo_width() - 7,
                3,
                anchor="ne",
                text=f"{z:+.1f}",
                fill=GOLD,
                font=self.small,
                tags="cinder",
            )
            return
        point = plan.motion.point(plan, t, progress=s) if plan.motion else plan.at(s)
        a, b = self.local(point)
        draw_owl(mini, a, b, 0.5, self.bar.ink.board.expression, 0)
