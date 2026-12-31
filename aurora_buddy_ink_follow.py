"""Local controls for following a drawing or a part. These only issue normal Live Ink lines."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from aurora_avatar_motion import ANCHORS
from aurora_buddy_ink_links import MAX_WATCH, WatchSet
from aurora_buddy_ink_guide import next_id


class FollowControls:
    def __init__(self, editor, small, button):
        self.editor = editor
        self.options = ()
        self.target = tk.StringVar(editor.frame)
        self.anchor = tk.StringVar(editor.frame, "center")
        self.keep = tk.BooleanVar(editor.frame)
        self.seconds = tk.StringVar(editor.frame, "1.2")
        self.buttons = {}
        bg = "#10233b"

        def line():
            row = tk.Frame(editor.frame, bg=bg)
            row.pack(fill="x", padx=editor.bar.pad, pady=(0, 2))
            return row

        def label(row, text):
            field = tk.Label(row, text=text, bg=bg, fg="#b6d4ec", font=small, anchor="w")
            field.pack(side="left", padx=4)
            return field

        def action(row, key, title):
            widget = button(row, title, lambda: self.send(key))
            widget.configure(font=small, padx=6, pady=3, disabledforeground="#899eb3", state="disabled")
            widget.pack(side="left", padx=(0, 3))
            self.buttons[key] = widget

        top = line()
        label(top, "Target")
        self.choices = ttk.Combobox(top, state="readonly", width=14, font=small,
                                    textvariable=self.target, exportselection=False)
        self.choices.pack(side="left", padx=(0, 4), fill="x", expand=True)
        self.anchors = ttk.Combobox(top, state="readonly", width=7, textvariable=self.anchor,
                                    values=ANCHORS, font=small, exportselection=False)
        self.anchors.pack(side="left", padx=(0, 3))
        tk.Checkbutton(top, text="Keep gap", bg=bg, fg=editor.bar.mint, selectcolor="#164c62",
                       activebackground=bg, activeforeground="white", font=small,
                       variable=self.keep, bd=0).pack(side="left", padx=(0, 3))
        for key, text in (("attach", "Attach"), ("detach", "Detach"), ("look_at", "Watch"),
                          ("orbit", "Orbit")):
            action(top, key, text)
        lower = line()
        label(lower, "Travel")
        tk.Entry(lower, textvariable=self.seconds, width=5, font=small, bd=0, bg="#eef7ff",
                 fg=bg).pack(side="left", ipady=3)
        label(lower, "s")
        action(lower, "slide", "Slide to X / Y")
        action(lower, "release_gaze", "Free gaze")
        action(lower, "stop_motion", "Stop flight")
        self.state = label(lower, "")
        self.state.configure(width=1)
        self.state.pack_configure(fill="x", expand=True)
        group = line()
        label(group, "Gaze set")
        self.members = ()
        action(group, "pick", "Add target")
        action(group, "look_set", "Watch set")
        action(group, "reset_set", "Clear list")
        self.group_info = label(group, "Choose 2–8 targets")
        self.group_info.configure(width=1)
        self.group_info.pack_configure(fill="x", expand=True)
        self.target.trace_add("write", self.update_buttons)

    def reset(self):
        self.members = ()
        self.options = ()
        self.choices.configure(values=())
        self.target.set("")
        self.anchor.set("center")
        self.keep.set(False)
        self.state.configure(text="")

    def sync(self):
        bar = self.editor.bar
        ink = bar.ink
        options = tuple(row["ref"] for row in self.editor.rows
                        if ink.board.layers.visible(row["id"])) + tuple(ink.links.targets())
        if options != self.options:
            self.options = options
            if not set(self.members).issubset(options):
                self.members = ()
                bar.feedback("A target changed. Choose the set again. Active locks use their original identities.")
            self.choices.configure(values=options)
            if self.target.get() and self.target.get() not in options:
                self.target.set("")
        self.update_buttons()
        current = self.editor.current
        if current and current["state"] == "lost":
            text = "Lost · Detach to recover"
        elif current and current.get("window"):
            text = "Window · Detach to keep here"
        elif current and current.get("attached_to"):
            text = "Follows " + current["attached_to"]
        elif ink.links.slides:
            text = "Sliding · " + ", ".join(ink.links.slides)
        elif ink.board.motion.watch:
            gaze = ink.links.status()["gaze"]
            text = "Watching " + gaze if gaze else "Fixed gaze"
        else:
            text = "Choose a target to follow"
        if self.state.cget("text") != text:
            self.state.configure(text=text)

    def update_buttons(self, *_):
        selected = self.editor.current
        bar = self.editor.bar
        target = self.target.get()
        valid = target in self.options
        editable = selected and selected["state"] in ("visible", "lost")
        linked = editable and ("attached_to" in selected or "window" in selected or selected["state"] == "lost")
        if "." in target:
            self.anchor.set("center")
        self.anchors.configure(state="disabled" if "." in target else "readonly")
        present = target in self.members
        title = "Remove target" if present else "Add target"
        if self.buttons["pick"]["text"] != title:
            self.buttons["pick"].configure(text=title)
        count = len(self.members)
        group = (f"{count}   ·   " + "  +  ".join(self.members)) if count else "Choose 2–8 targets"
        if self.group_info["text"] != group:
            self.group_info.configure(text=group)
        enabled = dict(
            pick=valid and (present or count < MAX_WATCH),
            look_set=count >= 2 and set(self.members).issubset(self.options),
            reset_set=bool(count),
            attach=editable and valid and "window" not in selected and selected["ref"] != target,
            detach=linked, slide=editable and not linked,
            look_at=valid, orbit=valid,
            release_gaze=bar.ink.board.motion.watch or (bar.ink.links.focus_gaze and bar.ink.model
                                                      and bar.ink.model.focus != "none"),
            stop_motion=bar.ink.board.motion.move,
        )
        for key, control in self.buttons.items():
            state = "normal" if bar.layer and enabled[key] else "disabled"
            if control.cget("state") != state:
                control.configure(state=state)

    def send(self, action):
        editor = self.editor
        bar = editor.bar
        if bar.expired() or not bar.layer or not editor.frame.winfo_manager():
            return
        selected = editor.current
        target = self.target.get()
        if action in ("pick", "reset_set", "look_set"):
            if action == "reset_set":
                self.members = ()
                self.update_buttons()
                bar.feedback("List cleared. Free gaze ends an active lock.")
                return
            if action == "pick":
                if target not in self.options:
                    bar.feedback("Choose a visible target first.", True)
                    return
                if target in self.members:
                    self.members = tuple(v for v in self.members if v != target)
                elif len(self.members) < MAX_WATCH:
                    self.members += (target,)
                self.update_buttons()
                bar.feedback("Choose another target, then Watch set. Each member uses its center.")
                return
            if len(self.members) < 2 or not set(self.members).issubset(self.options):
                bar.feedback("Choose two to eight current targets.", True)
                return
            current = bar.ink.tracking_status().get("gaze_set")
            if current == sorted(self.members):
                bar.feedback("Already watching that set. Nothing restarted.")
                return
            bar.playlist = bar.replay_start = None
            bar.issue(next_id(bar.ink.used) + " look_set " + " ".join(self.members))
            editor.sync(True)
            return
        if action in ("attach", "look_at", "orbit") and target not in self.options:
            bar.feedback("Choose a current target first.", True)
            return
        changes_mark = action in ("attach", "detach", "slide")
        if changes_mark and (not selected or selected["id"] != editor.query.get().strip()):
            bar.feedback("Select the drawing to change first.", True)
            return
        if action == "slide":
            x, y = (editor.inputs[key].get().strip() for key in ("x", "y"))
            if (x, y) == (editor.values.get("x"), editor.values.get("y")):
                bar.feedback("Change X or Y, then choose Slide.", True)
                return
            if any(box.get().strip() != editor.values[k] for k, box in editor.inputs.items()
                   if k in editor.values and k not in ("x", "y")) or editor.color != selected.get("color", ""):
                bar.feedback("Apply style changes separately before sliding.", True)
                return
            body = f'slide {selected["ref"]} {x} {y} {self.seconds.get()}'
        elif action == "attach":
            body = f'attach {selected["ref"]} {target} {self.anchor.get()}'
            if self.keep.get():
                body += " keep"
        elif action == "detach":
            body = "detach " + selected["ref"]
        elif action in ("look_at", "orbit"):
            tracks = bar.ink.links.tracks
            channels = ("watch", "move") if action == "orbit" else ("watch",)
            if all(channel in tracks and tracks[channel][0] is getattr(bar.ink.board.motion, channel)
                   and not isinstance(tracks[channel][1], WatchSet)
                   and tracks[channel][1].source == target.partition("@")[0]
                   and tracks[channel][1].anchor == self.anchor.get() for channel in channels):
                bar.feedback("Already following that target. Nothing restarted.")
                return
            body = f"{action} {target} {self.anchor.get()}"
        else:
            body = action
        bar.playlist = bar.replay_start = None
        result = bar.issue(next_id(bar.ink.used) + " " + body)
        if result == "accepted" and changes_mark and bar.layer:
            editor.select(f'{selected["id"]}@{selected["revision"] + 1}')
        else:
            editor.sync(True)
