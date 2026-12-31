"""Typed property connections share Live Ink admission, motion sampling and scene ownership."""

from contextlib import closing
from dataclasses import replace
from fractions import Fraction as F
from io import BytesIO
import json
import math
from unittest import TestCase

from aurora_buddy_bindings import MAX_LINKS, describe, prepare, visible_parts
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import guide
from aurora_buddy_ink_render import ASSETS
from aurora_buddy_live_ink import LiveInk, read_line
from aurora_buddy_motion3d import Sample
from aurora_buddy_properties import Property, PropertyLinks
from aurora_buddy_scene_file import Step, create, decode, from_sheet
from aurora_buddy_scene_snapshot import snapshot
from tests import test_buddy_live_ink as gui

SETUP = (
    "base sketch 55 40 65",
    "A block main 0 0 0 55 4 4 @gold",
    "B block tail 22 20 0 3 15 2 @mint",
    "C block pointer -30 30 0 4 16 4 @sky",
    "m motor A.main y 90",
    "n motor B.tail z 16",
)
PAIR = "pair link A.main.speed B.tail.speed gain=-7/3 axis=x"
ROLL = "wheel link next.speed A.main.speed via=roll gain=1/2"
LEAN = "hand link next.accel C.pointer.lean gain=-1/25 clamp=-36,36 axis=z via=tilt"
TRIP = "go route 82 51 curve=straight pace=ease ms=4000"


def sheet(name):
    return (ASSETS / (name + "-links.jsonl")).read_bytes()


