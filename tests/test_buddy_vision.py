"""ST4 offline acceptance. Frames given to the matcher never contain a truth channel."""

from __future__ import annotations

from contextlib import redirect_stderr
from dataclasses import replace
from io import StringIO
import math
from pathlib import Path
import tempfile
import tkinter as tk
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw

from aurora_buddy_targets import Rect, TargetLost, TargetRegistry
from aurora_buddy_vision import HORIZON, MAX_GAP, PixelFrame, VisualTargets, _distances
from aurora_buddy_visual_panel import VisualPractice, launch
from aurora_buddy_visual_practice import VisualPass, execute, rehearse
from aurora_buddy_visual_scene import CASES, COUNT, COVER_AT, FPS, SIZE, UNCOVER_AT, scene, render
from aurora_little_buddy import main


class PixelTests(TestCase):
    """A second generator with a noisy, asymmetric pattern and unrelated trajectory."""

    def setUp(self):
        self.now = 15.0
        self.registry = TargetRegistry(clock=lambda: self.now, ttl=MAX_GAP)
        self.source = VisualTargets(self.registry)
        self.addCleanup(self.source.close)
        self.size = (248, 140)
        self.seed = Rect(78, 44, 102, 68)
        self.pattern = np.random.default_rng(94).integers(40, 215, (24, 24, 3), dtype=np.uint8)

    def frame(self, n, x=78, y=44, *, rival=None, hide=False, noise=0, covered=0):
        image = np.full((140, 248, 3), 24, dtype=np.uint8)
        if rival is not None:
            a, b = rival
            image[b : b + 24, a : a + 24] = self.pattern
        if not hide:
            image[y : y + 24, x : x + 24] = self.pattern
            if covered:
                image[y : y + 24, x : x + covered] = 0
        if noise:
            rng = np.random.default_rng(n)
            image = np.clip(image.astype(float) + rng.normal(0, noise, image.shape), 0, 255).astype(
                np.uint8
            )
        return PixelFrame(self.source.view, n, self.now, self.size, image.tobytes())

    def begin(self):
        first = self.frame(1)
        self.assertEqual(self.source.submit(first, selection=self.seed), "selected")
        self.bound = self.registry.acquire(self.source.key, 1)
        return first

    def test_pixels_are_immutable_and_sizes_and_times_are_bounded(self):
        f = self.frame(1)
        self.assertFalse(f.pixels().flags.writeable)
        for fields in (
            dict(size=[248, 140]),
            dict(size=(2, 2)),
            dict(size=(True, 140)),
            dict(size=(2049, 140)),
            dict(rgb=bytearray(f.rgb)),
            dict(rgb=f.rgb[:-1]),
            dict(rgb=f.rgb + b"!"),
            dict(sampled_at=True),
            dict(sampled_at=float("nan")),
            dict(sampled_at=float("inf")),
            dict(revision=0),
            dict(revision=True),
            dict(view="practice"),
        ):
            self.assertRaises(ValueError, replace, f, **fields)

    def test_explicit_and_informative_seed_is_required(self):
        for box in (
            None,
            Rect(0, 0, 12, 16),
            Rect(-1, 0, 23, 24),
            Rect(0, 0, 97, 50),
            Rect(0, 0, 24, 24),
            Rect(0, 0, 24.25, 24),
            Rect(225, 0, 249, 24),
        ):
            source = VisualTargets(self.registry, view="invalid")
            packet = replace(self.frame(1), view=source.view)
            self.assertRaises(ValueError, source.submit, packet, selection=box)
            self.assertTrue(source.closed)

    def test_fft_scores_match_direct_pixel_error_near_edges(self):
        rng = np.random.default_rng(8)
        region = rng.integers(0, 256, (35, 41, 3), dtype=np.uint8)
        patch = region[-18:, -23:].astype(np.float32)
        distances = _distances(region, patch)
        self.assertEqual(distances.shape, (18, 19))
        self.assertEqual(np.unravel_index(distances.argmin(), distances.shape), (17, 18))
        for y, x in ((0, 0), (17, 18), (2, 5), (12, 18), (17, 0)):
            direct = np.sqrt(((region[y : y + 18, x : x + 23].astype(float) - patch) ** 2).mean())
            self.assertAlmostEqual(distances[y, x], direct, delta=0.2)

    def test_manual_seed_ambiguity_has_no_active_reading(self):
        status = self.source.submit(self.frame(1, rival=(112, 44)), selection=self.seed)
        self.assertEqual(status, "ambiguous")
        self.assertRaisesRegex(TargetLost, "Ambiguous", self.registry.read, self.source.key)
        self.assertIsNone(self.source.predict())

    def test_duplicate_conflict_time_and_generation_fences(self):
        original = self.begin()
        self.assertRaises(ValueError, VisualTargets, self.registry)
        self.assertEqual(self.source.submit(original, selection=self.seed), "duplicate")
        self.assertRaises(ValueError, self.source.submit, original, selection=Rect(79, 44, 103, 68))
        self.assertRaises(ValueError, self.source.submit, self.frame(1, x=81), selection=self.seed)
        self.assertRaises(ValueError, self.source.submit, self.frame(2))
        self.assertRaises(
            ValueError,
            self.source.submit,
            replace(original, view=replace(original.view, generation="other")),
        )
        self.now += 0.05
        new = self.frame(2, x=80)
        self.assertRaises(ValueError, self.source.submit, new, selection=self.seed)
        self.source.submit(new)
        self.assertRaises(ValueError, self.source.submit, original)
        self.assertEqual(self.source.count, 2)
        self.assertEqual(self.bound.current().native, Rect(80, 44, 104, 68))
        self.source.close()
        fresh = VisualTargets(self.registry)
        self.addCleanup(fresh.close)
        self.assertRaises(ValueError, fresh.submit, new, selection=self.seed)
        self.assertRaises(TargetLost, self.bound.current)
        self.assertRaises(TargetLost, self.source.submit, new)
        self.assertNotEqual(fresh.view, original.view)

    def test_duplicate_after_timeout_does_not_refresh(self):
        original = self.begin()
        self.now += 0.16
        self.assertEqual(self.source.submit(original, selection=self.seed), "duplicate")
        self.assertRaises(TargetLost, self.bound.current)
        self.assertRaises(TargetLost, self.source.observe)
        self.assertIsNone(self.source.predict())

    def test_future_or_expired_data_never_acquires(self):
        for delta in (-0.2, 0.01):
            source = VisualTargets(self.registry, view="expired")
            packet = replace(self.frame(1), view=source.view, sampled_at=self.now + delta)
            self.assertRaises(TargetLost, source.submit, packet, selection=self.seed)
            self.assertTrue(source.closed)

    def test_no_retry_after_revision_time_size_or_frame_budget_gap(self):
        for field in ("revision", "time", "size", "budget"):
            with self.subTest(field=field):
                self.begin()
                self.now += 0.20 if field == "time" else 0.04
                packet = self.frame(3 if field == "revision" else 2)
                if field == "size":
                    packet = replace(packet, size=(140, 248))
                with patch("aurora_buddy_vision.MAX_FRAMES", 1 if field == "budget" else 2048):
                    self.assertEqual(self.source.submit(packet), "lost")
                self.assertRaises(TargetLost, self.bound.current)
                self.assertEqual(self.source.submit(packet), "duplicate")
                self.now += 0.04
                self.assertRaises(TargetLost, self.source.submit, self.frame(4))
                self.source.close()
                self.source = VisualTargets(self.registry)
                self.addCleanup(self.source.close)

    def test_velocity_uses_actual_times_and_never_mutates_observations(self):
        self.begin()
        self.assertIsNone(self.source.predict())
        for n, dt, x in ((2, 0.04, 80), (3, 0.08, 84), (4, 0.02, 85)):
            self.now += dt
            self.source.submit(self.frame(n, x=x))
        row = self.bound.current()
        lead = self.source.predict()
        self.assertEqual(lead.revision, 4)
        self.assertAlmostEqual(lead.center[0], 102.0)
        self.assertAlmostEqual(lead.center[1], 56.0)
        self.assertGreater(lead.uncertainty_px, 0.0)
        self.assertAlmostEqual(lead.for_time, self.now + HORIZON)
        self.assertEqual(self.bound.current(), row)
        self.assertEqual(self.source.observe().revision, 4)
        self.assertAlmostEqual(self.source.predict(0.02).center[0], 98.0)
        for seconds in (0, 0.101, -0.01, True, float("nan")):
            self.assertRaises(ValueError, self.source.predict, seconds)
        self.now += 0.11
        self.assertIsNone(self.source.predict())
        self.assertEqual(self.bound.current(), row)

    def test_replayed_frame_does_not_create_an_extra_velocity_sample(self):
        self.begin()
        self.now += 0.04
        second = self.frame(2, x=81)
        self.source.submit(second)
        for _ in range(5):
            self.assertEqual(self.source.submit(second), "duplicate")
        self.assertIsNone(self.source.predict())
        self.assertEqual(self.source.count, 2)

    def test_noisy_motion_tracks_without_accumulated_error(self):
        self.begin()
        for n in range(2, 42):
            self.now += 0.04
            x, y = 78 + n, 44 + round(8 * math.sin(n / 6))
            self.assertEqual(self.source.submit(self.frame(n, x=x, y=y, noise=7)), "measured")
            self.assertEqual(self.bound.current().native, Rect(x, y, x + 24, y + 24))
            self.assertLess(self.source.match.confidence, 1.0)
            self.assertGreater(self.source.match.uncertainty_px, 0.5)

    def test_partial_cover_full_cover_and_matching_jump_are_terminal(self):
        for changes in (dict(covered=5), dict(hide=True), dict(x=110), dict(hide=True, rival=(108, 46))):
            self.begin()
            self.now += 0.05
            self.assertEqual(self.source.submit(self.frame(2, **changes)), "lost")
            self.assertIsNone(self.source.predict())
            self.assertRaises(TargetLost, self.bound.current)
            self.now += 0.05
            self.assertRaises(TargetLost, self.source.submit, self.frame(3))
            self.source.close()
            self.source = VisualTargets(self.registry)
            self.addCleanup(self.source.close)

    def test_ambiguous_match_is_never_resolved_by_prediction(self):
        self.begin()
        for n in range(2, 6):
            self.now += 0.04
            self.source.submit(self.frame(n, x=78 + n * 2))
        self.assertIsNotNone(self.source.predict())
        self.now += 0.04
        self.assertEqual(self.source.submit(self.frame(6, x=90, rival=(120, 44))), "ambiguous")
        self.assertIsNone(self.source.predict())
        self.assertIsNone(self.source.match.bounds)
        self.assertRaises(TargetLost, self.bound.current)

    def test_small_occlusion_reduces_quality_then_large_obstruction_ends_measurement(self):
        self.begin()

        def packet(n, side):
            f = self.frame(n, x=78 + n)
            pixels = f.pixels().copy()
            pixels[53 : 53 + side, 87 + n : 87 + n + side] = 0
            return replace(f, rgb=pixels.tobytes())

        self.now += 0.05
        self.assertEqual(self.source.submit(packet(2, 3)), "measured")
        self.assertLess(self.source.match.confidence, 1)
        self.assertGreater(self.source.match.uncertainty_px, 0.5)
        self.now += 0.05
        self.assertEqual(self.source.submit(packet(3, 8)), "lost")
        self.assertRaises(TargetLost, self.bound.current)

    def test_forecast_refuses_frame_edges_fast_travel_and_direction_changes(self):
        for xs in ((213, 217, 221), (78, 86, 94), (78, 88, 78)):
            src = VisualTargets(self.registry, view="edge")
            for i, x in enumerate(xs):
                self.now += 0.05
                packet = replace(self.frame(i + 1, x=x), view=src.view)
                src.submit(packet, selection=Rect(x, 44, x + 24, 68) if not i else None)
            self.assertIsNone(src.predict())
            src.close()


