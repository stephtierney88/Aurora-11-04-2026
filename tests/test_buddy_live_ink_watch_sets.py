"""Named gaze sets across motion, 3D projection, the bar and scene playback."""

from unittest import TestCase
from tests import test_buddy_live_ink as gui, test_buddy_live_ink_links as links
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_live_ink import read_line
from aurora_buddy_scene_file import Step, create, decode


class Sets(TestCase):
    setUp = links.Links.setUp
    advance = links.Links.advance
    send = links.Links.send
    state = links.Links.state
    refuse = links.Links.refuse
    gaze = links.Links.gaze
    frame = links.Links.frame

    def test_change_from_a_moving_orbit_uses_the_projected_target_and_keeps_gaze(self):
        self.q.hide()
        size = (900, 1600)
        self.q.show(*size)
        self.advance(0.1)
        self.send("p ring 22 38", "o orbit p@1 radius=120", "s slide p@1 68 62 2")
        self.advance(0.91)
        before, old_pose = self.b.character_frame(size)
        old_watch = self.b.motion.watch
        self.assertGreater(abs(self.q.tracking_status()["centers"]["p"][0] - 68), 4)
        self.assertEqual(self.q.submit("f fly 83 65"), "accepted")
        origin, pose = self.b.character_frame(size)
        self.assertAlmostEqual(origin[0], before[0])
        self.assertAlmostEqual(origin[1], before[1])
        self.assertEqual(pose.gaze, old_pose.gaze)
        self.assertIs(old_watch, self.b.motion.watch)
        self.send("drop remove p")
        self.assertIsNone(self.b.motion.watch)
        self.assertIsNotNone(self.b.motion.move)

    def test_change_from_a_sliding_gaze_set_preserves_bearing_and_releases_old_ownership(self):
        self.q.hide()
        size = (900, 1600)
        self.q.show(*size)
        self.advance(0.1)
        self.send("a star 21 31", "b ring 63 21", "w look_set a@1 b@1", "s slide b@1 82 72 1")
        self.advance(0.75)
        before = self.b.character_frame(size)[1].gaze
        self.b.character_frame((1280, 720))
        self.assertEqual(self.q.submit("new look_at a@1"), "accepted")
        self.assertEqual(self.b.motion.watch.initial, before)
        self.assertEqual(self.b.character_frame(size)[1].gaze, before)
        self.assertNotIn("gaze_set", self.q.tracking_status())
        watch = self.b.motion.watch
        self.send("drop remove b")
        self.assertIs(watch, self.b.motion.watch)
        self.send("gone remove a")
        self.assertIsNone(self.b.motion.watch)

    def test_equal_weight_center_and_duplicate_permutation(self):
        self.send("a star 20 35", "b ring 60 35", "c point 80 50", "lock look_set a@1 b@1 c@1")
        self.advance(0.45)
        self.gaze(1600 / 3, 400)
        watch = self.b.motion.watch
        self.assertEqual(self.q.tracking_status()["gaze_set"], ["a@1", "b@1", "c@1"])
        self.assertEqual(self.q.submit("lock look_set c@1 a@1 b@1"), "duplicate")
        auto = prepare_entry("look_set b@1 c@1 a@1", self.q.used, automatic=True)
        self.assertEqual(auto.state(self.q.used), "duplicate")
        self.refuse("lock look_set a@1 b@1")
        self.assertIs(watch, self.b.motion.watch)

    def test_invalid_members_leave_the_prior_watch_and_id_intact(self):
        self.send("a star 22 28", "b ring 60 56", "one look_at a@1")
        self.refuse(
            "p look_set a@1",
            "p look_set a@1 a@1",
            "p look_set a@1 a@2",
            "p look_set a@1 72",
            "p look_set a@1 b@9",
            "p look_set a@1 fake.part",
            "p look_set a@1 b@1 tip",
            "p look_set a@1 b@1 c@1 d@1 e@1 f@1 g@1 h@1 i@1",
        )
        self.assertNotIn("p", self.q.used)
        self.assertEqual(self.q.tracking_status()["gaze"], "a@1")
        self.send("p look_set a@1 b@1")
        self.assertEqual(len(self.q.tracking_status()["gaze_set"]), 2)

    def test_explicit_set_survives_a_competing_comet_and_route(self):
        self.send(
            "a star 33 21",
            "b ring 53 39",
            "w look_set a@1 b@1",
            "comet1 comet 31 52 62 25",
            "r route 63 70 band1=ripple,x,7,167 spring=3,.4 ms=4000",
        )
        for _ in range(13):
            self.advance(0.2)
            self.gaze(430, 300)
        self.send("free release_gaze")
        self.assertIsNotNone(self.q.active_route)
        self.assertNotIn("gaze_set", self.q.tracking_status())

    def test_slide_revisions_and_hidden_member_never_fall_back_to_subset(self):
        self.send("a ring 20 34", "b star 60 46", "w look_set a@1 b@1", "s slide b@1 80 66 2")
        self.advance(1.0)
        self.gaze(450, 450)
        self.assertEqual(self.q.tracking_status()["gaze_set"], ["a@1", "b@2"])
        self.send("q remove b@2")
        self.assertIsNone(self.b.motion.watch)
        self.send("z restore b@3")
        self.assertNotIn("gaze_set", self.q.tracking_status())
        self.assertEqual(self.q.submit("w look_set b@1 a@1"), "duplicate")
        self.assertIsNone(self.b.motion.watch)

    def test_two_parts_and_mark_require_all_projected_points_in_same_frame(self):
        self.send(
            "m sketch",
            "hub ball hub 0 0 0 10",
            "tip ball tip 35 0 0 6",
            "label1 star 22 60",
            "eyes look_set hub.hub tip.tip label1@1",
        )
        self.advance(0.25)
        painter = InkPainter((1280, 720))
        points = {"hub": (0.48, 0.45), "tip": (0.77, 0.22)}
        sample = self.frame(points)
        painter.paint(self.q, model_frame=sample)
        self.assertTrue(self.q.tracking_status()["resolved"]["watch"])
        a, b = [sample.anchor(painter.size, self.now, name=key) for key in points]
        self.gaze(
            (220 + round(a[0] * 1000 / 1280) + round(b[0] * 1000 / 1280)) / 3,
            (600 + round(a[1] * 1000 / 720) + round(b[1] * 1000 / 720)) / 3,
        )
        old = self.b.motion.watch
        for bad in (None, self.frame({"hub": (0.48, 0.45)}), self.frame(points, at=self.now - 1)):
            painter.paint(self.q, model_frame=bad)
            self.assertFalse(self.q.tracking_status()["resolved"]["watch"])
            self.assertIs(self.b.motion.watch, old)
            self.assertEqual(self.b.expression_now().gaze, self.b.expression.gaze)
            painter.paint(self.q, model_frame=sample)
            self.assertTrue(self.q.tracking_status()["resolved"]["watch"])
        self.send("lost drop tip", "back ball tip 35 0 0 6")
        self.assertIsNone(self.b.motion.watch)
        self.assertIn("back.tip", self.q.tracking_status()["parts"])
        self.refuse("fail look_set hub.hub tip.tip")

    def test_scene_rewrites_only_member_fields_and_stop_releases(self):
        steps = [
            Step(0, "a star 18 44"),
            Step(10, "b ring 56 52"),
            Step(30, "eyes look_set a@1 b@1 | Keep a@1 and b@1 in this caption."),
        ]
        sc = decode(create("recording", steps, 1700).encode())
        self.q.scenes.stage(self.q, sc)
        self.send("play recall " + sc.tag)
        self.advance(0.04)
        self.q.scenes.advance(self.q)
        members = self.q.tracking_status()["gaze_set"]
        self.assertEqual(len(members), 2)
        self.assertFalse(set(members) & {"a@1", "b@1"})
        self.send("end stop_scene play")
        self.assertFalse(self.b.motion.watch)
        self.assertNotIn("gaze_set", self.q.tracking_status())
        self.assertEqual(self.q.submit("play recall " + sc.tag), "duplicate")
        with self.assertRaises(ValueError):
            create("recording", [steps[0], steps[2]], 1700)

    def test_watch_set_single_watch_transition_and_stop_independent(self):
        self.send("a star 21 70", "b ring 65 27", "w look_set b@1 a@1", "c stop_motion")
        self.assertIn("gaze_set", self.q.tracking_status())
        self.send("d look_at a@1")
        self.assertNotIn("gaze_set", self.q.tracking_status())
        self.assertEqual(self.q.tracking_status()["gaze"], "a@1")
        self.send("e clear")
        self.assertEqual(self.q.submit("w look_set a@1 b@1"), "duplicate")


