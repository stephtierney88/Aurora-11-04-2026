"""Replay a focus handoff and a lingering independent mark on a logical clock. No display or provider."""

from __future__ import annotations

from contextlib import closing
import json

from aurora_buddy_guide import PracticeGuide, guide_request
from aurora_buddy_overlay_scene import WIDTH, HEIGHT
from aurora_buddy_playback import require
from aurora_buddy_point_trial import Clearance, FOCUS_LOST, FieldSampler, clearance_outcome, plate
from aurora_buddy_targets import (
    CoordinateMap,
    Element,
    Identity,
    Rect,
    Snapshot,
    TargetLost,
    TargetRegistry,
)

# Milliseconds on the synthetic clock. Neither the test nor the operator measures provider state.
STEP, DURATION = 50, 8000
LOSS, RETURN, MARK, BLANK, CLEAR = 2000, 3000, 3500, 4500, 6500
REPORTS = {4900: True, 6050: True, 6750: False}
BOUNDS = Rect(0, 0, WIDTH, HEIGHT)
MAPPING = CoordinateMap("card-pixels", "practice", BOUNDS, BOUNDS, BOUNDS)


class FocusCard:
    """A fictional card. Target metadata and the test field have independent lifetimes."""

    def __init__(self):
        self.ms = -STEP  # Arm before the first offer. Same-tick offers are behind the takeover cutoff.
        self.registry = TargetRegistry(clock=self.clock)
        self.view = self.registry.open("simulation", "little-buddy", "focus")
        self.base = plate()
        self.pixels = self.base.tobytes()
        self.calls = 0
        self.closed = False

    def clock(self):
        return 1000 + self.ms / 1000

    def identity(self, name):
        return Identity(self.view, "button", name)

    def observe(self):
        items = (Element("preview", "button", "left", Rect(300, 238, 490, 318)),)
        frame = Snapshot(
            self.view,
            1 + self.ms // STEP,
            self.clock(),
            MAPPING,
            items if self.ms < BLANK else (),
            not LOSS <= self.ms < RETURN,
        )
        require(self.registry.publish(frame) == "accepted", "The focus script repeated an observation.")
        return frame

    def read(self):
        self.calls += 1
        require(self.ms < LOSS, "Unexpected field read after focus loss.")
        return self.pixels

    def close(self):
        if not self.closed:
            self.closed = True
            self.registry.close(self.view)


def _replay(guide, request, expected):
    before = guide.link.status()
    rows = guide.link.submit(request)
    require(
        len(rows) == expected
        and all(row["decision"] == "duplicate" for row in rows)
        and guide.link.status() == before,
        "A replay changed the guide or queue.",
    )
    return len(rows)


def rehearse(on_frame=None):
    """Use real target retention, delivery, sampling and clearance logic with fixed synthetic input."""
    card = FocusCard()
    events = []
    observation = Clearance()
    with closing(
        PracticeGuide(card, "preview", (WIDTH, HEIGHT), clock=card.clock, wall=card.clock)
    ) as guide:
        card.ms = 0
        field = FieldSampler(card, card.base, card.clock)
        field.start()
        guide.start()
        request = guide_request(guide.binding)
        require(guide.duplicate_suppressed, "Initial guide replay was not suppressed.")
        duplicates = len(request["cues"])
        delayed = dict(id="later", visual=["look_at", "button@1"], surface="practice", after_ms=3200)
        require(guide.link.submit(delayed)[0]["decision"] == "scheduled", "Expected one delayed gaze.")
        for ms in range(0, DURATION, STEP):
            card.ms = ms
            if ms:
                frame = card.observe()
                if not frame.foreground:
                    field.stop(FOCUS_LOST)
                    require(
                        card.registry.publish(frame) == "duplicate", "Repeated loss refreshed the view."
                    )
            if ms == RETURN:
                try:
                    guide.binding.current()
                except TargetLost:
                    pass
                else:
                    raise ValueError("Focus return silently reacquired a target.")
                duplicates += _replay(guide, request, 3)
            if ms == BLANK:
                require(observation.change(card.clock()), "Expected one change to a blank view.")
                duplicates += _replay(guide, delayed, 1)
            if ms in REPORTS:
                visible = REPORTS[ms]
                require(
                    visible == (MARK <= ms < CLEAR) and observation.report(visible, card.clock()),
                    "Scripted report disagrees with the independent mark.",
                )
            field.sample(lambda: None)
            guide.link.advance()
            status = guide.link.status()
            active = ms < LOSS
            require(
                bool(status["targets"]) == active
                and bool(status["smart_arrows"]) == active
                and bool(status["watching"]) == active
                and bool(status["revisions"]) == active,
                "A dependent gesture outlived its guide or disappeared early.",
            )
            state = dict(
                at_ms=ms,
                foreground="other" if LOSS <= ms < RETURN else "card",
                blank=ms >= BLANK,
                local_guide=active,
                scripted_mark=MARK <= ms < CLEAR,
                field_reads=card.calls,
                report=REPORTS.get(ms),
            )
            if ms in (0, LOSS, RETURN, MARK, BLANK, CLEAR) or ms in REPORTS:
                events.append(state.copy())
            if on_frame:
                on_frame(ms, guide.board, state)

        require(
            field.reason == FOCUS_LOST
            and field.result()["sampling_stopped_ms"] == LOSS
            and card.calls == field.reads == LOSS // STEP,
            "The field changed after losing focus.",
        )
        require(
            status["delivered"] == 3 and status["dropped"] == 1 and not status["pending"],
            "The delayed gaze was not retired.",
        )
        report = dict(observation.result(), source="synthetic")
        require(clearance_outcome(report) == "visible_then_clear", "Missing clearance reports.")
        return dict(
            status="passed",
            source="synthetic.focus",
            surface="practice",
            screen_reads=0,
            provider_status="unknown",
            field=field.result(),
            reads_after_loss=card.calls - LOSS // STEP,
            delivered=status["delivered"],
            skipped_stale=status["dropped"],
            duplicate_cues_suppressed=duplicates,
            events=events,
            clearance=report,
            clearance_outcome=clearance_outcome(report),
        )


def execute():
    try:
        print(json.dumps(rehearse()))
        return 0
    except (ValueError, RuntimeError, OSError) as exc:
        print(json.dumps(dict(status="stopped", reason=str(exc))))
        return 2
