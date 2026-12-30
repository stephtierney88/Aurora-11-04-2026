"""Version and scope races against the actual in-memory practice owner."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import threading
import unittest

from aurora_environment_canvas import PracticeCanvas


class PracticeEdits(unittest.TestCase):
    def setUp(self):
        self.now = 123.
        self.lab = PracticeCanvas(clock=lambda: self.now)
        self.u = self.lab.human
        self.a = self.lab.join(self.u, "coach")
        self.b = self.lab.join(self.u, "animator")
        self.addCleanup(self.lab.close, self.u)

    def obj(self, key, who=None):
        return self.lab.observe(who or self.u)["objects"][key]

    def edit(self, who, key, target, prop, value):
        return self.lab.apply(who, key, self.lab.bind(who, prop, target=target), value)

    def grab(self, who, target="title", pointer=0):
        return self.lab.capture(who, pointer, target, self.lab.frame(who))

    def test_picker_binds_target_even_when_both_selections_change(self):
        lab = self.lab
        lab.select(self.a, "title")
        binding = lab.bind(self.a, "paint")
        lab.select(self.b, "banner")
        lab.select(self.a, "zone")
        r = lab.apply(self.a, "intent", binding, "Rose")
        self.assertEqual(r.target, "title")
        self.assertEqual(self.obj("title").paint, "Rose")
        self.assertEqual(self.obj("banner").paint, "Sky")
        event, = lab.drain(self.b)
        self.assertEqual((event.reference, event.event_id), (r.number, r.event_id))
        self.assertFalse(lab.drain(self.a))
        self.assertEqual(lab.receipt(self.u, r.number), r)
        with self.assertRaises(ValueError):
            lab.receipt(self.b, r.number)

    def test_duplicate_and_conflicting_id_do_not_apply_again(self):
        lab = self.lab
        binding = lab.bind(self.a, "paint", target="title")
        r = lab.apply(self.a, "intent", binding, "Rose")
        self.edit(self.b, "intent", "title", "paint", "Mint")
        self.assertEqual(lab.apply(self.a, "intent", binding, "Rose"), replace(r, duplicate=True))
        with self.assertRaises(ValueError):
            lab.apply(self.a, "intent", binding, "Lilac")
        with self.assertRaises(ValueError):
            lab.apply(self.a, "intent", lab.bind(self.a, "paint", target="title"), "Rose")
        self.assertEqual((lab.revision,self.obj("title").paint), (2, "Mint"))

    def test_simultaneous_edits_serialize_and_duplicate_returns_one_effect(self):
        lab = self.lab
        barrier = threading.Barrier(3)
        def race(who, binding, color):
            barrier.wait(5)
            return lab.apply(who, "same", binding, color)
        one, two = [lab.bind(who, "paint", target="title") for who in (self.a, self.b)]
        with ThreadPoolExecutor(3) as pool:
            runs = [pool.submit(race, who, binding, color)
                    for who, binding, color in [(self.a,one,"Sky"), (self.a,one,"Sky"), (self.b,two,"Mint")]]
            outcomes = [f.result(timeout=8) for f in runs]
        self.assertEqual(sum(r.duplicate for r in outcomes), 1)
        self.assertCountEqual([r.status for r in outcomes if not r.duplicate], ["edited","conflict"])
        self.assertEqual(len(lab.drain(self.u)), 2)
        self.assertEqual(lab.revision, 1)

    def test_inverse_preserves_disjoint_work_and_tracks_actor(self):
        lab = self.lab
        label = lab.bind(self.b, "label", target="title")
        r = self.edit(self.a, "first", "title", "paint", "Amber")
        other = lab.apply(self.b, "second", label, "Hello")
        inverse, value = lab.inverse(self.a, r.number)
        with self.assertRaises(ValueError):
            lab.apply(self.a, "bad", inverse, "Rose")
        with self.assertRaises(ValueError):
            lab.inverse(self.b, r.number)
        undo = lab.apply(self.a, "inverse", inverse, value)
        self.assertEqual(other.status, "edited")
        self.assertEqual((undo.inverse_of, undo.status), (r.number, "edited"))
        self.assertEqual((self.obj("title").label,self.obj("title").paint), ("Hello","Ice"))

    def test_aba_and_undo_conflicts_never_erase_newer_value(self):
        lab = self.lab
        r = self.edit(self.a, "first", "title", "paint", "Rose")
        old = lab.bind(self.b, "paint", target="title")
        self.edit(self.b, "b", "title", "paint", "Amber")
        self.edit(self.b, "c", "title", "paint", "Rose")
        pair = lab.inverse(self.a, r.number)
        for who, key, args in ((self.a, "undo", pair), (self.b, "late", (old, "Sky"))):
            conflict = lab.apply(who, key, *args)
            self.assertEqual(conflict.status, "conflict")
            self.assertTrue(lab.apply(who, key, *args).duplicate)
        self.assertEqual(lab.revision, 3)
        self.assertEqual(self.obj("title").paint, "Rose")

    def test_deleting_group_checks_edits_below_parent(self):
        lab = self.lab
        stale = lab.bind(self.u, "delete", target="banner")
        self.edit(self.a, "rename", "title", "label", "A")
        self.assertEqual(lab.apply(self.u, "delete", stale, None).status, "conflict")
        self.assertEqual(self.obj("title").label, "A")

    def test_deletion_cancels_held_drag_and_frozen_picker(self):
        lab = self.lab
        old = lab.bind(self.b, "paint", target="title")
        lab.select(self.a, "title")
        lab.focus(self.a, "title", "Draft")
        drag = self.grab(self.a)
        lab.move(self.a, drag, (.4,.5))
        removed = self.edit(self.u, "remove", "banner", "delete", None)
        self.assertEqual(removed.status, "deleted")
        self.assertNotIn("title", lab.observe(self.u)["objects"])
        self.assertEqual(lab.previews(self.a), {})
        self.assertIsNone(lab.state(self.a).focus)
        self.assertEqual(lab.state(self.a).text, "Draft")
        self.assertIsNone(lab.state(self.a).selected)
        self.assertEqual([e.kind for e in lab.drain(self.b)], ["deleted", "cancelled"])
        with self.assertRaises(ValueError):
            lab.drop(self.a, "late", drag)
        self.assertEqual(lab.apply(self.b, "late", old, "Mint").status, "conflict")
        with self.assertRaises(ValueError):
            lab.inverse(self.u, removed.number)

    def test_multiple_pointers_capture_and_virtual_preview_never_leaks(self):
        lab = self.lab
        d = self.grab(self.a)
        self.grab(self.a, "banner", 1)
        self.grab(self.b, "avatar", 0)
        with self.assertRaises(ValueError):
            self.grab(self.b)
        with self.assertRaises(ValueError):
            self.edit(self.b, "race", "title", "position", (.9,.9))
        before = self.obj("title").position
        lab.move(self.a, d, (.4,.5))
        self.assertEqual(lab.previews(self.a)["title"], (.4,.5))
        self.assertNotIn("title", lab.previews(self.b))
        self.assertEqual(self.obj("title").position,before)
        result = lab.drop(self.a, "drop", d)
        self.assertEqual(result.status,"edited")
        self.assertEqual(lab.drop(self.a, "drop", d), replace(result, duplicate=True))
        self.assertEqual(self.obj("title").position,(.4,.5))
        self.assertFalse(lab.previews(self.b))
        self.assertFalse(lab.previews(self.a))
        self.assertCountEqual([e.kind for e in lab.drain(self.u)],["edited","released","cancelled","cancelled"])

    def test_stale_frames_transforms_expiry_and_cancel(self):
        lab = self.lab
        frame = lab.frame(self.a)
        with self.assertRaises(ValueError):
            lab.capture(self.b, 0, "title", frame)
        d = self.grab(self.a)
        lab.camera(self.a, (.5,.5), 2)
        with self.assertRaises(ValueError):
            lab.move(self.a, d, (.1,.1))
        with self.assertRaises(ValueError):
            lab.capture(self.a, 0, "title", frame)
        d = self.grab(self.a)
        self.now += 5
        with self.assertRaises(ValueError):
            lab.drop(self.a, "expired", d)
        d = self.grab(self.a)
        lab.cancel(self.a, d)
        with self.assertRaises(ValueError):
            lab.drop(self.a, "cancelled", d)
        self.assertEqual(lab.revision, 0)
        self.assertEqual([e.kind for e in lab.drain(self.u)], ["cancelled"]*3)

    def test_ownership_revoke_mute_and_stale_preview(self):
        lab = self.lab
        pick = lab.bind(self.b, "paint", target="title")
        d = self.grab(self.b)
        lab.mute(self.u,self.b)
        self.assertFalse(lab.previews(self.b))
        lab.mute(self.u,self.b,False)
        lab.synchronize(self.b)
        with self.assertRaises(ValueError):
            lab.apply(self.b, "stale", pick, "Rose")
        with self.assertRaises(ValueError):
            lab.drop(self.b, "stale", d)
        lab.takeover(self.u)
        lab.resume(self.u)
        other = lab.join(self.u, "animator")
        with self.assertRaises(ValueError):
            lab.apply(other, "stale", pick, "Rose")

    def test_disallowed_targets_invalid_values_and_rebuilt_pickers(self):
        lab = self.lab
        self.assertNotIn("diver",lab.observe(self.b)["objects"])
        self.assertNotIn("avatar",lab.observe(self.a)["objects"])
        for who, prop, target in ((self.b,"paint","zone"),(self.u,"label","diver"),
                                  (self.a,"delete","banner"),(self.u,"exec","scene")):
            with self.assertRaises(ValueError):
                lab.bind(who, prop, target=target)
        binding = lab.bind(self.a, "paint", target="title")
        with self.assertRaises(ValueError):
            lab.apply(self.a, "invalid", replace(binding), "Amber")
        for value in ("red","file.gif",None):
            with self.assertRaises(ValueError):
                lab.apply(self.a, "invalid", binding, value)
        with self.assertRaises(ValueError):
            self.edit(self.a, "value", "title", "label", "x"*49)
        self.assertEqual(lab.revision, 0)

    def test_journal_and_receipt_limits_fail_before_side_effects(self):
        for budget in (dict(receipts=2),dict(depth=2,retained=2)):
            lab = PracticeCanvas(**budget)
            self.addCleanup(lab.close,lab.human)
            h = lab.human
            first = lab.bind(h,"paint",target="title")
            lab.apply(h,"one",first,"Mint")
            lab.apply(h,"two",lab.bind(h,"paint",target="title"),"Rose")
            with self.assertRaises(ValueError):
                lab.apply(h,"three",lab.bind(h,"paint",target="title"),"Sky")
            self.assertEqual(lab.revision,2)
            self.assertTrue(lab.apply(h,"one",first,"Mint").duplicate)
            lab.takeover(h)
            self.assertTrue(lab.describe(h)["operator_only"])

    def test_wrap_of_picker_cache_fails_closed_but_preserves_duplicate_evidence(self):
        lab = self.lab
        first = lab.bind(self.a,"paint",target="title")
        lab.apply(self.a,"a",first,"Rose")
        stale = lab.bind(self.a,"paint",target="title")
        for _ in range(32):
            lab.bind(self.a,"paint",target="zone")
        with self.assertRaises(ValueError):
            lab.apply(self.a,"b",stale,"Mint")
        self.assertTrue(lab.apply(self.a,"a",first,"Rose").duplicate)
