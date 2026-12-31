"""Review a short set of accepted cues, then choose a live target for one play."""

from __future__ import annotations

import math
import re
import tkinter as tk
from tkinter import filedialog

from aurora_buddy_gesture import MAX_BEATS, Pick, Step, from_receipt, load, make, save, teach
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import next_id
from aurora_buddy_ink_links import LinkRequest
from aurora_buddy_ink_render import ASSETS


def display(steps):
    return "\n".join(f"{row.ms:5d}   {row.line}" for row in steps)


def rows(text, *, evenly=False):
    """Times are relative to the first gesture step. Never parse a caption as a control."""
    if len(text) > 4096:
        raise ValueError("Keep the gesture to six short lines.")
    result = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        ms, *command = line.split(maxsplit=1)
        if not re.fullmatch("[0-9]{1,5}", ms) or not command or len(result) >= MAX_BEATS:
            raise ValueError("Use up to six lines. Start each with milliseconds, then the gesture.")
        result.append(Step(len(result) * 3500 if evenly else int(ms), command[0].strip()))
    return result


class GesturePanel:
    """The original take, the editable copy and the current pick have independent lifetimes."""

    def __init__(self, parent):
        self.parent = parent
        self.bar = bar = parent.bar
        self.player = parent.player
        self.chosen = self.practice = None
        self.receipts = set()
        self.dirty = False
        self.last = None
        self.controls = {}
        dark = "#0a182b"
        self.frame = tk.Frame(parent.frame, bg=dark)
        top = tk.Frame(self.frame, bg=dark)
        top.pack(fill="x", padx=bar.pad, pady=(0, 3))
        self.status = tk.Label(self.frame, font=parent.small, bg=dark, fg="#bbe2ff",
                               width=1, anchor="w", justify="left", wraplength=bar.wrap)
        self.status.pack(fill="x", padx=bar.pad)
        body = tk.Frame(self.frame, bg=dark)
        body.pack(fill="x", padx=bar.pad, pady=4)
        self.text = tk.Text(body, width=1, height=5, wrap="word", font=("Consolas", -round(13*bar.factor)),
                            bg="#10253f", fg="#e6f1ff", selectbackground="#1c6074", insertbackground="white",
                            highlightcolor=bar.mint, highlightthickness=1, highlightbackground="#315b81",
                            padx=5, pady=3, relief="flat", undo=False)
        scroll = tk.Scrollbar(body, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="x", expand=True)
        self.text.bind("<<Modified>>", self.edited)
        bottom = tk.Frame(self.frame, bg=dark)
        bottom.pack(fill="x", padx=bar.pad, pady=(0, bar.pad))

        def control(frame, key, label, action):
            def call():
                if self.parent.available():
                    self.parent.guarded(action)
            b = parent.button(frame, label, call, accent=key in ("play", "review"))
            b.configure(font=parent.small, padx=12 if frame is bottom else 8, pady=4, disabledforeground="#8fa5ba")
            b.pack(side="left", padx=(0, 5))
            self.controls[key] = b

        control(top, "back", "‹ Scenes", self.close)
        control(top, "read", "Open…", self.read)
        control(top, "sample", "Example", self.example)
        control(top, "add", "Add sent line", self.add)
        control(top, "even", "Even timing", self.space)
        control(top, "discard", "Discard", self.discard)
        control(top, "save", "Save as…", self.write)
        control(bottom, "review", "1  Review", self.review)
        control(bottom, "ring", "2  New practice ring", self.new_ring)
        self.picker = tk.Menubutton(bottom, text="Choose target ▾", bg="#234361", fg="white",
                                    activebackground="#315b81", activeforeground="white", relief="flat",
                                    bd=0, cursor="hand2", font=parent.small, padx=7, pady=4)
        self.menu = tk.Menu(self.picker, tearoff=False, postcommand=self.targets)
        self.picker.configure(menu=self.menu)
        self.picker.pack(side="left", padx=(0, 5))
        control(bottom, "play", "3  Play once", self.play)
        self.selected = tk.Label(bottom, width=1, anchor="w", font=parent.small, fg="#ffda8a", bg=dark)
        self.selected.pack(side="left", expand=True, fill="x")

    def raw(self):
        return self.text.get("1.0", "end-1c")

    def matches(self):
        gesture = self.player.gesture
        return gesture is not None and self.raw() == display(gesture.steps)

    def fill(self, steps, *, dirty):
        self.chosen = None
        self.dirty = dirty
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", display(steps))
        self.text.edit_modified(False)
        self.refresh()

    def edited(self, _event):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            self.dirty = True
            self.chosen = None
            self.refresh()

    def refresh(self):
        busy = bool(self.player.current or self.parent.take or self.bar.pipe)
        ready = self.matches()
        has_text = bool(self.raw().strip())
        if not ready or busy or not self.bar.layer:
            self.chosen = None
        next_step = ("sample" if not has_text else "review" if not ready else
                     "play" if self.chosen else "ring" if self.bar.layer else None)
        enabled = dict(ring=ready and self.bar.layer and not self.chosen, read=not self.dirty, sample=not self.dirty, discard=has_text or self.dirty, save=ready, add=True,
                       even=has_text, review=has_text, play=ready and self.chosen and self.bar.layer)
        for name, b in self.controls.items():
            accent = not busy and name == next_step
            b.configure(state="normal" if not busy and enabled.get(name, True) else "disabled",
                        bg=self.bar.mint if accent else "#234361", fg="#0a182b" if accent else "white")
        self.picker.configure(state="normal" if ready and self.bar.layer and not busy else "disabled")
        self.text.configure(state="disabled" if busy or not (has_text or self.dirty) else "normal")
        if ready:
            item = self.player.gesture
            label = "Unsaved" if self.dirty else "Reviewed"
            if busy:
                action = "Playing. Use Stop gesture above to finish early."
            elif not self.bar.layer:
                action = "Click Show at the top to enable the overlay."
            elif self.chosen:
                action = "Click 3 Play once to send Cinder to the selected target."
            else:
                action = "Click 2 New practice ring below, or choose a target of your own."
            hint = f"{action}   {label}  ·  {len(item.steps)} steps  ·  {item.tag}"
        elif has_text or self.dirty:
            hint = "Click 1 Review below to check these steps. You can edit start times (ms), style and captions."
        else:
            hint = ("Try Example, select recorded rows in Scenes or enter a prior "
                    "numbered command above and click Add sent line. No typing is recorded.")
        self.status.configure(text=hint)
        self.selected.configure(text="")
        self.time_left()

    def time_left(self):
        pick = self.chosen
        if not pick:
            return
        ink = self.bar.ink
        text = pick.request.source
        if pick.binding.key:
            marks = [m for m in ink.board.suggestions if m.key == pick.binding.key]
            seconds = math.ceil(marks[0].expires - ink.clock()) if marks else 0
            if (seconds <= 0 or not ink.board.layers.visible(pick.binding.source)
                    or f"{pick.binding.source}@{marks[0].revision}" != text):
                self.chosen = None
                self.refresh()
                self.bar.feedback("Target expired or changed. Choose another or create a new practice ring.", True)
                return
            text = ("Ring" if pick == self.practice else text) + f"  ·  {seconds} s"
        if text != self.selected.cget("text"):
            self.selected.configure(text=text)

    def new_ring(self):
        """Create just one ordinary mark. Selection is separate from playback."""
        bar, ink = self.bar, self.bar.ink
        if not self.matches() or self.chosen or not bar.layer:
            return
        if ink.dial or ink.window.tag or ink.board.layers.branch() or bar.playlist is not None or bar.pending_object:
            raise ValueError("Use a free drawing layer or choose an existing target. No ring added.")
        required = 1 + sum(s.line.startswith("cue ") for s in self.player.gesture.steps)
        if len(ink.board.suggestions) + required > 8:
            raise ValueError("Remove an old drawing to leave room for the practice ring and gesture.")
        if self.practice:
            try:
                self.practice.check(ink)
            except ValueError:
                self.practice = None
        if not self.practice:
            key = next_id(ink.used)
            if bar.issue(f"{key} ring 56 39 @sky") != "accepted":
                return
            self.practice = Pick.select(ink, LinkRequest(source=key+"@1"))
        self.choose(self.practice)
        bar.feedback("The blue ring is selected. Click 3 Play once below.")

    def open(self, selected=()):
        if not self.parent.available() or self.parent.picking:
            return
        if selected and self.player.scene is not None and self.player.scene.source == "recording":
            if self.dirty:
                self.bar.feedback("The current gesture is unsaved. Save or discard it before using new rows.", True)
            else:
                source = self.player.scene
                ms = [source.steps[i].ms for i in selected]
                evenly = ms[-1]-ms[0] > 18000 or len(set(ms)) != len(ms)
                draft = teach(source, selected, evenly=evenly)
                self.receipts.clear()
                self.player.stage_gesture(None)
                self.fill(draft.steps, dirty=True)
                self.parent.rows.selection_clear(0, "end")
                self.bar.feedback(("Times fitted to 3.5 s intervals. " if evenly else "") +
                                  "Review the copy. The original take stays in Scenes.")
        self.parent.scene_view.pack_forget()
        self.frame.pack(fill="x")
        self.chosen = None
        self.refresh()
        self.bar.position()

    def close(self):
        self.chosen = None
        self.frame.pack_forget()
        self.parent.scene_view.pack(fill="x")
        self.parent.render()
        self.bar.position()

    def example(self):
        if not self.dirty:
            self.stage(load(ASSETS / "show-and-loop.gesture.json"))

    def read(self):
        if self.dirty:
            return
        path = filedialog.askopenfilename(parent=self.bar.root, title="Review a Cinder gesture",
                                          filetypes=[("Gesture JSON", "*.json")])
        if path and self.parent.available() and not self.dirty:
            self.stage(load(path))

    def stage(self, gesture):
        self.player.stage_gesture(gesture)
        self.receipts.clear()
        self.fill(gesture.steps, dirty=False)
        self.bar.feedback("Gesture loaded. Read the steps, then choose a target." if self.bar.layer else "Read the steps, then click Show at the top.")

    def discard(self):
        self.player.stage_gesture(None)
        self.receipts.clear()
        self.fill((), dirty=False)
        self.bar.feedback("Gesture discarded. The scene and any saved files are unchanged.")

    def add(self):
        key, line = from_receipt(self.bar.ink, self.bar.line.get())
        if key in self.receipts:
            raise ValueError("Already added that receipt. No step repeated.")
        items = rows(self.raw())
        if len(items) >= MAX_BEATS:
            raise ValueError("A gesture takes at most six steps.")
        items.append(Step(items[-1].ms + 3500 if items else 0, line))
        self.receipts.add(key)
        self.fill(items, dirty=True)
        self.bar.feedback(f"Verified ID {key}. Copied the action without its old target. Nothing sent.")

    def space(self):
        self.fill(rows(self.raw(), evenly=True), dirty=True)
        self.bar.feedback("Draft spaced 3.5 seconds apart. Review before playing.")

    def review(self):
        gesture = make(rows(self.raw()), edit=True)
        self.player.stage_gesture(gesture)
        self.fill(gesture.steps, dirty=self.dirty)
        self.bar.feedback("Steps checked. " + ("Choose a practice ring or your own target." if self.bar.layer else "Click Show at the top."))

    def write(self):
        gesture = self.player.gesture
        if not self.matches():
            raise ValueError("Review the edited gesture first.")
        path = filedialog.asksaveasfilename(parent=self.bar.root, title="Save a new gesture",
                                            defaultextension=".json", confirmoverwrite=False,
                                            filetypes=[("Gesture JSON", "*.json")])
        if path and self.parent.available() and self.player.gesture is gesture and self.matches():
            save(gesture, path)
            self.dirty = False
            self.refresh()
            self.bar.feedback("Saved the gesture and its text. No target was saved.")

    def targets(self):
        self.menu.delete(0, "end")
        ink = self.bar.ink
        if self.parent.available() and self.bar.layer and self.matches():
            marks = [(m["ref"], m["tool"] + " / " + m["layer"]) for m in ink.mark_status()
                     if m["state"] in ("visible", "locked")]
            parts = [(key, "3D") for key in ink.links.targets()]
            for ref, description in marks + parts:
                try:
                    selected = Pick.select(ink, LinkRequest(source=ref))
                except ValueError:
                    continue
                self.menu.add_command(label=f"{ref}   ·   {description}",
                                      command=lambda p=selected: self.parent.guarded(lambda: self.choose(p)))
        if self.menu.index("end") is None:
            self.menu.add_command(label="Draw a mark or show a visible part first.", state="disabled")

    def choose(self, selected):
        if self.parent.available() and self.matches():
            selected.check(self.bar.ink)
            self.chosen = selected
            self.refresh()

    def play(self):
        target, self.chosen = self.chosen, None
        self.refresh()
        if not self.matches() or not target or not self.bar.layer:
            raise ValueError("Review the gesture and pick a current target first.")
        target.check(self.bar.ink)
        used = self.bar.ink.used
        command = f"gesture {self.player.gesture.tag} on {target.request.source}"
        draft = prepare_entry(command, used, automatic=True)
        if draft.state(used) == "duplicate":
            self.bar.line.set(draft.numbered(next_id(used)))
            self.bar.feedback("Already played here. A fresh ID is drafted. Check the target before Send.")
            return
        self.bar.issue(draft.line)
