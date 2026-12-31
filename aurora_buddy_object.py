"""A named Windows accessibility role under a local drag. No text, pixels or actions."""

from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

from aurora_buddy_object_reader import ObjectReader
from aurora_buddy_targets import Element, Rect, TargetLost
from aurora_buddy_window import ObjectSample
from aurora_buddy_window_win32 import PickedClient


# Only leaf-like teaching targets. Never settle for a pane, document or window.
ROLES = {
    50000: "button", 50002: "check-box", 50005: "link", 50006: "image",
    50007: "list-item", 50011: "menu-item", 50013: "radio-button",
    50015: "slider", 50019: "tab", 50020: "text", 50024: "tree-item",
    50029: "data-item", 50031: "split-button", 50035: "header-item",
}


def _box(value):
    if type(value) is not list or len(value) != 4:
        raise TargetLost("Missing object geometry.")
    return Rect(*value)


def _relative(bounds, origin):
    return Rect(bounds.left - origin.left, bounds.top - origin.top,
                bounds.right - origin.left, bounds.bottom - origin.top)


def _integer(n):
    if type(n) is not int or not -(2**31) <= n < 2**31:
        raise TargetLost("Invalid accessibility identity.")
    return n


class PickedObject:
    """A UI-thread owner. A failed pick never becomes a client or coordinate pick."""

    def __init__(self, layer, x, y, *, clock, expected=None):
        self.clock = clock
        self.point = x, y
        self.reader = self.sample = self.identity = None
        self.instance = uuid4().hex
        self.serial = 0
        self.closed = False
        self.host = PickedClient(layer, x, y)
        try:
            self.host.watch_object(x, y)
            if expected is not None and (self.host.top, self.host.leaf) != expected:
                raise TargetLost("The practice button changed before selection.")
            self.original = self._client()
            self.frame = self.host.frame()
            self.leaf = self.host.frame(leaf=True)
            self.reader = ObjectReader(self.host, self.point, clock=clock)
        except BaseException:
            self.close()
            raise

    def _client(self):
        if self.closed:
            raise TargetLost("Object pick ended.")
        client = self.host.read()
        if not client.foreground or client.obscured:
            raise TargetLost("Keep Cinder or the selected window in front.")
        return client

    def _opening(self, client):
        if (self.original != client or self.host.frame() != self.frame
                or self.host.frame(leaf=True) != self.leaf or not self.host.exposed(*self.point)):
            raise TargetLost("The window moved during selection. Pick again.")

    def _store(self, client, role, bounds, stamp):
        box = _relative(bounds, client.bounds)
        element = Element("picked", role, self.instance, box)
        self.sample = ObjectSample(element, self.sample.sequence + 1 if self.sample else 1, stamp)

    def _receive(self, client, stamp, data):
        if (type(data) is not dict or _integer(data.get("seq")) != self.serial + 1
                or not 0 <= self.clock() - stamp < .45):
            raise TargetLost("Stale object read.")
        self.serial += 1
        if set(data) == {"seq", "moving"} and data["moving"] is True and self.sample:
            return  # Do not renew the last sample or move its object.
        if set(data) != {"seq", "pid", "root", "frame", "handle", "role", "runtime", "bounds"}:
            raise TargetLost("Invalid object read.")
        if (_integer(data["pid"]) != self.host.pid
                or _integer(data["root"]) & 0xffffffff != self.host.top):
            raise TargetLost("Window owner changed.")
        role = ROLES.get(_integer(data["role"]))
        handle = _integer(data["handle"]) & 0xffffffff
        runtime = data["runtime"]
        if (not role or handle and (handle != self.host.leaf or handle == self.host.top)
                or type(runtime) is not list or not 1 <= len(runtime) <= 32):
            raise TargetLost("Choose a distinct accessible item, such as a button or link.")
        identity = role, handle, tuple(_integer(n) for n in runtime)
        if self.identity is not None and self.identity != identity:
            raise TargetLost("The selected object changed.")
        frame, bounds = _box(data["frame"]), _box(data["bounds"])
        current = self.host.frame()
        if not self.sample:
            if frame != current:
                raise TargetLost("Windows and accessibility disagree on the window.")
            bounds.fraction(*self.point)
        # A pure translation while a reply was in flight is safe. A resize
        # needs the next measurement and never extends the observation lease.
        if _relative(frame, frame) != _relative(current, current):
            return
        x, y = current.left - frame.left, current.top - frame.top
        bounds = Rect(bounds.left + x, bounds.top + y, bounds.right + x, bounds.bottom + y)
        if handle and bounds != self.host.frame(leaf=True):
            if self.sample:
                return  # Native control moved during the read. Keep the old timestamp.
            raise TargetLost("Control bounds disagree.")
        self.identity = identity
        self._store(client, role, bounds, stamp)

    def advance(self):
        """At most one outstanding read. Never wait on a provider in the painter."""
        client = self._client()
        if self.sample is None:
            self._opening(client)
        elif not 0 <= self.clock() - self.sample.sampled_at < .45:
            raise TargetLost("The last object measurement expired.")
        reply = self.reader.poll()
        if reply:
            self._receive(client, *reply)
        if self.sample and self.identity[1]:
            # A verified native handle supplies motion between UIA polls. It
            # cannot renew accessibility freshness or change the instance.
            bounds = self.host.frame(leaf=True)
            if _relative(bounds, client.bounds) != self.sample.element.bounds:
                self._store(client, self.identity[0], bounds, self.sample.sampled_at)
        if (self.reader.ready and self.reader.pending is None
                and (not self.sample or self.clock() - self.sample.sampled_at >= .065)):
            self.reader.request()
        return self.sample is not None

    def read(self):
        """Presentation fence. Never poll, acquire or invoke an accessibility element here."""
        client = self._client()
        if self.sample is None or not 0 <= self.clock() - self.sample.sampled_at < .45:
            raise TargetLost("No current object.")
        box = self.sample.element.bounds
        a, b, c, d = box.xyxy
        x, y = client.bounds.left, client.bounds.top
        client.bounds.fraction(x + a, y + b)
        client.bounds.fraction(x + c, y + d)
        self.bounds = Rect(x + a, y + b, x + c, y + d)
        if self.identity[1] and self.host.frame(leaf=True) != self.bounds:
            raise TargetLost("The object moved before presentation.")
        for u, v in ((.5, .5), (.1, .1), (.1, .9), (.9, .1), (.9, .9)):
            if not self.host.exposed(*self.bounds.at(u, v)):
                raise TargetLost("The object is covered.")
        return replace(client, scope="object", target=self.sample)

    def exposed(self, x, y):
        a, b, c, d = self.bounds.xyxy
        return self.host.exposed(min(c-1, max(a, x)), min(d-1, max(b, y)))

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.host.close()
        finally:
            if self.reader:
                self.reader.close()
