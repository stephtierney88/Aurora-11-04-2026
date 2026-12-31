"""Local scene review, selection and explicit in-memory cue recording for the Windows bar."""

from __future__ import annotations

from contextlib import ExitStack
from tkinter import filedialog
import tkinter as tk

from aurora_buddy_gesture_panel import GesturePanel
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import next_id
from aurora_buddy_ink_edits import drawings
from aurora_buddy_ink_render import ASSETS, load_png
from aurora_buddy_scene_file import MAX_STEPS, Step, create, from_sheet, load, save
from aurora_buddy_scene_player import blank
from aurora_buddy_scene_snapshot import snapshot


EXAMPLES = {
    "Moon lesson": "compound.jsonl",
    "Three hands · selected clock": "three-hands.scene.json",
    "Three hands · guided tour": "three-hands-tour.scene.json",
    "Rotor links": "rotor-links.jsonl",
    "Flight instruments": "flight-links.jsonl",
}


class Take:
    """Explicit, bounded cue recording. Never observe the desktop, input devices or sound."""

    def __init__(self, clock):
        self.clock = clock
        self.origin = None
        self.rows = []

    def at(self):
        return 0 if self.origin is None else round((self.clock() - self.origin) * 1000)

    def append(self, line):
        if len(self.rows) >= MAX_STEPS:
            raise ValueError("Recording limit reached. The new step was not recorded.")
        if self.origin is None:
            self.origin = self.clock()
        self.rows.append(Step(self.at(), line))

    def local_stop(self, key):
        # This button is not a public command. Pick an unused internal ID for the saved sheet.
        self.rows.append(Step(self.at(), key))

    def steps(self):
        # Accepted lines always have a verb. A bare ID records the operator's Stop cue.
        ids = {row.line.split()[0] for row in self.rows}
        for row in self.rows:
            if len(row.line.split()) == 1:
                key = next_id(ids)
                ids.add(key)
                row = Step(row.ms, f"{key} cancel {row.line}")
            yield row


