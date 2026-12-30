"""Session-local display observations. No input, window discovery, IPC or activation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
import time
import uuid

MAX_VIEWS = 16
MAX_OBJECTS = 128


class TargetLost(ValueError):
    """A previously selected object needs explicit reacquisition."""


def _id(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", value):
        raise ValueError("Use a short, stable target identifier.")


def _revision(value):
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValueError("Invalid source revision.")


def _number(n):
    if type(n) not in (int, float) or not -1e12 <= n <= 1e12:
        raise ValueError("Expected a bounded finite coordinate or time.")


@dataclass(frozen=True)
class Rect:
    left: float
    top: float
    right: float
    bottom: float

    def __post_init__(self):
        for n in self.xyxy:
            _number(n)
        if self.right <= self.left or self.bottom <= self.top:
            raise ValueError("A target needs a positive width and height.")

    @property
    def xyxy(self):
        return self.left, self.top, self.right, self.bottom

    def fraction(self, x, y):
        _number(x)
        _number(y)
        if not self.left <= x <= self.right or not self.top <= y <= self.bottom:
            raise TargetLost("The target is outside the visible area. Show it before tracking.")
        return ((x - self.left) / (self.right - self.left), (y - self.top) / (self.bottom - self.top))

    def at(self, fx, fy):
        return self.left + fx * (self.right - self.left), self.top + fy * (self.bottom - self.top)


@dataclass(frozen=True)
class CoordinateMap:
    """Map a source viewport into its measured destination inside an output surface.

    All three rectangles use edge coordinates. Only the last step rounds to Buddy units.
    A local surface does not imply a display placement, even if their sizes are equal.
    """

    space: str
    surface: str
    source: Rect
    placement: Rect
    output: Rect

    def __post_init__(self):
        _id(self.space)
        if self.surface not in ("practice", "primary") or not all(
            type(r) is Rect for r in (self.source, self.placement, self.output)
        ):
            raise ValueError("Specify a measured practice or primary surface.")

    def project(self, x, y):
        px, py = self.placement.at(*self.source.fraction(x, y))
        self.output.fraction(px, py)
        return px, py

    def point(self, x, y):
        return tuple(round(1000 * n) for n in self.output.fraction(*self.project(x, y)))

    def unproject(self, x, y):
        """Map an output pixel back to native coordinates for inspection only."""
        self.output.fraction(x, y)
        return self.source.at(*self.placement.fraction(x, y))

    def bounds(self, rect):
        a, b, c, d = rect.xyxy
        projected = Rect(*self.project(a, b), *self.project(c, d))
        points = (*self.point(a, b), *self.point(c, d))
        if points[0] >= points[2] or points[1] >= points[3]:
            raise TargetLost("The target is smaller than the available coordinate resolution.")
        return projected, points


@dataclass(frozen=True)
class View:
    source: str
    owner: str
    view: str
    generation: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self):
        for value in (self.source, self.owner, self.view, self.generation):
            _id(value)


@dataclass(frozen=True)
class Identity:
    view: View
    role: str
    object_id: str

    def __post_init__(self):
        if type(self.view) is not View:
            raise ValueError("A target needs its original view.")
        _id(self.role)
        _id(self.object_id)


@dataclass(frozen=True)
class Element:
    """An object ID selects a logical control. Instance identifies its current realization."""

    object_id: str
    role: str
    instance: str
    bounds: Rect
    visible: bool = True
    obscured: bool = False

    def __post_init__(self):
        for value in (self.object_id, self.role, self.instance):
            _id(value)
        if (
            type(self.bounds) is not Rect
            or type(self.visible) is not bool
            or type(self.obscured) is not bool
        ):
            raise ValueError("Invalid target geometry or visibility.")


@dataclass(frozen=True)
class Snapshot:
    """A complete immutable view, sampled on the registry's monotonic clock."""

    view: View
    revision: int
    sampled_at: float
    mapping: CoordinateMap
    elements: tuple[Element, ...]
    foreground: bool
    ambiguous: tuple[Identity, ...] = ()

    def __post_init__(self):
        _revision(self.revision)
        _number(self.sampled_at)
        if (
            type(self.view) is not View
            or type(self.mapping) is not CoordinateMap
            or type(self.foreground) is not bool
        ):
            raise ValueError("Invalid observation metadata.")
        if (
            type(self.elements) is not tuple
            or type(self.ambiguous) is not tuple
            or len(self.elements) + len(self.ambiguous) > MAX_OBJECTS
            or any(type(key) is not Identity or key.view != self.view for key in self.ambiguous)
            or len(set(self.ambiguous)) != len(self.ambiguous)
            or any(type(e) is not Element for e in self.elements)
        ):
            raise ValueError("Use a bounded, immutable set of observations.")


@dataclass(frozen=True)
class Observation:
    identity: Identity
    instance: str
    revision: int
    sampled_at: float
    mapping: CoordinateMap
    native: Rect
    projected: Rect
    normalized: tuple[int, int, int, int]
    since: int

    def evidence(self):
        return dict(
            **asdict(self.identity.view),
            role=self.identity.role,
            object_id=self.identity.object_id,
            instance=self.instance,
            revision=self.revision,
            sampled_at=self.sampled_at,
            space=self.mapping.space,
            surface=self.mapping.surface,
            source_bounds=self.native.xyxy,
            display_bounds=self.projected.xyxy,
            output=self.mapping.output.xyxy,
            source_viewport=self.mapping.source.xyxy,
            placement=self.mapping.placement.xyxy,
            normalized=self.normalized,
            since=self.since,
        )


