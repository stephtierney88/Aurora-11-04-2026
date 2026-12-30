"""Offline flight, scene ownership, expiring markup and local gesture playback."""
from dataclasses import replace
import unittest

from aurora_avatar_gestures import Clip, GesturePose, flight_position
from aurora_avatar_scene import LandingPractice, rehearsal
from aurora_environment_events import Subscription


class LandingPracticeTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.lab = LandingPractice(clock=lambda:self.now)
        self.user = self.lab.human
        roles = self.lab.actors(self.user)
        self.coach = roles["coach"]
        self.anim = roles["animator"]
        self.addCleanup(self.lab.close,self.user)

    def step(self, amount, service=True):
        self.now += amount
        self.lab.advance(self.user, amount, manual=True)
        if service:
            self.lab.service(self.user)
        return self.lab.project(self.user)

    def approach(self, service=True):
        self.lab.start(self.user)
        return self.step(3.2, service)

    def test_headless_flight_rehearsal_is_bounded_and_deterministic(self):
        result = rehearsal()
        self.assertEqual(result, rehearsal())
        self.assertEqual((result["steps"],result["result"],result["gestures"]), (360,"landed",["point","celebrate"]))
        self.assertTrue(result["takeover_cleared"])
        coach, anim = result["listeners"]["coach"], result["listeners"]["animator"]
        self.assertEqual(coach["delivered"], 183)
        self.assertNotIn("position", anim["events"])
        self.assertNotIn("touchdown", anim["events"])
        self.assertNotIn("celebrate", coach["events"])
        self.assertEqual(anim["gaps"],0)

    def test_independent_projections_and_effect_lifetime(self):
        user = self.approach()
        self.assertEqual(user["gesture"],"point")
        self.assertEqual(user["marks"][0].caption, "Aim here")
        self.assertNotIn("avatar",self.lab.project(self.coach)["objects"])
        self.assertNotIn("diver",self.lab.project(self.anim)["objects"])
        self.assertIsNone(self.lab.project(self.anim)["progress"])
        self.assertIsNone(self.lab.project(self.anim)["phase"])
        self.now += .5
        self.assertGreater(self.lab.project(self.user)["pose"].reach,.95)
        self.now += 1.5
        frame = self.lab.project(self.user)
        self.assertFalse(frame["marks"])
        self.assertIsNone(frame["gesture"])
        self.assertEqual(self.lab.avatar.pose,"idle")
        result = self.step(2.8)
        self.assertEqual(result["phase"],"landed")
        self.assertEqual(result["gesture"],"celebrate")
        self.assertEqual(result["objects"]["diver"].position,result["objects"]["zone"].position)
        self.assertEqual(result["caption"],"Touchdown!")
        self.now += 2.2
        self.assertIsNone(self.lab.next_update(self.user))

    def test_late_landing_after_abort_cannot_fire(self):
        self.approach()
        self.step(2.8, False)
        _, offers = self.lab.receive(self.anim)
        self.assertEqual(offers[0].kind, "celebrate")
        self.lab.abort(self.user)
        self.assertFalse(self.lab.perform(self.anim, offers[0]))
        self.assertEqual(self.lab.phase,"aborted")
        self.assertIsNone(self.lab.project(self.user)["gesture"])
        self.assertIsNone(self.lab.next_update(self.user))

    def test_cue_offer_single_use_forgery_duplicate_and_clock(self):
        self.approach(False)
        _, offers = self.lab.receive(self.anim)
        cue, = offers
        self.assertFalse(self.lab.perform(self.anim,replace(cue)))
        self.assertFalse(self.lab.perform(self.coach,cue))
        self.assertTrue(self.lab.perform(self.anim,cue))
        self.assertFalse(self.lab.perform(self.anim,cue))
        self.step(2.8,False)
        _, offers = self.lab.receive(self.anim)
        self.now += .5001
        self.assertFalse(self.lab.perform(self.anim,offers[0]))
        self.assertIsNone(self.lab.project(self.user)["gesture"])

    def test_slow_consumer_drops_delayed_events_and_never_replays_clip(self):
        self.approach(False)
        self.now += .51
        self.lab.service(self.user)
        self.assertFalse(self.lab.project(self.user)["marks"])
        self.assertIsNone(self.lab.project(self.user)["gesture"])
        self.step(2.8,False)
        self.lab.synchronize(self.anim)
        self.lab.service(self.user)
        self.assertIsNone(self.lab.project(self.user)["gesture"])

    def test_user_hide_drag_and_state_revision_cancel_older_cues(self):
        scene = self.lab
        self.approach(False)
        cue, = scene.receive(self.anim)[1]
        scene.set_visible(self.user,False)
        scene.set_visible(self.user,True)
        self.assertFalse(scene.perform(self.anim,cue))
        self.step(2.8,False)
        cue, = scene.receive(self.anim)[1]
        scene.avatar.set_pose("thinking")
        self.assertFalse(scene.perform(self.anim,cue))
        self.approach()
        drag = scene.capture(self.user,0,"avatar",scene.frame(self.user))
        self.assertEqual(scene.phase,"paused")
        self.assertIsNone(scene.project(self.user)["gesture"])
        self.assertEqual(scene.avatar.dragging,"avatar")
        with self.assertRaises(ValueError):
            scene.start(self.user)
        scene.move(self.user,drag,(.8,.35))
        scene.drop(self.user,"move",drag)
        self.assertIsNone(scene.avatar.dragging)
        self.assertEqual(scene.project(self.user)["objects"]["avatar"].position,(.8,.35))

    def test_hide_cancels_drag_and_retained_display(self):
        scene = self.lab
        drag = scene.capture(self.user,0,"avatar",scene.frame(self.user))
        scene.set_visible(self.user,False)
        scene.start(self.user)
        self.step(3.8)
        scene.set_visible(self.user,True)
        self.assertIsNone(scene.project(self.user)["gesture"])
        with self.assertRaises(ValueError):
            scene.drop(self.user,"stale",drag)
        with self.assertRaises(ValueError):
            scene.capture(self.anim,1,"avatar",scene.frame(self.anim))

    def test_muting_roles_filters_independently_and_suppresses_queued_work(self):
        scene = self.lab
        scene.mute(self.user,self.coach)
        self.assertFalse(self.approach()["marks"])
        self.assertEqual(scene.project(self.user)["gesture"],"point")
        scene.mute(self.user,self.anim)
        self.assertIsNone(self.step(2.8)["gesture"])
        scene.mute(self.user,self.anim,False)
        self.assertTrue(scene.describe(self.anim)["needs_sync"])
        scene.synchronize(self.anim)
        scene.service(self.user)
        self.assertIsNone(scene.project(self.user)["gesture"])

    def test_personalized_interest_celebration_only(self):
        self.lab.listen(self.anim, Subscription(interests=frozenset((("cues","celebrate"),))))
        self.lab.synchronize(self.anim)
        self.assertIsNone(self.approach()["gesture"])
        self.assertEqual(self.step(2.8)["gesture"],"celebrate")

    def test_operator_takeover_revokes_old_sessions_and_all_presentation(self):
        s = self.lab
        self.approach()
        s.mark(self.user,"ring",target="zone")
        s.takeover(self.user)
        self.assertEqual(s.phase,"aborted")
        self.assertEqual(s.actors(self.user), {"human":self.user})
        self.assertIsNone(s.next_update(self.user))
        self.assertFalse(s.project(self.user)["marks"])
        with self.assertRaises(ValueError):
            s.project(self.anim)
        with self.assertRaises(ValueError):
            s.start(self.user)
        s.resume(self.user)
        s.connect_roles(self.user)
        self.assertNotEqual(s.actors(self.user)["animator"].origin,self.anim.origin)
        self.assertEqual(self.approach()["gesture"],"point")

    def test_mark_view_coordinates_private_stale_when_resized_or_moving(self):
        s = self.lab
        initial = s.frame(self.user)
        mark = s.mark(self.user,"arrow",viewport_point=(.4,.2),frame=initial)
        self.assertEqual(s.project(self.user)["marks"],(mark,))
        self.assertFalse(s.project(self.coach)["marks"])
        s.resized(self.user)
        self.assertFalse(s.project(self.user)["marks"])
        with self.assertRaises(ValueError):
            s.mark(self.user,"ring",viewport_point=(.1,.2),frame=initial)
        s.start(self.user)
        previous = s.frame(self.user)
        s.mark(self.user,"ring",viewport_point=(.8,.2),frame=previous)
        self.assertFalse(self.step(.1)["marks"])
        with self.assertRaises(ValueError):
            s.mark(self.user,"arrow",viewport_point=(.1,.1),frame=previous)

    def test_marks_follow_objects_disappear_on_delete_and_have_no_edit_effect(self):
        s = self.lab
        mark = s.mark(self.coach,"arrow",target="title",caption="Look")
        s.camera(self.user,(.4,.5),1.5)
        self.assertEqual(s.project(self.user)["marks"],(mark,))
        self.assertEqual(s.revision,0)
        s.apply(self.user,"move",s.bind(self.user,"position",target="title"),(.3,.2))
        self.assertEqual(s.project(self.user)["marks"],(mark,))
        s.apply(self.user,"delete",s.bind(self.user,"delete",target="banner"),None)
        self.assertFalse(s.project(self.user)["marks"])
        self.assertEqual(s.revision,2)

    def test_overlay_budget_and_expiry(self):
        s = self.lab
        for i in range(6):
            s.mark(self.user,"ring",target="zone",duration=1.5)
        self.assertEqual(s.next_update(self.user),1500)
        with self.assertRaises(ValueError):
            s.mark(self.user,"ring",target="zone")
        self.now += 1.5
        self.assertIsNone(s.next_update(self.user))
        for arg in ({"kind":"run"}, {"kind":"ring","duration":float("inf")},
                    {"kind":"arrow","caption":"x"*65}):
            with self.assertRaises(ValueError):
                s.mark(self.user,target="zone",**arg)

    def test_moving_goal_aborts_without_touchdown_or_billing(self):
        self.approach()
        s = self.lab
        pick = s.bind(self.user,"position",target="zone")
        with self.assertRaises(ValueError):
            s.apply(self.user,"wrong",pick,(.2,.1))
        s.apply(self.user,"valid",pick,(.3,.7))
        self.assertEqual(self.step(3.)["phase"],"aborted")
        self.assertIsNone(s.next_update(self.user))
        self.assertFalse(s.project(self.user)["marks"])
        self.assertIsNone(s.project(self.user)["gesture"])

    def test_reduced_motion_requires_manual_steps_and_uses_still_pose(self):
        self.lab.reduce_motion(self.user,True)
        self.lab.start(self.user)
        self.lab.advance(self.user,.2)
        self.assertEqual(self.lab.elapsed,0)
        pose = self.step(3.35)["pose"]
        self.assertEqual(pose.reach,1)
        self.assertEqual(pose.lift,0)
        self.now += .7
        self.assertEqual(self.lab.project(self.user)["pose"],pose)
        self.assertGreater(self.lab.next_update(self.user),1000)
        self.assertEqual(self.step(2.65)["caption"],"Touchdown!")

    def test_paused_time_and_invalid_steps(self):
        self.lab.start(self.user)
        self.lab.pause(self.user)
        self.lab.advance(self.user,.2)
        self.assertEqual(self.lab.elapsed,0)
        self.assertIsNone(self.lab.next_update(self.user))
        for n in (True, -1, 5, float("nan")):
            with self.assertRaises(ValueError):
                self.lab.advance(self.user,n)
        with self.assertRaises(ValueError):
            self.lab.start(self.anim)

    def test_keyframe_endpoints_and_motion_curve(self):
        clip = Clip("point",2.,"event",1,"origin",1)
        self.assertEqual(clip.sample(1.9),GesturePose())
        self.assertEqual(clip.sample(4.),GesturePose())
        self.assertGreater(clip.sample(2.24).reach,0)
        self.assertLess(clip.sample(2.24).reach,1)
        points = [flight_position(i/1000,(.34,.25),(.75,.82)) for i in range(1001)]
        self.assertEqual(points[0],(.34,.25))
        self.assertEqual(points[-1],(.75,.82))
        self.assertTrue(all(a[1]<b[1] for a,b in zip(points,points[1:])))
        self.assertTrue(all(abs(a[1]-b[1])<.002 for a,b in zip(points,points[1:])))
