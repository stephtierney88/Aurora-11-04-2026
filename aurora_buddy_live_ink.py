"""Short, local display instructions for Little Buddy. No Python, web or shell evaluation."""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import math
import re
import time

import aurora_buddy_motion3d as motion3d
import aurora_buddy_bindings as bindings
import aurora_avatar_routes as routes
import aurora_buddy_flow as flow
from aurora_avatar_markup import COLORS, FACES, MarkupBoard
from aurora_buddy_ink_cues import Cue, Flight, Playback, actions_for, parse_cue, parse_flight, resolve_target
from aurora_buddy_ink_edits import (
    EDIT_TOOLS, PALETTE, Edit, drawings, parse_edit, plan, resolve, visibility_changed,
)
from aurora_buddy import Companion
from aurora_buddy_dial import decide, parse_dial
from aurora_buddy_link import DirectLink
from aurora_buddy_ink_layers import LAYER_OPS, Layers
from aurora_buddy_ink_links import LINK_TOOLS, LinkRequest, LiveLinks, parse_link
from aurora_buddy_window import WindowTrack, WindowRequest, parse_window
from aurora_buddy_speech import Reading, content
from aurora_buddy_turbine import COMMANDS, change, parse_model

SCREEN = (0, 0, 1000, 1000)
HOLD = 24_000
ID = re.compile(r"[A-Za-z0-9_-]{1,22}")
POINT = {"fly", "look", "point", "orbit", "pulse", "star", "spot", "orrery", "image", "label"}
BOX = {"frame", "halo", "ring", "heart", "highlight"}
SPAN = {"line", "arc", "beam", "comet", "trail"}
TOOLS = POINT | BOX | SPAN | {"arrow", "path"}
CENTERED = BOX | (POINT - {"fly", "look", "orbit"}) | {"arrow"}


def percent(raw):
    """Fixed point percentages. Do not silently clip a mark onto a different target."""
    if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9])?", raw):
        raise ValueError("Use 0 to 100, optionally with one decimal place.")
    whole, _, tenth = raw.partition(".")
    n = int(whole) * 10 + int(tenth or "0")
    if n > 1000:
        raise ValueError("A coordinate is outside the selected area.")
    return n


def project(points, region):
    """Map image percentages to the primary display, preserving exact endpoints."""
    x, y, u, v = region
    return tuple(
        (x, y)[i % 2] + (p * (u - x, v - y)[i % 2] + 500) // 1000 for i, p in enumerate(points)
    )


def rectangle(points):
    x, y, u, v = points
    if x == u or y == v:
        raise ValueError("Give two opposite corners with visible width and height.")
    return min(x, u), min(y, v), max(x, u), max(y, v)


@dataclass(frozen=True)
class Glove:
    size: int = 55
    angle: int | None = 35
    gap: int = 0


def glove_options(fields):
    """Canonical styling on an anchored glove. None for angle means choose a clear side."""
    options = {}
    bounds = {"size": (12, 120), "angle": (-360, 360), "gap": (0, 96)}
    for field in fields:
        name, _, value = field.partition("=")
        if name not in bounds or name in options:
            raise ValueError("Use point x y with optional size=32 angle=auto gap=12.")
        if name == "angle" and value == "auto":
            options[name] = None
            continue
        lo, hi = bounds[name]
        if not re.fullmatch(r"-?[0-9]{1,3}", value) or not lo <= int(value) <= hi:
            raise ValueError(f"Give {name} a whole number from {lo} to {hi}.")
        options[name] = int(value) % 360 if name == "angle" else int(value)
    return Glove(**options)


@dataclass(frozen=True)
class Instruction:
    key: str
    tool: str
    coords: tuple = ()
    value: str | Edit | LinkRequest | Cue | Flight | WindowRequest | bindings.Spec | tuple = ""
    color: str = ""
    speech: str = ""
    glove: Glove | None = None

    def signature(self):
        # Only the digest is retained for command-level duplicate detection.
        return hashlib.sha256(repr(self).encode("utf8")).digest()


