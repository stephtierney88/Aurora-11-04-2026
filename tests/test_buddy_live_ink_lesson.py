"""Window lesson checks. Only fixture events, owned controls and in-memory frames."""

from contextlib import ExitStack, redirect_stderr
from dataclasses import replace
import io
import tkinter as tk
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from aurora_buddy_live_ink import LiveInk
from aurora_buddy_object import PickedObject
from aurora_buddy_window import Rect, TargetLost
from aurora_buddy_window_lesson import Drag, WindowLesson, accepts
from aurora_little_buddy import main
from tests.test_buddy_live_ink_objects import Host, picked, result


class DragTests(TestCase):
    def test_held_motion_consumed_once_and_new_press_resets(self):
        drag = Drag()
        start = SimpleNamespace(x_root=10, y_root=20)
        move = SimpleNamespace(x_root=10, y_root=60, state=0x101)
        drag.motion(move)
        self.assertFalse(drag.take())
        drag.press(start)
        drag.motion(SimpleNamespace(x_root=15, y_root=25, state=0x100))
        drag.motion(SimpleNamespace(x_root=100, y_root=200, state=0))
        self.assertFalse(drag.take())
        drag.press(start)
        drag.motion(move)
        drag.press(start)
        self.assertFalse(drag.take())
        drag.press(start)
        drag.motion(move)
        self.assertTrue(drag.take())
        self.assertFalse(drag.take())
        self.assertIsNone(drag.start)

    def test_drop_needs_half_open_bounds_and_the_right_exposed_child(self):
        surface = Mock()
        hit = surface.user.WindowFromPoint
        target = SimpleNamespace(handle=7, bounds=Rect(10, 20, 80, 90))
        for point in ((9, 45), (10, 19), (80, 20), (10, 90)):
            self.assertFalse(accepts(surface, target, *point))
        hit.assert_not_called()
        hit.return_value = 8
        self.assertFalse(accepts(surface, target, 50, 50))
        hit.return_value = 7
        self.assertTrue(accepts(surface, target, 10, 20))

    def test_handle_change_before_open_retires_hooks_without_starting_reader(self):
        for pair in ((120, 122), (119, 121)):
            host = Host()
            with (patch("aurora_buddy_object.PickedClient", return_value=host),
                  patch("aurora_buddy_object.ObjectReader") as reader):
                with self.assertRaises(TargetLost):
                    PickedObject(None, 440, 310, clock=lambda: 1., expected=pair)
                host.close.assert_called_once()
                reader.assert_not_called()

    def test_only_the_explicit_standalone_flag_starts_the_lesson(self):
        with (patch("aurora_buddy_window_lesson.launch", return_value=0) as launch,
              redirect_stderr(io.StringIO())):
            self.assertEqual(main(["--track-lesson"]), 0)
            for option in (["--track-object"], ["--live-ink"], ["--track-uia"], ["--codex"],
                           ["--headless"], ["--seconds", "30"], ["--frame", "bad.png"],
                           ["--dom-target", "review"], ["--ink-stdio"], ["--continuous"]):
                self.assertRaises(SystemExit, main, ["--track-lesson", *option])
            launch.assert_called_once()


