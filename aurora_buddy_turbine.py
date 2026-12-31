"""Declarative controls for the local Riverlight model. No script or file arguments."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re
import aurora_buddy_motion3d as motion
from aurora_buddy_solids import SHAPES, EDITS, edit, parse

PARTS = ("guide", "runner", "shaft", "housing", "water")
COMMANDS = (
    {
        "turbine",
        "model",
        "sketch",
        "glide",
        "build",
        "stage",
        "drive",
        "view",
        "flow",
        "spin",
        "explode",
        "part",
        "focus",
        "pause",
        "play",
        "off",
    }
    | SHAPES.keys()
    | EDITS
    | motion.COMMANDS
)


def parse_model(tool, args):
    """Return canonical bounded values. Name the model once to move or resize it."""

    def number(s, lo, hi):
        if not re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9])?", s) or not lo <= float(s) <= hi:
            raise ValueError(f"Use a value from {lo} to {hi}.")
        return float(s)

    if tool in motion.COMMANDS:
        return motion.parse_motion(tool, args)
    if tool in SHAPES or tool in EDITS:
        return parse(tool, args)
    if tool == "build" and len(args) <= 1:
        return (number(args[0], 1, 30) if args else 6.0,)
    if tool in ("turbine", "model", "sketch"):
        if not args:
            return (50.0, 48.0, 52.0)
        if len(args) == 3:
            return (number(args[0], 0, 100), number(args[1], 0, 100), number(args[2], 10, 96))
    if tool == "glide" and len(args) == 4:
        return (
            number(args[0], 0, 100),
            number(args[1], 0, 100),
            number(args[2], 10, 96),
            number(args[3], 0.2, 8),
        )
    if tool == "view" and len(args) == 2:
        return (number(args[0], -180, 180), number(args[1], -85, 85))
    if tool == "drive" and len(args) == 2 and args[1] in ("x", "y", "z"):
        return tuple(args)
    if tool == "part" and len(args) == 2 and args[1] in ("on", "off"):
        return args[0], args[1] == "on"
    if tool == "focus" and len(args) == 1:
        return (args[0],)
    if tool == "spin" and args == ["auto"]:
        return (None,)
    if tool in ("flow", "spin", "explode", "stage") and len(args) == 1:
        return (number(args[0], 0, 100),)
    if tool in ("pause", "play", "off") and not args:
        return ()
    raise ValueError("Check model controls. Use part runner on, view 30 12, or flow 60.")


@dataclass(frozen=True)
class Turbine:
    anchor: tuple
    at: float
    yaw: float = 30
    pitch: float = 14
    flow: float = 64
    spin: float | None = None
    explode: float = 0
    travel: float = 0
    turn: float = 0
    hidden: frozenset = frozenset()
    focus: str = "none"
    paused: bool = False
    mesh_parts: tuple = ()
    drive: str = "all"
    axis: str = "y"
    kind: str = "turbine"
    solids: tuple = ()
    age: float = 0.0
    build_start: float = 0.0
    duration: float = 0.0
    stage: float = 1.0
    origin: tuple = ()
    glide_start: float = 0.0
    glide_span: float = 0.0
    joints: tuple = ()
    mesh_centers: tuple = ()
    trace: motion.Trace | None = None
    plane: str = "all"
    bindings: tuple = ()

    @property
    def parts(self):
        if self.kind == "sketch":
            return tuple(s.name for s in self.solids)
        return self.mesh_parts or PARTS

    def elapsed(self, now):
        return self.age if self.paused else self.age + max(0.0, now - self.at)

    def progress(self, now):
        if not self.duration:
            return self.stage
        return min(1.0, max(0.0, (self.elapsed(now) - self.build_start) / self.duration))

    def moving(self, now):
        age = self.elapsed(now)
        return not self.paused and bool(
            self.spin
            or any(j.speed or (j.signal and age < j.signal.start+j.signal.duration) for j in self.joints)
            or self.kind == "turbine"
            and self.flow
            or (self.duration and self.progress(now) < 1)
            or any(age - max(p.start, p.moved, p.multiplied) < 1.7 for p in self.solids)
        )

    def frame_current(self, sampled, now, reduced):
        """A finished pose may be reused. An old moving sample cannot stand in for that pose."""
        return now >= sampled and (
            reduced or now - sampled < .55 or not (self.moving(sampled) or self.moving(now))
        )

    def phase(self, now):
        dt = 0 if self.paused else max(0, now - self.at)
        drive = self.flow if self.spin is None else self.spin
        return (self.turn + dt * drive * 0.031) % math.tau, self.travel + dt * self.flow * 0.013

    def model(self, now, reduced=False):
        turn, travel = self.phase(now)
        state = dict(
            yaw=self.yaw,
            pitch=self.pitch,
            explode=self.explode,
            zoom=1,
            model="mesh" if self.kind == "model" else self.kind,
            drive=self.drive,
            axis=self.axis,
            stage=1.0 if reduced and self.duration else self.progress(now),
            solids=[s.state(self.elapsed(now), reduced) for s in self.solids],
            flow=self.flow,
            turn=0 if reduced else turn,
            travel=0 if reduced else travel,
            layers={p: p not in self.hidden for p in self.parts},
        )
        if self.joints:
            state["transforms"] = motion.Sample(self, now, reduced).matrices()
        if self.trace:
            state["trace"] = self.trace.part
        return state

    def position(self, now=None, reduced=False):
        if reduced or now is None or not self.origin or not self.glide_span:
            return self.anchor
        t = min(1.0, max(0.0, (self.elapsed(now) - self.glide_start) / self.glide_span))
        t = t * t * (3.0 - 2.0 * t)
        return tuple(u + (v - u) * t for u, v in zip(self.origin, self.anchor))

    def viewport(self, size, now=None, reduced=False):
        w, h = size
        x, y, width = self.position(now, reduced)
        # Fit the complete cutaway even for a request right on a monitor edge.
        width = min(w, round(1.6 * h), max(16, round(width * w / 100)))
        height = min(h, max(10, round(width / 1.6)))
        left = min(w - width, max(0, round(x * w / 100 - width / 2)))
        top = min(h - height, max(0, round(y * h / 100 - height / 2)))
        return left, top, width, height


def change(current, tool, args, now, mesh_parts=(), *, mesh_centers=()):
    """Advance using the previous rates first so a speed change never jumps."""
    if tool == "off":
        return None
    if tool == "model" and not mesh_parts:
        raise ValueError("Choose a validated Blender export with --ink-mesh first.")
    if tool in ("model", "turbine", "sketch") and (current is None or current.kind != tool):
        return Turbine(
            args,
            now,
            kind=tool,
            mesh_parts=tuple(mesh_parts) if tool == "model" else (),
            mesh_centers=tuple(mesh_centers) if tool == "model" else (),
            spin=None if tool == "turbine" else 0,
        )
    if tool in ("build", "stage") and current is None:
        current = Turbine((50.0, 48.0, 55.0), now)
    if current is None:
        raise ValueError("Show a turbine or a model first.")
    if tool in motion.COMMANDS:
        return motion.change_motion(current, tool, args, now)
    turn, travel = current.phase(now)
    obj = replace(current, turn=turn, travel=travel, at=now, age=current.elapsed(now))
    if tool in ("turbine", "model", "sketch"):
        return replace(obj, anchor=args, origin=(), glide_span=0.0)
    if tool == "glide":
        return replace(
            obj, anchor=args[:3], origin=obj.position(now), glide_span=args[3], glide_start=obj.age
        )
    parts = obj.parts
    if tool in SHAPES or tool in EDITS:
        if obj.kind != "sketch":
            raise ValueError("Begin a sketch before placing solids.")
        updated = edit(obj.solids, tool, args, obj.age)
        dropping = tool == "drop"
        release_drive = dropping and obj.drive == args[0]
        return replace(
            obj,
            solids=updated,
            trace=None if dropping and obj.trace and obj.trace.part == args[0] else obj.trace,
            joints=motion.drop_motion(obj, args[0], now) if dropping else obj.joints,
            hidden=obj.hidden - {args[0]} if dropping else obj.hidden,
            focus="none" if dropping and obj.focus == args[0] else obj.focus,
            drive="all" if release_drive else obj.drive,
            spin=0 if release_drive else obj.spin,
            # A released child already includes its parent's last named turn.
            # Do not apply it again to every part through the common drive.
            turn=0 if release_drive and obj.joints else obj.turn,
        )
    if tool in ("build", "stage"):
        if obj.kind != "turbine":
            raise ValueError("Use build or stage on the turbine.")
        return (
            replace(obj, build_start=obj.age, duration=args[0], paused=False)
            if tool == "build"
            else replace(obj, duration=0.0, stage=args[0] / 100)
        )
    if tool == "drive":
        if obj.kind == "turbine" or args[0] not in (*parts, "all"):
            raise ValueError("Use a current model layer or all, then x, y or z.")
        return replace(obj, drive=args[0], axis=args[1], turn=0)
    if obj.kind != "turbine" and (tool == "flow" or tool == "spin" and args[0] is None):
        raise ValueError("Flow applies to the turbine. Set a numeric spin on a model.")
    if tool == "view":
        return replace(obj, yaw=args[0], pitch=args[1])
    if tool in ("flow", "spin", "explode"):
        return replace(obj, **{tool: args[0]})
    if tool in ("pause", "play"):
        return replace(obj, paused=tool == "pause")
    if tool == "part":
        part, visible = args
        if part not in parts:
            raise ValueError("Choose a layer in the current model.")
        hidden = obj.hidden - {part} if visible else obj.hidden | {part}
        owner = "runner" if obj.focus == "blade" and obj.kind == "turbine" else obj.focus
        traced = obj.trace.part if obj.trace else None
        if obj.kind == "turbine" and traced == "blade":
            traced = "runner"
        return replace(obj, hidden=hidden, focus="none" if owner in hidden else obj.focus,
                       trace=None if traced in hidden else obj.trace)
    if tool == "focus":
        key = "runner" if args[0] == "blade" and obj.kind == "turbine" else args[0]
        if key not in (*parts, "none"):
            raise ValueError("Choose a current part or none.")
        if key in obj.hidden:
            raise ValueError("Turn on the component before focusing it.")
        return replace(obj, focus=args[0])
    raise ValueError("Unknown model action.")
