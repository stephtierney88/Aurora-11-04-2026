"""One Live Ink presentation. The command ledger and the DirectLink scheduler remain shared."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re

from aurora_avatar_markup import FACES
from aurora_avatar_motion import ANCHORS, PATHS
from aurora_buddy_ink_links import LinkRequest, parse_link


@dataclass(frozen=True)
class Cue:
    """Canonical options. The drawing has a constant placeholder ID until admission."""

    drawing: object
    flight: str
    destination: tuple
    gaze: tuple
    watch: LinkRequest | None
    follow: LinkRequest | None
    face: str
    duration: int
    radius: int
    immediate: bool


@dataclass(frozen=True)
class SwoopCue(Cue):
    """Leave existing Cue receipt signatures unchanged unless a path override is supplied."""

    bend: int | None
    drift: int | None
    seed: int | None


@dataclass(frozen=True)
class Flight:
    """A swoop to an explicitly chosen target or a fixed point in the current region."""

    target: LinkRequest | None = None
    duration: int = 1830
    bend: int | None = None
    drift: int = 7
    seed: int = 29


def knob(name, value, low, high):
    if not re.fullmatch(r"[+-]?[0-9]{1,4}", value) or not low <= int(value) <= high:
        raise ValueError(f"Use {name}={low} through {high}.")
    return int(value)


def parse_flight(tool, args, percent):
    fields = {}
    coords, target = (), None
    if tool == "hover":
        bounds = dict(height=(0, 24), rate=(1, 20), drift=(0, 12), seed=(0, 9999), ms=(500, 4000))
    else:
        bounds = dict(bend=(-180, 180), drift=(0, 24), seed=(0, 9999), ms=(350, 3500))
        if len(args) < 2:
            raise ValueError("Use fly x y or fly on ID@revision.")
        if args[0].lower() == "on":
            end = 3 if len(args) > 2 and args[2].lower() in ANCHORS else 2
            _, target, _ = parse_link("look_at", args[1:end], percent)
            args = args[end:]
        else:
            coords = tuple(map(percent, args[:2]))
            args = args[2:]
    for arg in args:
        name, _, value = arg.partition("=")
        if name not in bounds or name in fields:
            raise ValueError("Check the movement options. Use each named setting once.")
        fields[name] = knob(name, value, *bounds[name])
    if tool == "hover":
        return (), tuple(fields.get(k, v) for k, v in zip(bounds, (7, 8, 2, 0, 3000)))
    flight = Flight(target, fields.get("ms", 1830), fields.get("bend"), fields.get("drift", 7),
                    fields.get("seed", 29))
    return coords, "" if flight == Flight() else flight


def parse_cue(args, text, *, parse, percent, tools, centered):
    """One bounded prefix and one ordinary drawing. No nested commands or expansion."""
    if args.count("->") != 1:
        raise ValueError("Use cue fly 25 38 -> halo 70 42 | Explanation")
    index = args.index("->")
    options, tail = args[:index], args[index + 1:]
    if not tail or tail[0].lower() not in tools - {"fly", "look", "orbit"}:
        raise ValueError("Choose one drawing after ->, for example halo 70 42.")
    mark = tail[0].lower()
    fields = {}
    while options:
        keyword, *rest = options
        name, eq, value = keyword.lower().partition("=")
        if name in fields:
            raise ValueError("Use each cue option only once.")
        if not eq and name in ("fly", "look") and len(rest) >= 2:
            value = tuple(percent(n) for n in rest[:2])
            rest = rest[2:]
        elif not eq and name in ("on", "look_at") and rest:
            n = 2 if len(rest) > 1 and rest[1].lower() in ANCHORS else 1
            _, value, _ = parse_link("look_at", rest[:n], percent)
            rest = rest[n:]
        elif not eq and name == "face" and rest and rest[0] in FACES:
            value, *rest = rest
        elif eq and name in ("ms", "radius") and re.fullmatch("[0-9]{1,4}", value):
            value = int(value)
        elif eq and name in ("bend", "drift", "seed"):
            lower, upper = {"bend": (-180, 180), "drift": (0, 24), "seed": (0, 9999)}[name]
            value = knob(name, value, lower, upper)
        elif eq and name == "flight" and value in ("glide", "swoop", *PATHS):
            pass
        elif eq and name == "say" and value in ("now", "arrival"):
            pass
        else:
            raise ValueError("Check fly, look, look_at, on, face, flight=, ms=, radius= or say=.")
        fields[name] = value
        options = rest
    if "look" in fields and "look_at" in fields:
        raise ValueError("Choose a point with look or one target with look_at.")
    orbit = fields.get("flight") in PATHS
    tuned = bool({"bend", "drift", "seed"}.intersection(fields))
    if tuned and fields.get("flight", "swoop") != "swoop":
        raise ValueError("Use bend, drift and seed with flight=swoop.")
    if orbit and ("fly" in fields or mark not in centered):
        raise ValueError("Orbit, triangle and figure8 need a centered drawing. Omit fly.")
    if "radius" in fields and not orbit:
        raise ValueError("Use radius=24 through 240 with orbit, triangle or figure8.")
    radius = fields.get("radius", 140)
    if not 24 <= radius <= 240:
        raise ValueError("Use an orbit radius from 24 to 240.")
    ms = fields.get("ms", 3100 if orbit else 1640)
    if not (900 if orbit else 350) <= ms <= 3500:
        raise ValueError("Use ms=350 through 3500, or 900 through 3500 for orbit.")
    if "on" in fields:
        if mark not in centered or any("=" not in x and not x.startswith("@") for x in tail[1:]):
            raise ValueError("After on, omit coordinates and use a point or box drawing.")
        # Validate color and glove fields with the ordinary parser. Only admission
        # knows the actual target position, including a possibly moving projection.
        tail = [mark, "0", "0", *tail[1:]]
    line = "mark " + " ".join(tail)
    if mark == "label":
        title, split, explanation = text.partition("|")
        line += " | " + title.strip()
        text = explanation.strip()
        if split and not text:
            raise ValueError("After the second | include an explanation.")
    if "say" in fields and not text:
        raise ValueError("Include a caption after | to use say=now or say=arrival.")
    drawing = parse(line)
    cue = SwoopCue if tuned else Cue
    overrides = tuple(fields.get(k) for k in ("bend", "drift", "seed")) if tuned else ()
    return cue(
        drawing, fields.get("flight", "swoop"), fields.get("fly", ()), fields.get("look", ()),
        fields.get("look_at"), fields.get("on"),
        fields.get("face", "love" if mark == "heart" else "curious"),
        ms, radius, fields.get("say") == "now", *overrides,
    ), text


def resolve_target(ink, request):
    """Bind to the actual visible projection. Never fall back to a model's center."""
    links = ink.links
    items = links.items()
    binding = links.acquire(request, items)
    now = ink.clock()
    point = links.point(binding, links.project(now, items=items), now)
    a, b, c, d = ink.region
    if point is None or not (a <= point[0] <= c and b <= point[1] <= d):
        raise ValueError("Target not visible in this area. Wait for its current frame.")
    # Moving trail heads are subpixel samples. Admission uses the same integer
    # tenths of a percent as the other marks. Keep the live binding for paint.
    return binding, tuple(round(v) for v in point)