@dataclass(frozen=True)
class Binding:
    """A read-only subscription to one uninterrupted run of visible samples."""

    registry: TargetRegistry
    acquired: Observation

    def current(self):
        row = self.registry.read(self.acquired.identity)
        if row.since != self.acquired.since:
            raise TargetLost("The target changed or disappeared. Select it again.")
        return row


class TargetRegistry:
    """One UI-thread owner. Only trusted local producers publish, consumers read by identity."""

    def __init__(self, *, clock=time.monotonic, ttl=0.5):
        _number(ttl)
        if not 0 < ttl <= 5:
            raise ValueError("Use a short positive observation lifetime.")
        self.clock, self.ttl = clock, ttl
        self._views = {}
        self._primary_sample = None

    def open(self, source, owner, view):
        token = View(source, owner, view)
        if len(self._views) >= MAX_VIEWS or any(
            (v.source, v.owner, v.view) == (source, owner, view) for v in self._views
        ):
            raise ValueError("View already active or view limit reached.")
        self._views[token] = (None, {}, {})
        return token

    def close(self, view):
        self._views.pop(view, None)

    def _state(self, view):
        if view not in self._views:
            raise TargetLost("The original view is closed. Select the current view.")
        return self._views[view]

    def publish(self, frame):
        """Reject replay before mutation. A duplicate cannot refresh freshness or a binding."""
        if type(frame) is not Snapshot:
            raise ValueError("Expected a full observation snapshot.")
        prior, old, _ = self._state(frame.view)
        if prior is not None:
            if frame.revision == prior.revision:
                if frame == prior:
                    return "duplicate"
                raise ValueError("Conflicting snapshot at the same revision.")
            if frame.revision < prior.revision or frame.sampled_at < prior.sampled_at:
                raise ValueError("Out-of-order observation.")
        now = self.clock()
        _number(now)
        if not 0 <= now - frame.sampled_at < self.ttl:
            raise TargetLost("Observation expired or came from a different clock.")
        on_primary = frame.foreground and frame.mapping.surface == "primary"
        if on_primary and self._primary_sample is not None and frame.sampled_at < self._primary_sample:
            raise TargetLost("A newer foreground observation already arrived.")
        # Missing a full observation can hide a removal followed by a replacement.
        if prior and (
            frame.revision != prior.revision + 1
            or now - prior.sampled_at >= self.ttl
            or frame.mapping.surface != prior.mapping.surface
            or frame.mapping.space != prior.mapping.space
            or frame.mapping.output != prior.mapping.output
        ):
            old = {}
        rows, losses = {}, {}
        if frame.foreground:
            # A source can detect multiple role matches before fetching any bounds.
            ambiguous = "Ambiguous control. Select a unique target."
            losses.update(dict.fromkeys(frame.ambiguous, ambiguous))
            for item in frame.elements:
                key = Identity(frame.view, item.role, item.object_id)
                if key in rows or key in losses:
                    rows.pop(key, None)
                    losses[key] = ambiguous
                    continue
                if not item.visible or item.obscured:
                    losses[key] = "Target hidden or covered. Show the intended control."
                    continue
                try:
                    projected, normalized = frame.mapping.bounds(item.bounds)
                except TargetLost as exc:
                    losses[key] = str(exc)
                    continue
                previous = old.get(key)
                since = (
                    previous.since if previous and previous.instance == item.instance else frame.revision
                )
                rows[key] = Observation(
                    key,
                    item.instance,
                    frame.revision,
                    frame.sampled_at,
                    frame.mapping,
                    item.bounds,
                    projected,
                    normalized,
                    since,
                )
        if on_primary:
            # A different foreground client interrupts continuity, even if it goes
            # away between two reads. Retain the old snapshot as a replay fence.
            self._primary_sample = frame.sampled_at
            for view, (other, active, _) in self._views.items():
                if view != frame.view and active and other.mapping.surface == "primary":
                    self._views[view] = (
                        other,
                        {},
                        {key: "View inactive. Bring the intended window forward." for key in active},
                    )
        self._views[frame.view] = (frame, rows, losses)
        return "accepted"

    def read(self, identity):
        """Never select by similar text, proximity, arrival order or another window."""
        frame, rows, losses = self._state(identity.view)
        if frame is None or not 0 <= self.clock() - frame.sampled_at < self.ttl:
            raise TargetLost("The last position expired. Show the target again.")
        if not frame.foreground:
            raise TargetLost("View inactive. Bring the intended window forward.")
        if identity not in rows:
            raise TargetLost(losses.get(identity, "The original control is missing. Select it again."))
        return rows[identity]

    def acquire(self, identity, revision):
        _revision(revision)
        row = self.read(identity)
        if row.revision != revision:
            raise TargetLost("The selection refers to an older observation.")
        return Binding(self, row)