def read_line(raw):
    """Parse one receipt, including a bounded presentation around one drawing."""
    if type(raw) is not str or len(raw) > 512 or any(c in raw for c in "\r\n\0"):
        raise ValueError("Use a single short line.")
    head, split, body = raw.partition("|")
    fields = head.split()
    if len(fields) < 2 or not ID.fullmatch(fields[0]):
        raise ValueError("Start with a fresh ID, for example 1 arrow 68 42.")
    key, tool, *args = fields
    tool = tool.lower()
    text = content(body.strip())[0] if split else ""
    # Keep the original numeric turbine control and its receipt identity.
    if tool == "flow" and args and args[0].lower() in (*flow.STYLES,*flow.CONTROL,"edit"):
        coords, request = flow.parse(args,text,percent)
        return Instruction(key, "path_flow", coords, value=request, speech=text)
    if tool in ("link","unlink"):
        return Instruction(key,tool,value=bindings.parse(tool,args,text))
    if tool == "dial":
        return Instruction(key, tool, value=parse_dial(args, text))
    if tool == "window":
        req = parse_window(args, text, parse=read_line, tools=TOOLS)
        return Instruction(key, tool, req.drawing.coords, value=req)
    if tool == "gesture":
        if (text or len(args) not in (3, 4) or not re.fullmatch("[0-9a-f]{16}", args[0])
                or args[1] != "on"):
            raise ValueError("Use gesture TAG on ID@revision or gesture TAG on creator.part.")
        _, request, _ = parse_link("look_at", args[2:], percent)
        return Instruction(key, tool, value=(args[0], request))
    if tool in ("recall", "add_scene", "stop_scene"):
        if text or len(args) != 1 or not ID.fullmatch(args[0]):
            raise ValueError("Use recall TAG, add_scene TAG or stop_scene PLAY_ID.")
        if tool != "stop_scene" and not re.fullmatch("[0-9a-f]{16}", args[0]):
            raise ValueError("Use the 16-character tag from Scenes.")
        return Instruction(key, tool, value=args[0])
    if tool == "cue":
        spec, speech = parse_cue(
            args, text, parse=read_line, percent=percent, tools=TOOLS, centered=CENTERED
        )
        if len(speech) > 200:
            raise ValueError("Keep each explanation to 200 characters.")
        return Instruction(key, tool, () if spec.follow else spec.drawing.coords, value=spec, speech=speech)
    if tool == "cancel":
        if text or len(args) != 1 or not ID.fullmatch(args[0]):
            raise ValueError("Use cancel followed by the active cue ID.")
        return Instruction(key, tool, value=args[0])
    if len(text) > 200:
        raise ValueError("Keep each explanation to 200 characters.")
    if tool == "route":
        coords, options = routes.parse(args, percent)
        return Instruction(key, tool, coords, value=options, speech=text)
    if tool in ("hover", "fly"):
        coords, value = parse_flight(tool, args, percent)
        return Instruction(key, tool, coords, value=value, speech=text)
    if tool in LINK_TOOLS or tool == "orbit" and args and (
        "@" in args[0] or len(args) == 1 or "." in args[0] and
        (len(args) > 2 or args[1].isalpha() or args[1].startswith("radius="))
    ):
        if text and tool not in ("look_at", "look_set", "orbit"):
            raise ValueError("Attachment controls do not send captions.")
        tool, request, coords = parse_link(tool, args, percent)
        return Instruction(key, tool, coords, value=request, speech=text)
    if tool in EDIT_TOOLS or (tool == "remove" and args and "@" in args[0]):
        edit = parse_edit(tool, args, text, percent)
        return Instruction(key, tool, edit.center, value=edit)
    if tool in COMMANDS:
        return Instruction(key, tool, parse_model(tool, args), speech=text)
    if tool in LAYER_OPS:
        if text or len(args) != 1 or not ID.fullmatch(args[0]):
            raise ValueError("Give one short layer name.")
        return Instruction(key, tool, value=args[0])
    if tool in ("clear", "undo", "redo", "screen", "say"):
        if args or (tool == "say") != bool(text):
            raise ValueError(
                "Use say | followed by text. Clear, undo and screen take no arguments."
            )
        return Instruction(key, tool, speech=text)
    if tool in ("face", "remove"):
        if len(args) != 1 or not ID.fullmatch(args[0]):
            raise ValueError("Use a face name or the ID of an earlier drawing.")
        if tool == "remove" and text:
            raise ValueError("Remove takes only a drawing ID.")
        if tool == "face" and args[0] not in FACES:
            raise ValueError("Try wink, happy, curious, love or surprised.")
        return Instruction(key, tool, value=args[0], speech=text)
    if tool not in TOOLS and tool != "region":
        raise ValueError("Unknown drawing. Open Guide for supported tools.")
    color = ""
    if args and args[-1].startswith("@"):
        color = PALETTE.get(args.pop()[1:].lower())
        if not color or tool in ("region", "fly", "look", "orbit", "spot", "orrery", "image"):
            raise ValueError("Use a palette color on a drawing, for example @gold.")
    glove = None
    if tool == "point" and len(args) > 2:
        options = glove_options(args[2:])
        glove = options if options != Glove() else None
        args = args[:2]
    if tool == "region" and text:
        raise ValueError("Region takes only two screen corners.")
    allowed = {2} if tool in POINT else {4}
    if tool in BOX | {"arrow", "image", "orrery"}:
        allowed = {2, 4}
    if tool == "path":
        allowed = {4, 6, 8, 10, 12, 14, 16}
    if len(args) not in allowed:
        raise ValueError("Give x y for a point, two corners for a box or 2–8 points for a path.")
    coords = tuple(percent(k) for k in args)
    if tool == "label":
        if not text or len(text) > 64 or not text.isprintable():
            raise ValueError("Use label x y | followed by up to 64 printable characters.")
        return Instruction(key, tool, coords, value=text, color=color)
    return Instruction(key, tool, coords, color=color, speech=text, glove=glove)


