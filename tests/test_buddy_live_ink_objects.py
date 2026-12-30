"""A picked object moves independently of its client. No real desktop or input."""

from contextlib import redirect_stderr
from dataclasses import replace
import io
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from aurora_buddy_live_ink import LiveInk
from aurora_buddy_object import PickedObject
from aurora_buddy_scene_snapshot import snapshot
from aurora_buddy_window import Client, Rect, TargetLost
from tests import test_buddy_live_ink as fixtures


class Host:
    top, leaf, pid = 120, 121, 9
    frame_rect = Rect(90, 60, 910, 610)
    leaf_rect = Rect(420, 300, 580, 380)
    client = Client(Rect(100, 100, 900, 600), "client", 144)

    def __init__(self):
        self.close = Mock()
        self.watch_object = Mock()
        self.exposed = Mock(return_value=True)

    def frame(self, *, leaf=False):
        return self.leaf_rect if leaf else self.frame_rect

    def read(self):
        return self.client


def picked(clock):
    reader = Mock(pending=None, ready=True)
    reader.poll.return_value = None
    host = Host()
    with (patch("aurora_buddy_object.PickedClient", return_value=host),
          patch("aurora_buddy_object.ObjectReader", return_value=reader)):
        return PickedObject(None, 440, 310, clock=clock)


def result(source, **changes):
    return dict(dict(seq=source.serial + 1, pid=9, root=120, frame=list(source.host.frame().xyxy),
                     handle=0, role=50000, runtime=[31, -12, 875],
                     bounds=[420, 300, 580, 380]), **changes)


def reply(source, **updates):
    source.reader.poll.return_value = (source.clock(), result(source, **updates))