class ScenesPanel:
    def __init__(self, bar, small, button):
        self.bar = bar
        self.player = bar.ink.scenes
        self.take = None
        self.dirty = False
        self.picking = False
        self.row_scene = None
        self.choices = []
        self.model = None
        self.displayed = None
        self.play_state = None
        self.examples = {}
        self.buttons = {}
        self.button = button
        self.small = small
        dark = "#0a182b"
        self.frame = tk.Frame(bar.root, bg=dark)
        self.scene_view = tk.Frame(self.frame, bg=dark)
        self.scene_view.pack(fill="x")
        action = tk.Frame(self.scene_view, bg=dark)
        action.pack(fill="x", padx=bar.pad, pady=(0, 5))
        self.status = tk.Label(self.scene_view, font=small, fg="#bbe2ff", bg=dark, anchor="w", justify="left",
                               wraplength=bar.wrap, width=1)
        self.status.pack(fill="x", padx=bar.pad)
        body = tk.Frame(self.scene_view, bg=dark)
        body.pack(fill="x", padx=bar.pad, pady=5)
        self.rows = tk.Listbox(body, font=("Consolas", -round(13 * bar.factor)), height=5, width=1,
                               bd=0, exportselection=False, selectmode="multiple", activestyle="none",
                               highlightthickness=0, bg="#10253f", fg="#e6f1ff",
                               selectbackground="#1c6074", selectforeground="#ffffff")
        scroll = tk.Scrollbar(body, orient="vertical", command=self.rows.yview)
        across = tk.Scrollbar(body, orient="horizontal", command=self.rows.xview)
        self.rows.configure(yscrollcommand=scroll.set, xscrollcommand=across.set)
        across.pack(side="bottom", fill="x")
        scroll.pack(side="right", fill="y")
        self.rows.pack(side="left", expand=True, fill="x")
        bottom = tk.Frame(self.scene_view, bg=dark)
        bottom.pack(fill="x", padx=bar.pad, pady=(0, bar.pad))
        self.hint = tk.Label(bottom, text="", bg=dark, fg="#ffda8a", anchor="w", font=small,
                             width=1, wraplength=int(bar.wrap * .46), justify="left")
        for key, text, callback in (
            ("open", "Open…", self.choose), ("sample", "Examples  ▾", None),
            ("pick", "Pick marks", self.select), ("record", "Record cues", self.record),
            ("add", "Add layers", lambda: self.play(adding=True)),
            ("forget", "Discard", self.discard), ("save", "Save as…", self.write),
            ("play", "Play", self.play),
        ):
            first = key in ("open", "sample", "pick", "record", "add")
            if key == "sample":
                control = tk.Menubutton(action, text=text, bg="#234361", fg="white", activebackground="#315b81",
                                        activeforeground="white", cursor="hand2", relief="flat", bd=0)
                self.menu = tk.Menu(control, tearoff=False)
                for name in EXAMPLES:
                    self.menu.add_command(label=name, command=lambda n=name: self.example(n))
                control.configure(menu=self.menu)
            else:
                control = button(action if first else bottom, text, callback, accent=key == "play")
            control.configure(font=small, padx=bar.pad, pady=4, disabledforeground="#8fa5ba")
            control.pack(side="left" if first else "right", padx=(0, 5) if first else (5, 0))
            self.buttons[key] = control
        self.gestures = GesturePanel(self)
        self.teach_button = button(action, "Teach gesture", self.open_gestures, accent=True)
        self.teach_button.configure(font=small, padx=bar.pad, pady=4, disabledforeground="#8fa5ba")
        self.teach_button.pack(side="left", before=self.buttons["open"], padx=(0, 5))
        self.hint.pack(side="left", fill="x", expand=True)
        self.banner = tk.Frame(bar.root, bg="#113852")
        self.banner_label = tk.Label(self.banner, width=1, font=small, fg="#8bfae4", anchor="w", bg="#113852")
        self.banner_label.pack(side="left", fill="x", expand=True, padx=bar.pad)
        self.banner_stop = None
        self.render()

    def open(self):
        bar = self.bar
        if bar.compact or bar.done:
            return
        bar.routes.close()
        bar.examples.pack_forget()
        bar.editor.close()
        bar.parts.close()
        self.frame.pack(fill="x")
        bar.scenes_button.configure(bg="#176255")
        self.render()
        bar.position()

    def shortcut(self):
        """Keep selected take rows when entering Teach directly from the toolbar."""
        if not self.available() or self.picking:
            self.bar.feedback("Finish the current recording, selection or playback before teaching.", True)
            return
        if self.gestures.frame.winfo_manager():
            return
        if not self.frame.winfo_manager():
            self.open()
        self.open_gestures()

    def open_gestures(self):
        if self.available() and not self.picking:
            self.guarded(lambda: self.gestures.open(self.rows.curselection()))

    def close(self):
        self.gestures.chosen = None
        self.gestures.frame.pack_forget()
        self.scene_view.pack(fill="x")
        self.frame.pack_forget()
        self.bar.scenes_button.configure(bg="#234361")
        self.picking = False
        self.choices.clear()
        self.model = None

    def toggle(self):
        if self.frame.winfo_manager():
            self.close()
            self.bar.position()
        else:
            self.open()

    def render(self):
        scene = self.player.scene
        busy = bool(self.player.current or self.take)
        if self.gestures.frame.winfo_manager():
            self.gestures.refresh()
            return
        available = not (busy or self.bar.pipe or self.picking)
        self.teach_button.configure(state="normal" if available else "disabled")
        for key, control in self.buttons.items():
            enabled = not busy and not self.bar.pipe
            if key in ("play", "add", "pick", "record"):
                enabled &= self.bar.layer is not None
            if key in ("open", "sample", "record", "pick"):
                enabled &= not self.dirty
            elif key == "add":
                enabled &= bool(not self.picking and scene and self.player.bound and scene.can_add)
            elif key in ("play", "save"):
                enabled &= self.picking and key == "play" or not self.picking and scene is not None
                if key == "play" and not self.picking:
                    enabled &= self.player.bound
            else:
                enabled &= self.picking or scene is not None
            control.configure(state="normal" if enabled else "disabled")
            if key == "play":
                control.configure(bg=self.bar.mint if enabled else "#234361", fg="#0a182b" if enabled else "white")
        # Showing or resizing the display redraws this list. Keep a selection
        # only for the same recording, never for an unrelated take or pick.
        recording = scene if scene and scene.source == "recording" and not (self.take or self.picking) else None
        selected = self.rows.curselection() if recording and recording is self.row_scene else ()
        self.row_scene = recording
        self.rows.delete(0, "end")
        if self.picking:
            self.buttons["play"].configure(text="Review selection")
            self.buttons["forget"].configure(text="Back")
            self.buttons["pick"].configure(text="Refresh")
            self.status.configure(text="Choose visible marks and their leaders. The model includes all its parts.")
            for ref, label in self.choices:
                self.rows.insert("end", label)
            self.hint.configure(text="Selected labels keep their text. No speech.")
            return
        self.buttons["pick"].configure(text="Pick marks")
        self.buttons["forget"].configure(text="Discard")
        again = self.player.last and self.player.last.get("tag") == getattr(scene, "tag", None)
        self.buttons["play"].configure(text="New play…" if again else "Play")
        if self.take:
            self.status.configure(text="Recording accepted cues in memory, including labels and speech.")
            self.hint.configure(text="End take to review. Nothing saved yet.")
            for step in self.take.rows:
                self.rows.insert("end", f" {step.ms / 1000:6.2f}s   {step.line}")
            self.rows.see("end")
        elif scene:
            assets = ", ".join(f"{kind} {value[:8]}" for kind, value in scene.assets) or "no linked files"
            flag = "Unsaved   ·   " if self.dirty else ""
            title = self.examples.get(scene.tag, scene.source.title())
            self.status.configure(text=f"{flag}{title}   ·   {len(scene.steps)} steps   ·   "
                                       f"{scene.duration / 1000:g}s   ·   {scene.tag}   ·   {assets}")
            for step in scene.steps:
                self.rows.insert("end", f" {step.ms / 1000:6.2f}s   {step.line}")
            self.hint.configure(text="Review text before sharing." if self.dirty else "Show, then Play on a blank canvas.")
            if self.bar.layer:
                self.hint.configure(text="Add layers keeps the existing marks." if scene.can_add else
                                    "Play needs a blank canvas. Stop scene ends the sequence.")
            if recording:
                for i in selected:
                    self.rows.selection_set(i)
                if selected:
                    self.rows.see(selected[0])
                if not busy:
                    self.buttons["play"].configure(bg="#234361", fg="white")
                    if not again:
                        self.buttons["play"].configure(text="Play take")
                    self.hint.configure(text="Select steps, then Teach gesture. Play take runs the original.")
            if not self.player.bound:
                self.hint.configure(text="Linked asset changed. Load the original to play.")
            if self.bar.pipe:
                self.hint.configure(text="Attached sender controls playback. Stop remains local.")
        else:
            self.status.configure(text="Open a file, try an example or select current drawings and a 3D model.")
            self.rows.insert("end", "  1   Review the steps here. Opening a file never starts playback.",
                             "  2   Use Show, then Play. Hide stops the whole layer.",
                             "  3   Record cues keeps accepted commands and text until review.",
                             "      No desktop pixels, keystrokes, microphone or audio.")
            self.hint.configure(text="Save as creates a new JSON file.")

    def supplies(self, stack=None):
        bar = self.bar
        image, atlas = None, None
        if bar.painter:
            image, atlas = bar.painter.asset, bar.painter.sheet
        elif bar.image and stack:
            image = stack.enter_context(load_png(bar.image))
        return dict(image=image, mesh=bar.mesh, atlas=atlas)

    def rebind(self):
        """Keep user-selected work usable even if the linked scene asset no longer matches."""
        scene = self.player.scene
        if not scene:
            return
        try:
            painter = self.bar.painter
            if "orrery" in dict(scene.assets) and painter.sheet is None:
                painter.sheet = load_png(ASSETS / "orrery.png", atlas=True)
            self.player.rebind(**self.supplies())
        except (OSError, ValueError):
            self.player.bound = False
            self.player.interrupt(self.bar.ink, "interrupted")
        if self.frame.winfo_manager() and not self.picking:
            self.render()

    def review(self, scene, *, dirty=False):
        if self.dirty or self.take:
            raise ValueError("Save or discard the current draft first.")
        with ExitStack() as stack:
            painter = self.bar.painter
            if painter and "orrery" in dict(scene.assets) and painter.sheet is None:
                painter.sheet = load_png(ASSETS / "orrery.png", atlas=True)
            self.player.stage(self.bar.ink, scene, **self.supplies(stack))
        self.dirty = dirty
        self.picking = False
        self.model = None
        self.choices.clear()
        self.play_state = None
        self.render()

    def guarded(self, action):
        try:
            action()
        except FileExistsError:
            self.bar.feedback("File exists. Choose a different name. Nothing overwritten.", True)
        except (OSError, ValueError, RuntimeError, UnicodeError) as exc:
            self.bar.feedback(str(exc)[:135] if type(exc) is ValueError else "Check the scene and local files.", True)

    def available(self):
        return not self.bar.expired() and not self.bar.pipe and not self.take and not self.player.current

    def choose(self):
        if not self.available() or self.dirty:
            return
        def action():
            name = filedialog.askopenfilename(parent=self.bar.root, title="Open Cinder scene",
                                              filetypes=[("Scene JSON", "*.json")])
            if name and self.available():
                self.review(load(name))
                self.bar.feedback("Loaded for review. Check the steps before playing.")
        self.guarded(action)

    def example(self, name="Moon lesson"):
        if not self.available() or self.dirty:
            return
        def action():
            path = ASSETS / EXAMPLES[name]
            if path.suffix == ".jsonl":
                with path.open("rb") as stream:
                    scene = from_sheet(stream)
            else:
                scene = load(path)
            self.examples[scene.tag] = name
            self.review(scene)
            self.bar.feedback("Example ready. Show, then Play. Stop scene keeps the current marks.")
        self.guarded(action)

    def write(self):
        scene = self.player.scene
        if not self.available() or self.picking or not scene:
            return
        def action():
            name = filedialog.asksaveasfilename(parent=self.bar.root, title="Save Cinder scene to a new file",
                                                defaultextension=".json", confirmoverwrite=False,
                                                filetypes=[("Scene JSON", "*.json")])
            if name and self.available() and self.player.scene is scene:
                save(scene, name)
                self.dirty = False
                self.render()
                self.bar.feedback("Saved. Keep the original linked assets with this scene.")
        self.guarded(action)

    def discard(self):
        if not self.available():
            return
        if self.picking:
            self.picking = False
            self.model = None
            self.choices.clear()
        else:
            self.player.clear()
            self.dirty = False
        self.render()

    def select(self):
        if not self.available() or self.dirty:
            return
        ink = self.bar.ink
        if not self.bar.layer:
            self.bar.feedback("Show the layer and make a drawing first.", True)
            return
        ink.tick()
        self.choices.clear()
        self.model = ink.model
        if ink.model:
            self.choices.append((None, f"  3D     {ink.model.kind}   /   {len(ink.model.parts)} parts"))
        for row in drawings(ink):
            if ink.board.layers.visible(row.name):
                self.choices.append((row.ref, f"  {row.ref:<26} {row.kind:<14} {row.layer}"))
        self.picking = True
        self.render()
        if not self.choices:
            self.bar.feedback("No visible drawings. Add a mark and choose Refresh.", True)

    def build(self):
        ink = self.bar.ink
        selected = [self.choices[i][0] for i in self.rows.curselection()]
        if None in selected and self.model is not ink.model:
            raise ValueError("The model changed. Refresh and pick again.")
        scene = snapshot(ink, [s for s in selected if s], model=None in selected, **self.supplies())
        self.review(scene, dirty=True)
        self.bar.feedback("Review the selected shapes and labels. Save as creates a new file.")

    def play(self, *, adding=False):
        if not self.available():
            return
        if self.picking:
            self.guarded(self.build)
            return
        scene = self.player.scene
        if not scene or not self.bar.layer:
            self.bar.feedback("Open a scene and use Show before playing.", True)
            return
        bar = self.bar
        tool = "add_scene" if adding else "recall"
        draft = prepare_entry(f"{tool} {scene.tag}", bar.ink.used, automatic=True)
        if draft.state(bar.ink.used) == "duplicate":
            bar.line.set(draft.numbered(next_id(bar.ink.used)))
            bar.feedback("New play drafted. Check the entry and press Send once for a deliberate repeat.")
            return
        bar.issue(draft.line)

    def record(self):
        if not self.available() or self.dirty:
            return
        bar = self.bar
        if not bar.layer or bar.playlist is not None or not blank(bar.ink):
            bar.feedback("Start recording on a blank, shown canvas. Save earlier work before clearing.", True)
            return
        self.picking = False
        self.model = None
        self.choices.clear()
        self.take = Take(bar.ink.clock)
        self.sync()
        self.render()
        bar.feedback("Recording cues and text only. End take to review. No screen or audio recording.")

    def capture(self, line=None, *, stopped=None):
        if not self.take:
            return
        if stopped:
            self.take.local_stop(stopped)
        else:
            self.take.append(line)
        if self.frame.winfo_manager():
            self.render()
        if len(self.take.rows) >= MAX_STEPS:
            self.end_take(self.take)

    def end_take(self, take):
        if self.take is not take:
            return
        self.take = None
        self.sync()
        if not take.rows:
            self.render()
            self.bar.feedback("No accepted commands to save.")
            return
        def finish():
            scene = create("recording", take.steps(), take.at(), **self.supplies())
            self.review(scene, dirty=True)
            self.bar.feedback("Recording ended. Review the steps and text in Scenes before Save as.")
        self.guarded(finish)
        self.render()

    def cancel(self, key):
        if self.bar.expired():
            return
        try:
            self.player.stop(self.bar.ink, key)
        except ValueError:
            self.sync()
            return
        self.bar.sync_cue()
        self.sync()
        self.bar.feedback("Scene stopped. Existing marks stay editable. Hide ends the layer.")
        if self.bar.pipe:
            self.bar.pipe.reply("scene_stopped", **self.bar.ink.cue_status())

    def sync(self):
        if self.gestures.chosen:
            self.gestures.time_left()
        run = self.player.current
        identity = self.take or (run.key if run else None)
        if self.displayed != identity:
            self.displayed = identity
            if self.banner_stop:
                self.banner_stop.destroy()
                self.banner_stop = None
            if identity:
                stop = (lambda: self.end_take(identity)) if self.take else (lambda: self.cancel(identity))
                title = "End take" if self.take else "Stop gesture" if run.target else "Stop scene"
                self.banner_stop = self.button(self.banner, title, stop)
                self.banner_stop.configure(font=self.small, bg="#603448", padx=self.bar.pad, pady=3)
                self.banner_stop.pack(side="right")
                self.banner.pack(after=self.bar.head, fill="x", padx=self.bar.pad, pady=(0, 3))
            else:
                self.banner.pack_forget()
            if self.frame.winfo_manager():
                self.render()
        if self.take:
            label = f"●   Recording cues + text   ·   {len(self.take.rows)}/{MAX_STEPS}"
        elif run:
            state = ("Gesture" if run.target else "Loading" if run.preparing
                     else "Waiting" if run.waiting else "Scene")
            label = f"{state}   {run.key}   ·   {run.sent} / {len(run.entries)}"
        else:
            if self.player.last_gesture is not self.gestures.last:
                self.gestures.last = last = self.player.last_gesture
                if last and last["phase"] in ("target_lost", "late", "interrupted", "finished"):
                    phase = last["phase"].replace("_", " ")
                    self.bar.feedback(f"Gesture {phase}   ·   {last['sent']} steps sent.", phase != "finished")
            if self.player.last is not self.play_state:
                self.play_state = self.player.last
                if self.frame.winfo_manager():
                    self.render()
                if self.play_state and self.play_state["phase"] in ("late", "interrupted", "finished"):
                    phase = self.play_state["phase"]
                    self.bar.feedback(f"Scene {phase}   ·   {self.play_state['sent']} steps sent.", phase != "finished")
            return
        if self.banner_label.cget("text") != label:
            self.banner_label.configure(text=label)
