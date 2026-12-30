"""External marker stays confined to an owned fixture, including on error or replay."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw

import aurora_buddy_recording as recording
from aurora_buddy_playback import inspect_frame, LocalMedia
from aurora_buddy_card import COUNT, FPS, WIDTH, HEIGHT, RETIRE, HIDE, Take
from aurora_buddy_overlay_check import CardArea, CheckWindow, OutsideArrow, admitted
from aurora_buddy_overlay_marker import OFFSET, SIZE, RED, marker
from aurora_buddy_overlay_scene import card, reference, check_marker
from aurora_buddy_point_trial import plate, red_trace, run, REQUEST
from aurora_little_buddy import main


class SceneTests(TestCase):
    def setUp(self):
        self.base = plate()

    def test_original_pixels_must_come_from_the_sample(self):
        original = self.base.tobytes()
        wanted = reference(self.base, True)
        self.assertEqual(self.base.tobytes(), original)
        self.assertNotEqual(original, wanted)
        zone = Mock()
        captured = bytes(bytearray(wanted))
        zone.read.side_effect = [original, captured]
        arrow = Mock()
        arrow.visible.return_value = True
        with patch("aurora_buddy_overlay_check.time.perf_counter", return_value=0):
            accepted = admitted(zone, wanted, arrow, 1, Mock())
        self.assertIs(accepted, captured)
        self.assertEqual(zone.read.call_count, 2)

    def test_a_missing_marker_or_a_single_unknown_pixel_never_substitutes_the_expected_image(self):
        expected = reference(self.base, True)
        actual = bytearray(expected)
        actual[91] ^= 1
        for sample in (self.base.tobytes(), bytes(actual), b"", expected[:-1]):
            zone = Mock()
            zone.read.return_value = sample
            with patch("aurora_buddy_overlay_check.time.perf_counter", side_effect=[0, 1]):
                self.assertRaises(RuntimeError, admitted, zone, expected, None, 1, Mock())

    def test_disappearing_marker_and_late_frame_do_not_pass(self):
        zone = Mock()
        frame = self.base.tobytes()
        zone.read.return_value = frame
        arrow = Mock()
        arrow.visible.side_effect = [True, False]
        with patch("aurora_buddy_overlay_check.time.perf_counter", return_value=0):
            self.assertRaisesRegex(ValueError, "disappeared", admitted, zone, frame, arrow, 1, Mock())
        with patch("aurora_buddy_overlay_check.time.perf_counter", side_effect=[0.0, 1.1]):
            self.assertRaisesRegex(ValueError, "behind", admitted, zone, frame, None, 1, Mock())
        self.assertRaisesRegex(ValueError, "pixels", admitted, zone, b"", None, 0.0, Mock())

    def test_only_one_fixed_arrow_and_approved_time_are_accepted(self):
        pixels = np.asarray(self.base)
        target = np.frombuffer(reference(self.base, True), dtype=np.uint8).reshape(HEIGHT, WIDTH, 3)
        for i in (0, RETIRE - 1, HIDE, COUNT - 1):
            check_marker(pixels, i)
            self.assertRaises(ValueError, check_marker, target, i)
        for i in (RETIRE, RETIRE + 1, HIDE - 1):
            check_marker(target, i)
            self.assertRaises(ValueError, check_marker, pixels, i)
        for x in (550, 632):
            damaged = target.copy()
            damaged[:, x : x + 31] = 0
            self.assertRaises(ValueError, check_marker, damaged, RETIRE)

    def test_real_board_motion_and_hide_are_checked_separately_from_the_marker(self):
        now = 1000.0
        t = Take((0, 0), (WIDTH, HEIGHT), None, clock=lambda: now, wall=lambda: now, practice=True)
        self.addCleanup(t.close)
        for i in range(COUNT):
            now = 1000.0 + (i + 1) / FPS
            t.advance(i)
            if i in (0, 30, 80, 97, RETIRE - 1, RETIRE, HIDE - 1, HIDE, COUNT - 1):
                base = card(i, t.board)
                check_marker(np.asarray(base), 0)
                received = reference(base, RETIRE <= i < HIDE)
                rgb = np.frombuffer(received, dtype=np.uint8).reshape(HEIGHT, WIDTH, 3)
                inspect_frame(rgb, i)
                check_marker(rgb, i)
        self.assertTrue(t.duplicate)
        self.assertEqual(t.link.delivered, 8)
        self.assertFalse(t.board.visible or t.link.pending or t.board.suggestions)

    def test_trace_excludes_background_and_is_explicitly_unattributed(self):
        self.assertIsNone(red_trace(self.base, self.base.tobytes()))
        incoming = Image.frombytes("RGB", self.base.size, reference(self.base, True))
        d = ImageDraw.Draw(incoming)
        d.line((556, 276, 594, 276), fill=(238, 88, 84), width=1)
        evidence, bounds, count = red_trace(self.base, incoming.tobytes())
        self.assertNotEqual(incoming.tobytes(), evidence.tobytes())
        self.assertGreater(count, 500)
        self.assertEqual(evidence.getpixel((579, 276)), RED)
        self.assertTrue(530 <= bounds[0] < bounds[2] < 670)
        self.assertEqual(evidence.getpixel((421, 278)), self.base.getpixel((421, 278)))
        self.assertIn("Preview", REQUEST)

    def test_foreign_pixels_outside_the_field_and_excessive_ink_fail(self):
        for box, paint in (
            ((40, 40, 79, 60), RED),
            ((55, 255, 188, 270), (255, 255, 255)),
            ((360, 151, 698, 327), RED),
            ((25, 158, 185, 192), RED),
        ):
            sample = Image.frombytes("RGB", self.base.size, reference(self.base, True))
            ImageDraw.Draw(sample).rectangle(box, fill=paint)
            self.assertRaises(ValueError, red_trace, self.base, sample.tobytes())
        self.assertRaises(ValueError, red_trace, self.base, b"bad")


class BoundaryTests(TestCase):
    def area(self):
        area = object.__new__(CardArea)
        area.hwnd, area.child = 1, 2
        area.dpi = 288
        area.rect = (20, 22, 980, 562)
        area.outer = (20, 22, 980, 594)
        area.displays = ((1, True, (0, 0, 1024, 768)),)
        area.api = a = Mock()
        area.canvas = Mock()
        area.canvas.winfo_id.return_value = 2
        a.owner.return_value = os.getpid()
        a.root.return_value = 1
        a.user.GetForegroundWindow.return_value = 1
        a.user.WindowFromPoint.return_value = 2
        a.dpi.return_value = area.dpi
        a.displays.return_value = area.displays
        a.client_rect.side_effect = lambda h: area.rect if h == 2 else area.outer
        return area

    def test_wrong_owner_focus_position_scale_and_cover_are_refused(self):
        for change in ("owner", "focus", "rect", "dpi", "displays", "cover", "child", "mapped"):
            a = self.area()
            a.guard()
            if change == "owner":
                a.api.owner.return_value = 999999999
            elif change == "focus":
                a.api.user.GetForegroundWindow.return_value = 11
            elif change == "rect":
                a.api.client_rect.side_effect = lambda h: (21, 22, 981, 562)
            elif change == "dpi":
                a.api.dpi.return_value = 96
            elif change == "displays":
                a.api.displays.return_value = ()
            elif change == "cover":
                a.api.user.WindowFromPoint.return_value = 3
            elif change == "child":
                a.canvas.winfo_id.return_value = 4
            elif change == "mapped":
                a.canvas.winfo_ismapped.return_value = False
            a.client = Mock()
            self.assertRaises(ValueError, a.read)
            a.api.user.GetDC.assert_not_called()

    def test_read_is_exactly_one_card_and_rechecks_focus_and_zeroes_memory(self):
        import ctypes as ct

        a = self.area()
        a.client = Mock()
        a.copy = Mock(return_value=True)
        a.client.bits = ct.create_string_buffer(WIDTH * HEIGHT * 4)
        a.api.user.GetDC.return_value = 47
        self.assertEqual(a.read(), b"\x77" * (WIDTH * HEIGHT * 3))
        a.copy.assert_called_once_with(a.client.dc, 0, 0, WIDTH, HEIGHT, 47, 20, 22, 0x40CC0020)
        self.assertEqual(a.client.bits.raw, bytes(len(a.client.bits.raw)))
        a.api.user.GetForegroundWindow.side_effect = [1, 3]
        self.assertRaisesRegex(ValueError, "focus", a.read)
        self.assertEqual(a.api.user.ReleaseDC.call_count, 2)
        self.assertEqual(a.client.bits.raw, bytes(len(a.client.bits.raw)))
        a.api.user.GetForegroundWindow.side_effect = None
        a.copy.return_value = False
        self.assertRaisesRegex(ValueError, "copy", a.read)
        self.assertEqual(a.api.user.ReleaseDC.call_count, 3)
        self.assertEqual(a.client.bits.raw, bytes(len(a.client.bits.raw)))

    def test_marker_has_only_one_show_and_reports_the_exact_owner(self):
        a = self.area()
        marker = OutsideArrow(a.api)
        marker.process = Mock()
        marker.process.poll.return_value = None
        marker.process.pid = os.getpid() + 32
        marker.handle = 8
        marker.show()
        self.assertRaises(ValueError, marker.show)
        marker.process.stdin.write.assert_called_once_with(b"S")
        self.assertRaises(ValueError, marker.visible, a.rect)
        a.api.owner.return_value = marker.process.pid
        a.api.style.return_value = 0x080800A8
        a.api.keyed.return_value = True
        a.api.client_rect.side_effect = lambda h: (552, 268, 678, 332)
        self.assertTrue(marker.visible(a.rect))
        a.api.keyed.return_value = False
        self.assertRaises(ValueError, marker.visible, a.rect)
        marker.close()
        marker.close()
        marker.process.stdin.close.assert_called_once()
        marker.process.wait.assert_called_once()
        marker.process.terminate.assert_not_called()

    def test_marker_rejects_forged_or_partial_parent_messages(self):
        from aurora_buddy_overlay_marker import _read

        for value in (b"", b"123", b"[0, 1]\n", b"[false,5]\n", b"x" * 180):
            self.assertRaises(ValueError, _read, value)
        good = (json.dumps([os.getppid(), 23]) + "\n").encode()
        self.assertEqual(_read(good), (os.getppid(), 23))

    def test_failed_second_lease_and_early_escape_start_no_recording(self):
        from aurora_buddy_overlay_check import qualify

        first, second = Mock(), Mock()
        second.acquire.side_effect = ValueError("owned")
        with patch("aurora_buddy_overlay_check.setup"), patch(
            "aurora_buddy_overlay_check.DisplayLease", side_effect=[first, second]
        ), patch("tkinter.Tk") as root:
            self.assertRaisesRegex(ValueError, "owned", qualify, Mock())
            root.assert_not_called()
        first.close.assert_called_once()
        second.close.assert_not_called()
        w = object.__new__(CheckWindow)
        w.cancelled = False
        w.root = Mock()
        w.cancel()
        self.assertRaisesRegex(ValueError, "Cancelled by operator", w.pump)

    def test_clearance_requires_an_explicit_change_and_never_rewrites_clear(self):
        from aurora_buddy_point_trial import Clearance

        check = Clearance()
        self.assertFalse(check.report(True, 2.0))
        self.assertTrue(check.change(10.0))
        self.assertFalse(check.change(12.0))
        self.assertFalse(check.report(True, 8.0))
        self.assertTrue(check.report(True, 10.2))
        self.assertTrue(check.report(True, 10.8))
        self.assertFalse(check.report(False, 10.7))
        self.assertTrue(check.report(False, 11.7))
        self.assertFalse(check.report(True, 12.0))
        self.assertEqual(
            check.result(),
            dict(
                source="operator", view_changed=True, last_reported_visible_ms=800, reported_clear_ms=1700
            ),
        )

    def test_clearance_uses_no_capture_or_rearm(self):
        import tkinter as tk
        from aurora_buddy_point_trial import observe_clearance

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        panel = object.__new__(CheckWindow)
        panel.canvas = tk.Canvas(root, width=WIDTH, height=HEIGHT)
        panel.root = root
        panel.cancelled = False
        calls = []

        def choose(word):
            for b in panel.canvas.winfo_children():
                if word in b.cget("text"):
                    calls.append(word)
                    b.invoke()
                    return
            panel.cancel()

        for n, word in enumerate(("muted", "Arrow visible", "Gone now"), 1):
            root.after(100 * n, choose, word)
        root.after(1200, panel.cancel)
        with patch.object(CardArea, "read") as capture:
            result = observe_clearance(panel, Mock(), Mock())
            capture.assert_not_called()
        self.assertEqual(calls, ["muted", "Arrow visible", "Gone now"])
        self.assertGreater(result["reported_clear_ms"], result["last_reported_visible_ms"])

    def test_embedded_reminder_keeps_the_card_with_its_backdrop_and_replaces_instructions(self):
        import tkinter as tk
        from aurora_buddy_overlay_marker import FOOTER
        from aurora_buddy_point_trial import observe_clearance

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        panel = CheckWindow(root, Mock(), embedded=True)
        c = panel.canvas
        self.assertIs(c.winfo_toplevel(), root)
        self.assertIs(c.master.master, root)
        self.assertFalse(root.attributes("-topmost"))
        self.assertEqual(root.state(), "withdrawn")
        self.assertEqual(int(c.master.place_info()["height"]), HEIGHT + FOOTER)
        self.assertEqual(int(c.master.place_info()["width"]), WIDTH)
        panel.slot = c.create_image(0, 0, anchor="nw")
        panel.paint(plate(correction=True))
        # Inspect the actual Tk draw order without showing the window or taking a screenshot.
        panel.cancel()
        with patch.object(CardArea, "read") as capture:
            result = observe_clearance(panel, Mock(), Mock())
            capture.assert_not_called()
        self.assertFalse(result["view_changed"])
        self.assertEqual([c.type(i) for i in c.find_all()], ["image", "rectangle", "text", "window"])
        _, cover, caption, button = c.find_all()
        self.assertEqual(c.coords(cover), [0, 410, WIDTH, HEIGHT])
        self.assertTrue(c.itemcget(cover, "fill"))
        self.assertLess(c.bbox(button)[3], c.bbox(caption)[1])
        self.assertGreater(c.bbox(button)[1], 410)
        self.assertLess(c.bbox(caption)[3], HEIGHT)
        self.assertEqual(root.state(), "withdrawn")


class DeliveryTests(TestCase):
    def trial_fixture(
        self,
        destination,
        reads=(),
        *,
        correction=False,
        copy=False,
        lose_focus=False,
        seconds=None,
        finish_at=None
    ):
        """No real windows or provider. Advance the local timer without waiting."""
        from contextlib import ExitStack
        import aurora_buddy_point_trial as trial

        with ExitStack() as stack:

            def stub(owner, name):
                return stack.enter_context(patch.object(owner, name))

            api = stub(trial, "setup").return_value
            api.displays.return_value = [(1, True, (0, 0, 3840, 2160))]
            api.root.return_value = api.user.GetForegroundWindow.return_value = 77
            stub(trial, "DisplayLease")
            back = stub(trial.tk, "Tk").return_value
            back.winfo_screenheight.return_value = 2160
            toplevel = stub(trial.tk, "Toplevel")
            window = back if destination is None else toplevel.return_value
            stub(trial.tk, "Label")
            button = stub(trial.tk, "Button")
            panel = stub(trial, "CheckWindow").return_value
            panel.cancelled = False
            panel.root = window
            panel.api = api

            def press():
                if copy:
                    button.call_args_list[0].kwargs["command"]()
                start = button.call_args_list[1].kwargs["command"]
                start()
                start()
                if lose_focus:
                    api.user.GetForegroundWindow.return_value = 99

            panel.pump.side_effect = press
            area = stub(trial, "CardArea")
            area.return_value.read.side_effect = reads
            admit = stub(trial, "admitted")
            clearance = stub(trial, "observe_clearance")
            clearance.return_value = {}
            clock = stub(trial, "time")
            now = [100.0]
            clock.perf_counter.side_effect = lambda: now[0]
            clock.sleep.side_effect = lambda seconds: now.__setitem__(0, now[0] + seconds)
            if finish_at is not None:

                def finish_twice():
                    if now[0] >= 100.02 + finish_at and button.call_count >= 3:
                        finish = button.call_args_list[2].kwargs
                        self.assertEqual(finish["text"], "Finish card")
                        finish["command"]()
                        finish["command"]()

                window.update.side_effect = finish_twice
            with redirect_stdout(StringIO()):
                result = trial.run(destination, correction=correction, seconds=seconds)
            back.destroy.assert_called_once()
            if result["end_reason"] == "operator finish":
                clearance.assert_not_called()
            else:
                clearance.assert_called_once()
            panel.paint.assert_called_once()
            hints = [row.kwargs.get("text", "") for row in panel.canvas.create_text.call_args_list]
            if correction:
                self.assertEqual(button.call_count, 3)
                self.assertTrue(any("After GO" in hint and "Ctrl+Shift+Space" in hint for hint in hints))
                self.assertTrue(any(trial.FOLLOW_UP in hint for hint in hints))
                self.assertNotIn("Ctrl+Shift+Space", trial.CORRECTION_REQUEST)
            else:
                self.assertFalse(any(trial.FOLLOW_UP in hint for hint in hints))
            if copy:
                window.clipboard_clear.assert_called_once()
                window.clipboard_append.assert_called_once_with(
                    trial.CORRECTION_REQUEST if correction else REQUEST
                )
                window.clipboard_get.assert_not_called()
            else:
                window.clipboard_clear.assert_not_called()
            if destination is None:
                toplevel.assert_not_called()
                trial.CheckWindow.assert_called_once_with(back, api, embedded=True)
                area.assert_not_called()
                admit.assert_not_called()
            else:
                toplevel.assert_called_once_with(back)
                trial.CheckWindow.assert_called_once_with(window, api)
                area.assert_called_once()
                area.return_value.close.assert_called_once()
                admit.assert_called_once()
            return result, area.return_value.read.call_count

    def test_correction_is_one_bounded_reminder_even_on_repeated_start(self):
        for copy in (True, False):
            result, calls = self.trial_fixture(None, correction=True, copy=copy)
            self.assertEqual(result["trial"], "correction")
            self.assertEqual(result["limit_seconds"], 18)
            self.assertTrue(18 <= result["seconds"] < 18.1)
            self.assertEqual(result["end_reason"], "timer")
            self.assertEqual(calls, 0)
            self.assertIsNone(result["correction_observed"])
            self.assertEqual(result["provider_status"], "unknown")
            self.assertFalse(result["trace_saved"])
            self.assertEqual(result["clearance_outcome"], "not_checked")

    def test_late_first_arrow_has_no_new_send_prompt_or_clock_extension(self):
        import aurora_buddy_point_trial as trial

        for stall in (15, 17.8, 18.2):
            with self.subTest(stall=stall), patch.object(trial, "time") as clock, patch.object(
                trial, "CardArea"
            ) as capture, patch.object(trial.tk, "Button"):
                now = [0.0]
                panel = Mock(cancelled=False)
                panel.api.user.GetForegroundWindow.return_value = panel.api.root.return_value = 42
                timer = Mock()
                clock.perf_counter.side_effect = lambda: now[0]
                clock.sleep.side_effect = lambda seconds: now.__setitem__(0, now[0] + seconds)
                panel.root.update.side_effect = lambda: now.__setitem__(0, max(now[0], stall))
                result, seen = trial.observe_field(panel, timer, Mock(), None, False, correction=True)
                self.assertIsNone(seen)
                capture.assert_not_called()
                self.assertEqual(result["end_reason"], "timer")
                self.assertLess(abs(result["seconds"] - max(18, stall)), 0.06)
                messages = [call.kwargs["text"] for call in timer.configure.call_args_list]
                self.assertEqual(bool(messages), stall < 18)
                for text in messages:
                    self.assertIn("Stop", text)
                    self.assertNotIn("GO", text)
                    self.assertNotIn("Paste", text)

    def test_longer_limit_and_immediate_finish_are_distinct_from_an_observed_correction(self):
        for limit, finish in ((55, None), (55, 6.2), (55, 24), (55, 53), (15, None), (18, 0.1)):
            with self.subTest(limit=limit, finish=finish):
                receipt, calls = self.trial_fixture(None, correction=True, seconds=limit, finish_at=finish)
                self.assertEqual(calls, 0)
                self.assertEqual(receipt["limit_seconds"], limit)
                self.assertAlmostEqual(receipt["seconds"], finish or limit, delta=0.06)
                self.assertEqual(receipt["end_reason"], "operator finish" if finish else "timer")
                self.assertEqual(receipt["card_clicks"], 0)
                self.assertFalse(receipt["trace_saved"])
                self.assertEqual(receipt["provider_status"], "unknown")
                self.assertIsNone(receipt["correction_observed"])

    def test_only_explicit_correction_accepts_an_optional_bounded_timer(self):
        import aurora_buddy_point_trial as trial

        with patch.object(trial, "setup") as setup:
            for bad in (True, 14, 56, "55", 15.2, float("nan"), float("inf")):
                self.assertRaises(ValueError, trial.run, correction=True, seconds=bad)
            self.assertRaises(ValueError, trial.run, seconds=55)
            setup.assert_not_called()
        with patch.object(trial, "execute", return_value=0) as launch, redirect_stderr(StringIO()):
            self.assertEqual(main(["--correction-trial", "--seconds", "55"]), 0)
            launch.assert_called_once_with(correction=True, seconds=55)
            launch.reset_mock()
            for other in (
                "--correction-trial --seconds 14",
                "--correction-trial --seconds 56",
                "--pointing-trial --seconds 55",
                "--correction-trial --seconds 55 --voice-track",
            ):
                self.assertRaises(SystemExit, main, other.split())
            launch.assert_not_called()

    def test_correction_does_not_leak_follow_up_in_the_original_request_or_live_hints(self):
        import aurora_buddy_point_trial as trial

        self.assertIn("Review", trial.CORRECTION_REQUEST)
        self.assertNotIn("preview", trial.CORRECTION_REQUEST.lower())
        self.assertIn("Preview", trial.FOLLOW_UP)
        with patch.object(trial, "_text") as paint:
            trial.plate(correction=True)
        for call in paint.call_args_list:
            self.assertNotIn("preview", call.args[3].lower())
        self.assertRaisesRegex(
            ValueError, "focus", self.trial_fixture, None, correction=True, lose_focus=True
        )

    def test_correction_has_no_capture_path_or_combined_launcher(self):
        import aurora_buddy_point_trial as trial

        with patch.object(trial, "setup") as setup, patch.object(trial, "CardArea") as area:
            self.assertRaises(ValueError, trial.run, self.folder / "trace.png", correction=True)
            self.assertRaises(
                ValueError, trial.observe_field, Mock(), Mock(), Mock(), plate(), True, correction=True
            )
            setup.assert_not_called()
            area.assert_not_called()
        with patch.object(trial, "execute", return_value=0) as launch, redirect_stderr(StringIO()):
            self.assertEqual(main(["--correction-trial", "--correction-trial"]), 0)
            launch.assert_called_once_with(correction=True)
            launch.reset_mock()
            for other in (
                "--pointing-trial",
                "--rehearse-focus",
                "--codex",
                "--continuous",
                "--headless",
                "--demo",
                "--frame x.png",
                "--voice-track",
                "--track-visual",
                "--track-dom",
                "--track-card",
                "--track-uia",
                "--dom-target review",
                "--record-card x",
                "--verify-card x",
                "--rehearse-correction",
                "--verify-correction x",
                "--qualify-overlay x",
                "--verify-overlay x",
                "--seconds 60",
                "x.png",
            ):
                self.assertRaises(SystemExit, main, ["--correction-trial", *other.split()])
            self.assertRaises(SystemExit, main, ["--correction-trial", "--character", "Cinder owl"])
            launch.assert_not_called()

    def test_correction_lease_conflict_cannot_open_a_second_card(self):
        import aurora_buddy_point_trial as trial

        first, second = Mock(), Mock()
        second.acquire.side_effect = ValueError("busy")
        with patch.object(trial, "setup") as setup, patch.object(
            trial, "DisplayLease", side_effect=[first, second]
        ), patch.object(trial.tk, "Tk") as root:
            setup.return_value.displays.return_value = [1]
            self.assertRaisesRegex(ValueError, "busy", trial.run, correction=True)
            root.assert_not_called()
            first.close.assert_called_once()
            second.close.assert_not_called()

    def test_reminder_with_no_trace_has_no_screen_reads(self):
        result, calls = self.trial_fixture(None)
        self.assertEqual(calls, 0)
        self.assertEqual(result["stop_reason"], "timer")
        self.assertTrue(12 <= result["seconds"] < 12.1)
        self.assertEqual(result["provider_status"], "unknown")

    def test_lost_focus_stops_all_reads_and_records_reason_and_time(self):
        path = self.folder / "trial.png"
        result, calls = self.trial_fixture(path, [plate().tobytes(), ValueError("The card lost focus.")])
        self.assertEqual(calls, 2)
        self.assertEqual(result["field_reads"], 1)
        self.assertEqual(result["sampling_stopped_ms"], 55)
        self.assertEqual(result["stop_reason"], "The card lost focus.")
        self.assertFalse(result["trace_saved"] or path.exists())

    def test_approved_trace_saves_one_silhouette_and_cannot_repeat(self):
        path = self.folder / "trial.png"
        result, calls = self.trial_fixture(path, [reference(plate(), True)])
        self.assertEqual(calls, 1)
        self.assertTrue(result["trace_saved"])
        self.assertEqual(result["red_bounds"], (541, 259, 652, 298))
        self.assertRaises(ValueError, run, path)
        with Image.open(path) as picture:
            self.assertEqual(picture.size, (WIDTH, HEIGHT))

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name).resolve()
        self.dest = self.folder / "test.mp4"

    def test_source_launchers_are_explicit_mutually_exclusive_and_silent(self):
        with patch.object(recording, "execute", return_value=0) as rec, patch(
            "aurora_buddy_point_trial.execute", return_value=0
        ) as trial, redirect_stderr(StringIO()):
            for flag in ("--qualify-overlay", "--verify-overlay"):
                self.assertEqual(main([flag, str(self.dest)]), 0)
                rec.assert_called_once_with(
                    self.dest, record=flag == "--qualify-overlay", voice=False, external=True
                )
                rec.reset_mock()
            self.assertEqual(main(["--pointing-trial"]), 0)
            trial.assert_called_once_with(None)
            trial.reset_mock()
            self.assertEqual(main(["--pointing-trial", "new.png"]), 0)
            trial.assert_called_once_with(Path("new.png"))
            trial.reset_mock()
            for flag in ("--qualify-overlay", "--verify-overlay", "--pointing-trial"):
                for more in (
                    ["--codex"],
                    ["--seconds", "15"],
                    ["--continuous"],
                    ["--demo"],
                    ["--headless"],
                    ["--voice-track"],
                    ["--frame", "x.png"],
                    ["--record-card", "r.mp4"],
                    ["--verify-card", "r.mp4"],
                    ["--track-visual"],
                    ["--track-dom"],
                    ["--track-uia"],
                    ["--track-card"],
                    ["--dom-target", "review"],
                    ["--character", "Cinder owl"],
                    ["--rehearse-correction"],
                    ["--verify-correction", "r.mp4"],
                ):
                    self.assertRaises(SystemExit, main, [flag, "test", *more])
            self.assertRaises(SystemExit, main, ["--pointing-trial", "--qualify-overlay", "x.mp4"])
            self.assertRaises(SystemExit, main, ["--verify-overlay", "x.mp4", "--qualify-overlay", "x.mp4"])
            rec.assert_not_called()
            trial.assert_not_called()

    def test_existing_destination_or_wrong_format_never_opens_a_window(self):
        self.dest.write_bytes(b"keep")
        old = self.dest.with_suffix(".png")
        old.write_bytes(b"also keep")
        with patch("aurora_buddy_point_trial.setup") as gui, patch(
            "aurora_buddy_overlay_check.qualify"
        ) as capture:
            self.assertRaises(ValueError, run, old)
            self.assertRaises(ValueError, run, self.dest)
            for name in (self.dest, self.folder / "new.png"):
                self.assertRaises(ValueError, recording.run, name, record=True, voice=False, external=True)
            gui.assert_not_called()
            capture.assert_not_called()
        self.assertEqual(old.read_bytes(), b"also keep")
        self.assertEqual(self.dest.read_bytes(), b"keep")

    def test_interrupted_capture_never_falls_back_to_drawing(self):
        with patch(
            "aurora_buddy_overlay_check.qualify", side_effect=RuntimeError("focus lost")
        ), patch.object(recording, "capture") as native, patch.object(
            recording, "LocalMedia"
        ) as media, patch.object(
            recording, "publish"
        ) as publish, redirect_stdout(
            StringIO()
        ) as output:
            media.return_value.jobs = []
            self.assertEqual(main(["--qualify-overlay", str(self.dest)]), 2)
            native.assert_not_called()
            media.return_value.encode.assert_not_called()
            publish.assert_not_called()
            self.assertFalse(self.dest.exists())
            self.assertFalse(Path(json.loads(output.getvalue().splitlines()[0])["temp"]).exists())

    def test_invalid_playback_prevents_publication(self):
        with patch("aurora_buddy_overlay_check.qualify", return_value={}), patch.object(
            recording, "LocalMedia"
        ) as media, patch.object(recording, "publish") as publish, redirect_stdout(StringIO()):
            media.return_value.jobs = []
            media.return_value.verify.side_effect = ValueError("missing marker")
            self.assertEqual(main(["--qualify-overlay", str(self.dest)]), 2)
            self.assertTrue(media.return_value.verify.call_args.kwargs["external"])
            publish.assert_not_called()

    def test_verification_never_starts_cues_or_a_marker(self):
        self.dest.write_bytes(b"verify")
        with patch("aurora_buddy_overlay_check.qualify") as source, patch.object(
            recording, "LocalMedia"
        ) as media, patch.object(recording, "publish") as publish, redirect_stdout(StringIO()):
            media.return_value.jobs = []
            media.return_value.verify.return_value = {"decoded_frames": COUNT}
            self.assertEqual(main(["--verify-overlay", str(self.dest)]), 0)
            media.return_value.verify.assert_called_once_with(self.dest, voice=False, external=True)
            media.return_value.encode.assert_not_called()
            source.assert_not_called()
            publish.assert_not_called()

    def test_wrong_tracks_and_conflicting_modes_are_refused_before_decode(self):
        media = object.__new__(LocalMedia)
        media.run = Mock()
        for extra in (dict(voice=True), dict(voice=False, correction=True)):
            self.assertRaises(ValueError, media.verify, self.dest, external=True, **extra)
            self.assertRaises(ValueError, recording.run, self.dest, record=True, external=True, **extra)
        media.run.assert_not_called()
