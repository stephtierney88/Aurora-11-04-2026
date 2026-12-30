"""Scoped event delivery for the in-memory Aurora practice scene.

The host supplies typed facts, never private input, editable text or callbacks.
Only a single scene owner publishes. Delivery cannot run an operation.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from math import isfinite

SOURCES = {
    "scene": frozenset(("edited", "deleted", "released", "cancelled", "conflict")),
    "flight": frozenset(("position", "approach", "touchdown", "abort")),
    "cues": frozenset(("point", "celebrate", "clear", "clip_end")),
    "control": frozenset(("takeover", "resume", "reset", "disconnected")),
}
TARGETS = frozenset(("scene", "zone", "diver", "banner", "title", "avatar"))
ACTORS = frozenset(("human", "coach", "animator", "host"))
INTERESTS = frozenset((s, k) for s, kinds in SOURCES.items() for k in kinds)
MOTION = ("flight", "position")


@dataclass(frozen=True)
class Subscription:
    """Requested filters are intersected with the scene owner's grant."""
    interests: frozenset = INTERESTS
    targets: frozenset = TARGETS
    actors: frozenset = ACTORS
    hz: int = 30
    origins: frozenset = frozenset()

    def __post_init__(self):
        for value, allowed in ((self.interests, INTERESTS), (self.targets, TARGETS), (self.actors, ACTORS)):
            if type(value) is not frozenset or not value <= allowed:
                raise ValueError("Unknown practice event filter.")
        if (type(self.hz) is not int or not 1 <= self.hz <= 60
                or type(self.origins) is not frozenset or len(self.origins) > 8
                or any(type(s) is not str or not 1 <= len(s) <= 64 for s in self.origins)):
            raise ValueError("Invalid origin or delivery rate.")

    def within(self, grant):
        # An empty origin set means any *allowed* actor. Host grants are by actor.
        if grant.origins:
            raise ValueError("The host grant must name roles, not volatile origins.")
        return Subscription(self.interests & grant.interests, self.targets & grant.targets,
                            self.actors & grant.actors, min(self.hz, grant.hz), self.origins)

    def admits(self, event):
        return ((event.source, event.kind) in self.interests and event.target in self.targets
                and event.actor in self.actors and (not self.origins or event.origin in self.origins))


@dataclass(frozen=True)
class SceneEvent:
    epoch: str
    seq: int
    source: str
    kind: str
    target: str
    revision: int
    actor: str
    origin: str
    observed: float
    reference: int | None = None
    position: tuple | None = None

    @property
    def event_id(self):
        return f"{self.epoch}:{self.seq}"


@dataclass
class Listener:
    origin: str
    grant: Subscription
    watch: Subscription
    cursor: int
    muted: bool = False
    gap: bool = False
    generation: int = 0
    pending: deque = field(default_factory=deque)
    motion: dict = field(default_factory=dict)
    peak: int = 0
    dropped: int = 0
    coalesced: int = 0
    gaps: int = 0
    delivered: int = 0
    last_delivery: float | None = None
    latency_ms: float | None = None
    last_motion: float | None = None

    def accepts(self, event):
        return (not self.muted and self.origin != event.origin
                and self.grant.admits(event) and self.watch.admits(event))

    def clear(self):
        self.dropped += len(self.motion)
        self.motion.clear()
        self.pending.clear()
        self.generation += 1

    def describe(self):
        return dict(muted=self.muted, needs_sync=self.gap, queued=len(self.pending)+len(self.motion),
                    peak=self.peak, dropped=self.dropped, coalesced=self.coalesced,
                    gaps=self.gaps, delivered=self.delivered, ordered_cursor=self.cursor,
                    last_delivery=self.last_delivery, latency_ms=self.latency_ms,
                    source="offline practice host", hz=self.watch.hz,
                    interests=sorted(self.watch.interests), actors=sorted(self.watch.actors),
                    origins=sorted(self.watch.origins), targets=sorted(self.watch.targets))


