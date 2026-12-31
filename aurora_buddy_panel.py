"""Compact local companion. The same owner is used standalone and from Panel options."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox

from aurora_avatar_markup_view import _paint_mark
from aurora_avatar_pixel_owl import draw_owl
from aurora_avatar_cast import ROSTER, draw_cast
from aurora_avatar_ink import _face
from aurora_avatar_markup import CHARACTERS
from aurora_buddy import Companion
from aurora_buddy_support import Support
from aurora_buddy_bubble import SpeechWindow, button, rounded, INK, BLUE, NIGHT
from aurora_buddy_feed import DisplayLease, read_feed
from aurora_buddy_speech import EMOTES, MODES, SHORTCUTS, Reading

MINT = "#79f6d4"
DIM = "#a4bfd8"
SAMPLE = ("Look at this! The blue Review button is on the right.\n\n"
          "Press Right to finish a section or move on. End reveals the entire reply.\n\n"
          "You can pause with Space. Escape hides the bubble and stops incoming cues.")


def _label(parent, text, *, size=13, color=DIM, **kw):
    return tk.Label(parent, text=text, bg=NIGHT, fg=color, font=("Segoe UI", -size),
                    anchor="w", justify="left", bd=0, **kw)


def _toggle(parent, text, variable, action):
    return tk.Checkbutton(parent, text=text, bg=NIGHT, fg=INK, activebackground=NIGHT,
                          activeforeground=BLUE, selectcolor="#1f4665", takefocus=True,
                          font=("Segoe UI", -13), variable=variable, command=action,
                          highlightthickness=1, highlightcolor=BLUE, highlightbackground=NIGHT)


def stage_background(c, w, h):
    """Two synthetic controls. The blue target lives only in this practice panel."""
    c.delete("all")
    for x, y, size in ((.07, .20, 1), (.28, .35, 2), (.32, .8, 1), (.9, .16, 1), (.42, .15, 1)):
        x, y = x*w, y*h
        c.create_oval(x-size, y-size, x+size, y+size, fill="#78acd4", outline="")
    for r, color in ((54, "#182e47"), (45, "#203952"), (33, "#274960")):
        x, y = .17*w, .52*h
        c.create_oval(x-r, y-r, x+r, y+r, fill=color, outline="")
    c.create_text(w*.356, h*.184, text="PRACTICE", anchor="w", font=("Segoe UI", -11, "bold"), fill=DIM)
    for x, title, fill, tag in ((.354, "Preview", "#253b56", "preview"), (.684, "Review", "#1669bc", "review")):
        rounded(c, x*w, .39*h, .25*w, .292*h, 11, fill=fill, outline="", tags=tag)
        c.create_text((x+.125)*w, .536*h, text=title, fill=INK, font=("Segoe UI", -14, "bold"), tags=tag)
    c.create_text(w*.356, h*.859, anchor="w", text="Try Show hint, then choose Review.",
                  font=("Segoe UI", -12), fill=DIM)


def stage_frame(c, frame, w, h, character="Cinder owl"):
    c.delete("foreground")
    x,y=.17*w,(.525-frame.lift*.28)*h
    if character=="Cinder owl":
        draw_owl(c,x,y,1,frame.pose,frame.phase)
    elif character in ROSTER:
        draw_cast(c,x,y,1,character,frame.pose,frame.phase)
    else:
        _face(c,x,y,31,character,frame.pose)
    if frame.mark:
        _paint_mark(c, frame.mark, w, h, .61, True, tags=("foreground",))


class BuddyWindow(tk.Toplevel):
    """A visible operator always owns arming, sound, motion, Hide and Exit."""
    def __init__(self, host, *, standalone=False, feed=read_feed, popup=SpeechWindow):
        self.lease = DisplayLease("buddy")
        self.lease.acquire()
        try:
            super().__init__(host, bg=NIGHT)
            self.withdraw()
            self.host = host
            self.standalone = standalone
            self.feed = feed
            self._markup_window = self.editor = None
            self._shared_pad = None
            self.buddy = Companion()
            self.popup = popup(self)
            self.closed = False
            self.stopped = False
            self.timer = self.poll = None
            self._geometry = self._drawn = self._last_status = None
            self.title("Little Buddy  ·  Aurora")
            self.minsize(410, 314)
            self.resizable(True, False)
            if not standalone:
                self.transient(host)
            self.sound = tk.BooleanVar(self, False)
            self.listen = tk.BooleanVar(self, False)
            self.pinned = tk.BooleanVar(self, False)
            self.reduce = tk.BooleanVar(self, False)
            self.opacity = tk.IntVar(self, 43)
            self.speed = tk.StringVar(self, "38")
            self.delay = tk.StringVar(self, "1.8")
            self.keys = tk.StringVar(self, SHORTCUTS[0])
            self.mode = tk.StringVar(self, MODES[0])
            self.emote = tk.StringVar(self, "look")
            self.character = tk.StringVar(self, "Cinder owl")
            self.draft = SAMPLE
            self._build()
            self.bind("<Escape>", self.hide)
            self.bind("<KeyPress>", self.shortcut, add="+")
            self.bind("<Configure>", self._moved, add="+")
            self.bind("<Unmap>", self._minimized, add="+")
            self.bind("<Map>", self._restore, add="+")
            self.bind("<Destroy>", self._destroyed, add="+")
            self.protocol("WM_DELETE_WINDOW", self.close)
            self.deiconify()
        except BaseException:
            self.lease.close()
            if hasattr(self, "_w") and self.winfo_exists():
                self.destroy()
            raise

    def _build(self):
        content = tk.Frame(self, bg=NIGHT, padx=12, pady=10)
        content.pack(fill="both", expand=True)
        top = tk.Frame(content, bg=NIGHT)
        top.pack(fill="x", pady=(0, 7))
        _label(top, "Buddy   ", size=15, color=MINT).pack(side="left")
        self.character_choice=ttk.Combobox(top,textvariable=self.character,values=CHARACTERS,
                                           width=15,state="readonly",takefocus=True)
        self.character_choice.pack(side="left")
        self.character_choice.bind("<<ComboboxSelected>>",self._choose_character)
        self.voice_button = button(top, "Sound off", self.toggle_sound)
        self.voice_button.pack(side="right")
        self.stage = tk.Canvas(content, bg="#11243b", width=414, height=136,
                               highlightthickness=1, highlightbackground="#243d58", bd=0)
        self.stage.pack(fill="x")
        self.stage.bind("<Configure>", self._resized)
        for tag, callback in (("review", self.cheer), ("preview", self.welcome)):
            self.stage.tag_bind(tag, "<Button-1>", callback)
            self.stage.tag_bind(tag, "<Enter>", lambda _: self.stage.configure(cursor="hand2"))
            self.stage.tag_bind(tag, "<Leave>", lambda _: self.stage.configure(cursor=""))
        row = tk.Frame(content, bg=NIGHT)
        row.pack(fill="x", pady=(8, 2))
        self.actions = {}
        for name, callback in (("Show hint", self.hint), ("Cheer", self.cheer),
                               ("Say & tune…", self.edit), ("Markup…", self.markup)):
            b = self.actions[name] = button(row, name, callback, accent=name=="Show hint")
            b.pack(side="left", padx=2, expand=True, fill="x")
        row = tk.Frame(content, bg=NIGHT)
        row.pack(fill="x", pady=(5, 0))
        self.arm_button = _toggle(row, "Listen to Aurora", self.listen, self.arm)
        self.arm_button.pack(side="left")
        self.pin_button = _toggle(row, "Keep on top", self.pinned, self.pin)
        self.pin_button.pack(side="left")
        self.exit_button = button(row, "Exit", self.close)
        self.exit_button.pack(side="right", padx=2)
        self.hide_button = button(row, "Hide + stop", self.hide)
        self.hide_button.pack(side="right", padx=2)
        self.status = _label(content, "Local only  ·  No microphone or provider", wraplength=382)
        self.status.pack(fill="x", pady=(5, 0))

    def _choose_character(self, _event=None):
        if self.character.get() not in CHARACTERS:
            self.character.set("Cinder owl")
        self._drawn=None
        self._note("Practice character changed. Markup has its own Character & AI choice.")
        self.render()

    def _resized(self, event):
        stage_background(self.stage, event.width, event.height)
        self._drawn = None
        self.render()

    def _moved(self, event):
        if event.widget is not self or self.closed:
            return
        geometry = self.winfo_rootx(), self.winfo_rooty(), self.winfo_width()
        if self._geometry != geometry:
            if self._geometry and self.buddy.clip:
                self.buddy.takeover()
                self.listen.set(False)
                self._note("Gesture stopped after moving. Listen again to resume Aurora.")
            self._geometry = geometry
            if self.popup.visible:
                self.popup.position()

    def _minimized(self, event):
        if event.widget is self and not self.closed:
            self.hide()

    def _restore(self, event):
        if event.widget is self and not self.closed:
            self.render()

    def _note(self, text, *, warn=False):
        if self._last_status != (text, warn):
            self._last_status = text, warn
            self.status.configure(text=text, fg="#ffc58a" if warn else DIM)

    def _update_status(self):
        b = self.buddy
        source = "Aurora" if b.epoch else "Local"
        if b.epoch:
            source += f" · {b.accepted} started · {b.skipped} skipped · {len(b.waiting)} waiting"
        self._note(f"{source}  ·  {b.audio}", warn="unavailable" in b.audio)

    def toggle_sound(self):
        self.sound.set(not self.sound.get())
        self.buddy.sound(self.sound.get())
        self.voice_button.configure(text="Sound on" if self.sound.get() else "Sound off",
                                    fg=MINT if self.sound.get() else BLUE)
        self._update_status()

    def pin(self):
        """Only the operator can request always-on-top, independently of cue content."""
        on = self.pinned.get()
        try:
            for surface in (self, self.popup.glass, self.popup.front):
                surface.attributes("-topmost", on)
            if self.popup.visible and self.popup.layered:
                self.popup.front.lift(self.popup.glass)
        except tk.TclError:
            self.pinned.set(False)
            for surface in (self.popup.front, self.popup.glass, self):
                try:
                    surface.attributes("-topmost", False)
                except tk.TclError:
                    pass
            self._note("Keep on top is unavailable on this display.", warn=True)

    def _local(self, text="", emote=""):
        self.buddy.preview(text, emote, target=self.buddy.stage)
        self.stopped = False
        self._update_status()
        self.render()

    def hint(self):
        self._local("Try the blue Review button on the right.", "look")

    def cheer(self, _event=None):
        self._local(emote="done")

    def welcome(self, _event=None):
        self._local(SAMPLE, "hey")

    def shortcut(self, event):
        if event.widget is self.character_choice:return
        if event.keysym == "space" and isinstance(event.widget, (tk.Button, tk.Checkbutton)):
            return
        if self.buddy.bubble:
            action = self.buddy.bubble.reading.shortcut(event.keysym)
            if action:
                self.control(action)
                return "break"

    def control(self, action):
        self.buddy.control(action)
        self.render()

    def dismiss(self):
        self.buddy.dismiss()
        self.render()
        self._update_status()

    def _cancel(self, name):
        timer = getattr(self, name)
        if timer:
            self.after_cancel(timer)
            setattr(self, name, None)

    def hide(self, _event=None):
        """Stop all Buddy effects and the standalone pad. Keep the controller reachable."""
        self._cancel("timer")
        self._cancel("poll")
        self.stopped = True
        self.buddy.hide()
        self.listen.set(False)
        self.sound.set(False)
        self.voice_button.configure(text="Sound off", fg=BLUE)
        self.popup.hide()
        if self.pinned.get():
            self.pinned.set(False)
            self.pin()
        if self._markup_window and not self._markup_window.closed:
            self._markup_window.hide()
        if self._shared_pad and not self._shared_pad.closed:
            self._shared_pad.hide()
        self._note("Bubble hidden  ·  Voice and listening off")
        self.render()
        return "break"

    def markup(self):
        if not self.standalone:
            existing = getattr(self.host, "_markup_window", None)
            pad = self.host.open_markup()
            if pad is not existing:
                self._shared_pad = pad
            return pad
        from aurora_avatar_markup_panel import MarkupWindow
        if self._markup_window is None or self._markup_window.closed:
            self._markup_window = MarkupWindow(self)
        else:
            self._markup_window.deiconify()
            self._markup_window.lift()
        return self._markup_window

    def visual_snapshot(self):
        snapshot = self.feed()["visual_cues"]
        self._schedule_poll()
        return snapshot

    def arm(self):
        self.buddy.disarm()
        if self.listen.get():
            try:
                self.buddy.arm(self.feed()["buddy_cues"])
            except (KeyError, OSError, ValueError):
                self.listen.set(False)
                self._note("No fresh Aurora cues. Start Aurora separately, then listen.", warn=True)
            else:
                self.stopped = False
                self._schedule_poll()
                self._update_status()
        else:
            self._update_status()
        self.render()

    def _schedule_poll(self):
        if not self.poll and not self.closed:
            self.poll = self.after(240, self._poll)

    def _poll(self):
        self.poll = None
        pad = self._markup_window
        visual = pad and not pad.closed and pad.board.listening
        if self.closed or not (self.buddy.epoch or visual):
            return
        try:
            data = self.feed()
            if visual:
                pad.receive(data["visual_cues"])
            if self.buddy.epoch:
                self.buddy.receive(data["buddy_cues"])
                self._update_status()
        except (OSError, KeyError, ValueError):
            self.buddy.disarm()
            self.listen.set(False)
            if visual:
                pad.hide()
            self._note("Feed lost or changed. Check Aurora and enable listening again.", warn=True)
        self.render()
        if self.buddy.epoch or (visual and pad.board.listening):
            self._schedule_poll()

    def _draw_stage(self, frame):
        moving = frame.phase, frame.pose, frame.lift, frame.mark, self.character.get()
        if moving != self._drawn:
            stage_frame(self.stage,frame,self.stage.winfo_width(),self.stage.winfo_height(),self.character.get())
            self._drawn = moving

    def render(self):
        if self.closed:
            return
        self._cancel("timer")
        if not self.winfo_ismapped():
            return
        try:
            b = self.buddy
            frame = b.frame()
            self._draw_stage(frame)
            if b.bubble:
                self.popup.show(frame, b.bubble, self.opacity.get() / 100)
            elif self.popup.visible:
                self.popup.hide()
            reading = b.bubble and not b.bubble.paused and not b.bubble.revealed
            if self.stopped:
                return
            if reading or (b.clip and not b.reduced):
                self.timer = self.after(33, self.render)
            elif not b.reduced or b.clip or b.waiting or (b.emote and b.clock()-b.started < 2.1):
                self.timer = self.after(166, self.render)
        except Exception:
            self.buddy.hide()
            self.listen.set(False)
            self.sound.set(False)
            self.voice_button.configure(text="Sound off", fg=BLUE)
            self.popup.hide()
            self._note("Display interrupted. Cues and sound are off.", warn=True)
            raise

    def edit(self):
        if self.editor is not None:
            self.editor.deiconify()
            self.editor.lift()
            return
        w = self.editor = tk.Toplevel(self, bg=NIGHT)
        w.transient(self)
        w.title("Say & tune  ·  Little Buddy")
        w.resizable(True, False)
        p = tk.Frame(w, bg=NIGHT, padx=16, pady=14)
        p.pack(fill="both", expand=True)
        _label(p, "Local preview", size=18, color=INK).pack(fill="x")
        _label(p, "Use blank lines for paragraphs. An empty draft uses the clip’s own words.",
               wraplength=448).pack(fill="x", pady=(3, 9))
        draft = self.text = tk.Text(p, wrap="word", undo=True, width=54, height=6, bg="#132942",
                                    fg=INK, insertbackground=INK, font=("Segoe UI", -15),
                                    padx=10, pady=6, bd=0, highlightbackground="#245578")
        draft.pack(fill="x")
        draft.insert("1.0", self.draft)
        self.edit_note = _label(p, "Sound starts muted. A clip plays once, even with several sections.",
                                color=MINT, wraplength=444)
        self.edit_note.pack(fill="x", pady=6)
        options = tk.Frame(p, bg=NIGHT)
        options.pack(fill="x")
        for i, (caption, var, choices) in enumerate((
                ("Voice clip", self.emote, ("Text only", *EMOTES)),
                ("Reading", self.mode, MODES),
                ("Letters / sec", self.speed, ("14", "24", "38", "54", "80", "120")),
                ("Pause (sec)", self.delay, ("0.6", "1.2", "1.8", "3", "5", "10")),
                ("Skip keys", self.keys, SHORTCUTS))):
            y, x = divmod(i, 2)
            _label(options, caption).grid(row=y, column=2*x, sticky="w", padx=(0, 5))
            ttk.Combobox(options, width=12, values=choices, textvariable=var, state="readonly").grid(
                row=y, column=2*x+1, padx=(0, 9), pady=4, sticky="ew")
            options.columnconfigure(2*x+1, weight=1)
        _toggle(options, "Reduced motion", self.reduce, self.motion).grid(row=2, column=2, columnspan=2)
        _label(p, "Glass opacity  ·  text and controls stay bright on Windows").pack(fill="x", pady=(8, 0))
        tk.Scale(p, from_=20, to=96, variable=self.opacity, orient="horizontal", bg=NIGHT, fg=BLUE,
                 highlightthickness=0, troughcolor="#234363", bd=0, command=lambda _: self.render()).pack(fill="x")
        _label(p, "Stream advances after a pause. Manual waits for Next. Pages shows each section "
                  "instantly. Full shows the entire message.\n\nRight finishes a section or moves on. "
                  "End shows all. Left goes back. Space pauses. Home replays text. Esc hides and stops. "
                  "These keys work in the reader or controller.", wraplength=443).pack(fill="x", pady=(7, 11))
        row = tk.Frame(p, bg=NIGHT)
        row.pack(fill="x")
        self.say_button = button(row, "Show bubble", self.say, accent=True)
        self.say_button.pack(side="left")
        button(row, "Clip only", lambda: self.say(clip_only=True)).pack(side="left", padx=6)
        button(row, "Apply & close", self.done_edit).pack(side="right")
        self.support = Support(row,p)
        w.protocol("WM_DELETE_WINDOW", self.done_edit)
        w.bind("<Control-Return>", lambda e: self.say())
        w.bind("<Escape>", lambda e: self.done_edit())

    def motion(self):
        self.buddy.reduced = self.reduce.get()
        if self.buddy.bubble:
            self.buddy.bubble.configure(self.buddy.reading,reduced=self.buddy.reduced)
        self.render()

    def _settings(self):
        b = self.buddy
        b.reading = Reading(self.mode.get(), int(self.speed.get()), float(self.delay.get()), self.keys.get())
        if b.bubble:
            b.bubble.configure(b.reading, reduced=b.reduced)
            self.render()

    def say(self, clip_only=False):
        self._settings()
        try:
            self._local("" if clip_only else self.text.get("1.0", "end-1c"),
                        "" if self.emote.get() == "Text only" else self.emote.get())
        except ValueError as exc:
            self.edit_note.configure(text=str(exc), fg="#ffc58a")
            return
        self.done_edit()

    def done_edit(self):
        self._settings()
        self.draft = self.text.get("1.0", "end-1c")
        self.editor.destroy()
        self.editor = self.text = self.edit_note = self.say_button = None

    def _destroyed(self, event):
        if event.widget is self:
            self._shutdown()

    def _shutdown(self):
        if self.closed:
            return
        self.closed = True
        self._cancel("timer")
        self._cancel("poll")
        self.buddy.close()
        self.popup.close()
        if self._markup_window and not self._markup_window.closed:
            self._markup_window.close()
        if self._shared_pad and not self._shared_pad.closed:
            self._shared_pad.hide()
        if getattr(self.host, "_little_buddy", None) is self:
            self.host._little_buddy = None
        self.lease.close()

    def close(self):
        if not self.closed:
            self._shutdown()
            self.destroy()
            if self.standalone:
                self.host.destroy()


def launch():
    root = tk.Tk()
    root.withdraw()
    try:
        root._little_buddy = BuddyWindow(root, standalone=True)
    except (ValueError, OSError) as exc:
        messagebox.showinfo("Little Buddy", str(exc), parent=root)
        root.destroy()
        return 1
    root.mainloop()
    return 0
