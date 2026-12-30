"""One explicitly chosen Windows client, control or object. Projection never edits a receipt."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re

from aurora_buddy_ink_cues import Cue
from aurora_buddy_ink_edits import visibility_changed
from aurora_buddy_targets import CoordinateMap, Element, Identity, Rect, Snapshot, TargetLost, TargetRegistry


@dataclass(frozen=True)
class WindowRequest:
    tag: str
    drawing: object


def parse_window(args, body, *, parse, tools):
    """Window identity comes from the operator. Never accept a title, application or HWND."""
    if (len(args) < 2 or not re.fullmatch("[a-f0-9]{12}", args[0])
            or args[1].lower() not in (tools - {"fly", "look", "orbit"}) | {"cue"}):
        raise ValueError("Use window TAG arrow 60 35 with the current 12-character tag.")
    inner = parse("w " + " ".join(args[1:]) + (" | " + body if body else ""))
    if isinstance(inner.value, Cue) and (inner.value.follow or inner.value.watch):
        raise ValueError("A window cue follows its own drawing. Omit on and look_at.")
    return WindowRequest(args[0], inner)


@dataclass(frozen=True)
class ObjectSample:
    """One retained object's bounds in client pixels, dated at the start of the read."""

    element: Element
    sequence: int
    sampled_at: float

    def __post_init__(self):
        if (type(self.element) is not Element or type(self.sequence) is not int
                or self.sequence < 1 or type(self.sampled_at) not in (int, float)):
            raise TargetLost("Invalid object observation.")


@dataclass(frozen=True)
class Client:
    bounds: Rect
    instance: str
    dpi: int
    foreground: bool = True
    obscured: bool = False
    scope: str = "window"
    target: ObjectSample | None = None

    def __post_init__(self):
        if type(self.dpi) is not int or not 48 <= self.dpi <= 960:
            raise ValueError("Cannot verify the target's scale.")
        if self.scope not in ("window", "control", "object"):
            raise ValueError("Unknown window scope.")
        if self.scope == "object":
            if type(self.target) is not ObjectSample:
                raise TargetLost("An object needs a verified observation.")
        elif self.target is not None:
            raise TargetLost("An object cannot change the selected scope.")


@dataclass(frozen=True)
class Pin:
    kind: str
    coords: tuple
    move: object
    face: object
    watch: object
    gaze: tuple