class Types(TestCase):
    def test_exact_transform_and_clamp_apply_before_chained_gain(self):
        px = Property((1,), "a", "px/s", False)
        speed = Property((2,), "b", "deg/s")
        tail = Property((3,), "c", "deg/s")
        graph = (
            PropertyLinks()
            .connect(speed, tail, F(-7, 3))
            .connect(px, speed, F(1, 2), bias=F(1, 7), clamp=(F(-90), F(90)), via="roll")
        )
        self.assertEqual(graph.resolve({px: 400}, [px, speed, tail])[tail], -210)
        self.assertEqual(graph.resolve({px: 1}, [px, speed, tail])[tail], F(-3, 2))
        self.assertFalse(graph.unlink(speed, tail).retire(px.owner).edges)

    def test_refuses_untyped_or_contradictory_ports_and_wrong_conversion(self):
        src = Property((1,), "a", "deg/s")
        dst = Property((2,), "b", "deg/s")
        for kw in (
            {"via": "deflect"},
            {"via": "custom"},
            {"bias": 0.2},
            {"clamp": (F(2), F(1))},
            {"clamp": (1, 2)},
            {"via": []},
            {"clamp": [F(0), F(1)]},
        ):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                PropertyLinks().connect(src, dst, F(1), **kw)
        g = PropertyLinks().connect(src, dst, F(2))
        with self.assertRaises(ValueError):
            g.connect(replace(dst, writable=False), src, F(1))
        with self.assertRaises(ValueError):
            g.connect(dst, replace(src, unit="deg"), F(2))

    def test_normalization_and_round_trip(self):
        canonical = read_line(PAIR)
        self.assertEqual(
            canonical,
            read_line("pair LINK A.main.speed B.tail.speed axis=x bias=0.0 gain=-14/6 clamp=-720,720"),
        )
        self.assertEqual(read_line("u unlink pair hold"), read_line("u unlink pair"))
        for line in [
            PAIR,
            ROLL,
            LEAN,
            "v link next.offset_x A.main.lean via=deflect gain=0.125 bias=-1/4",
            "j link A.main.speed C.pointer.speed gain=+999.0123 space=parent",
        ]:
            cmd = read_line(line)
            self.assertEqual(cmd, read_line(cmd.key + " " + cmd.value.line()))

    def test_reject_invalid_fields_without_interpreting_any_expression(self):
        for body in (
            "link",
            "link main tail",
            "link A.main B.tail.speed",
            "link next.accel B.tail.speed via=tilt",
            "link next.speed B.tail.speed",
            "link A.main.speed B.tail.speed via=roll",
            "link A.main.speed B.tail.lean",
            "link B.tail.lean C.pointer.lean",
            "link next.speed next.speed",
            "link next.offset_y X.h.lean via=tilt",
            "unlink",
            "unlink x retry",
            "unlink 1 | ok",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                read_line("q " + body)
        for value in (
            "gain=2 gain=3",
            "axis=roll",
            "axis=",
            "bias=721",
            "space=world",
            "max=5",
            "clamp=2,2",
            "clamp=10,-10",
            "clamp=-721,2",
            "clamp=0,2,3",
            "gain=1/0",
            "gain=1/0002",
            "gain=∞",
            "gain=nan",
            "gain=1001",
            "gain=1e5",
            "gain=.00001",
            "bias=abs(1)",
            "gain=1;2",
            "gain=1/1/1",
            "| cap",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                read_line("q link A.main.speed B.tail.speed " + value)

    def test_guide_has_parseable_examples(self):
        data = guide()
        self.assertIn("property_links", data["entry"])
        self.assertIn("via=roll", data["entry"]["property_links"])
        examples = [v for v in data["topics"]["Rig"]["examples"] if v.startswith(("link ", "unlink "))]
        self.assertGreaterEqual(len(examples), 4)
        for v in examples:
            self.assertEqual(prepare_entry(v, {}, automatic=True).cmd.tool, v.split()[0])


class SceneCase:
    def setUp(self):
        self.now = 1.0
        self.q = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.q.close)
        self.q.show(1280, 720)
        self.now += 0.25

    def send(self, *lines):
        for line in lines:
            self.assertEqual(self.q.submit(line), "accepted", line)

    def advance(self, sec):
        self.now += sec
        self.q.tick()

    def state(self):
        return self.q.cue_status().get("property_links", [])

    def refuse(self, *lines):
        original = self.q.model
        before = (dict(self.q.used), self.q.link._serial, self.q.board.motion.move, self.state())
        for line in lines:
            with self.subTest(line=line):
                with self.assertRaises(ValueError):
                    self.q.submit(line)
                self.assertIs(original, self.q.model)
                self.assertEqual(
                    before, (self.q.used, self.q.link._serial, self.q.board.motion.move, self.state())
                )
                self.assertTrue(self.q.board.listening)

    def part(self, name):
        return self.q.part_status()["parts"][name]

    def mat(self, name):
        return Sample(self.q.model, self.now).frame(name).matrix()

    def same(self, a, b):
        self.assertLess(math.dist(a, b), 1e-7)


class Motors(SceneCase, TestCase):
    def test_retries_equal_ratios_altered_ids_and_unnumbered_retry(self):
        q = self.q
        self.send(*SETUP, PAIR)
        original = q.model
        self.advance(0.5)
        self.assertEqual(q.submit("pair link A.main.speed B.tail.speed axis=x gain=-14/6"), "duplicate")
        draft = prepare_entry("link A.main.speed B.tail.speed gain=-7/3 axis=x", q.used, automatic=True)
        self.assertEqual(draft.state(q.used), "duplicate")
        self.assertEqual(draft.cmd.key, "pair")
        self.refuse(PAIR + " bias=3", PAIR.replace("pair ", "k "), "pair unlink pair")
        self.assertIs(q.model, original)
        self.send("k unlink pair")
        self.assertEqual(q.submit(PAIR), "duplicate")
        self.assertFalse(self.state())
        self.send(PAIR.replace("pair ", "fresh "))
        self.refuse("stale unlink pair restore")
        self.assertEqual(self.state()[0]["id"], "fresh")

    def test_preview_never_admits_or_mutates(self):
        self.send(*SETUP)
        original = self.q.model
        proposal = prepare(self.q, read_line(PAIR))
        self.assertEqual(describe(proposal, self.now)[0]["value"], -210)
        self.assertIs(self.q.model, original)
        self.assertNotIn("pair", self.q.used)
        self.assertFalse(self.state())

    def test_axis_pivot_direction_change_and_restore(self):
        self.send(*SETUP, "p pivot tail 18 19 0")
        self.advance(1.25)
        before = self.mat("tail")
        self.send(PAIR)
        self.same(before, self.mat("tail"))
        self.assertEqual(self.part("tail")["axis"], "x")
        self.assertEqual(self.part("tail")["pivot"], (18.0, 19.0, 0.0))
        self.assertEqual(self.part("tail")["speed"], -210)
        self.advance(1.0)
        self.assertEqual(self.part("tail")["phase"], 170)
        old = self.mat("tail")
        self.send("flip motor main z -60 parent")
        self.same(old, self.mat("tail"))
        self.assertEqual(self.part("tail")["speed"], 140)
        self.advance(0.5)
        end = self.mat("tail")
        self.send("end unlink pair restore")
        self.same(end, self.mat("tail"))
        self.assertEqual((self.part("tail")["axis"], self.part("tail")["speed"]), ("z", 16))
        self.assertFalse(self.state())

    def test_unlink_holds_and_old_unlink_cannot_touch_replacement(self):
        self.send(*SETUP, PAIR)
        self.advance(0.89)
        before = self.mat("tail")
        self.send("end unlink pair")
        self.advance(3.0)
        self.same(before, self.mat("tail"))
        self.send(PAIR.replace("pair ", "other "))
        self.assertEqual(self.q.submit("end unlink pair"), "duplicate")
        self.assertEqual(self.part("tail")["speed"], -210)
        self.refuse("again unlink pair")

    def test_chain_in_reverse_order_clamps_before_next_with_fanout(self):
        self.send(
            *SETUP,
            "D ball extra 32 0 0 7",
            "t link B.tail.speed C.pointer.speed gain=-2 bias=1/2",
            "b link A.main.speed B.tail.speed gain=3 clamp=-200,200",
            "d link A.main.speed D.extra.speed gain=1/3",
        )
        self.assertEqual([s["value"] for s in self.state()], [-399.5, 200, 30])
        self.assertTrue(self.state()[1]["clamped"])
        self.send("rev motor main y -9")
        self.assertEqual([s["value"] for s in self.state()], [54.5, -27, -3])
        self.send("u unlink b restore")
        self.assertEqual([s["value"] for s in self.state()], [-31.5, -3])

    def test_cycle_conflicting_writers_or_stale_endpoints_are_atomic(self):
        self.send(*SETUP, PAIR, "t link B.tail.speed C.pointer.speed")
        self.refuse(
            "a link A.main.speed A.main.speed",
            "z link C.pointer.speed A.main.speed",
            "z link bad.main.speed B.tail.speed",
            "z motor B.tail y 100",
            "z omega tail 0 50 0",
            "z orient tail 0 30 60",
            "z link C.pointer.speed B.tail.speed",
            "z link next.accel A.main.lean via=tilt",
        )
        self.send("z motor B.tail stop")
        self.assertEqual(self.state()[0]["value"], 0)

    def test_drop_recreate_visibility_unrig_and_stale_refs(self):
        self.send(*SETUP, PAIR, "gone drop main", "new ball main 0 0 0 10")
        self.assertFalse(self.state())
        self.refuse(PAIR.replace("pair ", "again "))
        self.assertEqual(self.q.submit(PAIR), "duplicate")
        self.send("p link new.main.speed B.tail.speed", "h part tail off", "back part tail on")
        self.assertFalse(self.state())
        self.send("v link new.main.speed B.tail.speed", "k unrig all")
        self.assertFalse(self.q.model.joints or self.state())

    def test_pause_play_and_steady_sample_without_advancing_the_clock(self):
        self.send(*SETUP, PAIR)
        self.advance(0.4)
        self.send("p pause")
        old = self.mat("tail")
        self.advance(2.0)
        self.send("s motor main y -90")
        self.same(old, self.mat("tail"))
        self.assertTrue(self.state()[0]["paused"])
        self.send("u play")
        stationary = Sample(self.q.model, self.now, True).frame("tail")
        self.advance(0.5)
        self.assertNotEqual(old, self.mat("tail"))
        self.assertEqual(stationary, Sample(self.q.model, self.now, True).frame("tail"))

    def test_mesh_and_turbine_only_expose_supported_joint_centers(self):
        self.send("t turbine")
        self.assertNotIn("t.water", visible_parts(self.q))
        self.refuse(
            "w link t.runner.speed t.water.speed",
            "w link t.blade.speed t.guide.speed",
            "w link t.water.speed t.runner.speed",
        )
        self.send("w link t.runner.speed t.shaft.speed")
        self.q.mesh_parts = ("one", "two")
        self.q.mesh_centers = ((1, 0, 0), (0, 1, 0))
        self.send("m model")
        self.assertFalse(self.state())
        self.send("a motor m.one z 21", "s link m.one.speed m.two.speed gain=-2")
        self.assertEqual(self.part("two")["speed"], -42)
        self.send("q off")
        self.assertFalse(self.state())

    def test_zero_vector_needs_an_explicit_receiver_axis(self):
        self.send(*SETUP, "idle omega B.tail 0 0 0")
        self.refuse("z link A.main.speed B.tail.speed")
        self.send(PAIR)
        self.assertEqual(self.part("tail")["speed"], -210)
        self.send("u unlink pair restore")
        self.assertEqual(self.part("tail")["speed"], 0)

    def test_clear_display_loss_and_dial_keep_their_original_ownership(self):
        self.send(*SETUP, PAIR, "c clear")
        self.assertFalse(self.state())
        self.assertEqual(self.q.submit(PAIR), "duplicate")
        self.advance(0.1)
        self.send(PAIR.replace("pair ", "other "))
        self.q.link.viewport = (900, 1600)
        self.q.tick()
        self.assertFalse(self.state())
        self.send("out off", "gears dial gears")
        self.refuse(PAIR.replace("pair ", "k "))
        self.assertEqual(self.q.submit("gears dial gears"), "duplicate")

    def test_model_limit(self):
        self.send(*SETUP)
        for i in range(MAX_LINKS):
            self.send(f"v{i} ball arm{i} 0 {i} 0 2", f"p{i} link A.main.speed v{i}.arm{i}.speed")
        self.refuse(PAIR)
        self.assertEqual(len(self.state()), MAX_LINKS)
        self.send("cut unlink p0", PAIR)


class Signals(SceneCase, TestCase):
    def test_one_flight_integrates_speed_and_leans_on_acceleration(self):
        self.send(*SETUP, ROLL, LEAN)
        self.assertEqual([v["state"] for v in self.state()], ["waiting", "waiting"])
        self.assertEqual(self.part("main")["speed"], 0)
        self.send(TRIP)
        self.advance(1)
        plan = self.q.board.motion.move.flight[0].plan(self.q.board.motion.move.origin, self.q.link.viewport)
        speed = 6 * 0.25 * 0.75 * plan.length / 4
        acc = 3 * plan.length / 16
        rotor, needle = self.state()
        self.assertEqual(rotor["route"], "go")
        self.assertAlmostEqual(rotor["input"], speed, places=5)
        self.assertAlmostEqual(rotor["value"], speed * 0.5, places=5)
        self.assertAlmostEqual(needle["value"], -acc / 25, places=5)
        self.assertAlmostEqual(
            self.part("main")["phase"], (0.25**2 * (3 - 2 * 0.25) * plan.length / 2) % 360, delta=0.006
        )
        self.assertAlmostEqual(self.part("pointer")["phase"], (-acc / 25) % 360, places=5)
        self.advance(2)
        self.assertGreater(self.state()[1]["value"], 0)
        self.advance(1)
        self.assertFalse(self.state())
        self.assertEqual(self.part("main")["speed"], 0)
        self.assertAlmostEqual(self.part("pointer")["phase"], 0, places=5)
        self.assertEqual(self.q.submit(ROLL), "duplicate")
        self.send("next route 73 32")
        self.assertFalse(self.state())

    def test_shuffled_layers_and_spring_lateral_offsets_use_the_physical_flight(self):
        self.q.hide()
        self.q.show(2560, 1440)
        self.advance(0.25)
        self.send(
            *SETUP,
            "x link next.offset_x A.main.lean via=deflect gain=1/2 axis=y",
            "y link next.offset_y C.pointer.lean via=deflect gain=-1/2",
            "flight route 63 71 85 58 ms=4000 timing=20,0,80,100 band4=noise,x,8,3 "
            "band2=wave,y,20,2 spring=3,0.6,bands",
        )
        move = self.q.board.motion.move
        plan = move.flight[0].plan(move.origin, self.q.link.viewport)
        self.advance(0.825)
        u = 0.825 / 4
        s = plan.motion.clock.progress(u)
        source = plan.at(s)
        target = plan.motion.point(plan, u)
        for i, v in enumerate(self.state()):
            self.assertAlmostEqual(v["input"], (target[i] - source[i]) / plan.motion.scale, places=5)
            self.assertEqual(v["input_unit"], "ref px")
            self.assertAlmostEqual(v["value"], v["input"] * (0.5 if i == 0 else -0.5), places=5)
        self.assertEqual(move.flight[0].plan(move.origin, self.q.link.viewport), plan)

    def test_sparse_and_dense_advance_match_even_for_biased_descendant_after_landing(self):
        def simulate(times):
            with closing(LiveInk(clock=lambda: self.now)) as q:
                q.show(1280, 720)
                self.now += 0.25
                for cmd in (*SETUP, "prop link A.main.speed B.tail.speed bias=20", ROLL, TRIP):
                    self.assertEqual(q.submit(cmd), "accepted")
                start = self.now
                for k in times:
                    self.now = start + k
                    q.tick()
                self.assertEqual(q.cue_status()["property_links"][0]["value"], 20)
                return Sample(q.model, self.now).frame("tail").matrix()

        self.same(simulate([6.0]), simulate([k / 60 for k in range(361)]))

    def test_active_link_capture_chain_does_not_rewind_on_other_edits(self):
        self.send(*SETUP, ROLL, TRIP)
        self.advance(1.2)
        before = self.mat("tail")
        self.send(PAIR)
        self.same(before, self.mat("tail"))
        self.assertAlmostEqual(self.state()[1]["value"], self.state()[0]["value"] * (-7 / 3), places=4)
        self.advance(0.47)
        pose = self.mat("tail")
        self.send("other motor pointer y 45")
        self.same(pose, self.mat("tail"))
        self.send("p pivot tail 15 0 8", "t parent tail pointer")
        self.same(pose, self.mat("tail"))
        self.advance(0.25)
        self.assertNotEqual(pose, self.mat("tail"))
        self.send("undo unlink wheel restore")
        self.assertEqual(self.part("tail")["speed"], -210)

    def test_retry_while_armed_does_not_fire_or_take_a_new_id(self):
        self.send(*SETUP, ROLL)
        self.assertEqual(self.q.submit(ROLL), "duplicate")
        self.refuse("bad route 0 0")
        self.assertEqual(self.state()[0]["state"], "waiting")
        self.send(TRIP)
        self.advance(0.75)
        owner = self.q.board.motion.move
        self.assertEqual(self.q.submit(TRIP), "duplicate")
        self.assertIs(owner, self.q.board.motion.move)
        self.assertEqual(self.state()[0]["route"], "go")
        self.send("replace route 53 22")
        self.assertFalse(self.state())
        self.assertEqual(self.q.submit(ROLL), "duplicate")

    def test_flight_ready_and_steady_rules_do_not_spend_the_rejected_id(self):
        self.send(*SETUP, ROLL, "p pause")
        self.refuse(TRIP)
        self.send("u play")
        self.q.warming = self.now
        self.refuse(TRIP)
        self.q.ready()
        self.q.board.reduced = True
        self.refuse(TRIP)
        self.q.board.reduced = False
        self.send(TRIP)
        self.advance(0.26)
        self.q.board.reduced = True
        self.q.tick()
        self.assertFalse(self.state())
        self.q.board.reduced = False
        self.q.tick()
        self.assertFalse(self.state())

    def test_each_interruption_parks_the_current_angle(self):
        for line in ("s stop_motion", "s fly 38 44", "s pause", "s unlink wheel", "s region 15 16 85 78"):
            with self.subTest(line=line):
                self.q = LiveInk(clock=lambda: self.now)
                self.addCleanup(self.q.close)
                self.q.show(1280, 720)
                self.advance(0.25)
                self.send(*SETUP, ROLL, TRIP)
                self.advance(0.55)
                held = self.mat("main")
                self.send(line)
                self.assertFalse(self.state())
                self.advance(0.4)
                self.same(held, self.mat("main"))

    def test_one_flight_clamped_and_offset_returns_at_both_endpoints(self):
        self.send(
            *SETUP,
            "cut link next.speed B.tail.speed via=roll gain=-9 clamp=-60,40",
            "angle link next.accel C.pointer.lean via=tilt gain=1 clamp=-12,12",
            TRIP,
        )
        self.assertEqual(self.state()[1]["value"], 0)
        self.advance(0.5)
        self.assertEqual([v["value"] for v in self.state()], [-60, 12])
        self.assertTrue(all(v["clamped"] for v in self.state()))
        self.advance(3.499)
        # Last millisecond interpolates the final two 120 Hz table samples.
        self.assertAlmostEqual(self.state()[1]["value"], -12 * (1 / 12) ** 2 * (3 - 2 / 12) * 0.12, places=5)
        self.advance(0.001)
        self.assertAlmostEqual(self.part("pointer")["phase"], 0.0, places=6)

    def test_stop_before_first_flight_disarms_the_reservation(self):
        self.send(*SETUP, ROLL, "stop stop_motion")
        self.assertFalse(self.state())
        self.send(TRIP)
        self.assertFalse(self.state())

    def test_static_motor_dependency_survives_one_shot_and_screen_cleanup(self):
        self.send(*SETUP, PAIR, ROLL, TRIP)
        self.advance(0.5)
        self.assertTrue(all(s["state"] == "flight" for s in self.state()))
        self.advance(3.6)
        self.assertEqual([v["id"] for v in self.state()], ["pair"])
        self.send("back motor main y 90")
        self.assertEqual(self.part("tail")["speed"], -210)
        self.send("screen screen")
        self.assertFalse(self.state())


class Scenes(SceneCase, TestCase):
    def run_scene(self, scene):
        self.q.scenes.stage(self.q, decode(scene.encode()))
        self.send("play recall " + scene.tag)
        self.q.scenes.advance(self.q)
        self.q.tick()

    def test_examples_remap_through_scene_and_headless_rehearsal(self):
        for name, count in (("rotor", 32), ("flight", 26)):
            with self.subTest(name=name):
                blob = sheet(name)
                doc = from_sheet(BytesIO(blob))
                replay = rehearse(BytesIO(), scene=doc)
                plain = rehearse(BytesIO(blob))
                self.assertEqual(len(doc.steps), count)
                self.assertEqual(plain["accepted"], count)
                self.assertEqual(plain["duplicates"], 0)
                self.assertFalse(plain["recording"] or plain["projected"])
                if name == "rotor":
                    self.assertEqual(plain["property_links"][0]["value"], -210)
                    self.assertEqual(replay["property_links"][0]["value"], -210)
                    self.assertNotEqual(replay["property_links"][0]["source"], "A.main.speed")
                else:
                    self.assertNotIn("property_links", plain)
                    self.assertNotIn("property_links", replay)
                    self.assertEqual(plain["motion3d"]["parts"]["wheel"]["speed"], 0)

    def test_selected_model_replays_current_pose_and_previous_driver(self):
        self.send(*SETUP, "p pivot B.tail origin", "f parent B.tail A.main", PAIR)
        self.advance(2.65)
        instant = self.mat("tail")
        later = Sample(self.q.model, self.now + 0.6).frame("tail").matrix()
        doc = snapshot(self.q, [], model=True)
        self.assertNotIn(b"B.tail.speed", doc.encode())
        self.assertFalse(doc.can_add)
        self.q.hide()
        self.q.show(1280, 720)
        self.advance(0.1)
        self.run_scene(doc)
        self.same(instant, self.mat("tail"))
        self.advance(0.6)
        self.same(later, self.mat("tail"))
        current = self.state()[0]
        self.assertIn(".tail.speed", current["target"])
        self.assertNotEqual(current["id"], "pair")
        self.send("back unlink " + current["id"] + " restore")
        self.assertEqual(self.part("tail")["speed"], 16)

    def test_selection_refuses_to_silently_convert_a_flight_to_a_static_rate(self):
        self.send(*SETUP, ROLL)
        with self.assertRaises(ValueError):
            snapshot(self.q, [], model=True)
        self.send(TRIP)
        with self.assertRaises(ValueError):
            snapshot(self.q, [], model=True)
        with self.assertRaises(ValueError):
            create("selection", [Step(0, v) for v in (*SETUP, ROLL)], 0)

    def test_recording_remaps_creation_ids_and_link_ids_preserving_caption(self):
        steps = [Step(0, s) for s in (*SETUP, PAIR, PAIR)]
        steps.extend(
            [Step(200, "end unlink pair restore"), Step(250, "cap say | Keep pair and A.main.speed")]
        )
        s = create("recording", steps, 420)
        self.assertEqual(len(s.steps), 9)
        self.assertIn("unlink g7 restore", s.steps[7].line)
        self.assertIn("Keep pair and A.main.speed", s.steps[8].line)
        self.run_scene(s)
        self.assertEqual(self.state()[0]["value"], -210)
        self.advance(0.43)
        self.q.scenes.advance(self.q)
        self.assertFalse(self.state())
        self.assertEqual(self.part("tail")["speed"], 16)

    def test_invalid_or_foreign_reference_cannot_replace_reviewed_scene(self):
        original = create("sheet", [Step(0, s) for s in (*SETUP, PAIR)], 3000)
        self.q.scenes.stage(self.q, original)
        for s in ["bad unlink z", "bad link external.main.speed B.tail.speed"]:
            with self.assertRaises(ValueError):
                create("sheet", [Step(0, x) for x in (*SETUP, s)], 300)
        cycle = create("sheet", [Step(0, s) for s in (*SETUP, PAIR, "w link B.tail.speed A.main.speed")], 300)
        with self.assertRaises(ValueError):
            self.q.scenes.stage(self.q, cycle)
        self.assertIs(self.q.scenes.scene, original)
        self.assertFalse(self.q.used)

    def test_scene_stop_removes_owned_links_without_releasing_ids(self):
        s = create("sheet", [Step(0, v) for v in (*SETUP, PAIR, ROLL, TRIP)], 5500)
        self.run_scene(s)
        self.advance(0.42)
        self.assertEqual(len(self.state()), 2)
        prior = self.mat("tail")
        reserved = dict(self.q.used)
        self.send("stop stop_scene play")
        self.assertFalse(self.state())
        self.advance(0.5)
        self.same(prior, self.mat("tail"))
        self.assertTrue(reserved.items() <= self.q.used.items())
        self.assertEqual(self.q.submit("play recall " + s.tag), "duplicate")

    def test_finished_sheet_drops_unconsumed_arm(self):
        doc = create("sheet", [Step(0, line) for line in (*SETUP, ROLL)], 200)
        self.run_scene(doc)
        self.assertEqual(self.state()[0]["state"], "waiting")
        self.advance(0.21)
        self.q.scenes.advance(self.q)
        self.assertFalse(self.state())
        self.send(TRIP)
        self.assertFalse(self.state())


class Controls(TestCase):
    setUp = gui.Controls.setUp
    show = gui.Controls.show

    def open(self):
        self.show()
        bar = self.bar
        for line in SETUP:
            self.clock += 0.04
            self.assertEqual(bar.issue(line), "accepted")
        bar.draw()
        bar.parts_button.invoke()
        self.root.update()
        p = bar.parts.connections
        p.tab.invoke()
        self.root.update()
        self.assertTrue(p.opened and p.frame.winfo_ismapped())
        return p

    def test_only_active_local_rendering_with_spare_time_polls_more_often(self):
        b = self.bar
        self.assertEqual(b.refresh_delay(5), 92)
        self.open()
        self.assertEqual(b.refresh_delay(5), 19)
        self.assertEqual(b.issue(PAIR), "accepted")
        self.assertEqual(b.refresh_delay(5), 11)
        self.assertEqual(b.refresh_delay(16), 8)
        b.steady.set(True)
        self.assertEqual(b.refresh_delay(5), 19)
        b.steady.set(False)
        b.reuse.set(False)
        self.assertEqual(b.refresh_delay(5), 19)
        b.reuse.set(True)
        self.worker.ready = False
        self.assertEqual(b.refresh_delay(5), 19)
        self.worker.ready = True
        b.pipe = object()
        try:
            self.assertEqual(b.refresh_delay(5), 19)
        finally:
            b.pipe = None
        self.assertEqual(b.issue("p pause"), "accepted")
        self.assertEqual(b.refresh_delay(5), 19)

    def test_gain_example_is_a_local_preview_then_one_deliberate_delivery(self):
        p = self.open()
        b = self.bar
        original = b.ink.model
        used = dict(b.ink.used)
        p.buttons["ratio"].invoke()
        p.vars["axis"].set("x")
        self.assertIn("-210", p.hint["text"])
        self.assertEqual(b.ink.used, used)
        self.assertIs(b.ink.model, original)
        p.buttons["link"].invoke()
        self.assertIn("link A.main.speed B.tail.speed", b.line.get())
        self.assertEqual(b.ink.used, used)
        b.send.invoke()
        self.root.update()
        result = b.ink.cue_status()["property_links"][0]
        self.assertEqual(result["value"], -210)
        self.assertEqual(result["id"], p.selected)
        b.send.invoke()
        self.assertEqual(len(b.ink.used), len(used) + 1)
        p.buttons["restore"].invoke()
        self.assertEqual(b.ink.part_status()["parts"]["tail"]["speed"], -210)
        b.send.invoke()
        self.assertEqual(b.ink.part_status()["parts"]["tail"]["speed"], 16)
        self.assertFalse(p.keys)

    def test_single_field_never_accepts_command_tokens(self):
        p = self.open()
        b = self.bar
        for field, bad in (
            ("gain", "1 axis=y"),
            ("gain", "1 | hello"),
            ("low", "nan"),
            ("high", "42,3"),
            ("gain", "1/0"),
        ):
            before, ids = b.line.get(), dict(b.ink.used)
            old = p.vars[field].get()
            p.vars[field].set(bad)
            self.assertEqual(str(p.buttons["link"]["state"]), "disabled")
            p.draft("link")
            self.assertEqual((b.line.get(), b.ink.used), (before, ids))
            p.vars[field].set(old)

    def test_stale_input_does_not_redirect_or_overwrite_entry(self):
        p = self.open()
        b = self.bar
        text = b.line.get()
        self.clock += 0.1
        b.ink.submit("gone drop main")
        b.ink.submit("again ball main 0 0 0 12")
        p.draft("link")
        self.assertEqual(b.line.get(), text)
        self.assertEqual(p.vars["source"].get(), "")
        self.assertFalse(b.ink.model.bindings)
        self.assertEqual(str(p.buttons["link"]["state"]), "disabled")

    def test_flight_preview_uses_explicit_conversion_and_temporary_lock(self):
        p = self.open()
        b = self.bar
        p.vars["source"].set("next.accel")
        p.vars["target"].set("C.pointer.lean")
        self.assertIn("tilt", p.units["text"])
        self.assertIn("Example", p.hint["text"])
        p.buttons["link"].invoke()
        self.assertIn("via=tilt", b.line.get())
        b.send.invoke()
        self.assertIn("Waiting", p.value["text"])
        self.clock += 0.1
        b.issue(TRIP)
        self.clock += 1
        b.parts.sync(True)
        self.assertIn("Flight", p.prior["text"])
        self.clock += 4
        b.ink.tick()
        b.parts.sync(True)
        self.assertFalse(p.keys)
        p.tab.invoke()
        self.assertTrue(p.body.winfo_manager())
        self.assertFalse(p.opened)

    def test_hiding_closes_driver_and_makes_old_retry_inert(self):
        p = self.open()
        b = self.bar
        p.buttons["link"].invoke()
        cmd = b.line.get()
        b.send.invoke()
        self.assertTrue(p.keys)
        b.clear()
        self.assertFalse(b.ink.model or p.keys)
        self.assertEqual(b.issue(cmd), "duplicate")
        self.assertFalse(b.ink.model)

    def test_quick_link_button_from_scenes_and_compact_can_draft_restore(self):
        p = self.open()
        b = self.bar
        b.scenes.open()
        self.clock += 0.02
        b.issue(PAIR)
        self.root.update()
        self.assertTrue(p.shortcut_button.winfo_ismapped())
        self.assertIn("-210", p.shortcut_button.cget("text"))
        self.clock += 0.02
        b.issue("flip motor main z -60")
        self.assertIn("+140", p.shortcut_button.cget("text"))
        used = dict(b.ink.used)
        b.toggle_size()
        p.shortcut_button.invoke()
        self.root.update()
        self.assertTrue(p.frame.winfo_ismapped())
        self.assertFalse(b.compact)
        self.assertEqual(p.selected, "pair")
        p.buttons["restore"].invoke()
        self.assertEqual(b.ink.used, used)
        self.assertIn("unlink pair restore", b.line.get())
        b.send.invoke()
        self.root.update()
        self.assertFalse(p.shortcut_button.winfo_ismapped())
        self.assertEqual(b.ink.part_status()["parts"]["tail"]["speed"], 16)

    def test_shortcut_shown_after_twenty_second_scene_and_three_direction_states(self):
        b = self.bar
        b.scenes_button.invoke()
        b.scenes.example("Rotor links")
        self.show()
        b.scenes.play()
        b.draw()
        self.assertTrue(b.ink.scenes.current)
        directions = set()
        for _ in range(85):
            self.clock += 0.25
            b.draw()
            current = b.parts.connections.shortcut_label
            if current:
                directions.add(current)
        self.assertEqual(len(directions), 2)
        self.assertIsNone(b.ink.scenes.current)
        self.assertIsNotNone(b.parts.connections.shortcut_label)
        panel = b.parts.connections
        panel.shortcut_button.invoke()
        self.root.update()
        self.assertTrue(panel.opened)
        panel.buttons["restore"].invoke()
        candidate = b.line.get()
        self.assertIn(" restore", candidate)
        self.assertEqual(len(b.ink.used), 33)
        b.send.invoke()
        self.assertEqual(b.issue(candidate), "duplicate")
        self.assertEqual(len(b.ink.used), 34)
        self.assertEqual(b.ink.part_status()["parts"]["tail"]["speed"], 18)
        self.assertFalse(b.ink.model.bindings)

    def test_scene_example_opens_for_review_without_auto_play(self):
        b = self.bar
        b.scenes_button.invoke()
        b.scenes.example("Rotor links")
        self.root.update()
        self.assertIsNotNone(b.ink.scenes.scene)
        self.assertFalse(b.ink.scenes.current or b.layer or b.ink.used)
        self.assertIn("link", b.ink.scenes.scene.steps[27].line)


class Handoff(SceneCase, TestCase):
    def setUp(self):
        super().setUp()
        from aurora_buddy_ink_render import InkPainter

        self.painter = InkPainter((640, 360))
        self.send(*SETUP)
        self.point = (446, 82)

    def sample(self, color="yellow"):
        from PIL import Image
        from aurora_buddy_water import ModelFrame

        return ModelFrame(
            self.q.model, Image.new("RGBA", (96, 60), color), {"tail": (0.5, 0.5)}, self.now, False
        )

    def paint(self, packet=None, enabled=True):
        self.painter.paint(self.q, model_frame=packet, changes_only=enabled)
        return self.painter.frame.getpixel(self.point)

    def test_hold_only_the_last_color_tile_not_projection_labels_or_gaze(self):
        self.send("tag label 20 30 | Tail", "pin attach tag@1 B.tail", "eyes look_at B.tail")
        for line in (PAIR, "rev motor A.main y -60", "back motor A.main y 90", "cut unlink pair restore"):
            old = self.sample()
            self.assertEqual(self.paint(old), (255, 255, 0, 255))
            self.assertTrue(self.q.links.observed(self.now))
            self.assertTrue(self.painter._labels)
            self.advance(0.04)
            self.send(line)
            self.assertFalse(old.matches(self.q.model, self.now, False))
            self.assertEqual(self.paint(), (255, 255, 0, 255))
            self.assertFalse(self.q.links.observed(self.now))
            self.assertFalse(self.q.links.snapshot(self.now))
            self.assertFalse(self.painter._labels)
            self.assertAlmostEqual(self.painter.rate_deadline, old.sampled + 0.16)
            self.advance(0.04)
            self.assertEqual(self.paint(self.sample("blue")), (0, 0, 255, 255))
            self.assertIsNone(self.painter.rate_deadline)
            self.assertTrue(self.q.links.observed(self.now))
        self.assertEqual(self.part("tail")["speed"], 16)

    def test_lifetime_runs_from_sample_not_from_change_or_retry(self):
        old = self.sample()
        self.paint(old)
        self.advance(0.125)
        self.send(PAIR)
        self.assertEqual(self.paint()[3], 255)
        self.advance(0.03)
        self.assertEqual(self.q.submit(PAIR), "duplicate")
        self.assertEqual(self.paint()[3], 255)
        self.advance(0.009)
        self.assertEqual(self.paint()[3], 0)
        self.assertIsNone(self.painter.rate_deadline)
        self.assertIsNone(self.painter._model_key)

    def test_view_drop_recreation_and_clear_cannot_keep_pixels(self):
        self.paint(self.sample())
        self.send(PAIR, "v view 32 15")
        self.assertEqual(self.paint()[3], 0)
        self.paint(self.sample())
        self.send("flip motor A.main y -60", "gone drop tail", "D block tail 0 0 0 3 15 2 @sky")
        self.assertEqual(self.paint()[3], 0)
        self.paint(self.sample())
        self.send("new link A.main.speed D.tail.speed", "wipe clear")
        self.assertEqual(self.paint()[3], 0)
        self.assertFalse(self.painter._model_key)

    def test_no_rate_handoff_in_steady_full_repaint_or_after_hide(self):
        self.paint(self.sample())
        self.send(PAIR)
        self.assertEqual(self.paint(enabled=False)[3], 0)
        self.paint(self.sample())
        self.send("rev motor A.main y -60")
        self.q.board.reduced = True
        self.assertEqual(self.paint()[3], 0)
        self.q.board.reduced = False
        self.paint(self.sample())
        self.send("back motor A.main y 90")
        self.q.hide()
        self.q.show(1280, 720)
        self.assertEqual(self.paint()[3], 0)
        self.assertFalse(self.q.links.rate_pair)
        self.assertEqual(self.q.submit(PAIR), "duplicate")

    def test_flight_keeps_the_dials_only_at_start_and_natural_landing(self):
        self.send(ROLL, LEAN)
        self.paint(self.sample())
        self.send(TRIP)
        self.assertEqual(self.paint()[3], 255)
        self.advance(3.96)
        self.paint(self.sample())
        self.advance(0.05)
        self.assertFalse(self.state())
        self.assertEqual(self.paint()[3], 255)
        self.advance(0.13)
        self.assertEqual(self.paint()[3], 0)