class GuidedControls(TestCase):
    """Mock native surfaces and UIA. Use the actual strip, cue ledger and renderer."""

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.callback(self.root.destroy)
        root = self.root
        root.withdraw()
        root.attributes("-alpha", 0)
        self.now = 2.
        self.layer = Mock(size=(1280, 720))
        self.layer.api.client_rect.return_value = (220, 530, 1050, 702)
        self.layer.close.side_effect = lambda: setattr(self.layer, "window", None)
        self.foreground = "strip"
        self.box = Rect(420, 300, 580, 380)
        self.client = Rect(100, 90, 920, 600)
        self.hit = 121
        self.reads = []

        def card(stack, code, *args):
            surface = Mock(window=120 if code == "A" else 200)
            surface.active.side_effect = lambda: self.foreground == code
            surface.user.WindowFromPoint.side_effect = lambda pt: self.hit
            def proof():
                item = SimpleNamespace(bounds=self.box, handle=surface.window+1)
                return SimpleNamespace(client=self.client, controls=[("review", item), ("preview", item)])
            surface.proof.side_effect = proof
            return Mock(), surface, Mock(), Mock()

        for name, value in (
            ("aurora_buddy_ink_bar.AlphaLayer", Mock(return_value=self.layer)),
            ("aurora_buddy_ink_bar.DisplayLease", Mock()),
            ("aurora_buddy_ink_bar.LiveInk", lambda: LiveInk(clock=lambda: self.now)),
            ("aurora_buddy_object.PickedObject", self.make_pick),
        ):
            self.stack.enter_context(patch(name, value))
        with (patch.object(root, "winfo_screenwidth", return_value=1280),
              patch.object(root, "winfo_screenheight", return_value=720),
              patch.object(WindowLesson, "_card", side_effect=card)):
            self.bar = WindowLesson(root, self.stack)
        root.after_cancel(self.bar.timer)
        self.bar.timer = None
        self.now += .01

    def make_pick(self, layer, x, y, *, clock, expected):
        src = picked(clock)
        src.host.top, src.host.leaf = expected
        self.assertEqual(expected, (self.bar.surface.window, self.hit))
        src.host.client = replace(src.host.client, bounds=self.client)
        src.original = src.host.client
        src.reader.poll.side_effect = lambda: self.read(src)
        self.reads.append(src)
        return src

    def read(self, src):
        if src.closed:
            self.fail("Polling retired UIA owner")
        return self.now, result(src, root=src.host.top, bounds=list(self.box.xyxy))

    def drag(self):
        bar = self.bar
        event = SimpleNamespace(x_root=440, y_root=310, state=0x100)
        bar.press(SimpleNamespace(x_root=100, y_root=615))
        bar.drag.motion(event)
        bar.pick_object(event)

    def advance(self, stage):
        bar = self.bar
        for _ in range(30):
            if bar.done or bar.phase == stage:
                break
            self.now += .1
            bar.draw()
        self.assertEqual(bar.phase, stage, bar.report)
        self.assertFalse(bar.done)

    def switch(self):
        bar = self.bar
        self.drag()
        self.advance("move")
        self.foreground = "A"
        bar.move_a()
        self.box = Rect(435, 315, 595, 395)
        self.client = Rect(112, 110, 932, 620)
        self.reads[0].host.client = replace(self.reads[0].host.client, bounds=self.client)
        self.advance("switch")
        self.foreground = "B"
        self.reads[0].host.client = replace(self.reads[0].host.client, foreground=False)
        bar.draw()
        self.assertTrue(self.reads[0].closed)
        self.assertTrue(bar._quiet())
        self.assertEqual(bar.phase, "switch")
        bar.switch_b()
        self.advance("pick_b")

    def finish_guide(self):
        self.switch()
        self.box = Rect(420, 300, 580, 380)
        self.hit = 201
        self.foreground = "strip"
        self.drag()
        self.advance("dismiss")
        bar = self.bar
        self.assertFalse(bar.ink.board.layers.visible("a"))
        self.assertTrue(bar.ink.board.layers.visible("b"))
        self.assertEqual(bar.issue(bar.lines["a"]), "duplicate")
        self.assertIsNone(bar.issue("late" + bar.lines["a"][1:]))
        self.assertEqual(set(bar.ink.used), {"a", "b"})
        self.assertEqual(set(bar.ink.window.pins), {"b"})
        self.foreground = "B"
        bar.dismiss()
        self.advance("hide")

    def test_correct_dismiss_hide_and_explicit_stop(self):
        self.finish_guide()
        bar = self.bar
        self.assertTrue(bar._quiet())
        bar.toggle.invoke()
        self.assertEqual(bar.phase, "stop")
        self.assertNotEqual(bar.report["result"], "passed")
        self.assertFalse(bar.ink.window.pins)
        bar.stop.invoke()
        self.assertEqual(bar.report["result"], "passed")
        self.assertEqual(bar.report["decisions"], 3)
        self.assertEqual(len(self.reads), 2)
        for source in self.reads:
            source.reader.close.assert_called_once()
        self.layer.close.assert_called_once()
        self.assertNotIn(bar.lines["a"], str(bar.report))

    def test_unmap_after_dismiss_cannot_count_as_operator_hide(self):
        self.finish_guide()
        self.bar.unmap(SimpleNamespace(widget=self.root))
        self.assertTrue(self.bar.done)
        self.assertEqual(self.bar.report["result"], "hidden_early")
        self.assertNotIn("hidden", self.bar.report["observations"])

    def test_release_alone_wrong_control_and_covered_drop_never_open_a_reader(self):
        bar = self.bar
        bar.pick_object(SimpleNamespace(x_root=440, y_root=310))
        self.hit = 200
        self.drag()
        self.box = Rect(448, 308, 580, 388)
        self.drag()
        self.assertEqual(bar.report["missed_drops"], 3)
        self.assertEqual(bar.phase, "pick_a")
        self.assertFalse(bar.ink.used or self.reads)
        self.assertFalse(bar.done)

    def test_stop_while_opening_never_posts_a_late_cue(self):
        self.drag()
        bar = self.bar
        self.assertIsNotNone(bar.pending_object)
        bar.stop.invoke()
        bar.poll_object()
        self.assertFalse(bar.ink.used)
        self.assertTrue(self.reads[0].closed)
        self.assertEqual(bar.report["result"], "closed")
        self.assertFalse(bar.layer)

    def test_foreground_loss_in_flight_drops_pending_speech_and_reader(self):
        self.drag()
        self.advance("show_a")
        self.assertIsNotNone(self.bar.ink.playback.pending)
        host = self.reads[0].host
        host.client = replace(host.client, foreground=False)
        self.bar.draw()
        self.assertTrue(self.bar.done)
        self.assertEqual(self.bar.report["result"], "lost")
        self.assertTrue(self.bar._quiet())
        self.assertTrue(self.reads[0].closed)

    def test_user_exit_and_timeout_are_distinct_from_completion(self):
        self.bar.end = self.now
        self.bar.stop.invoke()
        self.assertEqual(self.bar.report["result"], "timeout")
        self.assertTrue(self.bar.done)
        self.assertFalse(self.bar.report["observations"])

    def test_a_guide_can_expire_before_the_session(self):
        self.drag()
        self.advance("move")
        self.now = self.bar.guide_until
        self.assertLess(self.now, self.bar.end)
        self.bar.draw()
        self.assertTrue(self.bar.done)
        self.assertEqual(self.bar.report["result"], "guide_expired")
        self.assertTrue(self.reads[0].closed)

    def test_translation_alone_cannot_certify_independent_button_movement(self):
        self.drag()
        self.advance("move")
        self.foreground = "A"
        self.bar.move_a()
        self.client = Rect(112, 110, 932, 620)
        self.box = Rect(432, 320, 592, 400)  # Same local coordinates as before.
        host = self.reads[0].host
        host.client = replace(host.client, bounds=self.client)
        self.bar.draw()
        self.assertEqual(self.bar.phase, "moving")
        self.assertNotIn("followed_both", self.bar.report["observations"])
        self.box = Rect(432, 338, 592, 418)
        self.advance("switch")
        self.assertIn("followed_both", self.bar.report["observations"])
