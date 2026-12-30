"""Render an offline correction and check the decoded picture independently of cue receipts."""

from __future__ import annotations

from functools import lru_cache
import math

import numpy as np
from PIL import Image, ImageDraw

from aurora_avatar_raster import render_overlay
from aurora_buddy_card import COUNT, FPS, HEIGHT, WIDTH, progress
from aurora_buddy_correction import CHANGE, LATE, QUEUE, STALE, START, STOP, buttons, rehearse
from aurora_buddy_playback import FRAME_BYTES, require
from aurora_buddy_visual_scene import _star, _text

MINT = "#63f3cd"
ICE = "#93d5ff"
GOLD = "#ffd585"
WHITE = "#f2f7ff"
SOFT = "#abc3df"
PURPLE = "#cebbff"


@lru_cache(maxsize=1)
def _base():
    """A fictional board. The backdrop is separate from the transient Buddy layer."""
    y, x = np.ogrid[:HEIGHT, :WIDTH]
    blue = np.exp(-((x - 740) ** 2 + (y - 105) ** 2) / 168000)
    teal = np.exp(-((x - 135) ** 2 + (y - 365) ** 2) / 55000)
    color = np.array([7, 16, 33]) + blue[:, :, None] * [15, 19, 43] + teal[:, :, None] * [2, 23, 28]
    image = Image.fromarray(color.astype(np.uint8))
    d = ImageDraw.Draw(image)
    _star(d, 53, 37, 11, MINT)
    _text(d, 75, 37, "A U R O R A    /    L I T T L E   B U D D Y", 13, MINT, True)
    _text(d, 915, 37, "Offline rehearsal", 16, SOFT, False, "rm")
    d.rounded_rectangle((40, 132, 920, 347), radius=24, fill="#102440", outline="#294262", width=2)
    for i in range(57, 910, 24):
        for j in range(151, 340, 24):
            d.ellipse((i, j, i + 1, j + 1), fill="#254365")
    for u, v, r in ((74, 178, 4), (159, 307, 4), (189, 204, 3), (616, 174, 5), (847, 321, 3)):
        _star(d, u, v, r, "#6f91b7")
    d.line((44, 407, 916, 407), fill="#2a405c")
    for u, label in zip(
        (44, 274, 508, 748), ("Current target", "Stale cues skipped", "Waiting to run", "Cancelled by Stop")
    ):
        _text(d, u, 430, label, 15, SOFT)
    d.rounded_rectangle((44, 495, 916, 501), radius=3, fill="#344b65")
    return image


def _stage(index):
    if index < START:
        return "Point to Review.", "Ready", "Two similar labels. Both buttons stay visible.", ICE
    if index < CHANGE:
        return "Point to Review.", "Following", "Cinder points to the button on the right.", MINT
    if index < STALE:
        return (
            "Actually, I meant Preview.",
            "Corrected",
            "The old guide clears. The new one follows Preview as it moves.",
            MINT,
        )
    if index < QUEUE:
        return (
            "Two old instructions arrive.",
            "Skipped",
            "Neither can move the guide back or erase the new selection.",
            GOLD,
        )
    if index < STOP:
        return (
            "Two more cues are waiting.",
            "Queued",
            "A marker and a speech cue are due at 10 seconds.",
            PURPLE,
        )
    if index < LATE:
        return (
            "Stop Little Buddy.",
            "Stopped",
            "Both pending cues are cancelled. The practice card stays visible.",
            GOLD,
        )
    return (
        "The cues were due at 10 seconds.",
        "Stopped",
        "No marker or speech returns. Both buttons are still clear.",
        GOLD,
    )


