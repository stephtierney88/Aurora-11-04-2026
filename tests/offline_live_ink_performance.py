"""Repeatable Live Ink compositor comparison. No native window, provider or screen capture.

python tests/offline_live_ink_performance.py
python tests/offline_live_ink_performance.py --models --width 1920

The models option starts a disposable offline Chrome renderer. Both paths receive
the same synthetic ticks, including deliberately repeated model samples.
"""

import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import statistics
import sys
import time

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aurora_buddy_ink_render import InkPainter
from aurora_buddy_live_ink import LiveInk
from aurora_buddy_water import ASSETS, RiverRenderer


def milliseconds(start):
    return round((time.perf_counter() - start) * 1000, 4)


def describe(values):
    return {
        "median_ms": round(statistics.median(values), 4),
        "p95_ms": sorted(values)[math.ceil(.95 * len(values)) - 1],
        "total_ms": round(sum(values), 3),
    }


def prepare(ink, clock, kind):
    if kind == "clockwork":
        rows = [json.loads(s) for s in (ASSETS / "clockwork.jsonl").read_text("utf8").splitlines()]
        lines = [row["line"] for row in rows if row["at"] <= 3.2]
    else:
        lines = {"idle": [], "steady": [], "label": ["l label 44 45 | Bearing"],
                 "pulse": ["p pulse 47 45"],
                 "turbine": ["t turbine 50 50 52", "f focus blade"]}[kind]
    ink.board.reduced = ink.buddy.reduced = kind == "steady"
    for line in lines:
        clock[0] += .01
        if ink.submit(line) != "accepted":
            raise RuntimeError("Fixture cue refused.")
    if lines and ink.submit(lines[-1]) != "duplicate":
        raise RuntimeError("Fixture repeated a cue.")


def check_tile(frame, size):
    dims = frame.settings.viewport(size, frame.sampled, frame.reduced)[2:]
    tile, left = frame.tile(dims)
    full = Image.new("RGBA", dims)
    full.paste(tile, (left, 0))
    reference = frame.bitmap.resize(dims, Image.Resampling.BILINEAR)
    if full.tobytes() != reference.tobytes():
        raise RuntimeError("Tile differs from a full RGBA resize.")


def compare(kind, size, engine=None):
    clock = [1.]
    times = {"unconditional": [], "adaptive": []}
    painters = {key: InkPainter(size) for key in times}
    render, scale = [], []
    skipped = 0
    packet = source = None
    with closing(LiveInk(clock=lambda: clock[0])) as ink:
        ink.show(*size)
        prepare(ink, clock, kind)
        for i in range(26):
            clock[0] = 5. + i * .024
            if engine and i % 4 != 3:
                start = time.perf_counter()
                source = engine.render(ink.model, clock[0], size)
                render.append(milliseconds(start))
                start = time.perf_counter()
                packet = source.prepared(size)
                scale.append(milliseconds(start))
                check_tile(packet, size)
            for key in (list(times) if i % 2 else reversed(times)):
                adaptive = key == "adaptive"
                start = time.perf_counter()
                value = painters[key].paint(
                    ink, model_frame=packet if adaptive else source, changes_only=adaptive
                )
                if i >= 2:
                    times[key].append(milliseconds(start))
                    skipped += int(value is None)
            if painters["unconditional"].frame.tobytes() != painters["adaptive"].frame.tobytes():
                raise RuntimeError(f"{kind} frame {i} differs")
        result = {key: describe(samples) for key, samples in times.items()}
        result.update(compared=26, measured=24, reused=skipped, accepted=len(ink.used))
        if render:
            result.update(first_render_ms=render[0], later_render=describe(render[1:]),
                          worker_scale=describe(scale))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--width", type=int, choices=(1280, 1920, 3840), default=1280)
    parser.add_argument("--models", action="store_true", help="Also use the local offline WebGL renderer.")
    args = parser.parse_args()
    size = (args.width, args.width * 9 // 16)
    results = {kind: compare(kind, size) for kind in ("idle", "steady", "label", "pulse")}
    report = {"size": size, "scope": "Synthetic UI composition only. No native upload.", "scenes": results}
    if args.models:
        start = time.perf_counter()
        with RiverRenderer() as engine:
            report["renderer_open_ms"] = milliseconds(start)
            for kind in ("clockwork", "turbine"):
                results[kind] = compare(kind, size, engine)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
