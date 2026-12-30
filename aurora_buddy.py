"""One Little Buddy session. Headless tests and Tk sample the same local clock."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import time

from aurora_avatar_gestures import Clip
from aurora_avatar_markup import Expression, Ink, WINDOW
from aurora_buddy_audio import Voice
from aurora_buddy_speech import Bubble, EMOTES, Reading, SpeechMailbox, content


@dataclass(frozen=True)
class Stage:
    """Coordinates in the local demonstration canvas, never desktop coordinates."""
    view: str = "review"
    revision: int = 1
    box: tuple = (668, 344, 950, 730)


@dataclass(frozen=True)
class Frame:
    pose: Expression
    phase: int
    lift: float
    mark: Ink | None
    caption: str
    section: int
    count: int
    state: str


class Companion:
    """Play a cue once, with a bounded wait for earlier text and an operator fence."""
    def __init__(self, *, clock=time.monotonic, wall=time.time, voice=None):
        self.clock, self.wall = clock, wall
        self.voice = voice if voice is not None else Voice(clock=clock)
        self.reading = Reading()
        self.reduced = False
        self.stage = Stage()
        self.clip = None
        self.bubble = None
        self.origin = ""
        self.emote = ""
        self.key = ""
        self.audio = "Muted"
        self.started = 0.
        self.epoch = ""
        self.through = 0
        self.cutoff = 0.
        self.seen = set()
        self.waiting = deque()
        self.events = deque(maxlen=32)
        self.accepted = self.skipped = 0
        self.closed = False

    def _note(self, key, decision):
        # Bounded evidence, without message text, paths or raw command bodies.
        self.events.append((round(self.clock(), 4), key, decision))

    def _skip(self, key, reason):
        self.skipped += 1
        self._note(key, reason)

    def _fence(self):
        self.cutoff = max(self.cutoff, self.wall())
        while self.waiting:
            self._skip(self.waiting.popleft()[0], "interrupted")

    def _retire(self):
        if self.bubble is not None:
            self._note(self.key, "retired")
        self.voice.stop()
        self.clip = self.bubble = None
        self.key = self.emote = self.origin = ""
        self.audio = "Ready" if self.voice.enabled else "Muted"

    def dismiss(self):
        self._fence()
        self._retire()

    def sound(self, enabled):
        self.voice.enable(enabled)
        if not enabled:
            # A later unmute must never authorize an earlier waiting clip.
            self.waiting = deque((*entry[:-1],False) for entry in self.waiting)
        self.audio = "Voice ready" if enabled else "Muted"

    def disarm(self):
        self.epoch = ""
        self.seen.clear()
        self._fence()
        if self.origin == "aurora":
            self._retire()

    def hide(self):
        self.disarm()
        self.voice.enable(False)
        self._retire()

    def close(self):
        self.hide()
        self.closed = True

    def arm(self, snapshot):
        self.disarm()
        if self.closed:
            raise ValueError("Little Buddy has closed.")
        epoch, through, rows = SpeechMailbox.validate(snapshot)
        self.epoch, self.through = epoch, through
        self.cutoff = self.wall()
        self.seen = {row[2] for row in rows}

    def receive(self, snapshot):
        """A new epoch, rollback, malformed row or gap requires explicit re-arming."""
        if not self.epoch or self.closed:
            return
        try:
            epoch, through, rows = SpeechMailbox.validate(snapshot)
            fresh = [row for row in rows if row[0] > self.through]
            if epoch != self.epoch or len(fresh) != through - self.through:
                raise ValueError("Aurora restarted or a cue was missed. Enable listening again.")
            keys = {row[2] for row in fresh}
            if len(keys) != len(fresh) or keys & self.seen:
                raise ValueError("Reused Little Buddy ID. Enable listening again.")
        except ValueError:
            self.disarm()
            raise
        self.seen.update(keys)
        self.through = through
        for _, issued, key, _, (text, emote) in fresh:
            age = self.wall() - issued
            if issued <= self.cutoff or not 0 <= age < WINDOW:
                self._skip(key, "stale")
            elif len(self.waiting) >= 3:
                self._skip(key, "busy")
            else:
                self.waiting.append((key, issued, self.clock() + WINDOW - age,
                                     text, emote, self.voice.enabled))
                self._note(key, "queued")
                self.advance()

    def _start(self, key, text, emote, origin, audible):
        reading = self.reading
        if self.reduced and reading.mode in ("Stream", "Manual"):
            reading = replace(reading, mode="Pages")
        bubble = Bubble(text, reading, clock=self.clock)
        self._retire()
        self.key, self.emote, self.origin = key, emote, origin
        self.bubble = bubble
        self.started = self.clock()
        if emote in ("look", "here", "done", "nice"):
            kind = "point" if emote in ("look", "here") else "celebrate"
            self.clip = Clip(kind, self.started, key, self.stage.revision, origin, self.through)
        self.audio = self.voice.play(emote) if audible or not emote else "Muted"
        self.accepted += 1
        self._note(key, "started")

    def preview(self, text="", emote="", *, target=None):
        if self.closed:
            raise ValueError("Little Buddy has closed.")
        if target is not None and target != self.stage:
            raise ValueError("The preview target changed.")
        text, emote = content(text, emote)
        self._fence()
        self._start("preview", text, emote, "local", self.voice.enabled)

    def takeover(self):
        """Revoke the old view on a drag or layout change. Local text remains readable."""
        self.stage = replace(self.stage, revision=self.stage.revision + 1)
        self.clip = None
        self.voice.stop()
        self.disarm()

    def control(self, action):
        if self.bubble:
            self._fence()
            self.bubble.control(action)

    def advance(self):
        if self.closed:
            return
        if self.bubble:
            self.bubble.advance()
        now = self.clock()
        if self.clip and (now >= self.clip.end or self.clip.avatar_revision != self.stage.revision):
            self.clip = None
        while self.waiting:
            key, issued, end, text, emote, audible = self.waiting[0]
            if now >= end or not 0 <= self.wall() - issued < WINDOW or issued <= self.cutoff:
                self.waiting.popleft()
                self._skip(key, "expired")
            elif self.bubble and (not self.bubble.done or self.bubble.age < self.bubble.reading.hold
                                  or self.clip or self.bubble.paused):
                break
            else:
                self.waiting.popleft()
                self._start(key, text, emote, "aurora", audible)
                break

    def frame(self):
        """Sample local keyframes. Reading a frame never confirms actual display."""
        self.advance()
        now = self.clock()
        phase = 0 if self.reduced else int(now * 6) % 8
        face = EMOTES[self.emote][1] if self.emote and now - self.started < 2.1 else "happy"
        pose, lift, mark = Expression(face), 0., None
        if self.clip:
            sample = self.clip.sample(now, reduced=self.reduced)
            lift = sample.lift
            if self.clip.kind == "point":
                pose = Expression(face, 0 if sample.gaze > .35 else 45, sample.reach >= .45)
                if sample.reach >= .70:
                    mark = Ink(1, "corners", self.stage.box, "Gold", 5, self.clip.end)
            elif sample.arms > .35:
                pose = Expression("cheer", 45)
                phase = 2
        bubble = self.bubble
        return Frame(pose, phase, lift, mark, bubble.text if bubble else "",
                     bubble.index + 1 if bubble else 0, len(bubble.parts) if bubble else 0,
                     bubble.state if bubble else "Ready")
