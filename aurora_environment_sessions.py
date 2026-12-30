"""Private virtual input state for one disposable, synthetic practice scene.

This is an in-process host API. It accepts no manifest, native input or arbitrary
command. Session handles are opaque capabilities, not serialized identities.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import wraps
import math
from threading import RLock
import time
from types import MappingProxyType
import uuid

from aurora_environment_events import EventStream, Subscription, INTERESTS, TARGETS


@dataclass(frozen=True)
class PracticeProfile:
    role: str
    display: str
    accent: str
    visible: frozenset
    writable: frozenset
    preferred: Subscription
    reduced_motion: bool = False


# Stable identity and appearance are deliberately separate from host policy.
PROFILES = MappingProxyType({
    "human": PracticeProfile("human", "You", "#75dcff", TARGETS, TARGETS, Subscription(hz=60)),
    "coach": PracticeProfile("coach", "Flight coach", "#ffbc68", TARGETS-{"avatar"},
                             frozenset(("zone", "title", "banner")), Subscription(hz=30)),
    "animator": PracticeProfile("animator", "Animator", "#b9a0ff", TARGETS-{"diver"},
                                frozenset(("avatar", "title", "banner")), Subscription(hz=24)),
})
HOST_SOURCES = MappingProxyType({
    "human": frozenset(("scene", "control", "flight", "cues")),
    "coach": frozenset(("scene", "control", "flight")),
    "animator": frozenset(("scene", "control", "cues")),
})


def serialized(method):
    """Serialize complete host operations, including capability and version checks."""
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return locked


@dataclass(frozen=True, eq=False)
class ViewHandle:
    epoch: str
    origin: str
    role: str


@dataclass(frozen=True)
class Frame:
    surface: str
    origin: str
    revision: int
    transform: int
    generation: int
    sample: int = 0


@dataclass(frozen=True)
class PrivateInput:
    selected: str | None = None
    hover: str | None = None
    tool: str = "select"
    camera: tuple = (.5, .5, 1.)
    transform: int = 0
    focus: str | None = None
    text: str = ""
    selection: tuple = (0, 0)
    composition: str = ""
    modifiers: frozenset = frozenset()
    clipboard: str = ""
    menu: str | None = None
    modal: str | None = None


@dataclass
class _View:
    profile: PracticeProfile
    inputs: PrivateInput = PrivateInput()
    captures: dict = field(default_factory=dict)
    generation: int = 0


def _text(value, limit=512):
    if type(value) is not str or len(value) > limit or any(not ch.isprintable() for ch in value):
        raise ValueError("Use bounded single-line practice text.")
    return value


def point(value):
    if type(value) is not tuple or len(value) != 2 or any(type(n) not in (float, int) or not 0 <= n <= 1 for n in value):
        raise ValueError("Expected normalized scene coordinates.")
    return tuple(map(float, value))


class SceneSessions:
    """One host and up to seven independent virtual views in a single fresh epoch."""
    def __init__(self, *, clock=time.perf_counter, depth=16, retained=4096):
        self._lock = RLock()
        self.epoch = uuid.uuid4().hex
        self._clock = clock
        self._last_time = -math.inf
        self._closed = False
        self._takeover = False
        self._views = {}
        self._events = EventStream(self.epoch, depth=depth, retained=retained)
        self.revision = 0
        self.human = self._open("human", None)

    def _now(self):
        now = self._clock()
        if type(now) not in (float, int) or not math.isfinite(now) or now < self._last_time:
            raise ValueError("Practice clock went backwards or is invalid.")
        self._last_time = now
        return now

    def _open(self, role, watch):
        if role not in PROFILES or len(self._views) >= 8:
            raise ValueError("Unknown profile or full practice scene.")
        profile = PROFILES[role]
        handle = ViewHandle(self.epoch, uuid.uuid4().hex, role)
        grant = Subscription(frozenset(i for i in INTERESTS if i[0] in HOST_SOURCES[role]),
                             profile.visible, hz=profile.preferred.hz)
        self._events.attach(handle.origin, grant, profile.preferred if watch is None else watch)
        self._views[handle] = _View(profile)
        return handle

    def _view(self, who, *, active=False):
        if self._closed or type(who) is not ViewHandle or who not in self._views:
            raise ValueError("This practice view has retired.")
        listener = self._events.listeners[who.origin]
        if active and (listener.muted or listener.gap):
            raise ValueError("Resume and synchronize this view before acting.")
        return self._views[who]

    def _owner(self, who):
        self._view(who)
        if who is not self.human:
            raise ValueError("The practice operator owns this control.")

    def _target(self, who, target):
        if type(target) is not str or target not in self._view(who).profile.visible:
            raise ValueError("Target unavailable in this view.")

    def _fence(self, who):
        view = self._view(who)
        view.generation += 1
        view.captures.clear()
        view.inputs = replace(view.inputs, modifiers=frozenset(), composition="", hover=None,
                              focus=None, menu=None, modal=None)

    def _publish(self, *args, **kwargs):
        event = self._events.publish(*args, **kwargs)
        for who in self._views:
            listener = self._events.listeners[who.origin]
            if listener.gap and (self._views[who].captures or self._views[who].inputs.modifiers):
                self._fence(who)
        return event

    @serialized
    def join(self, operator, role, *, watch=None):
        self._owner(operator)
        if self._takeover or role not in ("coach", "animator"):
            raise ValueError("Select an available virtual participant.")
        return self._open(role, watch)

    @serialized
    def describe(self, who):
        view = self._view(who)
        return dict(profile=who.role, display=view.profile.display, epoch=self.epoch,
                    origin=who.origin, revision=self.revision, capture_count=len(view.captures),
                    operator_only=self._takeover, out_of_order=self._events.out_of_order,
                    **self._events.listeners[who.origin].describe())

    @serialized
    def frame(self, who):
        view = self._view(who)
        return Frame(self.epoch, who.origin, self.revision, view.inputs.transform, view.generation)

    @serialized
    def state(self, who):
        return self._view(who).inputs

    @serialized
    def listen(self, who, watch):
        self._view(who)
        if type(watch) is not Subscription:
            raise ValueError("Use a scoped subscription.")
        listener = self._events.listeners[who.origin]
        prior = listener.generation
        self._events.configure(who.origin, watch=watch)
        if prior != listener.generation:
            self._fence(who)

    @serialized
    def mute(self, operator, who, value=True):
        self._owner(operator)
        self._view(who)
        if type(value) is not bool or who is self.human:
            raise ValueError("Select a virtual participant and a mute state.")
        listener = self._events.listeners[who.origin]
        if listener.muted != value:
            self._events.configure(who.origin, muted=value)
            self._fence(who)

    @serialized
    def drain(self, who):
        self._view(who)
        return self._events.drain(who.origin, self._now())

    def _snapshot(self, who):
        return dict(frame=self.frame(who), inputs=self.state(who))

    @serialized
    def synchronize(self, who):
        """Page through authorized facts. A gap blocks edits until the final page."""
        self._view(who)
        self._fence(who)
        page = self._events.recover(who.origin, self._now())
        return dict(snapshot=self._snapshot(who), events=page,
                    more=self._events.listeners[who.origin].gap)

    @serialized
    def select(self, who, target, *, hover=False):
        view = self._view(who, active=True)
        if target is not None:
            self._target(who, target)
        view.inputs = replace(view.inputs, hover=target) if hover else replace(view.inputs, selected=target)

    @serialized
    def controls(self, who, *, tool="select", menu=None, modal=None):
        view = self._view(who, active=True)
        if tool not in ("select", "drag", "text", "mark") or menu not in (None, "tools", "zoom") or modal not in (None, "paint", "label"):
            raise ValueError("Unknown practice tool.")
        view.inputs = replace(view.inputs, tool=tool, menu=menu, modal=modal)

    @serialized
    def camera(self, who, center, zoom):
        view = self._view(who, active=True)
        if type(zoom) not in (int, float) or not .5 <= zoom <= 4:
            raise ValueError("Choose a zoom between 0.5 and 4.")
        camera = (*point(center), float(zoom))
        if camera != view.inputs.camera:
            view.inputs = replace(view.inputs, camera=camera, transform=view.inputs.transform+1)
            view.captures.clear()
        return self.frame(who)

    @serialized
    def focus(self, who, field, text=""):
        view = self._view(who, active=True)
        self._target(who, field)
        if field not in ("title", "banner"):
            raise ValueError("Choose an editable practice text field.")
        _text(text)
        view.inputs = replace(view.inputs, focus=field, text=text, selection=(len(text), len(text)), composition="")

    @serialized
    def hold(self, who, modifiers):
        view = self._view(who, active=True)
        if type(modifiers) is not frozenset or not modifiers <= {"shift", "alt", "ctrl"}:
            raise ValueError("Choose virtual modifiers only.")
        view.inputs = replace(view.inputs, modifiers=modifiers)

    @serialized
    def text_range(self, who, start, end):
        view = self._view(who, active=True)
        if (not view.inputs.focus or type(start) is not int or type(end) is not int
                or not 0 <= start <= end <= len(view.inputs.text)):
            raise ValueError("Choose a valid private selection.")
        view.inputs = replace(view.inputs, selection=(start, end))

    @serialized
    def type_text(self, who, value="", *, action="insert"):
        view = self._view(who, active=True)
        inputs = view.inputs
        if not inputs.focus or action not in ("insert", "copy", "paste", "compose", "commit"):
            raise ValueError("Choose a text operation in a focused field.")
        a, b = inputs.selection
        if action == "copy":
            view.inputs = replace(inputs, clipboard=inputs.text[a:b])
        elif action == "compose":
            view.inputs = replace(inputs, composition=_text(value))
        else:
            if action == "paste":
                value = inputs.clipboard
            elif action == "commit":
                value = inputs.composition
            elif "shift" in inputs.modifiers:
                value = _text(value).upper()
            text = _text(inputs.text[:a] + _text(value) + inputs.text[b:])
            caret = a+len(value)
            view.inputs = replace(inputs, text=text, selection=(caret, caret), composition="")

    def _retire(self, who):
        self._fence(who)
        del self._views[who]
        del self._events.listeners[who.origin]

    def _control(self, kind, origin="host"):
        # Safety actions must always win, even when the disposable journal is full.
        if len(self._events.journal) < self._events.retained:
            self._publish(self._now(), "control", kind, "scene", self.revision, origin=origin,
                          actor="human" if origin != "host" else "host")

    @serialized
    def revoke(self, operator, who):
        self._owner(operator)
        self._view(who)
        if who is self.human:
            raise ValueError("Use close to retire the practice scene.")
        self._retire(who)
        self._control("disconnected", self.human.origin)

    @serialized
    def takeover(self, operator):
        self._owner(operator)
        if self._takeover:
            return
        self._takeover = True
        for who in tuple(self._views):
            if who is not self.human:
                self._retire(who)
        self._fence(self.human)
        self._control("takeover")

    @serialized
    def resume(self, operator):
        self._owner(operator)
        if self._takeover:
            self._control("resume")
            self._takeover = False

    @serialized
    def close(self, operator):
        if self._closed and operator is self.human:
            return
        self._owner(operator)
        for who in tuple(self._views):
            self._retire(who)
        self._closed = True