class SetControls(TestCase):
    setUp = gui.Controls.setUp
    show = gui.Controls.show
    editor = gui.Controls.editor

    def test_build_and_clear_list_separately_from_the_active_lock(self):
        editor = self.editor("a star 36 24", "b ring 73 44")
        f = editor.follow
        for key in ("b@1", "a@1"):
            f.target.set(key)
            f.buttons["pick"].invoke()
        self.assertEqual(len(self.bar.ink.used), 2)
        self.assertEqual(set(f.members), {"a@1", "b@1"})
        f.buttons["look_set"].invoke()
        self.assertEqual(len(self.bar.ink.used), 3)
        watch = self.bar.ink.board.motion.watch
        f.buttons["look_set"].invoke()
        self.assertIs(self.bar.ink.board.motion.watch, watch)
        self.assertEqual(len(self.bar.ink.used), 3)
        f.buttons["reset_set"].invoke()
        self.assertFalse(f.members)
        self.assertIs(self.bar.ink.board.motion.watch, watch)
        f.buttons["look_at"].invoke()
        self.assertEqual(self.bar.ink.tracking_status()["gaze"], "a@1")
        self.assertNotIn("gaze_set", self.bar.ink.tracking_status())
        f.buttons["release_gaze"].invoke()
        self.assertFalse(self.bar.ink.board.motion.watch)

    def test_stale_list_clears_on_revision_and_close(self):
        panel = self.editor("a star 36 24", "b ring 73 44")
        f = panel.follow
        for key in ("a@1", "b@1"):
            f.target.set(key)
            f.buttons["pick"].invoke()
        self.bar.issue("move1 move b@1 73 64")
        panel.sync(True)
        self.assertEqual(f.members, ())
        f.buttons["look_set"].invoke()
        self.assertEqual(len(self.bar.ink.used), 3)
        f.target.set("b@2")
        f.buttons["pick"].invoke()
        self.assertTrue(f.members)
        panel.close()
        self.assertFalse(f.members)
