"""Compound Live Ink cues. Simulated clocks and local pixels only."""

from contextlib import closing
from dataclasses import replace
import io
import json
import math
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from aurora_buddy import Companion
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import guide
from aurora_buddy_ink_render import InkPainter, glove_layout
from aurora_buddy_live_ink import LiveInk, POINT, TOOLS, read_line
from aurora_buddy_water import ASSETS, ModelFrame


def sheet(*rows):
    return io.BytesIO(b"".join(
        (json.dumps(dict(at=at, line=line) if line else dict(at=at)) + "\n").encode()
        for at, line in rows
    ))


class Session(TestCase):
    size = 960, 540

    def setUp(self):
        self.now = 1.
        self.q = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.q.close)
        self.q.show(*self.size)
        self.now += .1
        self.board = self.q.board
        self.link = self.q.link

    def send(self, *lines):
        for line in lines:
            self.now += .01
            self.assertEqual(self.q.submit(line), "accepted", line)

    def step(self, seconds):
        self.now += seconds
        self.q.tick()

    def state(self):
        return self.q.cue_status()["compound"]

    def snapshot(self):
        return (
            tuple(self.q.used.items()), self.link._serial, self.link.delivered, self.link.dropped,
            {k: dict(v) for k, v in self.link._reserved.items()}, tuple(self.link.pending),
            self.board.suggestions, tuple(self.q.groups.items()), tuple(self.board.layers.suppressed),
            self.board.motion.move, self.board.motion.watch, self.q.buddy.bubble, self.q.buddy.accepted,
            self.q.playback.current, self.q.cue_status(),
        )

    def refuse(self, *lines):
        old = self.snapshot()
        for line in lines:
            with self.subTest(line=line):
                with self.assertRaises(ValueError):
                    self.q.submit(line)
                self.assertEqual(old, self.snapshot())


