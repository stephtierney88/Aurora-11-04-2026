"""Two-gear property links, independent kinematics and the shared input ledger."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction
import io
import json
import math
from types import SimpleNamespace
from unittest import TestCase

from aurora_buddy_gear_render import format_rate, outline
from aurora_buddy_gears import GearDial
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_live_ink import LiveInk
from aurora_buddy_properties import Property, PropertyLinks
from aurora_buddy_scene_file import remap
from aurora_buddy_scene_player import blank
from tests import test_buddy_live_ink as fixtures


class PropertyTests(TestCase):
    def setUp(self):
        self.a, self.b, self.c = (Property((1, "session", side, 1), side + ".rpm", "rpm")
                                  for side in "abc")

    def test_signed_ratio_chain_in_reverse_insertion_order_and_branch(self):
        a, b, c = self.a, self.b, self.c
        d = replace(c, name="d.rpm", owner=(1, "session", "d", 1))
        links = PropertyLinks().connect(b, c, Fraction(-7, 13)).connect(a, b, Fraction(-5, 7))
        links = links.connect(a, d, Fraction(1, 3))
        self.assertEqual(links.resolve({a: 19}, (a, b, c, d)),
                         {a: 19, b: Fraction(-95, 7), c: Fraction(95, 13), d: Fraction(19, 3)})
        with self.assertRaisesRegex(ValueError, "cycle"):
            links.connect(c, a, Fraction(1))
        with self.assertRaisesRegex(ValueError, "driver"):
            links.connect(d, b, Fraction(2))

    def test_invalid_connections_do_not_mutate_the_graph(self):
        a, b = self.a, self.b
        graph = PropertyLinks()
        for target in (a, replace(b, unit="degrees"), replace(b, writable=False)):
            with self.assertRaises(ValueError):
                graph.connect(a, target, Fraction(-1))
        with self.assertRaises(ValueError):
            graph.connect(a, b, -.5)
        self.assertEqual(graph.edges, ())

    def test_retire_and_recreate_never_inherits_a_link(self):
        a, b = self.a, self.b
        linked = PropertyLinks().connect(a, b, Fraction(-1, 2))
        replacement = replace(b, owner=(*b.owner[:-1], 9))
        with self.assertRaisesRegex(ValueError, "available"):
            linked.resolve({a: 24}, [a, replacement])
        with self.assertRaises(ValueError):
            linked.unlink(a, replacement)
        with self.assertRaisesRegex(ValueError, "missing"):
            linked.resolve({}, [a, b])
        with self.assertRaisesRegex(ValueError, "driver"):
            linked.resolve({a: 24, b: 3}, [a, b])
        free = linked.retire(b.owner)
        self.assertEqual(free.resolve({a: 24, replacement: 8}, [a, replacement]), {a: 24, replacement: 8})
        self.assertEqual(linked.unlink(a, b), free)
        self.assertEqual(linked.retire(a.owner), free)


class GearTests(TestCase):
    def setUp(self):
        self.now = 10.
        self.ink = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.ink.close)
        self.ink.show(1280, 720)
        self.now += .01

    def send(self, *lines):
        for line in lines:
            self.assertEqual(self.ink.submit(line), "accepted", line)

    def reject(self, *lines):
        old, receipts = self.ink.dial, dict(self.ink.used)
        for line in lines:
            with self.assertRaises(ValueError, msg=line):
                self.ink.submit(line)
            self.assertIs(self.ink.dial, old)
            self.assertEqual(receipts, self.ink.used)

    def status(self):
        return self.ink.cue_status()["dial"]

    def test_defaults_and_exact_non_integer_gain_in_status(self):
        self.send("g dial gears")
        self.assertEqual(self.ink.dial.rates(), {"a": 24, "b": -12})
        self.assertEqual(self.ink.submit("g dial gears 20 40 +024"), "duplicate")
        self.send("s dial g@1 teeth 23 37")
        self.assertEqual(self.ink.dial.rates()["b"], Fraction(-552, 37))
        status = self.status()
        self.assertEqual(status["ref"], "g@2")
        self.assertEqual(status["link"], dict(source="a.rpm", target="b.rpm", unit="rpm",
                                                numerator=-23, denominator=37))
        self.assertAlmostEqual(status["gears"]["b"]["rpm"], -552 / 37)
        self.assertEqual(format_rate(self.ink.dial.rates()["b"]), "−14.92")

    def test_tooth_phase_and_contact_speed_over_every_allowed_pair(self):
        for a in range(18, 49):
            for b in range(18, 49):
                pair = GearDial.open("g", 1, ((a, b), 77), 0.)
                rates = pair.rates()
                self.assertEqual(a*rates["a"] + b*rates["b"], 0)
                for at in (0., .221, 1.49):
                    angles = pair.sample(at)[1]
                    phase = (a*angles["a"] + b*angles["b"] - (b-1)*180 + 180) % 360 - 180
                    self.assertAlmostEqual(phase, 0., places=7)

    def test_outline_has_one_crown_and_gap_per_tooth(self):
        for teeth in range(18, 49):
            profile = list(outline(teeth))
            radii = [math.hypot(x, y) for x, y in profile]
            self.assertAlmostEqual(min(radii), teeth/2-1.25)
            self.assertAlmostEqual(max(radii), teeth/2+1)
            self.assertEqual(sum(v > teeth/2 >= radii[i-1] for i, v in enumerate(radii)), teeth)

    def test_direction_reversal_and_zero_keep_both_angles_continuous(self):
        self.send("g dial gears 32 24 60")
        self.now += .25
        before = self.ink.dial.sample(self.now)
        self.send("e dial g@1 rate -60")
        self.assertEqual(before, self.ink.dial.sample(self.now))
        self.assertEqual(self.ink.dial.rates(), {"a": -60, "b": 80})
        self.now += .25
        self.send("f dial g@2 rate 0")
        after = self.ink.dial.sample(self.now)[1]
        self.assertAlmostEqual(after["a"], 0.)
        self.now += 17
        self.assertEqual(after, self.ink.dial.sample(self.now)[1])
        self.assertEqual(self.ink.dial.rates(), {"a": 0, "b": 0})

    def test_pause_ratio_change_preserves_driver_and_reindexes_the_follower(self):
        self.send("g dial gears")
        self.now += .75
        self.send("p dial g@1 pause")
        before = self.ink.dial.sample(self.now)[1]
        self.now += 40
        self.send("t dial g@2 teeth 40 20")
        after = self.ink.dial.sample(self.now)[1]
        self.assertEqual(before["a"], after["a"])
        self.assertLessEqual(abs((before["b"]-after["b"]+180) % 360-180), 180/20)
        self.assertEqual(self.ink.dial.rates()["b"], -48)
        self.send("r dial g@3 play")
        self.now += .125
        self.assertAlmostEqual(self.ink.dial.sample(self.now)[1]["b"], (after["b"]-36) % 360)
        self.send("s dial g@4 reset")
        self.assertEqual(self.ink.dial.rates()["b"], -12)

    def test_unlink_holds_follower_then_manual_reverse_link(self):
        self.send("g dial gears")
        self.now += 1.5
        before = self.ink.dial.sample(self.now)[1]
        self.send("s dial g@1 unlink")
        self.assertEqual(before, self.ink.dial.sample(self.now)[1])
        self.now += 1.
        angles = self.ink.dial.sample(self.now)[1]
        self.assertNotEqual(angles["a"], before["a"])
        self.assertEqual(angles["b"], before["b"])
        self.assertIsNone(self.status()["link"])
        self.send("q dial g@2 select b", "r dial g@3 rate -17")
        self.assertEqual(self.ink.dial.rates(), {"a": 24, "b": -17})
        self.send("l dial g@4 link b.rpm a.rpm")
        self.assertEqual(self.ink.dial.rates(), {"a": 34, "b": -17})
        self.assertEqual(self.ink.dial.selected, "b")
        self.assertEqual(self.ink.submit("s dial g@1 unlink"), "duplicate")
        self.assertIsNotNone(self.ink.dial.link)

    def test_invalid_ranges_units_cycles_and_double_writers_leave_receipts_alone(self):
        self.reject("g dial gears -20", "g dial gears 17 24", "g dial gears 20 49",
                    "g dial gears 20 20 0.5", "g dial gears 20 20 -121", "g dial gears | text")
        self.send("g dial gears")
        self.reject("b dial g@1 teeth 0 30", "b dial g@1 teeth 36 36 36",
                    "b dial g@1 link a.rpm b.rpm", "b dial g@1 select b",
                    "b dial g@1 link a.rpm a.rpm", "b dial g@1 link b.rpm a.rpm")
        self.send("b dial g@1 unlink")
        self.reject("c dial g@2 link a.teeth b.rpm", "c dial g@2 link a.angle b.rpm",
                    "c dial g@2 link a.rpm b.angle", "c dial g@2 link a.teeth b.teeth",
                    "c dial g@2 link invalid b.rpm", "c dial g@2 link b.rpm b.rpm",
                    "c dial g@2 unlink", "c dial g@2 restore b")
        self.send("c dial g@2 link b.rpm a.rpm")

    def test_drop_and_restore_retire_references_and_never_relink_by_name(self):
        self.send("g dial gears")
        first = self.status()["gears"]["a"]["instance"]
        self.send("u dial g@1 drop a")
        self.assertEqual(self.ink.dial.rates(), {"b": 0})
        self.assertNotIn("a", self.status()["gears"])
        self.reject("v dial g@2 link a.rpm b.rpm", "v dial g@2 select a", "v dial g@2 drop b")
        self.send("v dial g@2 reset")
        self.assertNotIn("a", self.status()["gears"])
        self.send("z dial g@3 restore a")
        self.assertNotEqual(self.status()["gears"]["a"]["instance"], first)
        self.assertIsNone(self.status()["link"])
        self.reject("old dial g@1 link a.rpm b.rpm")
        self.assertEqual(self.ink.submit("u dial g@1 drop a"), "duplicate")
        self.send("s dial g@4 link b.rpm a.rpm", "t dial g@5 drop a")
        self.assertEqual(self.ink.dial.rates(), {"b": 24})

    def test_preview_steady_mode_and_rendered_loss(self):
        q = self.ink
        self.send("g dial gears 20 40")
        paint = InkPainter((1280, 720))
        q.board.reduced = True
        first = paint.paint(q, changes_only=True).tobytes()
        self.now += 4
        self.assertIsNone(paint.paint(q, changes_only=True))
        q.dial_preview = -32
        self.assertEqual(q.dial.rates(-32), {"a": -32, "b": 16})
        self.assertNotEqual(paint.paint(q, changes_only=True).tobytes(), first)
        self.assertEqual(self.status()["gears"]["b"]["rpm"], -12)
        self.send("m dial g@1 drop b")
        self.assertIsNone(q.dial_preview)
        self.assertNotEqual(paint.paint(q).tobytes(), first)
        self.send("x dial g@2 dismiss")
        self.assertFalse(paint.paint(q).getpixel((640, 200))[3])

    def test_clear_generation_scene_and_model_takeover(self):
        q = self.ink
        self.send("g dial gears")
        self.assertFalse(blank(q))
        with self.assertRaises(ValueError):
            remap("a dial gears", "r", {})
        self.send("b clear")
        self.assertIsNone(q.dial)
        self.send("c dial gears", "d sketch")
        self.assertIsNone(q.dial)
        self.reject("e dial c@1 unlink", "e dial gears")
        self.send("e off", "f dial gears")
        q.link.generation += 1
        q.tick()
        self.assertIsNone(q.dial)
        self.assertEqual(q.submit("g dial gears"), "duplicate")
        self.reject("x dial f@1 rate 5")
        self.send("x dial orbit")
        self.reject("i dial x@1 select a", "i dial x@1 restore b", "i dial x@1 unlink")

    def test_auto_and_headless_retries_include_the_exact_target_revision(self):
        draft = prepare_entry("dial gears", self.ink.used, automatic=True)
        self.send(draft.line)
        self.assertEqual(prepare_entry("dial gears 20 40 24", self.ink.used, automatic=True).cmd.key, "1")
        rows = [dict(at=t, line=line) for t, line in enumerate(
            ("g dial gears", "r dial g@1 rate -33", "r dial g@1 rate -33", "p dial g@2 pause"))]
        report = rehearse(io.BytesIO(b"\n".join(json.dumps(row).encode() for row in rows)))
        self.assertEqual((report["accepted"], report["duplicates"]), (3, 1))
        self.assertEqual(report["dial"]["ref"], "g@3")
        self.assertEqual(report["dial"]["gears"]["b"]["rpm"], 16.5)
        self.assertTrue(report["dial"]["paused"])


class GearControls(TestCase):
    setUp = fixtures.Controls.setUp

    def open(self):
        fixtures.Controls.show(self)
        self.layer.controller = 41
        self.layer.user.GetForegroundWindow.return_value = 41
        panel = self.bar.dial_panel
        panel.gears_button.invoke()
        self.root.update_idletasks()
        self.assertTrue(panel.gear_row.winfo_ismapped())
        return panel

    def test_hold_many_moves_release_then_swap_and_relink(self):
        p = self.open()
        q = self.bar.ink
        event = SimpleNamespace(x=p.pad, y=4)
        p.press(event)
        for n in range(32):
            p.motion(SimpleNamespace(x=n*7))
        self.assertEqual(q.dial.rpm, 24)
        self.assertEqual(len(q.used), 1)
        p.release(event)
        p.release(event)
        self.assertEqual(len(q.used), 2)
        self.assertEqual(q.dial.rates(), {"a": -120, "b": 60})
        self.bar.toggle_size()
        p.gear_actions["swap"].invoke()
        self.assertEqual(q.dial.rates(), {"a": -120, "b": 240})
        p.gear_actions["link"].invoke()
        self.assertIsNone(q.dial.link)
        p.gear_actions["swap"].invoke()
        p.key(SimpleNamespace(keysym="Right", state=1))
        self.assertEqual(q.dial.rates(), {"a": -120, "b": 10})
        p.gear_actions["link"].invoke()
        self.assertEqual(q.dial.rates(), {"a": -5, "b": 10})
        p.buttons["dismiss"].invoke()
        self.assertIsNone(q.dial)
        self.assertFalse(p.gear_row.winfo_manager())
        self.assertEqual(len(q.used), 8)

    def test_loss_focus_and_intervening_edit_cancel_drag(self):
        p = self.open()
        q = self.bar.ink
        event = SimpleNamespace(x=p.pad, y=4)
        p.press(event)
        self.layer.user.GetForegroundWindow.return_value = 9
        p.sync()
        self.layer.user.GetForegroundWindow.return_value = 41
        p.release(event)
        self.assertEqual(len(q.used), 1)
        p.press(event)
        self.bar.issue("x dial 1@1 drop a")
        p.release(event)
        self.assertEqual(q.dial.rates(), {"b": 0})
        self.assertEqual(len(q.used), 2)
        p.gear_actions["link"].invoke()
        self.assertIsNone(q.dial.link)
        self.assertIn("a", q.dial.rates())
        p.press(event)
        self.bar.clear()
        p.release(event)
        self.assertFalse(p.gear_row.winfo_manager())
        self.assertEqual(len(q.used), 3)

    def test_limits_and_prior_dials_share_the_bar(self):
        p = self.open()
        q = self.bar.ink
        self.bar.issue("t dial 1@1 teeth 18 48")
        for key in ("a-", "b+"):
            self.assertEqual(str(p.gear_actions[key]["state"]), "disabled")
            p.gear_actions[key].invoke()
        self.assertEqual(len(q.used), 2)
        p.gear_actions["a+"].invoke()
        self.assertEqual(q.dial.a.teeth, 19)
        p.buttons["dismiss"].invoke()
        p.start.invoke()
        self.assertFalse(p.gear_row.winfo_manager())
        self.assertEqual(q.dial.kind, "orbit")
        self.bar.hide()
        self.assertIsNone(q.dial)
        self.assertFalse(p.frame.winfo_manager())

    def test_press_cannot_activate_the_opposite_command_on_release(self):
        panel = self.open()
        self.root.update()
        q = self.bar.ink
        button = panel.gear_actions["link"]

        def mouse(event):
            button.event_generate(event, x=15, y=5)
            self.root.update()

        mouse("<Enter>")
        mouse("<ButtonPress-1>")
        self.assertEqual(self.bar.issue("z dial 1@1 unlink"), "accepted")
        self.root.update()
        self.assertEqual(button["text"], "Link A → B")
        mouse("<ButtonRelease-1>")
        self.assertIsNone(q.dial.link)
        self.assertEqual(q.dial.ref, "1@2")
        self.assertEqual(len(q.used), 2)
        mouse("<Enter>")
        mouse("<ButtonPress-1>")
        mouse("<ButtonRelease-1>")
        self.assertIsNotNone(q.dial.link)
        self.assertEqual(q.dial.ref, "1@3")
        self.assertEqual(len(q.used), 3)
