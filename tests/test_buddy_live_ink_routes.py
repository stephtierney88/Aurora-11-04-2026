"""Route geometry, non-dispatching previews, editing, replay and shared receipts."""

import io
import json
import math
import random
from types import SimpleNamespace
from unittest import TestCase

from aurora_avatar_markup import CueMailbox, validate_hold
from aurora_avatar_routes import build, check_points, pack, unpack
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_render import ASSETS, InkPainter
from aurora_buddy_link import parse_offer
from aurora_buddy_live_ink import LiveInk, read_line
from aurora_buddy_route_panel import Draft, EXAMPLE, decimal
from aurora_buddy_route_preview import Preview, crosses, prepare
from aurora_buddy_scene_file import Step, create, decode
from tests import test_buddy_live_ink as fixtures


DEFAULT = "q route 28.8 24.4 46.4 36.5 63.3 16.2 82.6 28.6"
TUNED = "r route 26 54 42 43 53 68 72.5 65 curve=smooth pace=ease ms=7800 | Around the bend."


class Geometry(TestCase):
    def test_straight_legs_share_time_in_proportion_to_physical_distance(self):
        plan = build((100, 200), ((300, 200), (300, 600)), (1800, 900), "straight")
        self.assertEqual(plan.length, 720)
        self.assertEqual(plan.arrivals, (0, 360, 720))
        self.assertEqual(plan.position(0.5, "even"), (300, 200))
        self.assertEqual(plan.position(0.25, "even"), (200, 200))
        self.assertLess(plan.position(0.25, "ease")[0], 200)
        self.assertGreater(plan.position(0.75, "ease")[1], 400)
        self.assertEqual(plan.position(1, "ease"), (300, 600))

    def test_knots_and_bounds_on_wide_tall_and_reversed_legs(self):
        rng = random.Random(447)
        for size in ((900, 1600), (3840, 2160), (3440, 1440), (800, 600)):
            for _ in range(40):
                points = tuple((rng.randrange(101, 900), rng.randrange(101, 900)) for _ in range(8))
                path = build((150, 650), points, size, "smooth")
                self.assertEqual(len(path.arrivals), 9)
                self.assertLessEqual(len(path.samples), 1 + 8 * 512)
                for p, stop in zip(path.stops, path.arrivals):
                    self.assertLess(math.dist(path.at(stop / path.length), p), 1e-8)
                j = 0
                for a, b, end in zip(path.stops, path.stops[1:], path.arrivals[1:]):
                    while j < len(path.samples) and path.lengths[j] <= end:
                        for x, y, actual in zip(a, b, path.samples[j]):
                            self.assertLessEqual(min(x, y) - 1e-8, actual)
                            self.assertLessEqual(actual, max(x, y) + 1e-8)
                        j += 1
                self.assertEqual(j, len(path.samples))

    def test_smooth_bends_and_return_to_origin(self):
        path = build((155, 650), EXAMPLE, (1280, 720), "smooth")
        straight = build((155, 650), EXAMPLE, (1280, 720), "straight")
        self.assertGreater(path.length, straight.length)
        self.assertGreater(len(path.samples), len(straight.samples))
        path = build((100, 200), ((100, 200), (500, 200), (100, 200)), (800, 600), "smooth")
        self.assertEqual(path.arrivals, (0, 0, 320, 640))
        self.assertEqual(path.position(0.5, "even"), (500, 200))
        self.assertEqual(path.position(1.0, "even"), (100, 200))
        still = build((100, 200), ((100, 200),), (800, 600), "smooth")
        self.assertEqual(still.position(0.8, "ease"), (100, 200))
        self.assertEqual(still.length, 0.0)

    def test_distance_to_edges_and_a_bar_between_points(self):
        path = build((100, 500), ((900, 500),), (1280, 720), "smooth")
        self.assertEqual(path.clearance, 68)
        self.assertTrue(crosses(path, (633, 355, 634, 361)))
        self.assertTrue(crosses(path, (633, 410, 634, 460)))
        self.assertFalse(crosses(path, (633, 430, 634, 460)))
        self.assertFalse(crosses(path, None))

    def test_wire_is_bounded_canonical_and_snapshot_safe(self):
        self.assertEqual(unpack(pack(EXAMPLE)), EXAMPLE)
        self.assertEqual(unpack("0001,0003/1000,2"), ((1, 3), (1000, 2)))
        for invalid in ("1:2", "1,2/", "1001,0", "2,1/2,1", "/".join(["12,0"] * 9), [], None):
            with self.assertRaises(ValueError):
                unpack(invalid)
        args = ["flight", "move", "route", "smooth", "even", "0220,120/440,800", "3500"]
        box = CueMailbox(clock=lambda: 100.0)
        self.assertFalse(box.offer(args)["duplicate"])
        self.assertTrue(box.offer([*args[:5], "220,120/440,800", 3500])["duplicate"])
        with self.assertRaises(ValueError):
            box.offer([*args[:5], "221,120/440,800", 3500])
        CueMailbox.validate(json.loads(json.dumps(box.snapshot())))
        long = dict(id="route", visual=["move", "route", "straight", "even", "220,120", 9000])
        with self.assertRaises(ValueError):
            parse_offer(long)
        long["hold_ms"] = 10000
        with self.assertRaises(ValueError):
            parse_offer(long)
        parsed = parse_offer(long, continuous=True)
        self.assertEqual(parsed[1], "visual")
        with self.assertRaises(ValueError):
            validate_hold("move", parsed[2][2:], 9200)

    def test_draft_tools_preserve_exact_tenths_and_stop_order(self):
        d = Draft(((200, 250), (302, 410), (777, 639)), 1)
        self.assertEqual(d.between().points[2], (540, 524))
        self.assertEqual(d.select(2).between().points, d.between().points)
        self.assertEqual(d.reorder(-1).points[0], d.points[1])
        self.assertEqual(d.reorder(1).remove().points, d.remove().points)
        self.assertEqual(d.points[1], (302, 410))
        self.assertEqual(decimal(639), "63.9")
        with self.assertRaises(ValueError):
            Draft(EXAMPLE + EXAMPLE).add((300, 300))
        with self.assertRaises(ValueError):
            check_points(((3, 2), (3, 2)))


