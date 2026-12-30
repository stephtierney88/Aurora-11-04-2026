"""Guarded ST1 cases. Only owned objects, synthetic coordinates and a transparent Tk fixture."""

from __future__ import annotations

import contextlib
from dataclasses import replace
import io
import math
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from aurora_buddy_card import COUNT, FPS, HEIGHT, HIDE, RETIRE, SHOW, WIDTH, Take, TestCard
from aurora_buddy_recording import Recorder
from aurora_buddy_tracking import TrackingPractice
from aurora_buddy_targets import (
    CoordinateMap,
    Element,
    Identity,
    MAX_OBJECTS,
    MAX_VIEWS,
    Rect,
    Snapshot,
    TargetLost,
    TargetRegistry,
)
from aurora_little_buddy import main

CLIENT = Rect(0, 0, WIDTH, HEIGHT)
OUTPUT = Rect(0, 0, 1280, 720)
MAPPING = CoordinateMap("client", "practice", CLIENT, Rect(160, 90, 1120, 630), OUTPUT)
BUTTON = Element("review", "button", "item:1", Rect(676, 238, 866, 318))


class Coordinates(unittest.TestCase):
    def test_project_and_reverse_signed_origins_and_asymmetric_scale(self):
        mapping = CoordinateMap(
            "logical",
            "primary",
            Rect(40, 10, 440, 210),
            Rect(-1500, 75, -900, 575),
            Rect(-1600, -50, -800, 950),
        )
        self.assertEqual(mapping.project(240, 110), (-1200, 325))
        self.assertEqual(mapping.point(240, 110), (500, 375))
        self.assertEqual(mapping.bounds(Rect(40, 10, 440, 210)), (mapping.placement, (125, 125, 875, 625)))
        for point in ((40, 10), (440, 210), (132.25, 49.75)):
            self.assertEqual(mapping.unproject(*mapping.project(*point)), point)
        self.assertRaises(TargetLost, mapping.unproject, -1599, 300)
        self.assertRaises(TargetLost, mapping.point, 39, 11)

    def test_viewport_crop_and_unrepresentable_bounds_never_clamp(self):
        m = replace(MAPPING, placement=Rect(-34, 40, 926, 580))
        self.assertRaises(TargetLost, m.bounds, Rect(10, 200, 100, 260))
        self.assertRaises(TargetLost, m.bounds, Rect(500, 30, 500.01, 31))
        self.assertRaises(TargetLost, m.bounds, Rect(900, 200, 961, 300))
        self.assertEqual(m.project(34, 0), (0, 40))
        for args in (
            (True, 0, 1, 1),
            (1, 0, 1, 2),
            (1, 2, 3, 1),
            (0, 0, float("nan"), 200),
            (0, 0, 1, float("inf")),
        ):
            self.assertRaises(ValueError, Rect, *args)
        self.assertRaises(ValueError, replace, m, surface="desktop")


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.now = 12.0
        self.registry = TargetRegistry(clock=lambda: self.now)
        self.view = self.registry.open("aurora.native", "buddy", "practice")
        self.key = Identity(self.view, "button", "review")
        self.frame = Snapshot(self.view, 1, self.now, MAPPING, (BUTTON,), True)
        self.assertEqual(self.registry.publish(self.frame), "accepted")
        self.binding = self.registry.acquire(self.key, 1)

    def test_same_words_do_not_select_by_name_or_switch_views(self):
        other = self.registry.open("aurora.native", "chat", "title")
        heading = replace(BUTTON, role="heading")
        self.registry.publish(replace(self.frame, view=other, elements=(heading,)))
        self.assertRaises(TargetLost, self.registry.read, Identity(other, "button", "review"))
        self.assertRaises(TargetLost, self.registry.read, Identity(self.view, "heading", "review"))
        self.assertEqual(self.binding.current().identity, self.key)
        self.registry.publish(
            replace(self.frame, revision=2, elements=(heading, replace(BUTTON, object_id="preview")))
        )
        self.assertRaises(TargetLost, self.binding.current)
        self.assertEqual(self.registry.read(Identity(other, "heading", "review")).identity.view, other)

    def test_duplicate_cannot_renew_and_conflict_cannot_move(self):
        self.now += 0.4
        self.assertEqual(self.registry.publish(self.frame), "duplicate")
        for bad in (dict(elements=()), dict(foreground=False), dict(sampled_at=self.now)):
            self.assertRaisesRegex(
                ValueError, "Conflicting", self.registry.publish, replace(self.frame, **bad)
            )
        self.assertEqual(self.binding.current(), self.binding.acquired)
        self.now += 0.1
        self.assertRaises(TargetLost, self.binding.current)
        self.assertRaises(TargetLost, self.registry.publish, replace(self.frame, revision=2))
        self.registry.publish(replace(self.frame, revision=2, sampled_at=self.now))
        self.assertRaises(TargetLost, self.binding.current)
        self.assertEqual(self.registry.acquire(self.key, 2).current().since, 2)

    def test_order_freshness_and_stale_selection(self):
        self.now += 0.1
        self.registry.publish(replace(self.frame, revision=2, sampled_at=self.now))
        for row in (
            self.frame,
            replace(self.frame, revision=3),
            replace(self.frame, revision=3, sampled_at=self.now + 1),
        ):
            self.assertRaises(ValueError, self.registry.publish, row)
        self.assertRaises(TargetLost, self.registry.acquire, self.key, 1)
        self.assertEqual(self.binding.current().revision, 2)
        self.assertEqual(self.binding.current().since, 1)

    def test_intervening_loss_even_if_restored_before_next_read(self):
        rev = 1
        for change in (
            dict(elements=()),
            dict(elements=(BUTTON, BUTTON)),
            dict(foreground=False),
            dict(elements=(replace(BUTTON, visible=False),)),
            dict(elements=(replace(BUTTON, obscured=True),)),
            dict(elements=(replace(BUTTON, instance="item:2"),)),
            dict(elements=(replace(BUTTON, bounds=Rect(-1, 0, 2, 2)),)),
            dict(mapping=replace(MAPPING, surface="primary")),
            dict(mapping=replace(MAPPING, space="other")),
            dict(mapping=replace(MAPPING, output=Rect(0, 0, 2000, 1000))),
        ):
            with self.subTest(change=change):
                prior = self.registry.acquire(self.key, rev)
                self.registry.publish(replace(self.frame, revision=rev + 1, **change))
                rev += 2
                self.registry.publish(replace(self.frame, revision=rev))
                self.assertRaises(TargetLost, prior.current)
        prior = self.registry.acquire(self.key, rev)
        self.registry.publish(replace(self.frame, revision=rev + 2))
        self.assertRaises(TargetLost, prior.current)

    def test_moving_client_and_zoom_preserve_continuous_instance(self):
        mapping = replace(MAPPING, placement=Rect(0, 0, 1200, 675))
        self.registry.publish(replace(self.frame, revision=2, mapping=mapping))
        row = self.binding.current()
        self.assertEqual(row.since, 1)
        self.assertEqual((row.projected, row.normalized), mapping.bounds(BUTTON.bounds))
        self.assertNotEqual(row.normalized, self.binding.acquired.normalized)
        self.assertEqual(row.evidence()["placement"], mapping.placement.xyxy)

    def test_primary_view_switch_releases_old_guide_and_late_view_cannot_take_over(self):
        first = replace(self.frame, revision=2, mapping=replace(MAPPING, surface="primary"))
        self.registry.publish(first)
        bound = self.registry.acquire(self.key, 2)
        other = self.registry.open("fixture", "other", "chat")
        self.now += 0.1
        second = replace(
            first, view=other, revision=1, sampled_at=self.now, elements=(replace(BUTTON, role="heading"),)
        )
        self.registry.publish(second)
        self.assertRaisesRegex(TargetLost, "inactive", bound.current)
        self.assertEqual(self.registry.publish(first), "duplicate")
        self.assertRaises(TargetLost, self.registry.publish, replace(first, revision=3))
        self.registry.close(other)
        self.registry.publish(replace(first, revision=3, sampled_at=self.now))
        self.assertRaises(TargetLost, bound.current)
        self.assertEqual(self.registry.acquire(self.key, 3).current().since, 3)

    def test_session_limits_and_restart_fence(self):
        self.assertRaises(ValueError, self.registry.open, "aurora.native", "buddy", "practice")
        self.registry.close(self.view)
        fresh = self.registry.open("aurora.native", "buddy", "practice")
        self.assertNotEqual(fresh.generation, self.view.generation)
        self.registry.publish(replace(self.frame, view=fresh))
        self.registry.close(self.view)
        self.assertRaises(TargetLost, self.registry.publish, self.frame)
        self.assertRaises(TargetLost, self.binding.current)
        self.assertEqual(self.registry.read(replace(self.key, view=fresh)).revision, 1)
        for i in range(MAX_VIEWS - 1):
            self.registry.open("a", "b", str(i))
        self.assertRaises(ValueError, self.registry.open, "a", "b", "overflow")
        for bad in (
            dict(revision=True),
            dict(revision=-1),
            dict(elements=[BUTTON]),
            dict(elements=(BUTTON,) * (MAX_OBJECTS + 1)),
            dict(sampled_at=float("nan")),
            dict(foreground=1),
        ):
            self.assertRaises(ValueError, replace, self.frame, **bad)
        self.assertRaises(ValueError, TargetRegistry, ttl=0)
        self.assertRaises(ValueError, replace, BUTTON, object_id="Review / title")


