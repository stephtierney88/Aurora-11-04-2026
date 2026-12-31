"""Render the two bundled Links examples offscreen. Requires local WebGL and FFmpeg."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw
from aurora_buddy_ink_render import ASSETS, InkPainter
from aurora_buddy_lesson import font, MONO, BOLD, AQUA, WHITE, AMBER, DIM
from aurora_buddy_live_ink import LiveInk
from aurora_buddy_water import RiverRenderer

SIZE = (1280, 720)
CANVAS = (1440, 810)
FPS = 24
ROTOR_SECONDS = 22
FLIGHT_SECONDS = 12
BASE = "#071527"
BLUE = "#7ad5ff"


def title(draw, x, y, label, size, color=WHITE, face=BOLD, anchor="lm"):
    draw.text((x, y), label, font=font(size, face), fill=color, anchor=anchor)


def plate(flight):
    image = Image.new("RGBA", CANVAS, BASE)
    draw = ImageDraw.Draw(image)
    title(draw, 45, 37, "C I N D E R    /    L I V E   I N K", 20, AQUA, MONO)
    title(draw, 1396, 37, "02    FLIGHT INSTRUMENTS" if flight else "01    ROTOR LINKS", 21, DIM, MONO, "rm")
    draw.rounded_rectangle((40, 76, 1400, 650), radius=24, fill="#102942", outline="#234463", width=2)
    for x in range(62, 1392, 32):
        for y in range(98, 643, 32):
            draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill="#2f5068")
    for x in (460, 940):
        draw.line((x, 675, x, 770), fill="#25425d", width=2)
    return image


def instrument(draw, x, caption, value, color):
    title(draw, x, 692, caption, 19, DIM, MONO)
    title(draw, x, 739, value, 32, color)


def rates(draw, driver, follower):
    """Read both independent joint samples. The zero line stays fixed at reversals."""
    draw.rounded_rectangle((1025, 228, 1364, 500), 19, fill="#0b1b31", outline="#274865", width=2)
    title(draw, 1050, 263, "SIGNED SPEED  /  °/s", 20, DIM, MONO)
    for y, label, rate, color in ((331, "Gold", driver, AMBER), (418, "Mint", follower, AQUA)):
        title(draw, 1050, y - 30, label, 22, color)
        title(draw, 1338, y - 30, f"{rate:+.0f}", 22, WHITE, MONO, "rm")
        draw.rounded_rectangle((1050, y, 1338, y + 15), 7, fill="#273e56")
        x = 1194 + round(144 * max(-1.0, min(1.0, rate / 240)))
        if rate:
            draw.rectangle((min(1194, x), y, max(1194, x), y + 15), fill=color)
        draw.line((1194, y - 6, 1194, y + 21), fill=WHITE, width=2)
    for x, num in ((1064, "−240"), (1194, "0"), (1321, "+240")):
        title(draw, x, 469, num, 19, DIM, MONO, "mm")


def frame_builder(renderer, flight):
    """A monotone synthetic clock drives the ordinary parser, model and live painter."""
    duration = FLIGHT_SECONDS if flight else ROTOR_SECONDS
    sheet = ASSETS / ("flight-links.jsonl" if flight else "rotor-links.jsonl")
    rows = [json.loads(v) for v in sheet.read_text("utf8").splitlines() if v.strip()]
    painter = InkPainter(SIZE)
    base = plate(flight)
    tm = [1.0]
    with closing(LiveInk(clock=lambda: tm[0])) as ink:
        ink.show(*SIZE)
        for i in range(duration * FPS):
            seconds = i / FPS
            while rows and rows[0]["at"] <= seconds:
                step = rows.pop(0)
                tm[0] = 2.0 + step["at"]
                if "line" in step and ink.submit(step["line"]) != "accepted":
                    raise RuntimeError("The example must contain only fresh, valid lines.")
                ink.tick()
            tm[0] = 2.0 + seconds
            ink.tick()
            sample = renderer.render(ink.model, tm[0], SIZE, limit=1280)
            layer = painter.paint(ink, model_frame=sample)
            frame = base.copy()
            frame.alpha_composite(layer, (80, 82 if flight else 60))
            draw = ImageDraw.Draw(frame)
            items = ink.cue_status().get("property_links", [])
            joints = ink.part_status()["parts"]
            if flight:
                inputs = [p for p in items if p["state"] == "flight"]
                if len(inputs) == 2:
                    wheel, needle = inputs
                    if abs(joints["wheel"]["speed"] - wheel["value"]) > 1e-5:
                        raise RuntimeError("The wheel departed from its reported rate.")
                    error = (joints["needle"]["phase"] - needle["value"] + 180) % 360 - 180
                    if abs(error) > 1e-4:
                        raise RuntimeError("The needle departed from its reported angle.")
                    speed = f"{wheel['value']:+.1f} °/s"
                    lean = f"{needle['value']:+.1f}°"
                    state = "Speeding up" if needle["input"] > 0 else "Braking"
                else:
                    speed = lean = "Held"
                    state = "Ready" if seconds < 1.5 else "Landed"
                instrument(draw, 50, "WHEEL  /  SPEED × 0.5", speed, BLUE)
                instrument(draw, 492, "CINDER’S FLIGHT", state, WHITE)
                instrument(draw, 972, "NEEDLE  /  ACCELERATION", lean, AMBER)
            else:
                a = joints.get("main", {}).get("speed", 0.0)
                b = joints.get("tail", {}).get("speed", 0.0)
                if items and abs(a * (-7 / 3) - b) > 1e-7:
                    raise RuntimeError("The two reported rates disagree.")
                rates(draw, a, b)
                instrument(draw, 50, "GOLD  /  Z AXIS", f"{a:+.0f} °/s", AMBER)
                instrument(draw, 492, "RATE MULTIPLIER", "−7 / 3" if items else "Independent", WHITE)
                instrument(draw, 972, "MINT  /  X AXIS", f"{b:+.0f} °/s", AQUA)
            draw.line((46, 790, 1394, 790), fill="#1f3c56", width=4)
            draw.line((46, 790, 46 + 1348 * (i + 1) / (FPS * duration), 790), fill=AQUA, width=4)
            yield frame.convert("RGB")


def render(destination):
    destination = Path(destination)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("Install FFmpeg for the optional silent demo.")
    destination.mkdir(parents=True, exist_ok=False)
    output = destination / "cinder-links-450.mp4"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    args = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        "1440x810",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-crf",
        "16",
        "-preset",
        "fast",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-n",
        str(output),
    ]
    count = 0
    with RiverRenderer() as renderer, subprocess.Popen(
        args, stdin=subprocess.PIPE, creationflags=flags
    ) as encoder:
        try:
            for flight in (False, True):
                with closing(frame_builder(renderer, flight)) as frames:
                    for i, frame in enumerate(frames):
                        if i == (int(3.35 * FPS) if flight else int(5.2 * FPS)):
                            card = frame.resize((848, 477), Image.Resampling.LANCZOS)
                            card.save(
                                destination / ("flight-instruments.png" if flight else "links-demo.png")
                            )
                        encoder.stdin.write(frame.tobytes())
                        count += 1
            encoder.stdin.close()
            if encoder.wait(timeout=25):
                raise RuntimeError("The video encoder did not finish.")
        finally:
            if encoder.poll() is None:
                encoder.kill()
                encoder.wait(timeout=6)
    # A small preview for the standalone README. The MP4 includes both complete examples.
    filters = "fps=10,scale=848:477:flags=lanczos,split[a][b];[a]palettegen=max_colors=144:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle"
    subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-ss",
            "4.2",
            "-t",
            "6.5",
            "-i",
            str(output),
            "-filter_complex_threads",
            "1",
            "-filter_complex",
            filters,
            "-loop",
            "0",
            "-n",
            str(destination / "links-demo.gif"),
        ],
        timeout=45,
        check=True,
        creationflags=flags,
    )
    return dict(
        frames=count,
        fps=FPS,
        files={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in destination.iterdir()},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New output directory")
    print(json.dumps(render(parser.parse_args().destination), indent=2))
