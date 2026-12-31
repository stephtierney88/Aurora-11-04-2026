"""Temporary controls use the real Live Ink ledger. No screen capture or live provider."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from unittest import TestCase

from aurora_buddy_dial_render import dial_box
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_live_ink import LiveInk
from aurora_buddy_motion3d import Sample
from aurora_buddy_scene_file import remap
from aurora_buddy_scene_player import blank
from aurora_buddy_scene_snapshot import snapshot
from aurora_buddy_water import mesh_centers, mesh_layout
from tests import test_buddy_live_ink as fixtures


class SpeedDial(TestCase):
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
        before = dict(self.ink.used)
        dial, model = self.ink.dial, self.ink.model
        for line in lines:
            with self.assertRaises(ValueError, msg=line):
                self.ink.submit(line)
            self.assertIs(self.ink.dial, dial)
            self.assertIs(self.ink.model, model)
            self.assertEqual(self.ink.used, before)

    def test_untrusted_values_and_stale_revisions(self):
        self.reject("1 dial", "1 dial orbit 121", "1 dial orbit -121", "1 dial orbit 4.2",
                    "1 dial orbit NaN", "1 dial orbit 12 more", "1 dial orbit | no",
                    "1 dial 2@1 reset", "1 dial orbit@0 pause", "1 dial orbit@01 dismiss")
        self.send("one dial orbit 0", "two dial one@1 rate -120")
        self.reject("one dial orbit 2", "wait dial one@1 rate 4", "x dial one@2 rate 121",
                    "x dial one@2 rate 1.1", "three dial one@2 pause now", "x dial orbit")
        self.assertEqual(self.ink.dial.rpm, -120)

    def test_one_receipt_survives_dismiss_new_target_and_rearm(self):
        self.send("a dial orbit", "b dial a@1 rate +8", "c dial a@2 dismiss")
        self.assertNotIn("dial", self.ink.cue_status())
        self.send("d dial orbit")
        for line in ("a dial orbit 12", "b dial a@1 rate 008", "c dial a@2 dismiss"):
            self.assertEqual(self.ink.submit(line), "duplicate")
        self.reject("e dial a@1 rate 8", "b dial a@1 rate 30")
        self.assertEqual(self.ink.dial.ref, "d@1")
        self.ink.hide()
        self.ink.show(1280, 720)
        self.assertEqual(self.ink.submit("d dial orbit"), "duplicate")
        self.assertIsNone(self.ink.dial)
        self.assertEqual(len(self.ink.used), 4)

    def test_simulation_preserves_phase_on_reverse_pause_and_reset(self):
        self.send("t dial orbit 30")
        self.now += .25
        self.send("r dial t@1 rate -30")
        self.assertEqual(self.ink.dial.sample(self.now), (.25, 45.))
        self.now += .25
        self.assertEqual(list(self.ink.dial.trace(.5)), [(0., 45.), (45., 0.)])
        self.send("s dial t@2 pause")
        self.now += 20
        status = self.ink.cue_status()["dial"]
        self.assertEqual((status["simulated_s"], status["angle_deg"], status["forecast_deg"]),
                         (.5, 0., 315.))
        self.send("m dial t@3 rate 60", "p dial t@4 play")
        self.now += .5
        self.assertEqual(self.ink.dial.sample(self.now), (1., 180.))
        self.send("q dial t@5 reset")
        self.assertEqual(self.ink.dial.sample(self.now), (0., 0.))
        self.assertEqual(self.ink.dial.rpm, 30)
        self.assertFalse(self.ink.dial.paused)

    def test_auto_retry_uses_the_same_digest_and_explicit_numbering_is_preserved(self):
        for text in ("dial orbit", "dial orbit 12", "dial orbit +012"):
            draft = prepare_entry(text, self.ink.used, automatic=True)
            self.assertEqual(draft.cmd.key, "1")
            self.ink.submit(draft.line)
        self.assertEqual(len(self.ink.used), 1)
        self.reject("dial orbit")
        self.send("dial arrow 60 40", "2 dial 1@1 dismiss")
        self.assertEqual(self.ink.submit("dial arrow 60 40"), "duplicate")
        self.assertIn("dial", self.ink.groups)

    def test_timeline_does_not_store_frames_or_grow_without_limit(self):
        self.send("a dial orbit -60")
        for i in range(1, 100):
            self.now += .002
            self.send(f"r{i} dial a@{i} rate {i}")
        self.assertLessEqual(len(self.ink.dial.segments), 64)
        self.now += 10
        self.send("p dial a@100 pause")
        self.assertEqual(len(self.ink.dial.segments), 2)
        self.assertEqual(self.ink.cue_status()["dial"]["history_s"], .5)

    def test_overlay_preserves_existing_marks_through_dismissal(self):
        paint = InkPainter((1280, 720))
        self.send("m frame 2 2 14 12")
        before = self.ink.mark_status()
        self.send("t dial orbit")
        self.now += 1.2
        image = paint.paint(self.ink)
        self.assertTrue(image.getpixel((640, 200))[3])
        committed = image.tobytes()
        self.ink.dial_preview = -30
        self.assertNotEqual(committed, paint.paint(self.ink).tobytes())
        self.assertEqual(self.ink.dial.rpm, 12)
        self.send("u dial t@1 dismiss")
        self.assertFalse(paint.paint(self.ink).getpixel((640, 200))[3])
        self.assertEqual(self.ink.mark_status(), before)
        self.assertIsNone(self.ink.dial_preview)

    def test_no_live_dial_replay_or_capture(self):
        self.send("a dial orbit")
        self.assertFalse(blank(self.ink))
        with self.assertRaises(ValueError):
            remap("a dial orbit", "new", {})
        with self.assertRaises(ValueError):
            snapshot(self.ink, [], model=True)
        self.send("b clear")
        self.assertIsNone(self.ink.dial)
        self.send("c region 10 10 40 40")
        self.reject("d dial orbit")
        self.send("d screen", "e dial orbit", "f turbine")
        self.assertIsNone(self.ink.dial)
        self.reject("g dial e@1 reset", "g dial orbit")
        self.assertEqual(self.ink.model.kind, "turbine")

    def test_steady_freezes_animation_including_prediction(self):
        self.send("a dial orbit 20")
        self.ink.board.reduced = True
        paint = InkPainter((960, 540))
        first = paint.paint(self.ink, changes_only=True).tobytes()
        self.now += 5
        self.assertIsNone(paint.paint(self.ink, changes_only=True))
        self.assertEqual(first, paint.paint(self.ink).tobytes())
        self.assertEqual(self.ink.cue_status()["dial"]["angle_deg"], 0.)

    def test_geometry_avoids_the_controller_and_fits_small_displays(self):
        for size in ((640, 360), (1280, 720), (3840, 2160), (800, 1200), (1920, 600)):
            w, h = size
            occupied = (0, int(h*.72), w, h)
            for kind in ("orbit", "rotor"):
                (a, b, c, d), _ = dial_box(size, kind, [occupied])
                self.assertTrue(0 <= a < c <= w and 0 <= b < d <= occupied[1])
        initial, _ = dial_box((1280, 720), "orbit")
        moved, _ = dial_box((1280, 720), "orbit", [initial])
        self.assertNotEqual(initial, moved)

    def test_headless_and_shared_status(self):
        rows = [dict(at=0, line="a dial orbit 30"), dict(at=.5, line="b dial a@1 rate -24"),
                dict(at=.6, line="b dial a@1 rate -24"), dict(at=1)]
        result = rehearse(io.BytesIO(b"\n".join(json.dumps(row).encode() for row in rows)))
        self.assertEqual((result["accepted"], result["duplicates"]), (2, 1))
        self.assertEqual(result["dial"]["ref"], "a@2")
        self.assertAlmostEqual(result["dial"]["angle_deg"], 18.)
        self.assertAlmostEqual(result["dial"]["forecast_deg"], 342.)
        self.assertFalse(result["recording"] or result["projected"])

    def mesh(self):
        data = {"meshes": [{"layer": "pin", "vertices": [-1, -1, 0, 1.5, 0, 0, 0, 1, 1]}]}
        self.ink.mesh_parts = ("pin",)
        self.ink.mesh_centers, self.ink.mesh_origin = mesh_layout(data, self.ink.mesh_parts)
        self.assertEqual(self.ink.mesh_centers, mesh_centers(data, self.ink.mesh_parts))

    def test_rotor_tracks_real_origin_and_rate_across_reversal(self):
        self.mesh()
        pivot = self.ink.mesh_origin
        self.assertNotEqual(pivot, (0., 0., 0.))
        self.send("f dial rotor")
        self.assertEqual(self.ink.links.parts, {"pin": "f.pin"})
        self.now += .625
        before = Sample(self.ink.model, self.now).frame("pin")
        for u, v in zip(before.point(pivot), pivot):
            self.assertAlmostEqual(u, v)
        self.assertAlmostEqual(before.rows[1][0], 1.)
        self.send("g dial f@1 rate 72")
        self.assertEqual(self.ink.links.parts, {"pin": "f.pin"})
        self.assertEqual(Sample(self.ink.model, self.now).frame("pin"), before)
        self.now += .625
        self.send("h dial f@2 pause")
        self.now += 3
        self.assertAlmostEqual(Sample(self.ink.model, self.now).frame("pin").rows[0][0], 1.)
        self.send("i dial f@3 dismiss")
        self.assertIsNone(self.ink.model)
        self.assertFalse(self.ink.links.parts)

    def test_rotor_requires_reviewed_single_layer_and_bounded_pivot(self):
        self.reject("a dial rotor")
        self.mesh()
        self.ink.mesh_parts = ("pin", "body")
        self.reject("a dial rotor -30")
        self.ink.mesh_parts = ("pin",)
        self.ink.mesh_origin = (-500., 0., 0.)
        self.reject("a dial rotor")

    def test_loading_time_is_excluded_and_existing_part_controls_keep_priority(self):
        self.mesh()
        self.send("f dial rotor -72")
        self.ink.warming = self.now
        self.now += 3
        self.assertEqual(self.ink.cue_status()["dial"]["angle_deg"], 0)
        self.ink.ready()
        self.assertEqual(self.ink.cue_status()["dial"]["angle_deg"], 0)
        self.now += .25
        self.assertEqual(self.ink.cue_status()["dial"]["angle_deg"], 252.)
        self.send("m motor f.pin z 84")
        self.reject("x dial f@1 dismiss")
        self.assertEqual(self.ink.model.joints[0].speed, 84)
        self.assertEqual(self.ink.submit("f dial rotor -72"), "duplicate")
        self.assertIsNone(self.ink.dial)

    def test_generation_and_hide_retire_preview_and_model(self):
        self.mesh()
        self.send("a dial rotor")
        self.ink.dial_preview = 120
        self.ink.link.generation += 1
        self.ink.tick()
        self.assertIsNone(self.ink.model)
        self.assertIsNone(self.ink.dial_preview)
        self.reject("b dial a@1 pause")


class LocalSlider(TestCase):
    setUp = fixtures.Controls.setUp

    def open(self):
        bar = self.bar
        fixtures.Controls.show(self)
        self.layer.controller = 41
        self.layer.user.GetForegroundWindow.return_value = 41
        self.panel = bar.dial_panel
        self.panel.start.invoke()
        self.root.update_idletasks()
        self.assertTrue(self.panel.frame.winfo_ismapped())
        self.event = SimpleNamespace(x=self.panel.pad, y=4)

    def test_drag_preview_commits_once_and_repeated_release_does_nothing(self):
        self.open()
        ink = self.bar.ink
        panel = self.panel
        owner = ink.dial
        panel.press(self.event)
        for n in range(100):
            panel.motion(SimpleNamespace(x=n*20))
        self.assertEqual(ink.dial_preview, 120)
        self.assertIs(ink.dial, owner)
        self.assertEqual(len(ink.used), 1)
        panel.release(self.event)
        panel.release(self.event)
        self.assertEqual(ink.dial.rpm, -120)
        self.assertEqual(ink.dial.ref, "1@2")
        self.assertIsNone(ink.dial_preview)
        self.assertEqual(len(ink.used), 2)

    def test_focus_loss_or_release_outside_cancels_without_replaying(self):
        self.open()
        self.panel.press(self.event)
        self.layer.user.GetForegroundWindow.return_value = 42
        self.panel.sync()
        self.layer.user.GetForegroundWindow.return_value = 41
        self.panel.release(self.event)
        self.panel.press(self.event)
        self.panel.release(SimpleNamespace(x=100, y=-1))
        self.assertIsNone(self.bar.ink.dial_preview)
        self.assertEqual(len(self.bar.ink.used), 1)

    def test_intervening_edit_and_replacement_cancel_old_gesture(self):
        self.open()
        panel = self.panel
        panel.press(self.event)
        owner = panel.shown
        self.bar.issue("a dial 1@1 rate 32")
        panel.release(self.event)
        self.assertEqual(panel.shown.rpm, 32)
        panel.press(self.event)
        self.bar.issue("b dial 1@2 dismiss")
        self.bar.issue("c dial orbit")
        panel.send(owner, "reset")
        panel.release(self.event)
        self.assertEqual(panel.shown.ref, "c@1")
        self.assertEqual(len(self.bar.ink.used), 4)

    def test_keyboard_controls_and_dismissal_in_compact(self):
        self.open()
        panel = self.panel
        self.bar.toggle_size()
        self.root.update_idletasks()
        self.assertTrue(panel.rail.winfo_ismapped())
        panel.key(SimpleNamespace(keysym="Left", state=1))
        self.assertEqual(panel.shown.rpm, 2)
        panel.key(SimpleNamespace(keysym="space", state=0))
        self.assertTrue(panel.shown.paused)
        panel.buttons["reset"].invoke()
        self.assertFalse(panel.shown.paused)
        self.assertEqual(panel.shown.rpm, 12)
        panel.buttons["dismiss"].invoke()
        self.assertIsNone(self.bar.ink.dial)
        self.assertFalse(panel.frame.winfo_manager())
        self.assertEqual(len(self.bar.ink.used), 5)

    def test_clear_hide_and_deadline_ignore_late_release(self):
        self.open()
        panel = self.panel
        for action in (self.bar.clear, self.bar.hide):
            panel.press(self.event)
            action()
            panel.release(self.event)
            self.assertIsNone(self.bar.ink.dial)
            self.assertIsNone(self.bar.ink.dial_preview)
            self.assertFalse(panel.frame.winfo_manager())
            if not self.bar.layer:
                fixtures.Controls.show(self)
            panel.start.invoke()
        self.assertEqual(len(self.bar.ink.used), 3)
        panel.press(self.event)
        self.clock = self.bar.end
        panel.release(self.event)
        self.assertTrue(self.bar.done)
        self.assertIsNone(self.bar.layer)
        self.assertEqual(len(self.bar.ink.used), 3)

    def test_receipt_limit_keeps_local_dismissal_available(self):
        self.open()
        for i in range(319):
            self.bar.ink.used["reserved" + str(i)] = b"reserved"
        self.panel.buttons["dismiss"].invoke()
        self.assertIsNone(self.bar.ink.dial)
        self.assertEqual(len(self.bar.ink.used), 320)
        self.assertEqual(self.bar.issue("1 dial orbit"), "duplicate")
