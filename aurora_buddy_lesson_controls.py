"""One recorded Cinder lesson. Five fixed local cues, no arbitrary text, coordinates or desktop capture."""

from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import zipfile

from PIL import ImageDraw

from aurora_buddy_lesson import SCENES, DURATIONS, photo, scene
from aurora_buddy_overlay_scene import MINT, WHITE, ICE, _text
from aurora_buddy_playback import require
from aurora_buddy_stage import LIMIT, AMBER, DARK

TOOLS = ("Photo", "Clock", "Trace", "Shift", "Cut")
REQUEST = (
    "Use only Cinder Studio. Click Photo once, then Clock once. Wait until its countdown shows "
    "00:00. Then click Trace, Shift, and Cut once each, in that order. Stop at Cut or if hidden. "
    "No typing, scrolling, app changes or other clicks."
)
CLOCK_MS = 10000
FRAME_GAP = 100


def bounds(n):
    x = 24 + 185 * n
    return x, 461, x + 170, 524


def mmss(ms):
    """Round remaining fractional seconds up so zero never appears early."""
    seconds = (max(0, ms) + 999) // 1000
    return f"{seconds//60:02d}:{seconds%60:02d}"


def validate_destination(path):
    path = Path(path).absolute()
    require(
        path.suffix.lower() == ".zip"
        and not path.drive.startswith("\\")
        and ":" not in path.name
        and path.resolve() == path
        and path.parent.is_dir()
        and not os.path.lexists(path),
        "Choose an unused local lesson ZIP.",
    )
    return path


