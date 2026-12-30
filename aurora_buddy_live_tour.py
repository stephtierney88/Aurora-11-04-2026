"""One silent, supervised Cinder performance. Only a canvas button can start a new beat."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tkinter as tk
import zipfile

from PIL import Image, ImageDraw

from aurora_avatar_markup import CueMailbox, MarkupBoard
from aurora_buddy_harbor import Harbor, SIZE, wrap, star
from aurora_buddy_lesson import AQUA, AMBER, WHITE, DIM, BLUE, BOLD, MONO, font, ease
from aurora_buddy_lesson_controls import mmss
from aurora_buddy_playback import require, LocalMedia
from aurora_buddy_speech import Bubble, Reading, SpeechMailbox
from aurora_buddy_stage import owned_panel, prepare, present
from aurora_buddy_tour import ROWS, choices, fresh_file

LIVE_SCHEMA = "aurora.cinder-live.v1"
LIMIT_MS = 180_000
WAIT_MS = 11_000
STEPS = (
    *ROWS[:3],
    ("Gift", ROWS[3][1]),
    ("Point", ("Glove", "Wand")),
    ("Track", ("Crosshair", "Diamond")),
    ("Frame", ("Two corners", "Four corners")),
    ("Aim", ("Smart arrow", "Arc arrow")),
    ("Ink", ("Highlight", "Underline")),
    ("Fly", ("Orbit", "Triangle")),
    ("Light", ("Cheer", "Wink")),
)
BUTTONS = ((374, 461, 641, 527), (659, 461, 926, 527))
REQUEST = (
    "Direct the last ferry with Cinder. Only on the visible Cinder Live card, "
    "each time READY appears click ONE of the two blue buttons. Pick creatively. "
    "Wait for the next READY, about 11 seconds. Do all 11 rounds. "
    "Stop on DONE, timeout, trouble or hidden card. No other clicks, typing or scrolling."
)


def live_presets(data):
    """Extract exactly four fixed presets. Never play events or prompt text from disk."""
    items = data.get("events")
    require(
        data.get("schema") == LIVE_SCHEMA
        and data.get("complete") is True
        and type(items) is list
        and len(items) == len(STEPS)
        and type(data.get("duration_ms")) is int
        and 0 <= data["duration_ms"] <= LIMIT_MS + 1000,
        "Expected a completed live set.",
    )
    prior = -WAIT_MS
    for event, (_, names) in zip(items, STEPS):
        require(
            type(event) is dict
            and type(event.get("ms")) is int
            and prior + WAIT_MS <= event["ms"] <= data["duration_ms"]
            and event["ms"] < LIMIT_MS
            and event.get("choice") in names,
            "Unexpected live selection.",
        )
        prior = event["ms"]
    return choices([item["choice"] for item in items[:4]])


def cues(step, side):
    """Named combinations, offered to the existing duplicate-checked mailbox one cue at a time."""
    label = STEPS[step][1][side]
    if step == 0:
        return (
            "Hi! I’m Cinder the owl, one of Aurora’s Little Buddies.\n\n"
            f"You picked {label}. Let’s guide the last ferry home!",
            [
                ("face_set", "happy"),
                ("move", "hop", 700),
                ("glove", 394, 328, "wave", "Gold", 75, 70, 3, 0),
            ],
        )
    if step == 1:
        flight = (
            ("move", "figure8", 490, 395, 118, 3700)
            if side
            else ("move", "swoop", 719, 425, 3200, -115, 10, 41)
        )
        return (
            "Watch me fly. My eyes will stay on the star.\n\n"
            "My wings move, but my gaze has its own target.",
            [("face_set", "curious"), ("look_at", 644, 239), flight],
        )
    if step == 2:
        return (
            "A pulse over the lantern. Did you see the tap?\n\n"
            "That’s my glove drawing a hint. It never clicks the lighthouse.",
            [
                ("face_set", "surprised"),
                ("point_at", 852, 333),
                ("pulse", 852, 333, label.lower(), "Gold", 85, 85, 3, 0),
                ("glove", 845, 351, "tap", "Mint", 83, 91, 3, 39),
            ],
        )
    if step == 3:
        art = (
            ("cloud", 603, 392, "fireflies", "Rainbow", 111, 82, 3, 0)
            if side
            else (
                "shape",
                json.dumps(
                    dict(
                        kind="heart", points=[500, 220, 702, 547], width=7, color="Pink", motion="draw"
                    )
                ),
            )
        )
        return (
            "A little surprise for the crew!\n\n"
            "The drawing has its own lifetime. The harbor stays just as it was.",
            [("face_set", "love"), ("look_at", 610, 370), art, ("move", "bob", 1200)],
        )
    if step == 4:
        return (
            "Can you find the star above the harbor?\n\n"
            f"I chose a {label.lower()} to show you. Look just beyond the tip.",
            [
                ("face_set", "focused"),
                ("point_at", 644, 239),
                (
                    "pointer" if side else "glove",
                    618,
                    267,
                    "wand" if side else "stick",
                    "Mint",
                    76,
                    75,
                    3,
                    27,
                ),
            ],
        )
    if step == 5:
        return (
            "Follow that moving light. Here it goes!\n\n"
            "See my eyes tracking it as it crosses the sky?",
            [
                ("scope", 316, 231, "diamond" if side else "cross", "Sky", 49, 80, 2, 0, 777, 391),
                ("look_at", "s6_0"),
                ("face_set", "curious"),
                ("move", "hover", 14, 8, 3, 4, 3900),
            ],
        )
    if step == 6:
        shape = dict(
            kind="corners" if side else "brackets",
            points=[794, 233, 921, 562],
            padding=9,
            width=5,
            color="Sky",
            motion="breathe",
            size=42,
        )
        return (
            "Here’s our lighthouse. Notice the corners around it.\n\n"
            "They leave the middle open, so you can see the whole tower.",
            [("shape", json.dumps(shape)), ("point_at", 852, 333), ("face_set", "happy")],
        )
    if step == 7:
        arrow = (
            ("arc_arrow", 569, 412, 806, 335, "Gold", 7)
            if side
            else ("smart_arrow", "rect", 820, 290, 880, 376, 0, 13, 211, "Gold", 7)
        )
        return (
            "My arrow points to the lantern at the top.\n\n"
            "I’ve left a little space so the tip won’t cover it.",
            [arrow, ("point_at", 852, 333), ("face_set", "wink")],
        )
    if step == 8:
        return (
            "The ferry is almost here. Keep an eye on its deck.\n\n"
            "This temporary mark lives on a separate layer.",
            [
                (
                    ("highlighter", 449, 631, 547, 631, "Gold", 10)
                    if not side
                    else ("underline", 449, 688, 547, 688)
                ),
                ("look_at", 500, 626),
                ("face_set", "focused"),
                ("move", "jostle", 640),
            ],
        )
    if step == 9:
        return (
            f"One last flight! You chose {label}.\n\n"
            "Watch how I keep looking inward as I swing around the light.",
            [
                ("scope", 525, 382, "orbit", "Mint", 47, 70, 2, 0),
                ("look_at", "s10_0"),
                ("move", "triangle" if side else "orbit", "s10_0", 116, 3350),
            ],
        )
    return (
        "Light! The ferry is home.\n\nThanks for flying with me!",
        [
            ("face_set", label.lower()),
            ("point_at", 852, 333),
            ("move", "hop", 750),
            ("cloud", 745, 325, "fireflies", "Gold", 109, 76, 3, 0),
        ],
    )


class LiveTour:
    def __init__(self):
        self.ms = -1
        self.board = MarkupBoard(clock=self.clock, wall=self.clock, continuous=True)
        self.board.character = "Cinder owl"
        self.board.place(184, 443)
        self.board.show_character(True)
        self.mail = CueMailbox(clock=self.clock)
        self.speech = SpeechMailbox(clock=self.clock)
        self.board.arm(self.mail.snapshot())
        self.ms = 0
        self.events = []
        self.rejected = 0
        self.tokens = set()
        self.displayed = None
        self.ack = self.ended = self.reason = None
        self.bubble = Bubble(
            "Welcome to Cinder Live. Each blue choice runs a tool on this canvas.",
            Reading(rate=21),
            clock=self.clock,
        )

    def clock(self):
        return self.ms / 1000

    @property
    def complete(self):
        return len(self.events) == len(STEPS)

    @property
    def ready_at(self):
        return self.events[-1]["ms"] + WAIT_MS if self.events else 0

    def ready(self, ms):
        return (
            self.ended is None
            and self.ack is None
            and not self.complete
            and self.ready_at <= ms < LIMIT_MS
        )

    def tick(self, ms, cancelled=False):
        require(type(ms) is int and ms >= self.ms, "Invalid performance time.")
        self.ms = ms
        if self.ended is not None:
            return False
        if cancelled:
            self.reason = "local exit"
        elif self.ack is not None and not self.complete:
            self.reason = "interrupted"
        elif self.complete and ms >= self.events[-1]["ms"] + 6700:
            self.reason = "complete"
        elif ms >= LIMIT_MS:
            self.reason = "time limit"
        else:
            return True
        self.ended = ms
        self.board.close()
        return False

    def confirm(self, ms):
        if not self.tick(ms) or self.ack is not None:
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
        i = len(self.events)
        if self.ready(ms) and self.displayed == i:
            for side, (a, b, c, d) in enumerate(BUTTONS):
                if a <= x < c and b <= y < d:
                    self.displayed = None
                    self.play(i, side)
                    return
        self.rejected += 1

    def play(self, i, side):
        """The event loop calls this only for a fresh click on a displayed choice."""
        require(i == len(self.events) and self.ready(self.ms) and side in (0, 1), "Stale choice.")
        line, actions = cues(i, side)
        entries = []
        for j, action in enumerate(actions):
            key = f"s{i+1}_{j}"
            result = self.mail.offer([key, *action])
            require(not result["duplicate"], "Repeated cue.")
            extended = action[0] not in ("face_set", "move") or (
                action[0] == "move" and action[1] in ("orbit", "figure8", "triangle")
            )
            until = 10600 if extended else None
            require(self.board.consume(self.mail.snapshot(), hold_ms=until) == 1, "Cue unavailable.")
            entries.append(dict(id=key, action=action[0], sequence=result["sequence"]))
        speech = self.speech.offer([f"say{i+1}", "say", line, ""])
        require(not speech["duplicate"], "Repeated speech.")
        self.bubble = Bubble(line, Reading(rate=19, hold=1.8), clock=self.clock)
        self.events.append(dict(choice=STEPS[i][1][side], ms=self.ms, cues=entries))

    def reminder(self, ms):
        if self.complete or ms >= LIMIT_MS - 3000:
            return "Use Skydive Stop now   ·   Check mute", AMBER
        return f"GO   ·   Stop on DONE or trouble   ·   {mmss(LIMIT_MS-ms)}", AQUA

    def result(self):
        return dict(
            schema=LIVE_SCHEMA,
            events=self.events,
            complete=self.complete,
            duration_ms=self.ended,
            end_reason=self.reason,
            operator_ack_ms=self.ack,
            refused=self.rejected,
            screen_reads=0,
            audio_capture=False,
            provider_status="unknown",
        )

    def frame(self, ms):
        self.bubble.advance()
        t = ms / 1000
        sky = self.events[0]["choice"] if self.events else "Moonrise"
        x = round(327 + 313 * ease(t / 65))
        c = Harbor(sky, t, lit=self.complete, boat=(x, 474 + 4 * math.sin(2 * t)))
        marks = self.board.marks()
        c.ink(marks, t)
        pos, pose = self.board.character_frame(SIZE)
        c.actor((pos[0] * 1.28, pos[1] * 0.72), pose, t, 181)
        pic = c.image.resize((960, 540), Image.Resampling.BILINEAR)
        d = ImageDraw.Draw(pic)

        def label(x, y, text, size, color=WHITE, anchor="lm", style=BOLD):
            d.text((x, y), text, font=font(size, style), fill=color, anchor=anchor)

        d.rectangle((0, 0, 960, 52), "#060f22")
        star(d, 35, 26, 11, AQUA, 4)
        label(58, 26, "CINDER LIVE", 19, AQUA)
        label(208, 26, "THE LAST FERRY", 16, DIM, style=MONO)
        name = self.events[-1]["choice"] if self.events else "Waiting for a choice"
        label(718, 26, name, 18, WHITE, "rm")
        label(929, 26, "REC   " + mmss(LIMIT_MS - ms), 18, AMBER, "rm", MONO)
        d.rounded_rectangle((23, 383, 936, 447), radius=15, fill="#0c1c34", outline="#459ca2", width=2)
        anchor = max(52, min(905, round(pos[0] * 0.96)))
        d.polygon([(anchor - 11, 384), (anchor + 11, 384), (anchor, 371)], fill="#459ca2")
        label(48, 414, "Cinder", 20, AQUA)
        lines = wrap(self.bubble.text, 737, 20)
        for j, line in enumerate(lines):
            label(142, 415 + 25 * j - 12 * (len(lines) - 1), line, 20)
        if not self.bubble.done:
            d.polygon([(900, 407), (913, 415), (900, 423)], fill=BLUE)
        i = len(self.events)
        if self.complete:
            label(32, 492, "DONE    /    All 11 choices played", 24, AQUA)
            label(926, 492, "Stop Skydive now", 24, AMBER, "rm")
        else:
            ready = self.ready(ms)
            title, pair = STEPS[i]
            status = "READY" if ready else "WAIT   " + mmss(self.ready_at - ms)
            label(34, 477, status, 21, AQUA if ready else AMBER)
            label(34, 508, f"{i+1:02} / {len(STEPS)}    {title}", 20, DIM)
            for box, name in zip(BUTTONS, pair):
                d.rounded_rectangle(
                    box,
                    14,
                    fill="#125caf" if ready else "#192c44",
                    outline=AQUA if ready else "#38506b",
                    width=2,
                )
                label((box[0] + box[2]) // 2, 493, name, 23, WHITE if ready else DIM, "mm")
        return pic


class Capture:
    """Lossless source frames stamped after each Tk paint. A new file per completed display."""

    def __init__(self, work, session):
        self.work = work
        self.session = session
        self.frames = []

    def painted(self, ms, picture, shown):
        require(
            shown >= ms
            and (not self.frames or shown > self.frames[-1])
            and picture.mode == "RGB"
            and picture.size == (960, 540)
            and len(self.frames) < 4100,
            "Invalid live frame.",
        )
        file = self.work / f"card{len(self.frames):04d}.png"
        with file.open("xb") as out:
            picture.save(out, format="PNG", compress_level=1)
        self.frames.append(shown)
        if self.session.ready(ms):
            self.session.displayed = len(self.session.events)

    def encode(self, media, duration_ms):
        require(self.frames, "Nothing was displayed.")
        times = [0, *self.frames[1:]]
        end = max(duration_ms, times[-1] + 1)
        # File names are generated internally. Retain every displayed interval,
        # including setup, waits, rejected presses, stalls and the end state.
        with (self.work / "frames.ffconcat").open("x", encoding="ascii", newline="\n") as f:
            f.write("ffconcat version 1.0\n")
            for n, (a, b) in enumerate(zip(times, times[1:] + [end])):
                f.write(f"file card{n:04d}.png\noption framerate 1000\nduration {(b-a)/1000:.3f}\n")
            f.write(f"file card{n:04d}.png\noption framerate 1000\n")
        dest = self.work / "canvas.mp4"
        media.run(
            "-protocol_whitelist",
            "file",
            "-safe",
            0,
            "-f",
            "concat",
            "-i",
            self.work / "frames.ffconcat",
            "-map",
            "0:v",
            "-an",
            "-map_metadata",
            -1,
            "-c:v",
            "libx264",
            "-threads",
            3,
            "-crf",
            15,
            "-preset",
            "veryfast",
            "-fps_mode",
            "vfr",
            "-enc_time_base",
            "1:1000",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            dest,
        )
        info = json.loads(
            media.run(
                "-protocol_whitelist",
                "file",
                "-show_entries",
                "stream=codec_type,width,height,nb_frames,duration",
                "-of",
                "json",
                dest,
                probe=True,
            )
        )["streams"]
        require(
            len(info) == 1
            and info[0]["codec_type"] == "video"
            and (info[0]["width"], info[0]["height"]) == (960, 540)
            and int(info[0]["nb_frames"]) == len(times) + 1
            and abs(float(info[0]["duration"]) - end / 1000) < 0.08,
            "Live movie timing check failed.",
        )
        return dest


def record(destination):
    try:
        dest = fresh_file(destination, ".mp4")
        receipt = fresh_file(dest.with_suffix(".json"), ".json")
        require(shutil.disk_usage(dest.parent).free > 3_000_000_000, "Free 3 GB for the live capture.")
        with tempfile.TemporaryDirectory(prefix="cinder-live-", dir=dest.parent) as folder:
            work = Path(folder)
            media = LocalMedia(work)
            actor = LiveTour()
            capture = Capture(work, actor)
            try:
                with owned_panel("Cinder Live · Setup", windowed=True) as panel:
                    prepare(
                        panel,
                        "Cinder Live   /   Silent canvas recording",
                        REQUEST,
                        "Keep this card visible. Use Skydive Stop on DONE, trouble or timeout.",
                        seconds=LIMIT_MS // 1000,
                        windowed=True,
                    )
                    result = present(panel, actor, recorder=capture.painted)
            finally:
                actor.board.close()
            try:
                movie = capture.encode(media, result["duration_ms"])
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                # A one-off performance cannot be repeated after an encoder failure.
                if capture.frames:
                    recovery = dest.with_suffix(".frames.zip")
                    with zipfile.ZipFile(recovery, "x") as z:
                        for index in range(len(capture.frames)):
                            file = work / f"card{index:04d}.png"
                            z.write(file, file.name)
                        z.writestr("frames.json", json.dumps(dict(ms=capture.frames, take=result)))
                    raise RuntimeError(
                        "Encoder stopped. Original frames are in the adjacent .frames.zip."
                    )
                raise
            result.update(
                frame_count=len(capture.frames),
                first_paint_ms=capture.frames[0],
                capture="All presented canvas frames from GO. Original elapsed time.",
                sha256=hashlib.sha256(movie.read_bytes()).hexdigest(),
                jobs=media.jobs,
            )
            # Exclusive opens also work on volumes without hard links.
            out = work / "receipt.json"
            out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
            for src, target in ((movie, dest), (out, receipt)):
                with src.open("rb") as inp, target.open("xb") as ofp:
                    shutil.copyfileobj(inp, ofp)
            print(json.dumps(result), flush=True)
            return 0 if result["complete"] else 2
    except (ValueError, OSError, RuntimeError, tk.TclError, subprocess.SubprocessError) as exc:
        print(
            json.dumps(dict(status="stopped", reason=str(exc), provider_status="unknown")), flush=True
        )
        return 2