class WindowTrack:
    """A registry lease, refreshed by its owner. Neither status nor retries publish samples."""

    def __init__(self, ink):
        self.ink = ink
        self.registry = TargetRegistry(clock=ink.clock, ttl=.45)
        self.pins = {}
        self.source = self.view = self.binding = None
        self.revision = self.dpi = self.generation = None
        self.viewport = None
        self.last = None
        self.tag = None
        self.client = None
        self.positions = {}

    def select(self, source):
        """Take ownership of one local geometry source. A failed pick never falls back."""
        self.release("released")
        if (not self.ink.board.listening or self.ink.link.closed
                or self.ink.region != (0, 0, 1000, 1000)):
            source.close()
            raise ValueError("Choose Show and Screen coordinates first.")
        self.source = source
        self.generation = self.ink.link.generation
        self.viewport = self.ink.link.viewport
        self.view = self.registry.open("window", "operator", "client")
        self.revision = 0
        self.tag = self.view.generation[:12]
        self.last = None
        if not self.refresh():
            raise TargetLost("Pick one visible client on the primary display.")
        return self.tag

    def _observe(self, client, revision, stamp):
        """Only the trusted source supplies a full client measurement. No title, input or pixels."""
        if self.view is None or self.client and (
            self.client.scope != client.scope or self.client.instance != client.instance
        ):
            raise TargetLost("Choose a new window.")
        dest = client.bounds
        native = Rect(0, 0, dest.right-dest.left, dest.bottom-dest.top)
        output = Rect(0, 0, *self.viewport)
        coords = CoordinateMap("client-px", "primary", native, dest, output)
        if client.target is None:
            item = Element("client", "window", client.instance, native, obscured=client.obscured)
        else:
            target = client.target
            prior = self.client.target if self.client else None
            if prior is not None:
                if target.sequence == prior.sequence:
                    if target != prior:
                        raise TargetLost("Conflicting object sample.")
                    # A client can translate between slow accessibility reads.
                    # Reproject with the original timestamp. Never renew an old sample.
                    if client == self.client and revision == self.revision + 1:
                        self.binding.current()
                        return "duplicate"
                elif target.sequence != prior.sequence + 1:
                    raise TargetLost("Interrupted object observations.")
            if client.obscured:
                raise TargetLost("The selected window is covered.")
            item, stamp = target.element, target.sampled_at
        result = self.registry.publish(Snapshot(self.view, revision, stamp, coords, (item,), client.foreground))
        if result == "duplicate":
            return result
        if self.binding is None:
            self.binding = self.registry.acquire(Identity(self.view, item.role, item.object_id), revision)
        self.binding.current()
        self.revision = revision
        self.dpi = client.dpi
        self.client = client
        return result

    def refresh(self):
        if self.source is None:
            return False
        try:
            if (self.ink.link.generation != self.generation or self.ink.link.viewport != self.viewport
                    or not self.ink.board.listening or self.ink.link.closed):
                raise TargetLost("Display changed.")
            stamp = self.ink.clock()
            if self.client and self.client.target:
                self.source.advance()
            self._observe(self.source.read(), self.revision + 1, stamp)
            self.prune(measure=True)
            return self.binding is not None
        except (OSError, ValueError, RuntimeError):
            self.release("lost")
            return False

    def check(self, tag):
        if not self.binding or tag != self.tag:
            raise TargetLost("Choose the current window tag. No automatic retargeting.")
        if self.ink.region != (0, 0, 1000, 1000):
            raise ValueError("Window-relative cues need Screen coordinates outside a custom region.")
        return self.binding.current()

    def map(self, points, *, visible=True):
        """Convert tenths of one client percent directly to display units with one rounding."""
        row = self.check(self.tag)
        m = row.mapping
        out = []
        for i in range(0, len(points), 2):
            xy = row.native.at(points[i]/1000, points[i+1]/1000)
            if visible and not self.source.exposed(*m.project(*xy)):
                raise TargetLost("The point is covered. Use an exposed area of the window.")
            out.extend(m.point(*xy))
        return tuple(out)

    def local(self, x, y):
        row = self.check(self.tag)
        m = row.mapping
        return tuple(round(v*1000) for v in row.native.fraction(*m.unproject(x, y)))

    def geometry(self, kind, coords):
        from aurora_buddy_live_ink import Instruction, _geometry
        row = self.check(self.tag)
        pos = self.map(coords)
        pts = _geometry(Instruction("w", kind), row.normalized, self.viewport, target=pos)
        if len(coords) > 2:
            # A covered center must not inherit a surviving corner.
            xs, ys = coords[::2], coords[1::2]
            self.map(((min(xs)+max(xs))/2, (min(ys)+max(ys))/2))
        return pts

    def project(self, item):
        self.check(self.tag)
        points = self.positions[item.name]
        if item.kind == "path":
            updates = tuple(points[i:i+4] for i in range(0, len(points)-2, 2))
        else:
            updates = (points,)
        marks = tuple(replace(m, points=p) for m, p in zip(item.marks, updates, strict=True))
        return replace(item, marks=marks)

    def remember(self, drawing, move, face, gaze=()):
        self.pins[drawing.key] = Pin(drawing.tool, drawing.coords, move, face,
                                     self.ink.board.motion.watch if gaze else None, gaze)
        self.prune(measure=True)

    def forget(self, name):
        self.pins.pop(name, None)
        self.positions.pop(name, None)

    def matches(self):
        """Revalidate geometry and coverage at presentation without renewing the lease."""
        if self.source is None:
            return True
        try:
            self.check(self.tag)
            if self.source.read() != self.client:
                return False
            for name, pin in self.pins.items():
                if self.geometry(pin.kind, pin.coords) != self.positions[name]:
                    return False
                if pin.gaze:
                    self.map(pin.gaze)
            return True
        except (ValueError, OSError, RuntimeError):
            return False

    def _lose(self, names):
        ink = self.ink
        for name in names:
            pin = self.pins[name]
            self.forget(name)
            if name not in ink.groups:
                continue
            ink.board.layers.lost.add(name)
            visibility_changed(ink.board, ink.groups[name])
            if ink.buddy.key == "cap_" + name:
                ink.buddy._retire()
            if ink.board.motion.move is pin.move:
                ink.board.motion.move = None
            if ink.board.motion.watch is pin.watch:
                ink.board.motion.watch = None
            if ink.board._suggested_face is pin.face:
                ink.board._suggested_face = None
            if ink.playback.current and ink.playback.current.key == name:
                ink.playback.finish(ink, "target_lost")
        ink.links.prune()

    def prune(self, *, measure=False):
        if self.binding is None:
            return
        try:
            if (not self.ink.board.listening or self.ink.link.generation != self.generation
                    or self.ink.link.viewport != self.viewport):
                raise TargetLost("View changed.")
            self.binding.current()
        except TargetLost:
            self.release("lost")
            return
        for name in self.pins.keys() - self.ink.groups.keys():
            self.forget(name)
        if not measure:
            return
        lost = []
        for name, pin in self.pins.items():
            try:
                self.positions[name] = self.geometry(pin.kind, pin.coords)
                if pin.gaze:
                    self.map(pin.gaze)
            except (OSError, ValueError):
                lost.append(name)
        if lost:
            self._lose(lost)

    def release(self, reason="released"):
        if self.source is None:
            return
        source, self.source = self.source, None
        self.registry.close(self.view)
        self.last = dict(active=False, state=reason)
        self.binding = self.view = self.tag = self.client = None
        try:
            if self.pins:
                self._lose(tuple(self.pins))
        finally:
            source.close()

    def status(self):
        if not self.binding:
            return {"window": dict(self.last)} if self.last else {}
        try:
            row = self.binding.current()
        except TargetLost:
            return {"window": dict(active=False, state="lost")}
        state = dict(active=True, tag=self.tag, revision=row.revision, dpi=self.dpi,
                     scope=self.client.scope, client_px=row.projected.xyxy, display_px=self.viewport,
                     pins={n: [v/10 for v in p.coords] for n, p in self.pins.items()})
        if self.client.target:
            state.update(client_px=self.client.bounds.xyxy, object_px=row.projected.xyxy, role=row.identity.role,
                         object_revision=self.client.target.sequence)
        return {"window": state}
