"""Independent 3D motion. Deterministic clocks, no desktop projection or provider."""

from dataclasses import replace
import io
import json
import math
import time
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import guide
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_live_ink import LiveInk
from aurora_buddy_motion3d import IDENTITY, Sample
from aurora_buddy_water import ASSETS, ModelFrame, ModelWorker, mesh_centers


class PartMotion(TestCase):
    def setUp(self):
        self.now = 1.
        self.ink = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.ink.close)
        self.ink.show(1280, 720)
        self.now += 1.

    def send(self, *commands):
        for cmd in commands:
            self.assertEqual(self.ink.submit(cmd), "accepted", cmd)

    def advance(self, seconds):
        self.now += seconds
        self.ink.tick()

    def rig(self):
        self.send("scene sketch", "A rod arm 0 0 0 48 0 0 2", "B block paddle 48 0 0 6 24 6",
                  "C ball dot 48 12 0 3", "p pivot arm origin", "a parent paddle arm", "b parent dot paddle")

    def frame(self, name):
        return Sample(self.ink.model, self.now).frame(name)

    def close_to(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=7)

    def state(self):
        q = self.ink
        return (q.model, q.part_status(), q.tracking_status(), q.mark_status(), q.link.delivered,
                dict(q.used), q.link._serial, q.board.motion.watch, q.buddy.bubble)

    def refuses(self, *commands):
        before = self.state()
        for cmd in commands:
            with self.subTest(cmd=cmd):
                with self.assertRaises(ValueError):
                    self.ink.submit(cmd)
                self.assertEqual(self.state(), before)
                self.assertFalse(self.ink.link.pending)

    def test_children_rotate_on_different_axes_and_an_unrelated_mark_stays_independent(self):
        self.rig()
        self.send("D ball still -50 0 0 3", "one motor A.arm z 90", "two motor paddle x -90",
                  "v label 30 20 | Text")
        before = self.ink.mark_status()
        self.advance(1)
        self.close_to(self.frame("arm").point((24, 0, 0)), (0, 24, 0))
        self.close_to(self.frame("paddle").point((48, 0, 0)), (0, 48, 0))
        self.close_to(self.frame("dot").point((48, 12, 0)), (0, 48, -12))
        self.assertEqual(self.frame("still"), IDENTITY)
        self.assertEqual(self.ink.mark_status(), before)
        self.assertEqual(self.ink.part_status()["parts"]["paddle"]["phase"], 270)

    def test_turn_and_motor_distinguish_part_and_parent_axes(self):
        self.send("s sketch", "a ball local 0 0 0 2", "b ball other 0 0 0 2",
                  "r turn local z 90", "t turn other z 90",
                  "l motor local x 90 local", "p motor other x 90 parent")
        self.advance(1)
        self.close_to(self.frame("local").point((0, 1, 0)), (0, 0, 1))
        self.close_to(self.frame("other").point((0, 1, 0)), (-1, 0, 0))
        self.send("h motor local stop", "z motor other stop", "x turn local x -90", "y turn other x -90 parent")
        self.close_to(self.frame("local").matrix(), self.frame("other").matrix())

    def test_rate_reversal_pivot_and_axis_changes_do_not_jump(self):
        self.rig()
        self.send("m motor arm z 90")
        self.advance(.75)
        pose = self.frame("arm")
        self.send("r motor arm z -45")
        self.close_to(self.frame("arm").matrix(), pose.matrix())
        self.advance(1.5)
        self.close_to(self.frame("arm").matrix(), IDENTITY.matrix())
        self.advance(.5)
        pose = self.frame("arm")
        self.send("p2 pivot A.arm 4 -2.5 3", "mx motor A.arm y 75 parent")
        self.close_to(self.frame("arm").matrix(), pose.matrix())
        self.advance(2.)
        pivot = (4., -2.5, 3.)
        self.close_to(self.frame("arm").point(pivot), pose.point(pivot))
        self.send("back pivot arm center")
        center = self.frame("arm").point((24, 0, 0))
        self.advance(1)
        self.close_to(self.frame("arm").point((24, 0, 0)), center)

    def test_pose_independent_of_sampling_and_initial_warmup(self):
        self.rig()
        self.ink.warming = self.now
        self.advance(3)
        self.send("m motor arm y -120", "n motor paddle x 330")
        self.advance(3)
        self.assertEqual(self.ink.part_status()["parts"]["arm"]["phase"], 0)
        self.ink.ready()
        self.close_to(self.frame("dot").matrix(), IDENTITY.matrix())
        scene = self.ink.model
        final = scene.model(self.now + 4)
        for i in range(99):
            scene.model(self.now + i / 25)
        self.advance(4)
        self.assertEqual(scene.model(self.now), final)
        self.assertEqual(self.ink.part_status()["parts"]["paddle"]["phase"], 240)

    def test_pause_play_and_steady_suppress_motion_without_resetting_the_others(self):
        self.rig()
        self.send("u motor arm y 60", "v motor paddle x -120", "w glide 65 66 33 6")
        self.advance(2)
        self.send("pause1 pause")
        state = self.ink.model.model(self.now)
        resting = self.ink.model.position(self.now)
        self.advance(14)
        self.assertEqual(self.ink.model.model(self.now), state)
        self.assertEqual(self.ink.model.position(self.now), resting)
        self.assertFalse(self.ink.model.moving(self.now))
        self.send("rate motor arm z 20", "go play", "x motor paddle stop")
        self.assertTrue(self.ink.model.moving(self.now))
        steady = self.ink.model.model(self.now, True)
        self.advance(1)
        self.assertEqual(self.ink.model.model(self.now, True), steady)
        self.assertEqual(self.ink.part_status()["parts"]["arm"]["phase"], 140)
        self.assertEqual(self.ink.part_status()["parts"]["paddle"]["phase"], 120)
        self.send("stop motor arm stop")
        self.assertFalse(self.ink.model.moving(self.now))

    def test_moving_parent_change_and_none_preserve_pose_and_future_shift(self):
        self.rig()
        self.send("D block crane -15 -15 0 9 9 9", "m motor arm z -65", "m2 motor crane y 42",
                  "sp motor paddle x 30", "shift1 shift crane 20 30 0")
        self.advance(.3)
        before = self.frame("dot").matrix()
        self.send("r parent B.paddle D.crane")
        self.close_to(self.frame("dot").matrix(), before)
        self.advance(1.)
        self.assertNotEqual(self.frame("dot").matrix(), before)
        after = self.frame("paddle").matrix()
        self.send("n parent paddle none", "hold motor paddle stop")
        self.close_to(self.frame("paddle").matrix(), after)
        self.advance(2.)
        self.close_to(self.frame("paddle").matrix(), after)
        self.assertEqual(self.ink.part_status()["parts"]["dot"]["parent"], "paddle")

    def test_shift_carries_children_while_growth_and_radial_copy_count_stay_local(self):
        self.rig()
        self.send("m shift arm 10 4 -4", "r repeat arm 9 z")
        self.advance(.275)
        self.close_to(self.frame("dot").point((48, 12, 0)), (53, 14, -2))
        self.advance(1)
        self.close_to(self.frame("dot").point((48, 12, 0)), (58, 16, -4))
        self.assertEqual([s["copies"] for s in self.ink.model.model(self.now)["solids"]], [9, 1, 1])

    def test_repeated_parent_swaps_keep_two_tilted_bodies_rigid_at_the_session_limit(self):
        self.send("s sketch", "a ball ax -32 0 0 2", "b ball by 32 0 0 2",
                  "t turn ax x 45", "u turn by z 45")
        original = Sample(self.ink.model, self.now)
        commands = ("ax by", "ax none", "by ax", "by none")
        for i in range(315):
            self.send(f"swap{i} parent {commands[i % 4]}")
            for name in ("ax", "by"):
                self.close_to(self.frame(name).matrix(), original.frame(name).matrix())
        self.assertEqual(len(self.ink.used), 320)
        self.assertEqual(self.ink.submit("swap0 parent ax by"), "duplicate")
        self.refuses("extra parent ax by")

    def test_drop_preserves_child_and_never_rebinds_to_an_identically_named_parent(self):
        self.rig()
        self.send("m motor arm z 45", "n motor paddle y -80", "t label 20 30 | Tag",
                  "track attach t@1 B.paddle", "eye look_at C.dot")
        self.advance(1)
        p = self.frame("paddle")
        self.send("del drop arm")
        self.close_to(self.frame("paddle").matrix(), p.matrix())
        self.assertEqual(self.ink.part_status()["parts"]["paddle"]["parent"], "none")
        self.assertEqual(self.ink.tracking_status()["gaze"], "C.dot")
        self.send("new ball arm 0 0 0 8", "m2 motor new.arm z 33")
        self.refuses("zz parent B.paddle A.arm", "zz motor A.arm z 45")
        self.assertEqual(self.ink.submit("m motor arm z 45"), "duplicate")
        self.advance(1)
        self.close_to(self.frame("paddle").point((48, 0, 0)), p.point((48, 0, 0)))
        self.assertNotEqual(self.frame("paddle").matrix(), p.matrix())
        self.send("del2 drop paddle")
        self.assertEqual(self.ink.tracking_status()["lost"], ["t"])
        self.assertEqual(self.ink.part_status()["parts"]["dot"]["parent"], "none")

    def test_drive_on_parent_is_inherited_once_and_removal_preserves_orientation(self):
        self.rig()
        self.send("x drive arm z", "f spin 50")
        self.advance(1.)
        state = self.ink.model.model(self.now)
        self.assertAlmostEqual(state["turn"], 1.55)
        self.close_to(state["transforms"]["arm"], IDENTITY.matrix())
        pose = self.frame("paddle")
        self.close_to(pose.point((48, 0, 0)), (48*math.cos(1.55), 48*math.sin(1.55), 0))
        self.send("remove drop arm")
        self.assertEqual(self.ink.model.drive, "all")
        self.assertEqual(self.ink.model.model(self.now)["turn"], 0)
        self.close_to(self.frame("paddle").matrix(), pose.matrix())

    def test_legacy_drop_without_independent_motion_retains_original_turn_and_state_shape(self):
        self.send("s sketch", "a ball tip 30 0 0 5", "b ball core 0 0 0 7", "d drive tip x", "r spin 50")
        self.advance(1)
        self.send("v drop tip")
        state = self.ink.model.model(self.now)
        self.assertEqual((state["drive"], state["turn"]), ("all", 1.55))
        self.assertNotIn("transforms", state)

    def test_cycle_missing_part_invalid_values_and_wrong_identity_leave_state_untouched(self):
        self.refuses("x unrig all", "x motor missing y 44")
        self.rig()
        self.refuses("x motor arm yaw 1", "x motor arm y nan", "x motor arm z 1e5",
                     "x motor arm z 720.1", "x motor arm x -721", "x turn arm y 4.22",
                     "x pivot arm 0 0", "x pivot arm 101 0 0", "x parent arm dot",
                     "x parent C.dot C.dot", "x parent arm A.dot", "x parent paddle missing",
                     "x motor missing stop", "x pivot arm unknown", "x pivot arm 7 4 2 3",
                     "x motor arm z 56 world", "x motor arm stop 1", "x parent arm all",
                     "x turn arm z 22 local extra", "x unrig missing", "x parent arm C.dot | Bad")
        self.send("x motor arm z -720", "max turn paddle x +720.0 parent")

    def test_canonical_ids_are_checked_before_binding_or_spending_another_action(self):
        self.rig()
        self.send("first motor A.arm z +90.0", "step turn C.dot x 30", "p2 pivot paddle -0 0.0 +0")
        self.advance(.6)
        before = self.state()
        for retry in ("first motor A.arm z 90 local", "step turn C.dot x 30.0 local", "p2 pivot paddle origin"):
            self.assertEqual(self.ink.submit(retry), "duplicate")
            self.assertEqual(self.state(), before)
        self.refuses("step turn C.dot x 60", "first motor A.arm z 90 parent")
        draft = prepare_entry("turn C.dot x 30 local", self.ink.used, automatic=True)
        self.assertEqual(draft.state(self.ink.used), "duplicate")
        self.assertEqual(draft.cmd.key, "step")
        self.send("end off")
        self.assertEqual(self.ink.submit("step turn C.dot x 30"), "duplicate")
        self.assertIsNone(self.ink.part_status())
        self.ink.hide()
        self.ink.show(1280, 720)
        self.assertEqual(self.ink.submit("first motor A.arm z 90"), "duplicate")
        self.assertIsNone(self.ink.model)

    def test_speech_interruption_disarms_and_never_replays_the_motor(self):
        self.rig()
        command = "new motor A.arm x 80 | One motor"
        with patch.object(self.ink.link, "advance", return_value=[]):
            with self.assertRaises(RuntimeError):
                self.ink.submit(command)
        self.assertIsNone(self.ink.model)
        self.assertFalse(self.ink.board.listening)
        self.ink.show(1280, 720)
        self.assertEqual(self.ink.submit(command), "duplicate")
        self.assertIsNone(self.ink.model)

    def test_mesh_centers_combine_material_batches_and_rotate_around_the_layer(self):
        parts = ("hub", "tip")
        mesh = {"meshes": [
            {"layer": "hub", "vertices": [10, 0, 0, 14, 0, 0]},
            {"layer": "tip", "vertices": [24, 0, 0, 30, 0, 0]},
            {"layer": "hub", "vertices": [13, 0, 0, 20, 0, 0]},
        ]}
        self.ink.mesh_parts = parts
        self.ink.mesh_centers = mesh_centers(mesh, parts)
        self.assertEqual(self.ink.mesh_centers, ((-50., 0., 0.), (70., 0., 0.)))
        self.send("asset model", "p parent asset.tip asset.hub", "m motor hub z 90")
        self.advance(1.)
        self.close_to(self.frame("hub").point((-50, 0, 0)), (-50, 0, 0))
        self.close_to(self.frame("tip").point((70, 0, 0)), (-50, 120, 0))
        self.send("hidden part hub off", "exploded explode 30")
        self.assertEqual(self.ink.tracking_status()["parts"], ["asset.tip"])
        self.assertFalse(self.ink.part_status()["parts"]["hub"]["visible"])
        self.send("clear unrig all")
        self.assertNotIn("transforms", self.ink.model.model(self.now))
        self.assertEqual(self.ink.model.hidden, {"hub"})

    def test_builtin_hardware_and_legacy_turbine_flow_are_separate(self):
        self.send("m turbine", "flow flow 45", "s spin 0", "x motor m.runner x -90",
                  "t motor m.guide x 45", "f focus blade")
        self.advance(1)
        self.close_to(self.frame("runner").point((0, 1, 0)), (0, 0, -1))
        self.assertEqual(self.ink.model.model(self.now)["turn"], 0)
        self.assertGreater(self.ink.model.model(self.now)["travel"], 0)
        self.refuses("bad motor m.blade x 90", "bad motor water z 30", "bad parent shaft water")
        self.send("a unrig runner", "b spin auto")
        self.assertEqual(set(self.ink.model.model(self.now)["transforms"]), {"guide"})
        self.send("c sketch", "d ball runner 0 0 0 10")
        self.assertFalse(self.ink.model.joints)
        self.refuses("bad turn m.runner z 20")

    def test_stale_frame_never_steers_the_eyes_or_attached_mark_after_motion_changes(self):
        self.rig()
        self.send("j motor arm z 45", "t label 24 29 | Mark", "r attach t@1 C.dot", "w look_at C.dot")
        paint = InkPainter((1280, 720))
        old = ModelFrame(self.ink.model, Image.new("RGBA", (32, 20)), {"dot": (.5, .5)}, self.now, False)
        paint.paint(self.ink, model_frame=old)
        self.assertTrue(self.ink.tracking_status()["attachments"]["t"]["shown"])
        self.send("k motor arm z -45")
        paint.paint(self.ink, model_frame=old)
        self.assertFalse(self.ink.tracking_status()["attachments"]["t"]["shown"])
        self.assertFalse(self.ink.tracking_status()["resolved"]["watch"])
        paint.paint(self.ink, model_frame=replace(old, settings=self.ink.model))
        self.assertTrue(self.ink.tracking_status()["attachments"]["t"]["shown"])
        self.advance(.6)
        self.assertFalse(self.ink.tracking_status()["attachments"]["t"]["shown"])

    def test_worker_does_not_recycle_equal_settings_across_distinct_scene_identities(self):
        class FakeRenderer:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def render(self, obj, t, size, reduced):
                return ModelFrame(obj, None, {}, t, reduced)

        self.rig()
        self.advance(3.)
        worker = ModelWorker(FakeRenderer)
        self.addCleanup(worker.close)
        for scene in (self.ink.model, replace(self.ink.model)):
            stop = time.monotonic() + 2.
            while True:
                frame = worker.sample(scene, self.now, (800, 450), False)
                if frame or time.monotonic() >= stop:
                    break
                time.sleep(.01)
            self.assertIsNotNone(frame)
            self.assertIs(frame.settings, scene)
            self.advance(1)
            self.assertIs(worker.sample(scene, self.now, (800, 450), False), frame)

    def test_old_moving_frame_cannot_become_a_final_pose_when_the_animation_ends(self):
        self.rig()
        current = self.ink.model
        image = Image.new("RGBA", (32, 20), "#ffff00")
        first = ModelFrame(current, image, {"arm": (.5, .5)}, self.now, False)
        self.advance(3)
        painter = InkPainter((800, 450))
        self.assertFalse(current.moving(self.now))
        final = replace(first, sampled=self.now)
        for bad in (first, replace(final, settings=replace(current)), replace(final, reduced=True),
                    replace(final, sampled=self.now + 1)):
            self.assertFalse(bad.matches(current, self.now, False))
            self.assertEqual(painter.paint(self.ink, model_frame=bad).getpixel((400, 220))[3], 0)
        self.advance(3)
        self.assertTrue(final.matches(current, self.now, False))
        self.assertEqual(painter.paint(self.ink, model_frame=final).getpixel((400, 220)), (255, 255, 0, 255))

    def test_all_32_layers_in_reverse_order_compose_once_and_reject_a_long_cycle(self):
        self.ink.mesh_parts = tuple(f"n{i}" for i in range(32))
        self.ink.mesh_centers = ((0., 0., 0.),) * 32
        self.send("m model")
        for i in reversed(range(1, 32)):
            self.send(f"p{i} parent m.n{i} m.n{i-1}")
        for i in range(32):
            self.send(f"m{i} motor n{i} z {i+1}")
        self.advance(1)
        self.refuses("x parent n0 n31")
        total = math.radians(sum(range(1, 33)))
        self.close_to(self.frame("n31").point((1, 0, 0)), (math.cos(total), math.sin(total), 0))
        self.assertEqual(len(self.ink.model.model(self.now)["transforms"]), 32)
        self.send("all unrig all")
        self.assertFalse(self.ink.model.joints)
        self.assertEqual(self.ink.submit("m31 motor n31 z 32.0"), "duplicate")

    def test_clockwork_cue_sheet_hold_release_and_rejoin_with_exactly_one_retry(self):
        rows = [json.loads(line) for line in (ASSETS / "clockwork.jsonl").read_text("utf8").splitlines()]
        duplicate = 0
        coords = []
        for stamp in (9., 11., 13., 17., 20.5, 21.):
            while rows and rows[0]["at"] <= stamp:
                evt = rows.pop(0)
                self.now = max(math.nextafter(self.now, math.inf), 2 + evt["at"])
                duplicate += self.ink.submit(evt["line"]) == "duplicate"
            self.now = max(self.now, 2 + stamp)
            coords.append(self.frame("moon").point((80, 0, 2)))
        self.assertEqual(duplicate, 1)
        self.assertNotEqual(coords[0], coords[1])
        self.close_to(coords[2], coords[3])
        self.close_to(coords[3], coords[4])
        self.assertNotEqual(coords[4], coords[5])
        self.assertEqual(self.ink.part_status()["parts"]["moon"]["parent"], "planet")
        self.assertEqual(self.ink.tracking_status()["gaze"], "bead.moon")

    def test_headless_rehearsal_reports_phase_and_handles_without_private_caption(self):
        steps = [(0., "one sketch"), (.1, "two ball rotor 30 0 0 7"), (.2, "x pivot rotor origin"),
                 (1., "m motor two.rotor z 90 | PRIVATE"), (2., "m motor two.rotor z 90.0 local | PRIVATE")]
        result = rehearse(io.BytesIO(b"\n".join(json.dumps(dict(at=t, line=line)).encode() for t, line in steps)))
        self.assertEqual((result["accepted"], result["duplicates"]), (4, 1))
        row = result["motion3d"]["parts"]["rotor"]
        self.assertEqual((row["ref"], row["phase"]), ("two.rotor", 90.))
        self.assertEqual(len(row["frame"]), 12)
        self.assertNotIn("PRIVATE", repr(result))
        self.assertFalse(result["recording"] or result["projected"])

    def test_guide_example_runs_and_resets_without_changing_original_drive(self):
        for i, line in enumerate(guide()["topics"]["Rig"]["examples"]):
            self.send(f"id{i} {line}")
            self.advance(.4)
        self.assertFalse(self.ink.model.joints)
        self.assertEqual((self.ink.model.drive, self.ink.model.spin), ("all", 0))
