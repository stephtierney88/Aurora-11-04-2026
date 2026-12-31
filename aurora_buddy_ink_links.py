"""Live Ink relationships. Only admitted drawing identities and local model points can be targets."""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass, replace
import math
import re
from weakref import ref

from aurora_avatar_effects import location
from aurora_avatar_motion import ANCHORS, Target, smooth
from aurora_buddy_ink_edits import Edit, drawings, plan, resolve, visibility_changed


LINK_TOOLS = {"attach", "follow", "detach", "slide", "look_at", "look_set", "release_gaze", "stop_motion"}
_REF = re.compile(r"([A-Za-z0-9_-]{1,22})@([1-9][0-9]{0,3})")
_PART = re.compile(r"[A-Za-z0-9_-]{1,22}\.[a-z0-9_-]{1,26}")


@dataclass(frozen=True)
class LinkRequest:
    ref: str = ""
    source: str = ""
    anchor: str = "center"
    offset: tuple | None = (0, 0)
    duration: int = 0
    radius: int = 0


@dataclass(frozen=True)
class WatchRequest(LinkRequest):
    """A single gaze decision over an unordered set of stable identities."""
    members: tuple = ()


MAX_WATCH = 8


def _reference(value):
    match = _REF.fullmatch(value)
    if not match or int(match[2]) > 2048:
        raise ValueError("Use the current drawing ID@revision shown in Marks.")
    return value


def _signed(raw, percent):
    return -percent(raw[1:]) if raw.startswith("-") else percent(raw)


def parse_link(tool, args, percent):
    """Normalize aliases, signed offsets and seconds before checking the command receipt."""
    if tool in ("release_gaze", "stop_motion"):
        if args:
            raise ValueError("Release gaze and stop motion take no arguments.")
        return tool, LinkRequest(), ()
    if not args:
        raise ValueError("Choose a current target in Marks.")
    if tool == "look_set":
        if not 2 <= len(args) <= MAX_WATCH:
            raise ValueError("Give two to eight current marks or parts for one gaze set.")
        for member in args:
            if not _PART.fullmatch(member):
                _reference(member)
        if len({m.partition("@")[0] for m in args}) != len(args):
            raise ValueError("Each gaze target must be distinct.")
        return tool, WatchRequest(members=tuple(sorted(args))), ()
    if tool == "detach" and len(args) == 1:
        return tool, LinkRequest(_reference(args[0])), ()
    if tool == "slide":
        if len(args) != 4 or not re.fullmatch(r"[0-8](?:\.[0-9]{1,3})?", args[3]):
            raise ValueError("Use slide ID@rev x y seconds, for example slide 1@1 70 42 1.2.")
        ms = round(float(args[3]) * 1000)
        if not 200 <= ms <= 8000:
            raise ValueError("Choose 0.2 to 8 seconds.")
        return tool, LinkRequest(_reference(args[0]), duration=ms), tuple(map(percent, args[1:3]))
    follower = ""
    if tool in ("attach", "follow"):
        if len(args) < 2:
            raise ValueError("Use attach child@rev target@rev with optional anchor and offset.")
        tool, follower, args = "attach", _reference(args[0]), args[1:]
    elif tool not in ("look_at", "orbit"):
        raise ValueError("Use detach ID@revision.")
    source, *extra = args
    if not _PART.fullmatch(source):
        _reference(source)
    anchor = extra.pop(0).lower() if extra and extra[0].lower() in ANCHORS else "center"
    if "." in source and anchor != "center":
        raise ValueError("A model part has one projected anchor.")
    if tool == "orbit":
        radius = 140
        if extra:
            if (len(extra) != 1 or not re.fullmatch(r"radius=[0-9]{1,3}", extra[0])
                    or not 24 <= int(extra[0][7:]) <= 240):
                raise ValueError("Use orbit ID@rev with optional radius=24 through radius=240.")
            radius = int(extra[0][7:])
        return tool, LinkRequest(source=source, anchor=anchor, radius=radius), ()
    offset = (0, 0)
    if follower and extra == ["keep"]:
        offset = None
    elif follower and len(extra) == 2:
        offset = tuple(_signed(n, percent) for n in extra)
    elif extra:
        raise ValueError("Use center, left, right, top, bottom or tip. Attach also takes keep or dx dy.")
    return tool, LinkRequest(follower, source, anchor, offset), ()


@dataclass(frozen=True)
class Binding:
    source: str
    key: int
    anchor: str
    offset: tuple = (0, 0)

    def valid(self, items, parts):
        if not self.key:
            return self.source in parts
        item = items.get(self.source)
        return (item is not None and item.state in ("visible", "locked")
                and item.marks[0].key == self.key)


