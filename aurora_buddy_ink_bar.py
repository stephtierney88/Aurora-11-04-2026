"""Cinder's compact operator bar and the matching offline JSON-lines renderer."""

from __future__ import annotations

import io
import json
import math
from contextlib import ExitStack
from importlib.util import find_spec
from queue import Empty
import sys
import tkinter as tk

from aurora_buddy_alpha import AlphaLayer
from aurora_buddy_feed import DisplayLease
from aurora_buddy_dial_panel import DialPanel
from aurora_buddy_route_panel import RoutePanel
from aurora_buddy_ink_edits import Edit
from aurora_buddy_ink_links import LinkRequest
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_cues import Cue, Flight, resolve_target
from aurora_buddy_ink_panel import MarkEditor
from aurora_buddy_ink_parts import PartsPanel
from aurora_buddy_scene_panel import ScenesPanel
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_link import Stdio
from aurora_buddy_live_ink import LiveInk, SCREEN, read_line
from aurora_buddy_speech import read_object
from aurora_buddy_water import ASSETS, ModelWorker, RiverRenderer, mesh_layout, read_mesh

from aurora_buddy_ink_guide import BRIEF, TOPICS, guide, next_id
from aurora_buddy_support import Support


def rehearse(stream, seconds=180, frame=None, image=None, mesh=None, *, scene=None, gesture=None):
    """Deterministic timed input. Never attach to an interactive session."""
    if frame and (frame.suffix.lower() != ".png" or frame.exists() or not frame.parent.is_dir()):
        raise ValueError("Choose a new .png in an existing directory.")
    with ExitStack() as owned:
        pos = 0.0
        clock = [1.0]
        session = LiveInk(clock=lambda: clock[0])
        owned.callback(session.close)
        mesh_data, session.mesh_parts = read_mesh(mesh) if mesh else (None, ())
        session.mesh_centers, session.mesh_origin = mesh_layout(mesh_data, session.mesh_parts)
        size = 1280, 720
        paint = InkPainter(size, image)
        session.image_ready = paint.asset is not None
        session.show(*size)
        if gesture is not None:
            if scene is not None:
                raise ValueError("Rehearse a scene or a gesture separately.")
            session.scenes.stage_gesture(gesture)
            session.scenes.deadline = 2. + seconds
        accepted = duplicates = 0
        renderer = sample = None

        def model_frame():
            """Sample a projected target on this simulated tick only with explicit PNG output."""
            nonlocal renderer, sample
            if not frame or session.model is None:
                return None
            if renderer is None:
                renderer = owned.enter_context(RiverRenderer(mesh_data))
            if not sample or sample.settings is not session.model or sample.sampled != clock[0]:
                sample = renderer.render(session.model, clock[0], size, limit=1152)
            session.links.observe(sample, size, clock[0])
            return sample

        if scene is not None:
            from aurora_buddy_scene_player import rehearse_scene
            pos, accepted = rehearse_scene(session, clock, scene, seconds, paint, mesh_data, model_frame)
        for number in range(1, 513) if scene is None else ():
            row = stream.readline(4097)
            if not row:
                break
            if len(row) > 4096 or number > 511:
                raise ValueError("Rehearsal size exceeded.")
            if not row.strip():
                continue
            data = read_object(row.decode("utf8"), limit=4096)
            if set(data) not in ({"at"}, {"at", "line"}):
                raise ValueError("Use at in seconds and optionally one line.")
            at = data["at"]
            if type(at) not in (int, float) or not pos <= at <= seconds:
                raise ValueError("Use nondecreasing times inside the session.")
            # Distinguish a new event from a simultaneous operator fence, even at time zero.
            stamp = max(2.0 + at, math.nextafter(clock[0], math.inf))
            if gesture is not None:
                from aurora_buddy_gesture import advance_until
                advance_until(session, clock, stamp, model_frame)
            # Sparse cue sheets omit intermediate display ticks. Visit an earlier
            # narration deadline once. A cancellation at the same instant wins.
            active = session.playback.current
            if active and active.due is not None and math.isclose(stamp, active.due, rel_tol=0., abs_tol=1e-9):
                # Decimal timestamps can reach the same instant via different
                # floating point additions. Deliver only after the control row.
                stamp = max(stamp, active.due)
            elif active and active.due is not None and clock[0] < active.due < stamp:
                clock[0] = active.due
                if active.parent or session.links.tracks:
                    model_frame()
                session.tick()
            clock[0] = stamp
            pos = at
            if frame and session.model:
                spec = read_line(data["line"]).value if "line" in data else None
                if (active and (active.parent or session.links.tracks)
                        or isinstance(spec, Cue) and (spec.follow or spec.watch)
                        or isinstance(spec, Flight) and spec.target or gesture is not None):
                    model_frame()
            if "line" in data:
                decision = session.submit(data["line"])
                accepted += decision == "accepted"
                duplicates += decision == "duplicate"
            if gesture is not None:
                # An explicit Stop at a scheduled boundary wins the tie.
                session.scenes.advance(session)
            session.tick()
        model = session.model
        report = dict(
            mode="headless",
            accepted=accepted,
            duplicates=duplicates,
            at=pos,
            mesh_layers=session.mesh_parts,
            layers=session.board.layers.status(),
            marks=session.mark_status(),
            area=session.region,
            model=model.model(session.clock()) if model else None,
            projected=False,
            recording=False,
            frame_saved=False,
        )
        if frame:
            rgba = paint.paint(session, model_frame=model_frame())
            blob = io.BytesIO()
            rgba.save(blob, format="PNG")
            with frame.open("xb") as f:
                f.write(blob.getvalue())
            report.update(frame_saved=True, size=list(size))
        report["tracking"] = session.tracking_status()
        report.update(session.cue_status())
        if model:
            report["motion3d"] = session.part_status()
        return report


