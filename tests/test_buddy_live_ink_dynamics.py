"""Compatibility, motion, transport, ownership and editing in the Windows route drawer."""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
import random
from types import SimpleNamespace as Event
from unittest import TestCase

import aurora_avatar_dynamics as motion
from aurora_avatar_markup import CueMailbox
from aurora_avatar_routes import Flight, build
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import guide
from aurora_buddy_ink_render import ASSETS, InkPainter
from aurora_buddy_live_ink import LiveInk, SCREEN, read_line
from aurora_buddy_motion_panel import PRESETS
from aurora_buddy_route_preview import prepare
from aurora_buddy_scene_file import Step, create, decode
from tests import test_buddy_live_ink as fixtures

GRAVEL = "gravel route 30 58 51 47 85 60 ms=6200 " + PRESETS["Gravel"]
BEND = (
    "flight route 23 42 44 51 67 26 82 65 curve=bezier a2=35,16 b2=36,49 b4=64,50 "
    "timing=25,5,80,92 band1=wave,y,20,1.75,15 band2=grain,normal,6,55 band3=bump,x,-28,58,7 "
    "band4=ripple,along,12,125,90 seed=492 spring=3,0.45,body ms=7800 | Watch the blue bend."
)
LINE = build((120, 500), ((880, 500),), (1280, 720), "straight")


def style(body):
    return motion.parse(dict(s.split("=", 1) for s in body.split()))


def timed(body, *, shape=LINE, seconds=6, area=SCREEN, pace="even"):
    config = style(body)
    return shape.timed(config, "bezier" if config and config.timing else pace, round(seconds * 1000), area)


