"""Private input and personalized event delivery in a disposable scene."""
from dataclasses import replace
import unittest

from aurora_environment_events import EventStream, Subscription, MOTION
from aurora_environment_sessions import SceneSessions, ViewHandle


class VirtualViews(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.lab = SceneSessions(clock=lambda: self.now, depth=3)
        self.user = self.lab.human
        self.coach = self.lab.join(self.user, "coach")
        self.anim = self.lab.join(self.user, "animator")
        self.addCleanup(self.lab.close, self.user)

    def emit(self, source="scene", kind="edited", target="title", **kw):
        return self.lab._publish(self.now, source, kind, target, self.lab.revision, **kw)

    def move(self, number):
        return self.emit("flight", "position", "diver", position=(.4, .7), sample=number)

    def test_private_case_focus_caret_composition_and_clipboard(self):
        scene, a, b = self.lab, self.coach, self.anim
        scene.focus(a, "title")
        scene.focus(b, "banner")
        scene.hold(a, frozenset(("shift",)))
        scene.type_text(a, "abc")
        scene.type_text(b, "abc")
        scene.text_range(a, 1, 3)
        scene.type_text(a, action="copy")
        scene.type_text(b, action="paste")
        scene.type_text(b, "海", action="compose")
        self.assertEqual(scene.state(a).text, "ABC")
        self.assertEqual(scene.state(a).clipboard, "BC")
        self.assertEqual(scene.state(a).composition, "")
        self.assertEqual(scene.state(b).text, "abc")
        self.assertEqual(scene.state(b).clipboard, "")
        self.assertEqual(scene.state(b).selection, (3, 3))
        scene.type_text(b, action="commit")
        self.assertEqual(scene.state(b).text, "abc海")
        self.assertEqual(scene.state(b).selection, (4, 4))
        self.assertEqual(scene.state(a).selection, (1, 3))
        self.assertEqual(scene.state(self.user).text, "")

    def test_two_views_same_profile_do_not_share_state(self):
        scene, a = self.lab, self.coach
        twin = scene.join(self.user, "coach")
        scene.select(a, "title")
        scene.select(a, "banner", hover=True)
        scene.controls(a, tool="text", menu="zoom", modal="paint")
        scene.camera(a, (.2, .8), 2)
        self.assertEqual(scene.state(twin), scene.state(self.user))
        self.assertNotEqual(scene.frame(a), scene.frame(twin))
        self.assertEqual(scene.state(a).modal, "paint")
        self.assertEqual(scene.state(a).hover, "banner")
        self.assertEqual(scene.state(a).camera, (.2, .8, 2))

    def test_limited_capacity_and_no_fabricated_handles(self):
        for i in range(5):
            self.lab.join(self.user, "coach")
        with self.assertRaises(ValueError):
            self.lab.join(self.user, "coach")
        with self.assertRaises(ValueError):
            self.lab.state(replace(self.user))
        for forged in (self.coach, ViewHandle(self.lab.epoch, self.user.origin, "human")):
            with self.assertRaises(ValueError):
                self.lab.takeover(forged)
        with self.assertRaises(ValueError):
            self.lab.join(self.user, "human")

    def test_close_takeover_revoke_and_clean_reconnect(self):
        scene, a = self.lab, self.coach
        scene.hold(a, frozenset(("shift",)))
        scene.focus(a, "title", "Private")
        scene.revoke(self.user, self.anim)
        with self.assertRaises(ValueError):
            scene.drain(self.anim)
        scene.takeover(self.user)
        scene.takeover(self.user)
        with self.assertRaises(ValueError):
            scene.join(self.user, "coach")
        with self.assertRaises(ValueError):
            scene.state(a)
        scene.resume(self.user)
        other = scene.join(self.user, "coach")
        self.assertEqual(scene.state(other).text, "")
        self.assertFalse(scene.state(other).modifiers)
        self.assertNotEqual(other.origin, a.origin)
        scene.close(self.user)
        with self.assertRaises(ValueError):
            scene.synchronize(other)
        self.assertEqual(scene._views, {})
        self.assertEqual(scene._events.listeners, {})

    def test_invalid_inputs_are_inert(self):
        scene, a = self.lab, self.coach
        scene.focus(a, "title", "OK")
        before = scene.state(a)
        for action, args in ((scene.type_text, ("x"*513,)), (scene.type_text, ("path\n",)),
                             (scene.camera, ((.1, float("nan")), 1)), (scene.camera, ((.5, .5), True)),
                             (scene.select, ("avatar",)), (scene.focus, ("diver",)),
                             (scene.hold, (frozenset(("win",)),)), (scene.text_range, (0, 4))):
            with self.subTest(action=action.__name__), self.assertRaises(ValueError):
                action(a, *args)
            self.assertEqual(scene.state(a), before)

    def test_no_cross_role_telemetry_and_no_text_payload(self):
        self.move(1)
        self.emit("cues", "point", "zone")
        self.emit("scene", "edited", "avatar", reference=12)
        self.emit("scene", "edited", "diver", reference=13)
        self.assertEqual([e.kind for e in self.lab.drain(self.coach)], ["position", "edited"])
        self.assertEqual([e.kind for e in self.lab.drain(self.anim)], ["point", "edited"])
        self.assertNotIn("flight", str(self.lab.describe(self.anim)["interests"]))
        with self.assertRaises(TypeError):
            self.emit(text="private secret")
        with self.assertRaises(ValueError):
            self.emit(reference="private")

    def test_source_actor_origin_target_and_self_echo(self):
        scene = self.lab
        twin = scene.join(self.user, "coach", watch=Subscription(
            interests=frozenset((("scene","edited"),)), actors=frozenset(("coach",)),
            targets=frozenset(("title",)), origins=frozenset((self.coach.origin,))))
        for who, target in ((self.coach, "title"), (self.coach, "zone"), (self.anim, "title")):
            self.emit(target=target, actor=who.role, origin=who.origin)
        self.assertEqual([e.origin for e in scene.drain(twin)], [self.coach.origin])
        self.assertEqual([e.origin for e in scene.drain(self.coach)], [self.anim.origin])
        self.assertFalse(scene.drain(twin))

    def test_burst_coalesces_newest_and_expiration(self):
        for i in range(1, 1001):
            last = self.move(i)
        self.assertIsNone(self.move(2))
        stats = self.lab.describe(self.coach)
        self.assertEqual((stats["peak"], stats["coalesced"], stats["out_of_order"]), (1,999,1))
        self.assertEqual(self.lab.drain(self.coach), (last,))
        self.move(1001)
        self.assertFalse(self.lab.drain(self.coach))
        self.now = .040
        self.assertEqual(len(self.lab.drain(self.coach)), 1)
        self.move(1002)
        self.now += .251
        self.assertFalse(self.lab.drain(self.coach))
        self.assertEqual(self.lab.describe(self.coach)["dropped"], 1)
        self.assertFalse(self.lab.drain(self.anim))

    def test_terminal_supersedes_motion(self):
        self.move(1)
        event = self.emit("flight", "abort", "diver")
        self.assertEqual(self.lab.drain(self.coach), (event,))
        self.assertEqual(self.lab.describe(self.coach)["queued"], 0)

    def test_full_queue_drops_motion_before_ordered_edit(self):
        events = [self.emit(), self.emit()]
        self.move(1)
        events.append(self.emit())
        self.assertEqual(self.lab.drain(self.coach), tuple(events))
        self.assertEqual(self.lab.describe(self.coach)["dropped"], 1)

    def test_recover_gap_in_pages_at_most_once(self):
        scene, a = self.lab, self.coach
        seen = self.emit()
        self.assertEqual(scene.drain(a), (seen,))
        scene.hold(a, frozenset(("shift",)))
        expected = [self.emit(reference=n+1) for n in range(7)]
        self.assertFalse(scene.state(a).modifiers)
        with self.assertRaises(ValueError):
            scene.select(a, "zone")
        with self.assertRaises(ValueError):
            scene.drain(a)
        first = scene.synchronize(a)
        self.assertTrue(first["more"])
        self.assertEqual(len(first["events"]), 3)
        self.assertEqual(first["snapshot"]["frame"].surface, scene.epoch)
        expected.append(self.emit())
        self.emit("cues", "point", "zone")
        second = scene.synchronize(a)
        third = scene.synchronize(a)
        self.assertTrue(second["more"])
        self.assertFalse(third["more"])
        self.assertEqual(first["events"]+second["events"]+third["events"], tuple(expected))
        self.assertFalse(scene.drain(a))
        self.assertFalse(scene.synchronize(a)["events"])
        scene.select(a, "zone")

    def test_mute_and_filter_change_fence_preexisting_access(self):
        scene, a = self.lab, self.coach
        self.emit()
        scene.mute(self.user, a)
        self.emit()
        self.assertFalse(scene.drain(a))
        with self.assertRaises(ValueError):
            scene.select(a, "title")
        with self.assertRaises(ValueError):
            scene.mute(a, a, False)
        with self.assertRaises(ValueError):
            scene.synchronize(a)
        scene.mute(self.user, a, False)
        self.assertFalse(scene.synchronize(a)["events"])
        self.emit()
        scene.listen(a, Subscription(interests=frozenset((MOTION,)), hz=60))
        self.assertFalse(scene.synchronize(a)["events"])
        self.emit()
        self.assertEqual(scene.describe(a)["hz"], 30)
        move = self.move(1)
        self.assertEqual(scene.drain(a), (move,))

    def test_closed_event_schema_and_bounds(self):
        with self.assertRaises(ValueError):
            Subscription(interests=frozenset((("model", "wake"),)))
        with self.assertRaises(ValueError):
            Subscription(hz=True)
        with self.assertRaises(ValueError):
            Subscription(actors={"human"})
        stream = EventStream("bounded", depth=2, retained=2)
        for _ in range(2):
            stream.publish(0., "scene", "edited", "zone", 1)
        with self.assertRaises(ValueError):
            stream.publish(0., "scene", "edited", "zone", 2)
        self.assertEqual(len(stream.journal), 2)

    def test_backward_clock_fails_closed(self):
        self.lab.drain(self.user)
        self.now = -1
        with self.assertRaises(ValueError):
            self.lab.drain(self.user)
