"""The fictional card, source admission and an independent red-marker playback check."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw

from aurora_avatar_raster import render_overlay
from aurora_buddy_card import COUNT, FPS, WIDTH, HEIGHT, SHOW, RETIRE, HIDE, progress, target_y
from aurora_buddy_overlay_marker import OFFSET, RED, marker
from aurora_buddy_visual_scene import _star, _text

MINT = "#63f3cd"
WHITE = "#f2f7ff"
ICE = "#acc7df"


@lru_cache(maxsize=1)
def _plate():
    y, x = np.ogrid[:HEIGHT, :WIDTH]
    glow = np.exp(-((x - 700) ** 2 + (y - 190) ** 2) / 190000)
    color = np.array((7, 16, 34)) + glow[:, :, None] * [14, 22, 48]
    im = Image.fromarray(color.astype(np.uint8))
    d = ImageDraw.Draw(im)
    _star(d, 58, 42, 11, MINT)
    _text(d, 83, 42, "A U R O R A    /    L I T T L E   B U D D Y", 14, MINT, True)
    _text(d, 46, 102, "Lantern Night", 40, WHITE, True)
    d.rounded_rectangle((40, 146, 920, 405), 22, fill="#112540", outline="#2e4865", width=2)
    for i in range(60, 906, 26):
        for j in range(162, 401, 26):
            d.ellipse((i, j, i + 1, j + 1), fill="#294267")
    for u, v in ((83, 190), (204, 377), (611, 172), (827, 374), (890, 203)):
        _star(d, u, v, 4, "#718ea9")
    d.rounded_rectangle((45, 494, 914, 500), radius=3, fill="#293e5a")
    return im


def controls(im, y):
    d = ImageDraw.Draw(im)
    for x, mid, name in ((300, 278, "Preview"), (676, y, "Review")):
        d.rounded_rectangle((x, mid - 36, x + 190, mid + 44), 17, fill="#08182e")
        d.rounded_rectangle(
            (x, mid - 40, x + 190, mid + 40), 17, fill="#1769c7", outline="#64a5eb", width=2
        )
        _text(d, x + 95, mid - 1, name, 28, "#ffffff", True, "mm")


def card(index, board):
    """Only Buddy and the blue targets are drawn into this client. Never draw the external arrow."""
    im = _plate().copy()
    controls(im, target_y(index))
    d = ImageDraw.Draw(im)
    _text(d, 914, 42, "Local source check    /    Esc to cancel", 16, ICE, False, "rm")
    _text(d, 914, 104, f"{index/FPS:05.2f}   /   12 s", 17, ICE, True, "rm")
    if index < SHOW:
        text = "One card. Two windows. No microphone, desktop audio or Skydive."
    elif index < RETIRE:
        text = "Cinder follows Review. The gold arrow belongs to Little Buddy."
    elif index < HIDE:
        text = "The red arrow comes from a separate test process."
    else:
        text = "Both guides are gone. The card stays visible."
    d.ellipse((48, 445, 58, 455), fill=MINT)
    _text(d, 76, 449, text, 20, WHITE)
    d.rounded_rectangle((45, 494, progress(index), 500), radius=3, fill=MINT)
    if SHOW <= index < HIDE:
        return render_overlay(board, (WIDTH, HEIGHT), background=im).convert("RGB")
    return im


def reference(base, external):
    """Expected pixels for equality checking only. Never use this image as the recording."""
    if base.mode != "RGB" or base.size != (WIDTH, HEIGHT):
        raise ValueError("A full opaque RGB card is required.")
    if not external:
        return base.tobytes()
    expected = base.copy()
    icon = marker()
    expected.paste(
        icon, OFFSET, icon.getchannel("R").point([255 if n == RED[0] else 0 for n in range(256)])
    )
    return expected.tobytes()


def check_marker(rgb, index):
    """Independently verify a red shaft and head in the encoded picture and absence outside its interval."""
    r, g, b = np.moveaxis(rgb[239:319, 528:660], 2, 0)
    dy, dx = np.where((r > 200) & (g < 112) & (b < 110))
    if RETIRE <= index < HIDE:
        ok = (
            len(dx) > 850
            and 10 <= dx.min() <= 18
            and 116 <= dx.max() <= 126
            and abs(float(np.median(dy)) + 239 - 278) < 2
            and dy.max() - dy.min() >= 30
            and int((dx < 82).sum()) > 315
            and int((dx > 98).sum()) > 180
        )
    else:
        ok = len(dx) == 0
    if not ok:
        raise ValueError(f"Frame {index+1} · missing or unexpected external marker")