@dataclass(frozen=True)
class WatchSet:
    """Keep every original binding, never drop a missing member from the mean."""
    members: tuple

    def valid(self, items, parts, lost):
        return all(m.source not in lost and m.valid(items, parts) for m in self.members)


@dataclass(frozen=True)
class Slide:
    start: float
    span: float
    shift: tuple

    def offset(self, now):
        remaining = 1 - smooth((now - self.start) / self.span)
        return tuple(round(v * remaining) for v in self.shift)


def center(item):
    a, b, c, d = item.bounds
    return (a + c) // 2, (b + d) // 2


def anchor_point(item, anchor, now, reduced):
    """Use the full path geometry. Follow the sampled head of a traveling effect."""
    mark = item.marks[0]
    if mark.effect:
        return location(mark, now, reduced)
    if anchor == "tip":
        return item.marks[-1].points[-2:]
    a, b, c, d = item.bounds
    x, y = center(item)
    return {"center": (x, y), "top": (x, b), "bottom": (x, d),
            "left": (a, y), "right": (c, y)}[anchor]


def translated(item, offset, area):
    """All segments move or none do. Never clamp a guide onto a different point."""
    dx, dy = offset
    if not dx and not dy:
        return item
    a, b, c, d = item.bounds
    x, y, u, v = area
    if a + dx < x or c + dx > u or b + dy < y or d + dy > v:
        return None
    return replace(item, marks=tuple(
        replace(m, points=tuple(p + offset[i % 2] for i, p in enumerate(m.points)))
        for m in item.marks
    ))


def descendants(parents, root):
    """Bounded by the eight physical slots. A source can have several followers."""
    seen = {root}
    for _ in range(len(parents)):
        more = {name for name, link in parents.items() if link.source in seen} - seen
        if not more:
            break
        seen.update(more)
    return seen - {root}