def _geometry(command, area, viewport, *, target=None):
    """Resolve current absolute coordinates only at admission. Point circles stay circular."""
    pts = project(command.coords, area) if target is None else target
    if len(pts) == 2 and command.tool in BOX:
        x, y = pts
        w, h = viewport
        a, b, c, d = area
        radius = max(1, min((c - a) * w, (d - b) * h) * 0.085)
        rx, ry = max(1, round(radius / w)), max(1, round(radius / h))
        pts = (max(a, x - rx), max(b, y - ry), min(c, x + rx), min(d, y + ry))
    if command.tool in BOX | {"arrow"} and len(pts) == 4:
        return rectangle(pts)
    if any(pts[i : i + 2] == pts[i + 2 : i + 4] for i in range(0, len(pts) - 2, 2)):
        raise ValueError("Two neighboring points would coincide. Space them farther apart.")
    return pts


def _drawing(cmd, pts):
    tool = cmd.tool
    color = cmd.color or ("Pink" if tool == "heart" else "Gold" if tool == "arrow" else "Mint")
    if tool in ("orrery", "image"):
        # This bounded, timed position is painted using the operator's preloaded artwork.
        return [("pulse", *pts[:2], "dot", "Sky", 28, 70, 3, 0, *pts[2:])]
    if tool == "arrow":
        return [
            ("smart_arrow", "point" if len(pts) == 2 else "rect", *pts, "auto", 16, 108, color, 5)
        ]
    if tool in BOX:
        kind = {"ring": "ellipse", "frame": "corners", "halo": "corners"}.get(tool, tool)
        prop = dict(kind=kind, points=list(pts), color=color, width=4)
        if tool == "heart":
            prop.update(motion="draw", fill=color, opacity=12)
        elif tool == "highlight":
            prop.update(opacity=12, fill=color, width=2)
        elif kind == "corners":
            prop.update(padding=5, size=24)
        return [("shape", prop)]
    if tool == "point":
        glove = cmd.glove or Glove()
        angle = 35 if glove.angle is None else glove.angle
        return [("glove", *pts, "stick", color, glove.size, 78, 3, angle)]
    if tool == "label":
        # Only a timed anchor goes through the shared visual mailbox. Text stays local.
        return [("pulse", *pts, "dot", color, 12, 70, 3, 0)]
    if tool == "pulse":
        return [("pulse", *pts, "ripple", color, 54, 88, 3, 0)]
    if tool == "spot":
        return [("spotlight", *pts)]
    if tool == "star":
        return [("cloud", *pts, "fireflies", color, 78, 88, 4, 0)]
    if tool in ("comet", "arc", "trail"):
        return [
            ("pulse", *pts[:2], "sweep" if tool == "arc" else tool, color, 40, 92, 3, -72, *pts[2:])
        ]
    if tool == "beam":
        return [("highlighter", *pts, color, 9)]
    if tool in ("line", "path"):
        # Bounded straight segments use the regular visual offer and expiry path.
        return [("line", *pts[i : i + 4]) for i in range(0, len(pts) - 2, 2)]
    return []


def _companion(cmd, pts):
    if cmd.tool == "label":
        return []
    if cmd.tool == "face":
        return [("face_set", cmd.value)]
    if cmd.tool == "hover":
        return [("move", "hover", *cmd.value)]
    if not pts:
        return []
    if len(pts) == 4 and cmd.tool in BOX | {"arrow"}:
        x, y, u, v = pts
        x, y = (x + u) // 2, (y + v) // 2
    else:
        x, y = pts[-2:]
    if cmd.tool == "fly":
        options = cmd.value or Flight()
        bend = options.bend if options.bend is not None else (-48 if y > 350 else 46)
        return [("move", "swoop", x, y, options.duration, bend, options.drift, options.seed)]
    if cmd.tool == "orbit":
        return [("look_at", x, y), ("move", "orbit", x, y, 89, 3100)]
    if cmd.tool == "look":
        return [("look_at", x, y)]
    return _approach(cmd, pts, x, y)


def _approach(cmd, pts, x, y):
    # Approach from the open side, keeping the center and the label readable.
    offset = 145 if x < 500 else -145
    dx, dy = max(78, min(922, x + offset)), max(105, min(895, y + 85 if y < 600 else y - 85))
    # Retain the old bearing, but follow the admitted mark through later edits.
    # A path owns its last vertex through the final segment.
    index = len(pts) // 2 - 2 if cmd.tool == "path" else 0
    anchor = "tip" if cmd.tool in ("line", "path", "beam") else "center"
    watch = ("look_at", f"ink_{cmd.key}_{index}", anchor)
    return [
        watch,
        ("move", "swoop", dx, dy, 1640, -56 if y > 400 else 53, 7, (x + y) % 991),
        ("face_set", "love" if cmd.tool == "heart" else "curious"),
    ]


@dataclass(frozen=True)
class Stroke:
    start: float
    span: float
    color: str