def render(index, board, state):
    """Render only the current card, using status for the four live readouts."""
    image = _base().copy()
    d = ImageDraw.Draw(image)
    title, phase, caption, tint = _stage(index)
    _text(d, 43, 87, title, 35, WHITE, True)
    _text(d, 915, 89, f"{index/FPS:05.2f}   /   12 s", 16, ICE, True, "rm")
    for item in buttons(index):
        a, b, c, e = item.bounds.xyxy
        d.rounded_rectangle((a, b + 5, c, e + 5), radius=17, fill="#0a1930")
        d.rounded_rectangle((a, b, c, e), radius=17, fill="#1664bd", outline="#67acff", width=2)
        _text(d, (a + c) // 2, (b + e) // 2 - 2, item.object_id.title(), 27, "#ffffff", True, "mm")
    d.ellipse((45, 371, 55, 381), fill=tint)
    _text(d, 68, 375, phase, 20, tint, True)
    _text(d, 209, 376, caption, 17, WHITE)
    values = (
        next(iter(state["targets"]), "None").title(),
        state["skipped_stale"],
        state["pending"],
        state["cancelled_at_stop"],
    )
    for u, value, ink in zip((44, 274, 508, 748), values, (MINT, GOLD, PURPLE, ICE)):
        _text(d, u, 462, str(value), 22, ink if value and value != "None" else WHITE, True)
    d.rounded_rectangle((44, 495, progress(index), 501), radius=3, fill=MINT)
    return render_overlay(board, (WIDTH, HEIGHT), background=image).convert("RGB")


def render_take(raw):
    """Render a bounded raw stream owned by the ordinary local recorder."""
    with raw.open("xb") as out:

        def write(index, board, state):
            out.write(render(index, board, state).tobytes())

        return rehearse(on_frame=write)


def inspect_correction(rgb, index):
    """Look for the expected guide and reject a second guide in the opposite lane."""

    def expect(ok, reason):
        require(ok, f"Correction frame {index+1} · {reason}")

    expect(rgb.shape == (HEIGHT, WIDTH, 3), "wrong size")
    r, g, b = rgb[498, 42:920].T
    marker = np.flatnonzero((r < 165) & (g > 175) & (b > 145)) + 42
    expect(marker.size and abs(int(marker[-1]) - progress(index)) <= 2, "wrong progress")
    moving = 248
    if 80 < index < 160:
        moving -= round(44 * math.sin(math.pi * (index - 80) / 80))
    widths = []
    for x, y, active in ((330, moving, CHANGE <= index < STOP), (677, 248, START <= index < CHANGE)):
        # Test the blue face, the white label and the space in front of it.
        r, g, b = rgb[140:336, x + 22].T
        body = np.flatnonzero((r < 78) & (g > 65) & (g < 157) & (b > 150)) + 140
        expect(71 <= body.size <= 81 and abs(float(np.median(body)) - y) < 2, "button missing or moved")
        white = np.all(rgb[y - 22 : y + 22, x + 20 : x + 178] > 190, axis=2)
        _, cols = np.where(white)
        expect(len(cols) > 250, "label missing")
        widths.append(int(cols.max() - cols.min()))
        r, g, b = np.moveaxis(rgb[145:333, x - 121 : x], 2, 0)
        ay, ax = np.where((r > 195) & (g > 150) & (b < 145))
        if active:
            expect(
                len(ax) > 210 and ax.max() - ax.min() > 70 and 21 <= 121 - int(ax.max()) <= 31,
                "arrow missing or incorrectly spaced",
            )
            expect(
                abs(float(np.median(ay)) + 145 - y) <= 2 and np.max(abs(ay + 145 - y)) <= 12,
                "arrow lost its target",
            )
        else:
            expect(not len(ax), "unexpected arrow")
        for cx in (x - 9, x + 207):
            for cy in (y - 48, y + 48):
                r, g, b = np.moveaxis(rgb[cy - 9 : cy + 10, cx - 9 : cx + 10], 2, 0)
                n = int(((r < 143) & (g > 165) & (b > 201)).sum())
                expect(n > 20 if active else n == 0, "unexpected corner state")
    expect(widths[0] > widths[1], "labels are indistinguishable or reversed")
    r, g, b = np.moveaxis(rgb[170:313, 53:180], 2, 0)
    owl = int(((r > 190) & (g > 100) & (g < 235) & (b < 140)).sum())
    expect(owl > 85 if START <= index < STOP else owl == 0, "unexpected Cinder state")
    # H.264 can tint a few edge pixels of a white zero. Check a visible digit
    # and its median chroma, independently of its brightness after encoding.
    for x, color, enabled in (
        (274, GOLD, index >= STALE),
        (508, PURPLE, START <= index < STALE or QUEUE <= index < STOP),
        (748, ICE, index >= STOP),
    ):
        ref = np.array(list(bytes.fromhex((color if enabled else WHITE)[1:])), dtype=np.int16)
        pixels = rgb[448:481, x - 2 : x + 22].astype(np.int16)
        digit = pixels[pixels.max(axis=2) > 170]
        expect(len(digit) >= 25, "missing cue counter")
        tone = np.median(digit, axis=0)
        expect(np.max(np.abs((tone - tone.max()) - (ref - ref.max()))) < 30, "wrong cue counter")
    return int(marker[-1])


def verify_take(path):
    """Inspect every decoded RGB frame, including the full tail beyond the due time."""
    baseline = None
    previous = -1
    worst = 0.0
    with path.open("rb") as stream:
        for i in range(COUNT):
            raw = stream.read(FRAME_BYTES)
            require(len(raw) == FRAME_BYTES, "Truncated correction stream.")
            rgb = np.frombuffer(raw, dtype=np.uint8).reshape(HEIGHT, WIDTH, 3)
            marker = inspect_correction(rgb, i)
            require(marker > previous, "Repeated or reordered correction frame.")
            previous = marker
            if i == 0:
                baseline = rgb[132:348, 40:921].astype(np.int16)
            if i < START or i >= STOP:
                diff = np.abs(rgb[132:348, 40:921].astype(np.int16) - baseline)
                worst = max(worst, float(np.mean(diff)))
                require(
                    worst < 1.5 and int((diff.max(axis=2) > 55).sum()) < 24,
                    f"Correction frame {i+1} · Stray ink on the clear stage.",
                )
        require(not stream.read(1), "Unexpected trailing frames.")
    return dict(
        decoded_frames=COUNT,
        clock_markers=COUNT,
        review_frames=CHANGE - START,
        preview_frames=STOP - CHANGE,
        first_corrected_frame=CHANGE + 1,
        first_clear_frame=STOP + 1,
        clean_tail_frames=COUNT - STOP,
        frames_after_pending_deadline=COUNT - LATE,
        max_clear_stage_error=round(worst, 4),
    )
