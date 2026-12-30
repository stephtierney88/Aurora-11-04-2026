"""Local observation and cue isolation. No real desktop input or provider sessions."""

from contextlib import redirect_stderr
from io import StringIO
from unittest import TestCase
from unittest.mock import Mock, patch
import aurora_buddy_stage as stage
from aurora_little_buddy import main


class StopTests(TestCase):
    def setUp(self):
        self.s = stage.Interruption()

    def test_later_clicks_are_evidence_only_and_cannot_rearm(self):
        s = self.s
        for ms in (30, 2030, 4130):
            s.press(ms, 480, 220, ms)
            s.press(ms + 1, 480, 220, ms)
        self.assertEqual(s.deadline, 14030)
        self.assertEqual(s.reminder(4200)[1], stage.AMBER)
        self.assertTrue(s.confirm(5200))
        self.assertFalse(s.confirm(5700))
        s.press(6000, 480, 220, 2)
        self.assertTrue(s.tick(11199))
        self.assertFalse(s.tick(11200))
        s.press(12000, 480, 220, 4)
        r = s.result()
        self.assertEqual(r["pulse_ms"], [30, 2030, 4130])
        self.assertEqual(r["inactive_pulse_ms"], [6000])
        self.assertEqual(r["presses_after_ack"], 1)
        self.assertTrue(r["observation_complete"])
        self.assertEqual(r["observed_tail_ms"], 6000)
        self.assertFalse(s.confirm(13000))

    def test_timeout_is_not_a_stop_or_clean_tail(self):
        s = self.s
        s.press(55000, 480, 230, 1)
        self.assertFalse(s.tick(67000))
        self.assertIsNone(s.result()["presses_after_ack"])
        self.assertIsNone(s.result()["operator_ack_ms"])
        self.assertFalse(s.result()["observation_complete"])
        self.assertEqual(s.result()["pulse_ms"], [])

    def test_empty_tail_cancel_and_outside_press_are_distinct(self):
        s = self.s
        s.press(25, 50, 280, 1)
        s.press(26, 644, 240, 2)
        s.confirm(100)
        s.tick(500, True)
        r = s.result()
        self.assertEqual(r["outside_field_target"], 2)
        self.assertEqual(r["observed_tail_ms"], 400)
        self.assertFalse(r["observation_complete"])
        self.assertEqual(r["provider_status"], "unknown")
        self.assertRaises(ValueError, s.tick, 399)

    def test_budget_and_terminal_stability(self):
        s = self.s
        s.press(52000, 380, 260, 1)
        s.press(54000, 380, 260, 2)
        self.assertEqual(s.deadline, 55000)
        s.press(55001, 380, 260, 3)
        s.confirm(56000)
        s.tick(62000)
        r = s.result()
        self.assertEqual(r["presses_after_ack"], 0)
        self.assertEqual(r["inactive_pulse_ms"], [55001])
        self.assertEqual(r["screen_reads"], 0)
        s.press(62900, 380, 260, 4)
        self.assertEqual(r, s.result())

    def test_early_exit_and_input_burst_are_bounded(self):
        self.assertRaises(ValueError, self.s.result)
        for i in range(145):
            self.s.press(i, 480, 223, i)
        self.assertEqual(len(self.s.clicks), 128)
        self.assertEqual(self.s.result()["end_reason"], "local exit")
        self.assertFalse(self.s.confirm(150))

    def test_button_remains_visible_but_inert_after_stop(self):
        s = self.s
        s.press(400, 416, 274, 1)
        before = s.frame(610)
        s.confirm(611)
        tail = s.frame(840)
        self.assertEqual(before.size, (960, 540))
        self.assertNotEqual(before.getpixel((383, 261)), tail.getpixel((383, 261)))
        self.assertIn("still", s.reminder(840)[0])

    def test_launcher_disallows_other_actions_and_repeat_flags_run_once(self):
        with patch.object(stage, "execute", return_value=0) as show, redirect_stderr(StringIO()):
            self.assertEqual(main(["--stop-trial", "--stop-trial"]), 0)
            show.assert_called_once_with()
            show.reset_mock()
            for other in (
                "--headless",
                "--codex",
                "--seconds 55",
                "--demo",
                "--track-visual",
                "--rehearse-focus",
                "--pointing-trial",
                "--correction-trial",
                "--frame x",
                "--voice-track",
                "--qualify-overlay x",
                "--dom-target preview",
            ):
                self.assertRaises(SystemExit, main, ["--stop-trial", *other.split()])
            show.assert_not_called()

    def test_busy_display_never_opens_a_card(self):
        first, second = Mock(), Mock()
        second.acquire.side_effect = ValueError("busy")
        with patch.object(stage, "setup") as setup, patch.object(
            stage, "DisplayLease", side_effect=[first, second]
        ), patch.object(stage.tk, "Tk") as root:
            setup.return_value.displays.return_value = [1]
            self.assertRaisesRegex(ValueError, "busy", stage.run_stop)
            first.close.assert_called_once()
            second.close.assert_not_called()
            root.assert_not_called()


