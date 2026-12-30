"""Window identity, one client transform and lifecycle through the ordinary drawing ledger."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_live_ink import LiveInk, read_line
from aurora_buddy_scene_snapshot import snapshot
from aurora_buddy_window import Client, Rect, TargetLost
from tests import test_buddy_live_ink as fixtures


class Source:
    def __init__(self):
        self.client = Client(Rect(100, 100, 700, 500), "initial", 144)
        self.reads = self.closed = 0
        self.covered = set()

    def read(self):
        self.reads += 1
        if self.closed:
            raise AssertionError("Read after release")
        return self.client

    def exposed(self, x, y):
        return (x, y) not in self.covered

    def close(self):
        self.closed += 1


class WindowTests(TestCase):
    def setUp(self):
        self.now = 2.
        self.q = q = LiveInk(clock=lambda: self.now)
        self.addCleanup(q.close)
        q.show(1000, 800)
        self.w = q.window
        self.s = Source()
        self.now += .05
        self.tag = self.w.select(self.s)
        self.arrow = f"a window {self.tag} arrow 50 50"

    def accept(self, *lines):
        for line in lines:
            self.now += .01
            self.assertEqual(self.q.submit(line), "accepted")

    def test_bidirectional_geometry_one_round_even_with_a_dpi_change(self):
        self.assertEqual(self.w.local(400, 300), (500, 500))
        self.assertEqual(self.w.map((0, 0, 1000, 1000)), (100, 125, 700, 625))
        with self.assertRaises(TargetLost):
            self.w.local(99, 210)
        self.accept(self.arrow, "l label 5 10 | Pointer", "b attach l@1 a@1 0 -5", "g look_at a@1")
        watch = self.q.board.motion.watch
        self.assertEqual(self.q.tracking_status()["centers"]["a"], [40., 37.5])
        self.s.client = Client(Rect(200, 80, 900, 720), "initial", 192)
        self.assertFalse(self.w.matches())
        self.assertTrue(self.w.refresh())
        self.assertEqual(self.q.tracking_status()["centers"], {"a": [55., 50.], "l": [55., 45.]})
        self.assertIs(self.q.board.motion.watch, watch)
        self.assertTrue(self.w.matches())
        self.assertEqual(self.q.cue_status()["window"]["dpi"], 192)
        self.assertEqual(self.q.mark_status()[0]["ref"], "a@1")
        self.assertEqual(self.q.mark_status()[0]["window"], self.tag)
        self.assertEqual(self.q.submit(self.arrow), "duplicate")

    def test_one_sample_all_vertices_and_exact_detach(self):
        self.accept(f"a window {self.tag} path 0 0 50 30 10 90 100 100", "q arrow 25 30")
        self.s.client = replace(self.s.client, bounds=Rect(150, 80, 850, 720))
        self.assertTrue(self.w.refresh())
        projected = self.q.links.project(self.now)["a"]
        self.assertEqual(tuple(m.points for m in projected.marks),
                         ((150, 100, 500, 340), (500, 340, 220, 820), (220, 820, 850, 900)))
        before = tuple(m.expires for m in projected.marks)
        with self.assertRaises(ValueError):
            snapshot(self.q, ["a@1"])
        for bad in ("n attach a@1 q@1", "n move a@1 45 50", "n slide a@1 30 40 1"):
            with self.assertRaises(ValueError):
                self.q.submit(bad)
            self.assertNotIn("n", self.q.used)
        self.accept("n detach a@1")
        self.w.release()
        detached = self.q.links.project(self.now)["a"]
        self.assertEqual([m.points for m in detached.marks], [m.points for m in projected.marks])
        self.assertEqual(tuple(m.expires for m in detached.marks), before)
        self.assertEqual(detached.ref, "a@2")
        self.assertFalse(self.w.positions)
        self.assertEqual(self.s.closed, 1)
        self.assertEqual(self.q.submit("n detach a@1"), "duplicate")

    def test_retry_side_effect_free_after_loss_or_new_client(self):
        line = f"window {self.tag} arrow 50.0 50.0"
        self.accept(self.arrow)
        self.s.client = replace(self.s.client, foreground=False)
        self.assertFalse(self.w.refresh())
        self.assertEqual(self.q.tracking_status()["lost"], ["a"])
        self.assertIsNone(self.q.board.motion.watch)
        self.assertIsNone(self.q.board.motion.move)
        self.assertIsNone(self.w.tag)
        self.assertEqual(self.q.submit(self.arrow), "duplicate")
        new = Source()
        tag = self.w.select(new)
        self.assertNotEqual(tag, self.tag)
        self.assertEqual(self.s.closed, 1)
        draft = prepare_entry(line, self.q.used, automatic=True)
        self.assertEqual(draft.state(self.q.used), "duplicate")
        self.assertEqual(self.q.submit(draft.line), "duplicate")
        with self.assertRaisesRegex(ValueError, "ID already"):
            self.q.submit(self.arrow.replace(self.tag, tag))
        with self.assertRaises(TargetLost):
            self.q.submit("c " + line)
        self.assertEqual(new.reads, 1)
        self.accept(f"c window {tag} arrow 50 50")
        self.assertEqual(list(self.w.pins), ["c"])

    def test_gap_replacement_stale_clipped_or_display_change_never_inherit(self):
        for kind in ("instance", "obscured", "stale", "viewport", "offscreen", "missing"):
            with self.subTest(kind=kind):
                source = Source()
                tag = self.w.select(source)
                self.accept(f"{kind} window {tag} arrow 50 50")
                if kind == "stale":
                    self.now += .5
                elif kind == "viewport":
                    self.q.link.viewport = 1100, 800
                elif kind == "offscreen":
                    source.client = replace(source.client, bounds=Rect(-10, 0, 900, 600))
                elif kind == "missing":
                    source.read = lambda: (_ for _ in ()).throw(OSError())
                else:
                    source.client = replace(source.client, **{kind: True if kind == "obscured" else "new"})
                self.assertFalse(self.w.refresh())
                self.assertEqual(source.closed, 1)
                self.assertIn(kind, self.q.tracking_status()["lost"])
                self.assertFalse(self.w.refresh())
                self.q.link.viewport = 1000, 800
                self.accept(kind+"c clear")

    def test_duplicate_publication_does_not_renew_and_gap_does_not_rebind(self):
        stamp = self.now
        self.now += .25
        self.assertEqual(self.w._observe(self.s.client, 1, stamp), "duplicate")
        with self.assertRaises(ValueError):
            self.w._observe(replace(self.s.client, instance="other"), 1, stamp)
        self.assertTrue(self.w.matches())
        self.now += .21
        self.assertFalse(self.w.matches())
        self.assertFalse(self.w.refresh())
        self.w.select(Source())
        with self.assertRaises(TargetLost):
            self.w._observe(self.s.client, 3, self.now)
        self.w.prune()
        self.assertFalse(self.w.tag)

    def test_covered_center_loses_only_affected_marks_and_dependents(self):
        self.accept(f"f window {self.tag} frame 20 25 80 75", "d label 80 80 | Note",
                    "l attach d@1 f@1", f"b window {self.tag} pulse 15 20", "c point 80 80")
        self.s.covered.add((400, 300))
        self.assertFalse(self.w.matches())
        self.assertTrue(self.w.refresh())
        self.assertEqual(set(self.q.tracking_status()["lost"]), {"d", "f"})
        self.assertEqual(set(self.q.links.project(self.now)), {"b", "c"})
        with self.assertRaises(TargetLost):
            self.q.submit(self.arrow)
        self.s.covered.clear()
        self.assertTrue(self.w.refresh())
        self.assertNotIn("f", self.q.links.project(self.now))
        self.accept(self.arrow)

    def test_pending_caption_cancelled_and_explicit_gaze_follows_client(self):
        line = f"a window {self.tag} cue look 20 35 fly 30 40 ms=800 -> arrow 50 50 | Hello"
        self.accept(line)
        self.assertTrue(self.q.playback.pending)
        self.s.client = replace(self.s.client, bounds=Rect(250, 100, 950, 660))
        self.assertTrue(self.w.refresh())
        self.assertEqual(self.w.map(self.w.pins["a"].gaze), (390, 370))
        self.q.board.character_frame((500, 400))
        self.s.client = replace(self.s.client, foreground=False)
        self.assertFalse(self.w.refresh())
        self.assertFalse(self.q.playback.pending)
        self.assertIsNone(self.q.playback.current)
        self.now += 1
        self.q.tick()
        self.assertFalse(self.q.buddy.bubble)
        self.assertEqual(self.q.submit(line), "duplicate")

    def test_unknown_or_nested_targets_do_not_reserve_ids(self):
        for cmd in ("window BAD arrow 50 50", f"window {self.tag} window {self.tag} arrow 1 2",
                    f"window {self.tag} clear", f"window {self.tag} cue on a@1 -> point",
                    f"window {self.tag} fly 40 40", f"window {self.tag} orbit 20 20"):
            with self.assertRaises(ValueError):
                read_line("x " + cmd)
        self.assertFalse(self.q.used)
        self.accept(self.arrow, "z undo", "k redo")
        self.assertIn("a", self.w.pins)
        self.accept("r region 25 15 90 75")
        self.assertEqual(self.s.closed, 1)
        self.assertFalse(self.w.tag)
        other = Source()
        with self.assertRaises(ValueError):
            self.w.select(other)
        self.assertEqual(other.closed, 1)

    def test_hidden_rearmed_and_no_read_on_retry(self):
        self.accept(self.arrow)
        reads = self.s.reads
        self.assertEqual(self.q.submit(self.arrow), "duplicate")
        self.assertEqual(reads, self.s.reads)
        self.q.hide()
        self.q.show(1000, 800)
        self.assertEqual(self.q.submit(self.arrow), "duplicate")
        self.assertFalse(self.w.pins)
        self.assertEqual(self.s.closed, 1)
        self.assertFalse(self.q.board.suggestions)

    def test_client_cannot_change_scope_even_if_identity_matches(self):
        self.accept(self.arrow)
        self.s.client = replace(self.s.client, scope="control")
        self.assertFalse(self.w.refresh())
        self.assertEqual(self.q.tracking_status()["lost"], ["a"])
        self.assertEqual(self.s.closed, 1)

    def test_loss_between_admission_and_first_pose_does_not_play_late_speech(self):
        line = f"n window {self.tag} cue -> arrow 50 50 | Late"
        with patch.object(self.s, "exposed", side_effect=[True, False]):
            self.accept(line)
        self.assertFalse(self.q.playback.pending)
        self.assertFalse(self.q.board.motion.watch)
        self.assertFalse(self.q.buddy.bubble)
        self.assertEqual(self.q.tracking_status()["lost"], ["n"])
        self.assertEqual(self.q.submit(line), "duplicate")


class PickControls(TestCase):
    setUp = fixtures.Controls.setUp
    show = fixtures.Controls.show

    def pick(self, source):
        with patch("aurora_buddy_window_win32.PickedClient", return_value=source):
            self.bar.pick_window(SimpleNamespace(x_root=400, y_root=300))

    def test_pick_draft_preview_send_follow_release_compact(self):
        self.show()
        s = Source()
        bar = self.bar
        self.pick(s)
        tag = bar.ink.window.tag
        self.assertTrue(tag)
        self.assertFalse(bar.ink.used)
        bar.draft_pin.invoke()
        self.assertIn(f"window {tag} arrow 50 50", bar.line.get())
        self.assertIn("Client", bar.hud.cget("text"))
        self.assertFalse(bar.ink.used)
        bar.apply()
        self.assertEqual(len(bar.ink.used), 1)
        bar.toggle_size()
        s.client = replace(s.client, bounds=Rect(240, 100, 1040, 620))
        bar.draw()
        self.assertEqual(bar.ink.tracking_status()["centers"]["1"], [50., 50.])
        self.assertTrue(bar.window_row.winfo_manager())
        bar.unpin.invoke()
        self.assertFalse(bar.window_row.winfo_manager())
        self.assertEqual(s.closed, 1)
        self.assertEqual(bar.ink.tracking_status()["lost"], ["1"])

    def test_failed_pick_has_no_fallback_and_stale_release_does_not_clear_new_target(self):
        self.show()
        bar = self.bar
        self.pick(Source())
        tag = bar.pick_tag
        bar.release_window(tag)
        second = Source()
        self.pick(second)
        bar.release_window(tag)
        self.assertFalse(second.closed)
        second.client = replace(second.client, foreground=False)
        bar.draw()
        self.assertEqual(second.closed, 1)
        self.assertFalse(bar.pick_tag)
        self.pick(second := Source())
        bar.clear()
        self.assertEqual(second.closed, 1)
        self.assertFalse(bar.pick_tag)

    def test_shift_drop_moving_child_edit_and_detach_through_marks(self):
        self.show()
        bar = self.bar
        control = Source()
        control.client = replace(control.client, scope="control")
        with patch("aurora_buddy_window_win32.PickedClient", return_value=control) as pick:
            bar.pick_window(SimpleNamespace(x_root=400, y_root=300, state=1))
            pick.assert_called_once_with(self.layer, 400, 300, child=True)
        self.assertEqual(bar.issue(f"p window {bar.pick_tag} point 50 50"), "accepted")
        self.assertEqual(bar.issue("e edit p@1 size=30 @sky"), "accepted")
        bar.marks_button.invoke()
        marks = bar.editor
        marks.select("p@2")
        self.assertEqual(marks.inputs["x"].cget("state"), "disabled")
        self.assertEqual(marks.follow.buttons["slide"].cget("state"), "disabled")
        self.assertEqual(marks.follow.buttons["detach"].cget("state"), "normal")
        control.client = replace(control.client, bounds=Rect(240, 100, 1040, 620))
        marks.follow.buttons["detach"].invoke()
        self.assertFalse(bar.ink.window.pins)
        bar.unpin.invoke()
        self.assertEqual(bar.ink.tracking_status()["centers"]["p"], [50., 50.])
        self.assertEqual(bar.ink.mark_status()[0]["ref"], "p@3")
