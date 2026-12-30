"""Render the bundled 30-second Cinder cue sheet to a silent offline demonstration."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from pathlib import Path
import math
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_lesson import BOLD, MONO, font
from aurora_buddy_live_ink import LiveInk
from aurora_buddy_speech import read_object
from aurora_buddy_water import RiverRenderer

SIZE = (1280, 720)


def backdrop():
    image = Image.new("RGB", SIZE, "#071627")
    draw = ImageDraw.Draw(image)
    for i in range(180, 0, -1):
        k = 1 - i / 180
        r = i * 4
        draw.ellipse(
            (685 - r, 325 - r * 0.65, 685 + r, 325 + r * 0.65),
            fill=(7 + round(10 * k), 22 + round(32 * k), 39 + round(36 * k)),
        )
    for x in range(22, 1280, 26):
        for y in range(75, 660, 26):
            draw.point((x, y), fill="#396077")
    draw.text((39, 30), "CINDER    /    LIVE INK", font=font(17, BOLD), fill="#80ead9")
    draw.text(
        (1240, 30), "SCRIPTED REPLAY    •    30 s", font=font(16, BOLD), anchor="ra", fill="#b6cfe0"
    )
    return image


def encode(target):
    if target.suffix.lower() != ".mp4" or target.exists():
        raise ValueError("Use a new .mp4 filename.")
    directory = ROOT / "assets/little_buddy"
    rows = [
        read_object(row)
        for row in (directory / "riverlight.jsonl").read_text("utf8").splitlines()
        if row
    ]
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required for this optional export.")
    with ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="riverlight-video-")))
        movie = temp / "clip.mp4"
        clock = [1.0]
        now = lambda: clock[0]
        ink = LiveInk(clock=now)
        stack.callback(ink.close)
        ink.show(*SIZE)
        paint = InkPainter(SIZE)
        base = backdrop()
        index = 0
        engine = stack.enter_context(RiverRenderer())
        cmd = [
            ffmpeg,
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "1280x720",
            "-r",
            "24",
            "-i",
            "pipe:0",
            "-an",
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "3",
            "-crf",
            "15",
            "-movflags",
            "+faststart",
            str(movie),
        ]
        child = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
        try:
            for number in range(720):
                t = number / 24
                while index < len(rows) and rows[index]["at"] <= t:
                    row = rows[index]
                    clock[0] = max(math.nextafter(clock[0], math.inf), 2 + row["at"])
                    if "line" in row and ink.submit(row["line"]) != "accepted":
                        raise RuntimeError("Repeated cue in the example.")
                    index += 1
                clock[0] = max(clock[0], 2 + t)
                sample = engine.render(ink.model, now(), SIZE, limit=960) if ink.model else None
                overlay = paint.paint(
                    ink, model_frame=sample, avoid=[(0, 0, 1280, 55), (0, 658, 1280, 720)]
                )
                frame = base.copy()
                frame.paste(overlay, (0, 0), overlay)
                d = ImageDraw.Draw(frame)
                for start, end, text in [
                    (0, 8, "01    BUILD"),
                    (8, 16.6, "02    FOLLOW"),
                    (16.6, 24, "03    SKETCH"),
                    (24, 30, "04    LAYERS"),
                ]:
                    x = round(40 + 1200 * start / 30)
                    y = round(40 + 1200 * end / 30) - 10
                    d.text(
                        (x, 668),
                        text,
                        font=font(14, MONO),
                        fill="#ffdd85" if start <= t < end else "#a6bfce",
                    )
                    d.line((x, 696, y, 696), fill="#264354", width=3)
                    if t > start:
                        d.line(
                            (x, 696, x + (y - x) * min(1, (t - start) / (end - start)), 696),
                            fill="#6ceacf",
                            width=3,
                        )
                child.stdin.write(frame.tobytes())
            child.stdin.close()
            if child.wait(timeout=30) != 0:
                raise RuntimeError("The encoder stopped.")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=6)
            child.stdin.close()
        with movie.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    print(f"Saved {index} timed commands and 720 silent frames.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_movie", type=Path)
    encode(parser.parse_args().new_movie)