class InkBar:
    """User controls projection. Optional client geometry, no input hooks or provider."""

    def __init__(self, root, seconds, image=None, streams=None, mesh=None, *, extendible=False):
        self.root = root
        self.ink = LiveInk()
        self.ink.caption_allowed = self.caption_allowed
        self.ink.scenes.prepare_3d = True
        self.layer = self.painter = self.worker = self.pipe = None
        self.lease = DisplayLease("projection")
        self.seconds = seconds
        self.extendible = extendible and not streams and seconds == 180
        self.limit = None
        self.image = image
        self.end = None
        self.done = False
        self.result = "closed"
        self.timer = None
        self.pending_view = None
        self.view_until = 0.
        self.quick_tick = False
        self.loading = False
        self.mesh, self.ink.mesh_parts = read_mesh(mesh) if mesh else (None, ())
        self.ink.mesh_centers, self.ink.mesh_origin = mesh_layout(self.mesh, self.ink.mesh_parts)
        self.last_frame = 0.0
        self.lag = 0
        self.compact = False
        self.quick = False
        self.playlist = None
        self.replay_start = None
        self.grid = tk.BooleanVar(root, False)
        self.steady = tk.BooleanVar(root, False)
        self.full = tk.BooleanVar(root, False)
        self.warm = tk.BooleanVar(root, False)
        self.reuse = tk.BooleanVar(root, True)
        self.auto_id = tk.BooleanVar(root, not streams)
        self.line = tk.StringVar(root)
        self.message = tk.StringVar(root, "Off   ·   Show starts only the local layer.")
        self.clock = tk.StringVar(root, self.remaining(seconds))
        root.title("Little Buddy   /   Cinder Live Ink")
        root.attributes("-topmost", True)
        root.resizable(False, False)
        dark = "#0a182b"
        self.mint = "#7cf3d1"
        root.configure(bg=dark)
        factor = min(
            1.62, max(0.86, min(root.winfo_screenwidth() / 1460, root.winfo_screenheight() / 860))
        )
        self.factor = factor
        self.font = ("Segoe UI", -round(14 * factor), "bold")
        small = ("Segoe UI", -round(12 * factor))
        pad = round(10 * factor)
        self.wrap = int(593 * factor)
        head = tk.Frame(root, bg=dark)
        self.head = head
        head.pack(fill="x", padx=pad, pady=(pad, 4))

        def label(parent, text, color):
            return tk.Label(parent, bg=dark, fg=color, font=self.font, text=text)

        label(head, "✦  CINDER", self.mint).pack(side="left")
        self.badge = tk.Label(head, textvariable=self.clock, bg=dark, fg="#ffe099",
                              font=self.font, width=10, padx=3, pady=3)
        self.badge.pack(side="left", padx=(pad, 4))
        self.options = tk.Frame(head, bg=dark)
        self.options.pack(side="left")
        for text, var in (
            ("Grid", self.grid),
            ("Steady", self.steady),
            ("Full pixels", self.full),
            ("Warm 3D", self.warm),
        ):
            tk.Checkbutton(
                self.options,
                text=text,
                variable=var,
                fg="#d5e4f0",
                font=small,
                selectcolor="#164c62",
                bg=dark,
                activebackground=dark,
                activeforeground=self.mint,
                bd=0,
                command=self.changed,
            ).pack(side="left")

        def button(parent, text, cmd, accent=False):
            return tk.Button(
                parent,
                text=text,
                command=cmd,
                bg=self.mint if accent else "#234361",
                fg=dark if accent else "white",
                activeforeground=dark,
                activebackground="#bcfff1",
                font=self.font,
                relief="flat",
                bd=0,
                padx=pad,
                pady=4,
                cursor="hand2",
            )

        self.cue_row = tk.Frame(root, bg="#12334a")
        self.cue_info = tk.Label(
            self.cue_row, text="", font=small, fg=self.mint, bg="#12334a", width=1, anchor="w",
        )
        self.cue_info.pack(side="left", fill="x", expand=True, padx=pad)
        self.cue_stop = None
        self.cue_key = None
        self.cue_label = ""
        self.stop = button(head, "Exit", self.exit)
        self.stop.pack(side="right", padx=(6, 0))
        self.toggle = button(head, "Show", self.show, True)
        self.toggle.pack(side="right")
        self.fold = button(head, "Compact", self.toggle_size)
        self.fold.pack(side="right", padx=6)
        self.quick_button = button(head, "Type", self.toggle_quick)
        self.extend = None
        if self.extendible:
            self.extend = button(head, "+1 min", self.add_time)
            self.extend.configure(state="disabled", font=small, padx=6, disabledforeground="#92aec3")
            self.extend.pack(side="left", padx=(4, 0))
        self.controls = controls = tk.Frame(root, bg=dark)
        controls.pack(fill="x", padx=pad, pady=(3, 3))
        self.entry = tk.Entry(
            controls,
            textvariable=self.line,
            font=("Consolas", -round(15 * factor)),
            relief="flat",
            width=32,
            bg="#eef7ff",
            fg=dark,
            insertbackground=dark,
            validate="key",
            validatecommand=(root.register(lambda v: len(v) <= 512), "%P"),
            invalidcommand=lambda: self.feedback("Line too long. Use at most 512 characters.", True),
        )
        self.entry.pack(side="left", ipady=7, fill="x", expand=True)
        self.send = button(controls, "Send", self.apply, True)
        self.send.pack(side="left", padx=6)
        self.marks_button = button(controls, "Marks", self.toggle_marks)
        self.parts_button = button(controls, "Parts", self.toggle_parts)
        self.scenes_button = button(controls, "Scenes", lambda: self.scenes.toggle())
        self.secondary = [self.marks_button, self.parts_button, self.scenes_button, button(controls, "Clear", self.clear)]
        self.route_button = button(controls, "Route", lambda: self.routes.toggle())
        if streams:
            self.secondary.insert(3,self.route_button)
        if not streams:
            self.teach_button = button(controls, "Teach", lambda: self.scenes.shortcut())
            self.secondary.insert(3, self.teach_button)
            self.secondary.insert(4, self.route_button)
            self.first_flight = button(controls, "2D demo", lambda: self.demo(flat=True))
            self.turbine_demo = button(controls, "3D demo", self.demo)
            self.secondary.extend((self.first_flight, self.turbine_demo))
        self.secondary.append(button(controls, "Guide", self.help))
        for control in self.secondary:
            control.pack(side="left", padx=(6, 0))
        self.entry.bind("<Return>", self.apply)
        self.entry.bind("<Control-a>", self.select_entry)
        self.strip = tk.Frame(root, bg=dark)
        self.strip.pack(fill="x", padx=pad, pady=(2, 3))
        self.auto = tk.Checkbutton(
            self.strip, text="Auto ID", variable=self.auto_id, font=small, bg=dark, fg=self.mint,
            activebackground=dark, activeforeground="white", selectcolor="#164c62", bd=0,
            command=self.preview, state="disabled" if streams else "normal",
        )
        self.auto.pack(side="left")
        self.fresh = button(self.strip, "Fresh ID", self.fresh_id)
        self.fresh.configure(font=small, padx=6, pady=2)
        self.fresh.pack(side="right")
        self.pick = button(self.strip, "Drag to window", None)
        self.pick.configure(font=small, cursor="crosshair", padx=6, pady=2)
        self.pick.pack(side="right", padx=4)
        self.pick.bind("<ButtonPress-1>", lambda _: self.feedback(
            "Release on window content. Hold Shift on release to pick a native control instead."))
        self.pick.bind("<ButtonRelease-1>", self.pick_window)
        self.object_pick = button(self.strip, "Drag to object", None)
        self.object_pick.configure(font=small, cursor="crosshair", padx=6, pady=2)
        self.object_pick.pack(side="right")
        self.object_pick.bind("<ButtonPress-1>", lambda _: self.feedback(
            "Release on a button, link or other accessible item. Hold the view still until verified."))
        self.object_pick.bind("<ButtonRelease-1>", self.pick_object)
        self.pending_object = None
        self.window_row = tk.Frame(root, bg="#12334a")
        self.window_info = tk.Label(self.window_row, text="", font=small,
                                    bg="#12334a", fg=self.mint, width=1, anchor="w")
        self.window_info.pack(side="left", padx=4, fill="x", expand=True)
        self.unpin = button(self.window_row, "Release", None)
        self.draft_pin = button(self.window_row, "Draft arrow", None)
        for control in (self.unpin, self.draft_pin):
            control.configure(font=small, padx=6, pady=3)
            control.pack(side="right", padx=2)
        self.pick_tag = self.pick_xy = self.pick_state = None
        self.hud = tk.Label(
            self.strip, bg=dark, fg="#a2d9f6", font=small, anchor="w", width=1, padx=6,
        )
        self.hud.pack(side="left", fill="x", expand=True)
        self.line.trace_add("write", self.preview)
        self.status = tk.Label(
            root,
            textvariable=self.message,
            fg="#bdcee3",
            width=1,
            font=small,
            anchor="w",
            justify="left",
            wraplength=self.wrap,
            bg=dark,
        )
        self.status.pack(fill="x", padx=pad, pady=(1, pad))
        self.status.bind("<Configure>", self.wrap_feedback)
        self.pad = pad
        self.dial_panel = DialPanel(self, small, button)
        self.editor = MarkEditor(self, small, button)
        self.parts = PartsPanel(self, small, button)
        self.scenes = ScenesPanel(self, small, button)
        self.routes = RoutePanel(self, small, button)
        self.examples = tk.Frame(root, bg=dark)
        self.topic_buttons = {}
        tabs = tk.Frame(self.examples, bg=dark)
        tabs.pack(fill="x", padx=pad, pady=3)
        for name in TOPICS:
            control = button(tabs, name, lambda name=name: self.topic(name))
            control.configure(font=small, padx=round(6 * factor))
            control.pack(side="left", padx=1, expand=True, fill="x")
            self.topic_buttons[name] = control
        self.hint = tk.Label(
            self.examples,
            font=small,
            fg="#bdeadd",
            bg=dark,
            wraplength=self.wrap,
            justify="left",
            anchor="w",
        )
        self.hint.pack(fill="x", padx=pad, pady=4)
        self.rows = tk.Frame(self.examples, bg=dark)
        self.rows.pack(fill="both", padx=pad)
        self.scroller = tk.Scrollbar(self.rows, orient="vertical")
        self.scroller.pack(side="right", fill="y")
        self.list = tk.Listbox(
            self.rows,
            font=("Consolas", -round(14 * factor)),
            height=6,
            selectbackground="#285267",
            highlightthickness=0,
            bg="#10233b",
            fg="white",
            bd=0,
            exportselection=False,
            yscrollcommand=self.scroller.set,
        )
        self.list.bind("<<ListboxSelect>>", self.choose)
        self.manual = tk.Text(
            self.rows,
            font=("Consolas", -round(13 * factor)),
            height=11,
            width=54,
            wrap="word",
            highlightthickness=0,
            bg="#10233b",
            fg="white",
            bd=0,
            padx=6,
            pady=5,
            state="disabled",
            yscrollcommand=self.scroller.set,
        )
        footer = tk.Frame(self.examples, bg=dark)
        footer.pack(fill="x", padx=pad, pady=pad)
        button(footer, "for_skydiver.md", self.read_manual).pack(side="left")
        self.support = Support(footer, self.examples, font=small, changed=self.position)
        button(footer, "Copy brief", self.copy_brief).pack(side="right")
        tk.Checkbutton(
            footer, text="Reuse still frames", variable=self.reuse, font=small,
            bg=dark, fg="#d5e4f0", selectcolor="#164c62",
            activebackground=dark, activeforeground=self.mint, bd=0,
        ).pack(side="right", padx=pad)
        tk.Label(
            footer, text="Pick a row to edit. Send once.", bg=dark, fg="#b1c4dd", font=small
        ).pack(pady=4)
        self.topic("Assets" if mesh else "Cinder")
        self.entry.insert(
            0, "1 model 50 48 58" if mesh else "1 fly 18 35 | Hi! I'm Cinder."
        )
        # Distinguish the untouched example from a person's unsent command.
        self.routes.pristine = True
        self.line.trace_add("write", self.routes.edited)
        root.protocol("WM_DELETE_WINDOW", self.exit)
        root.bind("<Escape>", self.exit)
        root.bind("<Unmap>", self.unmap, add="+")
        root.report_callback_exception = self.failed
        if streams:
            self.pipe = Stdio(*streams, self.ink.link)
            self.pipe.start()
            self.pipe.reply("waiting", control="show")
        root.update_idletasks()
        self.position()
        self.timer = root.after(70, self.refresh)

    @staticmethod
    def remaining(seconds):
        return "%02d:%02d" % divmod(max(0, math.ceil(seconds)), 60)

    def expired(self):
        """Recheck at the action boundary as well as on the periodic refresh."""
        if not self.done and self.end is not None and self.ink.clock() >= self.end:
            self.clock.set("00:00")
            self.exit()
        return self.done

    def caption_allowed(self):
        """Check the real display and stop fences immediately before delayed speech."""
        if not self.layer or self.done:
            return False
        self.layer.verify()
        active = self.ink.playback.current
        if active and active.key in self.ink.window.pins and not self.ink.window.matches():
            return False
        return (self.end is not None and self.ink.clock() < self.end
                and not (self.pipe and self.pipe.halt.is_set()))

    def check_picker(self):
        if not self.layer or self.ink.region != SCREEN:
            raise ValueError("Choose Show and Screen coordinates before dragging.")
        if self.scenes.take or self.ink.scenes.current or self.playlist is not None:
            raise ValueError("End the demo or scene first.")
        if self.ink.dial:
            raise ValueError("Dismiss the temporary dial before picking a window.")
        if self.ink.window.tag or self.pending_object:
            raise ValueError("Release the current window before picking another.")

    def bind_pick(self, source, point):
        """Ownership passes to WindowTrack, including on a rejected selection."""
        window = self.ink.window
        tag = window.select(source)
        try:
            self.pick_xy = window.local(*point)
        except ValueError:
            window.release("lost")
            raise
        if window.client.target:
            self.pick_xy = (500, 500)
        self.pick_tag = tag
        self.unpin.configure(text="Release", command=lambda: self.release_window(tag))
        self.draft_pin.configure(state="normal", command=lambda: self.draft_window(tag))
        self.sync_window()
        self.feedback(f"{window.client.scope.title()} selected. Draft arrow to preview, then Send. "
                      "Unprefixed marks stay on screen.")
        if self.pipe:
            self.pipe.reply("window_bound", **window.status())

    def pick_window(self, event):
        """An operator drag only selects geometry. Neither pick nor preview sends ink."""
        if self.expired():
            return
        try:
            self.check_picker()
            from aurora_buddy_window_win32 import PickedClient
            point = event.x_root, event.y_root
            self.bind_pick(PickedClient(self.layer, *point, child=bool(getattr(event, "state", 0) & 1)), point)
        except (ValueError, RuntimeError, OSError) as exc:
            self.feedback(str(exc) if isinstance(exc, ValueError) else "Could not measure that window.", True)

    def pick_object(self, event, *, expected=None):
        """Start one scoped accessibility read only on release of the object picker."""
        if self.expired():
            return
        try:
            self.check_picker()
            from aurora_buddy_object import PickedObject
            source = PickedObject(self.layer, event.x_root, event.y_root, clock=self.ink.clock,
                                  expected=expected)
        except (ValueError, OSError, RuntimeError) as exc:
            self.feedback(str(exc) if isinstance(exc, ValueError) else "Object reader unavailable.", True)
            return
        self.pending_object = source
        self.unpin.configure(text="Cancel", command=lambda: self.cancel_object(source))
        self.draft_pin.configure(state="disabled")
        self.window_info.configure(text="Checking object…   Keep it visible and still.")
        self.window_row.pack(after=self.head, fill="x", padx=self.pad, pady=(0, 3))
        self.feedback("Checking one item through Windows accessibility. No drawing sent.")

    def cancel_object(self, source):
        if source is not None and self.pending_object is source:
            self.pending_object = None
            self.window_row.pack_forget()
            source.close()
            self.feedback("Object pick cancelled.")

    def poll_object(self):
        """Use the painter's existing timer. A pending reader has no tag or drawing rights."""
        source = self.pending_object
        if source is None:
            return
        try:
            if (self.ink.window.tag or self.ink.region != SCREEN or self.scenes.take
                    or self.ink.scenes.current or self.playlist is not None):
                self.cancel_object(source)
                return
            self.layer.verify()
            if source.advance() and not self.stopping():
                self.pending_object = None
                self.window_row.pack_forget()
                self.bind_pick(source, source.point)
        except (ValueError, RuntimeError, OSError):
            self.cancel_object(source)
            self.feedback("No verified object. Try an exposed button or use Drag to window.", True)

    def release_window(self, tag):
        if self.expired() or tag != self.ink.window.tag:
            return
        self.ink.window.release()
        self.sync_window()
        self.feedback("Window released. Detached and screen marks remain.")

    def draft_window(self, tag):
        if self.expired() or tag != self.ink.window.tag:
            return
        x, y = self.pick_xy
        self.fill_cue(f"window {tag} arrow {x/10:g} {y/10:g}")

    def sync_window(self):
        if not self.pick_tag:
            return
        window = self.ink.window
        if self.pick_tag != window.tag:
            self.pick_tag = self.pick_xy = self.pick_state = None
            self.window_row.pack_forget()
            if not self.done:
                if window.last and window.last["state"] == "lost":
                    self.feedback("Window lost. Drag again to choose a new target.", True)
                if self.pipe and self.layer:
                    self.pipe.reply("window_released", **window.status())
                self.preview()
            return
        client = window.client
        bounds = client.bounds
        scope = client.scope.title()
        if client.target:
            bounds = client.target.element.bounds
            scope = "Object · " + client.target.element.role
        state = client.bounds, bounds, client.dpi, tuple(window.pins), self.compact
        if self.pick_state == state:
            return
        self.pick_state = state
        a, b, c, d = bounds.xyxy
        text = f"{scope} {self.pick_tag}  ·  {c-a:g}×{d-b:g}  ·  {len(window.pins)} pinned"
        if not self.compact:
            origin = "Center" if client.target else "Pick"
            text += f"  ·  {client.dpi} dpi  ·  {origin} {self.pick_xy[0]/10:g}%, {self.pick_xy[1]/10:g}%"
        self.window_info.configure(text=text)
        if not self.window_row.winfo_manager():
            self.window_row.pack(after=self.head, fill="x", padx=self.pad, pady=(0, 3))
        if self.line.get().strip():
            self.preview()

    def sync_cue(self):
        """Show the live identity even in compact mode. Never use a caption as status."""
        active = self.ink.playback.current
        if not active:
            if self.cue_key is not None:
                self.cue_row.pack_forget()
                self.cue_stop.destroy()
                self.cue_stop = self.cue_key = None
                self.cue_label = ""
            return
        key = active.key
        if self.cue_key != key:
            if self.cue_stop:
                self.cue_stop.destroy()
            self.cue_key = key
            self.cue_stop = tk.Button(
                self.cue_row, text="Stop cue", command=lambda: self.stop_cue(key),
                bg="#543142", fg="#fff3eb", activebackground="#713141", activeforeground="white",
                font=self.font, relief="flat", bd=0, padx=self.pad, pady=3, cursor="hand2",
            )
            self.cue_stop.pack(side="right")
            self.cue_row.pack(after=self.head, fill="x", padx=self.pad, pady=(0, 3))
        info = self.ink.playback.status(self.ink)
        phase = info["phase"].title()
        wait = f"Text in {info['wait_ms']/1000:.1f}s" if info["caption"] == "pending" else ""
        if self.compact:
            # Leave room for all 22 ID characters and the stop control.
            label = f"Cue {key}  ·  {wait or phase}"
        else:
            label = f"Cue {key}   ·   {phase}   ·   {active.tool}"
            if wait:
                label += f"   ·   {wait}"
            elif info["caption"] == "showing":
                label += "   ·   Text on"
        if label != self.cue_label:
            self.cue_info.configure(text=label)
            self.cue_label = label

    def stop_cue(self, key):
        """Interrupt exactly the displayed presentation, even if a new one raced the click."""
        if self.expired() or not self.layer:
            return
        try:
            self.ink.cancel_cue(key)
        except ValueError:
            self.sync_cue()
            return
        self.scenes.capture(stopped=key)
        if self.ink.scenes.current:
            # Like a manual correction, local Stop must win over later scheduled lines.
            self.ink.scenes.interrupt(self.ink, "stopped")
            self.scenes.sync()
            self.feedback(f"Stopped cue {key} and its scene. The drawing keeps its original expiry.")
        else:
            self.feedback(f"Stopped cue {key}. The drawing keeps its original expiry.")
        self.sync_cue()
        if self.pipe:
            self.pipe.reply("cue_stopped", **self.ink.cue_status())

    def extra_seconds(self, now):
        if (
            not self.extendible or self.pipe or self.done or not self.layer
            or self.playlist is not None or self.end is None or self.limit is None
            or not 0 < self.end - now <= 60
        ):
            return 0
        return min(60, max(0, int(self.limit - self.end)))

    def update_clock(self):
        if self.end is None or self.done:
            return
        now = self.ink.clock()
        left = self.end - now
        stamp = self.remaining(left) + (" left" if left <= 30 else "")
        if stamp != self.clock.get():
            self.clock.set(stamp)
        mood = "urgent" if left <= 10 else "warning" if left <= 30 else "normal"
        if mood != getattr(self, "clock_mood", None):
            self.clock_mood = mood
            fg, bg = {
                "normal": ("#ffe099", "#0a182b"),
                "warning": ("#18283b", "#ffd470"),
                "urgent": ("#ffffff", "#bb3246"),
            }[mood]
            self.badge.configure(bg=bg, fg=fg)
        if self.extend:
            enabled = bool(self.extra_seconds(now))
            if enabled != getattr(self, "_extension_enabled", None):
                self._extension_enabled = enabled
                self.extend.configure(state="normal" if enabled else "disabled")

    def add_time(self):
        """A local click in the last minute. No cue, rearm or external time authority."""
        if self.expired():
            return
        extra = self.extra_seconds(self.ink.clock())
        if extra:
            self.end += extra
            self.feedback("Added one minute to Cinder only. External timers are unchanged.")
        self.update_clock()

    def position(self):
        self.root.update_idletasks()
        x = (self.root.winfo_screenwidth() - self.root.winfo_reqwidth()) // 2
        y = self.root.winfo_screenheight() - self.root.winfo_reqheight() - round(112 * self.factor)
        if self.compact:
            x = self.root.winfo_screenwidth() - self.root.winfo_reqwidth() - round(32 * self.factor)
        self.root.geometry(f"+{max(0,x)}+{max(0,y)}")

    def toggle_size(self):
        """Keep the native owner, time limit and both stop controls visible."""
        self.compact = not self.compact
        self.quick = False
        if self.compact:
            self.scenes.close()
            self.routes.close()
            self.editor.close()
            self.parts.close()
            self.examples.pack_forget()
            self.options.pack_forget()
            self.controls.pack_forget()
            self.strip.pack_forget()
            self.status.pack_forget()
            self.fold.configure(text="Expand")
            self.quick_button.configure(text="Type")
            self.quick_button.pack(side="right", padx=(0, 3))
            self.fold.focus_set()
        else:
            self.quick_button.pack_forget()
            self.options.pack(side="left", before=self.stop)
            self.controls.pack_forget()
            self.strip.pack_forget()
            self.status.pack_forget()
            for control in self.secondary:
                control.pack(side="left", padx=(6, 0))
            self.controls.pack(fill="x", padx=self.pad, pady=(3, 3))
            self.strip.pack(fill="x", padx=self.pad, pady=(2, 3))
            self.status.pack(fill="x", padx=self.pad, pady=(1, self.pad))
            self.fold.configure(text="Compact")
            self.entry.focus_set()
        self.sync_cue()
        self.position()

    def toggle_quick(self):
        """Expose just the entry and feedback without expanding the full dock."""
        if not self.compact or self.done:
            return
        self.quick = not self.quick
        if self.quick:
            for control in self.secondary:
                control.pack_forget()
            self.controls.pack(fill="x", padx=self.pad, pady=3)
            self.strip.pack(fill="x", padx=self.pad, pady=(2, 3))
            self.status.pack(fill="x", padx=self.pad, pady=(1, self.pad))
            self.quick_button.configure(text="Fold")
            self.entry.focus_set()
        else:
            self.controls.pack_forget()
            self.strip.pack_forget()
            self.status.pack_forget()
            self.quick_button.configure(text="Type")
            self.fold.focus_set()
        self.position()

    def wrap_feedback(self, event):
        width = max(120, min(event.width - 6, self.wrap))
        if int(self.status.cget("wraplength")) != width:
            self.status.configure(wraplength=width)

    def demo(self, *, flat=False):
        """A local, opt-in rehearsal. No remote sender or active drawing may be displaced."""
        if self.pipe or self.playlist is not None or self.expired() or self.scenes.take or self.ink.scenes.current:
            return
        if self.pending_object or self.ink.window.tag:
            self.feedback("Release the current pick before starting a demo.", True)
            return
        duration, minimum = (20, 22) if flat else (30, 45)
        if not self.layer or self.ink.used or not self.end or self.end - self.ink.clock() < minimum:
            self.message.set(f"For the {duration}s demo, select Show on a fresh session with {minimum}s left.")
            return
        if not flat and self.worker is None and find_spec("playwright") is None:
            self.feedback("3D needs Playwright, Chrome and WebGL2. Try 2D demo or see README_LITTLE_BUDDY.md.", True)
            return
        try:
            file = "first-flight.jsonl" if flat else "riverlight.jsonl"
            rows = [
                read_object(row)
                for row in (ASSETS / file).read_text("utf8").splitlines()
                if row
            ]
            if not rows or len(rows) > 64 or rows[-1] != {"at": duration}:
                raise ValueError("Check the demonstration length.")
            last = 0.0
            for row in rows[:-1]:
                if (
                    set(row) != {"line", "at"}
                    or type(row["at"]) not in (int, float)
                    or not last <= row["at"] < duration
                ):
                    raise ValueError("Check the demonstration order.")
                cmd = read_line(row["line"])
                if flat and cmd.tool not in {"fly", "star", "cue", "attach", "look_at", "say", "slide",
                                            "remove", "orbit", "face", "pulse", "frame"}:
                    raise ValueError("Use only the standalone 2D tools.")
                last = row["at"]
        except (ValueError, OSError):
            self.message.set("The local demo could not be read.")
            return
        self.playlist = rows
        self.update_clock()
        self.replay_start = None
        self.entry.delete(0, "end")
        if not flat:
            self.warm.set(True)
            self.configure_canvas()
        self.message.set(("First flight   ·   20s" if flat else "Loading 3D   ·   30s")
                         + "   ·   Hide stops playback.")
        if not self.compact:
            self.toggle_size()

    def playback(self, now):
        if self.playlist is None or self.loading:
            return
        if self.replay_start is None:
            self.replay_start = now
        elapsed = now - self.replay_start
        while self.playlist and self.playlist[0]["at"] <= elapsed:
            row = self.playlist.pop(0)
            if "line" not in row or elapsed - row["at"] >= 1:
                self.hide()
                self.message.set(
                    "Local demo finished. Choose Show to draw. Reopen for another demo."
                    if "line" not in row else "Demo stopped after a delay."
                )
                return
            if self.issue(row["line"]) != "accepted":
                if self.layer:
                    self.hide()
                self.message.set("Demo interrupted.")
                return

    def help(self):
        self.routes.close()
        self.scenes.close()
        if self.examples.winfo_manager():
            self.examples.pack_forget()
        else:
            self.editor.close()
            self.parts.close()
            self.examples.pack(fill="x")
        self.position()

    def toggle_marks(self):
        if self.done or self.compact:
            return
        self.routes.close()
        self.scenes.close()
        if self.editor.frame.winfo_manager():
            self.editor.close()
        else:
            self.examples.pack_forget()
            self.parts.close()
            self.editor.frame.pack(fill="x")
            self.editor.sync(True)
        self.position()

    def toggle_parts(self):
        if self.done or self.compact:
            return
        self.routes.close()
        self.scenes.close()
        if self.parts.frame.winfo_manager():
            self.parts.close()
        else:
            self.examples.pack_forget()
            self.editor.close()
            self.parts.frame.pack(fill="x")
            self.parts.sync(True)
        self.position()

    def catalog(self):
        return guide(image=self.ink.image_ready, mesh=self.ink.mesh_parts, used=self.ink.used)

    def topic(self, name):
        self.current_topic = name
        for label, btn in self.topic_buttons.items():
            btn.configure(
                bg=self.mint if label == name else "#234361",
                fg="#0a182b" if label == name else "white",
            )
        info = self.catalog()["topics"][name]
        self.hint.configure(text=info["hint"][:178])
        self.manual.pack_forget()
        self.list.pack(fill="both", expand=True)
        self.scroller.configure(command=self.list.yview)
        self.list.delete(0, "end")
        for row in info["examples"]:
            self.list.insert("end", row)
        self.list.yview_moveto(0)

    def read_manual(self):
        """Only display the fixed, bounded local reference. Never execute links or cue text."""
        try:
            with (ASSETS.parents[1] / "for_skydiver.md").open("rb") as src:
                raw = src.read(24577)
            if len(raw) > 24576:
                raise ValueError("Manual exceeds the in-bar reader limit.")
            text = raw.decode("utf8")
        except (OSError, ValueError):
            self.message.set("Open for_skydiver.md from Aurora's root folder.")
            return
        for btn in self.topic_buttons.values():
            btn.configure(bg="#234361", fg="white")
        self.hint.configure(
            text="Local reference only. Choose a topic above to return to editable examples."
        )
        self.list.pack_forget()
        self.manual.pack(fill="both", expand=True)
        self.scroller.configure(command=self.manual.yview)
        self.manual.configure(state="normal")
        self.manual.delete("1.0", "end")
        self.manual.insert("1.0", text)
        self.manual.configure(state="disabled")
        self.manual.yview_moveto(0)
        self.position()

    def copy_brief(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(BRIEF)
        except tk.TclError:
            self.message.set("Clipboard unavailable. Read the examples in Guide.")
            return
        self.message.set("Brief copied. Add your goal and a time limit. Nothing sent.")

    def choose(self, _event):
        if self.list.curselection():
            line = self.list.get(self.list.curselection()[0])
            if self.current_topic == "Cues":
                self.fill_cue(line)
                return
            self.entry.delete(0, "end")
            self.entry.insert(0, f"{next_id(self.ink.used)} {line}")
            self.entry.focus_set()
            self.entry.select_range(0, "end")

    def fill_cue(self, body, *, check_target=False):
        """Stage a numbered cue without dispatch. Match retries even with Auto ID off."""
        if self.expired() or (check_target and not self.layer):
            return
        try:
            draft = prepare_entry(body, self.ink.used, automatic=True)
            if check_target:
                resolve_target(self.ink, draft.cmd.value.follow)
        except ValueError as exc:
            self.feedback(str(exc), True)
            return
        self.line.set(draft.line)
        self.entry.focus_set()
        self.entry.icursor("end")
        self.entry.xview_moveto(1)
        if draft.state(self.ink.used) == "duplicate":
            self.feedback("Already sent. Use Fresh ID only for an intentional repeat.", True)
        elif check_target:
            self.feedback("Draft only. Add | and an explanation for arrival, then Send once.")
        else:
            self.feedback("Draft only. Check the target, timing and text, then Send once.")

    def unmap(self, event):
        if event.widget == self.root and self.layer:
            self.hide()

    def failed(self, *_error):
        self.result = "interrupted"
        self.exit()

    def changed(self):
        self.ink.board.reduced = self.ink.buddy.reduced = self.steady.get()
        self.parts.sync(True)
        if self.routes.motion.opened:
            self.routes.refresh()
        if self.layer:
            self.configure_canvas()

    def configure_canvas(self):
        w, h = self.layer.size
        self.scale = 2 if (not self.full.get() and w >= 3200 and w % 2 == h % 2 == 0) else 1
        size = (w // self.scale, h // self.scale)
        if not self.painter or self.painter.size != size:
            self.painter = InkPainter(size, self.image)
            self.ink.image_ready = self.painter.asset is not None
            self.scenes.rebind()
            if self.current_topic == "Assets" and not self.manual.winfo_manager():
                self.topic("Assets")
        if self.warm.get() and self.worker is None:
            self.worker = ModelWorker(lambda: RiverRenderer(self.mesh), prepare=True)
            self.loading = True

    def show(self):
        if self.expired() or self.layer:
            return
        try:
            self.lease.acquire()
            self.layer = AlphaLayer(self.root)
            self.configure_canvas()
            if self.expired():
                return
            self.ink.show(*self.layer.size)
            if self.routes.visible():
                self.routes.owner = self.routes.surface()
                self.routes.refresh()
            if self.scenes.frame.winfo_manager():
                self.scenes.render()
            if self.end is None:
                started = self.ink.clock()
                self.end = started + self.seconds
                self.limit = started + (1800 if self.extendible else self.seconds)
            self.update_clock()
            self.preview()
            self.editor.sync(True)
            self.parts.sync(True)
            self.toggle.configure(text="Hide", command=self.hide)
            self.feedback("On   ·   Enter sends   ·   Esc here exits   ·   Only the local layer is timed.")
            if self.ink.scenes.scene and not self.ink.scenes.bound:
                self.feedback("Layer on. Scene paused because a linked asset changed. Check Scenes.", True)
            self.entry.focus_set()
            self.entry.select_range(0, "end")
            self.last_frame = 0.0
            self.lag = 0
            if self.pipe:
                self.pipe.reply(
                    "ready",
                    size=self.layer.size,
                    generation=self.ink.link.generation,
                    mesh_layers=self.ink.mesh_parts,
                    **self.ink.scenes.status(),
                )
        except (OSError, RuntimeError, ValueError, tk.TclError) as exc:
            self.hide()
            self.message.set((str(exc) or "Display unavailable.").splitlines()[0][:100])

    def hide(self):
        self.playlist = self.replay_start = None
        self.cancel_object(self.pending_object)
        self.cancel_view()
        layer, self.layer = self.layer, None
        try:
            if layer:
                layer.close()
        finally:
            self.lease.close()
            self.ink.hide()
            self.routes.close(reset=True)
            self.routes.sync()
            self.scenes.gestures.chosen = None
            self.dial_panel.sync()
            self.sync_window()
            if self.scenes.take:
                if self.done:
                    self.scenes.take = None
                else:
                    self.scenes.end_take(self.scenes.take)
            self.scenes.sync()
            self.scenes.close()
            self.sync_cue()
            self.editor.close()
            self.parts.close()
            self.painter = None
            self.grid.set(False)
            self.update_clock()
            self.toggle.configure(text="Show", command=self.show)
            self.feedback("Hidden   ·   Only Show here can reopen it.")
            self.entry.delete(0, "end")
            if self.pipe:
                self.pipe.reply("hidden")
            if self.worker:
                worker, self.worker = self.worker, None
                worker.close()
            self.loading = False
            if self.compact and not self.done:
                self.toggle_size()

    def clear(self):
        if self.expired():
            return
        self.cancel_object(self.pending_object)
        self.cancel_view()
        self.playlist = self.replay_start = None
        if self.layer:
            if self.scenes.take:
                self.scenes.end_take(self.scenes.take)
            self.ink.hide()
            self.routes.close(reset=True)
            self.routes.sync()
            self.scenes.gestures.chosen = None
            self.dial_panel.sync()
            self.sync_window()
            self.scenes.sync()
            self.sync_cue()
            if self.worker:
                self.worker.discard()
            self.ink.show(*self.layer.size)
            self.editor.sync(True)
            self.parts.sync(True)
            self.grid.set(False)
            self.entry.delete(0, "end")
            self.feedback(
                f"All layers cleared   ·   Next ID {next_id(self.ink.used)}   ·   Earlier IDs stay reserved."
            )
            if self.pipe:
                self.pipe.reply("cleared", generation=self.ink.link.generation)

    def select_entry(self, _event=None):
        self.entry.select_range(0, "end")
        return "break"

    def feedback(self, text, error=False):
        self.status.configure(fg="#ffb599" if error else "#cde4f4")
        self.message.set(text)

    def draft(self, line=None):
        return prepare_entry(
            self.line.get() if line is None else line,
            self.ink.used,
            automatic=self.auto_id.get() and not self.pipe,
        )

    def preview(self, *_):
        """Show the ID and projected location locally. Do not run the command."""
        if self.done:
            return
        used = self.ink.used
        fresh = next_id(used)
        text = self.line.get()
        fg = "#a2d9f6"
        repeat = False
        if not text.strip():
            prefix = "" if self.auto_id.get() and not self.pipe else fresh + " "
            hint = f"Try {prefix}point 44 45   ·   x y in %   ·   Next ID {fresh}"
        else:
            try:
                draft = self.draft()
                state = draft.state(used)
                cmd = draft.cmd
                prefix = "Auto ID" if draft.automatic else "ID"
                hint = f"{prefix} {cmd.key}   ·   {cmd.tool}"
                if isinstance(cmd.value, Edit):
                    hint += " " + cmd.value.ref
                if cmd.tool == "link":
                    hint += f"   ·   {cmd.value.source} × {cmd.value.gain} → {cmd.value.target}"
                elif cmd.tool == "unlink":
                    hint += "   ·   " + cmd.value[0] + ("   ·   restore" if cmd.value[1] else "   ·   hold")
                elif cmd.tool == "look_set":
                    hint += f"   ·   Center of {len(cmd.value.members)} targets"
                elif isinstance(cmd.value, LinkRequest):
                    hint += " " + " → ".join(v for v in (cmd.value.ref, cmd.value.source) if v)
                if isinstance(cmd.value, Cue):
                    spec = cmd.value
                    hint += f" {spec.flight} → {spec.drawing.tool}"
                    if spec.follow:
                        hint += " on " + spec.follow.source
                    if cmd.speech:
                        delay = 0 if spec.immediate or self.steady.get() else spec.duration
                        hint += f" · text +{delay/1000:g}s"
                if cmd.tool == "route":
                    curve, pace, ms = cmd.value[:3]
                    hint += f"   ·   {len(cmd.coords)//2} stops   ·   {ms/1000:g}s   ·   {curve}, {pace}"
                    if len(cmd.value) == 5:
                        hint += "   ·   Motion"
                    if self.layer:
                        self.ink.route_points(cmd)
                        self.ink.route_handles(cmd)
                if cmd.tool == "gesture":
                    gesture = self.ink.scenes.gesture
                    if not gesture or gesture.tag != cmd.value[0] or not self.scenes.gestures.matches():
                        raise ValueError("Review a current gesture in Scenes → Teach first.")
                    hint += f"   ·   {len(gesture.steps)} steps on {cmd.value[1].source}"
                if cmd.tool in ("recall", "add_scene"):
                    scene = self.ink.scenes.scene
                    if not scene or not self.ink.scenes.bound or scene.tag != cmd.value:
                        raise ValueError("Check the current tag and assets in Scenes.")
                    if cmd.tool == "add_scene" and not scene.can_add:
                        raise ValueError("Add layers needs a selected 2D scene.")
                    hint += f"   ·   {len(scene.steps)} steps   ·   {scene.duration / 1000:g}s"
                if state != "new":
                    repeat = state == "duplicate"
                    fg = "#ffcd82"
                    hint += "   ·   Already used" if state == "conflict" else "   ·   Duplicate"
                    hint += "   ·   Fresh ID, then Send"
                elif self.layer:
                    pos = draft.location(self.ink.region, self.layer.size, window=self.ink.window)
                    if pos:
                        hint += "   ·   " + pos
            except ValueError as exc:
                hint, fg = str(exc), "#ffcd82"
        self.fresh.configure(text="Repeat · Fresh ID" if repeat else "Fresh ID",
                             bg="#ffcd82" if repeat else "#234361", fg="#0a182b" if repeat else "white")
        self.hud.configure(text=hint, fg=fg)

    def fresh_id(self):
        """Fill, never dispatch. Intentional repeats require a separate Send."""
        if self.expired():
            return
        key = next_id(self.ink.used)
        try:
            new_line = self.draft().numbered(key) if self.line.get().strip() else key + " "
        except ValueError as exc:
            self.feedback(str(exc), True)
            return
        self.line.set(new_line)
        self.entry.focus_set()
        self.entry.icursor("end")
        self.entry.xview_moveto(0)
        self.feedback(f"ID {key} filled. Check the command before sending.")

    def apply(self, _event=None):
        if self.expired():
            return
        if not self.layer:
            self.feedback("Select Show first. No cue sent.", True)
            return
        if not self.entry.get().strip():
            return
        self.playlist = self.replay_start = None
        self.issue(self.entry.get(), manual=True)

    def issue(self, line, manual=False):
        if self.expired():
            return
        try:
            if manual:
                draft = self.draft(line)
                line = draft.line
            self.layer.verify()
            if self.expired():
                return
            prior_model = self.ink.model
            parsed = read_line(line)
            if parsed.key not in self.ink.used and self.ink.window.tag:
                self.ink.window.refresh()
            if (parsed.tool == "dial" and parsed.key not in self.ink.used
                    and (self.scenes.take or self.playlist is not None or self.pending_object)):
                raise ValueError("End the recording, demo or pending pick before using a dial.")
            if parsed.tool == "window" and self.scenes.take and parsed.key not in self.ink.used:
                raise ValueError("End the cue recording before using a window tag.")
            if parsed.tool == "gesture" and parsed.key not in self.ink.used:
                if self.scenes.take or self.playlist is not None or self.pending_object:
                    raise ValueError("End recording, demo or the pending pick before using a gesture.")
                if not self.scenes.gestures.matches():
                    raise ValueError("Review the current gesture in Scenes → Teach first.")
            if parsed.tool in ("recall", "add_scene") and self.scenes.take:
                raise ValueError("End the cue recording before playing a scene.")
            self.ink.scenes.deadline = self.end
            decision = self.ink.submit(line)
            if decision == "accepted" and self.scenes.take:
                self.scenes.capture(line)
            key = parsed.key
            if manual:
                if decision == "accepted":
                    self.routes.submitted(parsed)
                    self.entry.delete(0, "end")
                else:
                    self.select_entry()
                self.entry.focus_set()
            if decision=="accepted":
                if parsed.tool=="path_flow":
                    self.routes.flow.accepted(parsed)
                elif parsed.tool in ("screen","clear","region") and self.routes.flow.kind:
                    self.routes.close(reset=True)
            active = self.ink.board.layers.active
            run = self.ink.scenes.current
            if (self.ink.model or run and run.preparing) and self.worker is None:
                self.worker = ModelWorker(
                    lambda: RiverRenderer(self.mesh), warm_requested=True, prepare=True
                )
                self.loading = True
            if self.ink.model and self.loading and self.ink.warming is None:
                self.ink.warming = self.ink.clock()
            if decision == "accepted" and self.worker and self.ink.model is not prior_model:
                if self.ink.model is None:
                    self.cancel_view()
                    self.worker.discard()
                elif not self.loading and self.pending_view is None:
                    # A burst may change many parts. Coalesce only the render request.
                    self.pending_view = self.root.after_idle(self.request_view)
            if (decision == "accepted" and self.ink.model is prior_model and self.reuse.get()
                    and not self.pipe and self.timer is not None and not self.quick_tick):
                # A local mark can be drawn now. Advance the one existing timer
                # once, even if more commands arrive before it runs.
                self.root.after_cancel(self.timer)
                self.timer = self.root.after(2, self.refresh)
                self.quick_tick = True
            area = "Screen" if self.ink.region == SCREEN else "Region"
            if decision == "duplicate":
                self.feedback(f"Duplicate ID {key}   ·   Nothing replayed. To repeat, choose Fresh ID then Send.", True)
            else:
                changed = ""
                if isinstance(parsed.value, Edit):
                    changed = f"   ·   {parsed.value.name}@{parsed.value.revision + 1}"
                if isinstance(parsed.value, LinkRequest) and parsed.value.ref:
                    name, _, rev = parsed.value.ref.partition("@")
                    changed = f"   ·   {name}@{int(rev) + 1}"
                self.feedback(
                    f"Accepted ID {key}{changed}   ·   Next ID {next_id(self.ink.used)}   ·   {area}   ·   "
                    f"{active}   ·   {len(self.ink.board.suggestions)}/8 marks"
                    + ("   ·   Loading 3D…" if self.loading else "")
                )
            self.preview()
            self.editor.sync(True)
            self.parts.sync(True)
            self.sync_cue()
            self.sync_window()
            self.dial_panel.sync()
            self.scenes.sync()
            self.routes.sync()
            if self.pipe:
                self.pipe.reply("cue", id=key, decision=decision, layer=active, **self.ink.cue_status())
            return decision
        except ValueError as exc:
            self.feedback("Not sent   ·   " + str(exc)[:116], True)
            if self.pipe:
                self.pipe.reply("cue", decision="refused", reason="invalid or unavailable")
        except (RuntimeError, OSError, tk.TclError):
            self.hide()
            self.message.set("Projection interrupted. Check the display before using Show.")

    def pump(self):
        if self.pipe.halt.is_set():
            self.exit()
            return
        for _ in range(8):
            if self.expired():
                return
            try:
                stamp, generation, request = self.pipe.incoming.get_nowait()
            except Empty:
                break
            if self.pipe.halt.is_set():
                self.exit()
                break
            if (
                not self.layer
                or generation != self.ink.link.generation
                or not 0 <= self.ink.clock() - stamp < 1.0
                or set(request) not in ({"line"}, {"status"}, {"tools"}, {"cursor"})
            ):
                self.pipe.reply("cue", decision="refused", reason="stale, hidden or invalid")
            elif "cursor" in request:
                try:
                    self.routes.grips.offer(request["cursor"])
                    self.pipe.reply("cursor",decision="edited", **self.routes.grips.status())
                except ValueError:
                    self.pipe.reply("cursor",decision="refused",reason="cursor inactive, invalid or stale")
            elif "tools" in request:
                if request["tools"] is True:
                    self.pipe.reply("tools", **self.catalog())
                else:
                    self.pipe.reply("cue", decision="refused", reason="invalid")
            elif request == {"status": True} and request.get("status") is True:
                self.ink.tick()
                self.pipe.reply(
                    "status",
                    area=self.ink.region,
                    next_id=next_id(self.ink.used),
                    layers=self.ink.board.layers.status(),
                    marks=self.ink.mark_status(),
                    tracking=self.ink.tracking_status(),
                    motion3d=self.ink.part_status(),
                    model=self.ink.model.kind if self.ink.model else None,
                    loading=self.loading,
                    **self.routes.grips.status(),
                    **self.ink.cue_status(),
                )
            elif "status" in request:
                self.pipe.reply("cue", decision="refused", reason="invalid")
            else:
                self.issue(request["line"])

    def cancel_view(self):
        self.view_until = 0.
        if self.pending_view is not None:
            self.root.after_cancel(self.pending_view)
            self.pending_view = None

    def stopping(self):
        if self.expired():
            return True
        if self.pipe and self.pipe.halt.is_set():
            self.exit()
            return True
        return False

    def request_view(self):
        """Give the current view to the warm worker before the next timer tick."""
        self.pending_view = None
        if self.layer and self.worker and self.ink.model and not self.stopping():
            now = self.ink.clock()
            self.worker.request(self.ink.model, now, self.painter.size, self.steady.get())
            if self.reuse.get() and not self.pipe:
                self.view_until = now + .096

    def keep_clear(self, controller):
        """In painter pixels. A guided exercise can reserve its other owned controls too."""
        return (controller,)

    def draw(self):
        window = self.ink.window
        if window.tag:
            window.refresh()
        elif self.pending_object:
            self.poll_object()
            if not self.layer:
                return
        if not self.ink.playback.current and not self.ink.scenes.current:
            self.ink.tick()
        size = self.painter.size
        model_frame = None
        if self.worker and self.worker.failed:
            raise RuntimeError("3D renderer stopped.")
        if self.worker and self.worker.ready and self.loading:
            self.ink.ready()
            self.loading = False
            if not self.ink.model:
                self.message.set("3D ready   ·   Try 1 build 6")
            elif self.ink.model.mesh_parts:
                self.message.set(("3D ready   ·   " + ", ".join(self.ink.mesh_parts))[:84])
            else:
                self.message.set("3D ready   ·   Use a fresh ID for each instruction.")
        self.playback(self.ink.clock())
        if not self.layer:
            return
        sampled = None
        run = self.ink.scenes.current
        if run and not (run.preparing and self.loading):
            before = self.ink.model
            if before and self.worker:
                sampled = before
                model_frame = self.worker.sample(before, self.ink.clock(), size, self.steady.get())
                self.ink.links.observe(model_frame, size, self.ink.clock())
            self.ink.scenes.deadline = self.end
            self.ink.scenes.advance(self.ink)
            if self.worker and before and self.ink.model is None:
                self.worker.discard()
        if self.pending_view is not None:
            self.cancel_view()
        if self.ink.model and self.worker and self.ink.model is not sampled:
            model_frame = self.worker.sample(
                self.ink.model, self.ink.clock(), size, self.steady.get()
            )
        if self.ink.model is None:
            model_frame = None
        if model_frame is not None:
            self.view_until = 0.
        rect = self.layer.api.client_rect(self.layer.controller)
        a, b, c, d = tuple(int(k / self.scale) for k in rect)
        keep = (a - 8, b - round(36 * self.factor / self.scale), c + 8, d + 8)
        self.routes.sync(rect)
        avoid = self.keep_clear(keep)
        rendered = self.painter.paint(
            self.ink, model_frame=model_frame, grid=self.grid.get(), avoid=avoid,
            changes_only=self.reuse.get(),
        )
        if self.stopping():
            return
        expires = self.painter.rate_deadline
        if ((model_frame is not None and not model_frame.matches(
                self.ink.model, self.ink.clock(), self.steady.get()))
                or (expires is not None and self.ink.clock() >= expires)):
            # A slow composition can outlive the sample's lease. Also drop
            # dependent labels and gaze before presenting the surviving marks.
            rendered = self.painter.paint(self.ink, grid=self.grid.get(), avoid=avoid)
            if self.stopping():
                return
        if window.pins and not window.matches():
            # A move during composition must not leave the old position on the display.
            window.refresh()
            rendered = self.painter.paint(self.ink, model_frame=model_frame, grid=self.grid.get(), avoid=avoid)
            if window.pins and not window.matches():
                window.release("lost")
                rendered = self.painter.paint(self.ink, model_frame=model_frame, grid=self.grid.get(), avoid=avoid)
            if self.stopping():
                return
        if rendered is None:
            self.layer.verify()
        else:
            rendered.paste((0, 0, 0, 0), keep)
            self.layer.present(rendered, scale=self.scale)
        self.editor.sync()
        self.parts.sync()
        self.sync_cue()
        self.sync_window()
        self.dial_panel.sync()
        self.scenes.sync()

    def refresh_delay(self, elapsed):
        """Poll twice per 33 ms worker frame only for moving local links with spare time."""
        if not self.layer:
            return 92
        model = self.ink.model
        if (elapsed < 16 and not self.pipe and model and model.bindings and self.worker
                and self.worker.ready and self.reuse.get() and not self.steady.get()
                and model.moving(self.ink.clock())):
            return max(2, 16 - elapsed)
        return max(2, 24 - elapsed)

    def refresh(self):
        self.timer = None
        self.quick_tick = False
        now = self.ink.clock()
        if self.expired():
            return
        self.update_clock()
        if self.pipe:
            self.pump()
            if self.done:
                return
        if not self.layer and self.routes.motion.opened:
            # Use the existing idle cadence. The miniature never arms projection.
            self.routes.motion.sync()
        if self.layer:
            try:
                self.lag = self.lag + 1 if self.last_frame and now - self.last_frame > 0.55 else 0
                if self.lag >= 3:
                    raise RuntimeError("Display too slow.")
                self.last_frame = now
                self.draw()
            except Exception:
                failed_3d = self.worker and self.worker.failed
                self.hide()
                if failed_3d:
                    self.warm.set(False)
                    self.message.set("3D stopped. Check Playwright, Chrome and WebGL2. Warm 3D is off. "
                                     "Choose Show for 2D or reopen for a demo.")
                else:
                    self.message.set("Projection stopped. Check the display and WebGL2 before rearming.")
        elapsed = round(1000 * (self.ink.clock() - now))
        if not self.done:
            delay = self.refresh_delay(elapsed)
            # A single warm view change can land between normal refreshes.
            # Never run a faster idle loop or speed up the pipe.
            if self.layer and not self.pipe and self.view_until > self.ink.clock() and self.reuse.get():
                delay = min(delay, 7)
            self.timer = self.root.after(delay, self.refresh)

    def exit(self, *_):
        if self.done:
            return
        self.done = True
        try:
            if self.timer is not None:
                self.root.after_cancel(self.timer)
                self.timer = None
            self.hide()
        finally:
            self.ink.close()
            if self.pipe:
                self.pipe.reply("ended")
                self.pipe.close()
            self.root.quit()


def launch(seconds=180, headless=False, frame=None, image=None, stdio=False, mesh=None, *,
           extendible=False, scene_path=None, gesture_path=None):
    try:
        scene = gesture = None
        if gesture_path:
            from aurora_buddy_gesture import load as load_gesture
            gesture = load_gesture(gesture_path)
        if scene_path:
            from aurora_buddy_scene_file import load
            scene = load(scene_path)
        if headless:
            print(
                json.dumps(rehearse(None if scene else sys.stdin.buffer, seconds, frame, image, mesh,
                                    scene=scene, gesture=gesture), allow_nan=False)
            )
            return 0
        from aurora_buddy_overlay_check import setup

        setup()
        with ExitStack() as owned:
            for part in ("buddy", "visual"):
                lock = DisplayLease(part)
                lock.acquire()
                owned.callback(lock.close)
            root = tk.Tk()
            owned.callback(root.destroy)
            streams = None
            if stdio:
                streams = tuple(getattr(x.buffer, "raw", x.buffer) for x in (sys.stdin, sys.stdout))
            bar = InkBar(root, seconds, image, streams, mesh, extendible=extendible)
            owned.callback(bar.exit)
            if gesture:
                bar.scenes.gestures.stage(gesture)
                if not stdio:
                    bar.scenes.open()
                    bar.scenes.gestures.open()
            if scene:
                bar.scenes.review(scene)
                bar.scenes.open()
            root.mainloop()
            return 0 if bar.result == "closed" else 2
    except Exception as exc:
        # Do not echo private paths, speech or browser diagnostics to a machine caller.
        reason = (
            str(exc)[:140]
            if type(exc) is ValueError
            else "Check the local display, file or 3D dependency."
        )
        print(json.dumps(dict(status="stopped", reason=reason)))
        return 2