def actions_for(ink, command, defaults, project):
    """Return gaze, flight and face in the same batch as the drawing and caption."""
    spec = command.value
    board = ink.board
    if not board.visible or any(t and t.local for t in (board.motion.move, board.motion.watch)):
        raise ValueError("Cinder needs visible, operator-released motion and gaze.")
    if ink.clock() <= board._cutoff or command.speech and ink.clock() <= ink.buddy.cutoff:
        raise ValueError("Wait for the new session before sending a cue.")
    watch, motion, _ = defaults
    binding = None
    if spec.gaze:
        watch = ("look_at", *project(spec.gaze, ink.region))
    elif spec.watch:
        resolve_target(ink, spec.watch)
        steps, binding = ink.links.motion_actions(replace(command, tool="look_at", value=spec.watch))
        watch = steps[0]
    if spec.flight in PATHS:
        motion = ("move", spec.flight, f"ink_{command.key}_0", spec.radius, spec.duration)
    else:
        x, y = project(spec.destination, ink.region) if spec.destination else motion[2:4]
        if spec.flight == "glide":
            motion = ("move", "glide", x, y, spec.duration)
        else:
            flight = motion[5:]
            if isinstance(spec, SwoopCue):
                flight = tuple(default if v is None else v
                               for default, v in zip(flight, (spec.bend, spec.drift, spec.seed)))
            motion = ("move", "swoop", x, y, spec.duration, *flight)
    return [watch, motion, ("face_set", spec.face)], binding


