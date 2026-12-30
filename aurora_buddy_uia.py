"""Windows accessibility observations for exactly one owned Little Buddy practice canvas."""

from __future__ import annotations

import re

from aurora_buddy_targets import CoordinateMap, Element, Identity, Rect, Snapshot, TargetLost
from aurora_buddy_uia_reader import AccessibilityReader
from aurora_buddy_win32 import BUTTON_IDS, ButtonSurface

_SOURCE = "windows.uia"


def _integer(value):
    if type(value) is not int:
        raise TargetLost("Invalid Windows identity.")
    return value


def _hwnd(value):
    value = _integer(value)
    if not -(2**31) <= value < 2**31 or not value:
        raise TargetLost("Invalid window handle.")
    return value & 0xFFFFFFFF


def _runtime(value):
    if type(value) is not str or not re.fullmatch(r"-?[0-9]{1,11}(?:\.-?[0-9]{1,11}){1,4}", value):
        raise TargetLost("Missing accessibility instance identity.")
    return value


def _bounds(data):
    if type(data) is not list or len(data) != 4:
        raise TargetLost("Missing accessibility bounds.")
    try:
        return Rect(*data)
    except ValueError as exc:
        raise TargetLost("Invalid accessibility bounds.") from exc


def _dimensions(proof):
    w, h = proof.size
    return proof.dpi, w, h, proof.client.right - proof.client.left, proof.client.bottom - proof.client.top


def _client_matches(data, proof):
    return (
        _integer(data["pid"]) == proof.pid
        and _hwnd(data["canvas"]) == proof.canvas
        and _bounds(data["bounds"]) == proof.client
    )


class UiaTargets:
    """Single-flight reads, scoped native change events and bounded rechecks on the UI thread."""

    def __init__(self, surface, registry):
        if type(surface) is not ButtonSurface or surface.listener is not None or surface.closed:
            raise ValueError("This window already has a reader or is closed.")
        self.registry, self.surface = registry, surface
        self.closed = False
        self.frame = self.before = self.runtime = self.metrics = None
        self.received = 0
        self.view = registry.open(_SOURCE, "little-buddy", "windows-card")
        self.reader = None
        surface.listener = self
        try:
            self.original = surface.proof()
            self.reader = AccessibilityReader(surface, clock=registry.clock)
        except BaseException:
            self.close()
            raise

    def identity(self, key):
        if key not in BUTTON_IDS:
            raise ValueError("Choose Preview or Review.")
        return Identity(self.view, "button", key)

    def _proof(self):
        if self.closed or self.surface.listener is not self:
            raise TargetLost("The original Windows tracking session has ended.")
        row = self.surface.proof()
        if (row.pid, row.window, row.canvas) != (
            self.original.pid,
            self.original.window,
            self.original.canvas,
        ):
            raise TargetLost("The original window is gone. Select it again.")
        if _dimensions(row) != _dimensions(self.original):
            raise TargetLost("The display scale or client size changed. Select again.")
        return row

    def request(self):
        try:
            self.before = self._proof()
            self.surface.dirty = False
            self.reader.request()
        except BaseException:
            self.close()
            raise

    def poll(self):
        """Return an accepted snapshot or None while waiting. Never refresh a duplicate."""
        if self.closed:
            raise TargetLost("The Windows reader is closed.")
        try:
            reply = self.reader.poll()
            if reply is None:
                return None
            stamp, data = reply
            proof = self._proof()
            if self.before != proof:
                raise TargetLost("The window changed during measurement. Select again.")
            self.before = None
            return self._publish(stamp, data, proof)
        except BaseException:
            self.close()
            raise

    def _publish(self, stamp, data, proof):
        if type(data) is not dict or set(data) != {"seq", "pid", "canvas", "bounds", "runtime", "items"}:
            raise TargetLost("Malformed Windows snapshot.")
        if not _client_matches(data, proof):
            raise TargetLost("Accessibility and native client bounds or ownership disagree.")
        if _integer(data["seq"]) != self.received + 1:
            raise TargetLost("Unexpected accessibility sample sequence.")
        runtime = _runtime(data["runtime"])
        if self.runtime is not None and self.runtime != runtime:
            raise TargetLost("The accessible window was replaced.")
        rows = data["items"]
        if type(rows) is not list or len(rows) > 8:
            raise TargetLost("Unexpected number of accessibility controls.")
        elements = []
        ambiguous = []
        for key, control in proof.controls:
            matches = []
            for row in rows:
                if type(row) is not dict or set(row) != {
                    "pid",
                    "handle",
                    "role",
                    "id",
                    "name",
                    "bounds",
                    "offscreen",
                    "runtime",
                }:
                    raise TargetLost("Malformed Windows control.")
                if _integer(row["pid"]) != proof.pid or _integer(row["role"]) != 50000:
                    raise TargetLost("The button owner or accessible role changed.")
                if row["name"] == key.title():
                    matches.append(row)
            if len(matches) > 1 or sum(item["id"] == str(BUTTON_IDS[key]) for item in rows) > 1:
                ambiguous.append(self.identity(key))
                continue
            if not matches:
                continue
            item = matches[0]
            if item["id"] != str(BUTTON_IDS[key]) or _hwnd(item["handle"]) != control.handle:
                raise TargetLost("The accessible control no longer matches the selected window.")
            if type(item["offscreen"]) is not bool:
                raise TargetLost("Unknown button visibility.")
            bounds = _bounds(item["bounds"])
            if bounds != control.bounds:
                raise TargetLost("Accessibility and Windows disagree on the button position.")
            instance = f"{control.birth}.{control.handle}.{_runtime(item['runtime'])}"
            elements.append(
                Element(
                    key,
                    "button",
                    instance,
                    bounds,
                    visible=control.visible and not item["offscreen"],
                    obscured=control.covered,
                )
            )
        output = Rect(0, 0, *proof.size)
        mapping = CoordinateMap("uia-physical", "practice", proof.client, output, output)
        frame = Snapshot(
            self.view,
            _integer(data["seq"]),
            stamp,
            mapping,
            tuple(elements),
            proof.foreground,
            tuple(ambiguous),
        )
        if self.registry.publish(frame) != "accepted":
            raise TargetLost("A repeated sample cannot update a Windows guide.")
        self.frame = frame
        self.runtime = runtime
        self.received += 1
        dpi, w, h, pw, ph = _dimensions(proof)
        self.metrics = dict(
            window_dpi=dpi,
            physical_per_canvas_unit=(pw / w, ph / h),
            foreground=proof.foreground,
            samples=self.received,
            events=self.surface.changes,
        )
        return frame

    def observe(self):
        """The UI loop already collected this immutable frame while servicing window messages."""
        if self.closed or self.frame is None or self.surface.listener is not self:
            raise TargetLost("No current Windows observation.")
        return self.frame

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.registry.close(self.view)
        if self.surface.listener is self:
            self.surface.listener = None
        if self.reader:
            self.reader.close()
