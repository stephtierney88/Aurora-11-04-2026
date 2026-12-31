"""An independent, bounded display track on authored paths. No cursor, input or capture."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re

import aurora_avatar_routes as routes
from aurora_avatar_markup import COLORS

STYLES = ("stream", "particles", "wave")
CONTROL = ("stop", "pause", "resume", "reverse", "speed")
MAX_FLOWS = 3
DEFAULT_MS = 24000
MAX_PARTICLES = 80
UNITS = (1280, 720)
# Defaults, lower and upper limits. A style accepts only parameters it uses.
LIMITS = dict(
    speed=(110, -600, 600),
    ms=(DEFAULT_MS, 1000, 60000),
    spacing=(52, 18, 240),
    width=(4, 1, 12),
    spread=(12, 0, 64),
    density=(32, 4, MAX_PARTICLES),
    seed=(37, 0, 9999),
    trail=(16, 0, 60),
    amp=(15, 1, 80),
    wavelength=(105, 24, 520),
)
FIELDS = dict(
    stream=("spacing", "width"),
    particles=("density", "spread", "seed", "trail"),
    wave=("amp", "wavelength", "width"),
)


@dataclass(frozen=True)
class Style:
    kind: str
    curve: str
    handles: tuple
    speed: int
    color: str
    options: tuple
    duration: int

    def values(self):
        return dict(zip(FIELDS[self.kind], self.options))


@dataclass(frozen=True)
class Request:
    verb: str
    key: str = ""
    revision: int = 0
    style: Style | None = None
    speed: int = 0


def number(field, value):
    default, lo, hi = LIMITS[field]
    if value is None:
        return default
    if not re.fullmatch(r"-?[0-9]{1,5}", value) or not lo <= int(value) <= hi:
        raise ValueError(f"Use {field} from {lo} to {hi}.")
    if field == "speed" and int(value) == 0:
        raise ValueError("Use pause for a temporary stop. Speed must be nonzero.")
    return int(value)


def parse(args, text, percent):
    if not args:
        raise ValueError("Use flow stream, particles or wave with a start and at least one end point.")
    verb = args[0].lower()
    name, revision = "", 0
    if verb in (*CONTROL, "edit"):
        if len(args) < 2 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,22}@[1-9][0-9]{0,2}", args[1]):
            raise ValueError("Choose the current flow ID and revision, for example river@1.")
        name, rev = args[1].split("@")
        revision = int(rev)
        if verb in CONTROL:
            if text or len(args) != (3 if verb == "speed" else 2):
                raise ValueError("Give the current flow reference and only the requested value.")
            return (), Request(verb, name, revision, speed=number("speed", args[2]) if verb == "speed" else 0)
        args = args[2:]
    else:
        verb = "start"
    if not args or args[0].lower() not in STYLES:
        raise ValueError("Choose stream, particles or wave.")
    kind = args[0].lower()
    options, curve, coords = {}, [], []
    allowed = {"speed", *FIELDS[kind]}
    if verb == "start":
        allowed.add("ms")
    color = ""
    for raw in args[1:]:
        key, eq, value = raw.partition("=")
        if raw.startswith("@"):
            if color or raw[1:].title() not in COLORS:
                raise ValueError("Use one named ink color, such as @mint.")
            color = raw[1:].title()
        elif not eq:
            percent(raw)
            coords.append(raw)
        elif key == "curve" or re.fullmatch("[ab][1-8]", key):
            curve.append(raw)
        elif key in allowed and key not in options:
            options[key] = number(key, value)
        else:
            raise ValueError(f"Unknown or repeated {kind} option. Edits keep the original expiry.")
    if len(coords) < 4 or len(coords) > 18 or len(coords) % 2:
        raise ValueError("Use a starting pair and one to eight complete destination pairs.")
    stops, settings = routes.parse(coords[2:] + curve, percent)
    all_xy = tuple(map(percent, coords[:2])) + stops
    if all_xy[:2] == all_xy[2:4]:
        raise ValueError("Move the first stop away from the start.")
    style = Style(
        kind,
        settings[0],
        settings[3] if len(settings) > 3 else (),
        options.get("speed", LIMITS["speed"][0]),
        color or "Mint",
        tuple(options.get(field, LIMITS[field][0]) for field in FIELDS[kind]),
        options.get("ms", DEFAULT_MS) if verb == "start" else 0,
    )
    return all_xy, Request(verb, name, revision, style)


def surface(ink):
    return ink.link.generation, tuple(ink.link.viewport), ink.region


def geometry(coords, style, region, size, project):
    values = project(coords, region)
    points = tuple(zip(values[::2], values[1::2]))
    if any(a == b for a, b in zip(points, points[1:])):
        raise ValueError("Two flow points collapse at this scale. Move them apart.")
    controls = tuple((i, *project((x, y), region)) for i, x, y in style.handles)
    return routes.build(points[0], points[1:], size, style.curve, controls)


@dataclass(frozen=True)
class Flow:
    key: str
    revision: int
    style: Style
    coords: tuple
    plan: routes.RoutePlan
    area: tuple
    layer: str
    start: float
    until: float
    distance: float = 0.0
    paused: bool = False

    @property
    def ref(self):
        return f"{self.key}@{self.revision}"

    def phase(self, now):
        if self.paused:
            return self.distance
        return self.distance + max(0.0, min(now, self.until) - self.start) * self.style.speed

    def current(self, ink, now):
        return (
            now < self.until
            and self.area == surface(ink)
            and ink.board.listening
            and not ink.board.dragging
            and not ink.link.closed
        )

    def status(self, now, reduced, visible):
        return dict(
            id=self.key,
            revision=self.revision,
            ref=self.ref,
            style=self.style.kind,
            curve=self.style.curve,
            points=len(self.coords) // 2,
            layer=self.layer,
            visible=visible,
            paused=self.paused,
            steady=reduced,
            speed=self.style.speed,
            color=self.style.color,
            options=self.style.values(),
            remaining_ms=max(0, round((self.until - now) * 1000)),
            length_px=round(self.plan.length, 2),
        )


class FlowBank:
    """State changes only after the shared cue parser, validation and ID check."""

    def __init__(self):
        self.live = {}
        self.preview = None

    def clear(self):
        self.live.clear()
        self.preview = None

    def expire(self, ink):
        now = ink.clock()
        for name, item in tuple(self.live.items()):
            if not item.current(ink, now):
                del self.live[name]
        if self.preview and not self.preview.current(ink, now):
            self.preview = None

    def visible(self, ink, now):
        layers = ink.board.layers
        flows = [v for v in self.live.values() if v.current(ink, now) and v.layer not in layers.hidden]
        if self.preview and self.preview.current(ink, now) and self.preview.layer not in layers.hidden:
            flows = [v for v in flows if v.key != self.preview.key] + [self.preview]
        return tuple(sorted(flows, key=lambda f: layers.order.index(f.layer)))

    def describe(self, ink):
        now = ink.clock()
        return [
            v.status(now, ink.board.reduced, v.layer not in ink.board.layers.hidden)
            for v in self.live.values()
            if v.current(ink, now)
        ]

    def prepare(self, ink, cmd, project, *, size=None, preview=False):
        request = cmd.value
        now = ink.clock()
        layers = ink.board.layers
        if not preview and ink.clock() <= ink.board._cutoff:
            raise ValueError("Wait for a fresh visible surface before starting a flow.")
        if request.verb == "start":
            if len(self.live) >= MAX_FLOWS:
                raise ValueError("Stop an existing flow first. Three independent paths fit.")
            layer = layers.active
            layers.check_edit(layer)
            plan = geometry(cmd.coords, request.style, ink.region, size or ink.link.viewport, project)
            # A preview never shadows a committed flow just because an ID was reused.
            return Flow(
                "" if preview else cmd.key,
                1,
                request.style,
                cmd.coords,
                plan,
                surface(ink),
                layer,
                now,
                float("inf") if preview else now + request.style.duration / 1000,
            )
        old = self.live.get(request.key)
        if old is None or not old.current(ink, now) or old.revision != request.revision:
            raise ValueError("Flow expired or changed. Check its current ID and revision.")
        if request.verb == "stop":
            return None
        layers.check_edit(old.layer)
        new = replace(old, revision=old.revision + 1, distance=old.phase(now), start=now)
        if request.verb == "edit":
            plan = geometry(cmd.coords, request.style, ink.region, size or ink.link.viewport, project)
            return replace(
                new, style=replace(request.style, duration=old.style.duration), coords=cmd.coords, plan=plan
            )
        if request.verb in ("pause", "resume"):
            paused = request.verb == "pause"
            if old.paused == paused:
                raise ValueError("The flow is already in that state.")
            return replace(new, paused=paused)
        speed = -old.style.speed if request.verb == "reverse" else request.speed
        if speed == old.style.speed:
            raise ValueError("Choose a different speed.")
        return replace(new, style=replace(old.style, speed=speed))

    def commit(self, request, item):
        if item is None:
            self.live.pop(request.key, None)
        else:
            self.live[item.key] = item
        self.preview = None

    def interrupt(self, keys):
        for name in keys:
            self.live.pop(name, None)