class EventStream:
    """Ordered owner journal plus small lossy per-view motion queues, all local."""

    def __init__(self, epoch, *, depth=16, retained=4096):
        if type(depth) is not int or type(retained) is not int or not 2 <= depth <= 64 or not depth <= retained <= 8192:
            raise ValueError("Invalid practice event bounds.")
        self.epoch = epoch
        self.depth = depth
        self.retained = retained
        self.journal = []
        self.listeners = {}
        self.seq = 0
        self.sample = 0
        self.out_of_order = 0

    def attach(self, origin, grant, watch):
        if origin in self.listeners or type(watch) is not Subscription:
            raise ValueError("Invalid practice listener.")
        self.listeners[origin] = Listener(origin, grant, watch.within(grant), self.seq)

    def configure(self, origin, *, watch=None, muted=None):
        listener = self.listeners[origin]
        if watch is not None and type(watch) is not Subscription or muted is not None and type(muted) is not bool:
            raise ValueError("Invalid listener change.")
        effective = listener.watch if watch is None else watch.within(listener.grant)
        muted = listener.muted if muted is None else muted
        if (effective, muted) == (listener.watch, listener.muted):
            return
        listener.clear()
        listener.watch = effective
        listener.muted = muted
        listener.cursor = self.seq
        listener.gap = not muted  # a fresh snapshot is required before acting
        listener.last_motion = None

    def reserve(self, count=1):
        if len(self.journal) + count > self.retained:
            raise ValueError("Practice event journal full. Start a fresh scene.")

    def publish(self, now, source, kind, target, revision, *, actor="host", origin="host",
                reference=None, position=None, sample=None):
        if (source, kind) not in INTERESTS or target not in TARGETS or actor not in ACTORS:
            raise ValueError("Invalid practice fact.")
        if type(revision) is not int or revision < 0 or reference is not None and (type(reference) is not int or reference < 1):
            raise ValueError("Invalid practice revision or receipt.")
        if (source, kind) == MOTION:
            if (type(sample) is not int or sample < 1 or type(position) is not tuple or len(position) != 2
                    or any(type(x) not in (float, int) or not 0 <= x <= 1 or not isfinite(x) for x in position)):
                raise ValueError("Expected a numbered normalized point.")
            if sample <= self.sample:
                self.out_of_order += 1
                return None
            self.sample = sample
        else:
            if position is not None or sample is not None:
                raise ValueError("Only position events contain coordinates.")
            self.reserve()
        self.seq += 1
        event = SceneEvent(self.epoch, self.seq, source, kind, target, revision, actor, origin, now,
                           reference, position)
        if position is None:
            self.journal.append(event)
        for listener in self.listeners.values():
            if kind in ("abort", "touchdown", "clear", "takeover", "reset"):
                listener.dropped += len(listener.motion)
                listener.motion.clear()
            if not listener.accepts(event):
                continue
            if listener.gap:
                listener.dropped += int(position is not None)
                continue
            if position is not None:
                key = (origin, target)
                if key in listener.motion:
                    listener.coalesced += 1
                elif len(listener.pending) + len(listener.motion) >= self.depth:
                    listener.dropped += 1
                    continue
                listener.motion[key] = event
            else:
                if len(listener.pending) >= self.depth:
                    listener.clear()
                    listener.gap = True
                    listener.gaps += 1
                    continue
                if len(listener.pending) + len(listener.motion) >= self.depth:
                    listener.motion.pop(next(iter(listener.motion)))
                    listener.dropped += 1
                listener.pending.append(event)
            listener.peak = max(listener.peak, len(listener.pending)+len(listener.motion))
        return event

    @staticmethod
    def _deliver(listener, events, now):
        result = tuple(e for e in events if listener.accepts(e))
        if result:
            listener.delivered += len(result)
            listener.last_delivery = now
            listener.latency_ms = max(0., now - result[-1].observed) * 1000
        return result

    def drain(self, origin, now):
        listener = self.listeners[origin]
        if listener.gap:
            raise ValueError("Synchronize this view before reading events.")
        if listener.muted:
            return ()
        events = list(listener.pending)
        listener.pending.clear()
        through = events[-1].seq if events else listener.cursor
        ready = listener.last_motion is None or now - listener.last_motion + 1e-9 >= 1 / listener.watch.hz
        for key, event in tuple(listener.motion.items()):
            if now - event.observed >= .250 or event.seq < listener.cursor:
                listener.dropped += 1
            elif ready:
                events.append(event)
                listener.last_motion = now
            else:
                continue
            del listener.motion[key]
        listener.cursor = through
        return self._deliver(listener, sorted(events, key=lambda event: event.seq), now)

    def recover(self, origin, now):
        """Replay only authorized ordered facts since the last observed receipt."""
        listener = self.listeners[origin]
        if listener.muted:
            raise ValueError("Resume this listener before synchronizing.")
        listener.clear()
        unseen = (e for e in self.journal if e.seq > listener.cursor and listener.accepts(e))
        page = []
        for event in unseen:
            if len(page) == self.depth:
                break
            page.append(event)
        else:
            listener.gap = False
            listener.cursor = self.seq
            return self._deliver(listener, page, now)
        listener.cursor = page[-1].seq
        listener.gap = True
        return self._deliver(listener, page, now)