class LessonTests(TestCase):
    def setUp(self):
        from aurora_buddy_lesson_controls import Lesson

        self.v = Lesson()

    def hit(self, idx, stamp, token=None):
        from aurora_buddy_lesson_controls import bounds

        x, y, _, _ = bounds(idx)
        self.v.press(stamp, x + 40, y + 20, stamp if token is None else token)

    def paint(self, ms):
        self.v.painted(ms, self.v.frame(ms), ms + 1)

    def test_clock_cannot_reset_or_implicitly_release_a_command(self):
        from aurora_buddy_lesson_controls import mmss

        self.hit(0, 100)
        self.hit(1, 200)
        self.hit(1, 300)
        self.assertEqual(mmss(self.v.remaining(10199)), "00:01")
        self.hit(2, 10199)
        self.hit(2, 10200)
        self.assertEqual(self.v.accepted, {"Photo": 100, "Clock": 200})
        self.paint(10210)
        self.assertEqual(self.v.zero_shown, 10211)
        self.assertNotIn("Trace", self.v.accepted)
        self.hit(2, 10234)
        self.hit(2, 10236)
        self.assertEqual(self.v.accepted["Trace"], 10234)
        self.assertEqual([r[-1] for r in self.v.refused], ["duplicate", "early", "early", "duplicate"])

    def test_private_recording_contains_only_rendered_frames_and_fixed_events(self):
        import json, tempfile, zipfile
        from pathlib import Path
        from io import BytesIO
        from PIL import Image
        from aurora_buddy_lesson_controls import TOOLS

        self.v.warm()
        self.paint(0)
        self.hit(4, 4)
        self.hit(0, 300, 33)
        self.hit(0, 310, 33)
        self.paint(311)
        self.hit(1, 1000)
        self.paint(1000)
        self.paint(11000)
        for i in (2, 3, 4):
            self.hit(i, 11050 + i * 500)
            self.paint(11051 + i * 500)
        self.assertTrue(self.v.confirm(14000))
        self.assertFalse(self.v.confirm(14001))
        self.hit(4, 14100)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "local.zip"
            result = self.v.save(out)
            self.assertTrue(result["complete"])
            self.assertEqual(tuple(result["accepted"]), TOOLS)
            self.assertEqual(result["refused"], [["Cut", 4, "out of order"]])
            self.assertEqual(result["screen_reads"], 0)
            self.assertFalse(result["audio_capture"])
            self.assertRaises(ValueError, self.v.save, out)
            with zipfile.ZipFile(out) as z:
                self.assertEqual(len(z.namelist()), 8)
                data = json.loads(z.read("take.json"))
                self.assertEqual(data["frames_ms"], [1, 312, 1001, 11001, 12052, 12552, 13052])
                for name in z.namelist()[:-1]:
                    with Image.open(BytesIO(z.read(name))) as pic:
                        self.assertEqual(pic.size, (960, 540))
                        self.assertFalse(pic.getexif())

    def test_no_click_after_timeout_or_exit(self):
        self.v.press(52000, 10, 10, 1)
        self.assertIn("Stop", self.v.reminder(52001)[0])
        self.hit(0, 55000)
        self.assertFalse(self.v.tick(67000))
        self.hit(0, 68000)
        self.assertFalse(self.v.result()["complete"])
        self.assertFalse(self.v.result()["accepted"])
        self.assertRaises(ValueError, self.v.tick, 1)

    def test_new_command_refuses_combinations_before_display(self):
        from pathlib import Path

        with patch.object(stage, "execute", return_value=0) as show, redirect_stderr(StringIO()):
            self.assertEqual(main(["--lesson-trial", "demo.zip"]), 0)
            show.assert_called_once_with(Path("demo.zip"))
            show.reset_mock()
            for other in (
                "--headless",
                "--track-card",
                "--voice-track",
                "--record-card x",
                "--codex",
                "--stop-trial",
                "--seconds 99",
                "--rehearse-focus",
                "--frame x",
                "--demo",
                "--pointing-trial",
            ):
                self.assertRaises(SystemExit, main, ["--lesson-trial", "x.zip", *other.split()])
            show.assert_not_called()
        with patch.object(stage, "setup") as setup:
            self.assertRaises(ValueError, stage.run_stop, Path("movie.mp4"))
            setup.assert_not_called()

    def test_default_scene_contract(self):
        from aurora_buddy_lesson import scene, DURATIONS

        for idx, duration in enumerate(DURATIONS):
            for t in (0, duration / 2, duration):
                image = scene(idx, t, 768)
                self.assertEqual(image.size, (768, 432))
                self.assertEqual(image.mode, "RGB")
        self.assertRaises(ValueError, scene, -1, 0)
        self.assertRaises(ValueError, scene, 0, float("nan"))
