"""Operator-level ordered turns, velocities, model-space measurements and safe scene round trips."""

import io
import math
from dataclasses import replace
from unittest import TestCase

from PIL import Image

from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import guide
from aurora_buddy_motion3d import Sample
from aurora_buddy_projection import Trail
from aurora_buddy_scene_file import decode, from_sheet, load
from aurora_buddy_scene_snapshot import snapshot
from aurora_buddy_water import ASSETS, ModelFrame
from tests import test_buddy_live_ink_scenes as scenarios


class RotationTests(TestCase):
    setUp = scenarios.Live.setUp
    reset = scenarios.Live.reset
    play = scenarios.Live.play

    def send(self, *lines):
        for line in lines:
            self.assertEqual(self.q.submit(line), "accepted", line)

    def point(self, xyz=(1., 0., 0.), after=0.):
        sample = Sample(self.q.model, self.t+after)
        return sample.frame("all").point(xyz)

    def same(self, a, b):
        self.assertLess(math.dist(a, b), 1.e-9)

    def test_ordered_local_and_parent_steps_are_different(self):
        self.send("s sketch", "r rotate all z 90", "t rotate all y 90")
        self.same(self.point(), (0, 1, 0))
        self.send("h orient all 0 0 0", "r2 rotate all z 90", "t2 rotate all y 90 local")
        self.same(self.point(), (0, 0, -1))
        self.send("h2 orient all 0 90 90")
        self.same(self.point(), (0, 0, -1))
        self.send("x rotate all axis 0 1 1 180")
        self.same(self.point(), (0, -1, 0))

    def test_one_velocity_is_not_a_chain_and_changes_hold_the_current_pose(self):
        self.send("s sketch", "v omega all 0 30 40")
        self.same(self.point(after=1.8), (0, .8, -.6))
        self.same(self.point((0, 3, 4), 3.45), (0, 3, 4))
        self.t += 1.8
        self.send("z omega all 0 90 0")
        self.same(self.point(), (0, .8, -.6))
        self.same(self.point(after=1), (-.6, .8, 0))
        self.t += 1
        self.send("h omega all 0 0 0")
        self.same(self.point(after=100), (-.6, .8, 0))
        self.assertEqual(self.q.part_status()["assembly"]["speed"], 0)
        self.send("j motor all x 30", "k orient all 45 0 0")
        self.same(self.point(after=10), (1, 0, 0))

    def test_pivot_preserved_across_changes_pause_and_reduced_motion(self):
        self.send("s sketch", "m motor all z 90")
        self.t += 1
        self.send("p pivot all 1 0 0", "q omega all 0 30 40 local", "r rotate all axis 3 -4 0 70")
        self.same(self.point(after=1), (0, 1, 0))
        self.send("h orient all 0 0 0", "a omega all 0 0 45")
        self.same(self.point(after=1), (0, 1, 0))
        reduced = Sample(self.q.model, self.t + 10, True)
        self.same(reduced.frame("all").point((2,0,0)), (1,1,0))
        self.t += 2
        self.send("hold pause")
        self.same(self.point((2,0,0), 50), (0, 2, 0))
        self.t += 5
        self.send("go play")
        self.same(self.point((2,0,0), 2), (-1, 1, 0))

    def test_nested_tip_parabola_circle_figure_eight_and_independent_rate(self):
        self.send("s sketch", "p ball tip 80 0 0 4", "q pivot tip origin",
                  "z motor tip z 36", "y omega all 0 36 0")
        for i in range(97):
            sample = Sample(self.q.model, self.t+i*10/96)
            pose = sample.frame("all") @ sample.frame("tip")
            x,y,z = pose.point((1,0,0))
            angle = math.tau*i/96
            self.same((x, y, z), (math.cos(angle)**2, math.sin(angle), -math.cos(angle)*math.sin(angle)))
            self.assertAlmostEqual(x, 1-y*y)
            self.assertAlmostEqual((x-.5)**2+z*z, .25)
            self.assertAlmostEqual(z*z, y*y*(1-y*y))
        self.send("rate omega all 0 60 0")
        self.assertEqual(self.q.part_status()["parts"]["tip"]["speed"], 36)
        self.assertEqual(self.q.part_status()["assembly"]["speed"], 60)

    def test_no_legacy_drive_change_or_extra_root_in_original_packets(self):
        self.send("s sketch", "b ball hub 0 0 0 10", "d drive all z", "r spin 30")
        self.t += 1
        old = self.q.model.model(self.t)
        self.assertNotIn("transforms", old)
        self.assertNotIn("trace", old)
        self.send("o omega all 10 20 30", "f unrig all")
        self.assertEqual(old, self.q.model.model(self.t))
        self.send("e drive all y")
        self.assertEqual(self.q.model.phase(self.t)[0], 0.)

    def test_freshness_canonical_retries_and_part_replacement(self):
        self.send("s sketch", "b ball tip 55 0 0 6", "v omega b.tip 0 15 30",
                  "t trace b.tip 10", "r rotate all axis 0 1 1 45")
        before = self.q.model
        for line in ("v omega b.tip -0 15.0 30 parent", "t trace b.tip 10.0",
                     "r rotate all axis 0.0 1 1 45 parent"):
            self.assertEqual(self.q.submit(line), "duplicate")
            self.assertIs(self.q.model, before)
        self.assertEqual(prepare_entry("omega b.tip 0 15 30", self.q.used, automatic=True).cmd.key, "v")
        for line in ("v omega b.tip 30 15 0", "h omega tip nan 0 0", "h omega all 720 1 0",
                     "h orient all 0 0", "h rotate tip axis 0 0 0 15", "h rotate all x 2 world",
                     "h trace tip 0", "h trace tip 20.1", "h project tip yx", "h project all all",
                     "h parent all tip", "h parent tip all", "h trace missing 10"):
            with self.assertRaises(ValueError, msg=line):
                self.q.submit(line)
            self.assertIs(self.q.model, before)
            self.assertNotIn("h", self.q.used)
        self.send("d drop tip", "c ball tip 0 1 0 7")
        self.assertIsNone(self.q.model.trace)
        self.assertEqual(self.q.submit("t trace b.tip 10"), "duplicate")
        with self.assertRaises(ValueError):
            self.q.submit("e trace b.tip 10")
        self.assertIsNone(self.q.model.trace)

    def test_snapshot_preserves_held_vector_parent_root_and_view_without_history(self):
        self.send("s sketch", "p ball tip 80 0 0 4", "q pivot tip origin",
                  "z omega tip 0 16 -19 local", "y omega all 0 36 0", "a rotate all axis 3 4 0 75",
                  "t trace tip 8", "p2 project tip xy")
        self.t += 2.55
        self.send("held motor tip stop")
        before = self.q.model.model(self.t)
        later = self.q.model.model(self.t+1)
        doc = snapshot(self.q, [], model=True)
        self.assertNotIn(b"probe", doc.encode())
        self.assertNotIn(b"history", doc.encode())
        self.reset()
        self.play(decode(doc.encode()))
        self.assertEqual(self.q.model.model(self.t), before)
        self.assertEqual(self.q.part_status()["trace"], dict(part="tip", seconds=8, plane="xy"))
        for name, pose in self.q.model.model(self.t+1)["transforms"].items():
            self.same(pose, later["transforms"][name])

    def test_scene_sheet_tag_and_replay_reference_legacy(self):
        source = ASSETS / "orbit-lab.jsonl"
        scene = load(source.with_suffix(".scene.json"))
        self.assertEqual(scene, from_sheet(io.BytesIO(source.read_bytes())))
        self.play(scene, name="run")
        self.assertEqual(self.q.submit("run recall "+scene.tag), "duplicate")
        self.assertEqual(self.q.model.trace.part, "tip")
        self.q.scenes.stop(self.q, "run")
        self.assertTrue(load(ASSETS / "three-hands.scene.json").steps)

    def test_runnable_guide_and_trace_identity(self):
        for i, line in enumerate(guide()["topics"]["Spin"]["examples"]):
            self.send(str(i)+" "+line)
        self.assertIsNone(self.q.model.trace)
        self.send("q project tip xy")
        trace = self.q.model.trace
        self.send("p project tip all")
        self.assertIs(self.q.model.trace, trace)
        self.send("t trace tip 10")
        self.assertIsNot(self.q.model.trace, trace)
        self.send("h part tip off", "j part tip on")
        self.assertIsNone(self.q.model.trace)
        self.send("m turbine", "n project blade yz", "o part runner off")
        self.assertIsNone(self.q.model.trace)

    def test_one_bound_buffer_no_live_history_after_replacement(self):
        self.send("a sketch", "b ball tip 45 0 0 4", "c trace tip 20")
        image = Image.new("RGBA",(16,16))
        t = Trail()
        m = self.q.model
        for i in range(4000):
            fr = ModelFrame(m,image,{},self.t+i/100,False,probe=(i/4000,1.,2.))
            self.assertTrue(t.observe(m,fr))
        self.assertLessEqual(len(t.points), 512)
        self.assertLessEqual(t.points[-1][0]-t.points[0][0], 20)
        count = len(t.points)
        self.assertTrue(t.observe(m,fr))
        self.assertEqual(count,len(t.points))
        self.assertFalse(t.observe(m,replace(fr,sampled=self.t)))
        self.assertFalse(t.observe(m,None))
        self.assertTrue(t.observe(m,replace(fr,sampled=fr.sampled+.01)))
        self.assertTrue(t.points[-1][2])
        self.send("d project tip yz")
        self.assertFalse(t.observe(self.q.model,fr))
        self.assertGreater(len(t.points),1)
        frame = replace(fr,settings=self.q.model,sampled=fr.sampled+.02)
        self.assertTrue(t.observe(self.q.model,frame))
        dest = Image.new("RGBA",(768,432))
        rects = t.paint(dest, dest.size, .6, "all", [])
        self.assertEqual(len(rects),3)
        self.assertTrue(all(dest.crop(rect).getbbox() for rect in rects))
        self.send("e project tip off")
        self.assertFalse(t.observe(self.q.model,None))
        self.assertFalse(t.points)