class Admission(Session):
    def test_one_receipt_and_one_reservation_group_across_normalized_retries(self):
        body = "cue fly 23 60 face focused ms=1200 -> point 72 36 angle=auto size=29 @gold | Axle"
        with patch.object(self.link, "submit", wraps=self.link.submit) as reserve:
            self.send("tour " + body)
            reserve.assert_called_once()
        self.assertEqual(list(self.q.used), ["tour"])
        self.assertEqual((self.link.delivered, self.link._serial), (4, 5))
        self.assertEqual(len(self.link.pending), 1)
        self.assertFalse(self.q.buddy.bubble)
        retry = "CUE ms=1200 face focused fly 23.0 60.0 -> point 72 36 size=29 angle=auto @Gold | Axle"
        saved = self.snapshot()
        self.assertEqual(self.q.submit("tour " + retry), "duplicate")
        auto = prepare_entry(retry, self.q.used, automatic=True)
        self.assertTrue(auto.automatic)
        self.assertEqual((auto.cmd.key, auto.state(self.q.used)), ("tour", "duplicate"))
        self.assertEqual(self.q.submit(auto.line), "duplicate")
        self.assertEqual(saved, self.snapshot())
        self.refuse("tour " + body.replace("1200", "1201"), "tour " + body.replace("Axle", "Wheel"),
                    "tour " + body.replace("23 60", "25 60"), "tour say | Axle")
        self.assertEqual(auto.numbered("intentional"), "intentional " + retry)

    def test_rejected_subfields_and_nested_or_malformed_commands_have_no_side_effects(self):
        self.send("live cue -> halo 30 32 | Do not interrupt")
        self.refuse(
            "a cue", "a cue fly 21 30", "a cue ->", "a cue -> clear", "a cue -> fly 44 55",
            "a cue -> cue -> pulse 75 50", "a cue -> pulse 50 30 -> star 11 22",
            "a cue -> turbine", "a cue -> stop_motion", "a cue -> import os",
            "a cue -> say | A", "a cue -> point 10 25\nb clear", "a cue -> point 20 40 | \u202e",
            "a cue -> label 30 10", "a cue -> label 50 40 | Label |",
            "a cue -> label 30 10 | " + "x" * 65, "a cue -> arrow 10 10 | " + "x" * 201,
            "a cue look 10 10 look_at live@1 -> ring 50 50", "a cue face bogus -> pulse 10 30",
            "a cue ms=349 -> frame 11 12", "a cue ms=3501 -> heart 75 70",
            "a cue flight=orbit ms=899 -> halo 30 40", "a cue radius=88 -> halo 10 10",
            "a cue flight=orbit radius=241 -> point 10 10", "a cue flight=orbit -> path 1 1 4 4",
            "a cue fly 40 40 flight=orbit -> pulse 20 30", "a cue fly nan 23 -> pulse 20 30",
            "a cue ms=450 ms=500 -> arrow 20 24", "a cue look 45 101 -> halo 50 60",
            "a cue say=now -> pulse 20 30", "a cue say=later -> star 60 50 | Test",
            "a cue -> path 10 10 10 10", "a cue -> image 67 34", "a cue -> point 100 55 size=999",
            "a cue on live@2 -> halo", "a cue on live@1 -> point 33 66",
            "a cue on live@1 -> path", "a cue look_at bad@1 -> star 50 50",
            "a cancel other", "a cancel live | Unexpected", "a cancel", "a cancel x y",
        )
        self.assertTrue(self.board.listening)
        self.assertEqual(self.q.playback.current.key, "live")

    def test_whole_group_is_validated_before_delivery_even_under_budget_pressure(self):
        self.send("a point 20 30 | First")
        with patch("aurora_buddy_link.parse_offer", side_effect=ValueError("rejected component")):
            self.refuse("b cue -> halo 60 60 | Second")
        self.link._reserved["speech"].update({str(i): () for i in range(2047)})
        self.refuse("b cue -> halo 60 60 | Second")
        self.assertTrue(self.board.listening)
        self.assertEqual(self.q.buddy.key, "cap_a")

    def test_eight_slots_undo_branch_and_complete_seven_edge_replacement(self):
        coords = " ".join(f"{i} 30" for i in range(10, 90, 10))
        self.send("a cue -> path " + coords, "b label 90 50 | Side")
        self.refuse("c cue -> pulse 20 20 | No room")
        self.send("d remove a@1")
        self.refuse("e cue -> path " + coords + " | All or nothing")
        self.assertIn("a", self.board.layers.suppressed)
        self.send("f remove b")
        self.send("g cue -> path " + coords + " | Entire branch")
        self.assertEqual(len(self.q.groups["g"]), 7)
        self.assertEqual(set(self.q.groups), {"g"})
        self.assertEqual(self.board.motion.watch.target.name, "ink_g_6")
        self.assertEqual(self.board.motion.watch.target.anchor, "tip")

    def test_active_layer_region_and_operator_controls_are_checked_before_reservation(self):
        self.send("r region 20 10 80 90", "x layer notes", "h hide notes")
        self.refuse("a cue -> pulse 50 50")
        self.send("v show notes", "k lock notes")
        self.refuse("a cue -> pulse 50 50")
        self.send("u unlock notes")
        self.board.show_character(False)
        self.refuse("a cue -> pulse 50 50")
        self.board.show_character(True)
        self.send("a cue fly 25 50 look 50 25 -> pulse 50 50")
        self.assertEqual(self.board.motion.move.target.point, (350, 500))
        self.assertEqual(self.board.motion.watch.target.point, (500, 300))
        self.assertEqual(self.board.suggestions[0].points, (500, 500))
        self.assertEqual(self.board.layers.owners, {"a": "notes"})
        self.board.motion.move = replace(self.board.motion.move, local=True)
        self.q.tick()
        self.assertEqual(self.state()["phase"], "interrupted")
        self.assertTrue(self.board.motion.move.local)
        self.refuse("b cue -> ring 22 33")

    def test_all_single_drawing_tools_still_edit_by_parent_id(self):
        self.q.image_ready = True
        for i, tool in enumerate(sorted(TOOLS - {"fly", "look", "orbit"})):
            with self.subTest(tool=tool):
                args = "40 40" if tool in POINT else "15 15 43 50"
                text = " | Current | Check the tip." if tool == "label" else " | Check the tip."
                self.send(f"a{i} cue -> {tool} {args}{text}")
                mark = self.q.mark_status()[0]
                self.assertEqual((mark["ref"], mark["tool"]), (f"a{i}@1", tool))
                self.send(f"ed{i} move a{i}@1 55 55")
                self.assertEqual(self.q.mark_status()[0]["ref"], f"a{i}@2")
                self.send(f"c{i} clear")
                self.assertFalse(self.link.pending)
                self.assertFalse(self.q.groups)