class Dynamics(TestCase):
    def test_guide_phase_experiment_cancels_then_reinforces(self):
        for phase, amplitude in ((180, 0), (0, 20)):
            p = timed(f"band1=wave,y,10,2 band2=wave,y,10,2,{phase}", seconds=4)
            self.assertAlmostEqual(max(y for x, y in p.motion.offsets), amplitude, places=9)
            self.assertAlmostEqual(min(y for x, y in p.motion.offsets), -amplitude, places=9)

    def test_illustrated_layer_inputs_sum_to_the_unfiltered_response(self):
        p = timed(
            "timing=20,0,80,100 band1=ripple,y,20,10 band2=noise,y,5,4 "
            "band3=bump,y,-28,61,9 band4=wave,y,4,2.5",
            seconds=1.0,
        )
        track = p.motion
        lanes = [motion.band_samples(track, v, p.length) for v in track.profile.bands]
        self.assertTrue(any(val[0] != val[1] for val in zip(*lanes)))
        self.assertEqual(len(lanes[0]), len(track.offsets))
        for row, expected in zip(zip(*lanes), track.offsets):
            self.assertAlmostEqual(sum(row), expected[1], places=10)

    def test_untouched_route_and_old_command_digests(self):
        fixtures = {
            "r route 27 31 68.5 55": "57d583152c50215f0884a261e85a66c76e785d05751a543076e3f169dc95cd4d",
            "q route 25 47 83 58 curve=bezier a2=40.6,30.5 b2=67,73.7 pace=ease ms=5100": "02783935ef25ef8e46341fc73f15b22f79256e4ec63bff807ef6b9a249caff40",
            "a fly 86 52": "c0dac943c14e16538b3caab88af1638721085d34e5c036b5f0d41ac2085d2af4",
            "x flow 60": "ea8c5e2008702afb0ebfeca24e425bd0bff16728e935635289df7c0568e29631",
            "a path 24 30 46 58": "0956fa782dea7c37c9b8146234fa803d48bbc68457c9b2dbef519e6e7e518999",
        }
        for body, digest in fixtures.items():
            self.assertEqual(read_line(body).signature().hex(), digest)
        self.assertIs(LINE.timed(None, "even", 3200, SCREEN), LINE)
        self.assertIsNone(LINE.motion)

    def test_timing_monotone_and_invertible_at_extremes(self):
        rng = random.Random(78)
        clocks = [motion.timing("even", None), motion.timing("ease", None)]
        for coords in [
            (5, 0, 10, 0),
            (90, 100, 95, 100),
            (5, 0, 95, 100),
            (42, 50, 47, 50),
            *((10, rng.randrange(51), 90, rng.randrange(51, 101)) for _ in range(18)),
        ]:
            clocks.append(motion.timing("bezier", style("timing=" + ",".join(map(str, coords)))))
        for c in clocks:
            positions = [c.progress(t / 200) for t in range(201)]
            self.assertEqual(positions, sorted(positions))
            self.assertEqual((positions[0], positions[-1]), (0.0, 1.0))
            for i in range(1, 100):
                s = i / 100
                self.assertAlmostEqual(c.progress(c.arrival(s)), s, places=8)
                self.assertGreaterEqual(c.rates(s)[0], 0)

    def test_first_and_second_derivative_include_units_and_duration(self):
        for code in ("timing=10,4,59,98", "timing=28,0,88,100", "timing=10,10,90,90"):
            plan = timed(code)
            track = plan.motion
            for s in [0.09, 0.23, 0.47, 0.69, 0.96]:
                eps = 0.0001
                p = track.clock.progress
                speed, accel = track.rates(plan, s)
                a, b, c = [p(s + t) * plan.length for t in [-eps, 0, eps]]
                self.assertAlmostEqual(speed, (c - a) / (12 * eps), delta=0.002)
                self.assertAlmostEqual(accel, (c - 2 * b + a) / (6 * eps) ** 2, delta=0.02)
                half = timed(code, seconds=3).motion.rates(plan, s)
                self.assertAlmostEqual(half[0], speed * 2)
                self.assertAlmostEqual(half[1], accel * 4)
            self.assertIsNone(plan.trace)

    def test_canonical_order_precision_phase_and_seed(self):
        a = read_line(
            "a route 39 62 timing=25,0,75,100 band4=grain,y,5,30 band1=wave,x,-4,1.2,-90 spring=2,.4"
        )
        b = read_line(
            "a route 39.0 62.0 pace=bezier spring=2.0,0.40,body band1=wave,x,-4,1.20,270 "
            "band4=grain,y,05.0,30,0 seed=0037 timing=25.0,0,75,100"
        )
        self.assertEqual(a.signature(), b.signature())
        self.assertEqual(motion.decode(a.value[4].wire()), b.value[4])
        self.assertEqual(a.value[3], ())

    def test_wire_payloads_obey_mailbox_and_roundtrip(self):
        mailbox = CueMailbox(clock=lambda: 1.0)
        raw = [
            "test",
            "move",
            "route",
            "bezier",
            "bezier",
            "250,400/780,480",
            "b1=375,230",
            "motion:timing=25,0,75,100/band3=wave,y,10,1.50,360/spring=3,.4",
            4000,
        ]
        self.assertFalse(mailbox.offer(raw)["duplicate"])
        raw[-2] = "motion:spring=3,0.4,body/band3=wave,y,10,1.5/timing=25,0,75,100"
        self.assertTrue(mailbox.offer(raw)["duplicate"])
        CueMailbox.validate(json.loads(json.dumps(mailbox.snapshot())))
        for invalid in (
            "motion:",
            "motion:unknown=2",
            "motion:x=1/" * 51,
            "motion:seed=3",
            "motion:timing=10,20,70,80/timing=10,20,70,80",
            "motion:band1=wave,y,2,1",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                mailbox.offer(["bad", *raw[1:-2], invalid, 3500])
        with self.assertRaises(ValueError):
            motion.decode(None)

    def test_spatial_vs_time_and_layer_sum(self):
        timewave = "band1=wave,y,8,1"
        terrain = "band2=ripple,y,12,128,90"
        for domain in ("ripple", "grain", "bump"):
            field = f"band4={domain},y,6," + ("43,7" if domain == "bump" else "47,33")
            a = timed(field, seconds=3)
            b = timed(field, seconds=6)
            for t in (0.2, 0.43333333333333335, 0.6):
                self.assertAlmostEqual(a.motion.offset(t)[1], b.motion.offset(t)[1], places=8)
        left = timed(timewave)
        right = timed(terrain)
        both = timed(timewave + " " + terrain)
        self.assertAlmostEqual(left.motion.offset(0.375)[1], 8.0)
        self.assertAlmostEqual(timed(timewave, seconds=3).motion.offset(0.75)[1], 8.0)
        for n in range(18, 120):
            t = n / 144
            x = left.motion.offset(t)[1] + right.motion.offset(t)[1]
            self.assertAlmostEqual(both.motion.offset(t)[1], x)

    def test_seed_scrub_order_and_snapshot_independence(self):
        body = "band1=noise,x,5,2.6 band2=grain,y,8,30 spring=3,.73,bands"
        a = timed(body + " seed=379")
        old = [a.position(t / 143, "even") for t in range(144)]
        b = timed(body + " seed=379")
        order = list(range(144))
        random.Random(3).shuffle(order)
        for t in order:
            self.assertEqual(b.position(t / 143, "even"), old[t])
        self.assertNotEqual(timed(body + " seed=380").position(0.3, "even"), a.position(0.3, "even"))

    def test_oscillator_matches_known_critical_step_and_settles(self):
        for damping in (0.1, 0.35, 1, 1.4, 2.0):
            a, b, c, d = motion.spring_step(3, damping, 1 / 120)
            x, v = 1.0, 0.0
            samples = []
            for i in range(720):
                x, v = a * x + b * v, c * x + d * v
                samples.append(x)
                if damping == 1:
                    time = (i + 1) / 120
                    w = math.tau * 3
                    self.assertAlmostEqual(x, (1 + w * time) * math.exp(-w * time), places=11)
            self.assertLess(abs(x), 0.0001)
            self.assertEqual(min(samples) < 0, damping < 1)

    def test_body_spring_reacts_to_inertia_and_bands_filter_only_input(self):
        body = timed("spring=2,.4", pace="ease")
        self.assertTrue(any(abs(x) > 1 for x, y in body.motion.offsets))
        self.assertTrue(all(abs(y) < 0.00001 for x, y in body.motion.offsets))
        bands = timed("band1=bump,y,-33,46,4 spring=2.5,.25,bands", pace="ease")
        self.assertTrue(all(abs(x) < 0.00001 for x, y in bands.motion.offsets))
        self.assertLess(min(y for x, y in bands.motion.offsets), -8)
        self.assertGreater(max(y for x, y in bands.motion.offsets), 2)

    def test_contact_points_endpoints_and_stationary_leg(self):
        for curve in ("straight", "smooth", "bezier"):
            plan = build((180, 300), ((180, 300), (220, 480), (680, 220), (180, 300)), (1700, 970), curve)
            p = timed(PRESETS["Gravel"], shape=plan)
            self.assertEqual(len(p.guide.arrivals), len(p.stops))
            for i, station in enumerate(p.arrivals):
                t = p.motion.clock.arrival(station / p.length)
                self.assertLess(math.dist(p.motion.point(p, t), p.stops[i]), 1e-6)
                self.assertLess(math.dist(p.guide.at(p.guide.arrivals[i] / p.guide.length), p.stops[i]), 1e-6)
            self.assertEqual(p.motion.point(p, 0), p.stops[0])
            self.assertEqual(p.motion.point(p, 1), p.stops[-1])
        q = timed(PRESETS["Spring"], shape=build((400, 400), ((400, 400),), (1280, 720), "straight"))
        self.assertEqual(q.position(0.5, "bezier"), (400, 400))
        self.assertFalse(q.motion.offsets)

    def test_combined_limit_and_edge_crop_across_scales(self):
        profile = "band1=wave,x,48,2 band2=wave,y,48,1 band3=noise,along,48,3 band4=bump,normal,48,52,10 spring=5,0.1"
        for w, h in [(1280, 720), (2560, 1440), (3840, 2160), (950, 1080)]:
            route = build((220, 250), ((740, 250), (790, 720), (240, 750)), (w, h), "straight")
            p = timed(profile, shape=route, area=(200, 250, 800, 750))
            for k in range(361):
                t = k / 360
                point = p.motion.point(p, t)
                self.assertTrue(w * 0.2 - 1e-5 <= point[0] <= w * 0.8 + 1e-5)
                self.assertTrue(h * 0.25 - 1e-5 <= point[1] <= h * 0.75 + 1e-5)
                self.assertLessEqual(math.dist(point, route.at(t)), motion.MAX_OFFSET * p.motion.scale + 1e-6)

    def test_unresolved_grain_does_not_alias_over_a_long_fast_route(self):
        p = timed("band1=grain,y,37,8", seconds=0.5)
        self.assertLess(max(abs(p.motion.point(p, x / 60)[1] - 360) for x in range(61)), 0.00001)

    def test_motion_options_invalid_and_declared_limits(self):
        for tail in (
            "timing=1,0,88,100",
            "pace=bezier",
            "timing=20,0,21,90",
            "timing=20,70,80,30",
            "timing=20,30,70,80 pace=even",
            "timing=20,0,70,99.999",
            "band1=wave,y,0,1",
            "band1=wave,z,11,2",
            "band1=grain,x,22,-2",
            "band0=wave,x,5,2",
            "band5=wave,x,5,2",
            "band1=wave,x,20,nan",
            "band1=bump,x,10,88,45",
            "band1=ripple,along,-49,20",
            "band1=noise,x,5,0",
            "band2=wave,normal,8,5 band2=wave,y,3,9",
            "band1=wave,x,8,11",
            "spring=1.5,inf",
            "spring=2,0",
            "spring=3,0.5,bands",
            "spring=1,0.5,anything",
            "seed=9",
            "seed=10000 band1=grain,x,1,16",
            "seed=-1 band1=noise,y,1,2",
            "timing=__import__('os')",
            "ms=501 band2=math.sin(t),x,5,1",
        ):
            with self.subTest(tail=tail), self.assertRaises(ValueError):
                read_line("r route 52 43 " + tail)


class Live(TestCase):
    def setUp(self):
        self.seconds = 3.0
        self.q = q = LiveInk(clock=lambda: self.seconds)
        self.addCleanup(q.close)
        self.size = (1920, 1080)
        q.show(*self.size)
        self.seconds += 0.1

    def test_live_redirect_uses_physical_view_even_after_a_different_preview(self):
        self.q.hide()
        self.q.show(900, 1600)
        self.seconds += 0.1
        q = self.q
        q.submit("f fly 80 50 ms=1000 bend=-54 drift=0")
        self.seconds += 0.5
        prior = q.board.character_frame((900, 1600))[0]
        other = q.board.character_frame((1280, 720))[0]
        self.assertGreater(math.dist(prior, other), 10)
        self.assertEqual(q.submit("n fly 70 32"), "accepted")
        current = q.board.motion.move
        self.assertEqual(current.origin, prior)
        self.assertLess(math.dist(q.board.character_frame((900, 1600))[0], prior), 1e-8)
        self.assertEqual(q.submit("n fly 70 32"), "duplicate")
        self.assertIs(q.board.motion.move, current)

    def test_change_from_profile_to_ordinary_flight_and_back_keeps_continuity(self):
        q = self.q
        q.hide()
        size = (1000, 1000)
        q.show(*size)
        self.seconds += 0.15
        q.submit(GRAVEL)
        for line in ("next fly 38 37", "hop route 43 65 68 23 pace=ease", BEND):
            self.seconds += 0.55
            prior = q.board.character_frame(size)[0]
            self.assertEqual(q.submit(line), "accepted")
            self.assertLess(math.dist(q.board.character_frame(size)[0], prior), 1e-7)
            self.assertLess(math.dist(q.board.motion.move.origin, prior), 1e-7)
            self.assertEqual(q.submit(line), "duplicate")

    def test_high_level_preview_matches_a_live_clock_across_repeated_frames(self):
        q = self.q
        q.submit("area region 10 12 90 91")
        self.seconds += 0.05  # A caption needs a fresh stamp after the surface cutoff.
        preview = prepare(q, read_line(BEND), self.size)
        self.assertEqual(len(q.used), 1)
        start = self.seconds
        self.assertEqual(q.submit(BEND), "accepted")
        move = q.board.motion.move
        track = move.flight[0]
        plan = track.plan(move.origin, self.size)
        self.assertEqual(preview.plan, plan)
        for k in range(194):
            t = k / 193
            self.seconds = start + 7.8 * t
            q.tick()
            position = q.board.character_frame(self.size)[0]
            self.assertLess(math.dist(position, preview.plan.position(t, preview.pace)), 1e-6)
            self.assertIs(plan, track.plan(move.origin, self.size))
            self.assertEqual(q.board.character_frame(self.size)[0], position)
        status = q.cue_status()["route"]
        self.assertEqual(status["motion"]["progress"], 1)
        self.assertNotIn("Watch the blue bend", json.dumps(status))
        self.assertEqual(len(q.used), 2)
        self.assertFalse(q.groups)

    def test_caption_at_exact_cutoff_disarms_and_does_not_reopen_on_retry(self):
        q = self.q
        q.submit("area region 10 12 90 91")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            q.submit(BEND)
        self.assertFalse(q.active_route or q.board.listening or q.board.motion.move)
        self.seconds += 0.05
        q.show(*self.size)
        self.seconds += 0.05
        self.assertEqual(q.submit(BEND), "duplicate")
        self.assertFalse(q.active_route or q.board.motion.move)

    def test_reordered_retry_conflicts_and_auto_id_never_reset_deadlines(self):
        q = self.q
        first = "a route 75 59 timing=30,0,71,100 band3=wave,x,7,2 spring=2,.5"
        retry = "route 75.0 59.0 band3=wave,x,7.0,2,360 timing=30.0,0,71,100 spring=2,0.50,body"
        self.assertEqual(q.submit(first), "accepted")
        before = q.board.motion.move
        self.seconds += 0.3
        draft = prepare_entry(retry, q.used, automatic=True)
        self.assertEqual(draft.state(q.used), "duplicate")
        self.assertEqual(q.submit(draft.line), "duplicate")
        for field, changed in [
            ("30,0", "35,0"),
            ("7,2", "8,2"),
            ("spring=2", "spring=3"),
            ("wave", "noise"),
            ("x,", "y,"),
        ]:
            with self.assertRaises(ValueError):
                q.submit(first.replace(field, changed))
        self.assertIs(q.board.motion.move, before)
        self.assertEqual(len(q.used), 1)
        q.submit("b stop_motion")
        self.assertFalse(q.active_route)
        self.assertEqual(q.submit(first), "duplicate")
        self.assertFalse(q.active_route)

    def test_invalid_profiles_do_not_partially_replace_an_existing_flight(self):
        q = self.q
        q.submit(GRAVEL)
        prior = q.active_route
        for tail in ("timing=40,20,30,10", "spring=10,.3", "band1=noise,y,-70,10", "band4=bump,x,30,0,4"):
            with self.assertRaises(ValueError):
                q.submit("try route 35 47 " + tail)
        self.assertIs(q.active_route, prior)
        self.assertEqual(list(q.used), ["gravel"])
        self.assertEqual(q.submit("try route 54 40 spring=2,1"), "accepted")
        self.assertIsNot(q.active_route, prior)

    def test_disarmed_surface_or_clear_drops_motion_without_unspending(self):
        for mode in ("clear", "hide", "resize", "region", "expiry"):
            with self.subTest(mode=mode):
                q = LiveInk(clock=lambda: self.seconds)
                self.addCleanup(q.close)
                q.show(*self.size)
                self.seconds += 0.1
                q.submit(GRAVEL)
                if mode == "hide":
                    q.hide()
                    q.show(*self.size)
                elif mode == "resize":
                    q.link.viewport = (1080, 1440)
                elif mode == "clear":
                    q.submit("x clear")
                elif mode == "expiry":
                    self.seconds += 16
                else:
                    q.submit("x region 10 20 70 90")
                self.seconds += 0.1
                q.tick()
                self.assertFalse(q.active_route or q.board.motion.move)
                self.assertEqual(q.submit(GRAVEL), "duplicate")
                self.assertNotIn("route", q.cue_status())

    def test_steady_avoids_projected_movement_and_preserves_other_effects(self):
        q = self.q
        q.board.reduced = True
        q.submit("c flow wave 13 64 76 74")
        q.submit("m ring 15 25")
        q.submit(GRAVEL)
        self.seconds += 1
        self.assertEqual(q.board.character_frame(self.size)[0], q.board.avatar_at)
        self.assertTrue(q.cue_status()["route"]["steady"])
        q.submit("stop stop_motion")
        self.assertIn("m", q.groups)
        self.assertIn("c", q.flows.live)

    def test_guarded_projection_and_guide_cache(self):
        q = self.q
        painter = InkPainter((960, 540))
        before = painter.paint(q, changes_only=True).tobytes()
        q.route_preview = prepare(q, read_line(GRAVEL), self.size)
        on = painter.paint(q, changes_only=True).tobytes()
        self.assertNotEqual(on, before)
        self.assertIsNone(painter.paint(q, changes_only=True))
        q.route_preview = None
        self.assertEqual(before, painter.paint(q, changes_only=True).tobytes())
        self.assertFalse(q.used)

    def test_examples_recording_retarget_and_scene_stop(self):
        q = self.q
        sc = decode(
            create("recording", [Step(0, BEND), Step(15, BEND), Step(3500, "x stop_motion")], 4000).encode()
        )
        self.assertEqual(len(sc.steps), 2)
        q.scenes.stage(q, sc)
        self.assertEqual(q.submit("replay recall " + sc.tag), "accepted")
        self.assertTrue(q.active_route)
        status = q.cue_status()["route"]
        self.assertEqual(status["motion"]["timing_pct"], [25, 5, 80, 92])
        self.assertEqual(len(status["motion"]["bands"]), 4)
        self.seconds += 1.0
        q.submit("interrupt stop_scene replay")
        q.tick()
        self.assertFalse(q.active_route or q.board.motion.move)
        self.seconds += 4
        q.scenes.advance(q)
        self.assertFalse(q.active_route)
        self.assertEqual(q.submit("replay recall " + sc.tag), "duplicate")
        self.assertFalse(q.active_route)

    def test_automatic_comet_watch_and_explicit_lock_survive_a_dynamic_flight(self):
        q = self.q
        q.submit("c comet 30 20 75 80 @sky")
        self.assertEqual(list(q.used), ["c"])
        self.assertEqual(q.tracking_status()["gaze"], "c@1")
        self.seconds += 0.18
        first = q.board.motion.watch.target.position(q.board.suggestions, self.seconds, False)
        q.submit("eyes look_at c@1")
        q.submit("d comet 15 25 32 44 @sky")
        q.submit(GRAVEL)
        self.assertEqual(q.tracking_status()["gaze"], "c@1")
        seen = set()
        for _ in range(8):
            self.seconds += 0.18
            position, pose = q.board.character_frame(self.size)
            point = q.board.motion.watch.target.position(q.board.suggestions, self.seconds, False)
            self.assertNotEqual(point, first)
            theta = math.degrees(
                math.atan2((position[1] - point[1]) * self.size[1], (point[0] - position[0]) * self.size[0])
            )
            self.assertEqual(pose.gaze, round(theta) % 360)
            seen.add(pose.gaze)
        self.assertGreater(len(seen), 2)
        q.submit("free release_gaze")
        self.assertIsNone(q.board.motion.watch)
        self.assertIsNotNone(q.active_route)

    def test_full_geometry_reused_for_half_pixel_render_and_status(self):
        q = self.q
        q.submit(BEND)
        self.seconds += 1.72
        move = q.board.motion.move
        flight = move.flight[0]
        plan = flight.plan(move.origin, self.size)
        xy = q.board.character_frame(self.size)[0]
        half = tuple(v // 2 for v in self.size)
        self.assertEqual(q.board.character_frame(half)[0], xy)
        InkPainter(half).paint(q)
        q.cue_status()
        self.assertIs(plan, flight.plan(move.origin, self.size))

    def test_headless_example_and_machine_guide(self):
        report = rehearse(io.BytesIO((ASSETS / "motion-lab.jsonl").read_bytes()))
        self.assertEqual((report["accepted"], report["duplicates"]), (3, 1))
        self.assertEqual(report["route"]["motion"]["spring"]["scope"], "bands")
        self.assertEqual(report["route"]["motion"]["seed"], 37)
        self.assertFalse(report["marks"] or report["recording"] or report["projected"])
        static = guide()
        self.assertIn("timing=", static["entry"]["motion"])
        examples = [v for v in static["topics"]["Cinder"]["examples"] if "band1=" in v]
        self.assertGreaterEqual(len(examples), 2)
        for i, line in enumerate(examples):
            self.assertEqual(self.q.submit(f"ex{i} " + line), "accepted")


class Controls(TestCase):
    setUp = fixtures.Controls.setUp
    show = fixtures.Controls.show

    def open(self, *, hidden=False):
        if not hidden:
            self.show()
        b = self.bar
        b.route_button.invoke()
        self.root.update()
        p = b.routes
        p.motion.tab.invoke()
        self.root.update()
        self.assertTrue(p.motion.opened and p.motion.chart.winfo_ismapped())
        self.assertFalse(p.map.winfo_ismapped())
        return p, p.motion

    def test_preview_without_show_and_scrub_never_sends(self):
        p, m = self.open(hidden=True)
        m.examples["Gravel"].invoke()
        self.root.update()
        self.assertEqual(str(m.action["state"]), "disabled")
        self.assertTrue(p.preview.plan.motion)
        m.play.invoke()
        self.clock += 0.75
        p.sync()
        self.assertAlmostEqual(m.at, 0.75 / 3.8)
        m.scrub(0.33)
        self.assertIsNone(m.started)
        self.assertEqual(m.at, 0.33)
        self.assertFalse(self.bar.ink.used or self.bar.ink.route_preview)
        self.show()
        self.assertTrue(self.bar.ink.route_preview.plan.motion)
        m.action.invoke()
        self.assertEqual(len(self.bar.ink.used), 1)
        self.assertFalse(p.visible() or m.opened)

    def test_layers_and_distance_switch_leave_the_clock_and_draft_alone(self):
        p, m = self.open(hidden=True)
        m.example("Gravel")
        m.play.invoke()
        self.clock += 0.7
        p.sync()
        before = (m.started, m.at, m.values(), p.entry().cmd)
        m.compare_button.invoke()
        self.assertEqual(m.view.get(), "Layers")
        self.assertEqual(set(m.inputs), {1, 2, 3})
        lane = m.path.find_withtag("band3")
        self.assertEqual(len(lane), 1)
        timed = m.path.coords(lane[0])
        m.distance.invoke()
        spaced = m.path.coords(m.path.find_withtag("band3")[0])
        self.assertNotEqual(timed[::2], spaced[::2])
        self.assertEqual(timed[1::2], spaced[1::2])
        idx = spaced[1::2].index(max(spaced[1::2]))
        left, end = m.layout[:2]
        self.assertAlmostEqual((spaced[2 * idx] - left) / (end - left), 0.58, delta=0.01)
        m.compare_button.invoke()
        self.assertEqual(m.view.get(), "Path")
        self.assertEqual((m.started, m.at, m.values(), p.entry().cmd), before)
        self.assertFalse(self.bar.ink.used or self.bar.ink.route_preview)

    def test_muting_keeps_typed_settings_and_restoring_keeps_numbered_seed(self):
        p, m = self.open()
        m.example("Gravel")
        m.layers[1][2].set("7.25")
        m.compare_button.invoke()
        before = m.inputs[2]
        cmd = p.entry().cmd
        m.checks[1].invoke()
        self.assertEqual(set(m.inputs), {1, 3})
        self.assertNotIn("band2=", m.settings())
        self.assertNotIn("seed=", m.settings())
        self.assertEqual(m.layers[1][2].get(), "7.25")
        self.assertEqual(str(m.fields[1][2]["state"]), "disabled")
        m.history(-1)
        self.assertEqual(p.entry().cmd, cmd)
        m.history(1)
        self.assertNotIn(2, m.inputs)
        m.checks[1].invoke()
        self.assertEqual(m.inputs[2], before)
        self.assertEqual(p.entry().cmd, cmd)
        self.assertFalse(self.bar.ink.used)

    def test_use_checkboxes_reflect_only_active_layers(self):
        p, m = self.open(hidden=True)
        self.assertFalse(any(v.get() for v in m.include))
        m.example("Float")
        self.assertEqual([v.get() for v in m.include], [True, True, False, False])
        m.layers[0][0].set("Off")
        m.pick_kind(0)
        self.assertFalse(m.include[0].get())
        self.assertEqual(str(m.checks[0]["state"]), "disabled")
        m.history(-1)
        self.assertTrue(m.include[0].get())
        m.example("Reset motion")
        self.assertFalse(any(v.get() for v in m.include))
        self.assertFalse(p.preview.plan.motion or self.bar.ink.used)

    def test_muting_last_input_of_bands_spring_blocks_flight_until_resolved(self):
        p, m = self.open()
        m.example("Gravel")
        for box in m.checks[:3]:
            box.invoke()
        self.assertFalse(p.preview)
        self.assertIn("Tick a layer", m.note["text"])
        m.action.invoke()
        self.assertFalse(self.bar.ink.used)
        m.scope.set("Off")
        self.assertTrue(p.preview)
        self.assertFalse(p.preview.plan.motion.profile.bands)
        m.checks[2].invoke()
        line = p.command(p.draft)
        self.assertNotIn("band1=", line)
        self.assertIn("band3=", line)
        m.action.invoke()
        self.assertEqual(len(self.bar.ink.used), 1)

    def test_muted_row_reselects_kind_and_previous_plot_restores(self):
        p, m = self.open(hidden=True)
        m.view.set("Speed")
        m.inspect()
        m.compare_button.invoke()
        self.assertFalse(m.inputs)
        m.example("Float")
        self.assertIn("slowly", m.note["text"])
        m.checks[0].invoke()
        m.layers[0][0].set("Grain")
        m.pick_kind(0)
        self.assertTrue(m.include[0].get())
        self.assertEqual(set(m.inputs), {1, 2})
        m.compare_button.invoke()
        self.assertEqual(m.view.get(), "Speed")
        self.assertFalse(self.bar.ink.used)

    def test_inspection_plots_do_not_change_clock_or_submit(self):
        p, m = self.open()
        m.example("Gravel")
        m.scrub(0.4)
        self.root.update()
        issued = p.entry().cmd
        for name in ("Speed", "Accel", "Offset X", "Offset Y", "Path"):
            m.view.set(name)
            m.inspect()
            self.root.update()
            self.assertTrue(m.path.find_withtag("cinder"))
            self.assertEqual(p.entry().cmd, issued)
            self.assertEqual(m.at, 0.4)
            if name != "Path":
                self.assertTrue(math.isfinite(m.scale_values(p.preview.plan, 0.4)))
            if name == "Offset Y":
                base = p.preview.plan
                xy = base.motion.point(base, 0.4)
                origin = base.at(base.motion.clock.progress(0.4))
                self.assertAlmostEqual(m.scale_values(base, 0.4), (xy[1] - origin[1]) / base.motion.scale)
        self.assertFalse(self.bar.ink.used or self.bar.ink.active_route)

    def test_existing_idle_refresh_runs_preview_without_arming_or_accelerating_the_pipe(self):
        p, m = self.open(hidden=True)
        m.example("Float")
        m.play.invoke()
        b = self.bar
        self.clock += 1.0
        b.refresh()
        self.root.after_cancel(b.timer)
        b.timer = None
        self.assertAlmostEqual(m.at, 1 / 3.8)
        self.assertFalse(b.layer or b.ink.board.listening or b.ink.used or b.ink.route_preview)
        b.steady.set(True)
        b.changed()
        self.assertIsNone(m.started)
        self.assertEqual(str(m.play["state"]), "disabled")
        b.steady.set(False)
        b.changed()
        self.assertEqual(str(m.play["state"]), "normal")
        m.toggle_play()
        self.clock += 0.35
        p.close()
        b.refresh()
        self.root.after_cancel(b.timer)
        b.timer = None
        self.assertFalse(m.opened or m.started or b.ink.used)

    def test_graph_drag_clamped_history_and_keyboard(self):
        p, m = self.open()
        before = p.draft
        x, y = m.chart_handles[0]
        m.press(Event(x=x, y=y))
        m.move(Event(x=x + 20, y=y - 30))
        self.assertTrue(m.drag)
        self.assertEqual(str(m.action["state"]), "disabled")
        m.release(Event(x=x + 20, y=y - 30))
        self.assertIsNone(m.drag)
        after = m.values()
        self.assertEqual(after[0], 2)
        self.assertTrue(p.preview.plan.motion)
        self.assertEqual(len(m.undo), 1)
        p.history(-1)
        self.assertFalse(p.preview.plan.motion)
        p.history(1)
        self.assertEqual(after, m.values())
        m.nudge(Event(keysym="b", state=0))
        m.nudge(Event(keysym="Down", state=1))
        self.assertEqual(m.handles()[3], 9990)
        m.modify(-10000, -130)
        self.assertEqual(m.handles()[2], m.handles()[0] + 500)
        self.assertEqual(m.handles()[3], m.handles()[1])
        self.assertFalse(self.bar.ink.used or p.past)
        self.assertEqual(p.draft, before)

    def test_cancel_off_graph_stale_change_and_session_end(self):
        p, m = self.open()
        m.example("Float")
        original = m.values()
        for mode in ("off", "cancel", "stale", "hide"):
            x, y = m.chart_handles[1]
            m.press(Event(x=x, y=y))
            m.move(Event(x=x - 15, y=y + 20))
            self.assertNotEqual(m.values(), original)
            if mode == "off":
                m.release(Event(x=-5, y=0))
            elif mode == "stale":
                self.bar.issue("new face wink")
                p.sync()
            elif mode == "hide":
                self.bar.hide()
            else:
                m.cancel()
            self.assertFalse(m.drag)
            if mode != "hide":
                self.assertEqual(m.values(), original)
        self.assertFalse(m.opened or m.started or m.undo or self.bar.ink.route_preview)
        self.assertEqual(len(self.bar.ink.used), 1)

    def test_grips_retire_and_token_is_invalid_when_motion_opens(self):
        p, m = self.open()
        m.toggle()
        self.root.update()
        p.cursor.invoke()
        self.assertEqual(p.grips.mode, "virtual")
        token = p.grips.status()["route_cursor"]["token"]
        m.toggle()
        self.root.update()
        self.assertFalse(p.grips.available())
        self.assertEqual(p.grips.mode, "off")
        with self.assertRaises(ValueError):
            p.grips.offer(dict(token=token, x=31, y=56, target="p1"))
        self.assertFalse(self.bar.ink.used)
        m.toggle()
        self.assertEqual(p.grips.mode, "off")

    def test_settings_cannot_break_command_or_reuse_a_stale_press(self):
        p, m = self.open()
        m.example("Gravel")
        p.arm(None)
        m.rate.set("3.2")
        p.fly()
        self.assertFalse(self.bar.ink.used)
        for v in ["x", "-1", "3 | caption", "3 seed=5", "2,1", "1e3"]:
            m.rate.set(v)
            self.assertIsNone(p.preview)
            self.assertEqual(str(m.action["state"]), "disabled")
            self.assertIsNone(self.bar.ink.route_preview)
            m.action.invoke()
        m.rate.set("2")
        self.assertTrue(p.preview.plan.motion)
        self.assertFalse(self.bar.ink.used)
        self.bar.line.set("n face wink")
        p.refresh()
        self.assertEqual(str(m.write["state"]), "disabled")
        p.write()
        self.assertEqual(self.bar.line.get(), "n face wink")

    def test_round_trip_both_beziers_automatic_retries_and_conflict(self):
        p, m = self.open()
        b = self.bar
        b.line.set(BEND)
        p.load()
        self.root.update()
        self.assertTrue(p.bezier.get())
        self.assertTrue(p.preview.plan.motion)
        self.assertEqual(m.mode.get(), "Bézier")
        p.write()
        self.assertEqual(b.draft().cmd, read_line(BEND))
        self.assertEqual(b.issue(BEND), "accepted")
        self.assertEqual(b.issue(BEND), "duplicate")
        b.route_button.invoke()
        self.root.update()
        b.line.set(BEND)
        p.load()
        self.assertTrue(p.key)
        m.tab.invoke()
        self.root.update()
        m.action.invoke()
        self.assertEqual(len(b.ink.used), 1)
        self.assertIn("Duplicate", b.message.get())
        m.example("Spring")
        m.action.invoke()
        self.assertEqual(len(b.ink.used), 1)
        self.assertIn("conflict", b.message.get())

    def test_flow_switch_preserves_profile_and_reset_respects_geometry(self):
        p, m = self.open()
        p.ms.set("5850")
        m.example("Spring")
        self.assertTrue(m.opened)
        flight = p.entry().cmd
        p.flow.switch("wave")
        self.assertFalse(m.opened)
        self.assertEqual(p.entry().cmd.tool, "path_flow")
        self.assertNotIn("spring=", p.command(p.draft))
        p.flow.switch("")
        self.assertEqual(p.entry().cmd, flight)
        m.toggle()
        m.example("Reset motion")
        self.assertEqual(p.entry().cmd.value, ("smooth", "even", 5850))
        self.assertEqual(p.entry().cmd.coords, flight.coords)
        m.back.invoke()
        p.controls["pace"].invoke()
        self.assertEqual(p.entry().cmd.value[1], "ease")

    def test_band_choices_and_spring_limits(self):
        p, m = self.open()
        for name in ("Noise", "Grain", "Wave", "Ripple", "Bump", "Off"):
            m.layers[0][0].set(name)
            m.pick_kind(0)
            self.assertIsNotNone(p.preview)
            self.assertEqual(bool(p.preview.plan.motion), name != "Off")
        m.scope.set("Bands")
        self.assertFalse(p.preview)
        m.scope.set("Body")
        self.assertTrue(p.preview.plan.motion)
        m.seed.set("1234")
        self.assertNotIn("seed=", p.command(p.draft))
        self.assertFalse(self.bar.ink.used)

    def test_steady_play_toggle_and_automatic_expiration(self):
        p, m = self.open()
        m.example("Gravel")
        m.play.invoke()
        self.bar.ink.board.reduced = True
        p.sync()
        self.assertFalse(m.started)
        self.assertEqual(str(m.play["state"]), "disabled")
        self.assertEqual(str(m.action["state"]), "disabled")
        self.bar.ink.board.reduced = False
        p.sync()
        m.play.invoke()
        self.clock += 10.0
        p.sync()
        self.assertEqual(m.at, 1)
        self.assertIsNone(m.started)
        self.assertFalse(self.bar.ink.used)

    def test_record_only_accepted_flight_and_interrupt_from_compact(self):
        b = self.bar
        self.show()
        b.scenes.record()
        b.route_button.invoke()
        self.root.update()
        p = b.routes
        m = p.motion
        m.tab.invoke()
        self.root.update()
        m.example("Float")
        m.scrub(0.3)
        self.assertFalse(b.scenes.take.rows)
        m.action.invoke()
        b.draw()
        line = b.scenes.take.rows[0].line
        self.assertIn("band2=", line)
        self.assertEqual(b.issue(line), "duplicate")
        self.assertEqual(len(b.scenes.take.rows), 1)
        b.toggle_size()
        self.root.update()
        self.assertTrue(p.stop.winfo_ismapped())
        p.stop.invoke()
        b.draw()
        self.assertFalse(b.ink.active_route or b.ink.board.motion.move)
        self.assertEqual(b.issue(line), "duplicate")
        self.assertFalse(b.ink.active_route)
