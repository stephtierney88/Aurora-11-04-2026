"""Parts → Links. A local inspector and editor. Only Send commits a numbered command."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from weakref import ref

from aurora_buddy_bindings import ROUTE_INPUTS, OUTPUTS, describe, moment, prepare, visible_parts
from aurora_buddy_ink_guide import next_id
from aurora_buddy_live_ink import read_line

PANEL, BASE, MINT, GOLD, TEXT, DIM = "#10233b", "#0a182b", "#82f4d3", "#ffd280", "#eff8ff", "#bdd0e5"


class ConnectionPanel:
    """Show units and a candidate value before changing the operator's command line."""

    def __init__(self, parts, box, body, title, font, button):
        self.parts = parts
        self.bar = parts.bar
        self.body = body
        self.font = font
        self.factory = button
        self.opened = False
        self.frame = tk.Frame(box, bg=PANEL)
        self.tab = self.button(title, "Links…", self.toggle)
        self.tab.pack(side="left", padx=(0, 6), before=parts.overview)
        self.scene = None
        self.view = None
        self.keys = ()
        self.selected = ""
        self.busy = False
        self.fields = {}
        self.vars = {}
        self.buttons = {}
        self.shortcut_button = button(self.bar.head, "Links", self.shortcut, True)
        self.shortcut_label = None
        self.shortcut_model = None

    def shortcut(self):
        """Jump directly from the live readout. Opening the inspector never sends a cue."""
        bar = self.bar
        if bar.done or not bar.layer or not bar.ink.model or not bar.ink.model.bindings:
            return
        if bar.compact:
            bar.toggle_size()
        if not self.parts.frame.winfo_manager():
            bar.toggle_parts()
        if not self.opened:
            self.toggle()
        self.sync(True)
        bar.feedback("Draft restore resumes the previous motor. Draft unlink holds it. Send confirms.")

    def sync_shortcut(self):
        model = self.bar.ink.model
        rows = model.bindings if model and self.bar.layer else ()
        if not rows:
            if self.shortcut_label is not None:
                self.shortcut_button.pack_forget()
                self.shortcut_label = None
            self.shortcut_model = None
            return
        # A single direct link has constant configured rates for an immutable
        # model. Flight readouts stay live inside the drawer, off this hot path.
        if self.shortcut_model is not None and self.shortcut_model() is model:
            return
        self.shortcut_model = ref(model)
        caption = f"Links   ·   {len(rows)}"
        if len(rows) == 1 and rows[0].spec.source not in ROUTE_INPUTS:
            value = describe(model, moment(self.bar.ink))[0]
            if value["state"] == "linked":
                caption = f"Links   {value['input']:+.4g} → {value['value']:+.4g} °/s"
        if self.shortcut_label != caption:
            self.shortcut_button.configure(text=caption)
            if self.shortcut_label is None:
                self.shortcut_button.pack(side="right", after=self.bar.fold, padx=4)
            self.shortcut_label = caption

    def button(self, parent, title, action, accent=False):
        b = self.factory(parent, title, action, accent)
        b.configure(font=self.font, padx=6, pady=3, disabledforeground="#8ca1b5")
        return b

    def label(self, parent, title="", color=DIM, **options):
        return tk.Label(parent, bg=PANEL, fg=color, font=self.font, anchor="w", text=title, bd=0, **options)

    def build(self):
        if self.fields:
            return
        frame = self.frame
        frame.columnconfigure(0, weight=6, uniform="side")
        frame.columnconfigure(1, weight=5, uniform="side")
        left = tk.Frame(frame, bg=PANEL)
        right = tk.Frame(frame, bg=PANEL)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        self.label(left, "NEW LINK   ·   driver → follower", MINT).pack(fill="x", pady=(0, 3))

        def row():
            r = tk.Frame(left, bg=PANEL)
            r.pack(fill="x", pady=2)
            return r

        def field(parent, key, title, width, options=None):
            self.label(parent, title).pack(side="left", padx=(0, 4))
            v = self.vars[key] = tk.StringVar(master=frame)
            if options is not None:
                w = ttk.Combobox(
                    parent,
                    width=width,
                    textvariable=v,
                    font=self.font,
                    values=options,
                    state="readonly",
                    exportselection=False,
                )
            else:
                w = tk.Entry(
                    parent,
                    width=width,
                    bg="#eef7ff",
                    fg=BASE,
                    font=self.font,
                    textvariable=v,
                    relief="flat",
                    justify="center",
                    bd=0,
                )
            w.pack(side="left", fill="x", expand=True, padx=(0, 5), ipady=1 if options is not None else 3)
            self.fields[key] = w
            return w

        for key, label in (("source", "From  "), ("target", "To       ")):
            field(row(), key, label, 22, ())
        self.units = self.label(left, width=1, color=GOLD)
        self.units.pack(fill="x", pady=3)
        r = row()
        field(r, "gain", "Gain", 7)
        field(r, "bias", "Bias", 5)
        self.buttons["ratio"] = self.button(r, "−7/3", self.reverse)
        self.buttons["ratio"].pack(side="right")
        r = row()
        field(r, "low", "Low", 6)
        field(r, "high", "High", 6)
        r = row()
        field(r, "axis", "Axis", 5, ("keep", "x", "y", "z"))
        field(r, "space", "Space", 6, ("keep", "local", "parent"))
        self.hint = self.label(left, width=1, color=TEXT, justify="left")
        left.bind("<Configure>", lambda e: self.hint.configure(wraplength=max(100, e.width - 8)))
        self.hint.pack(fill="x", pady=(4, 0))
        self.buttons["link"] = self.button(left, "Draft link", lambda: self.draft("link"), True)
        self.buttons["link"].pack(anchor="w", pady=(6, 0))
        self.count = self.label(right, "CURRENT LINKS", MINT)
        self.count.pack(fill="x", pady=(0, 3))
        self.chooser = ttk.Combobox(right, width=1, font=self.font, state="readonly", exportselection=False)
        self.chooser.pack(fill="x", ipady=1, pady=2)
        self.chooser.bind("<<ComboboxSelected>>", self.choose)
        self.title = self.label(right, width=1, color=TEXT)
        self.title.pack(fill="x", pady=(5, 1))
        self.value = self.label(right, width=1, color=GOLD)
        self.value.pack(fill="x", pady=(2, 4))
        self.summary = self.label(right, width=1, color=DIM)
        self.summary.pack(fill="x", pady=(0, 2))
        self.prior = self.label(right, width=1, color=DIM)
        self.prior.pack(fill="x", pady=(0, 5))
        self.info = self.label(right, width=1, color=TEXT)
        self.info.pack(fill="x", pady=(3, 4))
        footer = tk.Frame(right, bg=PANEL)
        footer.pack(fill="x", pady=2)
        for key, title in (("unlink", "Draft unlink"), ("restore", "Draft restore")):
            b = self.buttons[key] = self.button(footer, title, lambda k=key: self.draft(k), key == "restore")
            b.pack(side="left", padx=(0, 5))
        self.label(right, "Draft first. Check the entry, then Send once.", GOLD).pack(fill="x", pady=(4, 0))
        for key, v in self.vars.items():
            v.trace_add("write", lambda *_, k=key: self.changed(k))

    def toggle(self):
        if self.opened:
            self.close()
        else:
            self.build()
            self.body.pack_forget()
            self.frame.pack(fill="x", padx=8, pady=(3, 8))
            self.tab.configure(text="Back to parts", bg="#176255")
            self.opened = True
            self.scene = self.view = None
            self.selected = ""
            self.sync(True)
        self.bar.position()

    def close(self):
        if not self.opened:
            return
        self.frame.pack_forget()
        self.body.pack(fill="x", padx=7, pady=(3, 8))
        self.tab.configure(text="Links…", bg="#234361")
        self.opened = False
        self.scene = self.view = None
        self.selected = ""
        self.keys = ()

    def reverse(self):
        self.vars["gain"].set("-7/3")

    def defaults(self):
        source = self.vars["source"].get()
        prop = ROUTE_INPUTS.get(source, ("", "speed", ""))[1]
        bound = OUTPUTS[prop][1]
        values = dict(
            gain={
                "next.speed": "1/2",
                "next.accel": "1/25",
                "next.offset_x": "1/2",
                "next.offset_y": "-1/2",
            }.get(source, "1"),
            bias="0",
            low=str(-bound),
            high=str(bound),
            axis="keep",
            space="keep",
        )
        for k, v in values.items():
            self.vars[k].set(v)

    def changed(self, key):
        if self.busy or not self.opened:
            return
        if key == "source":
            self.busy = True
            try:
                self.defaults()
                self.targets(preselect=True)
            finally:
                self.busy = False
        self.preview()

    def targets(self, preselect):
        v = self.vars
        src = v["source"].get()
        prop = ROUTE_INPUTS.get(src, ("", "speed", ""))[1]
        choices = [ref + "." + prop for ref in self.refs if src != ref + ".speed"]
        target = v["target"].get()
        self.fields["target"].configure(values=choices)
        if target not in choices:
            v["target"].set(choices[0] if choices and preselect else "")

    def body_line(self, action):
        if action != "link":
            if not self.selected or self.selected not in self.keys:
                raise ValueError("Choose a current link first.")
            return f"unlink {self.selected}" + (" restore" if action == "restore" else "")
        args = {k: v.get().strip() for k, v in self.vars.items()}
        if not args["target"] or not args["source"]:
            raise ValueError("Choose a current source and target.")
        if any(not value or any(x.isspace() or x in "|=" for x in value) for value in args.values()):
            raise ValueError("Give one value in each field.")
        src = args["source"]
        via = ROUTE_INPUTS.get(src, ("", "", ""))[2]
        line = f"link {src} {args['target']} gain={args['gain']} bias={args['bias']} clamp={args['low']},{args['high']}"
        if via:
            line += " via=" + via
        for key in ("axis", "space"):
            if args[key] != "keep":
                line += f" {key}={args[key]}"
        return line

    def preview(self):
        if not self.opened:
            return
        src = self.vars["source"].get()
        unit, prop, via = ROUTE_INPUTS.get(src, ("deg/s", "speed", "direct"))
        unit_out = OUTPUTS[prop][0]
        domain = {"next.speed": "≥ 0", "next.accel": "±", "next.offset_x": "±64", "next.offset_y": "±64"}.get(
            src, "±720"
        )
        self.units.configure(text=f"{domain} {unit}  →  ±{OUTPUTS[prop][1]} {unit_out}   ·   {via}")
        self.buttons["link"].configure(state="disabled")
        if not self.refs:
            self.hint.configure(text="Try Scenes → Examples → Rotor links.", fg=GOLD)
            return
        if not self.vars["target"].get() and len(self.refs) == 1:
            self.hint.configure(text="One part. Choose a next flight input above.", fg=GOLD)
            return
        try:
            ink = self.bar.ink
            cmd = read_line(next_id(ink.used) + " " + self.body_line("link"))
            proposed = prepare(ink, cmd)
            state = describe(proposed, moment(ink))[-1]
            if state["state"] == "waiting":
                if src in ROUTE_INPUTS:
                    example = {
                        "next.speed": 240,
                        "next.accel": -300,
                        "next.offset_x": 12,
                        "next.offset_y": 12,
                    }[src]
                    result = proposed.bindings[-1].edge().apply(example)
                    value = f"Example   {example} {unit}  →  {float(result):+.4g} {unit_out}   ·   One flight"
                else:
                    value = "This driver is waiting for the next route."
            else:
                value = self.readout(state)
            self.hint.configure(text=value, fg=MINT)
            self.buttons["link"].configure(state="normal")
        except ValueError as e:
            self.hint.configure(text=str(e), fg=GOLD)

    @staticmethod
    def readout(state):
        flag = "  ·  limited" if state["clamped"] else ""
        return f"{state['input']:+.5g} {state['input_unit']}  →  {state['value']:+.5g} {state['unit']}" + flag

    def choose(self, _=None):
        i = self.chooser.current()
        if 0 <= i < len(self.keys):
            self.selected = self.keys[i]
            self.sync(True)

    def sync(self, force=False):
        if not self.opened:
            return
        ink = self.bar.ink
        rows = describe(ink.model, moment(ink), ink.board.reduced)
        refs = visible_parts(ink)
        stamp = (ink.link.generation, ink.link.viewport, ink.region, refs)
        changed = self.scene is not ink.model or self.view != stamp
        if changed:
            fresh = self.view is None
            self.scene = ink.model
            self.view = stamp
            self.refs = refs
            self.busy = True
            try:
                names = [ref + ".speed" for ref in refs]
                names.extend(ROUTE_INPUTS)
                self.fields["source"].configure(values=names)
                if fresh:
                    source = self.parts.selected if self.parts.selected in refs else next(iter(refs), "")
                    self.vars["source"].set(source + ".speed" if source and len(refs) > 1 else "next.speed")
                    self.vars["target"].set("")
                    self.defaults()
                elif self.vars["source"].get() not in names:
                    self.vars["source"].set("")
                self.targets(preselect=fresh)
                keys = tuple(v["id"] for v in rows)
                if keys != self.keys:
                    added = [k for k in keys if k not in self.keys]
                    self.selected = added[-1] if added else self.selected if self.selected in keys else ""
                    self.keys = keys
                choices = [f"{v['id']}    ·   {v['target']}" for v in rows]
                self.chooser.configure(values=choices, state="readonly" if choices else "disabled")
                if self.selected in keys:
                    self.chooser.current(keys.index(self.selected))
                else:
                    self.chooser.set("Choose a link" if choices else "No link selected")
            finally:
                self.busy = False
        if changed or force:
            self.preview()
        self.count.configure(text=f"CURRENT LINKS   ·   {len(rows)}/12")
        item = next((v for v in rows if v["id"] == self.selected), None)
        for name in ("unlink", "restore"):
            self.buttons[name].configure(state="normal" if item else "disabled")
        if item is None:
            self.title.configure(text="Choose an active link." if rows else "Each joint accepts one driver.")
            self.value.configure(text="Input × gain + bias, then apply limits.")
            self.summary.configure(text="A negative gain reverses rotation.")
            self.prior.configure(text="Unlink holds the current pose.")
            self.info.configure(text="Restore resumes the previous motor.")
            return
        self.title.configure(text="From   " + item["source"])
        self.value.configure(
            text=self.readout(item) if item["input"] is not None else "Waiting for the next flight"
        )
        self.summary.configure(
            text=f"× {item['gain']}   {item['bias']:+g}   ·   [{item['clamp'][0]:g}, {item['clamp'][1]:g}] {item['unit']}"
        )
        axis = item["axis"] if isinstance(item["axis"], str) else "vector"
        state = "Steady" if item["steady"] else "Paused" if item["paused"] else item["state"].title()
        self.prior.configure(text=f"{state}   ·   {axis}   /   {item['space']}")
        self.info.configure(text=f"Restore   →   {item['previous_speed']:+g} °/s")

    def draft(self, action):
        bar = self.bar
        if not self.opened or not bar.layer or bar.expired() or not self.parts.frame.winfo_manager():
            return
        ink = bar.ink
        if self.scene is not ink.model or self.view[:3] != (
            ink.link.generation,
            ink.link.viewport,
            ink.region,
        ):
            self.sync(True)
            bar.feedback("Scene changed. Review the current parts and links.", True)
            return
        try:
            body = self.body_line(action)
            if bar.auto_id.get() and not bar.pipe:
                draft = bar.draft(body)
            else:
                draft = bar.draft(next_id(ink.used) + " " + body)
            if draft.state(ink.used) == "new":
                prepare(ink, draft.cmd)
        except ValueError as exc:
            bar.feedback(str(exc), True)
            return
        bar.line.set(draft.line)
        bar.entry.focus_set()
        if draft.state(ink.used) == "duplicate":
            bar.feedback("Already sent. Choose Fresh ID only for an intentional new connection.", True)
        else:
            bar.feedback("Draft ready. Review it, then press Send once.")