class Session(TestCase):
    def setUp(self):
        self.t = 1.0
        self.q = q = LiveInk(clock=lambda: self.t)
        self.addCleanup(q.close)
        self.size = (1600, 900)
        q.show(*self.size)
        self.t = 2.0

    def send(self, *lines):
        for line in lines:
            self.assertEqual(self.q.submit(line), "accepted", line)

    def at(self, t):
        self.t = t
        self.q.tick()
        return self.q.board.character_frame(self.size)[0]

    def test_bad_input_fails_before_consuming_an_id(self):
        q = self.q
        for body in (
            "",
            "12",
            "12 25 43",
            "1 10",
            "95 99",
            "99 56",
            "0 0",
            "101 20",
            "25 26 25 26",
            "25 26 " * 9,
            "30 40 curve=wave",
            "30 40 pace=slow",
            "30 40 ms=499",
            "30 40 ms=9001",
            "30 40 ms=700.5",
            "30 40 ms=700 ms=700",
            "30 40 other=9",
            "30 40 x",
            "30 40 24.55 34",
            "30 40 @pink",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                q.submit("x route " + body)
            self.assertFalse(q.used or q.link.pending or q.board.motion.move or q.groups)
        with self.assertRaisesRegex(ValueError, "Point 2"):
            q.submit("x route 20 30 32 98")
        self.send("x route 25 26")

    def test_normalized_retries_and_conflicts_do_not_restart_the_clock(self):
        q = self.q
        self.send(DEFAULT)
        move = q.board.motion.move
        self.at(3.0)
        repeat = DEFAULT + " ms=3200 pace=even curve=smooth"
        self.assertEqual(q.submit(repeat), "duplicate")
        self.assertEqual(prepare_entry(repeat[2:], q.used, automatic=True).state(q.used), "duplicate")
        for other in (
            DEFAULT + " curve=straight",
            DEFAULT + " ms=3210",
            DEFAULT + " pace=ease",
            DEFAULT.replace("24.4", "24.5"),
            DEFAULT + " | Again",
        ):
            with self.assertRaises(ValueError):
                q.submit(other)
        self.assertIs(q.board.motion.move, move)
        self.assertEqual(len(q.link._reserved["visual"]), 1)
        self.assertFalse(q.groups)
        self.send("stop stop_motion")
        self.assertIsNone(q.active_route)
        self.assertEqual(q.submit(DEFAULT), "duplicate")
        self.assertFalse(q.board.motion.move)

    def test_preview_matches_admitted_flight_across_its_whole_clock(self):
        q = self.q
        for i, (curve, pace, duration) in enumerate(
            (
                ("straight", "even", 500),
                ("smooth", "ease", 9000),
                ("smooth", "even", 4201),
                ("straight", "ease", 4200),
            )
        ):
            line = f"v{i} route 25 51 55 17 72 64 curve={curve} pace={pace} ms={duration}"
            preview = prepare(q, read_line(line), self.size)
            start = self.t
            self.send(line)
            for k in range(65):
                position = self.at(start + duration * k / 64000)
                expected = preview.plan.position(k / 64, pace)
                self.assertLess(math.dist(position, expected), 1e-7)
            self.assertEqual(q.cue_status()["route"]["points"], 3)
            self.assertEqual(q.cue_status()["route"]["edge_px"], round(preview.plan.clearance, 2))
            self.at(start + duration / 1000 + 5.0)
            self.assertFalse(q.active_route)

    def test_takeover_starts_from_actual_wide_viewport_orbit(self):
        self.size = (2480, 800)
        self.q.link.viewport = self.size
        self.send("a orbit 44 51")
        previous = self.at(3.1)
        self.send(TUNED)
        self.assertEqual(self.q.board.motion.move.origin, previous)
        self.assertLess(math.dist(self.at(3.1), previous), 1e-7)
        self.assertNotIn("Around", json.dumps(self.q.cue_status()))
        self.assertEqual(self.q.cue_status()["route"]["ms"], 7800)
        self.assertEqual(self.q.submit(TUNED), "duplicate")

    def test_reduced_motion_coordinate_scope_and_old_ink_path(self):
        q = self.q
        self.send("b region 10 10 90 90", "old path 10 15 45 30 60 20")
        self.assertEqual(len(q.groups["old"]), 2)
        q.board.reduced = True
        self.send("w route 0 0 100 100")
        self.assertEqual(q.board.motion.move.flight[0].points, ((100, 100), (900, 900)))
        self.assertEqual(self.at(3.0), q.board.avatar_at)
        self.assertTrue(q.cue_status()["route"]["steady"])
        self.assertEqual(len(q.groups["old"]), 2)

    def test_replaced_display_and_clear_retire_only_owned_routes(self):
        q = self.q
        self.send(DEFAULT)
        q.link.viewport = (1440, 900)
        self.assertNotIn("route", q.cue_status())
        q.tick()
        self.assertFalse(q.active_route or q.board.motion.move)
        self.assertEqual(q.submit(DEFAULT), "duplicate")
        self.send("v route 40 42", "f fly 40 45")
        q.tick()
        self.assertIsNone(q.active_route)
        self.assertEqual(q.board.motion.move.kind, "swoop")
        self.send("w route 36 40", "z clear")
        self.assertFalse(q.active_route or q.board.motion.move)
        self.send("h route 25 30")
        q.hide()
        q.show(*self.size)
        self.assertEqual(q.submit("h route 25 30"), "duplicate")
        self.assertFalse(q.active_route or q.board.motion.move)

    def test_preview_cache_is_read_only_changes_at_half_resolution_and_drops_on_hide(self):
        q = self.q
        painter = InkPainter((800, 450))
        baseline = painter.paint(q, changes_only=True).tobytes()
        p = prepare(q, read_line(DEFAULT), self.size, 1)
        q.route_preview = p
        first = painter.paint(q, changes_only=True).tobytes()
        self.assertNotEqual(first, baseline)
        self.assertIsNone(painter.paint(q, changes_only=True))
        self.assertFalse(q.used or q.groups or q.active_route or q.board.motion.move)
        q.route_preview = prepare(q, read_line(DEFAULT), self.size, 3)
        self.assertNotEqual(first, painter.paint(q, changes_only=True).tobytes())
        q.route_preview = None
        self.assertEqual(baseline, painter.paint(q, changes_only=True).tobytes())
        q.hide()
        self.assertFalse(p.current(q))
        self.assertFalse(q.used)

    def test_saved_timing_and_auto_id_retries_keep_one_route(self):
        q = self.q
        recorded = create(
            "recording", [Step(0, DEFAULT), Step(20, DEFAULT), Step(1000, "end stop_motion")], 2000
        )
        sc = decode(recorded.encode())
        self.assertEqual(len(sc.steps), 2)
        q.scenes.stage(q, sc)
        self.send("play recall " + sc.tag)
        self.assertEqual(len(q.used), 3)
        self.assertTrue(q.active_route)
        self.t += 1.0
        q.scenes.advance(q)
        self.assertFalse(q.active_route)
        self.assertEqual(q.submit("play recall " + sc.tag), "duplicate")
        report = rehearse(io.BytesIO((ASSETS / "route-lab.jsonl").read_bytes()))
        self.assertEqual((report["accepted"], report["duplicates"]), (2, 1))
        self.assertEqual(report["route"]["id"], "s")
        self.assertEqual(report["route"]["points"], 4)
        self.assertFalse(report["marks"])

    def test_manual_handle_order_and_endpoint_on_every_display(self):
        q = self.q
        self.send("area region 10 15 90 85")
        shape = "q route 25 35 65 70 curve=bezier a1=12,32 b1=58,24 b2=78,65 ms=6500"
        cmd = read_line(shape)
        self.assertEqual(q.route_handles(cmd), ((0, 196, 374), (1, 564, 318), (3, 724, 605)))
        preview = prepare(q, cmd, self.size, 0, knob="a", cursor=True)
        q.route_preview = preview
        img = InkPainter(self.size).paint(q)
        self.assertIsNotNone(img.getbbox())
        self.send(shape)
        start = self.t
        self.assertEqual(
            q.submit("q route 25 35 65 70 b2=78,65 b1=58,24 curve=bezier a1=12,32 ms=6500"), "duplicate"
        )
        with self.assertRaises(ValueError):
            q.submit(shape.replace("58,24", "58,25"))
        for j in range(101):
            pos = self.at(start + 6.5 * j / 100)
            self.assertLess(math.dist(pos, preview.plan.position(j / 100, "even")), 1e-6)
        self.assertEqual(len(q.used), 2)

    def test_bad_handles_and_overlong_payload_do_not_reserve(self):
        for tail in (
            "a1=21,32",
            "curve=bezier a1=34,25 a1=24,34",
            "curve=bezier a2=32,35",
            "curve=bezier a1=55,112",
            "curve=bezier a1=12,31,44",
            "curve=bezier a1=3,5",
            "curve=bezier a0=0,0",
            "curve=bezier c1=42,45",
            "curve=bezier b1=4.22,7",
        ):
            with self.subTest(tail=tail), self.assertRaises(ValueError):
                self.q.submit("test route 55 45 " + tail)
        self.assertFalse(self.q.used)
        box = CueMailbox(clock=lambda: 1.0)
        base = ["x", "move", "route", "bezier", "even", "350,250"]
        for value in ("", "a1=5,5/a1=6,8", "b2=5,5", "a1=1001,1", "b1=1,2/", "1" * 208, None):
            with self.assertRaises(ValueError):
                box.offer(base + [value, 1000])
        self.assertFalse(box.offer(base + ["b1=1,2/a1=304,0226", 1000])["duplicate"])
        self.assertTrue(box.offer(base + ["a1=304,226/b1=1,2", 1000])["duplicate"])
        CueMailbox.validate(json.loads(json.dumps(box.snapshot())))

    def test_returning_cubic_and_handles_survive_topology_changes(self):
        # Coincident endpoints with opposite collinear controls still move.
        plan = build((500, 500), ((500, 500),), (1600, 900), "bezier", ((0, 250, 500), (1, 750, 500)))
        self.assertGreater(plan.length, 420)
        self.assertEqual(plan.at(0), plan.at(1))
        self.assertEqual(plan.controls, ((400.0, 450.0), (1200.0, 450.0)))
        d = Draft().select(1).control("b", (345, 612))
        self.assertEqual(d.reorder(1).handles, ((5, 345, 612),))
        self.assertEqual(d.select(0).between().handles, ((5, 345, 612),))
        self.assertEqual(d.remove().handles, ())
        self.assertEqual(d.select(0).remove().handles, ((1, 345, 612),))


class Controls(TestCase):
    setUp = fixtures.Controls.setUp
    show = fixtures.Controls.show

    def open(self, *, first=False):
        if first:
            self.bar.route_button.invoke()
            self.assertFalse(self.bar.ink.board.listening)
        self.show()
        if not first:
            self.bar.route_button.invoke()
        self.root.update()
        self.bar.draw()
        panel = self.bar.routes
        self.assertTrue(panel.map.winfo_ismapped())
        self.assertIsNotNone(panel.preview)
        return panel

    def click(self, p, key):
        p.controls[key].invoke()
        self.root.update()

    def event(self, p, point):
        a, b = p.location(point)
        return SimpleNamespace(x=round(a), y=round(b))

    def test_show_drag_reorder_insert_remove_undo_and_redo_are_inert(self):
        p = self.open(first=True)
        q = self.bar.ink
        original = p.draft
        before = q.route_preview.plan
        for point in [EXAMPLE[1], (509, 482)]:
            event = self.event(p, point)
            p.map.event_generate(
                "<ButtonPress-1>" if point == EXAMPLE[1] else "<B1-Motion>", x=event.x, y=event.y
            )
            self.root.update()
        p.map.event_generate("<ButtonRelease-1>", x=event.x, y=event.y)
        self.root.update()
        self.assertEqual(len(p.past), 1)
        self.assertNotEqual(q.route_preview.plan, before)
        changed = p.draft
        self.click(p, "undo")
        self.assertEqual(p.draft.points, original.points)
        self.click(p, "redo")
        self.assertEqual(p.draft, changed)
        self.click(p, "later")
        self.assertEqual(p.draft.points[2], changed.points[1])
        self.click(p, "earlier")
        self.assertEqual(p.draft, changed)
        self.click(p, "insert")
        self.assertEqual(len(p.draft.points), 5)
        self.click(p, "remove")
        self.assertEqual(p.draft.points, changed.points)
        self.assertFalse(q.used or q.groups or q.link.pending or q.active_route)
        p.check.invoke()
        self.assertIsNone(q.route_preview)
        self.assertTrue(p.preview)
        p.check.invoke()
        self.assertIsNotNone(q.route_preview)

    def test_drag_cancels_off_map_on_release_focus_loss_and_an_intervening_command(self):
        p = self.open()
        for action in ("outside", "focus", "fresh"):
            p.press(self.event(p, p.draft.points[0]))
            p.move(self.event(p, (555, 444)))
            self.assertTrue(p.drag)
            if action == "focus":
                p.cancel()
            elif action == "fresh":
                self.assertEqual(self.bar.issue("x star 42 31"), "accepted")
            p.release(SimpleNamespace(x=-47, y=0) if action == "outside" else self.event(p, (490, 414)))
            self.assertEqual(p.draft.points, EXAMPLE)
            self.assertFalse(p.drag or p.past)
        self.assertEqual(len(self.bar.ink.used), 1)

    def test_stale_press_cannot_commit_after_edit_and_bad_input_does_not_fly(self):
        p = self.open()
        p.arm(None)
        p.x.set("45.7")
        p.fly()
        self.assertFalse(self.bar.ink.used)
        for x in ("0", "100.1", "nan", "", "9.456"):
            p.x.set(x)
            self.assertFalse(self.bar.ink.route_preview)
            self.assertEqual(p.controls["fly"].cget("state"), "disabled")
        p.x.set("45.7")
        p.y.set("32.9")
        self.click(p, "set")
        self.assertEqual(p.draft.points[0], (457, 329))
        p.ms.set("9001")
        self.assertIsNone(p.preview)
        p.ms.set("8000")
        self.click(p, "curve")
        self.click(p, "pace")
        self.assertEqual(p.entry().cmd.value, ("straight", "ease", 8000))
        self.assertFalse(self.bar.ink.used)

    def test_one_decision_banner_and_explicit_repeat(self):
        p = self.open()
        bar = self.bar
        old_plan = p.preview.plan
        self.click(p, "fly")
        self.assertEqual(len(bar.ink.used), 1)
        self.assertFalse(p.visible())
        self.assertIsNotNone(p.stop)
        self.assertTrue(bar.ink.route_preview)
        self.assertEqual(bar.ink.route_preview.plan, old_plan)
        self.assertEqual(bar.ink.cue_status()["route"]["points"], 4)
        bar.toggle_size()
        self.root.update()
        self.assertTrue(p.stop.winfo_ismapped())
        p.stop.invoke()
        self.assertFalse(bar.ink.active_route or bar.ink.route_preview)
        self.assertEqual(len(bar.ink.used), 2)
        bar.toggle_size()
        bar.route_button.invoke()
        self.click(p, "fly")
        self.assertIn("Duplicate", bar.message.get())
        self.assertFalse(bar.ink.active_route)
        self.assertEqual(len(bar.ink.used), 2)
        bar.fresh_id()
        bar.apply()
        self.assertTrue(bar.ink.active_route)
        self.assertEqual(len(bar.ink.used), 3)
        self.assertFalse(p.loaded or p.key)
        p.stop.invoke()
        bar.route_button.invoke()
        p.x.set("30")
        self.click(p, "fly")
        self.assertTrue(bar.ink.active_route)

    def test_closed_editor_cannot_rebind_a_draft_to_a_different_region(self):
        p = self.open()
        b = self.bar
        b.line.set(TUNED)
        self.click(p, "load")
        self.click(p, "close")
        b.route_button.invoke()
        self.assertEqual(p.key, "r")
        self.click(p, "close")
        self.assertEqual(b.issue("region1 region 15 10 90 88"), "accepted")
        b.route_button.invoke()
        self.assertFalse(p.key or p.loaded or p.past)
        self.assertEqual(p.draft.points, EXAMPLE)
        self.assertEqual(b.line.get(), TUNED)
        self.assertFalse(b.ink.active_route)

    def test_abandoned_button_press_expires_without_dispatch(self):
        p = self.open()
        p.arm(None)
        p.released(None)
        self.root.update()
        self.assertFalse(p.held or self.bar.ink.used)
        self.bar.line.set(TUNED)
        self.click(p, "load")
        self.bar.apply()
        self.assertEqual(self.bar.ink.active_route[0], "r")
        self.assertFalse(p.key or p.loaded)

    def test_editor_cannot_overwrite_an_unrelated_draft_or_repurpose_an_id(self):
        p = self.open()
        b = self.bar
        b.line.set("k say | Keep my draft")
        self.click(p, "entry")
        self.assertEqual(b.line.get(), "k say | Keep my draft")
        b.line.set(TUNED)
        self.click(p, "load")
        self.assertEqual(p.caption, "Around the bend.")
        self.assertEqual(p.key, "r")
        b.line.set("z star 44 41")
        self.click(p, "fly")
        self.assertIn("Reload", b.message.get())
        self.assertFalse(b.ink.used)
        b.line.set(TUNED)
        self.assertEqual(b.issue(TUNED), "accepted")
        b.route_button.invoke()
        self.click(p, "load")
        p.ms.set("1200")
        self.click(p, "fly")
        self.assertIn("conflict", b.message.get())
        self.assertEqual(len(b.ink.used), 1)
        self.assertIn("Around the bend.", b.line.get())

    def test_loading_an_old_path_rejects_and_map_only_changes_the_draft(self):
        p = self.open()
        b = self.bar
        b.line.set("a path 20 40 60 60")
        self.click(p, "load")
        self.assertIn("draws ink", b.message.get())
        self.click(p, "empty")
        self.assertFalse(b.ink.route_preview)
        p.press(self.event(p, (431, 518)))
        self.assertEqual(len(p.draft.points), 1)
        self.assertLess(math.dist(p.draft.points[0], (431, 518)), 6.0)
        old = p.draft.points[0][0]
        self.assertEqual(p.nudge(SimpleNamespace(keysym="Right", state=1)), "break")
        self.assertEqual(p.draft.points[0][0], old + 10)
        self.assertFalse(b.ink.used)
        b.line.set("")
        self.click(p, "entry")
        self.assertIn("route ", b.line.get())
        self.assertFalse(b.ink.used)

    def test_region_invalidation_close_clear_hide_and_preview_do_not_rearm(self):
        p = self.open()
        b = self.bar
        self.assertEqual(b.issue("r region 15 10 90 88"), "accepted")
        self.assertFalse(p.visible() or b.ink.route_preview)
        b.route_button.invoke()
        self.assertEqual(b.ink.route_preview.region, (150, 100, 900, 880))
        self.click(p, "close")
        self.assertIsNone(b.ink.route_preview)
        b.route_button.invoke()
        b.clear()
        self.assertIsNone(b.ink.route_preview)
        self.assertFalse(p.visible())
        b.route_button.invoke()
        b.hide()
        self.assertFalse(b.layer or p.visible() or b.ink.route_preview)
        self.assertEqual(len(b.ink.used), 1)

    def test_stale_stop_cannot_touch_replacement_and_full_ledger_can_still_stop(self):
        p = self.open()
        self.click(p, "fly")
        b = self.bar
        first = p.running
        self.assertEqual(b.issue(TUNED), "accepted")
        p.stop_flight(first)
        current = b.ink.active_route
        self.assertEqual(current[0], "r")
        for i in range(320 - len(b.ink.used)):
            b.ink.used["kept" + str(i)] = b"reserved"
        p.stop_flight(current)
        self.assertIsNone(b.ink.active_route)
        self.assertIsNone(p.stop)
        self.assertEqual(len(b.ink.used), 320)
        self.assertEqual(b.issue(TUNED), "duplicate")

    def test_recording_keeps_only_the_committed_line(self):
        p = self.open()
        b = self.bar
        b.scenes.record()
        self.assertTrue(b.scenes.take)
        p.x.set("35")
        self.click(p, "set")
        self.assertFalse(b.scenes.take.rows)
        self.click(p, "fly")
        self.assertEqual(len(b.scenes.take.rows), 1)
        line = b.scenes.take.rows[0].line
        self.assertEqual(b.issue(line), "duplicate")
        self.assertEqual(len(b.scenes.take.rows), 1)
        b.scenes.end_take(b.scenes.take)
        self.assertEqual(len(b.ink.scenes.scene.steps), 1)

    def test_cubic_map_handles_and_explicit_coordinates_round_trip(self):
        p = self.open()
        self.assertEqual(p.grips.mode, "off")
        self.assertFalse(p.grips.buttons)
        self.assertEqual(self.bar.layer.api.client_rect.return_value, (380, 580, 930, 700))
        p.bezier_button.invoke()
        self.click(p, "next")
        self.click(p, "b")
        p.x.set("50.8")
        p.y.set("26")
        self.click(p, "set")
        self.assertEqual(p.draft.handles, ((3, 508, 260),))
        xy = self.event(p, (508, 260))
        p.press(xy)
        p.move(self.event(p, (322, 204)))
        p.release(self.event(p, (322, 204)))
        self.assertEqual(p.knob, "b")
        self.assertNotEqual(p.draft.handles[0][1:], (508, 260))
        self.click(p, "undo")
        self.assertEqual(p.draft.handles, ((3, 508, 260),))
        self.click(p, "reset_leg")
        self.assertEqual(p.draft.handles, ())
        self.click(p, "undo")
        self.click(p, "entry")
        self.assertIn("b2=50.8,26", self.bar.line.get())
        self.assertFalse(self.bar.ink.used)
        self.click(p, "example")
        self.click(p, "load")
        self.assertTrue(p.bezier.get())
        self.assertEqual(p.draft.handles, ((3, 508, 260),))
        prepared = p.preview.plan
        self.click(p, "fly")
        self.assertEqual(self.bar.ink.route_preview.plan, prepared)
        self.assertEqual(len(self.bar.ink.used), 1)
        self.assertFalse(p.grips.buttons or p.grips.status())

    def test_virtual_cursor_is_one_use_scoped_and_never_sends(self):
        p = self.open()
        g = p.grips
        self.assertEqual(g.status(), {})
        p.cursor.invoke()
        self.assertEqual(g.mode, "virtual")
        self.assertFalse(g.buttons)

        def event(name="p2"):
            return dict(token=g.status()["route_cursor"]["token"], target=name, x=35.4, y=25)

        first = event()
        g.offer(first)
        self.assertEqual(p.draft.points[1], (354, 250))
        self.assertTrue(p.preview.cursor)
        saved = p.draft
        for old in (
            first,
            event("a1"),
            event("p8"),
            dict(event(), x=True),
            dict(event(), target="p1", x=0),
            dict(event(), click=True),
            dict(event(), y=1.178),
        ):
            with self.assertRaises(ValueError):
                g.offer(old)
            self.assertEqual(saved, p.draft)
        p.bezier_button.invoke()
        second = event("a2")
        g.offer(dict(second, x=53))
        self.assertEqual(p.draft.handles, ((2, 530, 250),))
        self.assertEqual(p.preview.knob, "a")
        stale = event("b2")
        p.x.set("55")
        p.set_point()
        self.click(p, "undo")
        with self.assertRaises(ValueError):
            g.offer(stale)
        self.assertFalse(self.bar.ink.used)
        p.check.invoke()
        self.assertFalse(g.status() or g.virtual.get())
        p.check.invoke()
        self.assertFalse(g.status())
        self.assertEqual(g.mode, "off")

    def test_pressed_flight_cannot_be_changed_by_a_virtual_cursor(self):
        p = self.open()
        p.cursor.invoke()
        g = p.grips
        token = g.status()["route_cursor"]["token"]
        p.arm(None)
        with self.assertRaises(ValueError):
            g.offer(dict(token=token, target="p2", x=46, y=65))
        self.assertEqual(p.draft, Draft())
        self.assertFalse(self.bar.ink.used)

    def test_virtual_cursor_in_pipe_obeys_age_gate_and_local_opt_in(self):
        from queue import Queue
        from threading import Event
        from unittest.mock import Mock

        p = self.open()
        b = self.bar
        pipe = b.pipe = Mock(incoming=Queue(), halt=Event())

        def send(row, dt=0):
            pipe.incoming.put((self.clock - dt, b.ink.link.generation, row))
            b.pump()
            return pipe.reply.call_args.kwargs

        self.assertNotIn("route_cursor", send({"status": True}))
        b.line.set(TUNED)
        self.click(p, "load")
        p.cursor.invoke()
        control = send({"status": True})["route_cursor"]
        self.assertNotIn("Around the bend", str(control))
        request = {"cursor": dict(token=control["token"], x=37, y=26, target="p1")}
        self.assertEqual(send(request, 1.01)["decision"], "refused")
        self.assertEqual(send(request)["decision"], "edited")
        self.assertEqual(send(request)["decision"], "refused")
        self.assertEqual(p.draft.points[0], (370, 260))
        self.assertEqual(b.line.get(), TUNED)
        self.assertFalse(b.ink.used or b.ink.active_route)
        self.assertNotIn("Around the bend", str(pipe.reply.call_args_list))
        self.clock += 61
        b.draw()
        self.assertEqual(p.grips.mode, "off")
        self.assertNotIn("route_cursor", send({"status": True}))
        b.hide()
        self.assertEqual(send(request)["decision"], "refused")

    def test_only_visible_native_handles_can_move_one_point_and_lost_focus_disarms(self):
        from unittest.mock import patch

        class Pad:
            def __init__(self, owner, key, size):
                self.key, self.size, self.win = key, size, self
                self.dead = False

            def place(self, center, selected):
                self.center = center

            def destroy(self):
                self.dead = True

        p = self.open()
        g = p.grips
        g.focused = lambda: True
        with patch("aurora_buddy_route_grips.Grip", Pad):
            p.desktop.invoke()
            self.assertEqual(g.mode, "native")
            self.assertFalse(g.status())
            self.assertEqual(set(g.buttons), {("p", i) for i in range(4)})
            a = g.buttons["p", 0]
            g.begin(a, *a.center)
            g.drag_to(a, 425, 228)
            g.end(a, 425, 228)
            self.assertEqual(p.draft.points[0], (332, 317))
            self.assertEqual(len(p.past), 1)
            self.assertFalse(self.bar.ink.used)
            g.begin(a, *a.center)
            g.drag_to(a, 301, 210)
            g.end(a, 410, 590)
            self.assertEqual(p.draft.points[0], (332, 317))
            p.bezier_button.invoke()
            self.assertEqual(len(g.buttons), 6)
            handle = g.buttons["a", 0]
            g.begin(handle, *handle.center)
            g.end(handle, 345, 346)
            self.assertEqual(p.draft.handles, ((0, 270, 481),))
            p.cursor.invoke()
            self.assertTrue(a.dead and handle.dead)
            self.assertFalse(g.buttons)
            self.assertTrue(g.status())
            g.begin(a, 20, 20)
            self.assertIsNone(g.press)
            p.desktop.invoke()
            self.assertFalse(g.virtual.get())
            frozen = p.draft
            a = g.buttons["p", 1]
            g.begin(a, *a.center)
            g.drag_to(a, 649, 338)
            self.assertNotEqual(p.draft, frozen)
            g.focused = lambda: False
            g.tick()
            self.assertFalse(g.buttons or p.drag or g.press)
            self.assertEqual(p.draft, frozen)
            self.assertFalse(self.bar.ink.used or self.bar.ink.active_route)
            g.end(a, 500, 481)
            self.assertEqual(p.draft, frozen)

    def test_real_windows_shapes_exclude_background_and_dismiss_without_remapping(self):
        import ctypes as ct
        import sys
        from ctypes import wintypes as wt
        from unittest.mock import patch
        import tkinter as tk

        if sys.platform != "win32":
            self.skipTest("Windows handle regions")
        p = self.open()
        owner = p.grips
        owner.focused = lambda: True
        p.bezier_button.invoke()
        root = self.root
        user = ct.WinDLL("user32")
        gdi = ct.WinDLL("gdi32")
        for dll, name, args, result in [
            (user, "GetWindowRgn", (wt.HWND, wt.HANDLE), ct.c_int),
            (user, "IsWindow", (wt.HWND,), wt.BOOL),
            (gdi, "CreateRectRgn", (ct.c_int,) * 4, wt.HANDLE),
            (gdi, "PtInRegion", (wt.HANDLE, ct.c_int, ct.c_int), wt.BOOL),
            (gdi, "DeleteObject", (wt.HANDLE,), wt.BOOL),
        ]:
            fn = getattr(dll, name)
            fn.argtypes, fn.restype = args, result
        create = tk.Toplevel

        def transparent(parent):
            window = create(parent)
            window.attributes("-alpha", 0.0)
            return window

        with patch("aurora_buddy_route_grips.tk.Toplevel", transparent):
            p.desktop.invoke()
            root.update()
            handles = list(owner.buttons.values())
            try:
                self.assertEqual(len(handles), 6)
                for item in handles:
                    shape = gdi.CreateRectRgn(0, 0, 1, 1)
                    self.assertTrue(shape)
                    try:
                        self.assertGreater(user.GetWindowRgn(item.hwnd, shape), 1)
                        self.assertTrue(gdi.PtInRegion(shape, item.size, item.size))
                        self.assertFalse(gdi.PtInRegion(shape, 0, 0))
                        self.assertFalse(gdi.PtInRegion(shape, 2 * item.size - 1, 2 * item.size - 1))
                    finally:
                        gdi.DeleteObject(shape)
            finally:
                owner.off()
                root.update()
            self.assertFalse(owner.buttons)
            self.assertFalse(any(user.IsWindow(item.hwnd) for item in handles))
        self.assertFalse(self.bar.ink.used)
