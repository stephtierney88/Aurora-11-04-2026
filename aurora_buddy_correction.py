"""One offline correction on an owned practice surface, using the normal cue and target owners."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import json
import math

from aurora_avatar_markup import MarkupBoard
from aurora_buddy import Companion
from aurora_buddy_card import COUNT, FPS, HEIGHT, WIDTH
from aurora_buddy_guide import guide_request
from aurora_buddy_link import DirectLink
from aurora_buddy_targets import CoordinateMap, Element, Identity, Rect, Snapshot, TargetRegistry

START, CHANGE, STALE, QUEUE, STOP, LATE = 20, 70, 120, 150, 180, 200
SURFACE = Rect(0, 0, WIDTH, HEIGHT)
MAPPING = CoordinateMap("card-pixels", "practice", SURFACE, SURFACE, SURFACE)


def buttons(index):
    """Keep both original controls visible, including the one we stopped following."""
    y = 248
    if 80 < index < 160:
        y -= round(44 * math.sin(math.pi * (index - 80) / 80))
    return (
        Element("preview", "button", "left", Rect(330, y - 39, 528, y + 39)),
        Element("review", "button", "right", Rect(677, 209, 875, 287)),
    )


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def refused(action, *args, **kwargs):
    try:
        action(*args, **kwargs)
    except ValueError:
        return
    raise RuntimeError("The rehearsal accepted an obsolete or conflicting request.")


class Correction:
    """One fixed sequence and one reservation ledger. No stream, window, provider or real-time timer."""

    def __init__(self):
        self.index = -1
        self.registry = TargetRegistry(clock=self.clock)
        self.view = self.registry.open("simulation", "little-buddy", "correction")
        self.board = MarkupBoard(continuous=True, clock=self.clock, wall=self.clock)
        self.board.character = "Cinder owl"
        self.board.place(116, 459)
        self.buddy = Companion(clock=self.clock, wall=self.clock)
        self.link = DirectLink(self.buddy, self.board, clock=self.clock, wall=self.clock)
        self.link.viewport = (WIDTH, HEIGHT)
        self.link.arm()
        self.generation = self.link.generation
        self.events = []
        self.repeats = self.skipped = self.cancelled = 0
        self.first = self.selection = None
        self.closed = False

    def clock(self):
        return 1000.0 + (self.index + 1) / FPS

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.registry.close(self.view)
        self.link.close()
        self.buddy.close()
        self.board.close()

    def _event(self, action, **details):
        s = self.link.status()
        target = next(iter(s["targets"].values()), {})
        self.events.append(
            dict(
                frame=self.index + 1,
                at_ms=self.index * 1000 // FPS,
                action=action,
                target=target.get("object_id"),
                sample=target.get("revision"),
                bounds=target.get("source_bounds"),
                mark_revision=target.get("mark_revision"),
                watching=s["watching"],
                arrows=list(s["smart_arrows"]),
                pending=s["pending"],
                delivered=s["delivered"],
                dropped=s["dropped"],
                listening=s["listening"],
                visual=s["visual"],
                **details,
            )
        )

    def _repeat(self, request):
        before = self.link.status()
        results = self.link.submit(request)
        check(
            results and all(r["decision"] == "duplicate" for r in results) and self.link.status() == before,
            "A duplicate changed the guide or the queue.",
        )
        self.repeats += len(results)

    def _issue(self, request, expected):
        planned = self.link.submit(request)
        check([r["decision"] for r in planned] == ["scheduled"] * expected, "Unexpected cue reservation.")
        delivered = self.link.advance()
        check(
            [r["decision"] for r in delivered] == ["accepted"] * expected,
            "A practice cue failed to arrive.",
        )

    def _select(self, name, sample):
        key = Identity(self.view, "button", name)
        binding = self.registry.acquire(key, sample.revision)
        request = guide_request(binding, (name, name + "-arrow", name + "-eyes"))
        self._issue(request, 3)
        self.link.bind_target(name + "@1", binding)
        self.selection = binding
        self._repeat(request)
        self._event("select", duplicates=3)
        return request

    def _delayed(self, key, *visual):
        request = dict(
            id=key, visual=list(visual), surface="practice", after_ms=(STALE - self.index) * 1000 // FPS
        )
        check(self.link.submit(request)[0]["decision"] == "scheduled", "Delayed command missing.")
        return request

    def _correct(self, sample):
        current = self.link.status()["targets"].get("review")
        check(current is not None, "Review was released before the correction.")
        self._event("correction-requested")
        self._issue(
            dict(id="release-review", visual=["dismiss", "review@" + str(current["mark_revision"])]), 1
        )
        released = self.link.status()
        check(
            not any(released[k] for k in ("targets", "revisions", "smart_arrows", "watching")),
            "Review remained visible during the correction.",
        )
        self._event("review-released")
        self._select("preview", sample)
        self._repeat(self.first)
        self.old_revision = self._delayed("old-revision", "dismiss", "preview@1")
        self.before_move = sample

    def _stale(self, sample):
        # Check both layers. Stale samples must not mutate the source, and due
        # commands for either a retired ID or an older mark revision must skip.
        before = self.link.status()
        selected = self.selection.current()
        check(
            before["targets"].get("preview", {}).get("mark_revision", 0) > 1,
            "Preview moved or was lost unexpectedly.",
        )
        check(self.registry.publish(sample) == "duplicate", "Repeated sample accepted.")
        refused(self.registry.publish, self.before_move)
        refused(self.registry.publish, replace(sample, foreground=False))
        refused(self.registry.acquire, self.selection.acquired.identity, self.before_move.revision)
        refused(self.link.submit, dict(id="preview", visual=["pin", 10, 40]))
        check(
            self.selection.current() == selected and self.link.status() == before,
            "The current sample changed.",
        )
        result = self.link.advance()
        check(
            [(r["id"], r["decision"]) for r in result]
            == [("old-target", "skipped"), ("old-revision", "skipped")],
            "A late cue escaped its target or revision.",
        )
        self.skipped = sum(r["decision"] == "skipped" for r in result)
        self._repeat(self.old_target)
        self._repeat(self.old_revision)
        after = self.link.status()
        check(
            all(
                after[k] == before[k]
                for k in ("targets", "watching", "smart_arrows", "revisions", "delivered")
            ),
            "A stale cue changed the current guide.",
        )
        self._event(
            "stale-refused",
            duplicate_snapshot=True,
            older_snapshot_refused=True,
            conflicting_snapshot_refused=True,
            stale_selection_refused=True,
            conflicting_id_refused=True,
            deliveries=result,
        )

    def _queue(self):
        delay = (LATE - QUEUE) * 1000 // FPS
        self.waiting = dict(
            cues=[
                dict(id="later-mark", visual=["pin", 750, 320], surface="practice", after_ms=delay),
                dict(id="later-speech", text="Late example", after_ms=delay),
            ]
        )
        check(
            [r["decision"] for r in self.link.submit(self.waiting)] == ["scheduled", "scheduled"],
            "The stop check requires two scheduled cues.",
        )
        self._repeat(self.waiting)
        self._event("queued", due_frame=LATE + 1)

    def _stop(self):
        self._event("stop-requested")
        pending = [{"id": row.args[0], "channel": row.channel} for row in self.link.pending]
        check(
            {row["channel"] for row in pending} == {"visual", "speech"} and len(pending) == 2,
            "Stop requires both pending channels.",
        )
        dropped = self.link.dropped
        self.registry.close(self.view)
        self.link.disarm()
        self.buddy.hide()
        self.board.show_character(False)
        self.cancelled = self.link.dropped - dropped
        check(self.cancelled == len(pending), "Stop missed a pending cue.")
        self._event("stopped", cancelled=self.cancelled, retired=pending)

    def _state(self):
        return dict(self.link.status(), cancelled_at_stop=self.cancelled, skipped_stale=self.skipped)

    def _validate(self, sample):
        s = self._state()
        expected_pending = 0
        if START <= self.index < CHANGE:
            expected_pending = 1
        elif CHANGE <= self.index < STALE or QUEUE <= self.index < STOP:
            expected_pending = 2
        check(
            s["pending"] == expected_pending and s["dropped"] == self.skipped + self.cancelled,
            "The cue counts changed unexpectedly.",
        )
        check(
            not s["voice_enabled"]
            and not s["speech_started"]
            and not s["speech_waiting"]
            and self.buddy.bubble is None
            and s["surface"] == "practice",
            "Unexpected speech or projection.",
        )
        if START <= self.index < STOP:
            name = "review" if self.index < CHANGE else "preview"
            expected = next(e.bounds.xyxy for e in sample.elements if e.object_id == name)
            row = s["targets"].get(name, {})
            check(
                set(s["targets"]) == {name}
                and set(s["smart_arrows"]) == {name + "-arrow"}
                and set(s["revisions"]) == {name, name + "-arrow"}
                and s["watching"] == name
                and row.get("object_id") == name
                and row.get("source_bounds") == expected
                and row.get("revision") == sample.revision
                and self.board.visible
                and s["listening"]
                and s["visual"],
                "The guide disagreed with the selected control.",
            )
        else:
            check(
                not self.board.visible
                and not any(
                    s[k]
                    for k in ("targets", "revisions", "watching", "movement", "smart_arrows", "pending")
                ),
                "An idle frame retained a guide.",
            )
            if self.index >= STOP:
                check(
                    not s["listening"] and not s["visual"] and s["delivered"] == 7 and s["dropped"] == 4,
                    "Work survived Stop.",
                )
        return s

    def advance(self, index):
        if self.closed or type(index) is not int or not 0 <= index < COUNT:
            raise ValueError("Choose a valid frame on an open rehearsal.")
        if index == self.index:
            return self._state()
        if index != self.index + 1:
            raise ValueError("Rehearsal frames must be consecutive.")
        try:
            return self._step(index)
        except BaseException:
            # A failed handoff cannot be retried from a partly delivered frame.
            self.close()
            raise

    def _step(self, index):
        if index <= STOP:
            check(
                self.link.generation == self.generation and self.board.listening and self.buddy.epoch,
                "The operator stopped or restarted the practice session.",
            )
        if index == START:
            self.board.show_character(True)
        self.index = index
        sample = Snapshot(self.view, index + 1, self.clock(), MAPPING, buttons(index), True)
        if index < STOP:
            check(self.registry.publish(sample) == "accepted", "Unexpected observation replay.")
        if index == START:
            self.first = self._select("review", sample)
            self.old_target = self._delayed("old-target", "point_at", "review@1")
        elif index == CHANGE:
            self._correct(sample)
        elif index == STALE:
            self._stale(sample)
        elif index == QUEUE:
            self._queue()
        elif index == STOP:
            self._stop()
        elif index == LATE:
            refused(self.registry.publish, sample)
            refused(self.selection.current)
            refused(self.link.submit, self.waiting)
            refused(self.link.submit, dict(id="late", visual=["pin", 150, 150]))
            self._event("after-stop-refused")
        check(not self.link.advance(), "Unexpected delivery outside the scripted steps.")
        self.buddy.advance()
        return self._validate(sample)


def rehearse(on_frame=None):
    """Drive the fixed logical clock. A failed callback retires all owned resources."""
    with closing(Correction()) as take:
        for i in range(COUNT):
            state = take.advance(i)
            if on_frame:
                on_frame(i, take.board, state)
        take._event("complete")
        return dict(
            source="synthetic.buttons",
            surface="practice",
            frames=COUNT,
            fps=FPS,
            correction_frame=CHANGE + 1,
            stale_frame=STALE + 1,
            stop_frame=STOP + 1,
            clean_tail_frames=COUNT - STOP,
            duplicate_cues_suppressed=take.repeats,
            delivered=state["delivered"],
            skipped_stale=take.skipped,
            cancelled_at_stop=take.cancelled,
            display_confirmed=False,
            audio_confirmed=False,
            events=take.events,
        )


def execute():
    try:
        result = rehearse()
    except (ValueError, RuntimeError, OSError) as exc:
        print(json.dumps(dict(status="stopped", reason=str(exc))))
        return 2
    print(json.dumps(dict(status="passed", action="rehearse-correction", acquisition=result)))
    return 0
