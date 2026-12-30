"""Offline relationship, projection and loss checks for Live Ink."""

import io
import json
import math
from contextlib import closing
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from aurora_avatar_effects import location
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_render import ASSETS, InkPainter
from aurora_buddy_live_ink import LiveInk, POINT, TOOLS
from aurora_buddy_water import ModelFrame


class Links(TestCase):
    def setUp(self):
        self.now = 1.
        self.q = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.q.close)
        self.q.show(1280, 720)
        self.b = self.q.board
        self.advance(.01)

    def advance(self, delta):
        self.now += delta
        self.q.tick()

    def send(self, *lines):
        for line in lines:
            self.advance(.01)
            self.assertEqual(self.q.submit(line), "accepted", line)

    def state(self):
        return (self.q.tracking_status(), self.q.mark_status(), dict(self.q.used), self.b.suggestions,
                dict(self.q.links.slides), self.q.link.delivered, self.q.link._serial,
                self.b.motion.watch, self.b.motion.move, self.b.layers.status())

    def refuse(self, *lines):
        before = self.state()
        for line in lines:
            with self.subTest(line=line):
                with self.assertRaises(ValueError):
                    self.q.submit(line)
                self.assertEqual(self.state(), before)
                self.assertFalse(self.q.link.pending)

    def centers(self):
        return self.q.tracking_status()["centers"]

    def gaze(self, x, y, viewport=(1280, 720)):
        (a, b), pose = self.b.character_frame(viewport)
        bearing = round(math.degrees(math.atan2((b - y) * viewport[1], (x - a) * viewport[0]))) % 360
        self.assertEqual(pose.gaze, bearing)

    def test_glove_tracking_after_move_instead_of_stale_44_45(self):
        self.send("glove point 44 45 size=32 angle=auto gap=12")
        self.advance(.4)
        self.gaze(440, 450)
        self.send("fix move glove@1 75 20")
        self.advance(1.9)
        self.gaze(750, 200)
        self.gaze(750, 200, (900, 1200))
        self.assertEqual(self.q.tracking_status()["gaze"], "glove@2")
        self.send("l look 44 45", "m move glove@2 55 73")
        self.advance(.2)
        self.gaze(440, 450)
        self.assertIsNone(self.q.tracking_status()["gaze"])

    def test_anchor_on_last_segment_or_whole_path_and_stable_identity(self):
        self.send("p path 20 70 42 20 30 50", "l label 4 30 | Tip", "a attach l@1 p@1 tip")
        self.advance(.7)
        self.assertEqual(self.centers()["l"], [30., 50.])
        self.gaze(300, 500)
        self.send("w look_at p@1 top", "flight fly 83 76", "cheer face happy")
        self.advance(.4)
        self.gaze(310, 200)
        self.send("r resize p@1 150", "s pulse 92 85")
        self.advance(.4)
        self.gaze(310, 75)
        self.assertEqual(self.q.tracking_status()["gaze"], "p@2")
        self.assertEqual(self.centers()["l"], [29.5, 52.5])
        self.send("free release_gaze")
        self.assertFalse(self.b.motion.watch)
        self.assertIsNotNone(self.b.motion.move)

    def test_group_slide_fanout_chain_gap_and_independent_caption(self):
        self.send("base ring 30 30 50 50", "pointer point 20 35 size=36 angle=auto",
                  "title label 40 20 | Group", "line path 10 20 14 18 18 20",
                  "a attach pointer@1 base@1 right 3 0", "b attach title@1 base@1 keep",
                  "c attach line@1 pointer@2 bottom 1 4", "w look_at pointer@2",
                  "cap say | The title moves too.")
        bubble = self.q.buddy.bubble
        before = self.centers()
        self.assertEqual(before, {"base": [40., 40.], "title": [40., 20.],
                                  "pointer": [53., 40.], "line": [54., 44.]})
        deadlines = tuple(m.expires for m in self.b.suggestions)
        self.send("slide1 slide base@1 70 60 2")
        self.assertEqual(self.centers(), before)
        fixed = self.b.suggestions
        delivered = self.q.link.delivered
        count = len(self.q.used)
        self.advance(1.)
        self.gaze(680, 500)
        self.assertEqual(self.centers()["base"], [55., 50.])
        self.assertEqual(self.centers()["line"], [69., 54.])
        self.assertIs(self.q.buddy.bubble, bubble)
        self.assertEqual(self.q.submit("slide1 slide base@1 70.0 60.0 2.000"), "duplicate")
        self.assertEqual(self.centers()["title"], [55., 30.])
        self.advance(1.)
        self.assertEqual(self.centers()["line"], [84., 64.])
        self.assertFalse(self.q.tracking_status()["slides"])
        self.assertEqual(tuple(m.expires for m in self.b.suggestions), deadlines)
        self.assertEqual(fixed, self.b.suggestions)
        self.assertEqual((len(self.q.used), self.q.link.delivered), (count, delivered))
        self.assertEqual(self.q.tracking_status()["attachments"]["pointer"]["target"], "base@2")
        self.assertEqual(self.q.mark_status()[1]["ref"], "pointer@2")

    def test_region_and_active_live_offset_detach_without_jumping(self):
        self.send("r region 20 10 80 90", "p pulse 25 60", "a label 20 32 @mint | Label",
                  "b follow a@1 p@1 5 -10", "gl slide p@1 75 40 2")
        self.advance(1.)
        self.assertEqual(self.centers()["a"], [55., 40.])
        self.assertEqual(self.q.submit("freeze detach a@2"), "accepted")
        self.assertEqual(self.centers()["a"], [55., 40.])
        self.assertEqual(self.b.suggestions[1].points, (530, 420))
        self.advance(1.)
        self.assertEqual(self.centers(), {"a": [55., 40.], "p": [75., 40.]})
        self.assertEqual(self.b.layers.active, "main")
        self.assertEqual(self.q.mark_status()[1]["ref"], "a@3")

    def test_each_drawing_tool_can_follow_detach_and_recover_without_time_or_id_changes(self):
        painter = InkPainter((800, 450), ASSETS / "orrery.png")
        for kind in sorted(TOOLS - {"look", "fly", "orbit"}):
            with self.subTest(tool=kind), closing(LiveInk(clock=lambda: self.now)) as ink:
                ink.show(800, 450)
                self.now += .01
                ink.image_ready = True
                xy = "40 60" if kind in POINT else "35 55 45 65"
                if kind == "path":
                    xy = "35 55 39 65 43 55 45 65"
                if kind in ("orrery", "image", "arrow"):
                    xy = "35 55 45 65"
                tool = f"c {kind} {xy}" + (" | Panel" if kind == "label" else "")
                for line in ("h pulse 40 60", tool, "a attach c@1 h@1 keep", "w look_at c@2"):
                    self.assertEqual(ink.submit(line), "accepted")
                deadlines = [(m.key, m.expires) for m in ink.board.suggestions]
                slide = "s slide h@1 60 40 2"
                self.assertEqual(ink.submit(slide), "accepted")
                self.now += 1
                painter.paint(ink)
                self.assertEqual(ink.tracking_status()["centers"], {"h": [50., 50.], "c": [50., 50.]})
                self.assertEqual(ink.submit("a follow c@1 h@1 center keep"), "duplicate")
                self.assertEqual(ink.submit(slide), "duplicate")
                self.assertEqual(ink.submit("d detach c@2"), "accepted")
                self.now += 1.1
                self.assertEqual(ink.tracking_status()["centers"], {"h": [60., 40.], "c": [50., 50.]})
                self.assertEqual(ink.submit("r attach c@3 h@2 0 -5"), "accepted")
                self.assertEqual(ink.tracking_status()["centers"]["c"], [60., 35.])
                self.assertEqual([(m.key, m.expires) for m in ink.board.suggestions], deadlines)
                self.assertEqual(ink.submit("away remove h"), "accepted")
                self.assertEqual(ink.tracking_status()["lost"], ["c"])
                self.assertFalse(ink.board.marks() or ink.board.motion.watch)
                self.assertEqual(ink.submit("r attach c@3 h@2 0 -5"), "duplicate")
                self.assertEqual(ink.submit("recover detach c@5"), "accepted")
                self.assertEqual(ink.tracking_status()["centers"], {"c": [50., 50.]})

    def test_retarget_in_flight_and_reduced_motion_do_not_reset_lifetime(self):
        self.send("p point 10 30", "a slide p@1 70 30 2")
        expiry = self.b.suggestions[0].expires
        self.advance(1.)
        self.assertEqual(self.q.submit("b slide p@2 40 90 1"), "accepted")
        self.assertEqual(self.centers()["p"], [40., 30.])
        self.advance(.5)
        self.assertEqual(self.centers()["p"], [40., 60.])
        self.b.reduced = True
        self.assertEqual(self.centers()["p"], [40., 90.])
        self.b.reduced = False
        self.assertFalse(self.q.links.slides)
        self.now = expiry - .3
        self.refuse("timeout slide p@3 10 10 1")
        self.now = expiry
        self.assertFalse(self.centers())
        self.assertEqual(self.q.submit("a slide p@1 70 30 2"), "duplicate")

    def test_watch_and_orbit_use_current_moving_anchor_and_independent_stops(self):
        self.send("p pulse 28 42", "a orbit p@1", "s slide p@1 70 54 2")
        self.advance(.99)
        x, y = self.centers()["p"]
        self.gaze(x * 10, y * 10)
        self.assertEqual(self.q.tracking_status()["orbit"], "p@2")
        self.send("x stop_motion")
        self.assertIsNone(self.b.motion.move)
        self.assertTrue(self.b.motion.watch)
        self.send("o orbit p@2", "f release_gaze")
        self.assertTrue(self.b.motion.move)
        self.assertIsNone(self.b.motion.watch)
        self.send("d remove p")
        self.assertFalse(self.b.motion.move or self.q.links.tracks or self.q.links.slides)

    def test_effect_head_is_the_anchor_not_the_segment_center(self):
        self.send("trail comet 20 20 70 60", "f label 10 10 | Here",
                  "a attach f@1 trail@1", "w look_at f@2")
        for delta in [.2, .25, .7, .7]:
            self.advance(delta)
            mark = self.b.suggestions[0]
            point = tuple(round(n) for n in location(mark, self.now, False))
            label = next(m for m in self.b.marks() if m.cue_id == "ink_f_0")
            self.assertEqual(label.points, point)
            self.gaze(*point)

    def test_invalid_and_stale_commands_reject_before_any_reservation(self):
        self.send("p point 15 45", "a label 47 35 | A", "b pulse 12 15", "x attach a@1 p@1")
        self.refuse("x attach b@1 p@1", "y attach a@1 p@1", "y attach b@1 p@2", "y attach p@1 p@1",
                    "y attach p@1 a@2", "y attach b@1 missing@1", "y attach a p@1", "y slide b@1 1 1 .5",
                    "y attach b@1 p@1 center -89 0", "y attach b@1 p@1 left 2", "y attach a@2 p@1 x",
                    "y attach a@2 p@1 0 0 | extra", "y attach p@1 ink_p_0@1", "y slide a@2 50 40 1",
                    "y slide p@1 1 2 8.01", "y slide p@1 1 2 0.199", "y detach b@1", "y look_at p",
                    "y move a@2 45 10", "y attach a@2 z.hub", "y orbit p@3", "y stop_motion 10")
        self.send("y attach b@1 a@2")
        self.refuse("cycle attach p@1 b@2")
        self.assertEqual(self.q.submit("x follow a@1 p@1 center 0.0 -0"), "duplicate")
        self.send("s clear")
        self.assertEqual(self.q.submit("x attach a@1 p@1"), "duplicate")
        self.assertFalse(self.q.links.parents or self.q.links.tracks or self.q.links.slides)

    def test_manual_normalization_does_not_silently_rebind(self):
        self.send("p point 40 40", "a label 20 30 | Private")
        draft = prepare_entry("attach a@1 p@1 top 0 -5", self.q.used, automatic=True)
        self.send(draft.line)
        self.send("j move p@1 55 55")
        retry = prepare_entry("follow a@1 p@1 top 0.0 -5", self.q.used, automatic=True)
        self.assertEqual(retry.state(self.q.used), "duplicate")
        self.assertEqual(self.q.submit(retry.line), "duplicate")
        self.refuse("again attach a@2 p@1 top 0 -5")
        self.assertEqual(self.centers()["a"], [55., 50.])
        self.assertNotIn("Private", repr(self.q.tracking_status()))
        self.assertNotIn("Private", repr(self.q.link.snapshot()))

    def test_chain_loss_never_reacquires_through_restore_or_same_location(self):
        self.send("a ring 30 30", "b label 60 40 | Temp", "c arrow 60 20", "other pulse 10 25",
                  "j attach b@1 a@1", "k attach c@1 b@2", "g orbit c@2", "d remove a@1")
        self.assertEqual(self.q.tracking_status()["lost"], ["b", "c"])
        self.assertEqual(set(self.centers()), {"other"})
        self.assertFalse(self.b.motion.move or self.b.motion.watch)
        self.send("r restore a@2", "new ring 30 30")
        self.assertEqual(set(self.centers()), {"a", "other", "new"})
        self.assertEqual(self.q.submit("j attach b@1 a@1"), "duplicate")
        self.refuse("bad attach b@2 new@1", "bad edit b@3 | Late", "bad look_at c@3")
        self.send("rr detach b@3")
        self.assertEqual(self.centers()["b"], [60., 40.])
        self.send("fresh attach c@3 new@1")
        self.assertFalse(self.q.tracking_status()["lost"])
        self.assertEqual(self.centers()["c"], [30., 30.])

    def test_layer_locks_and_visibility_across_two_layers(self):
        self.send("p point 50 50", "n layer note", "label label 30 20 | Tag", "a attach label@1 p@1 keep",
                  "protect lock note")
        self.refuse("del detach label@2", "m slide p@1 70 60 2", "m move p@1 65 40", "k clear")
        self.send("s unlock note", "h hide note")
        self.refuse("m move p@1 65 40", "j look_at label@2", "j attach label@2 p@1")
        self.send("v show note")
        self.refuse("too_far move p@1 10 50", "too_far slide p@1 70 10 3")
        self.send("ok move p@1 65 40", "watch look_at label@2", "h2 hide main", "v2 show main")
        self.assertFalse(self.b.motion.watch)
        self.assertEqual(self.q.tracking_status()["lost"], ["label"])
        self.send("old remove label")
        self.assertFalse(self.b.layers.lost)

    def test_target_expiry_hides_followers_without_renewal_and_clear_drops_links(self):
        self.send("p point 50 20")
        self.advance(1.)
        self.send("n label 30 70 | Next", "a attach n@1 p@1", "g look_at n@2")
        until = self.b.suggestions[1].expires
        self.now = self.b.suggestions[0].expires
        self.q.tick()
        self.assertFalse(self.b.marks() or self.b.motion.watch)
        self.assertEqual(self.q.mark_status()[0]["state"], "lost")
        self.assertEqual(self.b.suggestions[0].expires, until)
        self.now = until
        self.assertFalse(self.q.mark_status() or self.b.labels or self.b.layers.lost)
        self.send("h pulse 20 30", "t label 35 40 | Hi", "new attach t@1 h@1", "g2 orbit h@1",
                  "v slide h@1 42 70 1.8", "end region 5 10 88 88")
        self.assertFalse(self.q.groups or self.q.links.slides or self.q.links.tracks or self.q.links.parents)
        self.q.hide()
        self.q.show(1280, 720)
        self.assertEqual(self.q.submit("new attach t@1 h@1"), "duplicate")
        self.assertFalse(self.q.tracking_status()["centers"])

    def test_partial_slide_of_grouped_path_disarms_and_replay_stays_reserved(self):
        self.send("p path 12 15 32 21 52 35", "b label 20 10 | B", "a attach b@1 p@1 tip")
        original = self.b._revise
        def interrupted(name, version, raw):
            return False if name.endswith("_1") else original(name, version, raw)
        with patch.object(self.b, "_revise", side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                self.q.submit("m slide p@1 35 45 2")
        self.assertFalse(self.b.listening or self.q.links.parents or self.q.links.slides)
        self.q.show(1280, 720)
        self.assertEqual(self.q.submit("m slide p@1 35 45 2"), "duplicate")
        self.assertFalse(self.q.groups or self.q.link.pending)

    def test_headless_midpoint_and_duplicate_are_visible_without_private_caption_text(self):
        rows = [(0, "a pulse 20 40"), (.1, "n label 36 30 | PRIVATE"), (.2, "q attach n@1 a@1 keep"),
                (.3, "look1 look_at n@2"), (1, "s slide a@1 60 60 2"), (2, "s slide a@1 60 60 2")]
        data = b"\n".join(json.dumps(dict(at=t, line=line)).encode() for t, line in rows)
        report = rehearse(io.BytesIO(data))
        self.assertEqual((report["accepted"], report["duplicates"]), (5, 1))
        self.assertEqual(report["tracking"]["centers"], {"a": [40., 50.], "n": [56., 40.]})
        self.assertEqual(report["tracking"]["attachments"]["n"]["target"], "a@2")
        self.assertEqual(report["tracking"]["gaze"], "n@2")
        self.assertNotIn("PRIVATE", repr(report))

    def frame(self, points, *, at=None, settings=None, reduced=False):
        return ModelFrame(settings or self.q.model, Image.new("RGBA", (128, 80)), points,
                          self.now if at is None else at, reduced)

    def test_model_follow_gaze_and_glide_use_current_projected_frame(self):
        self.send("motor turbine 50 50 60", "l label 20 30 | Blade", "a attach l@1 motor.blade",
                  "w look_at motor.blade")
        painter = InkPainter((1280, 720))
        self.assertFalse(self.b.marks())
        self.advance(.5)
        original = self.frame({"blade": (.68, .43)})
        painter.paint(self.q, model_frame=original)
        projected = original.anchor(painter.size, self.now, name="blade")
        wanted = tuple(round(v * 1000 / edge) for v, edge in zip(projected, painter.size))
        self.assertEqual(self.b.marks()[0].points, wanted)
        self.gaze(*wanted)
        self.assertIn("ink_l_0", painter._labels)
        self.send("g glide 30 30 40 2")
        painter.paint(self.q, model_frame=original)
        self.assertFalse(self.b.marks() or painter._labels)
        self.assertEqual(self.q.tracking_status()["gaze"], "motor.blade")
        for dt in (0, .4, .7, 1.2):
            self.advance(dt)
            frame = self.frame({"blade": (.45, .35)})
            painter.paint(self.q, model_frame=frame)
            pixel = frame.anchor(painter.size, self.now, name="blade")
            pos = tuple(round(v * 1000 / edge) for v, edge in zip(pixel, painter.size))
            self.assertEqual(self.b.marks()[0].points, pos)
            self.gaze(*pos)
        self.send("release detach l@2")
        self.assertEqual(self.b.suggestions[0].points, pos)
        self.assertEqual(self.b.marks()[0].points, pos)

    def test_stale_missing_outside_and_different_settings_cannot_display_a_follower(self):
        self.send("motor turbine", "p point 45 55", "a attach p@1 motor.blade", "w look_at p@2")
        painter = InkPainter((1280, 720))
        self.advance(.3)
        good = self.frame({"blade": (.2, .4)})
        for bad in (None, self.frame({}), self.frame({"blade": (-.1, .3)}),
                    self.frame({"blade": (.8, .2)}, at=self.now - .56),
                    self.frame({"blade": (.8, .2)}, at=self.now + .2),
                    self.frame({"blade": (.8, .2)}, reduced=True),
                    self.frame({"blade": (.8, .2)}, settings=replace(self.q.model, yaw=12))):
            painter.paint(self.q, model_frame=good)
            self.assertTrue(self.b.marks())
            painter.paint(self.q, model_frame=bad)
            self.assertFalse(self.b.marks())
            self.assertFalse(self.q.tracking_status()["attachments"]["p"]["shown"])
            self.assertEqual(self.b.expression_now().gaze, self.b.expression.gaze)
        self.refuse("d detach p@2", "k attach p@2 motor.blade keep")
        self.send("off part runner off", "on part runner on")
        painter.paint(self.q, model_frame=self.frame({"blade": (.8, .2)}))
        self.assertFalse(self.b.marks() or self.b.motion.watch)
        self.assertEqual(self.q.mark_status()[0]["state"], "lost")
        self.assertEqual(self.q.submit("a attach p@1 motor.blade"), "duplicate")
        self.send("new attach p@3 motor.blade")
        self.assertEqual(len(self.b.marks()), 1)

    def test_dropped_sketch_part_and_replaced_mesh_never_steal_a_link(self):
        self.q.mesh_parts = ("hub", "arms")
        self.send("scene sketch", "first ball hub 0 0 0 10", "n label 25 60 | Name",
                  "one attach n@1 first.hub", "watch orbit first.hub")
        painter = InkPainter((900, 600))
        painter.paint(self.q, model_frame=self.frame({"hub": (.5,.5)}))
        self.assertTrue(self.b.marks())
        self.send("rm drop hub", "again ball hub 0 0 0 10")
        self.assertEqual(self.q.tracking_status()["parts"], ["again.hub"])
        self.assertFalse(self.b.motion.watch or self.b.motion.move)
        self.refuse("bad look_at first.hub", "bad attach n@3 first.hub")
        self.send("mesh model", "next attach n@3 mesh.hub", "w2 look_at mesh.hub")
        painter.paint(self.q, model_frame=self.frame({"hub": (.5,.5)}))
        self.assertEqual(len(self.b.marks()), 1)
        self.send("z off", "new model")
        painter.paint(self.q, model_frame=self.frame({"hub": (.5, .5)}))
        self.assertEqual(self.q.tracking_status()["lost"], ["n"])
        self.assertFalse(self.b.marks() or self.q.links.tracks)
        # A newly shown model keeps its original one-off glance at its center.
        self.assertEqual(self.b.motion.watch.target.point, (500, 480))
        self.assertIsNone(self.q.tracking_status()["gaze"])
        self.refuse("late look_at mesh.hub", "late attach n@5 mesh.hub")
        self.send("reset detach n@5")
        self.assertEqual(self.centers()["n"], [25., 60.])

    def test_hidden_before_loss_does_not_silently_resume_when_restored(self):
        self.send("p ring 40 55", "s label 20 30 | Text", "a attach s@1 p@1", "e remove s@2",
                  "d remove p", "show restore s@4")
        self.assertEqual(self.q.mark_status()[0]["state"], "lost")
        self.assertFalse(self.b.marks())
        self.send("revert detach s@5")
        self.assertEqual(self.centers()["s"], [20., 30.])

    def test_orbit_options_keep_coordinate_mode_and_duplicate_protection(self):
        self.send("p point 48 40", "old orbit 48.5 40.0")
        self.assertEqual(self.b.motion.move.radius, 89)
        self.send("new orbit p@1 radius=152")
        track = self.b.motion.move
        self.assertEqual(track.radius, 152)
        self.assertEqual(self.q.submit("new orbit p@1 center radius=152"), "duplicate")
        self.assertIs(track, self.b.motion.move)
        self.refuse("x orbit p@1 radius=23", "x orbit p@1 radius=241",
                    "new orbit p@1 radius=169", "x orbit p@1 radius=60 radius=90")
        self.send("m turbine", "o orbit m.blade radius=126")
        self.assertEqual(self.b.motion.move.radius, 126)
        self.assertEqual(self.q.tracking_status()["orbit"], "m.blade")

    def test_attached_label_uses_clear_edge_through_a_rotation(self):
        painter = InkPainter((1280, 720))
        self.send("motor turbine 50 50 52", "n label 20 20 | Rotor",
                  "a attach n@1 motor.blade", "look1 look_at motor.blade")
        tops = set()
        for i in range(18):
            self.advance(.1)
            angle = math.tau * i / 18
            frame = self.frame({"blade": (.5 + .25*math.cos(angle), .5 + .35*math.sin(angle))})
            painter.paint(self.q, model_frame=frame, avoid=((0, 0, 1280, 95),))
            _, y, _, d = painter._labels["ink_n_0"][-1]
            self.assertGreater(y, 95)
            self.assertLess(d, self.q.model.viewport((1280, 720))[1])
            tops.add(y)
        self.assertEqual(len(tops), 1)

    def test_legacy_focus_free_gaze_and_reselection(self):
        self.send("rotor turbine", "v focus blade", "g release_gaze")
        self.assertFalse(self.b.motion.watch or self.q.links.focus_gaze)
        self.send("choose focus runner")
        self.assertTrue(self.q.links.focus_gaze)