@dataclass(frozen=True)
class Presentation:
    """Only live identities and timing. No raw commands, captions or label text."""

    key: str
    tool: str
    generation: int
    viewport: tuple
    move: object
    watch: object
    face: object
    parent: object
    speech_id: str
    due: float | None


class Playback:
    """One interruptible presentation, using the controller's clock and reservations."""

    def __init__(self):
        self.current = None
        self.last = None

    @property
    def pending(self):
        active = self.current
        return active.speech_id if active and active.due is not None else None

    def start(self, ink, drawing, speech_id, delayed):
        board = ink.board
        if not board.motion.watch or not board.motion.move:
            raise RuntimeError("The presentation tracks are missing.")
        due = None
        if delayed:
            due = next((item.due for item in ink.link.pending
                        if item.channel == "speech" and item.args[0] == speech_id), None)
            if due is None:
                raise RuntimeError("The reserved explanation is missing.")
        self.current = Presentation(
            drawing.key, drawing.tool, ink.link.generation, ink.link.viewport,
            board.motion.move, board.motion.watch, board._suggested_face,
            ink.links.parents.get(drawing.key), speech_id, due,
        )
        self.last = None

    def status(self, ink):
        active = self.current
        if not active:
            return dict(self.last) if self.last else None
        now = ink.clock()
        flying = (not ink.board.reduced and ink.board.motion.move is active.move
                  and now < active.move.start + active.move.duration)
        talking = bool(active.speech_id and ink.buddy.key == active.speech_id and ink.buddy.bubble)
        return dict(
            id=active.key, active=True, mark=active.tool, flight=active.move.kind,
            phase="flying" if flying else "explaining" if talking else "holding",
            caption="pending" if self.pending else "showing" if talking else "closed" if active.speech_id else "none",
            wait_ms=max(0, round((active.due - now) * 1000)) if self.pending else 0,
        )

    def finish(self, ink, reason):
        active = self.current
        if not active:
            return
        if self.pending:
            ink.link.cancel_speech(self.pending)
        if active.speech_id and ink.buddy.key == active.speech_id:
            ink.buddy._retire()
        board = ink.board
        # Never re-project marks while releasing a cue, especially during Hide.
        for channel, track in (("watch", active.watch), ("move", active.move)):
            if getattr(board.motion, channel) is track:
                setattr(board.motion, channel, None)
            binding = ink.links.tracks.get(channel)
            if binding and binding[0] is track:
                del ink.links.tracks[channel]
        if board._suggested_face is active.face:
            board._suggested_face = None
        self.current = None
        self.last = dict(id=active.key, active=False, phase=reason, mark=active.tool)

    def advance(self, ink, *, dispatch):
        active = self.current
        if not active:
            return
        board = ink.board
        now = ink.clock()
        if (not board.listening or board.dragging or not board.visible or not ink.buddy.epoch
                or active.watch.start <= board._cutoff
                or ink.link.generation != active.generation or ink.link.viewport != active.viewport):
            self.finish(ink, "interrupted")
            return
        if now >= active.watch.until or active.key not in ink.groups:
            self.finish(ink, "ended")
            return
        if (board.motion.watch is not active.watch
                or now < active.move.until and board.motion.move is not active.move
                or not board.layers.visible(active.key)
                or ink.links.parents.get(active.key) is not active.parent):
            self.finish(ink, "interrupted")
            return
        if active.parent or ink.links.tracks:
            visible = ink.links.project(now)
            if (active.key not in visible or "watch" in ink.links.tracks
                    and ink.links.point(ink.links.tracks["watch"][1], visible, now) is None):
                self.finish(ink, "target_lost")
                return
        # A foreground answer that arrived in flight owns the channel. Never let
        # this caption wait behind it in Companion's independent reading queue.
        if self.pending and (ink.buddy.bubble or ink.buddy.waiting):
            self.finish(ink, "interrupted")
            return
        if self.pending and dispatch and now >= active.due:
            if ink.caption_allowed and not ink.caption_allowed():
                self.finish(ink, "interrupted")
                return
            results = ink.link.advance()
            if (len(results) != 1 or results[0]["id"] != active.speech_id
                    or results[0]["channel"] != "speech"):
                raise RuntimeError("Unexpected delivery during the compound cue.")
            if results[0]["decision"] != "started":
                self.finish(ink, "late" if results[0]["decision"] == "late" else "interrupted")
                return
            self.current = replace(active, due=None)
