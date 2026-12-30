"""A supervised director chooses four local presets. No provider, capture or input hooks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tkinter as tk

from PIL import Image, ImageDraw

from aurora_buddy_overlay_scene import ICE, MINT, WHITE, _text
from aurora_buddy_playback import require
from aurora_buddy_speech import read_object
from aurora_buddy_stage import AMBER, DARK, LIMIT, owned_panel, prepare, present

SCHEMA = "aurora.cinder-tour.v1"
ROWS = (
    ("Sky", ("Moonrise", "Sunset")),
    ("Flight", ("Swoop", "Figure 8")),
    ("Signal", ("Ripple", "Radar")),
    ("Finale", ("Heart", "Fireflies")),
)
DEFAULTS = tuple(pair[0] for _, pair in ROWS)
REQUEST = (
    "Direct Cinder the owl's night ferry story. On the visible Cinder Director card only, "
    "choose a sky, flight path, signal and finale that work together. "
    "Click one button in each row, top to bottom, once. Click Save tour once, then stop. "
    "If the card disappears or anything goes wrong, stop. No typing, scrolling or other clicks."
)


def fresh_file(path, suffix):
    path = Path(path).absolute()
    require(
        path.suffix.lower() == suffix
        and not path.drive.startswith("\\")
        and ":" not in path.name
        and path.resolve() == path
        and path.parent.is_dir()
        and not os.path.lexists(path),
        f"Choose a new local {suffix} destination.",
    )
    return path


def choices(items):
    require(
        type(items) in (tuple, list)
        and len(items) == len(ROWS)
        and all(type(v) is str and v in pair for v, (_, pair) in zip(items, ROWS)),
        "Choose one known preset in each row.",
    )
    return tuple(items)


def load_take(path):
    """Replays can select only existing art. No paths, captions or actions from the document."""
    path = Path(path).absolute()
    require(
        path.suffix.lower() == ".json"
        and not path.drive.startswith("\\")
        and ":" not in path.name
        and path == path.resolve()
        and path.is_file(),
        "Select a local tour receipt.",
    )
    with path.open("rb") as fp:
        data = read_object(fp.read(8193).decode("utf8"))
    from aurora_buddy_live_tour import LIVE_SCHEMA, live_presets

    if data.get("schema") == LIVE_SCHEMA:
        return live_presets(data)
    require(
        set(data) == set(Director().result()) and data["schema"] == SCHEMA and data["complete"] is True,
        "The director did not save a complete tour.",
    )
    ticks = data["accepted_ms"]
    require(
        type(ticks) is list
        and len(ticks) == len(ROWS) + 1
        and all(type(t) is int and 0 <= t < LIMIT for t in ticks)
        and sorted(ticks) == ticks
        and type(data["duration_ms"]) is int
        and ticks[-1] <= data["duration_ms"],
        "Invalid tour timing.",
    )
    return choices(data["choices"])


def options():
    for i, (_, pair) in enumerate(ROWS):
        for j, label in enumerate(pair):
            x, y = 270 + j * 308, 123 + i * 77
            yield i, label, (x, y, x + 288, y + 62)
    yield len(ROWS), "Save tour", (270, 445, 866, 517)


class Director:
    def __init__(self):
        self.selected = []
        self.times = []
        self.rejected = 0
        self.tokens = set()
        self.last = 0
        self.ended = self.ack = None

    @property
    def complete(self):
        return len(self.times) == len(ROWS) + 1

    def tick(self, ms, cancelled=False):
        require(type(ms) is int and ms >= self.last, "Invalid tour time.")
        self.last = ms
        if self.ended is None:
            deadline = self.times[-1] if self.complete else LIMIT
            if cancelled or self.ack is not None or ms >= deadline + 12000:
                self.ended = ms
        return self.ended is None

    def press(self, ms, x, y, token):
        if not self.tick(ms) or token in self.tokens:
            return
        if len(self.tokens) >= 128:
            self.tick(ms, True)
            return
        self.tokens.add(token)
        if ms < LIMIT and not self.complete:
            for i, label, (a, b, c, d) in options():
                if i == len(self.times) and a <= x < c and b <= y < d:
                    if i < len(ROWS):
                        self.selected.append(label)
                    self.times.append(ms)
                    return
        self.rejected += 1

    def confirm(self, ms):
        if not self.tick(ms):
            return False
        self.ack = ms
        self.tick(ms)
        return True

    def result(self):
        return dict(
            schema=SCHEMA,
            choices=self.selected.copy(),
            accepted_ms=self.times.copy(),
            complete=self.complete,
            duration_ms=self.ended,
            operator_ack_ms=self.ack,
            refused=self.rejected,
            screen_reads=0,
            audio_capture=False,
            provider_status="unknown",
        )

    def reminder(self, ms):
        if self.complete or ms >= LIMIT - 3000:
            return "Use Skydive Stop now   ·   Confirm below", AMBER
        return f"GO   ·   Stop on Save tour or trouble   ·   {(LIMIT-ms+999)//1000} s left", MINT

    def frame(self, ms):
        pic = Image.new("RGB", (960, 540), DARK)
        d = ImageDraw.Draw(pic)
        _text(d, 64, 35, "A U R O R A     /     L I T T L E   B U D D Y", 16, MINT, True)
        _text(d, 64, 80, "Cinder Director", 35, WHITE, True)
        _text(d, 867, 77, "The last ferry    /    3 min 36 s", 19, ICE, False, "rm")
        for i, (title, _) in enumerate(ROWS):
            _text(d, 65, 154 + i * 77, f"0{i+1}    {title}", 23, WHITE, True)
        for i, label, (a, b, c, e) in options():
            active = i == len(self.times) and ms < LIMIT and self.ended is None
            done = i < len(self.times) and (i == len(ROWS) or self.selected[i] == label)
            d.rounded_rectangle(
                (a, b, c, e),
                13,
                fill="#1256a3" if active else "#114440" if done else "#13243b",
                outline=MINT if active or done else "#385170",
                width=2,
            )
            if done:
                d.ellipse((a + 13, (b + e) // 2 - 5, a + 23, (b + e) // 2 + 5), fill=MINT)
            if i == len(ROWS) and self.complete:
                label = "Saved   ·   Stop Skydive now"
            _text(
                d, (a + c) // 2, (b + e) // 2, label, 23, WHITE if active or done else ICE, True, "mm"
            )
        return pic


def direct(destination):
    try:
        path = fresh_file(destination, ".json")
        with owned_panel("Cinder Director") as panel:
            prepare(
                panel,
                "Cinder Director   /   The last ferry",
                REQUEST,
                "Stop Skydive on Save tour, trouble or timeout. Then confirm on the card.",
            )
            result = present(panel, Director())
        with path.open("x", encoding="utf8", newline="\n") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
        print(json.dumps(result), flush=True)
        return 0 if result["complete"] else 2
    except (OSError, ValueError, RuntimeError, tk.TclError) as exc:
        print(
            json.dumps(dict(status="stopped", reason=str(exc), provider_status="unknown")), flush=True
        )
        return 2