class Presentation(Session):
    def test_arrival_uses_existing_motion_and_starts_exactly_one_caption(self):
        cue = "a cue flight=glide fly 25 65 face happy ms=1200 -> halo 65 33 | A short explanation."
        self.send(cue)
        first = self.q.playback.current
        self.assertEqual(self.state()["phase"], "flying")
        self.assertEqual(self.state()["wait_ms"], 1200)
        self.assertEqual(self.board.motion.move.kind, "glide")
        self.assertEqual(self.board.motion.watch.target.name, "ink_a_0")
        self.assertIn("ink_a_0", self.board.halos)
        self.step(.6)
        (x, y), pose = self.board.character_frame(self.size)
        self.assertTrue(128 < x < 250 and 565 < y < 650)
        self.assertEqual(pose.face, "happy")
        angle = math.degrees(math.atan2((y-330)*540, (650-x)*960)) % 360
        self.assertAlmostEqual(pose.gaze, angle, delta=1.)
        self.now = first.due - .0001
        self.q.tick()
        self.assertFalse(self.q.buddy.bubble)
        self.now = first.due
        self.q.tick()
        self.assertEqual(self.state()["phase"], "explaining")
        self.assertEqual(self.q.buddy.bubble.text, "A")
        self.assertEqual(self.q.buddy.bubble.original, "A short explanation.")
        self.assertEqual(self.board.character_frame(self.size)[0], (250., 650.))
        bubble = self.q.buddy.bubble
        for _ in range(5):
            self.assertEqual(self.q.submit(cue), "duplicate")
            self.q.tick()
        self.assertIs(bubble, self.q.buddy.bubble)
        self.assertEqual(self.q.buddy.accepted, 1)
        self.assertEqual(self.link.delivered, 5)
        self.assertFalse(self.link.pending)
        self.step(.8)
        self.assertEqual(bubble.text, "A short explanation.")
        self.step(25)
        self.assertEqual(self.state()["phase"], "ended")
        self.assertFalse(self.q.groups)
        self.assertEqual(self.q.submit(cue), "duplicate")

    def test_immediate_narration_and_reduced_motion_have_no_hidden_replay(self):
        self.send("a cue flight=orbit radius=113 say=now -> ring 45 45 | Now.")
        self.assertFalse(self.link.pending)
        self.assertEqual(self.board.motion.move.radius, 113)
        self.assertEqual(self.q.buddy.key, "cap_a")
        self.assertEqual(self.state()["caption"], "showing")
        self.board.reduced = self.q.buddy.reduced = True
        self.send("b cue fly 40 70 -> halo 30 30 | Steady.")
        self.assertEqual(self.q.buddy.key, "cap_b")
        self.assertEqual(self.board.character_frame(self.size)[0], self.board.avatar_at)
        self.assertEqual(self.state()["phase"], "explaining")
        self.assertFalse(self.link.pending)
        self.step(2)
        self.assertEqual(self.q.buddy.accepted, 2)

    def test_cancel_at_exact_due_and_after_start_leaves_ink_and_other_layers(self):
        self.send("z label 66 44 | Keep", "n layer points", "a cue -> arrow 55 50 | Wait.")
        until = self.board.suggestions[-1].expires
        self.now = self.q.playback.current.due
        self.assertEqual(self.q.submit("x cancel a"), "accepted")
        self.assertEqual(self.state()["phase"], "cancelled")
        self.assertFalse(self.board.motion.watch or self.board.motion.move or self.board._suggested_face)
        self.assertFalse(self.link.pending or self.q.buddy.bubble)
        self.assertEqual(self.board.suggestions[-1].expires, until)
        self.assertEqual(set(self.q.groups), {"a", "z"})
        self.assertIn("cap_a", self.link._reserved["speech"])
        self.assertEqual(self.q.submit("x cancel a"), "duplicate")
        self.assertEqual(self.q.submit("a cue -> arrow 55 50 | Wait."), "duplicate")
        self.assertEqual(self.q.buddy.accepted, 0)
        self.send("b cue say=now -> star 42 31 | New.")
        self.assertEqual(self.q.submit("x cancel a"), "duplicate")
        self.refuse("y cancel a")
        self.assertEqual(self.q.buddy.key, "cap_b")
        self.send("y cancel b", "del remove b@1")
        self.assertFalse(self.q.buddy.bubble)
        self.assertEqual(self.board.layers.suppressed, ["b"])
        self.assertEqual(set(self.q.groups), {"a", "z", "b"})

    def test_only_owned_presentation_channels_are_released(self):
        self.send("s say | Keep this.", "a cue -> ring 44 40")
        self.q.cancel_cue("a")
        self.assertEqual(self.q.buddy.key, "cap_s")
        self.send("b cue -> ring 51 34 | Wait", "n fly 85 38")
        self.assertEqual(self.state()["phase"], "interrupted")
        self.assertEqual(self.board.motion.move.target.point, (850, 380))
        self.assertFalse(self.link.pending)
        self.send("c cue -> star 61 37 | Later", "reply say | Correction")
        self.step(2.)
        self.assertEqual(self.q.buddy.key, "cap_reply")
        self.assertEqual(self.q.buddy.bubble.text, "Correction")

    def test_an_independent_reader_cannot_inherit_a_deferred_caption(self):
        self.send("a cue -> halo 65 48 | Do not queue this behind another bubble.")
        self.step(.2)
        self.link.submit(dict(id="external", text="Other reader."))
        self.assertEqual(self.link.advance()[0]["decision"], "started")
        self.step(1.5)
        self.assertEqual(self.state()["phase"], "interrupted")
        self.assertEqual(self.q.buddy.key, "external")
        self.assertFalse(self.q.buddy.waiting or self.link.pending)
        self.step(3.)
        self.assertEqual(self.q.buddy.accepted, 1)
        self.assertIn("cap_a", self.link._reserved["speech"])

    def test_local_placement_viewport_and_close_cancel_only_their_own_tracks(self):
        self.send("p star 48 58", "a cue look_at p@1 -> point 66 50 | Delayed.")
        self.step(.2)
        self.board.place(333, 443)
        self.q.tick()
        self.assertFalse(self.q.links.tracks or self.link.pending)
        self.assertEqual(self.board.avatar_at, (333, 443))
        self.send("b cue look_at p@1 -> arrow 58 60 | Wait.")
        self.link.viewport = (1280, 720)
        self.step(.2)
        self.assertFalse(self.link.pending or self.q.playback.current or self.q.links.tracks)
        self.send("c cue look_at p@1 -> ring 60 45 | Exit.")
        with patch.object(self.q.links, "prune", side_effect=AssertionError("Hide re-read a target")):
            self.q.hide()
        self.assertFalse(self.q.links.tracks or self.link.pending or self.q.buddy.accepted)

    def test_operator_stop_still_works_at_the_id_limit_and_retries_stay_consumed(self):
        for i in range(319):
            self.send(f"k{i} face happy")
        last = "done cue -> pulse 53 35 | Stop before this."
        self.send(last)
        self.refuse("full cancel done")
        self.q.cancel_cue("done")
        self.step(2)
        self.assertFalse(self.q.buddy.accepted or self.link.pending)
        self.assertEqual(self.q.submit(last), "duplicate")
        self.assertIn("done", self.q.groups)

    def test_intervening_nonconflicting_edits_keep_due_and_terminal_delivery_order(self):
        self.send("a cue -> label 40 60 | Rotor | Watch.", "b edit a@1 @gold | Blade")
        due = self.q.playback.current.due
        self.send("c label 45 55 | Another", "d move a@2 55 60", "e slide a@3 66 60 2")
        self.assertEqual(self.q.playback.current.due, due)
        self.assertEqual(self.q.tracking_status()["gaze"], "a@4")
        self.now = due
        self.assertEqual(self.q.submit("f edit a@4 | Wheel"), "accepted")
        self.assertEqual(self.q.buddy.key, "cap_a")
        self.assertEqual(self.q.buddy.accepted, 1)
        self.assertEqual(self.board.labels["ink_a_0"], "Wheel")
        self.assertEqual(self.q.tracking_status()["gaze"], "a@5")

    def test_hide_clear_lock_and_rearm_never_resurrect_explanation(self):
        first = "a cue -> ring 55 55 | Before hiding"
        self.send(first, "locked lock main")
        self.refuse("bad clear")
        self.q.cancel_cue("a")
        self.assertTrue(self.board.layers.visible("a"))
        self.send("free unlock main", "b cue -> heart 42 45 | Before Clear", "c clear")
        self.assertFalse(self.link.pending or self.q.groups)
        self.send("d cue -> arrow 55 55 | Before Hide")
        generation = self.link.generation
        self.q.hide()
        self.assertFalse(self.q.playback.current or self.link.pending)
        self.q.show(*self.size)
        self.step(5)
        self.assertGreater(self.link.generation, generation)
        self.assertEqual(self.q.submit(first), "duplicate")
        self.assertEqual(self.q.submit("d cue -> arrow 55 55 | Before Hide"), "duplicate")
        self.assertFalse(self.q.buddy.accepted or self.q.groups)

    def test_late_dropped_cutoff_and_deadline_never_speak(self):
        self.send("a cue -> ring 56 40 | Too late.")
        self.now = self.q.playback.current.due + 1.01
        self.q.tick()
        self.assertEqual(self.state()["phase"], "late")
        self.assertFalse(self.board.motion.move or self.link.pending)
        self.send("b cue -> pulse 55 65 | Blocked by the user.")
        self.step(.3)
        self.q.buddy.dismiss()
        self.step(1.5)
        self.assertEqual(self.state()["phase"], "interrupted")
        self.send("c cue -> star 55 45 | Blocked by Stop.")
        self.q.caption_allowed = lambda: False
        self.step(1.75)
        self.assertFalse(self.link.pending or self.q.buddy.accepted)
        self.assertEqual(self.link.dropped, 3)

    def test_delivery_fault_after_reservation_disarms_and_consumes_id(self):
        line = "a cue -> arrow 34 38 | Wait."
        with patch.object(self.link, "advance", return_value=[]):
            with self.assertRaises(RuntimeError):
                self.q.submit(line)
        self.assertFalse(self.board.listening or self.link.pending or self.q.groups)
        self.q.show(*self.size)
        self.step(.2)
        self.assertEqual(self.q.submit(line), "duplicate")
        self.send("b cue -> pulse 46 42 | Never play twice.")
        self.now = self.q.playback.current.due
        with patch.object(self.link, "advance", return_value=[]):
            with self.assertRaises(RuntimeError):
                self.q.tick()
        self.assertFalse(self.board.listening or self.link.pending)
        self.assertIn("b", self.q.used)


