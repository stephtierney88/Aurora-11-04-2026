"""Render a silent synthetic motion lesson using the actual Live Ink clock and painter."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import random
import shutil
import subprocess
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw

from aurora_buddy_live_ink import LiveInk, read_line
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_route_preview import prepare
from aurora_buddy_lesson import font, MONO, BOLD, AQUA, WHITE, AMBER, DIM

SIZE = (1280, 720)
FPS = 24
SECONDS = 6
TICKS = FPS * SECONDS
RATE = "timing=22,0,54,100"
BANDS = "band1=ripple,y,18,308 band2=grain,y,10,48 band3=bump,y,-45,57,7 seed=243"
ROUTE = "r route 88 45 ms=5600 curve=straight "
SKY = "#9ecaff"
BASE = "#09162a"
GRID = "#23405a"
CHAPTERS = (
    (
        "Change the clock",
        "The white bead keeps a constant speed. Cinder follows the timing curve.",
        ROUTE + RATE,
        "Timing",
        "Distance",
        "Even pace",
        "Bézier ease",
    ),
    (
        "Stack three signals",
        "Long ripples, fine gravel and one bump all follow the same road.",
        ROUTE + BANDS,
        "Layers",
        "Vertical offset",
        "Base path",
        "Combined",
    ),
    (
        "Add a spring",
        "Same road. The spring softens the gravel and bounces after the bump.",
        ROUTE + BANDS + " spring=2.5,0.28,bands",
        "Response",
        "Vertical offset",
        "Input",
        "Spring",
    ),
    (
        "Watch the pair",
        "The star and ring move. Cinder looks at their midpoint throughout the flight.",
        "flight route 82 54 ms=5600 timing=30,0,71,100 band1=wave,y,6,1.25",
        "Gaze",
        "Horizontal position",
        "Star",
        "Ring",
    ),
)


def text(draw, x, y, word, sz, fg=WHITE, face=BOLD, anchor="lm"):
    draw.text((x, y), word, font=font(sz, face), fill=fg, anchor=anchor)


def dot(draw, x, y, r, fg, border=None, width=1):
    draw.ellipse((x - r, y - r, x + r, y + r), fill=fg, outline=border, width=width)


def scenery(stage):
    """Only generated background geometry, with no desktop or personal imagery."""
    title, desc, _, mode, *_ = CHAPTERS[stage]
    back = Image.new("RGBA", SIZE, BASE)
    draw = ImageDraw.Draw(back)
    for x in range(0, 1280, 1):
        blend = math.exp(-(((x - 910) / 660) ** 2))
        draw.line((x, 0, x, 719), fill=(6 + int(4 * blend), 15 + int(9 * blend), 31 + int(11 * blend)))
    draw.rounded_rectangle((44, 157, 1236, 466), radius=19, fill="#0c223c", outline=GRID)
    for y in range(160, 460):
        f = (y - 160) / 300
        draw.line((60, y, 1220, y), fill=(12 + int(6 * f), 34 + int(20 * f), 60 + int(28 * f)))
    for x in range(88, 1220, 59):
        draw.line((x, 160, x, 461), fill="#1a3855")
    rng = random.Random(307)
    for _ in range(92):
        x, y = rng.randrange(65, 1217), rng.randrange(170, 398)
        dot(draw, x, y, rng.choice([1, 1, 1, 1.5]), rng.choice(["#517992", "#284e6d", "#346182"]))
    for y, x, fg in [(202, 971, "#497fa0"), (276, 176, "#396489"), (244, 872, "#467593")]:
        draw.polygon(
            [
                (x - 1, y - 6),
                (x + 1, y - 1),
                (x + 6, y),
                (x + 1, y + 1),
                (x, y + 7),
                (x - 1, y + 1),
                (x - 6, y),
                (x - 1, y - 1),
            ],
            fill=fg,
        )
    for phase, height, fg in [(2, 53, "#163353"), (4, 36, "#102743"), (5, 24, "#0b1d35")]:
        points = []
        for x in range(54, 1227, 4):
            k = (
                0.57
                + 0.25 * math.sin(0.014 * x + phase)
                + 0.17 * math.cos(0.033 * x)
                + rng.uniform(-0.06, 0.06)
            )
            points.append((x, 465 - height * k))
        draw.polygon(points + [(1226, 462), (54, 462)], fill=fg)
    text(draw, 53, 36, "C I N D E R    /    L I V E   I N K", 16, AQUA, MONO)
    text(draw, 51, 82, title, 44)
    text(draw, 53, 128, desc, 22, "#c4d5e6")
    text(draw, 1226, 55, f"0{stage+1}   /   04", 23, AMBER, MONO, "rm")
    text(draw, 1226, 88, mode.upper(), 17, DIM, MONO, "rm")
    for i in range(4):
        x = 54 + i * 301
        draw.rounded_rectangle((x, 686, x + 266, 690), radius=2, fill=GRID)
        if i < stage:
            draw.rounded_rectangle((x, 686, x + 266, 690), radius=2, fill=AQUA)
    return back


def graph(draw, stage, primary, secondary):
    name, a, b = CHAPTERS[stage][4:]
    text(draw, 56, 497, name, 19)
    for x, label, color in ((477, a, DIM), (622, b, AQUA)):
        dot(draw, x - 14, 497, 4, color)
        text(draw, x, 497, label, 16, color)
    for x in range(60, 771, 142):
        draw.line((x, 527, x, 637), fill=GRID)
    for y in (527, 582, 637):
        draw.line((60, y, 770, y), fill=GRID)

    def curve(values, clr, width):
        pts = [(60 + 710 * i / (len(values) - 1), 582 - 52 * v) for i, v in enumerate(values)]
        draw.line(pts, fill=clr, width=width, joint="curve")

    curve(secondary, DIM, 2)
    curve(primary, AQUA, 3)
    if stage == 3:
        dot(draw, 311, 497, 4, AMBER)
        text(draw, 325, 497, "Midpoint", 16, AMBER)
        curve([(x + y) * 0.5 for x, y in zip(primary, secondary)], AMBER, 2)
    text(draw, 60, 653, "0 s", 14, DIM, MONO)
    text(draw, 770, 653, "5.6 s", 14, DIM, MONO, "rm")
    draw.line((825, 497, 825, 650), fill=GRID, width=2)


def metric(draw, y, label, data, fg=WHITE):
    text(draw, 865, y, label, 15, DIM, MONO)
    text(draw, 865, y + 31, data, 25, fg)


def composition(stage, ink, timer):
    base = scenery(stage)
    draw = ImageDraw.Draw(base)
    line = CHAPTERS[stage][2]
    w, h = SIZE
    ink.board.avatar_at = (120, 540 if stage == 3 else 450)
    timer[0] = 2.0
    if stage == 3:
        for body in (
            "a star 24 33 @gold",
            "b ring 64 35 @mint",
            "pair look_set a@1 b@1",
            "one slide a@1 51 36 5.6",
            "two slide b@1 84 30 5.6",
        ):
            if ink.submit(body) != "accepted":
                raise RuntimeError("Target cue was not admitted.")
    plan = prepare(ink, read_line(line), SIZE).plan
    clean = prepare(ink, read_line(ROUTE + BANDS), SIZE).plan if stage == 2 else plan
    if ink.submit(line) != "accepted":
        raise RuntimeError("Flight was not admitted.")
    move = ink.board.motion.move
    if ink.submit(line) != "duplicate" or ink.board.motion.move is not move:
        raise RuntimeError("Retry restarted flight.")
    assert move.flight[0].plan(move.origin, SIZE) == plan
    baseline = plan.stops[0][1]
    start = plan.stops[0][0]
    end = plan.stops[-1][0]

    def curves(t):
        if stage == 0:
            return 2 * plan.motion.clock.progress(t) - 1, 2 * t - 1
        if stage == 3:
            u = t * t * (3 - 2 * t)
            return (64 + 20 * u - 55) / 35, (24 + 27 * u - 55) / 35
        return (
            (baseline - plan.motion.point(plan, t)[1]) / 68,
            (baseline - clean.motion.point(clean, t)[1]) / 68 if stage == 2 else 0.0,
        )

    primary, secondary = zip(*(curves(i / 470) for i in range(471)))
    graph(draw, stage, primary, secondary)
    for x in range(round(start), round(end), 10):
        draw.line((x, baseline, x + 3, baseline), fill="#6d88a4", width=2)
    if stage == 2:
        draw.line(clean.guide.samples, fill="#91a5b4", width=1)
    draw.line(plan.guide.samples, fill="#42998f", width=2)
    if stage == 0:
        draw.line((start, 399, end, 399), fill="#5d7895", width=2)
        text(draw, 105, 399, "Even", 15, DIM, MONO, "mm")
    for x in (start, end):
        dot(draw, x, baseline, 9, BASE, AQUA, 2)
        dot(draw, x, baseline, 3, AQUA)
    painter = InkPainter(SIZE)

    def frame(k):
        elapsed = k / FPS
        t = min(1.0, elapsed / 5.6)
        timer[0] = 2.0 + elapsed
        ink.tick()
        result = base.copy()
        paint = ImageDraw.Draw(result)
        eye = False
        xy, pose = ink.board.character_frame(SIZE)
        x, y = xy[0] * w / 1000, xy[1] * h / 1000
        assert math.dist(plan.motion.point(plan, t), (x, y)) < 0.01
        if stage == 3:
            state = ink.tracking_status()
            stars = [(w * u / 100, h * v / 100) for u, v in state["centers"].values()]
            assert len(stars) == 2 and len(state["gaze_set"]) == 2
            a, b = [sum(row) / 2 for row in zip(*stars)]
            paint.line(stars, fill="#5b859c", width=2)
            dot(paint, a, b, 10, BASE, AMBER, 2)
            dot(paint, a, b, 3, AMBER)
            dist = math.hypot(a - x, b - y)
            for i in range(69, int(dist) - 15, 10):
                dot(paint, x + (a - x) * i / dist, y + (b - y) * i / dist, 1.65, "#98a7ad")
            theta = math.degrees(math.atan2(y - b, a - x))
            if elapsed > 0.15:
                assert abs((pose.gaze - theta + 180) % 360 - 180) < 2
                eye = True
        overlay = painter.paint(ink)
        assert overlay.mode == "RGBA" and overlay.getbbox()
        result.alpha_composite(overlay)
        draw = ImageDraw.Draw(result)
        u = 60 + t * 710
        draw.line((u, 524, u, 641), fill=AMBER)
        value0, value1 = curves(t)
        if stage == 3:
            dot(draw, u, 582 - 26 * (value0 + value1), 6, AMBER, BASE, 2)
        for v, col in ((value1, DIM), (value0, AQUA)):
            dot(draw, u, 582 - 52 * v, 6, col, BASE, 2)
        if stage == 0:
            dot(draw, start + t * (end - start), 399, 8, WHITE, BASE, 2)
            spd, acc = plan.motion.rates(plan, t)
            metric(draw, 513, "DISTANCE COVERED", f"{plan.motion.clock.progress(t):.0%} of the path", AQUA)
            metric(draw, 597, "PATH SPEED", f"{spd if t<1 else 0:.0f} px / s", AMBER)
        elif stage == 1:
            metric(draw, 513, "LAYERS", "Ripple  +  grain  +  bump", AQUA)
            metric(draw, 597, "RISE FROM THE PATH", f"{baseline-y:+.1f} px", AMBER)
        elif stage == 2:
            metric(draw, 513, "SPRING", "2.5 Hz   /   0.28 damping", AQUA)
            metric(draw, 597, "AFTER FILTERING", f"{baseline-y:+.1f} px", AMBER)
        else:
            metric(draw, 513, "GAZE LOCK", "Two moving marks", AQUA)
            metric(draw, 597, "EYE DIRECTION", f"{pose.gaze}°", AMBER)
        startbar = 54 + stage * 301
        draw.rounded_rectangle(
            (startbar, 686, startbar + max(4, 266 * (k + 1) / TICKS), 690), radius=2, fill=AQUA
        )
        return result.convert("RGB"), eye

    return frame


def demo(dest, *, movie=False):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=False)
    result = dict(frames=0, checks=0, fps=FPS, gaze_checks=0, chapters=[])
    encoder = None
    output = dest / "cinder-motion-449.mp4"
    if movie:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("Install FFmpeg for the optional silent film.")
        args = [
            ffmpeg,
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
            "15",
            "-movflags",
            "+faststart",
            str(output),
        ]
        encoder = subprocess.Popen(
            args, stdin=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    poster = Image.new("RGB", SIZE, BASE)
    try:
        for i, chapter in enumerate(CHAPTERS):
            clock = [1.0]
            with closing(LiveInk(clock=lambda: clock[0])) as ink:
                ink.show(*SIZE)
                render = composition(i, ink, clock)
                representative = (51, 74, 81, 32)[i]
                for k in range(TICKS) if movie else [representative]:
                    image, gaze = render(k)
                    if k == representative:
                        image.save(dest / f"chapter-{i+1}.png")
                        poster.paste(
                            image.resize((640, 360), Image.Resampling.LANCZOS),
                            ((i % 2) * 640, (i // 2) * 360),
                        )
                    if encoder:
                        encoder.stdin.write(image.tobytes())
                        result["frames"] += 1
                    result["checks"] += 1
                    result["gaze_checks"] += int(gaze)
                result["chapters"].append(dict(title=chapter[0], route=chapter[2], ids=len(ink.used)))
        if encoder:
            encoder.stdin.close()
            if encoder.wait(timeout=35) != 0:
                raise RuntimeError("Encoder failed.")
            result["sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
        poster.save(dest / "motion-449.png")
        return result
    finally:
        if encoder and encoder.poll() is None:
            encoder.kill()
            encoder.wait(timeout=8)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_folder", type=Path)
    parser.add_argument("--movie", action="store_true")
    args = parser.parse_args()
    print(json.dumps(demo(args.new_folder, movie=args.movie), indent=2))