class InkBoard(MarkupBoard):
    """Sample growing lines without mutating the admitted marks or their deadlines."""

    def __init__(self, clock):
        super().__init__(clock=clock, wall=clock, continuous=True)
        self.strokes = {}
        self.halos = {}
        self.pictures = {}
        self.labels = {}
        self.gloves = {}
        self.sizes = {}
        self.layers = Layers()
        self.links = None
        self.character = "Cinder owl"
        self.place(128, 565)
        self.show_character(True)

    def prune(self):
        super().prune()
        live = {m.cue_id for m in self.suggestions}
        for table in (self.strokes, self.halos, self.pictures, self.labels, self.gloves, self.sizes):
            for k in table.keys() - live:
                del table[k]

    def _redirect_frame(self, now):
        """Use the physical surface and the same linked targets as this instant's paint."""
        return self.links.motion_pose(self, self.links.ink.link.viewport, now, self.links.snapshot(now))

    def _motion(self, action, args, until, *, local, repeat=False):
        frame_at = self._redirect_frame if self.links is not None else None
        accepted = super()._motion(action, args, until, local=local, repeat=repeat, frame_at=frame_at)
        if accepted and self.links is not None and action == "move" and args[0] == "route":
            path = self.motion.move.flight[0]
            path.area = self.links.ink.region
            if path.profile:
                # A half-resolution renderer still follows the full physical preview.
                path.viewport = self.links.ink.link.viewport
        return accepted

    def character_frame(self, viewport=(1280, 720), *, projected=None, moment=None):
        if self.links is None:
            return super().character_frame(viewport)
        self.prune()
        now = self.clock() if moment is None else moment
        if moment is None:
            projected = self.links.snapshot(now)
        return self.links.motion_pose(self, viewport, now, projected)

    def marks(self, *, projected=None, moment=None):
        result = []
        now = self.clock() if moment is None else moment
        admitted = super().marks()
        if moment is None and self.links is not None:
            projected = self.links.snapshot(now)
        if projected is not None:
            table = {m.cue_id: m for item in projected.values() for m in item.marks}
            admitted = [table[m.cue_id] if m.cue_id else m for m in admitted
                        if not m.cue_id or m.cue_id in table]
        for mark in admitted:
            if mark.aim and mark.cue_id in self.sizes:
                mark = replace(mark, aim=replace(mark.aim, length=self.sizes[mark.cue_id]))
            spec = self.strokes.get(mark.cue_id)
            if spec:
                fraction = 1 if self.reduced else min(1, (now - spec.start) / spec.span)
                if fraction <= 0:
                    continue
                x, y, u, v = mark.points
                end = (round(x + (u - x) * fraction), round(y + (v - y) * fraction))
                if end == (x, y):
                    continue
                mark = replace(mark, points=(x, y, *end), color=spec.color)
            result.append(mark)
        return self.layers.ordered(result)


