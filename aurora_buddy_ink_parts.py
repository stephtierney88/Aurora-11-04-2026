"""The Windows Parts drawer drafts ordinary numbered Live Ink cues. It never sends them."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from aurora_buddy_ink_guide import next_id
from aurora_buddy_connection_panel import ConnectionPanel
from aurora_buddy_live_ink import read_line


class PartsPanel:
    def __init__(self, bar, small, button):
        self.bar = bar
        self.selected = ""
        self.scene = None
        self.refs = ()
        self.last = -1.
        self.buttons = {}
        self.fields = {}
        bg, dark = "#10233b", "#0a182b"
        self.frame = tk.Frame(bar.root, bg=dark)
        box = tk.Frame(self.frame, bg=bg)
        box.pack(fill="x", padx=bar.pad, pady=(0, bar.pad))

        def label(container, text, color="#bdd0e5", **kw):
            return tk.Label(container, text=text, fg=color, bg=bg, font=small, anchor="w", **kw)

        title = tk.Frame(box, bg=bg)
        title.pack(fill="x", padx=8, pady=(6, 2))
        label(title, "3D PARTS", bar.mint).pack(side="left")
        self.overview = label(title, "", width=1)
        self.overview.pack(side="left", fill="x", expand=True, padx=9)
        cue = button(title, "Draft cue", lambda: self.stage("cue"))
        cue.configure(font=small, padx=6, pady=3, disabledforeground="#8ca1b5")
        cue.pack(side="right")
        self.buttons["cue"] = cue
        label(title, "Send confirms.", "#ffda8a").pack(side="right", padx=6)
        body = tk.Frame(box, bg=bg)
        body.pack(fill="x", padx=7, pady=(3, 8))
        left = tk.Frame(body, bg=dark)
        left.pack(side="left", fill="both", expand=True, padx=(0, 6))
        self.list = tk.Listbox(left, bg=dark, fg="#e1eeff", selectbackground="#275b83",
                               selectforeground="white", font=small, width=22, height=8,
                               bd=0, activestyle="none", exportselection=False, highlightthickness=0)
        self.list.pack(side="left", fill="both", expand=True, padx=3, pady=3)
        scroll = tk.Scrollbar(left, orient="vertical", command=self.list.yview)
        scroll.pack(side="right", fill="y")
        self.list.configure(yscrollcommand=scroll.set)
        self.list.bind("<<ListboxSelect>>", self.choose)
        right = tk.Frame(body, bg=bg)
        right.pack(side="left", expand=True, fill="both")
        self.summary = label(right, "", bar.mint, width=1)
        self.summary.pack(fill="x", pady=(0, 4))

        def row(text):
            line = tk.Frame(right, bg=bg)
            line.pack(fill="x", pady=2)
            label(line, text, width=8).pack(side="left")
            return line

        def field(line, key, width, values=()):
            if values:
                widget = ttk.Combobox(line, values=values, state="readonly", width=width,
                                      exportselection=False, font=small)
            else:
                widget = tk.Entry(line, width=width, font=small, relief="flat", bd=0, fg=dark,
                                  bg="#eef7ff", disabledbackground="#203955")
            widget.pack(side="left", fill="x", expand=True, padx=(0, 4), ipady=1 if values else 3)
            self.fields[key] = widget
            return widget

        def action(line, key, text, accent=False):
            btn = button(line, text, lambda: self.stage(key), accent)
            btn.configure(font=small, padx=6, pady=3, disabledforeground="#8ca1b5")
            btn.pack(side="left", padx=(2, 0))
            self.buttons[key] = btn

        line = row("Axis")
        field(line, "axis", 3, ("x", "y", "z"))
        field(line, "space", 7, ("local", "parent"))
        label(line, "°/s  ").pack(side="left")
        field(line, "speed", 6)
        action(line, "motor", "Motor", True)
        action(line, "stop", "Hold")
        line = row("Turn °")
        field(line, "angle", 6)
        action(line, "turn", "Turn once")
        action(line, "unrig", "Reset part")
        line = row("Pivot")
        field(line, "mode", 7, ("center", "origin", "xyz")).bind("<<ComboboxSelected>>", self.pivot_mode)
        for axis in "xyz":
            field(line, axis, 5)
        action(line, "pivot", "Set pivot")
        line = row("Parent")
        field(line, "parent", 14, ("none",))
        action(line, "parent", "Set parent")
        self.origin = label(right, "", width=1)
        self.origin.pack(fill="x", pady=(5, 0))
        self.connections = ConnectionPanel(self, box, body, title, small, button)
        self.load(None, {})

    def close(self):
        self.connections.close()
        self.frame.pack_forget()
        self.scene = None
        self.selected = ""
        self.refs = ()
        self.list.delete(0, "end")
        self.load(None, {})

    def pivot_mode(self, *_):
        mode = self.fields["mode"].get()
        for i, key in enumerate("xyz"):
            field = self.fields[key]
            field.configure(state="normal")
            if mode != "xyz":
                field.delete(0, "end")
                field.insert(0, f"{self.center[i]:.1f}" if mode == "center" else "0")
                field.configure(state="disabled", disabledforeground="#afc5df")

    def load(self, item, parts):
        self.selected = item["ref"] if item else ""
        choices = ["none", *(p["ref"] for p in parts.values() if p["ref"] != self.selected)]
        self.fields["parent"].configure(values=choices)
        for field in self.fields.values():
            field.configure(state="readonly" if isinstance(field, ttk.Combobox) else "normal")
            if isinstance(field, ttk.Combobox):
                field.set("")
            else:
                field.delete(0, "end")
        for btn in self.buttons.values():
            btn.configure(state="normal" if item else "disabled")
        if not item:
            self.summary.configure(text="Select a solid or mesh layer.")
            self.origin.configure(text="Use Guide → Rig for a working example.")
            for field in self.fields.values():
                field.configure(state="disabled")
            return
        scene = self.bar.ink.model
        driven = next((b for b in scene.bindings if b.spec.target.rsplit(".", 1)[0] == item["ref"]), None) if scene else None
        self.buttons["motor"].configure(state="disabled" if driven else "normal")
        self.buttons["stop"].configure(state="normal" if item["speed"] or driven else "disabled")
        self.buttons["cue"].configure(state="normal" if item["visible"] else "disabled")
        self.buttons["unrig"].configure(state="normal" if item["configured"] else "disabled")
        vector = isinstance(item["axis"], tuple)
        self.fields["axis"].set("z" if vector else item["axis"])
        self.fields["space"].set(item["space"])
        self.fields["parent"].set(parts[item["parent"]]["ref"] if item["parent"] != "none" else "none")
        self.fields["speed"].insert(0, f"{item['speed']:.1f}" if vector else
                                    f"{item['speed']:g}" if item["configured"] else "45")
        self.fields["angle"].insert(0, "30")
        self.center = item["center"]
        pivot = item["pivot"]
        mode = "center" if pivot == "center" else "origin" if not any(pivot) else "xyz"
        self.fields["mode"].set(mode)
        if mode == "xyz":
            for key, val in zip("xyz", pivot):
                self.fields[key].insert(0, f"{val:.1f}")
        self.pivot_mode()
        center = ", ".join(f"{n:.1f}" for n in item["center"])
        self.origin.configure(text=(f"Link {driven.key} drives this joint. Hold releases it. See Links for Restore."
                                    if driven else f"Rest center   ( {center} )    ·    Hold stops this motor only"))

    def choose(self, _event=None):
        indices = self.list.curselection()
        if not indices or indices[0] >= len(self.refs):
            return
        if self.scene is not self.bar.ink.model:
            self.sync(True)
            return
        ref = self.refs[indices[0]]
        parts = self.bar.ink.part_status()["parts"]
        item = parts[ref.partition(".")[2]]
        self.load(item, parts)
        self.show_phase(item)

    def show_phase(self, item):
        if item:
            speed = f"{item['speed']:g}°/s" if item["speed"] else "held"
            axis = "ω " + " ".join(f"{v:g}" for v in item["axis"]) if isinstance(item["axis"], tuple) else item["axis"]
            extra = f"{axis}   {speed}   ·   Phase {item['phase']:.1f}°" if item["configured"] else "Original motion"
            self.summary.configure(text=f"{item['ref']}   ·   {extra}")

    def sync(self, force=False):
        self.connections.sync_shortcut()
        if not self.frame.winfo_manager():
            return
        ink = self.bar.ink
        now = ink.clock()
        changed = self.scene is not ink.model
        if not force and not changed and now - self.last < .12:
            return
        self.last = now
        self.connections.sync(force)
        status = ink.part_status()
        parts = status["parts"] if status else {}
        refs = tuple(p["ref"] for p in parts.values())
        item = parts[self.selected.partition(".")[2]] if self.selected in refs else None
        if changed or refs != self.refs or force:
            self.scene = ink.model
            if changed or refs != self.refs:
                self.refs = refs
                self.list.delete(0, "end")
                for name, p in parts.items():
                    parent = "  ←  " + p["parent"] if p["parent"] != "none" else ""
                    speed = f"   {p['speed']:+g}°/s" if p["speed"] else ""
                    self.list.insert("end", name + parent + speed + ("" if p["visible"] else "   hidden"))
                self.load(item, parts)
                if item:
                    index = refs.index(self.selected)
                    self.list.selection_set(index)
                    self.list.see(index)
            text = "Show a 3D scene to begin."
            if status:
                mode = "Paused" if status["paused"] else "Steady" if status["steady"] else "Live"
                text = f"{status['kind'].title()}   ·   {len(refs)} parts   ·   {mode}"
                if "assembly" in status:
                    text += f"   ·   Assembly {status['assembly']['speed']:.1f}°/s"
                if "trace" in status:
                    text += f"   ·   Trace {status['trace']['part']} / {status['trace']['plane']}"
            self.overview.configure(text=text)
        self.show_phase(item)

    def stage(self, action):
        """Only prepare a line. Keep stale references explicit and out of the delivery path."""
        bar = self.bar
        if bar.expired() or not bar.layer or not self.frame.winfo_manager() or not self.selected:
            return
        if self.scene is not bar.ink.model:
            self.sync(True)
            bar.feedback("The scene changed. Check the selection again.", True)
            return
        if action == "cue":
            bar.fill_cue(f"cue on {self.selected} -> pulse @gold", check_target=True)
            return
        f = {k: v.get().strip() for k, v in self.fields.items()}
        part = self.selected
        pivot = f["mode"] if f["mode"] != "xyz" else " ".join(f[k] for k in "xyz")
        bodies = {
            "motor": f"motor {part} {f['axis']} {f['speed']} {f['space']}",
            "stop": f"motor {part} stop",
            "turn": f"turn {part} {f['axis']} {f['angle']} {f['space']}",
            "pivot": f"pivot {part} {pivot}",
            "parent": f"parent {part} {f['parent']}",
            "unrig": f"unrig {part}",
        }
        try:
            # A numeric field is a single value, never a caption or more tokens.
            key = {"motor": "speed", "turn": "angle"}.get(action)
            numeric = [key] if key else list("xyz") if action == "pivot" and f["mode"] == "xyz" else []
            if any(len(f[k].split()) != 1 or "|" in f[k] for k in numeric):
                raise ValueError("Use one number per field.")
            if bar.auto_id.get() and not bar.pipe:
                draft = bar.draft(bodies[action])
                line = draft.line
            else:
                line = next_id(bar.ink.used) + " " + bodies[action]
                read_line(line)
        except ValueError as exc:
            bar.feedback(str(exc), True)
            return
        bar.line.set(line)
        bar.entry.focus_set()
        if bar.draft(line).state(bar.ink.used) == "duplicate":
            bar.feedback("Already sent   ·   Check the current pose. Fresh ID is for a deliberate repeat.", True)
        else:
            bar.feedback("Draft ready   ·   Check the part and values, then Send once.")