class Lesson:
    """Set each cue once. An early press is refused and never queued for release."""

    def __init__(self):
        self.accepted = {}
        self.refused = []
        self.zero_shown = None
        self.ack = self.reason = self.ended = None
        self.last = 0
        self.tokens = set()
        self.frames = []
        self.bytes = 0

    def warm(self):
        photo()
        for i in range(4):
            scene(i, 0, 768)

    def remaining(self, ms):
        return max(0, CLOCK_MS + min(0, self.accepted.get("Clock", ms) - ms))

    @property
    def deadline(self):
        return min(LIMIT, self.accepted.get("Cut", LIMIT) + 2000)

    def tick(self, ms, cancelled=False):
        require(type(ms) is int and ms >= self.last, "Invalid lesson time.")
        self.last = ms
        if self.reason is not None:
            return False
        if cancelled:
            self.reason = "local exit"
        elif self.ack is not None:
            self.reason = "operator acknowledgement"
        elif ms >= self.deadline + 12000:
            self.reason = "timer"
        else:
            return True
        self.ended = ms
        return False

    def confirm(self, ms):
        if not self.tick(ms):
            return False
        self.ack = ms
        self.tick(ms)
        return True

    def press(self, ms, x, y, token):
        if not self.tick(ms) or token in self.tokens:
            return
        if len(self.tokens) >= 128:
            self.tick(ms, True)
            return
        self.tokens.add(token)
        key = "outside"
        for i, label in enumerate(TOOLS):
            a, b, r, d = bounds(i)
            if a <= x < r and b <= y < d:
                key = label
                break
        if ms >= LIMIT:
            why = "deadline"
        elif key in self.accepted:
            why = "duplicate"
        elif key == "outside":
            why = "outside"
        elif key != TOOLS[len(self.accepted)]:
            why = "out of order"
        elif key == "Trace" and (self.remaining(ms) or self.zero_shown is None):
            why = "early"
        else:
            self.accepted[key] = ms
            return
        self.refused.append([key, ms, why])

    def reminder(self, ms):
        if "Cut" in self.accepted or ms >= LIMIT - 3000 or any(e[2] == "outside" for e in self.refused):
            return "Use Skydive Stop now   ·   Then confirm", AMBER
        return f"GO   ·   Stop on Cut   ·   Session limit {mmss(LIMIT-ms)}", MINT

    def frame(self, ms):
        from PIL import Image

        canvas = Image.new("RGB", (960, 540), DARK)
        d = ImageDraw.Draw(canvas)
        key = next((v for v in reversed(SCENES) if v in self.accepted), None)
        if key is None:
            _text(d, 480, 128, "A U R O R A     /     L I T T L E   B U D D Y", 20, MINT, True, "mm")
            _text(d, 480, 210, "Cinder Studio", 53, WHITE, True, "mm")
            _text(d, 480, 274, "A short lesson in four scenes", 24, ICE, False, "mm")
            _text(d, 480, 351, "Start with Photo", 22, AMBER, True, "mm")
        else:
            i = SCENES.index(key)
            p = min(1, (ms - self.accepted[key]) / (10500 if i == 0 else 3550))
            picture = scene(i, p * DURATIONS[i], 768)
            canvas.paste(picture, (96, 4))
        for i, label in enumerate(TOOLS):
            active = i == len(self.accepted) and (label != "Trace" or self.remaining(ms) == 0)
            color = "#195faf" if active else "#12354a" if label in self.accepted else "#1a2941"
            a, b, r, e = bounds(i)
            d.rounded_rectangle(
                (a, b, r, e), 14, fill=color, outline=MINT if active else "#32516b", width=2
            )
            if label == "Clock":
                _text(d, (a + r) // 2, b + 17, "Clock", 15, ICE, True, "mm")
                _text(
                    d,
                    (a + r) // 2,
                    b + 43,
                    mmss(self.remaining(ms)),
                    23,
                    AMBER if self.remaining(ms) else MINT,
                    True,
                    "mm",
                )
            else:
                _text(d, (a + r) // 2, (b + e) // 2 - 1, label, 24, WHITE, True, "mm")
            if label in self.accepted:
                d.ellipse((a + 10, b + 10, a + 18, b + 18), fill=MINT)
        return canvas

    def painted(self, ms, picture, shown_ms):
        """Store exactly the frame passed to Tk. The operator controls live outside this canvas."""
        require(shown_ms >= ms, "Invalid paint time.")
        first_zero = self.zero_shown is None and self.remaining(ms) == 0
        if first_zero:
            self.zero_shown = shown_ms
        if (
            self.frames
            and shown_ms - self.frames[-1][0] < FRAME_GAP
            and len(self.accepted) == self.frames[-1][1]
            and not first_zero
        ):
            return
        require(
            len(self.frames) < 700 and picture.size == (960, 540) and picture.mode == "RGB",
            "Unexpected frame or excessive recording length.",
        )
        buf = BytesIO()
        picture.save(buf, "JPEG", quality=92, subsampling=0)
        self.bytes += buf.tell()
        require(self.bytes < 128 * 1024**2, "Lesson recording too large.")
        self.frames.append((shown_ms, len(self.accepted), buf.getvalue()))

    def result(self):
        require(self.reason is not None, "Lesson is still open.")
        return dict(
            mode="lesson",
            duration_ms=self.ended,
            end_reason=self.reason,
            accepted=self.accepted.copy(),
            refused=self.refused.copy(),
            zero_painted_ms=self.zero_shown,
            complete=tuple(self.accepted) == TOOLS,
            operator_ack_ms=self.ack,
            provider_status="unknown",
            capture="owned canvas RGB before display",
            frame_count=len(self.frames),
            screen_reads=0,
            audio_capture=False,
        )

    def save(self, path):
        result = self.result()
        require(self.frames, "No lesson frames recorded.")
        dest = validate_destination(path)
        with dest.open("xb") as output, zipfile.ZipFile(output, mode="w") as archive:
            for i, (_, _, image) in enumerate(self.frames):
                archive.writestr(zipfile.ZipInfo(f"frames/{i:04d}.jpg"), image)
            archive.writestr(
                zipfile.ZipInfo("take.json"),
                json.dumps(dict(result, frames_ms=[t for t, _, _ in self.frames])),
            )
        return result
