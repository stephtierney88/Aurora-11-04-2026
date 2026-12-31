"""A short-lived speed control. One immutable simulation state per accepted command."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re

from aurora_buddy_motion3d import IDENTITY, Joint
from aurora_buddy_gears import GearDial, parse_pair, parse_edit
from aurora_buddy_turbine import change

HISTORY = .5
HORIZON = .25
MAX_RPM = 120
DEFAULTS = {"orbit": 12, "rotor": -72}
REF = re.compile(r"[A-Za-z0-9_-]{1,22}@[1-9][0-9]{0,2}")


def _rate(value):
    if not re.fullmatch(r"[+-]?[0-9]{1,3}", value) or abs(int(value)) > MAX_RPM:
        raise ValueError("Use whole revolutions per minute from -120 to 120.")
    return int(value)


def parse_dial(args, text):
    """Canonicalize independently of the current owner so even retired retries match."""
    if text:
        raise ValueError("Send an explanation separately with say.")
    if args and args[0] == "gears":
        return "gears", "", parse_pair(args[1:], _rate)
    if len(args) in (1, 2) and args[0] in DEFAULTS:
        return args[0], "", _rate(args[1]) if len(args) == 2 else DEFAULTS[args[0]]
    if args and REF.fullmatch(args[0]):
        if len(args) == 2 and args[1] in ("pause", "play", "reset", "dismiss"):
            return args[1], args[0], None
        if len(args) == 3 and args[1] == "rate":
            return "rate", args[0], _rate(args[2])
        action, value = parse_edit(args[1:])
        return action, args[0], value
    raise ValueError("Use dial orbit, dial gears, dial rotor or dial ID@revision rate 24, pause, play, reset or dismiss.")


@dataclass(frozen=True)
class Segment:
    """Unwrapped degrees at a change in angular velocity, dated in simulation seconds."""

    start: float
    angle: float
    rpm: int

    def at(self, age):
        return self.angle + (age - self.start) * self.rpm * 6


@dataclass(frozen=True)
class Dial:
    key: str
    generation: int
    kind: str
    initial: int
    at: float
    segments: tuple[Segment, ...]
    revision: int = 1
    paused: bool = False

    @property
    def ref(self):
        return f"{self.key}@{self.revision}"

    @property
    def rpm(self):
        return self.segments[-1].rpm

    def elapsed(self, now, reduced=False):
        return self.segments[-1].start + (0. if self.paused or reduced else max(0., now - self.at))

    def sample(self, now, reduced=False):
        age = self.elapsed(now, reduced)
        current = self.segments[-1].at(age)
        return age, current

    def trace(self, age):
        """Half a second of the simulation. Keep reversals, even between paint calls."""
        start = max(0., age - HISTORY, self.segments[0].start)
        for i, segment in enumerate(self.segments):
            end = self.segments[i+1].start if i+1 < len(self.segments) else age
            if end > start:
                yield segment.at(max(segment.start, start)), segment.at(end)

    def status(self, now, reduced=False):
        age, angle = self.sample(now, reduced)
        return dict(ref=self.ref, kind=self.kind, rpm=self.rpm, initial_rpm=self.initial,
                    paused=self.paused, steady=reduced, angle_deg=angle % 360,
                    simulated_s=age, history_s=min(HISTORY, age-self.segments[0].start),
                    forecast_s=HORIZON, forecast_deg=(angle + self.rpm * 6 * HORIZON) % 360)

    def update(self, action, rate, now, reduced):
        revision = self.revision + 1
        if action == "dismiss":
            return None
        if action == "reset":
            return replace(self, revision=revision, at=now, paused=False,
                           segments=(Segment(0., 0., self.initial),))
        age, angle = self.sample(now, reduced)
        last = Segment(age, angle, rate if action == "rate" else self.rpm)
        # One retained segment per change, never a frame history. The ordinary
        # receipt cap is stricter than the maximum number of edits in a session.
        past = [s for i, s in enumerate(self.segments) if s.start < age and
                (i+1 == len(self.segments) or self.segments[i+1].start > age-HISTORY)]
        paused = self.paused if action == "rate" else action == "pause"
        return replace(self, at=now, revision=revision, paused=paused, segments=(*past[-63:], last))

    def model(self, ink):
        """Drive a single mesh layer about its exported origin through the shared 3D rig."""
        if self.kind == "orbit":
            return None
        pivot = ink.mesh_origin
        if (len(ink.mesh_parts) != 1 or pivot is None or max(map(abs, pivot)) > 100):
            raise ValueError("Load one centered mesh layer with --ink-mesh before using dial rotor.")
        segment = self.segments[-1]
        pose = IDENTITY.around("z", segment.angle, "local", pivot)
        joint = Joint(ink.mesh_parts[0], axis="z", pivot=pivot, at=segment.start,
                      speed=self.rpm * 6, pose=pose, phase=segment.angle % 360)
        base = change(None, "model", (65., 39., 48.), self.at, ink.mesh_parts, mesh_centers=ink.mesh_centers)
        return replace(base, joints=(joint,), age=segment.start, paused=self.paused, yaw=18, pitch=12)


def decide(ink, cmd):
    """Prepare the new control and model before reserving anything in LiveInk."""
    action, ref, rate = cmd.value
    now = ink.clock() if ink.warming is None else ink.warming
    current = ink.dial
    if not ref:
        if current or ink.model or ink.scenes.current or ink.window.tag or ink.region != (0, 0, 1000, 1000):
            raise ValueError("Use Screen, end a running scene and release any active pick, dial or 3D model.")
        if action == "gears":
            return GearDial.open(cmd.key, ink.link.generation, rate, now), None
        updated = Dial(cmd.key, ink.link.generation, action, rate, now, (Segment(0., 0., rate),))
    else:
        if not current or ref != current.ref or current.generation != ink.link.generation:
            raise ValueError("That dial changed or closed. Check its current ID and revision.")
        if isinstance(current, GearDial):
            return current.update(action, rate, now, ink.board.reduced), None
        if action not in ("rate", "pause", "play", "reset", "dismiss"):
            raise ValueError("This action needs the two-gear dial.")
        updated = current.update(action, rate, now, ink.board.reduced)
    return updated, updated.model(ink) if updated else None
