"""Shared cue admission and readback for one local practice guide."""

from __future__ import annotations

import time

from aurora_avatar_markup import MarkupBoard
from aurora_buddy import Companion
from aurora_buddy_link import DirectLink
from aurora_buddy_targets import TargetLost


def guide_request(binding, ids=("button", "guide", "eyes")):
    """Build the three normal practice cues for one explicitly acquired selection."""
    target, arrow, gaze = ids
    reference = f"{target}@1"
    corners = dict(
        kind="corners", points=list(binding.acquired.normalized), width=4, padding=12, size=22, color="Sky"
    )
    return dict(
        cues=[
            dict(id=key, visual=visual, hold_ms=12000, surface="practice")
            for key, visual in (
                (target, ["shape", corners]),
                (arrow, ["smart_arrow", "mark", reference, "auto", 14, 102, "Gold", 6]),
                (gaze, ["point_at", reference]),
            )
        ]
    )


class PracticeGuide:
    """One explicit selection on one owned practice surface. Loss is terminal for this guide."""

    # Older Windows Python builds can round monotonic() to a 15.6 ms tick.
    # Use the same high-resolution clock for arming, acquiring and expiring.
    def __init__(self, source, target, size, *, clock=time.perf_counter, wall=time.time):
        self.source = source
        self.target = target
        self.board = MarkupBoard(continuous=True, clock=clock, wall=wall)
        self.board.character = "Cinder owl"
        self.board.place(167, 482)
        self.board.show_character(True)
        self.buddy = Companion(clock=clock, wall=wall)
        self.link = DirectLink(self.buddy, self.board, clock=clock, wall=wall)
        self.link.viewport = size
        self.link.arm()
        self.binding = None
        self.duplicate_suppressed = False
        self.started = False

    def start(self):
        if self.started or self.source.closed:
            raise TargetLost("Start a fresh guide to select the control again.")
        self.started = True
        try:
            frame = self.source.observe()
            self.binding = self.source.registry.acquire(self.source.identity(self.target), frame.revision)
            request = guide_request(self.binding)
            planned = self.link.submit(request)
            delivered = self.link.advance()
            if (
                len(delivered) != len(request["cues"])
                or any(row["decision"] != "scheduled" for row in planned)
                or any(row["decision"] != "accepted" for row in delivered)
            ):
                raise TargetLost("The guide was interrupted before acquisition.")
            self.link.bind_target("button@1", self.binding)
            self.duplicate_suppressed = all(
                row["decision"] == "duplicate" for row in self.link.submit(request)
            )
            if not self.duplicate_suppressed or self.link.pending:
                raise RuntimeError("Repeated gestures were scheduled.")
            return self._current()
        except BaseException:
            self.close()
            raise

    def _current(self):
        status = self.link.status()
        row = status["targets"].get("button")
        if not row or not status["smart_arrows"].get("guide") or status["watching"] != "button":
            raise TargetLost(status["target_notice"] or "The guide expired or was dismissed.")
        return row

    def update(self):
        if not self.binding or self.source.closed:
            raise TargetLost("This guide is no longer active.")
        self.source.observe()
        return self._current()

    def close(self):
        try:
            self.source.close()
        finally:
            self.link.close()
            self.buddy.close()
            self.board.close()
