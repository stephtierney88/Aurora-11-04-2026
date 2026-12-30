"""Little Buddy's display-only macro and deterministic paragraph reader.

The command carries content. Only the reader decides pacing, navigation and sound.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import math
import re
import time

from aurora_avatar_markup import CueMailbox, WINDOW

EMOTES = {
    "hey": ("Hey!", "happy"),
    "look": ("Look at this!", "curious"),
    "here": ("Over here!", "focused"),
    "got_it": ("Got it.", "wink"),
    "hmm": ("Hmm?", "confused"),
    "one_sec": ("One sec.", "focused"),
    "oops": ("Oops!", "surprised"),
    "nice": ("Nice!", "cheer"),
    "done": ("All done!", "cheer"),
    "your_turn": ("Your turn.", "happy"),
}
LIMIT = 8192
MODES = ("Stream", "Manual", "Pages", "Full")
SHORTCUTS = ("Both", "Section", "All", "Off")
_BAD_TEXT = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\u202a-\u202e\u2066-\u2069]")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Use each field once.")
    return result


def read_object(raw, *, limit=104000):
    """No field shadowing, defaulting invalid values or nested script evaluation."""
    if type(raw) is not str or len(raw) > limit:
        raise ValueError("Expected one bounded JSON object.")
    try:
        body = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Use a JSON object with unique fields.") from exc
    if type(body) is not dict:
        raise ValueError("Use one JSON object.")
    return body


def content(text, emote=""):
    if type(emote) is not str or (emote and emote not in EMOTES):
        raise ValueError("Choose one of the built-in voice emotes.")
    if type(text) is not str or len(text) > LIMIT or _BAD_TEXT.search(text):
        raise ValueError(f"Use plain text up to {LIMIT} characters.")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text and emote:
        text = EMOTES[emote][0]
    if not text.strip():
        raise ValueError("Enter some text or choose an emote.")
    return text, emote


def _speech_args(args):
    if (type(args) not in (tuple, list) or len(args) != 4 or type(args[0]) is not str
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args[0]) or args[1] != "say"):
        raise ValueError("Use a short alphanumeric Little Buddy cue ID.")
    return args[0], "say", content(args[2], args[3])


def parse_say(args):
    """Accept an emote name or an explicit object. Screen controls are never arguments."""
    if type(args) not in (tuple, list) or len(args) != 2 or type(args[1]) is not str:
        raise ValueError("Use BUDDY_SAY(id, emote_name) or BUDDY_SAY(id, JSON).")
    key, raw = args
    body = {"emote": raw} if raw in EMOTES else read_object(raw)
    if set(body) - {"text", "emote"}:
        raise ValueError("Only text and emote are available in a bubble.")
    key, action, values = _speech_args((key, "say", body.get("text", ""), body.get("emote", "")))
    return key, action, *values


class SpeechMailbox(CueMailbox):
    """Separate stream, same bounded order and ID budget as the visual mailbox."""
    schema = "aurora.buddy-speech.v1"
    parse = staticmethod(_speech_args)

    def _identity(self, args):
        # Retain duplicate protection for the epoch without retaining all reply text.
        return hashlib.sha256(json.dumps(args, ensure_ascii=False).encode("utf8")).digest()

    def snapshot(self):
        with self._lock:
            while self._recent and self._clock() - self._recent[0][1] >= WINDOW:
                self._recent.popleft()
            return super().snapshot()


SPEECH = SpeechMailbox()


@dataclass(frozen=True)
class Reading:
    mode: str = "Stream"
    rate: int = 38
    hold: float = 1.8
    keys: str = "Both"

    def __post_init__(self):
        if self.mode not in MODES or self.keys not in SHORTCUTS:
            raise ValueError("Choose a reading mode and shortcut set.")
        if (type(self.rate) is not int or not 8 <= self.rate <= 120 or
                type(self.hold) not in (int, float) or not .5 <= self.hold <= 15):
            raise ValueError("Use 8–120 characters per second and 0.5–15 seconds between sections.")

    def shortcut(self, key):
        return {
            "space": "pause", "Home": "replay", "Left": "back",
            "Right": "section" if self.keys in ("Both", "Section") else None,
            "End": "all" if self.keys in ("Both", "All") else None,
        }.get(key)


def sections(text):
    """Keep paragraphs together. Break oversized ones at useful reading boundaries."""
    import regex
    result = []
    for part in re.split(r"\n(?:[ \t]*\n)+", text):
        if not part.strip():
            continue
        units = regex.findall(r"\X", part)
        start = 0
        while start < len(units):
            stop = min(start + 220, len(units))
            lines = 0
            for index in range(start, stop):
                if units[index] == "\n":
                    lines += 1
                    if lines == 5:
                        stop = index + 1
                        break
            if stop < len(units) and lines < 5:
                for boundary in (".?!。！？", " \t\n"):
                    cut = next((i + 1 for i in range(stop - 1, start + 105, -1)
                                if units[i] in boundary), None)
                    if cut:
                        stop = cut
                        break
            if any(not u.isspace() for u in units[start:stop]):
                result.append(tuple(units[start:stop]))
            start = stop
    return tuple(result)


class Bubble:
    """Monotonic typewriter. Never skip a paragraph when the renderer stalls."""
    def __init__(self, text, reading=Reading(), *, clock=time.monotonic):
        self.original = content(text)[0]
        self.parts = sections(self.original)
        self.clock = clock
        self.reading = reading
        self._open(0, clock())
        self.full = reading.mode == "Full"

    def _open(self, index, now, *, complete=False):
        self.index = index
        self.last = now
        self.age = 0.
        self.elapsed = 0.
        self.paused = self.full = False
        self.count = len(self.part) if complete or self.reading.mode == "Pages" else 1

    @property
    def part(self):
        return self.parts[self.index]

    @property
    def text(self):
        return self.original if self.full else "".join(self.part[:self.count])

    @property
    def revealed(self):
        return self.full or self.count == len(self.part)

    @property
    def done(self):
        return self.full or self.revealed and self.index == len(self.parts) - 1

    @property
    def automatic(self):
        return self.reading.mode == "Stream"

    @property
    def state(self):
        if self.done:
            return "Full reply" if self.full else "Complete"
        if self.paused:
            return "Paused"
        if not self.revealed:
            return "Reading"
        return "Next soon" if self.automatic else "Next when ready"

    def advance(self):
        now = self.clock()
        dt = max(0., now - self.last)
        self.last = max(now, self.last)
        if self.paused:
            return
        if self.revealed:
            self.age += dt
            if self.automatic and not self.done and self.age >= self.reading.hold:
                self._open(self.index + 1, now)
        else:
            self.elapsed += dt
            self.count = min(len(self.part), 1 + math.floor(self.elapsed * self.reading.rate))

    def configure(self, reading, *, reduced=False):
        """Apply operator changes without resetting a clip or rereading old sections."""
        if reduced and reading.mode in ("Stream","Manual"):
            reading=replace(reading,mode="Pages")
        previous=self.reading
        self.reading=reading
        if reading.mode!=previous.mode:
            self.full=reading.mode=="Full"
            if reading.mode=="Pages":
                self.count=len(self.part)
            self.age=0.
        self.elapsed=max(0.,(self.count-1)/reading.rate)
        self.last=self.clock()

    def control(self, action):
        """Right finishes this section, then advances. End shows the original immediately."""
        now = self.clock()
        self.last = now
        if action == "all":
            self.full = True
            self.paused = False
            self.age = 0.
        elif action == "section":
            if self.full:
                return
            if not self.revealed:
                self.count = len(self.part)
                self.age = 0.
            elif not self.done:
                self._open(self.index + 1, now)
        elif action == "back":
            index = len(self.parts) - 1 if self.full else max(0, self.index - 1)
            self._open(index, now, complete=True)
            self.paused = not self.done
        elif action == "replay":
            self._open(0, now)
            self.full = self.reading.mode == "Full"
        elif action == "pause":
            if not self.done:
                self.paused = not self.paused
        else:
            raise ValueError("Unknown bubble control.")
