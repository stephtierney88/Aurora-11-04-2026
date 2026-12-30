from pathlib import Path
from contextlib import redirect_stderr
from io import StringIO
import json
import tempfile
from unittest import TestCase
from unittest.mock import patch, Mock

from aurora_buddy_live_tour import LiveTour, STEPS, BUTTONS, Capture, LIMIT_MS
from aurora_buddy_tour import Director, options, ROWS, load_take
from aurora_little_buddy import main


class LiveTests(TestCase):
    def setUp(self):
        self.actor = LiveTour()
        self.addCleanup(self.actor.board.close)

    def shown(self, stamp):
        self.actor.tick(stamp)
        pic = self.actor.frame(stamp)
        self.assertEqual(pic.size, (960, 540))
        with tempfile.TemporaryDirectory() as folder:
            Capture(Path(folder), self.actor).painted(stamp, pic, stamp + 1)

    def test_missing_early_and_duplicate_cannot_release_an_action(self):
        a = self.actor
        a.press(0, 420, 480, "pre")
        self.assertFalse(a.events)
        self.shown(1)
        a.press(3, 420, 480, "pre")
        self.assertFalse(a.events)
        a.press(5, 420, 480, 1)
        self.assertEqual(len(a.events), 1)
        self.shown(300)
        a.press(465, 740, 486, 2)
        self.shown(11005)
        a.press(11006, 420, 480, 1)
        a.press(11006, 420, 480, 2)
        self.assertEqual(len(a.events), 1)
        a.press(11007, 743, 485, 3)
        self.assertEqual(a.events[-1]["choice"], "Figure 8")
        self.assertEqual(a.rejected, 2)

    def test_all_choices_use_live_cues_and_stream(self):
        for side in (0, 1):
            a = self.actor = LiveTour()
            self.addCleanup(a.board.close)
            for i, row in enumerate(STEPS):
                now = 11080 * i
                self.shown(now)
                a.press(now + 4, BUTTONS[side][0] + 1, 480, i)
                self.assertEqual(a.events[-1]["choice"], row[1][side])
                self.assertEqual(len(a.bubble.text), 1)
                self.shown(now + 1330)
                self.assertGreater(len(a.bubble.text), 9)
                self.assertFalse(a.displayed)
                if i == 1:
                    frame, pose = a.board.character_frame()
                    self.assertNotEqual(frame, a.board.avatar_at)
                    self.assertTrue(a.board.motion.watch)
                self.shown(now + 4800)
                self.shown(now + 6660)
            self.assertTrue(a.complete)
            self.assertFalse(a.tick(now + 6900))
            self.assertTrue(a.board.closed)
            self.assertEqual(a.board.missed, 0)
            ids = [cue["id"] for event in a.events for cue in event["cues"]]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertEqual(a.result()["provider_status"], "unknown")

    def test_interrupt_and_timeout_close_the_board(self):
        for stop in ("Esc", "ack", "timeout"):
            a = LiveTour()
            if stop == "ack":
                self.assertTrue(a.confirm(2))
            else:
                self.assertFalse(a.tick(LIMIT_MS if stop == "timeout" else 1, stop == "Esc"))
            a.press(LIMIT_MS + 1, 500, 481, 12)
            self.assertTrue(a.board.closed)
            self.assertFalse(a.events)
            self.assertFalse(a.result()["complete"])

    def test_files_are_exclusive_and_launch_options_disjoint(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("aurora_buddy_live_tour.owned_panel") as panel,
            redirect_stderr(StringIO()),
        ):
            target = Path(folder) / "take.mp4"
            target.with_suffix(".json").write_bytes(b"keep")
            self.assertEqual(main(["--live-tour", str(target)]), 2)
            panel.assert_not_called()
            self.assertEqual(target.with_suffix(".json").read_bytes(), b"keep")
            for other in (
                "--headless",
                "--codex",
                "--frame a",
                "--seconds 60",
                "--tour-receipt x",
                "--stop-trial",
                "--render-tour a",
                "--voice-track",
            ):
                self.assertRaises(SystemExit, main, ["--live-tour", str(target), *other.split()])

    def test_time_cannot_go_back(self):
        self.shown(510)
        self.assertRaises(ValueError, self.actor.tick, 509)


