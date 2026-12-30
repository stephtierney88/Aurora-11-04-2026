"""One selected image, three Buddy cues, and independent offline scoring against synthetic truth."""

from __future__ import annotations

from contextlib import closing
from dataclasses import asdict
from io import BytesIO
import json
import math
import sys
import time

from aurora_buddy_guide import PracticeGuide
from aurora_buddy_targets import TargetLost, TargetRegistry
from aurora_buddy_vision import HORIZON, MAX_GAP, PixelFrame, VisualTargets
from aurora_buddy_visual_scene import CASES, COUNT, COVER_AT, FPS, SIZE, scene, render


class VisualPass:
    """A new operator selection owns a fresh registry view and one guide. No implicit retry."""

    def __init__(self, *, clock=time.perf_counter):
        self.source = VisualTargets(TargetRegistry(clock=clock, ttl=MAX_GAP))
        self.guide = PracticeGuide(self.source, "patch", SIZE, clock=clock, wall=clock)
        self.reading = {}
        self.done = False

    def _interrupt(self):
        self.done = True
        self.reading = {}
        self.source.close()
        self.guide.link.status()

    def offer(self, packet, *, selection=None):
        if self.done:
            raise TargetLost("Select a lantern for a new pass.")
        link = self.guide.link
        if self.reading and "button" not in link.status()["targets"]:
            self._interrupt()
            raise TargetLost("The operator released the guide or the last reading expired.")
        try:
            state = self.source.submit(packet, selection=selection)
        except BaseException:
            if self.source.closed:
                self._interrupt()
            raise
        if state == "duplicate":
            return state
        match = self.source.match
        try:
            if match.bounds:
                row = self.guide.start() if state == "selected" else self.guide.update()
            else:
                self.done = True
                # Reading the board drops only the dependent shape, arrow and gaze.
                if link.status()["targets"].get("button"):
                    raise RuntimeError("The old guide survived target loss.")
                row = None
        except BaseException:
            self._interrupt()
            raise
        prediction = self.source.predict()
        self.reading = dict(
            state=state,
            frame=packet.revision,
            sampled_at=packet.sampled_at,
            confidence=round(match.confidence, 5),
            rival=round(match.rival, 5),
            reason=match.reason,
            uncertainty_px=match.uncertainty_px,
            bounds=match.bounds.xyxy if match.bounds else None,
            prediction=asdict(prediction) if prediction else None,
            mark_revision=row["mark_revision"] if row else None,
        )
        return state

    def close(self):
        self.done = True
        self.reading = {}
        self.guide.close()


def _stats(errors):
    if not errors:
        return dict(count=0, mean_px=None, max_px=None)
    return dict(
        count=len(errors), mean_px=round(sum(errors) / len(errors), 3), max_px=round(max(errors), 3)
    )


def rehearse(case, *, on_frame=None):
    """Score forecasts only after their due frames arrive. No truth crosses into the matcher."""
    now = 1000.0
    lag = round(HORIZON * FPS)
    pending = {}
    drift, forecasts, held, scores = [], [], [], []
    examples = []
    duplicate_frames = 0
    loss = None
    with closing(VisualPass(clock=lambda: now)) as run:
        guide = run.guide
        for i in range(COUNT):
            now = 1000.0 + (i + 1) / FPS
            sample = scene(case, i)
            if not run.done:
                packet = PixelFrame(run.source.view, i + 1, now, SIZE, sample.pixels.tobytes())
                selection = sample.star if i == 0 else None
                run.offer(packet, selection=selection)
                if i in (0, 10):
                    if run.offer(packet, selection=selection) != "duplicate":
                        raise RuntimeError("A repeated visual frame changed tracking.")
                    duplicate_frames += 1
                if run.done:
                    loss = i
            info = run.reading
            actual = sample.star.at(0.5, 0.5)
            # Do not discard a difficult forecast when the later frame is covered.
            if i in pending:
                forecast, anchor = pending.pop(i)
                if not math.isclose(forecast["for_time"], now, abs_tol=1e-8):
                    raise RuntimeError("Prediction time does not match its evaluation frame.")
                forecasts.append(math.dist(forecast["center"], actual))
                held.append(math.dist(anchor, actual))
            status = guide.link.status()
            if run.done:
                if status["targets"] or status["revisions"] or status["watching"] or info["prediction"]:
                    raise RuntimeError("A mark or forecast survived the lost target.")
            else:
                center = run.source.match.bounds.at(0.5, 0.5)
                drift.append(math.dist(center, actual))
                scores.append(info["confidence"])
                if info["prediction"] and i + lag < COUNT:
                    pending[i + lag] = info["prediction"], center
            if i in (0, 20, COUNT - 1) or i == loss:
                examples.append(dict(scene_frame=i + 1, reading=info))
            if on_frame:
                on_frame(case, i, sample, guide.board, info)
        if (
            pending
            or not forecasts
            or max(drift) > 1.5
            or sum(forecasts) >= sum(held)
            or (case == "flight" and loss is not None)
            or (case == "cover" and loss != COVER_AT)
            or (case == "twins" and (loss is None or loss >= COUNT // 2 or info["state"] != "ambiguous"))
            or not guide.duplicate_suppressed
            or guide.link.delivered != 3
            or guide.link.pending
            or guide.link.dropped
        ):
            raise RuntimeError(f"Visual practice check failed in {case}.")
        return dict(
            scene=case,
            frames=COUNT,
            measured=len(drift),
            released_at=loss + 1 if loss is not None else None,
            released_frames=COUNT - len(drift),
            final_state=info["state"],
            drift=_stats(drift),
            prediction=_stats(forecasts),
            last_position=_stats(held),
            minimum_match=round(min(scores), 4),
            duplicate_cues_suppressed=guide.duplicate_suppressed,
            duplicate_frames_suppressed=duplicate_frames,
            delivered=guide.link.delivered,
            samples=examples,
        )


def execute(frame=None):
    """Run all three fixed scenes without a window, image input or external session."""
    try:
        if frame is not None and (frame.exists() or frame.is_symlink() or frame.suffix.lower() != ".png"):
            raise ValueError("Choose a new PNG for the practice frame.")
        png = BytesIO()

        def preview(case, i, sample, board, reading):
            if case == "flight" and i == 43:
                render(sample, board, case, i, reading).save(png, format="PNG")

        rows = [rehearse(case, on_frame=preview if frame else None) for case in CASES]
        if frame is not None:
            with frame.open("xb") as output:
                output.write(png.getbuffer())
        print(
            json.dumps(
                dict(
                    status="passed",
                    source="synthetic.rgb",
                    surface="practice",
                    fps=FPS,
                    horizon_ms=round(1000 * HORIZON),
                    display_confirmed=False,
                    scenes=rows,
                ),
                allow_nan=False,
            )
        )
        return 0
    except (ValueError, RuntimeError, OSError) as exc:
        message = "Could not create a new PNG." if isinstance(exc, OSError) else str(exc)
        print(json.dumps(dict(error=message, display_confirmed=False)), file=sys.stderr)
        return 2