class LiveLinks:
    """Display transforms share the controller's marks, revisions, clocks and receipts."""

    def __init__(self, ink):
        self.ink = ink
        self.parents = {}
        self.slides = {}
        self.tracks = {}
        self.parts = {}
        self.observation = None
        self.focus_gaze = True
        self.rate_pair = None

    def reset(self):
        self.parents.clear()
        self.slides.clear()
        self.tracks.clear()
        self.parts.clear()
        self.observation = None
        self.focus_gaze = True
        self.rate_pair = None

    def rate_changed(self, old, new):
        """Permit a brief bitmap handoff only across this exact, rate-only edit."""
        self.observation = None
        self.rate_pair = None
        if (old and new and (old.bindings or new.bindings) and not old.trace
                and not old.origin and not old.paused and not self.ink.dial
                and old.solids is new.solids and old.hidden == new.hidden):
            self.rate_pair = ref(old), ref(new), self.ink.link.generation

    def same_rig(self, previous):
        if not self.rate_pair:
            return False
        old, new, generation = self.rate_pair
        ink = self.ink
        return (previous is old() and ink.model is not None and ink.model is new()
                and generation == ink.link.generation and not ink.link.closed
                and ink.board.listening and not ink.board.dragging and not ink.window.tag)

    def model_changed(self, old, new, command_id, *, tool=None):
        """Part references include the creating command, even after drop and recreation."""
        self.observation = None
        self.rate_pair = None
        if tool in ("link", "unlink", "motor", "omega"):
            self.rate_changed(old, new)
        if new is None:
            self.parts.clear()
            return
        previous = self.parts if old and old.kind == new.kind else {}
        names = (*new.parts, "blade") if new.kind == "turbine" else new.parts
        self.parts = {k: previous.get(k, f"{command_id}.{k}") for k in names}

    def targets(self):
        model = self.ink.model
        if not model:
            return {}
        return {ref: name for name, ref in self.parts.items()
                if ("runner" if model.kind == "turbine" and name == "blade" else name)
                not in model.hidden}

    def observe(self, frame, viewport, now):
        """Use the exact bitmap's projection only. Never retain a desktop image or guess."""
        self.observation = None
        if not frame or not frame.matches(self.ink.model, now, self.ink.board.reduced):
            return
        points = {}
        w, h = viewport
        for ref, name in self.targets().items():
            point = frame.anchor(viewport, now, name=name)
            if point is not None:
                points[ref] = round(1000 * point[0] / w), round(1000 * point[1] / h)
        self.observation = frame.settings, frame.sampled, frame.reduced, points

    def observed(self, now):
        if self.observation:
            model, stamp, reduced, points = self.observation
            if (model is self.ink.model and reduced == self.ink.board.reduced
                    and model.frame_current(stamp, now, reduced)):
                return points
        return {}

    def items(self):
        return {item.name: item for item in drawings(self.ink)}

    def prune(self):
        """Target loss propagates once. Showing or recreating a target cannot relink anything."""
        if not (self.parents or self.tracks or self.slides):
            return
        board = self.ink.board
        now = self.ink.clock()
        items, parts = self.items(), self.targets()
        for name, slide in tuple(self.slides.items()):
            if (name not in items or not board.layers.visible(name) or board.reduced
                    or now >= slide.start + slide.span):
                del self.slides[name]
        for name in self.parents.keys() - items.keys():
            del self.parents[name]
        active = {k: v for k, v in items.items() if board.layers.visible(k)}
        invalid = {name for name, link in self.parents.items() if not link.valid(active, parts)}
        for name in tuple(invalid):
            invalid.update(descendants(self.parents, name))
        if invalid:
            board.layers.lost.update(invalid)
            keys = set()
            for name in invalid:
                del self.parents[name]
                keys.update(self.ink.groups[name])
            visibility_changed(board, keys)
            board.target_notice = "Attachment lost. Detach to recover the original drawing."
        for channel, (track, link) in tuple(self.tracks.items()):
            if track is not getattr(board.motion, channel):
                del self.tracks[channel]
            elif isinstance(link, WatchSet):
                if not link.valid(active, parts, invalid):
                    setattr(board.motion, channel, None)
                    del self.tracks[channel]
                    self.focus_gaze = False
                    board.target_notice = "Gaze set released. A member is no longer visible."
            elif link.source in invalid or not link.valid(active, parts):
                setattr(board.motion, channel, None)
                del self.tracks[channel]

    def acquire(self, request, items):
        """Resolve a fresh reference once. Subsequent frames use the same stable key."""
        source = request.source
        if "." in source:
            if source not in self.targets():
                raise ValueError("Choose a visible part from this model's current targets.")
            return Binding(source, 0, request.anchor)
        name = source.partition("@")[0]
        item = items.get(name)
        if (not item or item.ref != source or not self.ink.board.layers.visible(name)
                or any(m.expires <= self.ink.clock() for m in item.marks)):
            raise ValueError("The target changed or disappeared. Check the current ID@revision.")
        return Binding(name, item.marks[0].key, request.anchor)

    def point(self, link, projected, now):
        if isinstance(link, WatchSet):
            points = [self.point(m, projected, now) for m in link.members]
            if any(p is None for p in points):
                return None
            return tuple(sum(axis) / len(points) for axis in zip(*points))
        if not link.key:
            return self.observed(now).get(link.source)
        item = projected.get(link.source)
        if item and item.marks[0].key == link.key:
            return anchor_point(item, link.anchor, now, self.ink.board.reduced)
        return None

    def project(self, now, *, items=None, parents=None, slides=None, recovering=None):
        """Compute one presentation pose per drawing. A missing frame never reuses old pixels."""
        items = self.items() if items is None else items
        parents = self.parents if parents is None else parents
        slides = self.slides if slides is None else slides
        visible = {k for k in items if self.ink.board.layers.visible(k) or k == recovering}
        result = {}
        pending = set(visible)
        while pending:
            ready = {k for k in pending if k not in parents or parents[k].source not in pending}
            if not ready:
                raise ValueError("A drawing cannot follow itself, directly or indirectly.")
            for name in ready:
                item = items[name]
                if name in self.ink.window.pins:
                    try:
                        item = self.ink.window.project(item)
                    except (OSError, ValueError):
                        item = None
                elif name in parents:
                    link = parents[name]
                    anchor = self.point(link, result, now)
                    if anchor is None:
                        continue
                    shift = tuple(round(p + d - q) for p, d, q in zip(anchor, link.offset, center(item)))
                    item = translated(item, shift, self.ink.region)
                elif name in slides and not self.ink.board.reduced:
                    item = translated(item, slides[name].offset(now), self.ink.region)
                if item is not None:
                    result[name] = item
            pending.difference_update(ready)
        return result

    def snapshot(self, now):
        if self.parents or self.slides or self.tracks or self.ink.window.pins:
            return self.project(now)
        return None

    def on_model(self, name):
        """Whether the root is a projected part, even through a chain of 2D marks."""
        for _ in range(len(self.parents)):
            link = self.parents.get(name)
            if not link:
                return False
            if not link.key:
                return True
            name = link.source
        return False

    def motion_pose(self, board, viewport, now, projected):
        """Sample existing gaze/orbit tracks using the same resolved geometry as the marks."""
        pose = board._suggested_face or board.expression
        if projected is None:
            return board.motion.sample(board.avatar_at, pose, board.suggestions, now,
                                       board.reduced, viewport)
        motion = copy(board.motion)
        marks = tuple(m for item in projected.values() for m in item.marks)
        for name, pin in self.ink.window.pins.items():
            if pin.watch is not None and pin.watch is motion.watch:
                if name in projected:
                    pt = self.ink.window.map(pin.gaze, visible=False)
                    motion.watch = replace(pin.watch, target=Target(0, "", "fixed", pt))
                else:
                    motion.watch = None
        for channel, (track, link) in self.tracks.items():
            if track is not getattr(motion, channel):
                continue
            pt = self.point(link, projected, now)
            # Keep the real track until its original deadline. A renderer gap
            # hides the pose for this frame without falling back to an old point.
            sampled = replace(track, target=Target(0, "", "fixed", pt)) if pt is not None else None
            setattr(motion, channel, sampled)
        return motion.sample(board.avatar_at, pose, marks, now, board.reduced, viewport)

    def motion_actions(self, cmd):
        """Use normal DirectLink motion admission, including operator ownership and expiry."""
        items = self.items()
        if isinstance(cmd.value, WatchRequest):
            links = WatchSet(tuple(self.acquire(LinkRequest(source=source), items)
                                   for source in cmd.value.members))
            # One existing watch slot and one deadline. Its fixed start is never
            # displayed in place of missing members by motion_pose.
            now = self.ink.clock()
            visible = self.point(links, self.project(now, items=items), now)
            xy = visible if visible is not None else self.ink.board.avatar_at
            return [("look_at", round(xy[0]), round(xy[1]))], links
        link = self.acquire(cmd.value, items)
        if link.key:
            m = items[link.source].marks[0]
            ref = f"{m.cue_id}@{m.revision}"
            look = ("look_at", ref, link.anchor)
            orbit = ("move", "orbit", ref, cmd.value.radius, 3100)
        else:
            # The initial bearing only sets the side of approach. motion_pose
            # never displays it in place of a missing model frame.
            initial = self.observed(self.ink.clock()).get(link.source)
            x, y = initial or tuple(round(p * 10) for p in self.ink.model.anchor[:2])
            look = ("look_at", x, y)
            orbit = ("move", "orbit", x, y, cmd.value.radius, 3100)
        return ([look, orbit] if cmd.tool == "orbit" else [look]), link

    def remember_tracks(self, link, orbit):
        motion = self.ink.board.motion
        self.tracks["watch"] = motion.watch, link
        if orbit:
            self.tracks["move"] = motion.move, link

    def prepare(self, cmd, destination, default_glove):
        """Plan through the existing edit path. No binding changes before the receipt."""
        request = cmd.value
        name, _, revision = request.ref.partition("@")
        change = replace(cmd, value=Edit(name, int(revision)))
        item = resolve(self.ink, change)
        now = self.ink.clock()
        items = self.items()
        pose = self.project(now, items=items)
        current = pose.get(name)
        shift = None
        binding = None
        if name in self.ink.window.pins:
            if cmd.tool != "detach" or current is None:
                raise ValueError("Detach this window mark before sliding or attaching it elsewhere.")
            result = plan(self.ink, change, item, (), default_glove, exact=current.marks)
            self.check_layout(result, cmd.tool)
            return result, None, None
        if cmd.tool == "attach":
            binding = self.acquire(request, items)
            if binding.source == name or binding.source in descendants(self.parents, name):
                raise ValueError("An attachment cannot form a loop.")
            point = self.point(binding, pose, now)
            if request.offset is None:
                if current is None or point is None:
                    raise ValueError("Keep needs both positions. Wait for a fresh frame.")
                offset = tuple(round(q - p) for q, p in zip(center(current), point))
            else:
                x, y, u, v = self.ink.region
                offset = tuple(round(n * span / 1000) for n, span in zip(request.offset, (u-x, v-y)))
            binding = replace(binding, offset=offset)
            if self.parents.get(name) == binding:
                raise ValueError("Already attached with that placement. Nothing changed.")
        elif cmd.tool == "detach":
            if item.state != "lost":
                if name not in self.parents:
                    raise ValueError("Choose a linked drawing to detach.")
                if current is None:
                    raise ValueError("Wait for a visible target before detaching in place.")
                destination = center(current)
        else:
            if name in self.parents or current is None:
                raise ValueError("Slide the leader or detach this drawing first.")
            if any(m.expires <= now + request.duration / 1000 for m in item.marks):
                raise ValueError("The drawing would expire during this slide.")
            shift = tuple(q - p for q, p in zip(center(current), destination))
        result = plan(self.ink, change, item, destination, default_glove)
        self.check_layout(result, cmd.tool, binding)
        return result, binding, shift

    def check_layout(self, revision, tool, binding=None):
        """Check the whole proposed group, including chains and locked descendants."""
        item = revision.drawing
        name = item.name
        proposal = revision.geometry()
        moving = proposal.marks != item.marks
        if name in self.ink.window.pins and moving and tool != "detach":
            raise ValueError("Detach this window mark before changing its geometry.")
        if tool not in ("attach", "detach", "slide") and not moving:
            return
        if name in self.parents and tool not in ("attach", "detach"):
            if center(item) != center(proposal):
                raise ValueError("Move the leader or detach this drawing first.")
        parents = dict(self.parents)
        if binding:
            parents[name] = binding
        elif tool == "detach":
            parents.pop(name, None)
        affected = descendants(parents, name)
        items = self.items()
        for child in affected:
            self.ink.board.layers.check_edit(items[child].layer)
        items[name] = proposal
        now = self.ink.clock()
        # A new model can still be warming. Its followers stay invisible until
        # the same model produces a usable frame. Never invent an initial point.
        parent = parents.get(name)
        while parent and parent.key:
            parent = parents.get(parent.source)
        if parent and parent.source not in self.observed(now):
            return
        pose = self.project(now, items=items, parents=parents, slides={}, recovering=name)
        if any(k not in pose for k in affected | {name} if k not in self.ink.board.layers.suppressed):
            raise ValueError("The linked group would leave the current area. Move it inward or detach.")

    def commit(self, cmd, revision, binding, shift):
        name = revision.drawing.name
        if binding:
            items = self.items()
            if (not binding.valid(items, self.targets())
                    or binding.key and (items[binding.source].ref != cmd.value.source
                                        or not self.ink.board.layers.visible(binding.source))):
                raise RuntimeError("The attachment target changed during delivery.")
            self.parents[name] = binding
        if cmd.tool == "detach":
            self.parents.pop(name, None)
            self.ink.window.forget(name)
        if cmd.tool in ("attach", "detach", "slide", "move") or cmd.coords:
            self.ink.board.layers.lost.discard(name)
            self.slides.pop(name, None)
        if shift is not None and not self.ink.board.reduced:
            self.slides[name] = Slide(self.ink.clock(), cmd.value.duration / 1000, shift)

    def status(self):
        """Live centers in region percent. Authored geometry remains in the edit records."""
        now = self.ink.clock()
        items = self.items()
        positions = self.project(now, items=items)
        a, b, c, d = self.ink.region
        centers = {}
        for name, item in sorted(positions.items()):
            x, y = center(item)
            centers[name] = [round((x-a)*100/(c-a), 1), round((y-b)*100/(d-b), 1)]

        def current(binding):
            return items[binding.source].ref if binding.key else binding.source

        motion = self.ink.board.motion
        watch = motion.watch
        gaze = None
        group = {}
        if "watch" in self.tracks:
            target = self.tracks["watch"][1]
            if isinstance(target, WatchSet):
                refs = sorted(current(m) for m in target.members)
                group["gaze_set"] = refs
                gaze = "set of " + str(len(refs))
            else:
                gaze = current(target)
        elif watch and watch.target.name:
            gaze = next((it.ref for it in items.values()
                         if any(m.key == watch.target.key for m in it.marks)), None)
        samples = {name: self.point(link, positions, now) is not None
                   for name, (track, link) in self.tracks.items() if track is getattr(motion, name)}
        return dict(
            parts=list(self.targets()), gaze=gaze, **group,
            orbit=current(self.tracks["move"][1]) if "move" in self.tracks else None,
            resolved=samples,
            slides=sorted(self.slides), centers=centers,
            attachments={name: dict(target=current(link), anchor=link.anchor,
                                    shown=name in positions,
                                    offset=[round(link.offset[0]*100/(c-a), 1),
                                            round(link.offset[1]*100/(d-b), 1)])
                         for name, link in self.parents.items()},
            lost=sorted(self.ink.board.layers.lost),
        )