class DirectorTests(TestCase):
    def test_only_ordered_clicks_and_one_commit(self):
        d = Director()
        d.press(0, 451, 480, "early")
        self.assertFalse(d.complete)
        for i, (_, labels) in enumerate(ROWS):
            d.press(i + 2, 350, 130 + 77 * i, i)
            d.press(i + 2, 690, 130 + 77 * i, i)
            self.assertEqual(d.selected[-1], labels[0])
        self.assertFalse(d.complete)
        d.press(30, 350, 486, "save")
        d.press(31, 350, 486, "again")
        d.confirm(80)
        self.assertTrue(d.complete)
        self.assertEqual(d.rejected, 2)
        self.assertEqual(d.frame(80).size, (960, 540))
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "take.json"
            source.write_text(json.dumps(d.result()))
            self.assertEqual(load_take(source), tuple(d.selected))
            for change in (
                dict(choices=["unknown"] * 4),
                dict(complete=False),
                dict(accepted_ms=[False] * 5),
                dict(link="x"),
            ):
                source.write_text(json.dumps(dict(d.result(), **change)))
                self.assertRaises(ValueError, load_take, source)


class StoryTests(TestCase):
    def test_presets_use_only_valid_chosen_titles_and_complete_order(self):
        from aurora_buddy_live_tour import live_presets, LIVE_SCHEMA

        d = dict(
            schema=LIVE_SCHEMA,
            complete=True,
            duration_ms=170000,
            events=[dict(ms=10 + i * 13000, choice=names[1]) for i, (_, names) in enumerate(STEPS)],
        )
        self.assertEqual(live_presets(d), ("Sunset", "Figure 8", "Radar", "Fireflies"))
        d["events"][3]["ms"] = 3
        self.assertRaises(ValueError, live_presets, d)
        d["events"][3]["ms"] = 39010
        d["events"][7]["choice"] = "an external command"
        self.assertRaises(ValueError, live_presets, d)
        d["complete"] = False
        self.assertRaises(ValueError, live_presets, d)

    def test_every_chapter_can_be_sampled_out_of_order(self):
        from aurora_buddy_harbor import frame, lines, TOTAL

        self.assertEqual(len(list(lines())), 36)
        self.assertEqual(TOTAL, 216)
        for i in reversed(range(9)):
            t = 24 * i + 8.4
            view = frame(t)
            self.assertEqual(view.mode, "RGB")
            self.assertEqual(view.size, (1280, 720))
            self.assertEqual(view.tobytes(), frame(t).tobytes())
        self.assertRaises(ValueError, frame, 216)
        self.assertRaises(ValueError, frame, False)
        self.assertRaises(ValueError, frame, 0, ["bad"] * 4)

    def test_render_receipt_flag_is_exclusive(self):
        with (
            redirect_stderr(StringIO()),
            patch("aurora_buddy_tour_export.export", return_value=0) as encode,
        ):
            self.assertRaises(SystemExit, main, ["--tour-receipt", "r.json"])
            self.assertRaises(SystemExit, main, ["--live-tour", "v.mp4", "--render-tour", "v.mp4"])
            self.assertEqual(main(["--render-tour", "v.mp4", "--tour-receipt", "r.json"]), 0)
            encode.assert_called_once_with(Path("v.mp4"), Path("r.json"))


class ClockTests(TestCase):
    def test_single_start_round_up_time_and_zero(self):
        from aurora_buddy_show import CueClock
        from aurora_buddy_lesson_controls import mmss

        t = CueClock(180)
        t.update(80000)
        self.assertEqual(t.left, 180000)
        self.assertTrue(t.start(92000))
        self.assertFalse(t.start(92001))
        self.assertEqual(mmss(t.left), "03:00")
        t.update(271999)
        self.assertEqual(mmss(t.left), "00:01")
        t.update(272000)
        self.assertEqual(mmss(t.left), "00:00")
        self.assertFalse(t.start(275000))
        self.assertEqual(t.left, 0)
        self.assertRaises(ValueError, t.update, 9)
        for n in (0, True, 4.0, -1, 301):
            self.assertRaises(ValueError, CueClock, n)

    def prepare(self):
        from aurora_buddy_show import Desk

        d = Desk()
        self.addCleanup(d.board.close)
        d.frame(0)
        self.assertEqual(d.press(1, 520, 628, 1), "record")
        self.assertIsNone(d.press(2, 520, 628, 1))
        d.recorded(9)
        self.assertRaises(ValueError, d.recorded, 10)
        d.frame(11)
        self.assertEqual(d.press(12, 520, 628, 2), "chrome")
        return d

    def test_timer_does_not_authorize_an_external_stop(self):
        d = self.prepare()
        d.source_state("challenge")
        self.assertFalse(d.choices())
        d.frame(22)
        self.assertEqual(d.press(24, 500, 643, 3), "official")
        self.assertFalse(d.choices())
        d.source_state("official")
        d.frame(28)
        self.assertEqual(d.press(30, 560, 630, 4), "fact")
        self.assertIsNone(d.press(31, 560, 630, 5))
        self.assertEqual(len(d.received), 1)
        d.frame(40)
        self.assertEqual(d.press(44, 320, 229, 6), "fly")
        d.frame(53)
        self.assertIsNone(d.press(60, 320, 229, 7))
        d.frame(180009)
        self.assertEqual(d.state, "finish")
        self.assertEqual(d.press(180130, 544, 652, 8), "wrap")
        self.assertFalse(d.update(180150))
        self.assertTrue(d.update(182530))
        self.assertEqual(d.flights, 1)
        self.assertFalse(d.choices())

    def test_no_repeats_and_automatic_local_cutoff(self):
        d = self.prepare()
        d.source_state("results")
        for i in range(16):
            ms = 100 + i * 10700
            d.frame(ms)
            self.assertEqual(d.press(ms, 570, 620, 100 + i), "fact")
            d.frame(ms + 450)
        self.assertEqual(d.received, list(range(16)))
        self.assertFalse(d.update(186009))
        self.assertEqual(d.events[-1][0], "cutoff")
        self.assertTrue(d.update(188409))
        self.assertRaises(ValueError, d.source_state, "raw page")


