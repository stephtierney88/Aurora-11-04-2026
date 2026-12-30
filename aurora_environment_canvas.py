"""Version-checked edits on a closed, in-memory practice canvas.

All commits, including inverses and pointer drops, pass through one owner.
No file, external project, provider or desktop control can be addressed.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import re

from aurora_environment_sessions import SceneSessions, Frame, point, serialized, _text

PALETTE = {"Sky": "#75dcff", "Amber": "#ffbc68", "Lilac": "#b9a0ff",
           "Mint": "#5ce3b6", "Rose": "#ff8499", "Ice": "#e6f4ff"}
REQUEST = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True)
class Shape:
    parent: str | None
    position: tuple
    paint: str
    label: str = ""


@dataclass(frozen=True, eq=False)
class Binding:
    """An issued picker remembers the target, property and dependency revisions."""
    origin: str
    generation: int
    target: str
    prop: str
    observed: tuple
    inverse_of: int | None = None


@dataclass(frozen=True)
class EditReceipt:
    number: int
    actor: str
    origin: str
    target: str
    prop: str
    status: str
    revision: int
    before: object
    after: object
    inverse_of: int | None
    event_id: str
    duplicate: bool = False


@dataclass(frozen=True, eq=False)
class Drag:
    pointer: int
    target: str
    frame: Frame
    expires: float


@dataclass
class _Capture:
    handle: Drag
    binding: Binding
    preview: tuple


class PracticeCanvas(SceneSessions):
    """Private view state, shared nodes, bounded receipts and no automatic retry."""

    def __init__(self, *, receipts=1024, **kwargs):
        super().__init__(**kwargs)
        if type(receipts) is not int or not 1 <= receipts <= 2048:
            raise ValueError("Invalid practice receipt capacity.")
        self._limit = receipts
        self._picks = {}
        self._requests = {}
        self._receipts = {}
        self._versions = {}
        self._nodes = {
            "scene": Shape(None, (.5, .5), "Ice"),
            "banner": Shape("scene", (.19, .155), "Sky", "FLIGHT 01"),
            "title": Shape("banner", (.19, .255), "Ice", "Find the flag"),
            "zone": Shape("scene", (.69, .82), "Mint"),
            "diver": Shape("scene", (.40, .28), "Amber"),
            "avatar": Shape("scene", (.19, .63), "Lilac"),
        }

    def _target(self, who, target):
        super()._target(who, target)
        if target not in self._nodes:
            raise ValueError("The practice target was deleted. Refresh the scene.")

    def _snapshot(self, who):
        visible = self._view(who).profile.visible
        return dict(super()._snapshot(who), objects={k:v for k,v in self._nodes.items() if k in visible})

    @serialized
    def observe(self, who):
        return self._snapshot(who)

    def _dependencies(self, target, prop):
        if target not in self._nodes:
            return ()
        keys = [(target, prop)]
        if prop == "delete":
            # Deleting the group must also match any edits below it.
            keys.extend((name, "*") for name, item in self._nodes.items()
                        if name == target or item.parent == target)
        parent = self._nodes[target].parent
        while parent:
            keys.append((parent, "delete"))
            if prop == "position":
                keys.append((parent, "position"))
            parent = self._nodes[parent].parent
        return tuple((key, self._versions.get(key, 0)) for key in keys)

    def _permit(self, who, target, prop):
        self._target(who, target)
        if target not in self._view(who).profile.writable or target in ("scene", "diver"):
            raise ValueError("This profile cannot edit the requested object.")
        if prop in ("position", "paint"):
            return
        if prop == "label" and target in ("title", "banner"):
            return
        if prop == "delete" and who is self.human and target == "banner":
            return
        raise ValueError("This property is unavailable.")

    def _issue(self, who, target, prop, *, inverse=None, observed=None):
        self._permit(who, target, prop)
        binding = Binding(who.origin, self._view(who).generation, target, prop,
                          observed or self._dependencies(target, prop), inverse)
        self._picks.setdefault(who, deque(maxlen=32)).append(binding)
        return binding

    @serialized
    def bind(self, who, prop, *, target=None):
        view = self._view(who, active=True)
        return self._issue(who, view.inputs.selected if target is None else target, prop)

    @staticmethod
    def _value(prop, value):
        if prop == "position":
            return point(value)
        if prop == "label" and _text(value, 48).strip():
            return value
        if prop == "paint" and type(value) is str and value in PALETTE:
            return value
        if prop == "delete" and value is None:
            return None
        raise ValueError("Invalid practice property value.")

    def _normalize(self, binding, value):
        return self._value(binding.prop, value)

    @serialized
    def review_value(self, who, binding, value):
        """Validate the exact proposed value without making an edit."""
        view = self._view(who,active=True)
        if (type(binding) is not Binding or binding not in self._picks.get(who, ())
                or binding.origin != who.origin or binding.generation != view.generation):
            raise ValueError("Refresh this practice preview.")
        return self._normalize(binding, value)

    def _known(self, who, key, fingerprint):
        if type(key) is not str or not REQUEST.fullmatch(key):
            raise ValueError("Choose a short operation ID.")
        old = self._requests.get((who.origin, key))
        if old:
            if fingerprint != old[0]:
                raise ValueError("That operation ID has already been used for another intent.")
            return replace(old[1], duplicate=True)
        if len(self._requests) >= self._limit:
            raise ValueError("Practice receipts full. Start a fresh scene.")
        return None

    def _remove_group(self, target):
        deleted = {target} | {name for name, node in self._nodes.items() if node.parent == target}
        for name in deleted:
            del self._nodes[name]
        for view in self._views.values():
            inputs = view.inputs
            if inputs.selected in deleted:
                inputs = replace(inputs, selected=None, modal=None)
            if inputs.hover in deleted:
                inputs = replace(inputs, hover=None)
            if inputs.focus in deleted:
                inputs = replace(inputs, focus=None, composition="", modifiers=frozenset())
            view.inputs = inputs

    def _apply(self, who, key, binding, value, fingerprint, now, *, drop=None):
        view = self._view(who, active=True)
        if (binding not in self._picks.get(who, ()) or binding.origin != who.origin
                or binding.generation != view.generation):
            raise ValueError("Refresh this practice preview.")
        target, prop = binding.target, binding.prop
        live = self._dependencies(target, prop)
        status = "edited"
        if not live or live != binding.observed:
            status = "conflict"
        else:
            self._permit(who, target, prop)
        if binding.inverse_of is not None:
            if value != self._receipts[binding.inverse_of][0].before:
                raise ValueError("Undo must restore the exact previous value.")
        if prop == "position" and any(c.handle.target == target and c.handle is not drop
                                     for v in self._views.values() for c in v.captures.values()):
            raise ValueError("Another pointer holds this target.")
        # A changed document revision retires every coordinate observation.
        captures = [(w, c.handle) for w,v in self._views.items() for c in v.captures.values()
                    if status != "conflict" or c.handle is drop]
        self._events.reserve(1 + len(captures))
        before = after = None
        if status != "conflict":
            self.revision += 1
            if prop == "delete":
                status = "deleted"
                self._remove_group(target)
            else:
                before = getattr(self._nodes[target], prop)
                after = value
                self._nodes[target] = replace(self._nodes[target], **{prop:value})
            self._versions[target, prop] = self._versions[target, "*"] = self.revision
        number = len(self._receipts)+1
        event = self._publish(now, "scene", status, target, self.revision, actor=who.role,
                              origin=who.origin, reference=number)
        receipt = EditReceipt(number, who.role, who.origin, target, prop, status, self.revision,
                              before, after, binding.inverse_of, event.event_id)
        self._requests[who.origin, key] = (fingerprint, receipt)
        self._receipts[number] = (receipt, self._dependencies(target, prop))
        for owner, handle in captures:
            self._view(owner).captures.pop(handle.pointer, None)
            self._publish(now, "scene", "released" if handle is drop else "cancelled",
                          handle.target, self.revision, actor=owner.role, origin=owner.origin,
                          reference=number)
        return receipt

    @serialized
    def apply(self, who, key, binding, value):
        """One operation ID binds to one exact preview and normalized value."""
        self._view(who)
        if type(binding) is not Binding or binding.origin != who.origin:
            raise ValueError("The picker belongs to a different view.")
        value = self._normalize(binding, value)
        fingerprint = (binding, value)
        existing = self._known(who, key, fingerprint)
        if existing:
            return existing
        now = self._now()
        self._expire(now)
        return self._apply(who, key, binding, value, fingerprint, now)

    @serialized
    def receipt(self, who, number):
        self._view(who)
        if type(number) is not int or number not in self._receipts:
            raise ValueError("Unknown practice receipt.")
        receipt = self._receipts[number][0]
        if who is not self.human and who.origin != receipt.origin:
            raise ValueError("This receipt belongs to another view.")
        return receipt

    @serialized
    def inverse(self, who, number):
        """Return a reviewed inverse binding and value. Applying is separate."""
        self._view(who, active=True)
        receipt = self.receipt(who, number)
        if receipt.origin != who.origin or receipt.status != "edited":
            raise ValueError("Choose your own reversible edit.")
        versions = self._receipts[number][1]
        return self._issue(who, receipt.target, receipt.prop, inverse=number, observed=versions), receipt.before

    def _expire(self, now):
        for who, view in self._views.items():
            for pointer, capture in tuple(view.captures.items()):
                if now >= capture.handle.expires:
                    self._cancel(who, pointer, now)

    def _cancel(self, who, pointer, now):
        capture = self._view(who).captures.pop(pointer, None)
        if capture and len(self._events.journal) < self._events.retained:
            self._publish(now, "scene", "cancelled", capture.handle.target, self.revision,
                          actor=who.role, origin=who.origin)

    @serialized
    def capture(self, who, pointer, target, frame):
        """A primary-button drag leases a property for at most five seconds."""
        self._view(who, active=True)
        now = self._now()
        self._expire(now)
        view = self._view(who, active=True)
        if type(pointer) is not int or not 0 <= pointer < 4 or pointer in view.captures:
            raise ValueError("Choose a free virtual pointer from 0 to 3.")
        if type(frame) is not Frame or frame != self.frame(who):
            raise ValueError("Refresh the view before dragging.")
        self._permit(who, target, "position")
        if any(c.handle.target == target for v in self._views.values() for c in v.captures.values()):
            raise ValueError("Another pointer holds this target.")
        self._events.reserve(2 + sum(len(v.captures) for v in self._views.values()))
        drag = Drag(pointer, target, frame, now+5)
        view.captures[pointer] = _Capture(drag, self._issue(who, target, "position"), self._nodes[target].position)
        return drag

    def _captured(self, who, drag, now):
        self._expire(now)
        view = self._view(who, active=True)
        capture = view.captures.get(drag.pointer) if type(drag) is Drag else None
        if not capture or capture.handle is not drag or drag.frame != self.frame(who):
            raise ValueError("This drag expired or lost its target. Refresh the view.")
        return capture

    @serialized
    def move(self, who, drag, position):
        capture = self._captured(who, drag, self._now())
        capture.preview = point(position)
        return capture.preview

    @serialized
    def previews(self, who):
        self._view(who)
        self._expire(self._now())
        return {c.handle.target:c.preview for c in self._view(who).captures.values()}

    @serialized
    def cancel(self, who, drag):
        now = self._now()
        self._captured(who, drag, now)
        self._cancel(who, drag.pointer, now)

    @serialized
    def drop(self, who, key, drag):
        self._view(who)
        if type(drag) is not Drag:
            raise ValueError("A captured drag is required.")
        fingerprint = (drag,)
        existing = self._known(who, key, fingerprint)
        if existing:
            return existing
        now = self._now()
        capture = self._captured(who, drag, now)
        value = self._normalize(capture.binding, capture.preview)
        return self._apply(who, key, capture.binding, value, fingerprint, now, drop=drag)

    @serialized
    def camera(self, who, center, zoom):
        view = self._view(who, active=True)
        targets = tuple(c.handle.target for c in view.captures.values())
        old = view.inputs.transform
        now = self._now()
        result = super().camera(who, center, zoom)
        if old != view.inputs.transform:
            for target in targets:
                if len(self._events.journal) < self._events.retained:
                    self._publish(now, "scene", "cancelled", target, self.revision,
                                  actor=who.role, origin=who.origin)
        return result

    def _fence(self, who):
        self._picks.pop(who, None)
        super()._fence(who)

    @serialized
    def close(self, operator):
        super().close(operator)
        self._nodes.clear()
        self._receipts.clear()
        self._requests.clear()
        self._events.journal.clear()