class PracticeTests(TestCase):
    def setUp(self):
        self.now = 100.0
        self.run = VisualPass(clock=lambda: self.now)
        self.addCleanup(self.run.close)
        self.board = self.run.guide.board
        self.link = self.run.guide.link

    def frame(self, index, case="flight"):
        self.now += 1 / FPS
        sample = scene(case, index)
        packet = PixelFrame(self.run.source.view, index + 1, self.now, SIZE, sample.pixels.tobytes())
        return packet, sample

    def start(self):
        p, s = self.frame(0)
        self.assertEqual(self.run.offer(p, selection=s.star), "selected")
        self.assertTrue(self.run.guide.duplicate_suppressed)
        return p, s

    def test_prediction_and_overlay_never_enter_source_or_extend_cues(self):
        p, s = self.start()
        original = self.board.suggestions[0]
        self.assertEqual(self.run.offer(p, selection=s.star), "duplicate")
        for i in range(1, 9):
            p, s = self.frame(i)
            self.run.offer(p)
        self.assertIsNotNone(self.run.reading["prediction"])
        before = self.link.status()
        image = render(s, self.board, "flight", 8, self.run.reading)
        self.assertNotEqual(image.convert("RGB").tobytes(), p.rgb)
        self.assertEqual(s.pixels.tobytes(), p.rgb)
        self.assertEqual(original.expires, self.board.suggestions[0].expires)
        self.assertEqual(original.key, self.board.suggestions[0].key)
        self.assertEqual(self.board.suggestions[0].points, self.board.suggestions[1].points)
        self.assertEqual(
            self.board.motion.watch.target.find(self.board.suggestions), self.board.suggestions[0]
        )
        self.assertEqual(before, self.link.status())
        self.assertEqual(before["delivered"], 3)
        self.assertEqual(before["targets"]["button"]["source_bounds"], s.star.xyxy)
        self.assertEqual(before["targets"]["button"]["surface"], "practice")
        self.assertFalse(before["display_confirmed"])
        self.assertRaises(ValueError, self.link.submit, dict(id="button", visual=["pin", 100, 200]))
        self.assertRaises(
            ValueError, self.link.submit, dict(id="leak", visual=["pin", 100, 200], pixels=b"x")
        )

    def test_release_leaves_unrelated_pointer_user_ink_and_reservations_intact(self):
        self.board.draw("box", (20, 20, 70, 90))
        saved = self.board.ink
        self.start()
        spare = dict(id="spare", visual=["pin", 450, 600])
        self.link.submit(spare)
        self.link.advance()
        p, _ = self.frame(1)
        blank = replace(p, rgb=bytes(len(p.rgb)))
        self.assertEqual(self.run.offer(blank), "lost")
        status = self.link.status()
        self.assertEqual(status["revisions"], {"spare": 1})
        self.assertFalse(status["targets"] or status["watching"] or status["smart_arrows"])
        self.assertEqual(self.board.ink, saved)
        self.assertEqual(self.link.submit(spare)[0]["decision"], "duplicate")
        p, _ = self.frame(2)
        self.assertRaises(TargetLost, self.run.offer, p)
        self.assertFalse(self.link.pending)

    def test_human_takeover_surface_changes_and_close_fence_late_frames(self):
        for action in ("place", "surface", "stop", "close", "expiry"):
            p, s = self.start()
            if action == "place":
                self.board.place(100, 200)
            elif action == "surface":
                self.link.change_surface(True)
            elif action == "stop":
                self.link.disarm()
            elif action == "close":
                self.run.close()
            elif action == "expiry":
                self.now += 0.16
            late, _ = self.frame(1)
            self.assertRaises(TargetLost, self.run.offer, late)
            self.assertFalse(self.link.status()["targets"] or self.link.pending)
            self.assertFalse(self.run.reading)
            self.assertIsNone(self.run.source.match)
            self.run.close()
            self.run = VisualPass(clock=lambda: self.now)
            self.addCleanup(self.run.close)
            self.link = self.run.guide.link
            self.board = self.run.guide.board
            self.assertRaises(ValueError, self.run.offer, p, selection=s.star)

    def test_script_scores_against_future_truth_and_counts_lost_frames(self):
        for case in CASES:
            row = rehearse(case)
            self.assertEqual(row["measured"] + row["released_frames"], COUNT)
            self.assertEqual(row["duplicate_frames_suppressed"], 2)
            self.assertTrue(row["duplicate_cues_suppressed"])
            self.assertEqual(row["delivered"], 3)
            self.assertLess(row["prediction"]["mean_px"], row["last_position"]["mean_px"])
            self.assertEqual(row["prediction"]["count"], row["last_position"]["count"])
            self.assertEqual(row["drift"]["max_px"], 0.0)
            if case == "flight":
                self.assertIsNone(row["released_at"])
                self.assertEqual(row["prediction"]["count"], COUNT - 4)
            else:
                self.assertEqual(row["final_state"], "lost" if case == "cover" else "ambiguous")
                self.assertLess(row["released_at"], COUNT // 2)
                self.assertEqual(row["prediction"]["count"], row["measured"] - 2)
                if case == "cover":
                    self.assertEqual(row["released_at"], COVER_AT + 1)

    def test_visual_practice_is_explicit_and_mutually_exclusive(self):
        with patch("aurora_buddy_visual_panel.launch", return_value=0) as panel, patch(
            "aurora_buddy_visual_practice.execute", return_value=0
        ) as run, redirect_stderr(StringIO()):
            self.assertEqual(main(["--track-visual"]), 0)
            self.assertEqual(main(["--track-visual", "--headless", "--frame", "test.png"]), 0)
            for flags in (
                ["--track-dom"],
                ["--track-uia"],
                ["--track-card"],
                ["--record-card", "x.mp4"],
                ["--verify-card", "x.mp4"],
                ["--voice-track"],
                ["--frame", "demo.png"],
                ["--codex"],
                ["--continuous"],
                ["--seconds", "33"],
                ["--character", "Cinder owl"],
                ["--demo"],
                ["--dom-target", "review"],
            ):
                self.assertRaises(SystemExit, main, ["--track-visual", *flags])
            panel.assert_called_once()
            run.assert_called_once_with(Path("test.png"))

    def test_png_is_exclusive_and_never_written_on_failure(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stderr(StringIO()), patch(
            "aurora_buddy_visual_practice.rehearse"
        ) as fake:
            old = Path(folder) / "already.png"
            old.write_bytes(b"old")
            self.assertEqual(execute(old), 2)
            self.assertEqual(execute(old.with_suffix(".jpg")), 2)
            fake.assert_not_called()
            new = old.with_name("new.png")
            fake.side_effect = RuntimeError("interrupted")
            self.assertEqual(execute(new), 2)
            self.assertFalse(new.exists())

            def other(*a, **k):
                if not new.exists():
                    new.write_bytes(b"user")
                return {}

            fake.side_effect = other
            self.assertEqual(execute(new), 2)
            self.assertEqual(new.read_bytes(), b"user")
            self.assertEqual(old.read_bytes(), b"old")

    def test_visual_lease_conflict_closes_only_our_controller(self):
        first, second = Mock(), Mock()
        second.acquire.side_effect = ValueError("busy")
        with patch("aurora_buddy_visual_panel.DisplayLease", side_effect=[first, second]), patch(
            "tkinter.Tk"
        ) as win, redirect_stderr(StringIO()):
            self.assertEqual(launch(), 2)
        first.close.assert_called_once()
        second.close.assert_not_called()
        win.assert_not_called()


class PracticeWindow(TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Needs Tk for the local practice card: {exc}")
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.root.attributes("-alpha", 0)
        self.now = 50.0

        def clock():
            self.now += 0.00001
            return self.now

        self.app = VisualPractice(self.root, clock=clock)
        self.addCleanup(self.app.close)
        self.root.deiconify()
        self.root.update()

    def advance(self):
        self.root.after_cancel(self.app.timer)
        self.now += 1 / FPS
        self.app.tick(self.app.run)

    def test_automatic_crossing_never_reacquires_then_manual_selection_uses_new_view(self):
        a = self.app
        a.cases[2].invoke()
        old = a.run
        a.start("flight")
        self.assertIs(old, a.run)
        for _ in range(60):
            self.advance()
        self.assertTrue(old.done)
        self.assertEqual(old.reading["state"], "ambiguous")
        self.assertFalse(old.guide.link.status()["watching"])
        a.left.invoke()
        self.assertIs(old, a.run)
        for _ in range(20):
            self.advance()
        self.assertTrue(a.run.done)
        a.right.invoke()
        self.assertIsNot(a.run, old)
        self.assertNotEqual(old.source.view, a.run.source.view)
        self.assertTrue(old.source.closed)
        self.assertEqual(a.run.reading["bounds"], a.frame.star.xyxy)
        a.tick(old)
        self.assertEqual(a.run.source.count, 1)
        self.advance()
        self.assertEqual(a.index, 81)
        self.assertEqual(a.run.reading["state"], "measured")
        a.stop_button.invoke()
        self.assertFalse(a.run or a.timer)

    def test_cover_then_explicit_pick_and_expiry(self):
        a = self.app
        a.cases[1].invoke()
        old = a.run
        for _ in range(COVER_AT):
            self.advance()
        self.assertTrue(old.done)
        a.left.invoke()
        self.assertIs(a.run, old)
        for _ in range(UNCOVER_AT - COVER_AT + 6):
            self.advance()
        self.assertIs(old, a.run)
        self.assertTrue(old.done)
        a.right.invoke()
        self.assertIsNot(a.run, old)
        self.advance()
        self.assertEqual(a.index, UNCOVER_AT + 7)
        self.assertEqual(a.run.reading["bounds"], a.frame.star.xyxy)
        self.now += 0.25
        self.advance()
        self.assertFalse(a.run or a.timer)
        a.close()
        self.assertFalse(self.root.tk.call("after", "info"))

    def test_clicking_the_other_lantern_preserves_its_identity_until_stop(self):
        a = self.app
        a._pick(Mock(x=0, y=0))
        self.assertIsNone(a.run)
        u, v = a.frame.other.at(0.5, 0.5)
        a._pick(Mock(x=u * a.size[0] / SIZE[0], y=v * a.size[1] / SIZE[1]))
        self.assertEqual(a.run.reading["bounds"], a.frame.other.xyxy)
        for _ in range(4):
            self.advance()
        self.assertEqual(a.run.reading["bounds"], a.frame.other.xyxy)
        self.assertEqual(a.run.guide.link.delivered, 3)
        a.stop()
        self.assertIsNone(a.timer)

    def test_stop_and_focus_loss_cancel_only_the_local_pass(self):
        a = self.app
        a.start("flight")
        active = a.run
        with patch.object(a.root, "focus_displayof", return_value=None):
            a._leave(Mock(widget=a.root))
        self.assertFalse(a.run or a.timer)
        self.assertTrue(active.guide.link.closed)
        a.tick(active)
        self.assertFalse(a.run)
        for name in ("<Escape>", "<Left>", "<Right>", "1", "2", "3"):
            self.assertTrue(a.root.bind(name))
        widgets = a.cases + [a.stop_button, a.left, a.right]
        self.assertTrue(all(b.winfo_ismapped() for b in widgets))
        for left, right in zip(widgets, widgets[1:]):
            self.assertLessEqual(left.winfo_x() + left.winfo_width(), right.winfo_x())
