"""Local selection and editing controls inside the existing Live Ink bar."""

from __future__ import annotations

import math
import tkinter as tk

from aurora_avatar_markup import COLORS
from aurora_buddy_ink_follow import FollowControls
from aurora_buddy_ink_guide import next_id
from aurora_buddy_ink_map import InkMap


class MarkEditor:
    """Select an exact revision. An old selection must never follow a list index."""

    def __init__(self, bar, small, button):
        self.bar = bar
        self.current = None
        self.rows = []
        self.last_sync = -1.
        self.values = {}
        self.inputs = {}
        self.palette = {}
        self.color = ""
        dark, panel = "#0a182b", "#10233b"
        self.frame = tk.Frame(bar.root, bg=dark)
        page = tk.Frame(self.frame, bg=panel)
        page.pack(padx=bar.pad, pady=(0, bar.pad), fill="both", expand=True)
        left = tk.Frame(page, bg=panel)
        left.pack(side="left", fill="both", expand=True, padx=(6, 3), pady=6)
        right = tk.Frame(page, bg=panel)
        right.pack(side="right", fill="both", expand=True, padx=(3, 6), pady=6)

        def title(parent, text):
            return tk.Label(parent, text=text, bg=panel, fg="#b6d4ec", font=small, anchor="w")

        def action(parent, text, fn, accent=False):
            b = button(parent, text, fn, accent)
            b.configure(font=small, padx=6, pady=3, disabledforeground="#889caf")
            b.pack(side="left", padx=(3, 0))
            return b

        def input_box(parent, width):
            return tk.Entry(parent, width=width, font=small, relief="flat", bd=0,
                            fg=dark, bg="#eef7ff", disabledbackground="#182e47",
                            disabledforeground="#a6bdd1", highlightthickness=1,
                            highlightbackground="#234361", highlightcolor=bar.mint)

        search = tk.Frame(left, bg=panel)
        search.pack(fill="x", pady=(0, 4))
        title(search, "ID").pack(side="left", padx=(0, 4))
        self.query = input_box(search, 12)
        self.query.pack(side="left", fill="x", expand=True, ipady=3)
        self.query.bind("<Return>", self.find)
        action(search, "Find", self.find)
        self.mode = action(search, "Map", self.toggle_map)
        self.mode.configure(width=4)
        self.cue = action(search, "Draft cue", self.stage_cue)
        self.browser = tk.Frame(left, bg=dark)
        self.browser.pack(fill="both", expand=True)
        self.list = tk.Listbox(
            self.browser, height=8, width=24, font=small, relief="flat", bd=0, activestyle="none",
            exportselection=False, highlightthickness=1, highlightbackground="#234361",
            bg=dark, fg="#deeffe", selectbackground="#235883", selectforeground="white",
        )
        self.list.pack(side="left", fill="both", expand=True)
        scroll = tk.Scrollbar(self.browser, orient="vertical", command=self.list.yview)
        scroll.pack(side="right", fill="y")
        self.list.configure(yscrollcommand=scroll.set)
        self.list.bind("<<ListboxSelect>>", self.choose)
        self.map = InkMap(left, self, self.list.winfo_reqwidth() + scroll.winfo_reqwidth(),
                          self.list.winfo_reqheight())

        self.summary = title(right, "")
        self.summary.configure(fg=bar.mint, width=1, anchor="w")
        self.summary.pack(fill="x", pady=(0, 2))
        for row in (
            (("x", "X %"), ("y", "Y %"), ("scale", "Scale %")),
            (("width", "Stroke"), ("size", "Size"), ("angle", "Angle"), ("gap", "Gap")),
        ):
            line = tk.Frame(right, bg=panel)
            line.pack(fill="x", pady=2)
            for key, label in row:
                title(line, label).pack(side="left", padx=(1, 2))
                box = input_box(line, 5)
                box.pack(side="left", fill="x", expand=True, ipady=3, padx=(0, 3))
                box.bind("<KeyRelease>", self.map.redraw)
                self.inputs[key] = box
        swatches = tk.Frame(right, bg=panel)
        swatches.pack(fill="x", pady=3)
        title(swatches, "Color").pack(side="left", padx=(0, 3))
        for name, color in COLORS.items():
            chip = tk.Button(
                swatches, bg=color, activebackground=color, bd=0, highlightthickness=0,
                fg="white" if name in ("Ink", "Violet", "Red") else dark, font=small,
                width=2, padx=1, pady=0, cursor="hand2", relief="flat",
                command=lambda value=name: self.tint(value),
            )
            chip.pack(side="left", padx=1, expand=True, fill="x")
            self.palette[name] = chip
        line = tk.Frame(right, bg=panel)
        line.pack(fill="x", pady=2)
        title(line, "Label").pack(side="left", padx=(0, 4))
        self.inputs["text"] = input_box(line, 12)
        self.inputs["text"].pack(side="left", fill="x", expand=True, ipady=3)
        actions = tk.Frame(right, bg=panel)
        actions.pack(fill="x", pady=(4, 0))
        self.apply = action(actions, "Apply", lambda: self.submit("edit"), True)
        self.reset = action(actions, "Reset", self.reload)
        self.remove = action(actions, "Remove", lambda: self.submit("remove"))
        self.restore = action(actions, "Restore", lambda: self.submit("restore"))
        self.follow = FollowControls(self, small, button)
        self.clear_selection()

    def toggle_map(self):
        if self.map.winfo_manager():
            self.map.reset()
            self.map.pack_forget()
            self.browser.pack(fill="both", expand=True)
            self.mode.configure(text="Map")
        else:
            self.browser.pack_forget()
            self.map.pack(fill="both", expand=True)
            self.mode.configure(text="List")
            self.bar.feedback("Drag a dot to move or its square to resize. Apply sends the change.")
            self.sync(True)
            self.map.redraw()

    def tint(self, name):
        self.color = name
        for value, chip in self.palette.items():
            chip.configure(text="✓" if name == value else "",
                           state="normal" if name else "disabled")
        if self.map.winfo_manager():
            self.map.redraw()

    def fill(self, fields):
        self.values = fields
        for name, box in self.inputs.items():
            box.configure(state="normal")
            box.delete(0, "end")
            if name in fields:
                box.insert(0, fields[name])
            else:
                box.configure(state="disabled")
        self.tint(fields.get("color", ""))

    def clear_selection(self, reason="Select a drawing or find its ID."):
        self.map.release()
        self.current = None
        self.list.selection_clear(0, "end")
        self.fill({})
        for button in (self.apply, self.reset, self.remove, self.restore, self.cue):
            button.configure(state="disabled")
        self.follow.update_buttons()
        self.summary.configure(text=reason)

    def close(self):
        self.frame.pack_forget()
        if self.map.winfo_manager():
            self.toggle_map()
        self.clear_selection()
        self.query.delete(0, "end")
        self.list.delete(0, "end")
        self.rows = []
        self.follow.reset()

    def sync(self, force=False):
        if not self.frame.winfo_manager():
            return
        now = self.bar.ink.clock()
        if not force and now - self.last_sync < .2:
            return
        self.last_sync = now
        rows = self.bar.ink.mark_status() if self.bar.layer else []
        if rows != self.rows:
            self.rows = rows
            self.list.delete(0, "end")
            for row in rows:
                flag = "" if row["state"] == "visible" else "  ·  " + row["state"]
                if row.get("attached_to") and not flag:
                    flag = " → " + row["attached_to"]
                elif row.get("window") and not flag:
                    flag = " → Window"
                self.list.insert("end", f'{row["ref"]}   {row["tool"]}{flag}   /   {row["layer"]}')
                if row["state"] != "visible":
                    self.list.itemconfigure("end", fg="#fbd48a" if row["state"] == "removed" else "#a9bbd0")
            if self.current and self.current not in rows:
                self.clear_selection("Changed or expired. Select again.")
            elif self.current:
                self.list.selection_set(rows.index(self.current))
            self.map.redraw()
        elif self.map.winfo_manager() and not self.map.grabbed:
            self.map.redraw()
        self.follow.sync()
        if rows and not self.current and self.summary.cget("text") in ("Draw a mark first.", "Select Show first."):
            self.summary.configure(text="Select a drawing or find its ID.")
        if self.current:
            row = self.current
            keys = self.bar.ink.groups[row["id"]]
            until = min(m.expires for m in self.bar.ink.board.suggestions if m.cue_id in keys)
            self.summary.configure(text=f'{row["ref"]}  ·  {row["tool"]}  ·  {row["state"]}'
                                        f'  ·  {max(0, math.ceil(until - now))}s')
        elif not rows:
            self.summary.configure(text="Draw a mark first." if self.bar.layer else "Select Show first.")

    def choose(self, _event=None):
        chosen = self.list.curselection()
        if chosen and chosen[0] < len(self.rows):
            self.select(self.rows[chosen[0]]["ref"])

    def find(self, _event=None):
        self.select(self.query.get().strip())
        return "break"

    def reload(self):
        if self.current:
            self.select(self.current["ref"])

    def select(self, reference):
        """An explicit pick is the only way to acquire a different drawing."""
        self.sync(True)
        self.clear_selection()
        for i, row in enumerate(self.rows):
            if reference in (row["id"], row["ref"]):
                self.current = row
                self.list.selection_set(i)
                self.list.see(i)
                self.query.delete(0, "end")
                self.query.insert(0, row["id"])
                if row["state"] in ("visible", "locked"):
                    self.cue.configure(state="normal")
                if row["state"] == "visible":
                    values = {k: str(row[k]) for k in ("width", "size", "angle", "gap", "color") if k in row}
                    if "window" not in row:
                        values["scale"] = "100"
                    if "attached_to" not in row and "window" not in row:
                        values.update(x=f'{row["center"][0]:g}', y=f'{row["center"][1]:g}')
                    if row["tool"] == "label":
                        key = self.bar.ink.groups[row["id"]][0]
                        values["text"] = self.bar.ink.board.labels[key]
                    self.fill(values)
                    for b in (self.apply, self.reset, self.remove):
                        b.configure(state="normal")
                elif row["state"] == "removed":
                    self.restore.configure(state="normal")
                elif row["state"] == "lost":
                    self.remove.configure(state="normal")
                self.sync(True)
                return
        self.summary.configure(text="No exact match. Select a current ID.")

    def stage_cue(self):
        if self.current and self.frame.winfo_manager():
            ref = self.current["ref"]
            self.bar.fill_cue(f"cue on {ref} -> pulse @gold", check_target=True)

    def command(self, action):
        """Submit only changed fields, so a text edit never rounds the existing anchor."""
        row = self.current
        if not row or self.query.get().strip() != row["id"]:
            raise ValueError("Select a drawing or use Find first.")
        ref = row["ref"]
        if action != "edit":
            return f"{action} {ref}"
        delta = {}
        for name, box in self.inputs.items():
            if name not in self.values:
                continue
            value = box.get().strip()
            if not value or (name != "text" and ("|" in value or len(value.split()) != 1)):
                raise ValueError(f"Check the {name} field.")
            if value != self.values[name]:
                delta[name] = value
        if "x" in delta or "y" in delta:
            delta.setdefault("x", self.values["x"])
            delta.setdefault("y", self.values["y"])
        text = delta.pop("text", "")
        parts = [f"{k}={v}" for k, v in delta.items()]
        if self.color and self.color != row.get("color"):
            parts.append("@" + self.color)
        if text:
            parts.append("| " + text)
        if not parts:
            raise ValueError("Nothing changed. No edit sent.")
        return " ".join(["edit", ref, *parts])

    def submit(self, action):
        bar = self.bar
        if bar.expired() or not bar.layer or not self.frame.winfo_manager():
            return
        try:
            row = self.current
            body = self.command(action)
        except ValueError as exc:
            bar.feedback(str(exc), True)
            return
        # Do not reuse the row number or look up a newer revision at dispatch.
        bar.playlist = bar.replay_start = None
        receipt = bar.issue(next_id(bar.ink.used) + " " + body)
        if receipt == "accepted" and bar.layer:
            self.select(f'{row["id"]}@{row["revision"] + 1}')
        else:
            self.sync(True)