class ObjectTests(TestCase):
    def setUp(self):
        self.now = 3.
        self.ink = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.ink.close)
        self.ink.show(1000, 800)
        self.track = self.ink.window
        self.now += .01

    def start(self, **options):
        self.src = picked(self.ink.clock)
        self.addCleanup(self.src.close)
        reply(self.src, **options)
        self.assertTrue(self.src.advance())
        self.src.reader.poll.return_value = None
        self.tag = self.track.select(self.src)
        self.line = f"a window {self.tag} frame 0 0 100 100"
        self.send(self.line)
        return self.src

    def send(self, *lines):
        for line in lines:
            self.now += .005
            self.assertEqual(self.ink.submit(line), "accepted")

    def test_scroll_zoom_reflow_and_client_translation_apply_once(self):
        src = self.start()
        w = self.track
        self.assertEqual(w.positions["a"], (420, 375, 580, 475))
        self.assertEqual(w.local(440, 310), (125, 125))
        self.assertRaises(TargetLost, w.local, 115, 180)
        self.send("b label 10 10 | Note", "c attach b@1 a@1 0 -5", "d look_at a@1")
        observer = self.ink.board.motion.watch
        old = dict(self.ink.used)
        for bounds in ([420, 220, 580, 300], [420, 220, 660, 340], [280, 180, 520, 300]):
            reply(src, bounds=bounds)
            self.assertTrue(w.refresh())
            self.assertEqual(w.status()["window"]["object_px"], tuple(bounds))
        self.assertEqual(w.positions["a"], (280, 225, 520, 375))
        prior = w.binding.current()
        src.reader.poll.return_value = None
        src.host.frame_rect = Rect(140, 100, 960, 650)
        src.host.client = Client(Rect(150, 140, 950, 640), "client", 288)
        self.assertFalse(w.matches())
        self.assertTrue(w.refresh())
        self.assertEqual(w.positions["a"], (330, 275, 570, 425))
        self.assertEqual(w.binding.current().sampled_at, prior.sampled_at)
        self.assertEqual(w.local(450, 280), (500, 500))
        self.assertEqual(self.ink.tracking_status()["centers"], {"a": [45., 35.], "b": [45., 30.]})
        self.assertIs(self.ink.board.motion.watch, observer)
        self.assertEqual(self.ink.used, old)
        status = w.status()["window"]
        self.assertEqual(status["role"], "button")
        self.assertEqual(status["scope"], "object")
        self.assertEqual(status["client_px"], (150, 140, 950, 640))
        self.assertNotIn("runtime", str(status))
        self.assertNotIn(src.instance, str(status))
        self.assertRaises(ValueError, snapshot, self.ink, ["a@1"])
        self.send("end detach a@1")
        w.release()
        self.assertEqual(self.ink.links.project(self.now)["a"].marks[0].points, (330, 275, 570, 425))
        self.assertEqual(self.ink.submit(self.line), "duplicate")

    def test_no_replay_on_new_pick_or_reused_same_label(self):
        src = self.start()
        self.send("screen1 point 15 60", "l label 20 20 | Old", "link attach l@1 a@1",
                  f"fly1 window {self.tag} cue fly 15 30 ms=900 -> arrow 60 40 | Old target")
        self.assertTrue(self.ink.playback.pending)
        reply(src, runtime=[31, -12, 876])
        self.assertFalse(self.track.refresh())
        self.assertFalse(self.ink.playback.pending)
        self.assertEqual(set(self.ink.tracking_status()["lost"]), {"a", "l", "fly1"})
        self.assertEqual(set(self.ink.links.project(self.now)), {"screen1"})
        src.reader.close.assert_called_once()
        src.host.close.assert_called_once()
        other = picked(self.ink.clock)
        reply(other)
        other.advance()
        tag = self.track.select(other)
        self.assertNotEqual(self.tag, tag)
        before = other.reader.poll.call_count
        self.assertEqual(self.ink.submit(self.line), "duplicate")
        self.assertRaisesRegex(ValueError, "ID already used", self.ink.submit, self.line.replace(self.tag, tag))
        self.assertRaises(TargetLost, self.ink.submit, "new" + self.line[1:])
        self.assertEqual(before, other.reader.poll.call_count)
        self.assertFalse(self.track.pins)
        self.assertNotIn("new", self.ink.used)
        self.now += 1
        self.ink.tick()
        self.assertFalse(self.ink.buddy.bubble)

    def test_no_new_lease_from_idle_ticks_movement_or_a_still_pending_reply(self):
        src = self.start()
        before = self.track.revision
        for i in range(1, 5):
            self.now += .1
            self.assertTrue(self.track.refresh())
            self.assertEqual(self.track.revision, before)
        src.reader.poll.return_value = (self.now, {"seq": 2, "moving": True})
        self.assertTrue(self.track.refresh())
        self.assertEqual(self.track.revision, before)
        self.now += .05
        self.assertFalse(self.track.refresh())
        self.assertIsNone(self.track.tag)
        self.assertEqual(self.ink.submit(self.line), "duplicate")

    def test_late_inflight_sample_rebases_after_translation(self):
        src = self.start()
        self.now += .1
        reply(src, bounds=[180, 240, 240, 320])
        src.host.client = replace(src.host.client, bounds=Rect(120, 140, 920, 640))
        src.host.frame_rect = Rect(110, 100, 930, 650)
        self.assertTrue(self.track.refresh())
        self.assertEqual(self.track.status()["window"]["object_px"], (200, 280, 260, 360))
        stamp = src.sample.sampled_at
        self.now += .15
        reply(src, frame=[110, 100, 780, 495])
        self.assertTrue(self.track.refresh())
        self.assertEqual(src.sample.sampled_at, stamp)

    def test_native_subframe_motion_never_extends_a_lease(self):
        src = self.start(handle=121)
        sampled = self.track.binding.current().sampled_at
        src.host.leaf_rect = Rect(200, 160, 350, 220)
        self.assertFalse(self.track.matches())
        self.assertTrue(self.track.refresh())
        self.assertEqual(self.track.positions["a"], (200, 200, 350, 275))
        self.assertEqual(self.track.binding.current().sampled_at, sampled)
        self.now += .45
        self.assertFalse(self.track.refresh())

    def check_loss(self, src):
        self.assertFalse(self.track.matches())
        self.assertFalse(self.track.refresh())
        src.host.exposed.return_value = True
        src.host.client = replace(src.host.client, foreground=True)
        self.assertFalse(self.track.refresh())
        self.assertFalse(self.track.tag)
        self.assertEqual(self.ink.submit(self.line), "duplicate")

    def test_covered_item_stays_lost(self):
        src = self.start()
        src.host.exposed.return_value = False
        self.check_loss(src)

    def test_foreground_detour_stays_lost(self):
        src = self.start()
        src.host.client = replace(src.host.client, foreground=False)
        self.check_loss(src)

    def test_wrong_owner_host_role_runtime_sequence_and_bad_bounds(self):
        for bad in (dict(pid=4), dict(root=22), dict(runtime=[]), dict(runtime=[True]),
                    dict(runtime=[1]*33), dict(handle=120), dict(handle=65), dict(role=50033),
                    dict(role=True), dict(frame=[91, 60, 911, 610]), dict(seq=True), dict(seq=2),
                    dict(bounds=[0, 0, 32, 55]), dict(bounds=[100, 120, 310]),
                    dict(bounds=[420, 300, float("nan"), 380]), dict(text="unknown")):
            with self.subTest(fields=tuple(bad)):
                src = picked(self.ink.clock)
                self.addCleanup(src.close)
                reply(src, **bad)
                with self.assertRaises(ValueError):
                    src.advance()
                self.assertIsNone(src.sample)

    def test_rejected_pick_and_partial_clip_retire_all_resources(self):
        src = picked(self.ink.clock)
        self.addCleanup(src.close)
        src.host.client = replace(src.host.client, dpi=192)
        self.assertRaises(TargetLost, src.advance)
        src.close()
        src.close()
        src.reader.close.assert_called_once()
        src.host.close.assert_called_once()
        src = self.start()
        reply(src, bounds=[88, 240, 208, 336])
        self.assertFalse(self.track.refresh())
        self.assertEqual(self.track.last["state"], "lost")

    def test_replay_cannot_renew_or_skip_an_intermediate_object_observation(self):
        self.start()
        client = self.track.client
        self.now += .15
        for extra in (dict(sequence=4), dict(sampled_at=self.now)):
            with self.assertRaises(TargetLost):
                self.track._observe(replace(client, target=replace(client.target, **extra)), 2, self.now)
        self.assertEqual(self.track.revision, 1)
        self.assertEqual(self.ink.submit(self.line), "duplicate")
        self.assertEqual(self.track.status()["window"]["object_revision"], 1)