class LiveInk:
    """One local controller. Reuse DirectLink for validated, ordered, display-only delivery."""

    def __init__(self, *, clock=time.perf_counter):
        from aurora_buddy_scene_player import ScenePlayer

        self.clock = clock
        self.board = InkBoard(clock)
        self.buddy = Companion(clock=clock, wall=clock)
        self.buddy.reading = Reading(rate=28, hold=1.45)
        self.link = DirectLink(self.buddy, self.board, clock=clock, wall=clock)
        self.region = SCREEN
        self.used = {}
        # A reserved scene child may never play. Record only which existing IDs
        # came from successful direct submissions. No text, coordinates or history.
        self.direct_ids = set()
        self.groups = {}
        self.kinds = {}
        self.links = self.board.links = LiveLinks(self)
        self.window = WindowTrack(self)
        self.playback = Playback()
        self.scenes = ScenePlayer()
        self.flows = flow.FlowBank()
        self.active_route = self.route_preview = None
        self.caption_allowed = None
        self.model = None
        self.image_ready = False
        self.mesh_parts = ()
        self.mesh_centers = ()
        self.mesh_origin = None
        self.dial = self.dial_preview = None
        self.warming = None

    def show(self, width, height):
        if self.link.closed or self.board.listening or min(width, height) <= 0:
            raise ValueError("Open a fresh display first.")
        self.link.viewport = width, height
        self.link.change_surface(True)
        self.link.arm()

    def hide(self):
        self.flows.clear()
        self.active_route = self.route_preview = None
        self.dial = self.dial_preview = None
        self.window.release("hidden")
        self.scenes.interrupt(self, "hidden")
        self.playback.finish(self, "hidden")
        self.link.disarm()
        self.buddy.hide()
        self.region = SCREEN
        self.groups.clear()
        self.kinds.clear()
        self.links.reset()
        self.board.layers = Layers()
        self.model = None
        self.warming = None
        self.board.prune()

    def ready(self):
        """Start a requested build at the first usable 3D frame, including a cold launch."""
        if self.model is not None and self.warming is not None:
            self.model = replace(self.model, at=self.clock())
            if self.dial:
                self.dial = replace(self.dial, at=self.model.at)
        self.warming = None

    def close(self):
        self.hide()
        self.scenes.clear()
        self.scenes.stage_gesture(None)
        self.link.close()
        self.board.close()
        self.buddy.close()

    def tick(self, *, dispatch=True):
        self.flows.expire(self)
        if self.dial and (self.link.generation != self.dial.generation or not self.board.listening
                          or self.link.closed or self.board.dragging):
            self.retire_dial()
        self.board.prune()
        live = {m.cue_id for m in self.board.suggestions}
        # Segments can have slightly different delivery times. Retire the whole
        # path at the first loss, never expose a truncated group for editing.
        for name, ids in tuple(self.groups.items()):
            if not live.issuperset(ids):
                del self.groups[name]
                self.kinds.pop(name, None)
                if live.intersection(ids):
                    self.board.suggestions = tuple(m for m in self.board.suggestions if m.cue_id not in ids)
                    self.board.prune()
        self.board.layers.prune(self.groups)
        self.window.prune()
        self.links.prune()
        if self.playback.current:
            try:
                self.playback.advance(self, dispatch=dispatch)
            except (ValueError, RuntimeError, OSError) as exc:
                self.hide()
                raise RuntimeError("Compound cue interrupted. Layer disarmed.") from exc
        self.buddy.advance()
        if self.buddy.bubble and self.buddy.bubble.done and self.buddy.bubble.age >= 4:
            self.buddy.dismiss()

        if self.active_route:
            _, owned, surface = self.active_route
            if (self.board.motion.move is not owned or self.board.dragging or not self.board.listening
                    or surface != (self.link.generation, self.link.viewport, self.region)):
                if self.board.motion.move is owned:
                    self.board.motion.move = None
                self.active_route = self.route_preview = None
        bindings.expire(self)

    def route_points(self, cmd, *, size=None):
        """Map once to the actual screen. Reject points that would silently hit a margin."""
        size = self.link.viewport if size is None else size
        coords = project(cmd.coords, self.region)
        stops = tuple(zip(coords[::2], coords[1::2]))
        routes.check_points(stops)
        for index, (x, y) in enumerate(stops, 1):
            room = routes.clearance((x*size[0]/1000, y*size[1]/1000), size)
            if room < -1e-8:
                raise ValueError(f"Point {index} needs {math.ceil(-room)} px more edge clearance. Move it inward.")
        return stops

    def route_handles(self, cmd, *, size=None):
        """Explicit controls use the same area and conservative margins as stops."""
        if len(cmd.value) == 3:
            return ()
        size = self.link.viewport if size is None else size
        controls = tuple((i, *project((x,y), self.region)) for i, x, y in cmd.value[3])
        for i, x, y in controls:
            if routes.clearance((x*size[0]/1000, y*size[1]/1000), size) < -1e-8:
                raise ValueError(f"Move handle {routes.handle_name(i)} inward from the screen edge.")
        return controls

    def mark_status(self):
        """The same ID, revision and geometry for the dock, attached status and rehearsal."""
        self.tick()
        rows = [item.describe(self.board, self.region) for item in drawings(self)]
        for row in rows:
            if row["id"] in self.window.pins:
                row["window"] = self.window.tag
            if row["id"] in self.links.parents:
                row["attached_to"] = self.links.parents[row["id"]].source
        return rows

    def cue_status(self):
        """Metadata only. Reading an ID or phase never advances the timer."""
        status = self.playback.status(self)
        result = {"compound": status} if status else {}
        result.update(self.scenes.status())
        result.update(self.window.status())
        if self.model and self.model.bindings:
            result["property_links"] = bindings.describe(self.model, bindings.moment(self), self.board.reduced)
        flowing = self.flows.describe(self)
        if flowing:
            result["flows"] = flowing
        if self.active_route:
            key, move, surface = self.active_route
            if (self.board.motion.move is move and self.clock() < move.until
                    and surface == (self.link.generation, self.link.viewport, self.region)
                    and self.board.listening and not self.board.dragging):
                path = move.flight[0]
                plan = path.plan(move.origin, self.link.viewport)
                result["route"] = dict(id=key, curve=path.curve, pace=path.pace,
                                       ms=round(move.duration*1000), points=len(path.points),
                                       length_px=round(plan.length, 2), edge_px=round(plan.guide.clearance, 2),
                                       steady=self.board.reduced)
                if plan.motion:
                    elapsed = (self.clock()-move.start)/move.duration
                    result["route"]["motion"] = plan.motion.describe(plan, elapsed)
        if self.dial:
            moment = self.clock() if self.warming is None else self.warming
            result["dial"] = self.dial.status(moment, self.board.reduced)
        return result

    def retire_dial(self):
        """Discard the owned model and any uncommitted preview without touching other marks."""
        if not self.dial:
            return
        self.dial = self.dial_preview = None
        if self.model is not None:
            self.links.model_changed(self.model, None, "")
            self.model = self.warming = None
            self.links.prune()

    def cancel_cue(self, key):
        """The local Stop cue button needs no new ID, including at the command limit."""
        active = self.playback.current
        if not active or active.key != key:
            raise ValueError("Choose the current cue ID. Nothing stopped.")
        self.playback.finish(self, "cancelled")

    def tracking_status(self):
        self.tick()
        return self.links.status()

    def part_status(self):
        if self.model is None:
            return None
        now = self.clock() if self.warming is None else self.warming
        return motion3d.describe(self.model, self.links.parts, now, self.board.reduced)

    def _dismissal(self, key):
        mark = next(m for m in self.board.suggestions if m.cue_id == key)
        return ("dismiss", f"{key}@{mark.revision}")

    def _presentation(self, cmd, target, *, pinned=False):
        drawing = replace(cmd.value.drawing, key=cmd.key)
        if drawing.tool == "image" and not self.image_ready:
            raise ValueError("Choose a PNG with --ink-image at launch first.")
        pts = (self.window.geometry(drawing.tool, drawing.coords) if pinned else
               _geometry(drawing, self.region, self.link.viewport, target=target))
        if len(pts) == 4 and drawing.tool in BOX | {"arrow"}:
            x, y = (pts[0] + pts[2]) // 2, (pts[1] + pts[3]) // 2
            if target and (x, y) != target:
                raise ValueError("This shape would cross the region edge. Try a pulse or point.")
        else:
            x, y = pts[-2:]
        mapper = (lambda coords, area: self.window.map(coords)) if pinned else project
        actions, tracking = actions_for(self, cmd, _approach(drawing, pts, x, y), mapper)
        return drawing, _drawing(drawing, pts), actions, tracking

    def submit(self, raw):
        cmd = read_line(raw)
        if not self.board.listening or self.link.closed or self.board.dragging:
            raise ValueError("Show the layer before sending a cue.")
        signature = cmd.signature()
        if cmd.key in self.used:
            if self.used[cmd.key] != signature:
                raise ValueError("ID already used. Give a new decision a fresh ID.")
            return "duplicate"
        if len(self.used) >= 320:
            raise ValueError("This session is full. Close the bar and start a fresh session.")
        # An interruption at the arrival instant must precede caption delivery.
        self.tick(dispatch=False)
        if cmd.tool == "dial":
            updated, model = decide(self, cmd)
            if updated is None:
                self.retire_dial()
            else:
                if model is not self.model:
                    self.links.model_changed(self.model, model, updated.key)
                self.model, self.dial, self.dial_preview = model, updated, None
            self.used[cmd.key] = signature
            return "accepted"
        if cmd.tool in ("recall", "add_scene", "stop_scene", "gesture"):
            return self.scenes.control(self, cmd, signature)
        decision = self._deliver(cmd, signature, dispatch=not self.scenes.current)
        if decision == "accepted":
            self.direct_ids.add(cmd.key)
        if self.scenes.current:
            self.scenes.interrupt(self, "interrupted")
        return decision

    def _deliver(self, cmd, signature, *, geometry=False, dispatch=True):
        """Common dispatch for a fresh manual line or the next pre-reserved scene step."""
        pinned = isinstance(cmd.value, WindowRequest)
        if pinned:
            self.window.check(cmd.value.tag)
            cmd = replace(cmd.value.drawing, key=cmd.key)
        if cmd.tool == "cancel":
            self.cancel_cue(cmd.value)
            self.used[cmd.key] = signature
            return "accepted"
        next_area = self.region
        text = cmd.speech
        layers = self.board.layers
        next_model = self.model
        discarded = []
        revision = None
        binding = shift = tracking = None
        drawing = cmd
        attached = None
        spec = cmd.value if isinstance(cmd.value, Cue) else None
        if cmd.tool in ("link","unlink"):
            next_model = bindings.prepare(self,cmd)
            marks, actions = [], []
        elif cmd.tool == "path_flow":
            next_flow = self.flows.prepare(self, cmd, project)
            marks, actions = [], []
        elif isinstance(cmd.value, LinkRequest):
            marks = []
            if cmd.tool in ("look_at", "look_set", "orbit"):
                actions, tracking = self.links.motion_actions(cmd)
            elif cmd.tool in ("release_gaze", "stop_motion"):
                actions = [(cmd.tool,)]
            else:
                revision, binding, shift = self.links.prepare(
                    cmd, project(cmd.coords, self.region), Glove()
                )
                actions = list(revision.actions)
        elif isinstance(cmd.value, Edit):
            item = resolve(self, cmd)
            if cmd.tool in ("remove", "restore"):
                layers.suppress(item.name, cmd.tool == "remove")
                visibility_changed(self.board, self.groups[item.name])
                self.used[cmd.key] = signature
                self.tick(dispatch=dispatch)
                return "accepted"
            revision = plan(self, cmd, item, project(cmd.coords, self.region), Glove())
            if cmd.value.center and item.name in self.links.parents:
                raise ValueError("Move the leader or detach this drawing first.")
            self.links.check_layout(revision, cmd.tool)
            marks, actions = [], list(revision.actions)
        elif cmd.tool in LAYER_OPS or cmd.tool in ("undo", "redo"):
            if cmd.tool in LAYER_OPS:
                layers.edit(cmd.tool, cmd.value)
                # End a watch when its target leaves the visible layer set.
                self.board.motion.prune(layers.ordered(self.board.suggestions), self.clock())
            else:
                name = layers.reversal(cmd.tool == "undo")
                visibility_changed(self.board, self.groups[name])
            self.used[cmd.key] = signature
            self.tick(dispatch=dispatch)
            return "accepted"
        elif cmd.tool in ("clear", "screen", "region"):
            if (layers.locked.intersection(layers.owners.values())
                    or any(item.layer in layers.locked for item in self.flows.live.values())):
                raise ValueError("Unlock drawings before clearing or changing coordinates.")
            if cmd.tool == "region":
                next_area = rectangle(cmd.coords)
            elif cmd.tool == "screen":
                next_area = SCREEN
            if next_model and next_model.bindings:
                next_model = bindings.retire(next_model,{b.key for b in next_model.bindings},bindings.moment(self))
            marks, actions = [], [("erase",), ("release_gaze",), ("stop_motion",)]
        elif cmd.tool in COMMANDS:
            moment = self.clock() if self.warming is None else self.warming
            args = cmd.coords
            if cmd.tool in motion3d.COMMANDS:
                args = motion3d.resolve_parts(cmd.tool, args, self.links.parts)
            next_model = bindings.model_edit(
                self.model, cmd.tool, args, moment,
                lambda model: change(model, cmd.tool, args, moment, self.mesh_parts, mesh_centers=self.mesh_centers),
            )
            marks, actions = [], []
            if cmd.tool in ("turbine", "model", "sketch") and "watch" not in self.links.tracks:
                x, y, _ = next_model.anchor
                actions = [("look_at", round(10 * x), round(10 * y))]
            elif cmd.tool == "focus" or cmd.tool in ("glide", "off") and "watch" not in self.links.tracks:
                actions = [("release_gaze",)]
        elif cmd.tool == "remove":
            name = cmd.value
            if name not in self.groups:
                raise ValueError("The drawing has expired or is already gone.")
            layers.check_edit(layers.owners[name])
            marks, actions = [], [self._dismissal(k) for k in self.groups[name]]
        elif cmd.tool == "route":
            if (not self.board.visible or self.board.motion.move and self.board.motion.move.local
                    or self.clock() <= self.board._cutoff):
                raise ValueError("Release local movement and show Cinder before a flight.")
            bindings.check_flight(self)
            curve, pace, ms = cmd.value[:3]
            stops = routes.pack(self.route_points(cmd))
            grips = self.route_handles(cmd)
            extra = (routes.encode_handles(grips),) if grips else ()
            profile = routes.profile_of(cmd.value)
            if profile:
                extra += (profile.wire(),)
            marks = []
            actions = [("move", "route", curve, pace, stops, *extra, ms)]
        elif isinstance(cmd.value, Flight) and cmd.value.target:
            _, point = resolve_target(self, cmd.value.target)
            # Approach the chosen object from its open side. Flight by itself
            # leaves gaze untouched, just like the original fixed-point fly.
            landing = _approach(cmd, point, *point)[1][2:4]
            marks, actions = [], _companion(cmd, landing)
        elif spec:
            layers.check_edit(layers.active)
            target = None
            if spec.follow:
                attached, target = resolve_target(self, spec.follow)
            drawing, marks, actions, tracking = self._presentation(cmd, target, pinned=pinned)
        else:
            if cmd.tool == "image" and not self.image_ready:
                raise ValueError("Choose a PNG with --ink-image at launch first.")
            pts = (self.window.geometry(cmd.tool, cmd.coords) if pinned else
                   _geometry(cmd, self.region, self.link.viewport))
            marks = _drawing(cmd, pts)
            actions = _companion(cmd, pts)
            if marks:
                layers.check_edit(layers.active)
                # An explicit named lock survives unrelated drawing cues.
                if "watch" in self.links.tracks:
                    actions = [a for a in actions if a[0] != "look_at"]
                if "move" in self.links.tracks:
                    actions = [a for a in actions if a[0] != "move"]
        if geometry and (marks or cmd.tool in COMMANDS):
            # A selected drawing is placed without the ordinary implicit owl approach.
            actions = []
        if marks:
            discarded = [k for name in layers.branch() for k in self.groups[name]]
            if len(self.board.suggestions) + len(marks) - len(discarded) > 8:
                raise ValueError("Eight marks fit. Remove a drawing or wait for expiry.")
        keys = []
        cues = [
            dict(id=f"drop_{cmd.key}_{i}", visual=list(self._dismissal(k)), surface="primary")
            for i, k in enumerate(discarded)
        ]
        if discarded and len(discarded) == len(self.board.suggestions):
            # No unrelated mark can be affected. Leave enough room in the
            # 16-item batch even when replacing an entire seven-edge path.
            cues = [dict(id=f"drop_{cmd.key}_all", visual=["erase"], surface="primary")]
        elif len(cues) + len(marks) + len(actions) + bool(text) > 16:
            if spec:
                raise ValueError("The complete cue needs more than 16 actions. Clear a drawing first.")
            actions = actions[:1]
        for i, action in enumerate(marks + actions):
            key = f"ink_{cmd.key}_{i}"
            entry = dict(id=key, visual=list(action), surface="primary")
            if i < len(marks):
                entry["hold_ms"] = HOLD
                keys.append(key)
            elif action[0] == "look_at":
                entry["hold_ms"] = HOLD
            elif action[:2] == ("move", "route") and action[-1] > 4200:
                entry["hold_ms"] = max(6000, action[-1] + 1200)
            cues.append(entry)
        speech_id = "cap_" + cmd.key if text else ""
        delayed = bool(text and spec and not spec.immediate and not self.board.reduced)
        if text:
            cues.append(dict(id=speech_id, text=text, after_ms=spec.duration if delayed else 0))
        # DirectLink validates the whole group before it reserves anything.
        receipts = self.link.submit(dict(cues=cues)) if cues else []
        self.used[cmd.key] = signature
        if any(row["decision"] != "scheduled" for row in receipts):
            self.hide()
            raise RuntimeError("Conflicting reservations. Layer disarmed.")
        takeover = self.playback.current and (text or any(
            action[0] in ("move", "look_at", "face_set", "stop_motion", "release_gaze")
            for action in actions
        ))
        if takeover and self.playback.pending:
            self.link.cancel_speech(self.playback.pending)
        if text:
            # A new answer replaces old speech without waiting behind an unrelated target.
            self.buddy._retire()  # Keep the operator cutoff and the new delivery stamp intact.
        try:
            held = speech_id if delayed else self.playback.pending
            results = self.link.advance(defer_speech=held) if held else self.link.advance()
            if len(results) != len(cues) - int(delayed) or any(
                r["decision"] not in ("accepted", "started") for r in results
            ):
                raise RuntimeError("Delivery was interrupted. Layer disarmed.")
            if takeover:
                self.playback.finish(self, "interrupted")
            if revision:
                revision.finish(self.board)
                self.links.commit(cmd, revision, binding, shift)
            if tracking:
                self.links.remember_tracks(tracking, cmd.tool == "orbit")
        except (ValueError, RuntimeError, OSError) as exc:
            self.hide()
            raise RuntimeError("Delivery was interrupted. Layer disarmed.") from exc
        if self.dial and cmd.tool in ("clear", "screen", "region"):
            self.retire_dial()
            next_model = None
        elif self.dial and cmd.tool in COMMANDS:
            # A normal model edit takes ownership. A late drag cannot drive that replacement.
            self.dial = self.dial_preview = None
        if cmd.tool == "path_flow":
            self.flows.commit(cmd.value, next_flow)
        elif cmd.tool in ("clear", "screen", "region"):
            self.flows.clear()
        self.region = next_area
        if cmd.tool == "release_gaze":
            self.links.focus_gaze = False
        elif cmd.tool == "focus" or next_model is not None and self.model is None:
            self.links.focus_gaze = True
        if self.model is not next_model:
            self.links.model_changed(self.model, next_model, cmd.key, tool=cmd.tool)
        self.model = next_model
        if next_model is None:
            self.warming = None
        if cmd.tool in ("clear", "screen", "region"):
            self.buddy.dismiss()
            if cmd.tool == "region":
                self.window.release("region")
        if keys:
            self.groups[cmd.key] = tuple(keys)
            self.kinds[cmd.key] = drawing.tool
            layers.owners[cmd.key] = layers.active
        if drawing.tool in ("orrery", "image"):
            self.board.pictures[keys[0]] = drawing.tool
        if drawing.tool == "label":
            self.board.labels[keys[0]] = drawing.value
        if drawing.glove:
            self.board.gloves[keys[0]] = drawing.glove
        if drawing.tool in ("line", "path"):
            w, h = self.link.viewport
            lengths = [math.hypot((x - u) * w, (y - v) * h) for _, x, y, u, v in marks]
            scale = min(2.4, 0.55 + 0.24 * len(marks)) / sum(lengths)
            start = self.clock()
            for k, length in zip(keys, lengths):
                duration = length * scale
                self.board.strokes[k] = Stroke(start, duration, drawing.color or "Mint")
                start += duration
        if drawing.tool == "halo":
            self.board.halos[keys[0]] = self.clock()
        if spec:
            if attached:
                self.links.parents[cmd.key] = attached
            try:
                self.playback.start(self, drawing, speech_id, delayed)
            except RuntimeError:
                self.hide()
                raise
        if cmd.tool == "route":
            surface = self.link.generation, self.link.viewport, self.region
            self.active_route = cmd.key, self.board.motion.move, surface
            self.route_preview = None
            try:
                bindings.begin(self, cmd.key, self.board.motion.move)
            except (ValueError, ArithmeticError, RuntimeError, KeyError) as exc:
                self.hide()
                raise RuntimeError("Linked flight interrupted. Layer disarmed.") from exc
        elif cmd.tool == "stop_motion" and self.model and self.model.bindings:
            bindings.cancel(self,{b.key for b in self.model.bindings if b.spec.source in bindings.ROUTE_INPUTS})
        if pinned:
            move = self.board.motion.move if any(a[0] == "move" for a in actions) else None
            face = self.board._suggested_face if any(a[0] == "face_set" for a in actions) else None
            self.window.remember(drawing, move, face, spec.gaze if spec else ())
        self.tick(dispatch=dispatch)
        return "accepted"
