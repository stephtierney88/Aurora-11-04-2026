"""Editable route map in the owning bar. Preview and undo never submit commands."""

from __future__ import annotations

from dataclasses import dataclass
import math
import tkinter as tk

from aurora_avatar_routes import MAX_POINTS, envelope, handle_name, profile_of
from aurora_buddy_motion_panel import MotionPanel
from aurora_buddy_flow_panel import FlowPanel
from aurora_buddy_route_grips import Handles, control_xy
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import next_id
from aurora_buddy_live_ink import SCREEN, percent, read_line
from aurora_buddy_route_preview import Preview, crosses, prepare


EXAMPLE = ((288, 244), (464, 365), (633, 162), (826, 286))
NAVY, TILE, DIM = "#0a182b", "#112941", "#b7d3e7"


def decimal(n):
    return f"{n//10}.{n%10}" if n % 10 else str(n // 10)


@dataclass(frozen=True)
class Draft:
    points: tuple = EXAMPLE
    index: int = 0
    handles: tuple = ()

    def control(self, name, point):
        slot = self.index * 2 + (name == "b")
        keep = tuple(row for row in self.handles if row[0] != slot)
        return Draft(self.points, self.index, tuple(sorted((*keep, (slot, *point)))))

    def reset_leg(self):
        return Draft(self.points, self.index, tuple(row for row in self.handles if row[0] // 2 != self.index))

    def remap(self, points, selected, order):
        # The two authored handles belong to the destination of their leg.
        lookup = {old: i for i, old in enumerate(order) if old is not None}
        grips = tuple(
            sorted((lookup[k // 2] * 2 + k % 2, x, y) for k, x, y in self.handles if k // 2 in lookup)
        )
        return Draft(tuple(points), selected, grips)

    def select(self, index):
        if not 0 <= index < len(self.points):
            raise ValueError("Choose a current point.")
        return Draft(self.points, index, self.handles)

    def change(self, point, *, insert=False):
        points = list(self.points)
        if insert:
            if len(points) >= MAX_POINTS:
                raise ValueError("Eight waypoints fit. Drag a point or remove one.")
            points.insert(self.index, point)
            order = list(range(len(self.points)))
            order.insert(self.index, None)
            return self.remap(points, self.index, order)
        elif points:
            points[self.index] = point
        else:
            points.append(point)
        return Draft(tuple(points), self.index, self.handles)

    def add(self, point):
        return Draft(self.points, len(self.points), self.handles).change(point, insert=True)

    def between(self):
        if len(self.points) < 2:
            raise ValueError("Click the map to add a destination.")
        i = min(self.index, len(self.points) - 2)
        mid = tuple(round((a + b) * 0.5) for a, b in zip(self.points[i], self.points[i + 1]))
        if mid in self.points[i : i + 2]:
            raise ValueError("Move these points apart before inserting between them.")
        return self.select(i + 1).change(mid, insert=True)

    def remove(self):
        if not self.points:
            return self
        points = self.points[: self.index] + self.points[self.index + 1 :]
        order = [i for i in range(len(self.points)) if i != self.index]
        return self.remap(points, min(self.index, max(0, len(points) - 1)), order)

    def reorder(self, delta):
        new = self.select(self.index + delta)
        points = list(self.points)
        points[self.index], points[new.index] = points[new.index], points[self.index]
        order = list(range(len(points)))
        order[self.index], order[new.index] = order[new.index], order[self.index]
        return self.remap(points, new.index, order)


class RoutePanel:
    """Map by default. Only locally armed handles accept desktop or virtual drags."""

    def __init__(self, bar, small, button):
        self.bar, self.factory, self.small = bar, button, small
        self.pristine = False
        self.frame = f = tk.Frame(bar.root, bg=NAVY)
        self.top = tk.Frame(f, bg=NAVY)
        self.top.pack(fill="x", padx=bar.pad, pady=(1, 4))
        self.controls = {}
        self.index_label = tk.Label(self.top, width=1, anchor="w", font=bar.font, fg=bar.mint, bg=NAVY)
        self.index_label.pack(side="left", fill="x", expand=True)

        def action(host, key, label, callback, *, accent=False, **pack):
            b = button(host, label, callback, accent)
            b.configure(font=small, padx=8, pady=3, disabledforeground="#839db1")
            b.pack(side="left", padx=(0, 4), **pack)
            self.controls[key] = b
            return b

        self.knob = "p"
        self.grips = Handles(self)
        self.bezier = tk.BooleanVar(bar.root, False)
        self.projection = tk.BooleanVar(bar.root, True)
        self.check = tk.Checkbutton(
            self.top,
            text="Show path",
            font=small,
            variable=self.projection,
            fg=bar.mint,
            bg=NAVY,
            activebackground=NAVY,
            activeforeground="white",
            selectcolor="#164c62",
            bd=0,
            command=self.refresh,
        )
        self.check.pack(side="left", padx=(3, 8))
        action(self.top, "example", "Example", self.example)
        action(self.top, "load", "Load entry", self.load)
        action(self.top, "undo", "Undo", lambda: self.history(-1))
        action(self.top, "redo", "Redo", lambda: self.history(1))
        action(self.top, "close", "Close", self.toggle)
        self.inputs = inputs = tk.Frame(f, bg="#102a40")
        inputs.pack(fill="x", padx=bar.pad, pady=(0, 4))

        def choice(host, label, variable, callback):
            chk = tk.Checkbutton(
                host,
                text=label,
                font=small,
                variable=variable,
                fg="white",
                bg=host["bg"],
                selectcolor="#176255",
                bd=0,
                activebackground="#176255",
                activeforeground="white",
                command=callback,
            )
            chk.pack(side="left", padx=(2, 6))
            return chk

        self.desktop = choice(
            inputs, "Grab on screen", self.grips.native, lambda: self.grips.toggle("native")
        )
        self.cursor = choice(
            inputs, "Virtual cursor", self.grips.virtual, lambda: self.grips.toggle("virtual")
        )
        self.mode_label = tk.Label(inputs, font=small, fg=bar.mint, bg=inputs["bg"], width=1, anchor="e")
        self.mode_label.pack(side="left", expand=True, fill="x", padx=bar.pad)
        self.flow = FlowPanel(self, small, button)
        self.body = body = tk.Frame(f, bg=NAVY)
        body.pack(fill="x", padx=bar.pad, pady=(0, bar.pad))
        self.map = tk.Canvas(
            body,
            width=round(325 * bar.factor),
            height=round(174 * bar.factor),
            bg="#071424",
            highlightthickness=1,
            highlightbackground="#41627e",
            highlightcolor=bar.mint,
            takefocus=True,
            cursor="crosshair",
        )
        self.map.pack(side="left", fill="both", expand=True, padx=(0, bar.pad))
        side = tk.Frame(body, bg=NAVY)
        side.pack(side="right", fill="y")

        def row():
            group = tk.Frame(side, bg=NAVY)
            group.pack(fill="x", pady=2)
            return group

        def entry(host, label, initial, width):
            tk.Label(host, text=label, font=small, bg=NAVY, fg=DIM).pack(side="left", padx=(1, 4))
            v = tk.StringVar(bar.root, initial)
            field = tk.Entry(host, width=width, textvariable=v, bg="#edf6ff", fg=NAVY, font=small, bd=0)
            field.pack(side="left", ipady=3, padx=(0, 6))
            if label=="Time ms":
                self.time_field=field
            field.bind("<Return>", lambda _: self.set_point())
            return v

        line = row()
        action(line, "prev", "‹", lambda: self.select(self.draft.index - 1))
        action(line, "next", "›", lambda: self.select(self.draft.index + 1))
        self.x = entry(line, "X %", "", 6)
        self.y = entry(line, "Y %", "", 6)
        action(line, "set", "Set point", self.set_point)
        line = row()
        for key, title, fn in (
            ("insert", "Insert", lambda: self.commit(self.draft.between)),
            ("earlier", "Earlier", lambda: self.commit(lambda: self.draft.reorder(-1))),
            ("later", "Later", lambda: self.commit(lambda: self.draft.reorder(1))),
            ("remove", "Remove", lambda: self.commit(self.draft.remove)),
        ):
            action(line, key, title, fn)
        line = row()
        self.ms = entry(line, "Time ms", "3800", 6)
        self.smooth, self.even = tk.BooleanVar(bar.root, True), tk.BooleanVar(bar.root, True)
        action(line, "curve", "Smooth", lambda: self.flip(self.smooth))
        action(line, "pace", "Even speed", lambda: self.motion.fallback())
        line = row()
        self.bezier_button = choice(line, "Bézier", self.bezier, self.shape)
        for kind, label in (("p", "Point"), ("a", "A"), ("b", "B")):
            action(line, kind, label, lambda k=kind: self.choose(k))
        action(line, "reset_leg", "Reset bend", lambda: self.commit(self.draft.reset_leg))
        self.summary = tk.Label(side, width=1, anchor="w", font=small, bg=NAVY, fg=bar.mint)
        self.summary.pack(fill="x", pady=(1, 0))
        self.hint = tk.Label(
            side,
            width=1,
            anchor="w",
            font=small,
            bg=NAVY,
            fg="#ffd482",
            wraplength=round(224 * bar.factor),
            justify="left",
        )
        self.hint.pack(fill="x", expand=True)
        self.hint.bind("<Configure>", self.fit_hint)
        line = row()
        action(line, "empty", "Start over", self.clear_points)
        action(line, "entry", "Draft line", self.write)
        fly = action(line, "fly", "Fly once", self.fly, accent=True)
        fly.bind("<ButtonPress-1>", self.arm, add="+")
        fly.bind("<ButtonRelease-1>", self.released, add="+")
        self.banner = tk.Frame(bar.root, bg="#103551")
        self.progress = tk.Label(self.banner, width=1, anchor="w", font=small, bg="#103551", fg=bar.mint)
        self.progress.pack(side="left", fill="x", expand=True, padx=bar.pad)
        self.stop = self.running = None
        self.trace_flight = False
        self.drag = self.held = self.preview = self.owner = None
        self.last = self.box = self.keep = self.saved_surface = None
        self.draft = Draft()
        self.past, self.future = [], []
        self.key = self.caption = self.loaded = ""
        self.updating = False
        self.motion = MotionPanel(self)
        self.map.bind("<Configure>", lambda _: self.refresh())
        self.map.bind("<ButtonPress-1>", self.press)
        self.map.bind("<B1-Motion>", self.move)
        self.map.bind("<ButtonRelease-1>", self.release)
        for event in ("<ButtonPress-3>", "<FocusOut>", "<Unmap>"):
            self.map.bind(event, self.cancel)
        self.map.bind("<KeyPress>", self.nudge)
        for value in (self.ms, self.x, self.y):
            value.trace_add("write", self.typed)

    def fit_hint(self, event):
        span = max(80, event.width - 9)
        if self.hint.winfo_pixels(self.hint["wraplength"]) != span:
            self.hint.configure(wraplength=span)

    def flip(self, variable):
        variable.set(not variable.get())
        self.refresh()

    def visible(self):
        return bool(self.frame.winfo_manager())

    def toggle(self):
        bar = self.bar
        if bar.done or bar.compact:
            return
        if self.visible():
            self.close()
        else:
            bar.examples.pack_forget()
            bar.editor.close()
            bar.parts.close()
            bar.scenes.close()
            self.trace_flight = False
            changed = self.saved_surface is not None and self.saved_surface != self.surface()
            if changed:
                self.close(reset=True)
            self.frame.pack(fill="x")
            bar.route_button.configure(bg="#176255")
            self.owner = self.surface()
            self.fill()
            if changed:
                bar.feedback("New drawing area. Example restored. Load entry to reuse a line here.")
            else:
                bar.feedback(
                    "Click to add a stop. Drag a number to move it. Only Fly once or Send starts the trip."
                )
        bar.position()

    def close(self, *, reset=False):
        self.motion.show(False, reposition=False)
        self.grips.disable()
        if reset:
            self.saved_surface = None
        elif self.visible() and self.bar.layer:
            self.saved_surface = self.owner
        if self.drag:
            self.draft = self.drag[0]
        self.drag = self.held = self.owner = self.last = self.preview = None
        self.keep = None
        self.bar.ink.route_preview = self.bar.ink.flows.preview = None
        self.frame.pack_forget()
        if reset:
            self.flow.reset()
            self.motion.reset()
        self.bar.route_button.configure(bg="#234361")
        if reset:
            self.knob = "p"
            self.bezier.set(False)
            self.draft = Draft()
            self.past.clear()
            self.future.clear()
            self.caption = self.key = self.loaded = ""
            self.ms.set("3800")
            self.smooth.set(True)
            self.even.set(True)

    def surface(self):
        ink = self.bar.ink
        return ink.link.generation, ink.region, tuple(ink.link.viewport)

    def size(self):
        if self.bar.layer:
            return tuple(self.bar.ink.link.viewport)
        return self.bar.root.winfo_screenwidth(), self.bar.root.winfo_screenheight()

    def typed(self, *_):
        if not self.updating and self.visible():
            self.grips.ticket = None
            self.refresh()

    def shape(self):
        if not self.bezier.get():
            self.knob = "p"
        self.fill()

    def choose(self, kind):
        if self.drag or not self.draft.points or kind != "p" and not self.bezier.get():
            return
        self.knob = kind
        self.fill()
        self.map.focus_set()

    def adjust(self, draft, point):
        if self.knob == "p":
            return draft.change(point)
        return draft.control(self.knob, point)

    def location_value(self, draft):
        if self.knob == "p":
            return draft.points[draft.index]
        return control_xy(self, draft, self.knob)

    def fill(self):
        self.grips.ticket = None
        if not self.draft.points:
            self.knob = "p"
        self.updating = True
        try:
            if self.draft.points:
                x, y = self.location_value(self.draft)
                self.x.set(decimal(x))
                self.y.set(decimal(y))
            else:
                self.x.set("")
                self.y.set("")
        finally:
            self.updating = False
        self.refresh()

    def reset(self, draft, curve="smooth", pace="even", ms=3800, key="", caption="", source="", profile=None):
        self.motion.reset(pace, profile)
        self.grips.disable()
        self.flow.reset()
        self.knob = "p"
        self.bezier.set(curve == "bezier")
        self.drag = self.held = None
        self.past.clear()
        self.future.clear()
        self.draft = draft
        self.key, self.caption, self.loaded = key, caption, source
        self.smooth.set(curve != "straight")
        self.even.set(pace == "even")
        self.updating = True
        self.ms.set(str(ms))
        self.fill()

    def example(self):
        self.reset(Draft())

    def clear_points(self):
        self.commit(lambda: Draft((), 0))

    def load(self):
        bar = self.bar
        try:
            source = bar.line.get()
            entry = bar.draft(source)
            cmd = entry.cmd
            if cmd.tool=="path_flow" and cmd.value.style:
                self.flow.load(cmd.coords,cmd.value.style,
                               f"{cmd.value.key}@{cmd.value.revision}" if cmd.value.key else "")
                self.caption,self.loaded=cmd.speech,source
                self.key="" if entry.automatic else cmd.key
                self.last=None
                self.refresh()
                bar.feedback("Flow loaded for preview. No effect committed.")
                return
            if cmd.tool != "route":
                raise ValueError("Load a route line or flow. The path command draws ink.")
            points = tuple(zip(cmd.coords[::2], cmd.coords[1::2]))
            handles = cmd.value[3] if len(cmd.value) >= 4 else ()
            self.reset(
                Draft(points, 0, handles),
                *cmd.value[:3],
                key="" if entry.automatic else cmd.key,
                caption=cmd.speech,
                source=source,
                profile=profile_of(cmd.value),
            )
            bar.feedback("Loaded. The original entry and its ID stay intact until you choose Draft line.")
        except ValueError as exc:
            bar.feedback(str(exc), True)

    def commit(self, create):
        try:
            new = create()
        except ValueError as exc:
            self.bar.feedback(str(exc), True)
            return
        if self.draft.points != new.points or self.draft.handles != new.handles:
            self.past = self.past[-39:] + [self.draft]
            self.future.clear()
        self.draft = new
        self.drag = None
        self.fill()

    def history(self, direction):
        if self.motion.opened:
            self.motion.history(direction)
            return
        src, dst = (self.past, self.future) if direction < 0 else (self.future, self.past)
        if src:
            dst.append(self.draft)
            self.draft = src.pop()
            self.drag = None
            self.fill()

    def select(self, index):
        self.knob = "p"
        self.draft = self.draft.select(index)
        self.fill()

    def candidate(self):
        if self.drag:
            return self.draft
        if not self.draft.points:
            raise ValueError("Click the map to add your first stop.")
        xy = percent(self.x.get()), percent(self.y.get())
        if xy == self.location_value(self.draft):
            return self.draft
        return self.adjust(self.draft, xy)

    def set_point(self):
        self.commit(self.candidate)
        return "break"

    def command(self, draft):
        coords = " ".join(decimal(n) for p in draft.points for n in p)
        curve = "smooth" if self.smooth.get() else "straight"
        if self.bezier.get():
            curve = "bezier"
        ms = self.ms.get()
        if self.flow.kind:
            body=self.flow.command(coords,curve,ms)
        elif not ms.isascii() or not ms.isdigit() or len(ms) > 4:
            raise ValueError("Enter a duration in whole milliseconds.")
        else:
            body = f"route {coords} curve={curve} {self.motion.settings()} ms={ms}"
        if self.bezier.get():
            for slot, x, y in draft.handles:
                body += f" {handle_name(slot)}={decimal(x)},{decimal(y)}"
        if self.caption:
            body += " | " + self.caption
        return (self.key + " " if self.key else "") + body

    def checked(self, draft, origin=None, *, remember=False):
        body = self.command(draft)
        cmd = read_line(body if self.key else "preview " + body)
        if self.flow.kind:
            return self.flow.preview(cmd,draft,remember=remember)
        return prepare(
            self.bar.ink,
            cmd,
            self.size(),
            draft.index,
            origin=origin,
            knob=self.knob,
            cursor=self.grips.mode == "virtual",
        )

    def entry(self):
        line = self.command(self.candidate())
        return prepare_entry(line, self.bar.ink.used, automatic=not self.key)

    def edited(self, *_):
        self.pristine = False
        self.grips.ticket = None

    def can_draft(self):
        entry = self.bar.line.get()
        return self.pristine or not entry.strip() or entry == self.loaded

    def write(self):
        bar = self.bar
        try:
            draft = self.entry()
            if not self.can_draft():
                raise ValueError("Your entry has changed. Clear it or load it before drafting a route.")
            line = self.command(self.candidate()) if bar.auto_id.get() and not self.key else draft.line
            bar.line.set(line)
            self.loaded = line
            bar.entry.focus_set()
            bar.feedback("Draft only. Check the line and ID, then Send.")
        except ValueError as exc:
            bar.feedback(str(exc), True)

    def identity(self):
        return (
            self.surface(),
            len(self.bar.ink.used),
            self.bar.line.get(),
            self.draft,
            self.ms.get(),
            self.smooth.get(),
            self.even.get(),
            self.x.get(),
            self.y.get(),
            self.knob,
            self.bezier.get(),
            self.flow.identity(),
            self.motion.values(), self.motion.opened,
        )

    def submitted(self, cmd):
        """Detach a consumed entry, including a Fresh ID repeat, from the next edit."""
        if cmd.tool in ("route","path_flow") and self.loaded:
            old = prepare_entry(self.loaded, {}, automatic=True).cmd
            if (cmd.coords, cmd.value, cmd.speech) == (old.coords, old.value, old.speech):
                self.loaded = self.key = ""

    def arm(self, _event):
        self.held = self.identity()

    def released(self, _event):
        # A release outside the button never invokes fly. Retire only this press.
        if self.held is not None:
            self.bar.root.after_idle(self.forget_press, self.held)

    def forget_press(self, press):
        if self.held is press:
            self.held = None

    def fly(self):
        bar = self.bar
        held, self.held = self.held, None
        if (
            bar.expired()
            or not bar.layer
            or self.drag
            or self.motion.drag
            or not self.visible()
            or self.owner != self.surface()
            or held is not None
            and held != self.identity()
        ):
            return
        try:
            item = self.entry()
            state = item.state(bar.ink.used)
            if self.loaded and self.loaded != bar.line.get():
                raise ValueError("Entry changed. Reload before flying.")
            if state != "new":
                reason = "Duplicate" if state == "duplicate" else "ID conflict"
                if not self.can_draft():
                    raise ValueError(
                        reason + ". Kept your other draft. Clear the entry before drafting this route."
                    )
                bar.line.set(item.line)
                self.loaded = item.line
                raise ValueError(
                    reason + ". Nothing flew. For an intentional repeat use Fresh ID, then Send."
                )
            self.commit(self.candidate)
            bar.playlist = bar.replay_start = None
            if bar.issue(item.line) == "accepted":
                if self.loaded or self.pristine:
                    bar.line.set("")
                    self.loaded = ""
                self.key = ""
                self.sync()
        except ValueError as exc:
            bar.feedback(str(exc), True)

    def local(self, event):
        if not self.box:
            return None
        x, y, w, h = self.box
        if not x <= event.x <= x + w or not y <= event.y <= y + h:
            return None
        return round((event.x - x) * 1000 / w), round((event.y - y) * 1000 / h)

    def location(self, point):
        a, b, w, h = self.box
        return a + w * point[0] / 1000, b + h * point[1] / 1000

    def press(self, event):
        point = self.local(event)
        if point is None or self.drag or not self.visible():
            return
        self.map.focus_set()
        if self.bezier.get() and self.draft.points:
            for knob in ("a", "b"):
                center = self.location(control_xy(self, self.draft, knob))
                if math.dist(center, (event.x, event.y)) <= max(6, 8 * self.bar.factor):
                    self.choose(knob)
                    self.drag = self.draft, self.surface(), len(self.bar.ink.used), (event.x, event.y)
                    self.refresh()
                    return
        self.knob = "p"
        distance, i = min(
            ((math.dist(self.location(p), (event.x, event.y)), i) for i, p in enumerate(self.draft.points)),
            default=(float("inf"), -1),
        )
        if distance > max(10, 12 * self.bar.factor):
            self.commit(lambda: self.draft.add(point))
            return
        self.select(i)
        self.drag = self.draft, self.surface(), len(self.bar.ink.used), (event.x, event.y)
        self.refresh()

    def move(self, event):
        point = self.local(event)
        if self.drag and not self.grips.press and point is not None:
            self.draft = self.adjust(self.drag[0], point)
            self.fill()

    def release(self, event):
        if not self.drag or self.grips.press:
            return
        original, owner, used, pressed = self.drag
        point = self.local(event)
        if (
            point is None
            or owner != self.surface()
            or used != len(self.bar.ink.used)
            or self.bar.expired()
            or not self.visible()
        ):
            self.cancel()
            return
        changed = original if math.dist(pressed, (event.x, event.y)) < 2 else self.adjust(original, point)
        self.drag, self.draft = None, original
        self.commit(lambda: changed)

    def cancel(self, _event=None):
        if self.grips.press:
            if _event is None:
                self.grips.off()
            return
        if self.drag:
            self.draft = self.drag[0]
            self.drag = None
            self.fill()

    def nudge(self, event):
        if self.drag or not self.draft.points:
            return
        if event.keysym == "Delete":
            self.commit(self.draft.remove if self.knob == "p" else self.draft.reset_leg)
            return "break"
        delta = {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.get(event.keysym)
        if delta:
            step = 10 if event.state & 1 else 1
            point = tuple(p + step * d for p, d in zip(self.location_value(self.draft), delta))
            if all(0 <= v <= 1000 for v in point):
                self.commit(lambda: self.adjust(self.draft, point))
            return "break"

    def draw_map(self, draft, preview):
        canvas = self.map
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        margin = max(10, round(11 * self.bar.factor))
        if min(width, height) <= 2 * margin:
            self.box = None
            return
        w, h = self.size()
        left, top, right, bottom = self.bar.ink.region
        sx, sy = (right - left) * w / 1000, (bottom - top) * h / 1000
        unit = min((width - 2 * margin) / sx, (height - 2 * margin) / sy)
        x, y = (width - sx * unit) / 2, (height - sy * unit) / 2
        self.box = x, y, sx * unit, sy * unit
        canvas.create_rectangle(x, y, x + sx * unit, y + sy * unit, fill=TILE, outline="#59748f")
        for n in (250, 500, 750):
            for a, b in (((n, 0), (n, 1000)), ((0, n), (1000, n))):
                canvas.create_line(*self.location(a), *self.location(b), fill="#23415d")

        def local_pixel(p):
            return x + (p[0] - left * w / 1000) * unit, y + (p[1] - top * h / 1000) * unit

        mx, my = envelope((w, h))
        limits = (
            max(left * w / 1000, mx),
            max(top * h / 1000, my),
            min(right * w / 1000, w - mx),
            min(bottom * h / 1000, h - my),
        )
        if not self.flow.kind and limits[0] < limits[2] and limits[1] < limits[3]:
            canvas.create_rectangle(
                *local_pixel(limits[:2]), *local_pixel(limits[2:]), outline="#48647a", dash=(3, 4)
            )
        if preview:
            plan = preview.plan
            points = [local_pixel(p) for p in plan.guide.samples]
            if len(points) > 1:
                canvas.create_line(*points, width=max(1, round(2 * self.bar.factor)), fill="#79ffe1")
            a, b = points[0]
            if x <= a <= x + sx * unit and y <= b <= y + sy * unit:
                canvas.create_oval(a - 5, b - 5, a + 5, b + 5, fill="#10283e", outline="white", width=2)
        if draft.points and self.bezier.get():
            i = draft.index
            for k in ("a", "b"):
                u, v = self.location(control_xy(self, draft, k))
                source = preview.plan.stops[i + (k == "b")] if preview else None
                if source:
                    start = local_pixel(source)
                    if x <= start[0] <= x + sx * unit and y <= start[1] <= y + sy * unit:
                        canvas.create_line(*start, u, v, fill="#a9cffd", dash=(4, 3))
                self.paint_handle(u, v, k)
        for i, point in enumerate(draft.points):
            a, b = self.location(point)
            color = "#ffcf77" if i == draft.index and self.knob == "p" else self.bar.mint
            radius = max(8, round(10 * self.bar.factor))
            canvas.create_oval(a - radius, b - radius, a + radius, b + radius, fill=color, outline=NAVY)
            canvas.create_text(a, b, text=str(i + 1), fill=NAVY, font=self.small)

    def paint_handle(self, x, y, k):
        size = max(7, round(9 * self.bar.factor))
        color = "#ffcf77" if self.knob == k else "#add5ff"
        self.map.create_polygon(x - size, y, x, y - size, x + size, y, x, y + size, fill=color, outline=NAVY)
        self.map.create_text(x, y, text=k.upper(), fill=NAVY, font=self.small)

    def refresh(self, keep=None):
        if not self.visible() or self.bar.done:
            return
        ink = self.bar.ink
        if keep is not None:
            self.keep = keep
        if self.owner != self.surface():
            self.close(reset=True)
            self.bar.feedback("Display or region changed. Reopen Route for the new area.", True)
            return
        self.grips.tick()
        if self.drag and self.drag[2] != len(ink.used):
            self.cancel()
            return
        size = self.size()
        origin = None if self.flow.kind else ink.board.character_frame(size)[0] if self.bar.layer else ink.board.avatar_at
        key = (
            self.draft,
            self.drag,
            self.x.get(),
            self.y.get(),
            self.ms.get(),
            self.smooth.get(),
            self.even.get(),
            self.projection.get(),
            self.knob,
            self.bezier.get(),
            self.grips.mode,
            self.flow.identity(),
            self.motion.values(), self.motion.opened, bool(self.motion.drag),
            bool(self.motion.undo), bool(self.motion.redo),
            self.can_draft(),
            tuple(v.ref for v in ink.flows.live.values()),
            tuple(sorted(ink.board.layers.hidden)),
            tuple(sorted(ink.board.layers.locked)),
            ink.board.layers.active,
            size,
            self.keep,
            origin,
            self.bar.layer is not None,
            self.grips.available(),
            ink.board.reduced,
            self.map.winfo_width(),
            self.map.winfo_height(),
            bool(self.past),
            bool(self.future),
        )
        if key == self.last:
            return
        self.last = key
        draft = self.draft
        self.preview = None
        ready = bool(self.bar.layer)
        try:
            draft = self.candidate()
            self.preview = self.checked(draft, origin, remember=True)
            plan = self.preview.plan
            summary = (
                f"{self.preview.ms / 1000:g} s   ·   {plan.length:.0f} px   ·   "
                f"{max(0, math.floor(plan.guide.clearance+1e-8))} px edge clearance"
            )
            if not ready:
                hint = "Choose Show above to enable Fly once."
            elif ink.board.reduced:
                hint = "Steady is on. Turn it off to see motion."
            elif self.bezier.get():
                hint = "Drag A or B to shape the leg into this point."
            elif self.grips.mode == "virtual":
                hint = "Use the map arrows or X and Y. Desktop clicks pass through."
            elif self.keep and crosses(plan, self.keep):
                hint = "Near the bar. Fly once folds the editor."
            else:
                hint = "Click to add. Drag to move. The amber point is selected."
        except ValueError as exc:
            summary, hint = "Edit route", str(exc)
        ink.route_preview = self.preview if self.projection.get() and ready else None
        if not self.motion.opened:
            self.draw_map(draft, self.preview)
        self.grips.draw(self.preview)
        available = self.grips.available() and self.preview and not self.drag and not self.held
        for btn, flag in ((self.desktop, self.grips.native), (self.cursor, self.grips.virtual)):
            btn.configure(state="normal" if available or flag.get() else "disabled")
        self.bezier_button.configure(state="disabled" if self.drag else "normal")
        index, count = self.draft.index, len(self.draft.points)
        scope = "Screen" if ink.region == SCREEN else "Region"
        context = "Motion" if self.motion.opened else (f"Point {index+1} of {count}" if count else "Empty")
        self.index_label.configure(text=f"Route   /   {scope}   ·   {context}")
        self.controls["curve"].configure(
            text="Bézier" if self.bezier.get() else "Smooth" if self.smooth.get() else "Straight"
        )
        self.controls["set"].configure(text="Set point" if self.knob == "p" else "Set " + self.knob.upper())
        for key in ("a", "b", "p"):
            self.controls[key].configure(bg="#176255" if self.knob == key else "#234361")
        self.controls["pace"].configure(text="Timing A/B" if self.motion.values()[0]==2 else
                                        "Even speed" if self.even.get() else "Ease ends")
        self.summary.configure(text=summary)
        self.hint.configure(text=hint)
        enabled = dict(
            prev=index > 0,
            next=index + 1 < count,
            earlier=index > 0,
            later=index + 1 < count,
            insert=1 < count < MAX_POINTS,
            remove=count,
            empty=count,
            set=count,
            undo=self.motion.undo if self.motion.opened else self.past,
            redo=self.motion.redo if self.motion.opened else self.future,
            entry=self.preview,
            curve=not self.bezier.get(),
            p=count,
            a=count and self.bezier.get(),
            b=count and self.bezier.get(),
            reset_leg=self.bezier.get() and any(k // 2 == index for k, _, _ in self.draft.handles),
            pace=not self.flow.kind,
            fly=self.preview and ready and (self.flow.kind or not ink.board.reduced),
        )
        for name, button in self.controls.items():
            ok = bool(enabled.get(name, True)) and not self.drag
            button.configure(state="normal" if ok else "disabled")
            if name == "fly":
                button.configure(bg=self.bar.mint if ok else "#234361")

        self.flow.refresh(ready)
        self.motion.refresh(self.preview, hint)

    def stop_flight(self, expected):
        bar = self.bar
        if bar.expired() or not bar.layer or bar.ink.active_route is not expected:
            return
        ink = bar.ink
        if ink.board.motion.move is not expected[1]:
            return
        run = ink.scenes.current
        if run and run.move is expected[1]:
            bar.scenes.cancel(run.key)
        elif run or len(ink.used) >= 320:
            # A local stop must still work with a full ledger and must not
            # interrupt an unrelated gesture which did not own this movement.
            ink.board.motion.move = ink.active_route = None
        else:
            bar.issue(f"{next_id(ink.used)} stop_motion")
        self.sync()

    def sync(self, keep=None):
        self.flow.sync()
        bar, ink = self.bar, self.bar.ink
        current = ink.active_route
        if current and (current[1] is not ink.board.motion.move or ink.clock() >= current[1].until):
            current = ink.active_route = None
        if self.running is not current:
            self.trace_flight = bool(current and self.visible() and self.projection.get())
            if current and self.visible():
                self.close()
            if self.stop:
                self.stop.destroy()
                self.stop = None
            self.running = current
            if current:
                self.stop = self.factory(self.banner, "Stop flight", lambda: self.stop_flight(current))
                self.stop.configure(font=self.small, bg="#76364a", padx=bar.pad, pady=3)
                self.stop.pack(side="right")
                self.banner.pack(after=bar.head, fill="x", padx=bar.pad, pady=(0, 3))
            else:
                self.banner.pack_forget()
            if not bar.done:
                bar.position()
        if current:
            key, move, _ = current
            left = max(0, move.duration - (ink.clock() - move.start))
            path = move.flight[0]
            phase = (
                f"{left:.1f} s"
                if left > 0
                else "Returning" if ink.clock() >= move.until - 0.30 else "Arrived"
            )
            label = f"Route {key}   ·   {len(path.points)} stops   ·   {phase}"
            if self.progress.cget("text") != label:
                self.progress.configure(text=label)
        if self.visible():
            self.refresh(keep)
            self.motion.sync()
        elif current and self.trace_flight:
            if ink.route_preview is None:
                ink.route_preview = Preview(
                    path.plan(move.origin, self.size()),
                    -1,
                    round(move.duration * 1000),
                    path.pace,
                    ink.link.generation,
                    ink.region,
                )
        else:
            ink.route_preview = None
