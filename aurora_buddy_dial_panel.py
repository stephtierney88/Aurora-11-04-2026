"""A temporary, keyboard-accessible control in the owning Live Ink strip."""

from __future__ import annotations

import tkinter as tk

from aurora_buddy_dial import MAX_RPM
from aurora_buddy_gears import MAX_TEETH, MIN_TEETH, SIDES
from aurora_buddy_ink_guide import next_id


class DialPanel:
    """Only the strip takes input. A drag owns the revision seen on press."""

    def __init__(self, bar, small, button):
        self.bar = bar
        self.drag = self.shown = self.held = None
        self.actions = {}
        self.pad = max(10, bar.pad)
        self.fan = len(bar.ink.mesh_parts) == 1
        self.start = button(bar.strip, "Rotor dial" if self.fan else "Orbit dial", self.open)
        self.start.configure(font=small, padx=6, pady=2)
        self.start.pack(side="left", before=bar.hud, padx=(3, 0))
        self.gears_button = button(bar.strip, "Gears", lambda: self.open("gears"))
        self.gears_button.configure(font=small, padx=6, pady=2)
        self.gears_button.pack(side="left", before=bar.hud, padx=(3, 0))
        self.frame = f = tk.Frame(bar.root, bg="#102840", highlightbackground="#437387",
                                  highlightthickness=1)
        header = tk.Frame(f, bg=f["bg"])
        header.pack(fill="x", padx=self.pad, pady=(4, 0))
        self.name = tk.Label(header, font=bar.font, bg=f["bg"], fg=bar.mint, anchor="w", width=1)
        self.name.pack(side="left", fill="x", expand=True)
        self.buttons = {}
        for action, title in (("toggle", "Pause"), ("reset", "Reset"), ("dismiss", "Dismiss")):
            item = button(header, title, None)
            item.configure(font=small, pady=2, padx=7, width=7)
            item.pack(side="left", padx=(4, 0))
            self.bind_button(item)
            self.buttons[action] = item
        self.rail = tk.Canvas(f, bg=f["bg"], height=round(29*bar.factor), width=round(436*bar.factor),
                              highlightthickness=1, highlightbackground=f["bg"], highlightcolor=bar.mint,
                              takefocus=True, cursor="sb_h_double_arrow")
        self.rail.pack(fill="x", padx=5)
        self.note = tk.Label(f, font=small, anchor="w", width=1, bg=f["bg"], fg="#c0d6eb")
        self.note.pack(fill="x", padx=self.pad, pady=(0, 4))
        self.gear_row = tk.Frame(f, bg=f["bg"])
        self.counts = {}
        self.gear_actions = {}

        def gear_button(key, label, accent=False):
            btn = button(self.gear_row, label, None, accent)
            btn.configure(font=small, padx=6, pady=3, disabledforeground="#7f95aa")
            btn.pack(side="left", padx=2)
            self.bind_button(btn)
            self.gear_actions[key] = btn

        for side in SIDES:
            gear_button(side+"-", "−")
            self.counts[side] = tk.Label(self.gear_row, font=small, fg=bar.mint if side == "a" else "#ffd48b",
                                         bg=f["bg"], width=5)
            self.counts[side].pack(side="left")
            gear_button(side+"+", "+")
        gear_button("swap", "Swap teeth")
        gear_button("link", "Unlink", True)
        self.rail.bind("<Configure>", self.paint)
        self.rail.bind("<ButtonPress-1>", self.press)
        self.rail.bind("<B1-Motion>", self.motion)
        self.rail.bind("<ButtonRelease-1>", self.release)
        self.rail.bind("<FocusOut>", self.cancel)
        self.rail.bind("<Unmap>", self.cancel)
        self.rail.bind("<ButtonPress-3>", self.cancel)
        self.rail.bind("<KeyPress>", self.key)

    def bind_button(self, button):
        """A button can change meaning during a press. Bind Tcl callbacks only once."""
        button.configure(command=lambda: self.invoke(button))
        button.bind("<ButtonPress-1>", self.hold, add="+")
        button.bind("<ButtonRelease-1>", self.released, add="+")

    def hold(self, event):
        self.held = event.widget, self.shown

    def released(self, _event):
        # Tk invokes on release in the Button class binding, after the widget binding.
        # A release outside, or on a newly disabled button, has no invocation.
        if self.held is not None:
            self.bar.root.after_idle(self.forget_press, self.held)

    def forget_press(self, press):
        if self.held is press:
            self.held = None

    def invoke(self, button):
        if self.held is not None:
            pressed, owner = self.held
            if pressed is not button:
                return
            self.held = None
            if owner is not self.shown:
                return
        if button in self.actions:
            self.send(self.shown, self.actions[button])

    def open(self, kind=None):
        bar = self.bar
        if bar.stopping() or not bar.layer:
            bar.feedback("Choose Show first.", True)
            return
        if bar.ink.dial is None:
            kind = kind or ("rotor" if self.fan else "orbit")
            bar.issue(f"{next_id(bar.ink.used)} dial {kind}")

    def sync_gears(self, owner):
        if not owner or owner.kind != "gears":
            self.gear_row.pack_forget()
            return
        if not self.gear_row.winfo_manager():
            self.gear_row.pack(pady=(0, 6))

        def control(key, action, title=None, enabled=True):
            item = self.gear_actions[key]
            if title is not None:
                item.configure(text=title)
            item.configure(state="normal" if enabled else "disabled")
            if enabled:
                self.actions[item] = action

        a, b = owner.a, owner.b
        present = bool(a.born and b.born)
        for side in SIDES:
            gear = owner.gear(side)
            count = str(gear.teeth) if gear.born else "–"
            self.counts[side].configure(text=f"{side.upper()} {count}")
            for delta, suffix in ((-1, "-"), (1, "+")):
                left, right = (a.teeth+delta, b.teeth) if side == "a" else (a.teeth, b.teeth+delta)
                control(side+suffix, f"teeth {left} {right}",
                        enabled=present and MIN_TEETH <= gear.teeth+delta <= MAX_TEETH)
        src, dst = owner.selected, owner.other
        if owner.link:
            control("swap", f"teeth {b.teeth} {a.teeth}", "Swap teeth", a.teeth != b.teeth)
            control("link", "unlink", "Unlink")
        elif present:
            control("swap", f"select {dst}", f"Control {dst.upper()}")
            control("link", f"link {src}.rpm {dst}.rpm", f"Link {src.upper()} → {dst.upper()}")
        else:
            control("swap", "", "Unlinked", False)
            control("link", f"restore {dst}", f"Restore {dst.upper()}")

    def sync(self):
        bar = self.bar
        active = bar.ink.dial
        if self.drag and not self.current(self.drag):
            self.cancel()
        if self.shown is active:
            return
        opening = self.shown is None
        self.shown = active
        self.actions.clear()
        self.sync_gears(active)
        self.gears_button.configure(state="disabled" if active else "normal")
        if active is None:
            self.cancel()
            self.frame.pack_forget()
            self.start.configure(state="normal")
        else:
            if opening:
                self.frame.pack(after=bar.head, fill="x", padx=bar.pad, pady=(1, 4))
                self.start.configure(state="disabled")
            for action, btn in self.buttons.items():
                if action == "toggle":
                    action = "play" if active.paused else "pause"
                    btn.configure(text=action.title())
                self.actions[btn] = action
            self.paint()
        if (opening or not active) and bar.layer and not bar.done:
            bar.position()

    def current(self, owner):
        bar = self.bar
        return bool(owner is not None and bar.layer and not bar.done and bar.ink.dial is owner
                    and bar.ink.link.generation == owner.generation and bar.ink.board.listening
                    and bar.layer.user.GetForegroundWindow() == bar.layer.controller)

    def send(self, owner, action):
        bar = self.bar
        self.cancel()
        if bar.stopping() or not self.current(owner):
            return
        # A full ledger may never trap the operator. Hide and Exit are independent too.
        if action == "dismiss" and len(bar.ink.used) >= 320:
            bar.ink.retire_dial()
            if bar.worker:
                bar.cancel_view()
                bar.worker.discard()
            self.sync()
            bar.feedback("Dial closed. This session is full.")
            return
        bar.issue(f"{next_id(bar.ink.used)} dial {owner.ref} {action}")

    def extent(self):
        return max(1, self.rail.winfo_width()-2*self.pad)

    def value(self, x):
        t = min(1., max(0., (x-self.pad)/self.extent()))
        return round(MAX_RPM * (2*t-1))

    def press(self, event):
        if self.bar.stopping() or not self.current(self.shown):
            return
        self.rail.focus_set()
        self.drag = self.shown
        self.motion(event)

    def motion(self, event):
        if not self.current(self.drag) or self.bar.stopping():
            self.cancel()
            return
        self.bar.ink.dial_preview = self.value(event.x)
        self.paint()

    def release(self, event):
        owner = self.drag
        if owner is None:
            return
        if not 0 <= event.y < self.rail.winfo_height():
            self.cancel()
            return
        self.send(owner, f"rate {self.value(event.x)}")

    def cancel(self, _event=None):
        if self.drag is not None:
            self.drag = self.bar.ink.dial_preview = None
            self.paint()

    def key(self, event):
        owner = self.shown
        if not owner:
            return
        delta = 10 if event.state & 1 else 1
        values = {"Left": owner.rpm-delta, "Right": owner.rpm+delta, "Home": -MAX_RPM,
                  "End": MAX_RPM, "0": 0}
        if event.keysym in values:
            speed = max(-MAX_RPM, min(MAX_RPM, values[event.keysym]))
            self.send(owner, f"rate {speed}")
            return "break"
        if event.keysym == "space":
            self.send(owner, "play" if owner.paused else "pause")
            return "break"

    def paint(self, _event=None):
        dial = self.shown
        if dial is None:
            return
        rail, ink = self.rail, self.bar.ink
        rail.delete("all")
        preview = ink.dial_preview is not None
        color = "#ffd48b" if preview else self.bar.mint
        speed = ink.dial_preview if preview else dial.rpm
        name = "Gear " + dial.selected.upper() if dial.kind == "gears" else dial.kind.title()
        self.name.configure(text=f"{name}    {speed} RPM    ·    {dial.ref}", fg=color)
        self.note.configure(text=("Preview   ·   Release on the rail to apply. Move above it to cancel."
                                  if preview else f"−120 to 120 RPM    ·    Default {dial.initial}    ·    ← → adjust    ·    Shift ×10"))
        if dial.kind == "gears":
            if preview:
                hint = "Preview only. Release on the rail to commit."
            elif dial.link:
                hint = f"{dial.selected.upper()} drives {dial.other.upper()}   ·   ± changes teeth    ·    Arrows adjust RPM"
            else:
                hint = f"Independent   ·   The slider controls {dial.selected.upper()} only."
            self.note.configure(text=hint)
        start = self.pad
        end = start + self.extent()
        mid = (start+end)/2
        y = rail.winfo_height()/2
        unit = self.bar.factor
        rail.create_line(start, y, end, y, width=4*unit, fill="#395872", capstyle="round")
        for step in range(9):
            x = start + step*(end-start)/8
            h = (7 if step == 4 else 3)*unit
            rail.create_line(x, y-h, x, y+h, width=1, fill="#81a8c6")
        x = mid + speed/MAX_RPM*(end-mid)
        rail.create_line(mid, y, x, y, width=4*unit, fill=color, capstyle="round")
        radius = 7*unit
        rail.create_oval(x-radius, y-radius, x+radius, y+radius, fill=color, outline="#062033", width=2)