class BoundGuides(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        clock = lambda: self.now
        self.take = t = Take((160, 90), (1280, 720), None, clock=clock, wall=clock, practice=True)
        self.addCleanup(t.close)
        self.link = t.link
        self.board = t.board
        self.board.draw("box", (10, 10, 70, 90))
        self.ink = self.board.ink
        for i in range(SHOW + 1):
            self.now += 1 / FPS
            t.advance(i)
        self.selection = t.registry.acquire(t.target, SHOW + 1)
        self.frame = Snapshot(
            t.view, SHOW + 1, self.now, t.mapping, (replace(BUTTON, instance="script"),), True
        )
        self.guide = self.board.suggestions[0]

    def offer(self, key, *args):
        self.link.submit(dict(id=key, visual=list(args)))
        return self.link.advance()[0]["decision"]

    def assert_released(self):
        status = self.link.status()
        self.assertFalse(status["targets"])
        self.assertFalse(status["smart_arrows"])
        self.assertIsNone(status["watching"])
        self.assertNotIn("button", status["revisions"])
        self.assertEqual(self.board.ink, self.ink)

    def test_map_changes_charge_no_cues_and_do_not_extend_mark(self):
        t = self.take
        before = self.link.status()
        self.assertTrue(t.duplicate)
        for i in range(SHOW + 1, RETIRE):
            self.now += 1 / FPS
            t.advance(i)
        status = self.link.status()
        button = self.board.suggestions[0]
        self.assertEqual(button.key, self.guide.key)
        self.assertEqual(button.expires, self.guide.expires)
        self.assertGreater(button.revision, self.guide.revision)
        self.assertEqual(status["delivered"], before["delivered"] + 1)  # one emote
        self.assertEqual(status["targets"]["button"]["revision"], RETIRE)
        self.assertFalse(status["display_confirmed"])
        self.assertEqual(status["dropped"], 0)
        snap = self.link.snapshot()
        self.assertEqual(self.board.consume(snap["visual_cues"]), 0)
        t.advance(RETIRE - 1)
        self.assertEqual(self.link.status(), status)
        self.assertRaises(ValueError, t.advance, 0)
        self.assertRaises(ValueError, self.link.submit, dict(id="button", visual=["pin", 10, 20]))
        self.assertFalse(self.link.pending)

    def test_loss_clears_dependents_but_keeps_fixed_ink_independent_path_and_reservations(self):
        self.assertEqual(self.offer("spare", "pin", 100, 150), "accepted")
        self.link.submit(dict(id="later", visual=["look_at", "button@1"], after_ms=100))
        self.take.registry.publish(replace(self.frame, elements=(), revision=SHOW + 2))
        self.take.registry.publish(replace(self.frame, revision=SHOW + 3))
        self.assert_released()
        status = self.link.status()
        self.assertEqual(status["movement"], "figure8")
        self.assertEqual(status["revisions"], {"spare": 1})
        self.assertIn("again", status["target_notice"])
        self.now += 0.15
        self.assertNotEqual(self.link.advance()[0]["decision"], "accepted")
        self.assertEqual(
            self.link.submit(dict(id="later", visual=["look_at", "button@1"], after_ms=100))[0]["decision"],
            "duplicate",
        )
        self.assert_released()

    def test_only_admitted_matching_shape_can_bind_and_source_owns_its_position(self):
        self.assertRaises(
            ValueError, self.link.submit, dict(id="extra", visual=["pin", 12, 30], target="review")
        )
        self.assertRaises(
            ValueError, self.link.submit, dict(id="extra", visual=["bind_target", "button@1"])
        )
        self.assertRaises(ValueError, self.link.bind_target, "button@1", self.selection)
        self.assertEqual(
            self.offer("extra", "shape", dict(kind="box", points=[10, 10, 100, 100])), "accepted"
        )
        self.assertRaises(ValueError, self.link.bind_target, "extra@1", self.selection)
        self.assertNotEqual(
            self.offer("reposition", "revise", "button", 1, dict(points=[20, 20, 110, 110])), "accepted"
        )
        self.assertEqual(self.offer("newstyle", "revise", "button", 1, dict(color="Gold")), "accepted")
        self.assertEqual(self.link.status()["targets"]["button"]["mark_revision"], 2)
        self.assertNotEqual(self.offer("old", "dismiss", "button@1"), "accepted")
        self.assertEqual(self.offer("fresh", "dismiss", "button@2"), "accepted")
        self.assert_released()
        self.assertEqual(self.link.status()["revisions"], {"extra": 1})

    def test_old_binding_or_surfaces_cannot_cross_operator_restart(self):
        prior = self.link.generation
        self.now += 0.05
        self.link.arm()
        self.now += 0.05
        self.assert_released()
        self.assertRaises(
            ValueError, self.link.submit, dict(id="stale", visual=["pin", 20, 70]), generation=prior
        )
        self.assertEqual(
            self.offer("new", "shape", dict(kind="corners", points=list(self.guide.points))), "accepted"
        )
        self.assertRaises(ValueError, self.link.bind_target, "new@1", self.selection)
        self.take.registry.publish(replace(self.frame, revision=SHOW + 2, sampled_at=self.now))
        binding = self.take.registry.acquire(self.take.target, SHOW + 2)
        for ref in ("new", "new@2"):
            self.assertRaises(ValueError, self.link.bind_target, ref, binding)
        self.assertRaises(
            ValueError,
            self.board.bind_target,
            "new@1",
            binding,
            surface="primary",
            viewport=self.link.viewport,
        )
        self.assertRaises(
            ValueError, self.board.bind_target, "new@1", binding, surface="practice", viewport=(640, 360)
        )
        self.link.bind_target("new@1", binding)
        self.assertIn("new", self.link.status()["targets"])
        self.link.change_surface(True)
        self.assert_released()
        self.link.close()
        self.assertRaises(ValueError, self.link.bind_target, "new@1", binding)

    def test_user_takeover_and_late_samples(self):
        self.board.place(180, 230)
        self.take.registry.publish(replace(self.frame, revision=SHOW + 2))
        self.assert_released()
        self.assertIsNone(self.link.status()["movement"])
        self.assertEqual(self.board.avatar_at, (180, 230))

    def test_display_resize_ends_native_binding(self):
        self.link.viewport = (1180, 720)
        self.assert_released()
        self.assertIn("Viewport", self.link.status()["target_notice"])

    def test_drag_releases_and_stale_sample_does_not_reappear(self):
        self.board.dragging = True
        self.assert_released()
        self.board.dragging = False
        self.take.registry.publish(replace(self.frame, revision=SHOW + 2))
        self.assert_released()

    def test_ttl_expires_without_a_new_frame(self):
        self.now += 0.5
        self.assert_released()
        self.assertIn("expired", self.link.status()["target_notice"])

    def test_original_guide_expiry_even_with_fresh_samples(self):
        rev = SHOW + 1
        while self.now < self.guide.expires:
            self.now += 0.25
            rev += 1
            self.take.registry.publish(replace(self.frame, revision=rev, sampled_at=self.now))
            self.link.status()
        self.assert_released()
        self.assertFalse(self.board.suggestions)


class NativeCard(unittest.TestCase):
    def setUp(self):
        try:
            root = self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Needs a Tk display: {error}")
        self.addCleanup(root.destroy)
        root.withdraw()
        root.attributes("-alpha", 0)
        self.now = 4000.0

    def open_card(self):
        card = self.card = TestCard(self.root, self.root.quit)
        clock = lambda: self.now
        t = self.take = Take((160, 90), (1280, 720), None, clock=clock, wall=clock, card=card)
        self.addCleanup(t.close)
        for i in range(SHOW + 1):
            self.step(i)
        return t

    def step(self, i):
        self.now = 4000.0 + i / FPS
        self.card.update(i)
        self.take.advance(i)
        return self.take.link.status()

    def test_native_positions_override_script_for_gaze_arrow_corners_and_receipt(self):
        t = self.open_card()
        self.card.canvas.move("review", -61, 15)
        for i in range(SHOW + 1, SHOW + 5):
            status = self.step(i)
        row = status["targets"]["button"]
        self.assertEqual(row["source"], "aurora.native")
        self.assertEqual(row["source_bounds"], (615, 253, 805, 333))
        self.assertEqual(row["display_bounds"], (775, 343, 965, 423))
        self.assertEqual(row["normalized"], (605, 476, 754, 588))
        self.assertEqual(row["mark_revision"], 2)
        corners, arrow = t.board.suggestions
        self.assertEqual(corners.points, row["normalized"])
        self.assertEqual(arrow.points, corners.points)
        _, _, tip_x, tip_y = status["smart_arrows"]["guide"]["points"]
        self.assertLess(tip_x, 605)
        self.assertAlmostEqual(tip_y, 532, delta=1)
        (x, y), pose = t.board.character_frame(t.screen)
        self.assertTrue(pose.pointing)
        expected = round(math.degrees(math.atan2((y - 532) * 720, (679.5 - x) * 1280))) % 360
        self.assertEqual(pose.gaze, expected)
        row["instance"] = "tampered"
        self.assertNotEqual(t.link.status()["targets"]["button"]["instance"], "tampered")

    def test_recreated_same_label_at_same_point_never_inherits(self):
        t = self.open_card()
        self.card.canvas.delete("review")
        self.card.button(676, "Review", "#2266ee", "#ffffff", review=True)
        self.assertRaises(TargetLost, self.step, SHOW + 1)
        self.assertFalse(t.link.status()["targets"])
        self.assertFalse(t.board.suggestions)
        self.assertIsNone(t.board.motion.watch)
        self.assertRaises(TargetLost, t.registry.read, t.target)

    def test_hidden_missing_duplicated_or_relabeled_items(self):
        card = TestCard(self.root, self.root.quit)
        c = card.canvas
        ids = c.find_withtag("review")

        def seen():
            return [obj.object_id for obj in card.elements()]

        c.itemconfigure(ids[0], state="hidden")
        self.assertEqual(seen(), ["preview"])
        c.itemconfigure(ids[0], state="normal")
        c.itemconfigure(ids[-1], text="Preview")
        self.assertEqual(seen(), ["preview"])
        c.itemconfigure(ids[-1], text="Review")
        c.addtag_withtag("review", card.tag)
        self.assertEqual(seen(), ["preview"])
        c.dtag(card.tag, "review")
        self.assertEqual(seen(), ["preview", "review"])
        c.delete(ids[-1])
        self.assertEqual(seen(), ["preview"])

    def test_whole_native_pass_and_shutdown(self):
        t = self.open_card()
        seen = set()
        for i in range(SHOW + 1, COUNT):
            status = self.step(i)
            if i < HIDE:
                row = status["targets"]["button"]
                seen.add((row["generation"], row["instance"]))
                self.assertEqual(row["revision"], i + 1)
                self.assertEqual(row["mark_revision"], t.version)
                self.assertEqual("guide" in status["smart_arrows"], i < RETIRE)
            else:
                self.assertFalse(status["listening"] or status["targets"] or status["pending"])
        self.assertEqual(len(seen), 1)
        self.assertTrue(t.duplicate)
        self.assertEqual((t.version, t.link.delivered, t.link.dropped), (62, 8, 0))
        self.assertRaises(TargetLost, t.registry.read, t.target)

    def test_inactive_source_releases_already_visible_arrow(self):
        t = self.open_card()
        self.assertRaisesRegex(TargetLost, "inactive", t.advance, SHOW + 1, foreground=False)
        self.assertFalse(t.board.suggestions)
        self.assertFalse(t.link.status()["watching"])

    def practice(self):
        clock = lambda: self.now
        app = TrackingPractice(self.root, clock=clock, wall=clock)
        self.addCleanup(app.stop)
        self.root.deiconify()
        self.root.update()
        app.foreground = Mock(return_value=True)
        app.start_button.invoke()
        return app

    def advance_practice(self, app, i):
        self.root.after_cancel(app.timer)
        self.now = app.started + i / FPS
        app.tick()

    def test_cover_loss_manual_restart_stop_and_focus_exit(self):
        app = self.practice()
        self.assertIsNotNone(app.take)
        original = app.take
        app.start()
        self.assertIs(app.take, original)
        for i in range(1, SHOW + 1):
            self.advance_practice(app, i)
        self.assertTrue(app.canvas.find_withtag("ink"))
        app.cover_button.invoke()
        self.advance_practice(app, SHOW + 1)
        self.assertIn("covered", app.state["text"])
        self.assertIsNone(app.take)
        self.assertIsNone(app.timer)
        self.assertFalse(app.canvas.find_withtag("ink"))
        self.assertTrue(original.link.closed)
        app.start_button.invoke()
        self.assertNotEqual(app.take.view, original.view)
        self.assertFalse(app.canvas.find_withtag("cover"))
        app.foreground.return_value = False
        self.advance_practice(app, 1)
        self.assertIsNone(app.timer)
        self.assertIn("Focus", app.state["text"])
        app.start()
        self.assertIsNone(app.take)
        app.foreground.return_value = True
        app.start()
        app.stop_button.invoke()
        self.assertFalse(app.timer or app.take)
        self.assertTrue(self.root.bind("<Escape>"))

    def test_completed_local_pass_and_deadline_leave_no_ink_or_timer(self):
        app = self.practice()
        for i in range(1, COUNT):
            self.advance_practice(app, i)
        self.assertIn("Complete", app.state["text"])
        self.assertFalse(app.take or app.timer or app.canvas.find_withtag("ink"))
        app.start()
        self.advance_practice(app, 30)
        self.assertIn("behind", app.state["text"])
        self.assertIsNone(app.timer)
        app.close()
        self.assertFalse(self.root.tk.call("after", "info"))


class OperatorBoundaries(unittest.TestCase):
    def test_explicit_local_mode_excludes_every_other_route(self):
        with patch("aurora_buddy_tracking.launch", return_value=0) as launch, contextlib.redirect_stderr(
            io.StringIO()
        ):
            self.assertEqual(main(["--track-card"]), 0)
            for other in (
                ["--headless"],
                ["--demo"],
                ["--codex"],
                ["--continuous"],
                ["--voice-track"],
                ["--seconds", "15"],
                ["--record-card", "a.mp4"],
                ["--verify-card", "a.mp4"],
                ["--frame", "a.png"],
            ):
                self.assertRaises(SystemExit, main, ["--track-card", *other])
            launch.assert_called_once_with()

    def test_partial_lease_failure_closes_only_acquired_controller(self):
        from aurora_buddy_tracking import launch

        buddy, visual = Mock(), Mock()
        visual.acquire.side_effect = ValueError("busy")
        with patch("aurora_buddy_tracking.DisplayLease", side_effect=[buddy, visual]), patch(
            "tkinter.Tk"
        ) as window, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(launch(), 2)
        buddy.close.assert_called_once()
        visual.close.assert_not_called()
        window.assert_not_called()

    def test_native_recorder_requires_owned_canvas_at_five_interior_points(self):
        recorder = object.__new__(Recorder)
        recorder.api, recorder.card, recorder.take = Mock(), Mock(), Mock()
        recorder.card.canvas.winfo_id.return_value = 103
        recorder.take.last_target = dict(display_bounds=(550, 70, 740, 150))
        query = recorder.api.user.WindowFromPoint
        query.return_value = 103
        recorder.check_target()
        self.assertEqual(query.call_count, 5)
        center = query.call_args_list[0].args[0]
        self.assertEqual((center.x, center.y), (645, 110))
        query.side_effect = [103, 103, 250]
        self.assertRaisesRegex(RuntimeError, "covered", recorder.check_target)