class ObjectControls(TestCase):
    setUp = fixtures.Controls.setUp
    show = fixtures.Controls.show

    def pick(self):
        source = picked(self.bar.ink.clock)
        with patch("aurora_buddy_object.PickedObject", return_value=source):
            self.bar.pick_object(SimpleNamespace(x_root=440, y_root=310))
        self.assertIs(self.bar.pending_object, source)
        self.assertFalse(self.bar.ink.window.tag)
        self.assertEqual(self.bar.draft_pin.cget("state"), "disabled")
        return source

    def test_delayed_read_only_pick_compact_preview_and_release(self):
        bar = self.bar
        self.show()
        src = self.pick()
        bar.draw()
        self.assertIsNone(bar.pick_tag)
        self.assertFalse(bar.ink.used)
        reply(src)
        bar.draw()
        src.reader.poll.return_value = None
        self.assertTrue(bar.pick_tag)
        self.assertIsNone(bar.pending_object)
        self.assertIn("button", bar.window_info.cget("text"))
        bar.draft_pin.invoke()
        line = bar.line.get()
        self.assertIn(f"window {bar.pick_tag} arrow 50 50", line)
        self.assertIn("Object", bar.hud.cget("text"))
        self.assertFalse(bar.ink.used)
        bar.apply()
        self.assertEqual(len(bar.ink.used), 1)
        reads = src.reader.poll.call_count
        self.assertEqual(bar.issue(line), "duplicate")
        self.assertEqual(reads, src.reader.poll.call_count)
        bar.toggle_size()
        reply(src, bounds=[300, 240, 380, 320])
        bar.draw()
        self.assertEqual(bar.ink.cue_status()["window"]["object_px"], (300, 240, 380, 320))
        bar.unpin.invoke()
        self.assertIsNone(bar.pick_tag)
        self.assertEqual(bar.issue(line), "duplicate")
        src.reader.close.assert_called_once()

    def test_cancel_pending_and_stale_callback_do_not_interfere_with_next_pick(self):
        bar = self.bar
        self.show()
        old = self.pick()
        bar.unpin.invoke()
        new = self.pick()
        bar.cancel_object(old)
        bar.first_flight.invoke()
        self.assertFalse(bar.playlist)
        self.assertIs(bar.pending_object, new)
        bar.clear()
        self.assertIsNone(bar.pending_object)
        old.reader.close.assert_called_once()
        new.reader.close.assert_called_once()
        late = self.pick()
        bar.hide()
        self.assertFalse(bar.ink.used)
        late.reader.close.assert_called_once()

    def test_reader_error_never_falls_back_to_a_client(self):
        self.show()
        src = self.pick()
        src.reader.poll.side_effect = TargetLost("hidden")
        self.bar.draw()
        self.assertIn("No verified object", self.bar.message.get())
        self.assertFalse(self.bar.ink.used or self.bar.ink.window.tag or self.bar.pending_object)
        src.reader.close.assert_called_once()
        self.assertIsNotNone(self.bar.layer)

    def test_expiry_during_selection_retires_the_pending_reader(self):
        self.show()
        src = self.pick()
        reply(src)
        self.clock = self.bar.end
        self.bar.draw()
        self.assertTrue(self.bar.done)
        self.assertFalse(self.bar.ink.window.tag or self.bar.pending_object)
        src.reader.close.assert_called_once()

    def test_practice_card_is_an_exclusive_local_choice(self):
        from aurora_little_buddy import main
        with (patch("aurora_buddy_object_practice.launch", return_value=0) as launch,
              redirect_stderr(io.StringIO())):
            self.assertEqual(main(["--track-object"]), 0)
            for option in (["--live-ink"], ["--track-uia"], ["--headless"], ["--seconds", "90"],
                           ["--codex"], ["--continuous"], ["--frame", "a.png"], ["--ink-stdio"]):
                self.assertRaises(SystemExit, main, ["--track-object", *option])
            launch.assert_called_once()


