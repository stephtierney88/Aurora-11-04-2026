"""Synthetic checks only. Never open a live pointing card or read the display."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import aurora_buddy_focus as focus
import aurora_buddy_point_trial as trial
from aurora_buddy_overlay_scene import reference
from aurora_little_buddy import main


class FieldTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = trial.plate()
        cls.clean = cls.base.tobytes()
        cls.arrow = reference(cls.base, True)

    def setUp(self):
        self.now = 10.0
        self.area = Mock()
        self.area.read.return_value = self.arrow
        self.cleanup = self.enterContext(ExitStack())
        self.window = Mock()
        self.callbacks = {}

        def bind(sequence, command, add):
            self.assertEqual(add, "+")
            self.callbacks[sequence] = command
            return sequence + "-token"

        self.window.bind.side_effect = bind

    def field(self):
        field = trial.FieldSampler(self.area, self.base, lambda: self.now)
        field.bind(self.window, self.cleanup)
        field.start()
        return field

    def event(self, name="<FocusOut>", widget=None):
        self.callbacks[name](SimpleNamespace(widget=widget or self.window))

    def test_complete_switch_between_reads_is_terminal_and_unbinds_only_our_handlers(self):
        field = self.field()
        self.area.read.return_value = self.clean
        field.sample(lambda: self.event(widget=Mock()))  # child only
        self.now += 0.03
        self.event()
        self.now += 0.1
        self.event("<Unmap>")
        self.area.read.return_value = self.arrow
        self.assertIsNone(field.sample(self.fail))
        self.assertRaises(ValueError, field.start)
        self.assertEqual(self.area.read.call_count, 1)
        self.assertEqual(
            field.result(),
            dict(stop_reason=trial.FOCUS_LOST, sampling_stopped_ms=30, field_reads=1, last_valid_read_ms=0),
        )
        self.cleanup.close()
        for name in self.callbacks:
            self.window.unbind.assert_any_call(name, name + "-token")

    def test_interrupt_during_candidate_validation_discards_trace_and_never_rearms(self):
        for name in ("<FocusOut>", "<Deactivate>", "<Unmap>"):
            with self.subTest(name=name):
                self.area.reset_mock()
                field = self.field()
                self.assertIsNone(field.sample(lambda: self.event(name)))
                self.assertIsNone(field.sample(self.fail))
                self.assertEqual(field.reads, 0)
                self.assertIsNone(field.last_valid)
                self.area.read.assert_called_once()
                self.area.guard.assert_not_called()
                self.assertIn("hidden" if name == "<Unmap>" else "focus", field.reason)

    def test_last_owner_check_after_event_pump_is_required(self):
        field = self.field()
        self.area.guard.side_effect = ValueError("covered")
        self.assertIsNone(field.sample(lambda: None))
        self.assertEqual(field.reason, "covered")
        self.assertIsNone(field.sample(self.fail))
        self.area.read.assert_called_once()

    def test_deadline_cannot_be_crossed_before_or_during_a_sample(self):
        for begin, delay, count, reason in (
            (12, 0, 0, "timer"),
            (11.9, 0.1, 1, "timer"),
            (1, 0.251, 1, "slow sample"),
        ):
            with self.subTest(begin=begin):
                self.now = 10.0
                self.area.reset_mock()
                field = self.field()
                self.now += begin
                self.assertIsNone(field.sample(lambda: setattr(self, "now", self.now + delay)))
                self.assertEqual(field.reason, reason)
                self.assertEqual(field.reads, 0)
                self.assertEqual(self.area.read.call_count, count)
                self.assertIsNone(field.sample(self.fail))
                self.assertEqual(field.result()["sampling_stopped_ms"], round(1000 * (begin + delay)))

    def test_read_error_is_terminal_and_omits_os_details(self):
        self.area.read.side_effect = OSError("irrelevant local path")
        field = self.field()
        self.assertIsNone(field.sample(self.fail))
        self.assertIsNone(field.sample(self.fail))
        self.assertEqual(field.reason, "field read failed")
        self.area.read.assert_called_once()

    def test_tk_binding_handles_queued_focus_out_then_in_without_a_visible_window(self):
        try:
            root = trial.tk.Tk()
        except trial.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        root.update()
        with ExitStack() as handlers:
            field = trial.FieldSampler(self.area, self.base, lambda: self.now)
            field.bind(root, handlers)
            field.start()
            for name in ("<FocusOut>", "<FocusIn>"):
                root.event_generate(name, when="tail")
            root.update()
            self.assertEqual(field.reason, trial.FOCUS_LOST)
            self.assertIsNone(field.sample(self.fail))
            self.area.read.assert_not_called()

    def fixture(self):
        panel = Mock(root=self.window, cancelled=False)
        self.enterContext(patch.object(trial, "CardArea", return_value=self.area))
        clock = self.enterContext(patch.object(trial, "time"))
        self.enterContext(patch("aurora_buddy_overlay_check.time", clock))
        clock.perf_counter.side_effect = lambda: self.now
        clock.sleep.side_effect = lambda seconds: setattr(self, "now", self.now + seconds)
        return panel

    def test_focus_loss_or_delay_in_preflight_never_reaches_go(self):
        panel = self.fixture()
        self.area.read.return_value = self.clean
        for action, reason in (
            (self.event, "focus"),
            (lambda: setattr(self, "now", self.now + 1), "behind"),
        ):
            with self.subTest(reason=reason):
                self.area.reset_mock()
                panel.pump.side_effect = action
                self.assertRaisesRegex(
                    ValueError, reason, trial.observe_field, panel, Mock(), Mock(), self.base, True
                )
                self.area.read.assert_not_called()
                self.area.close.assert_called_once()

    def test_after_loss_only_the_timer_survives_and_a_later_exit_is_separate(self):
        panel = self.fixture()
        self.area.read.return_value = self.clean

        def pump():
            if self.window.update.call_count == 3:
                self.event("<Deactivate>")
            elif self.window.update.call_count == 4:
                self.area.close.assert_called_once()
                panel.cancelled = True

        self.window.update.side_effect = pump
        receipt, seen = trial.observe_field(panel, Mock(), Mock(), self.base, True)
        self.assertIsNone(seen)
        self.assertEqual(self.area.read.call_count, 2)  # one preflight, one accepted field
        self.assertEqual(receipt["stop_reason"], trial.FOCUS_LOST)
        self.assertEqual(receipt["end_reason"], "local exit")
        self.assertEqual(receipt["sampling_stopped_ms"], 55)
        self.assertEqual(receipt["field_reads"], 1)
        self.area.close.assert_called_once()

    def test_click_or_close_discard_an_in_flight_candidate(self):
        panel = self.fixture()

        def pump():
            if self.window.update.call_count == 2:
                if click:
                    panel.canvas.bind.call_args.args[1](None)
                else:
                    panel.cancelled = True

        self.window.update.side_effect = pump
        for click in (True, False):
            with self.subTest(click=click):
                self.window.update.reset_mock()
                self.area.read.side_effect = [self.clean, self.arrow]
                receipt, seen = trial.observe_field(panel, Mock(), Mock(), self.base, True)
                self.assertIsNone(seen)
                self.assertEqual(receipt["field_reads"], 0)
                self.assertEqual(receipt["card_clicks"], int(click))
                self.assertEqual(receipt["stop_reason"], "card click" if click else "local exit")


class ObservationTests(TestCase):
    def test_unknown_and_clear_reports_are_distinct_even_at_zero(self):
        c = trial.Clearance()
        self.assertEqual(trial.clearance_outcome(c.result()), "not_checked")
        c.change(10)
        self.assertEqual(trial.clearance_outcome(c.result()), "unobserved")
        c.report(False, 10)
        self.assertEqual(trial.clearance_outcome(c.result()), "clear_at_first_report")
        self.assertEqual(c.result()["reported_clear_ms"], 0)
        self.assertIsNone(c.result()["last_reported_visible_ms"])
        c = trial.Clearance()
        c.change(10)
        self.assertTrue(c.report(True, 10))
        self.assertFalse(c.report(True, 10))
        self.assertEqual(trial.clearance_outcome(c.result()), "visible_only")
        self.assertIsNone(c.result()["reported_clear_ms"])
        self.assertTrue(c.report(False, 12))
        self.assertFalse(c.report(False, 13))
        self.assertEqual(trial.clearance_outcome(c.result()), "visible_then_clear")
        self.assertEqual(c.result()["reported_clear_ms"], 2000)

    def test_malformed_or_reordered_times_cannot_become_evidence(self):
        c = trial.Clearance()
        invalid = (-1, None, True, float("nan"), float("inf"), "1", 10**400)
        for stamp in invalid:
            self.assertFalse(c.change(stamp))
        self.assertTrue(c.change(2))
        self.assertTrue(c.report(True, 3))
        for stamp in (*invalid, 2.99):
            self.assertFalse(c.report(False, stamp))
        self.assertFalse(c.report(0, 4))
        self.assertEqual(trial.clearance_outcome(c.result()), "visible_only")

    def test_late_buttons_and_cancel_cannot_claim_clearance_or_read_the_screen(self):
        for mode in ("unchanged", "timeout", "cancel", "visible"):
            with self.subTest(mode=mode), patch.object(trial, "time") as clock, patch.object(
                trial.tk, "Button"
            ) as buttons, patch.object(trial, "CardArea") as source:
                panel = Mock(cancelled=False)
                now = [0]
                clock.perf_counter.side_effect = lambda: now[0]

                def press():
                    if mode == "unchanged":
                        now[0] = 25
                    buttons.call_args_list[0].kwargs["command"]()
                    if mode == "unchanged":
                        return
                    if mode == "visible":
                        now[0] = 0.9
                        buttons.call_args_list[1].kwargs["command"]()
                    if mode == "cancel":
                        panel.cancelled = True
                    else:
                        now[0] = 25
                    buttons.call_args_list[2].kwargs["command"]()

                panel.root.update.side_effect = press
                result = trial.observe_clearance(panel, Mock(), Mock())
                outcome = dict(unchanged="not_checked", visible="visible_only").get(mode, "unobserved")
                self.assertEqual(trial.clearance_outcome(result), outcome)
                self.assertIsNone(result["reported_clear_ms"])
                source.assert_not_called()
                panel.cancel.assert_not_called()


class RehearsalTests(TestCase):
    def test_offline_launcher_is_repeatable_and_never_takes_a_screen_or_provider_path(self):
        with patch.object(trial, "setup") as gui, patch.object(trial.tk, "Tk") as tk, patch.object(
            trial, "CardArea"
        ) as capture, patch.object(trial, "DisplayLease") as lease, redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["--rehearse-focus"]), 0)
            self.assertEqual(main(["--rehearse-focus", "--rehearse-focus"]), 0)
            for effect in (gui, tk, capture, lease):
                effect.assert_not_called()
        first, second = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(first, second)
        self.assertEqual(first["screen_reads"], 0)
        self.assertEqual(first["field"]["field_reads"], 40)
        self.assertEqual(first["field"]["last_valid_read_ms"], 1950)
        self.assertEqual(first["field"]["sampling_stopped_ms"], 2000)
        self.assertEqual(first["reads_after_loss"], 0)
        self.assertEqual(first["provider_status"], "unknown")
        self.assertEqual(first["duplicate_cues_suppressed"], 7)
        self.assertEqual((first["delivered"], first["skipped_stale"]), (3, 1))
        self.assertEqual(
            first["clearance"],
            dict(
                source="synthetic", view_changed=True, last_reported_visible_ms=1550, reported_clear_ms=2250
            ),
        )
        self.assertEqual(first["clearance_outcome"], "visible_then_clear")

    def test_independent_annotation_lingers_across_blank_without_reviving_the_guide(self):
        states = []

        def frame(ms, board, state):
            self.assertEqual(state["at_ms"], ms)
            self.assertEqual(bool(board.suggestions), ms < focus.LOSS)
            self.assertEqual(state["local_guide"], bool(board.motion.watch))
            if ms >= focus.LOSS:
                self.assertEqual(state["field_reads"], 40)
            states.append(state)

        result = focus.rehearse(frame)
        self.assertEqual(len(states), 160)
        self.assertEqual(sum(s["blank"] and s["scripted_mark"] for s in states), 40)
        self.assertEqual(sum(s["foreground"] == "other" for s in states), 20)
        self.assertFalse(states[-1]["scripted_mark"])
        self.assertEqual(result["source"], "synthetic.focus")

    def test_replay_failure_closes_the_guide_and_returns_one_error(self):
        seen = []

        def abort(ms, board, _state):
            if ms == focus.LOSS:
                seen.append(board)
                raise RuntimeError("aborted")

        self.assertRaisesRegex(RuntimeError, "aborted", focus.rehearse, abort)
        self.assertTrue(seen[0].closed)
        with patch.object(focus, "rehearse", side_effect=ValueError("stop")) as run, redirect_stdout(
            StringIO()
        ) as out:
            self.assertEqual(main(["--rehearse-focus"]), 2)
            run.assert_called_once()
        self.assertEqual(json.loads(out.getvalue()), dict(status="stopped", reason="stop"))

    def test_cannot_mix_rehearsal_with_other_routes_or_paths(self):
        with patch.object(focus, "execute") as replay, patch.object(
            trial, "execute"
        ) as live, redirect_stderr(StringIO()):
            for args in (
                "--pointing-trial",
                "--qualify-overlay x",
                "--verify-overlay x",
                "--record-card x",
                "--verify-card x",
                "--track-card",
                "--track-dom",
                "--track-uia",
                "--track-visual",
                "--voice-track",
                "--codex",
                "--headless",
                "--demo",
                "--continuous",
                "--seconds 15",
                "--dom-target preview",
                "--frame x",
                "--rehearse-correction",
                "--verify-correction x",
                "x.mp4",
            ):
                self.assertRaises(SystemExit, main, ["--rehearse-focus", *args.split()])
            self.assertRaises(SystemExit, main, ["--rehearse-focus", "--character", "Cinder owl"])
            replay.assert_not_called()
            live.assert_not_called()