class PetTests(TestCase):
    def test_chrome_bounds_and_bubble_limits(self):
        from aurora_buddy_pet import browser_point, speech_placement

        rect = (600, 400, 2400, 1400)
        screen = (3840, 2160)
        self.assertEqual(browser_point(1320, 680, rect, screen), (500, 500))
        for row in ((1801, 5), (-2, 200), (450, True), (float("nan"), 55)):
            self.assertRaises(ValueError, browser_point, *row, rect, screen)
        for pos in ((0, 0), (1000, 1000), (500, 500), (195, 428)):
            a, b, c, d, side = speech_placement(pos, screen, rect)
            self.assertTrue(600 <= a < c <= 2400 and 400 <= b < d <= 1400)
            self.assertIn(side, (1, -1))

    def test_pet_wait_flight_once_and_finish(self):
        from aurora_buddy_pet import PetSession
        from aurora_buddy_show import Desk

        desk = Desk()
        self.addCleanup(desk.board.close)
        host = PetSession(desk)
        stamp = 0

        def press(ms, action, value=None):
            nonlocal stamp
            stamp += 1
            view = host.view(ms)
            event = dict(action=action, id=stamp, value=value, version=view["version"])
            accepted = host.accept(event, ms, (1047, 641, 2793, 1596), (3840, 2160))
            self.assertFalse(host.accept(event, ms, (1047, 641, 2793, 1596), (3840, 2160)))
            return accepted

        self.assertTrue(press(100, "start"))
        self.assertFalse(press(105, "start"))
        self.assertFalse(press(107, "topic", "bad"))
        for i in range(16):
            start = 1100 + i * 11000
            self.assertTrue(press(start, "topic", i))
            self.assertFalse(press(start + 1, "topic", i))
            self.assertFalse(press(start + 2, "fly", [53, 8]))
            self.assertTrue(press(start + 600, "fly", [705, 685]))
            self.assertFalse(press(start + 620, "fly", [365, 746]))
        self.assertFalse(press(180099, "finish"))
        self.assertTrue(press(180100, "finish"))
        self.assertEqual(desk.flights, 16)
        self.assertTrue(host.finished)
        self.assertEqual(desk.received, list(range(16)))

    def test_projection_uses_screen_and_relinquishes_control(self):
        from aurora_buddy_desktop import Projection, map_point
        from aurora_buddy_show import Desk, FIELD

        d = Desk()
        self.addCleanup(d.board.close)
        view = Mock(rect=(0, 0, 3840, 2160))
        layer = Projection(d, None, lambda _: view)
        self.assertTrue(d.projected)
        self.assertEqual(map_point(FIELD[2], FIELD[3], FIELD), (1000, 1000))
        self.assertEqual(map_point(5, 10, (0, 0, 10, 20)), (500, 500))
        self.assertRaises(ValueError, map_point, 11, 10, (0, 0, 10, 20))
        self.assertTrue(layer.aim(100, "Fly", 702, 559, 1))
        self.assertFalse(layer.aim(200, "Fly", 702, 559, 1))
        layer.render()
        view.render.assert_called_once_with(d.board)
        view.render.side_effect = OSError("display changed")
        self.assertRaises(OSError, layer.render)
        self.assertFalse(d.projected)
        self.assertFalse(layer.aim(300, "Trail", 199, 580, 2))
        self.assertFalse(d.board.suggestions)
        self.assertIsNone(d.board.motion.move)
        view.close.assert_called_once()
        layer.close()
        view.close.assert_called_once()
        self.assertFalse(d.board.listening)
        reopened = Projection(d, None, lambda _: Mock(rect=(0, 0, 3840, 2160)))
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.aim(400, "Pulse", 402, 505, 1))
        self.assertEqual(len(d.board.suggestions), 1)
        self.assertEqual(d.board.suggestions[0].tool, "pulse")
