"""Render Little Buddy's contained flow demo from real timed Live Ink commands. No screen access."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PIL import Image, ImageDraw
import numpy as np
from aurora_buddy_live_ink import LiveInk
from aurora_buddy_ink_render import InkPainter, ASSETS
from aurora_buddy_lesson import font, MONO, BOLD, WHITE, AQUA, AMBER, DIM

SIZE = 1280, 720
FPS = 24
SECONDS = 18
SKY = "#87d8ff"
NAVY = "#0b1832"
ROWS = [
    (238, "01", "Stream", "Direction", AQUA),
    (396, "02", "Particles", "Transport", AMBER),
    (554, "03", "Traveling wave", "Propagation", SKY),
]


def text(draw, x, y, value, sz, color=WHITE, face=BOLD, anchor="lm"):
    draw.text((x, y), value, fill=color, font=font(sz, face), anchor=anchor)


def backdrop():
    w, h = SIZE
    yy, xx = np.mgrid[0:h, 0:w]
    field = np.exp(-((xx - 980) ** 2 + (yy - 90) ** 2) / (610**2))
    glow = np.exp(-((xx - 100) ** 2 + (yy - 100) ** 2) / (235**2))
    pixels = (
        np.array((5, 14, 30))
        + np.outer(field, (10, 25, 43)).reshape((h, w, 3))
        + np.outer(glow, (5, 31, 34)).reshape((h, w, 3))
    )
    bg = Image.fromarray(pixels.astype("uint8")).convert("RGBA")
    draw = ImageDraw.Draw(bg)
    text(draw, 158, 49, "C I N D E R     /     L I V E   I N K", 16, AQUA, MONO)
    text(draw, 155, 96, "Little Buddy", 46)
    text(draw, 1220, 77, "Motion along a path", 27, WHITE, BOLD, "rm")
    for x, y, r in [(46, 61, 4), (133, 49, 7), (125, 120, 3), (51, 107, 6)]:
        draw.polygon(
            [
                (x - r, y),
                (x - 2, y - 2),
                (x, y - r * 1.4),
                (x + 2, y - 2),
                (x + r, y),
                (x + 2, y + 2),
                (x, y + r * 1.4),
                (x - 2, y + 2),
            ],
            fill=AMBER,
        )
    draw.rounded_rectangle((40, 159, 1240, 633), radius=22, fill="#0a182c", outline="#28435a", width=2)
    for j, (y, i, style, noun, color) in enumerate(ROWS):
        if j:
            draw.line((62, y - 79, 1219, y - 79), fill="#223b51", width=2)
        for x in range(401, 1220, 20):
            for t in range(y - 60, y + 61, 20):
                draw.ellipse((x, t, x + 1.6, t + 1.6), fill="#203c53")
        draw.rounded_rectangle((68, y - 19, 110, y + 19), radius=9, fill="#152e48")
        text(draw, 89, y, i, 17, color, MONO, "mm")
        text(draw, 133, y - 15, style, 27)
        text(draw, 134, y + 22, noun, 19, color, "regular")
    return bg


def demo(dest, *, movie=False, loop=False):
    dest.mkdir()
    bg = backdrop()
    rows = [json.loads(s) for s in (ASSETS / "flow-lab.jsonl").read_text("utf8").splitlines()]
    commands = [(0, rows[i]["line"]) for i in range(4)] + [
        (4, "turn flow reverse r@1"),
        (4, "turn flow reverse r@1"),
        (7, "hold flow pause p@1"),
        (10, "go flow resume p@2"),
        (10, "swap flow edit w@1 wave 34 77 94 77 speed=-125 wavelength=92 amp=21 width=4 @sky"),
        (14, "fast flow speed r@2 208"),
        (17, "end flow stop p@3"),
    ]
    source = [
        (0, "Three ways to show motion"),
        (4, "Reverse the arrows without moving the path"),
        (7, "Pause the gold particles while the wave keeps moving"),
        (10, "Resume the particles and shorten the wave"),
        (14, "Change speed on just one path"),
        (17, "Stop the particles"),
    ]
    timer = [1.0]
    painter = InkPainter(SIZE)
    tally = {"accepted": 0, "duplicate": 0}
    with closing(LiveInk(clock=lambda: timer[0])) as ink:
        ink.show(*SIZE)
        ink.board.avatar_at = (72, 115)

        def render(k):
            t = k / FPS
            timer[0] = 1.2 + t
            for stamp, line in commands:
                if k == stamp * FPS:
                    outcome = ink.submit(line)
                    tally[outcome] += 1
            ink.tick()
            frame = bg.copy()
            frame.alpha_composite(painter.paint(ink))
            draw = ImageDraw.Draw(frame)
            if 7 <= t < 10 or t >= 17:
                draw.rounded_rectangle((295, 378, 389, 414), radius=12, fill="#26354b")
                text(draw, 342, 396, "PAUSED" if t < 10 else "STOPPED", 14, AMBER, MONO, "mm")
            text(draw, 46, 675, next(s for stamp, s in reversed(source) if stamp <= t), 22, WHITE)
            text(
                draw,
                1231,
                675,
                ("LOCAL   /   2D" if t < 4 else f"{int(t):02d}   /   18 s"),
                17,
                DIM,
                MONO,
                "rm",
            )
            return frame.convert("RGB")

        output = dest / "flow-demo.png"
        still = render(0)
        if loop:
            size = (848, 477)
            cover = still.resize(size, Image.Resampling.LANCZOS)
            # Keep enough room in the shared palette for the small owl and fine strokes.
            pool = Image.new("RGB", (size[0], size[1] + 96))
            pool.paste(cover)
            for n in range(9):
                pool.paste(cover.crop((0, 0, 96, 96)), (96 * n, size[1]))
            pal = cover.quantize(palette=pool.quantize(colors=248), dither=Image.Dither.NONE)
            steps = [pal] + [
                render(k)
                .resize(size, Image.Resampling.LANCZOS)
                .quantize(palette=pal, dither=Image.Dither.NONE)
                for k in range(2, 96, 2)
            ]
            steps[0].save(
                dest / "flow-demo.gif",
                save_all=True,
                append_images=steps[1:],
                duration=[80, 80, 90] * 16,
                loop=0,
                disposal=1,
            )
        if not movie:
            render(42).save(output)
            return
        exe = shutil.which("ffmpeg")
        if not exe:
            raise RuntimeError("Install ffmpeg for optional movie export.")
        target = dest / "cinder-flow.mp4"
        args = [
            exe,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-n",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "1280x720",
            "-r",
            str(FPS),
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "3",
            "-preset",
            "fast",
            "-crf",
            "16",
            "-movflags",
            "+faststart",
            str(target),
        ]
        with subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc:
            try:
                for k in range(SECONDS * FPS):
                    frame = render(k) if k else still
                    if k == 42:
                        frame.save(output)
                    if k in (1, 90, 130, 182, 220, 301, 360, 419):
                        frame.save(dest / f"check-{k}.png")
                    proc.stdin.write(frame.tobytes())
                proc.stdin.close()
                if proc.wait(timeout=25):
                    raise RuntimeError("Movie export failed.")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
        print(
            json.dumps(
                dict(cues=tally, frames=SECONDS * FPS, sha256=hashlib.sha256(target.read_bytes()).hexdigest())
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_folder", type=Path)
    parser.add_argument("--movie", action="store_true")
    parser.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    demo(args.new_folder, movie=args.movie, loop=args.loop)