class FirstFlight(TestCase):
    setUp = fixtures.Controls.setUp
    show = fixtures.Controls.show

    def test_small_install_2d_intro_no_browser_and_no_replay(self):
        bar = self.bar
        self.assertEqual(bar.current_topic, "Cinder")
        self.assertTrue(bar.entry.get().startswith("1 fly"))
        self.show()
        with patch("aurora_buddy_ink_bar.find_spec", return_value=None):
            bar.turbine_demo.invoke()
            self.assertIn("Playwright", bar.message.get())
            self.assertFalse(bar.playlist or bar.ink.used or bar.worker)
            bar.first_flight.invoke()
            self.assertTrue(bar.compact)
            for _ in range(83):
                self.clock += .25
                bar.draw()
                self.assertIsNone(bar.worker)
                if not bar.layer:
                    break
        self.assertIn("finished", bar.message.get())
        self.assertFalse(bar.ink.model or bar.playlist or bar.warm.get() or bar.layer)
        self.assertEqual(len(bar.ink.used), 16)
        self.show()
        bar.first_flight.invoke()
        self.assertFalse(bar.playlist)
        self.assertEqual(bar.issue("spark star 63 42 @gold"), "duplicate")

    def test_repeat_is_a_draft_only_after_clear_or_a_different_face(self):
        self.show()
        bar = self.bar
        for first, then in (("face wink", "face curious"), ("point 60 40", "clear")):
            for line in (first, then):
                bar.line.set(line)
                bar.apply()
            bar.line.set(first)
            delivered = bar.ink.link.delivered
            occupied = len(bar.ink.used)
            self.assertIn("Repeat", bar.fresh.cget("text"))
            bar.apply()
            self.assertIn("Duplicate", bar.message.get())
            bar.fresh.invoke()
            self.assertEqual(bar.ink.link.delivered, delivered)
            self.assertEqual(len(bar.ink.used), occupied)
            self.assertEqual(bar.fresh.cget("text"), "Fresh ID")
            bar.apply()
            self.assertEqual(len(bar.ink.used), occupied + 1)

    def test_demo_hide_before_finish_and_3d_failure_leave_clear_exit(self):
        bar = self.bar
        self.show()
        bar.first_flight.invoke()
        bar.draw()
        bar.hide()
        self.assertFalse(bar.playlist or bar.layer)
        self.show()
        self.assertEqual(bar.issue("hello fly 24 41 | Hi! I'm Cinder."), "duplicate")
        bar.warm.set(True)
        bar.configure_canvas()
        self.worker.failed = True
        bar.refresh()
        self.assertFalse(bar.warm.get() or bar.layer)
        self.assertIn("WebGL2", bar.message.get())