class Follow(Session):
    def test_equally_clear_auto_glove_sides_stay_stable_in_motion(self):
        self.send("hand cue -> point 50 68 size=28 angle=auto gap=12 @pink")
        mark = self.board.suggestions[0]
        options = self.board.gloves[mark.cue_id]
        avoid = ((0, 0, 1280, 105), (0, 600, 1280, 720), (371, 105, 1165, 601))
        def sample(x, style=options):
            adjusted, _ = glove_layout(replace(mark, points=(x, 678)), style, (1280, 720), 1., avoid)
            return adjusted.effect.angle
        self.assertEqual({sample(x) for x in range(492, 521)}, {0})
        self.assertEqual(sample(504, replace(options, angle=180)), 180)
        self.assertNotEqual(sample(0), 0)

    def test_orbit_and_gaze_follow_a_mark_during_edits_and_stop_on_loss(self):
        self.send("z label 40 42 | Target", "a cue on z@1 flight=orbit ms=1400 -> ring | Linked.",
                  "move slide z@1 66 46 1.1")
        self.step(.7)
        status = self.q.tracking_status()
        self.assertEqual(status["centers"]["z"], status["centers"]["a"])
        self.assertEqual(status["attachments"]["a"]["target"], "z@2")
        self.assertEqual(status["gaze"], "a@1")
        (x, y), pose = self.board.character_frame(self.size)
        u, v = (c*10 for c in status["centers"]["z"])
        target = math.degrees(math.atan2((y-v)*self.size[1], (u-x)*self.size[0]))
        self.assertLess(abs((pose.gaze-target+180)%360-180), 1.)
        self.send("rm remove z@2")
        self.assertFalse(self.link.pending or self.board.motion.move or self.board.motion.watch)
        self.assertIn("a", self.board.layers.lost)
        self.send("new restore z@3")
        self.step(2)
        self.assertFalse(self.q.buddy.accepted or self.q.playback.current)
        self.assertFalse(self.board.layers.visible("a"))

    def test_follow_fractional_moving_head_and_gaze_an_independent_target(self):
        self.send("p arc 20 22 57 56", "r label 24 43 | Starting point")
        self.step(.34)
        self.send("a cue on p@1 look_at r@1 fly 73 55 -> point size=22 angle=auto | Path.")
        tracking = self.q.tracking_status()
        self.assertEqual(tracking["gaze"], "r@1")
        self.assertEqual(tracking["attachments"]["a"]["target"], "p@1")
        self.step(.4)
        self.assertNotEqual(self.q.tracking_status()["centers"]["a"], tracking["centers"]["a"])
        self.send("drop remove r")
        self.assertFalse(self.link.pending or self.q.playback.current)
        self.assertTrue(self.board.layers.visible("a"))

    def test_no_retarget_through_layer_lock_detach_or_undo(self):
        self.send("a label 42 42 | Core", "lock lock main", "l layer signs")
        self.refuse("bad cue on a@2 -> arrow | Stale")
        self.send("b cue on a@1 -> arrow | Current")
        self.assertTrue(self.link.pending)
        self.send("d detach b@1")
        self.assertFalse(self.q.playback.current or self.link.pending)
        self.send("c cue on a@1 -> pulse | Once", "h hide main")
        self.assertFalse(self.link.pending)
        self.send("v show main", "x cue -> point 20 74 | See", "u undo", "r redo")
        self.step(2)
        self.assertTrue(self.board.layers.visible("x"))
        self.assertFalse(self.q.buddy.accepted)
        self.assertEqual(self.q.submit("x cue -> point 20 74 | See"), "duplicate")

    def test_3d_requires_real_projection_and_checks_the_current_sample_before_speaking(self):
        painter = InkPainter(self.size)
        self.send("motor turbine 52 50 62")
        line = "a cue on motor.blade ms=1000 -> pulse @sky | Blade."
        self.refuse(line, "q cue look_at motor.blade -> arrow 20 30")
        frame = ModelFrame(self.q.model, Image.new("RGBA", (80, 50)), {"blade": (.55, .5)}, self.now, False)
        painter.paint(self.q, model_frame=frame)
        self.send(line)
        before = self.q.tracking_status()["centers"]["a"]
        self.now = self.q.playback.current.due
        second = replace(frame, sampled=self.now, points={"blade": (.74, .65)})
        painter.paint(self.q, model_frame=second)
        self.assertEqual(self.q.buddy.accepted, 1)
        self.assertNotEqual(self.q.tracking_status()["centers"]["a"], before)
        self.send("b cue on motor.blade ms=350 -> arrow | Missing")
        self.now = self.q.playback.current.due
        painter.paint(self.q, model_frame=None)
        self.assertEqual(self.state()["phase"], "target_lost")
        self.assertFalse(self.link.pending or self.q.buddy.bubble)
        painter.paint(self.q, model_frame=replace(second, sampled=self.now))
        self.assertEqual(self.q.buddy.accepted, 1)
        self.assertEqual(self.q.submit("b cue on motor.blade ms=350 -> arrow | Missing"), "duplicate")

    def test_lost_or_changed_part_cannot_redirect_a_caption(self):
        painter = InkPainter(self.size)
        self.send("a sketch", "s ball hub 0 0 0 10")
        visual = ModelFrame(self.q.model, Image.new("RGBA", (96, 60)), {"hub": (.5, .5)}, self.now, False)
        painter.paint(self.q, model_frame=visual)
        self.send("b cue on s.hub -> halo | First hub", "x drop hub", "n ball hub 0 0 0 8")
        self.assertFalse(self.link.pending)
        painter.paint(self.q, model_frame=replace(visual, settings=self.q.model, sampled=self.now))
        self.step(2.)
        self.assertFalse(self.q.buddy.accepted)
        self.assertEqual(self.q.tracking_status()["parts"], ["n.hub"])
        self.refuse("f cue on s.hub -> pulse")

    def test_region_edges_cannot_move_an_anchored_shape_onto_a_different_point(self):
        self.send("a region 25 25 75 75", "p label 0 0 | Corner")
        self.refuse("a1 cue on p@1 -> halo")
        self.send("a1 cue on p@1 -> point angle=auto")
        self.assertEqual(self.q.tracking_status()["centers"]["a1"], [0., 0.])

    def test_equal_time_cancel_and_all_rehearsal_output_are_text_free(self):
        line = "a cue ms=1200 -> label 42 54 | PrivateTitle | PrivateSpeech"
        with patch("socket.socket.connect", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError), \
                patch("tkinter.Tk", side_effect=AssertionError):
            plain = rehearse(sheet((0, "r ring 44 51")))
            start = rehearse(sheet((0, line), (.5, line)))
            cancelled = rehearse(sheet((0, line), (1.2, "x cancel a")))
            done = rehearse(sheet((0, line), (2.8, None)))
        self.assertNotIn("compound", plain)
        self.assertEqual(start["compound"]["wait_ms"], 700)
        self.assertEqual((start["accepted"], start["duplicates"]), (1, 1))
        self.assertEqual(cancelled["compound"]["phase"], "cancelled")
        self.assertEqual(done["compound"]["caption"], "showing")
        self.assertNotIn("Private", json.dumps([start, cancelled, done]))
        self.assertNotIn("Private", json.dumps(guide()))

    def test_decimal_deadline_ties_favor_cancellation_across_rounding_directions(self):
        cue = "a cue ms=1200 -> ring 65 50 | Exact"
        for start, end in ((.03, 1.23), (.2, 1.4)):
            with self.subTest(start=start):
                with patch("aurora_buddy.Companion.receive", side_effect=AssertionError("early caption")):
                    reply = rehearse(sheet((start, cue), (end, "x cancel a")))
                self.assertEqual(reply["compound"]["phase"], "cancelled")
                played = rehearse(sheet((start, cue), (end, None)))
                self.assertEqual(played["compound"]["caption"], "showing")

    def test_new_field_examples_parse_and_sparse_3d_rehearsal_uses_one_offline_context(self):
        for example in guide()["topics"]["Cues"]["examples"]:
            draft = prepare_entry(example, {}, automatic=True)
            self.assertTrue(draft.automatic)
            self.assertEqual(draft.cmd, read_line("1 " + example))
        lines = ((0, "t turbine 50 50 62"), (.3, "a cue on t.blade -> ring | Turning."), (3., None))
        with self.assertRaises(ValueError):
            rehearse(sheet(*lines))
        with tempfile.TemporaryDirectory() as tmp, patch("aurora_buddy_ink_bar.RiverRenderer") as engine:
            def sample(model, stamp, size, *, limit):
                return ModelFrame(model, Image.new("RGBA", (80, 50)), {"blade": (.6, .5)}, stamp, False)
            engine.return_value.__enter__.return_value.render.side_effect = sample
            output = Path(tmp) / "final.png"
            report = rehearse(sheet(*lines), frame=output)
            engine.assert_called_once()
            self.assertTrue(report["frame_saved"])
            self.assertEqual(report["compound"]["caption"], "showing")
            self.assertTrue(report["tracking"]["attachments"]["a"]["shown"])
            self.assertTrue(output.exists())
            with self.assertRaises(ValueError):
                rehearse(sheet(*lines), frame=output)

    def test_bundled_sheet_retries_once_and_never_starts_the_interrupted_caption(self):
        def sample(model, stamp, size, *, limit):
            dots = {"sun": (.50, .50), "planet": (.7, .45), "moon": (.76, .39)}
            return ModelFrame(model, Image.new("RGBA", (240, 180)), dots, stamp, False)
        with tempfile.TemporaryDirectory() as tmp, patch("aurora_buddy_ink_bar.RiverRenderer") as engine, \
                patch.object(Companion, "_start", autospec=True, side_effect=Companion._start) as start, \
                (ASSETS / "compound.jsonl").open("rb") as stream:
            engine.return_value.__enter__.return_value.render.side_effect = sample
            report = rehearse(stream, frame=Path(tmp) / "lesson.png")
        self.assertEqual((report["accepted"], report["duplicates"]), (36, 1))
        started = [call.args[1] for call in start.call_args_list]
        self.assertEqual(started, ["cap_sun", "cap_sky", "cap_luna", "cap_again"])
        self.assertEqual(report["tracking"]["attachments"]["again"]["target"], "m.moon")
        self.assertEqual(report["compound"]["id"], "again")
        self.assertNotIn("cancelled before", json.dumps(report))
