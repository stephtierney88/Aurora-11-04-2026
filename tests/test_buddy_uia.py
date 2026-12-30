"""ST3. Synthetic authority tests and offline Win32/UIA fixtures with no input injection."""

from __future__ import annotations

from dataclasses import replace
from contextlib import redirect_stderr
from io import BytesIO, StringIO
import os
import time
import tkinter as tk
from unittest import TestCase, skipUnless
from unittest.mock import patch, Mock

from aurora_buddy_targets import Rect, TargetRegistry, TargetLost
from aurora_buddy_guide import PracticeGuide
from aurora_buddy_win32 import ButtonSurface, Control, WindowProof
from aurora_buddy_uia import UiaTargets
from aurora_buddy_uia_reader import AccessibilityReader
from aurora_buddy_uia_practice import WindowsPractice
from aurora_little_buddy import main

SIZE = (960, 540)


def layout(scale=3, x=-2700, y=120):
    def box(left, top, right, bottom):
        return Rect(x + left * scale, y + top * scale, x + right * scale, y + bottom * scale)

    preview = Control(33, 410, box(300, 238, 490, 318), True, False)
    review = Control(34, 420, box(676, 238, 866, 318), True, False)
    return WindowProof(
        901, 31, 32, box(0, 0, *SIZE), SIZE, 96, True, (("preview", preview), ("review", review))
    )


def response(proof, seq):
    items = [
        dict(
            name=name.title(),
            id=str(1001 + i),
            pid=proof.pid,
            role=50000,
            bounds=list(ctrl.bounds.xyxy),
            offscreen=False,
            handle=ctrl.handle,
            runtime=f"42.{ctrl.handle}",
        )
        for i, (name, ctrl) in enumerate(proof.controls)
    ]
    return dict(
        seq=seq,
        canvas=proof.canvas,
        pid=proof.pid,
        bounds=list(proof.client.xyxy),
        runtime="42.32",
        items=items,
    )


class WindowContracts(TestCase):
    def setUp(self):
        self.now = 10.0
        self.clock = lambda: self.now
        self.registry = TargetRegistry(clock=self.clock)
        self.surface = object.__new__(ButtonSurface)
        self.surface.closed = False
        self.surface.listener = None
        self.surface.parent = 32
        self.surface.changes = 0
        self.surface.proof = Mock(return_value=layout())
        reader = patch("aurora_buddy_uia.AccessibilityReader")
        self.reader = reader.start()
        self.addCleanup(reader.stop)

    def setup_guide(self, proof=None):
        self.surface.proof.return_value = proof or layout()
        self.source = UiaTargets(self.surface, self.registry)
        self.guide = PracticeGuide(self.source, "review", SIZE, clock=self.clock, wall=self.clock)
        self.addCleanup(self.guide.close)
        self.seq = 0
        self.now += 0.02
        self.measure()
        return self.guide.start()

    def measure(self, proof=None, edit=None, age=0.0):
        if proof is not None:
            self.surface.proof.return_value = proof
        self.seq += 1
        data = response(self.surface.proof.return_value, self.seq)
        if edit:
            edit(data)
        self.source.request()
        self.source.reader.poll.return_value = (self.now - age, data)
        return self.source.poll()

    def gone(self):
        status = self.guide.link.status()
        self.assertFalse(
            status["targets"] or status["watching"] or status["smart_arrows"] or status["pending"]
        )
        self.assertNotIn("button", status["revisions"])
        self.assertFalse(status["display_confirmed"])

    def test_dpi_negative_origin_and_physical_edges_are_mapped_once(self):
        for scale in (1, 1.25, 1.5, 2, 3):
            with self.subTest(scale=scale):
                row = self.setup_guide(layout(scale))
                self.assertEqual(row["source"], "windows.uia")
                self.assertEqual(row["surface"], "practice")
                self.assertEqual(row["display_bounds"], (676, 238, 866, 318))
                self.assertEqual(self.source.metrics["physical_per_canvas_unit"], (scale, scale))
                self.assertEqual(row["normalized"], (704, 441, 902, 589))
                self.guide.close()

    def test_scroll_and_move_preserve_one_lifetime_and_duplicate_reservations(self):
        first = self.setup_guide()
        original = self.guide.board.suggestions[0]
        proof = layout(x=300, y=-100)
        preview, (key, button) = proof.controls
        moved = replace(button, bounds=Rect(2100, 500, 2670, 740))
        frame = self.measure(replace(proof, controls=(preview, (key, moved))))
        row = self.guide.update()
        self.assertEqual(first["instance"], row["instance"])
        self.assertEqual(row["display_bounds"], (600, 200, 790, 280))
        self.assertEqual(row["mark_revision"], 2)
        current, arrow = self.guide.board.suggestions
        self.assertEqual((original.key, original.expires), (current.key, current.expires))
        self.assertEqual(current.points, arrow.points)
        self.assertEqual(self.guide.board.motion.watch.target.find(self.guide.board.suggestions), current)
        self.assertEqual(self.guide.link.delivered, 3)
        self.assertTrue(self.guide.duplicate_suppressed)
        self.assertRaises(ValueError, self.guide.link.submit, dict(id="button", visual=["pin", 1, 2]))
        self.assertEqual(self.registry.publish(frame), "duplicate")
        self.assertRaises(ValueError, self.registry.publish, replace(frame, elements=()))
        self.assertRaises(TargetLost, self.guide.start)

    def test_stale_reordered_or_substituted_window_cannot_publish(self):
        for changes in (
            dict(seq=1),
            dict(seq=3),
            dict(seq=True),
            dict(pid=99),
            dict(canvas=30),
            dict(bounds=[]),
            dict(runtime="42.700"),
            dict(runtime=""),
            dict(other=3),
        ):
            with self.subTest(changes=changes):
                self.setup_guide()
                self.assertRaises(ValueError, self.measure, edit=lambda row: row.update(changes))
                self.gone()
                self.assertTrue(self.source.closed)
                self.guide.close()
        self.setup_guide()
        self.now += 0.75
        self.assertRaises(TargetLost, self.measure, age=0.5)
        self.gone()

    def test_missing_or_inconsistent_control_information(self):
        for change in (
            dict(pid=123),
            dict(handle=33),
            dict(handle=True),
            dict(id="1005"),
            dict(role=50033),
            dict(bounds=[]),
            dict(bounds=[0, 0, 0, 5]),
            dict(bounds=[1, 2, 3, 4]),
            dict(bounds=[0, 0, 12, float("nan")]),
            dict(runtime=""),
            dict(offscreen="false"),
            dict(extra=1),
        ):
            with self.subTest(change=change):
                self.setup_guide()
                self.assertRaises(ValueError, self.measure, edit=lambda row: row["items"][1].update(change))
                self.gone()
                self.guide.close()

    def test_ambiguity_and_loss_do_not_retarget_or_erase_unrelated_ink(self):
        for mutate in (
            lambda d: d["items"].append(dict(d["items"][1], handle=98, id="1098")),
            lambda d: d["items"][1].update(name="Preview"),
            lambda d: d["items"][1].update(offscreen=True),
            lambda d: d["items"].pop(),
        ):
            with self.subTest(mutate=mutate):
                self.setup_guide()
                board = self.guide.board
                board.draw("box", (15, 15, 55, 55))
                saved = board.ink
                self.guide.link.submit(dict(id="independent", visual=["pin", 40, 60]))
                self.guide.link.advance()
                self.measure(edit=mutate)
                self.measure()
                self.assertRaises(TargetLost, self.guide.update)
                self.gone()
                self.assertEqual(board.ink, saved)
                self.assertEqual(self.guide.link.status()["revisions"], {"independent": 1})
                self.guide.close()

    def test_both_native_birth_and_uia_instance_matter_even_when_handles_are_recycled(self):
        for field in ("birth", "runtime", "covered", "visible"):
            with self.subTest(field=field):
                self.setup_guide()
                preview, (key, b) = layout().controls
                if field == "runtime":
                    self.measure(edit=lambda d: d["items"][1].update(runtime="42.99"))
                else:
                    new = replace(b, **{field: {"birth": 950, "covered": True, "visible": False}[field]})
                    self.measure(replace(layout(), controls=(preview, (key, new))))
                self.assertRaises(TargetLost, self.guide.update)
                self.gone()
                self.guide.close()

    def test_focus_loss_view_replacement_dpi_change_and_offscreen_exit(self):
        self.setup_guide()
        self.measure(replace(layout(), foreground=False))
        self.assertRaisesRegex(TargetLost, "inactive", self.guide.update)
        self.gone()
        self.guide.close()
        for change in (
            dict(window=23),
            dict(canvas=40),
            dict(pid=98),
            dict(dpi=144),
            dict(size=(965, 540)),
        ):
            with self.subTest(change=change):
                self.setup_guide()
                self.assertRaises(TargetLost, self.measure, replace(layout(), **change))
                self.gone()
                self.guide.close()
        self.setup_guide()
        proof = layout()
        preview, (key, b) = proof.controls
        self.measure(
            replace(proof, controls=(preview, (key, replace(b, bounds=Rect(-2800, 200, -2200, 300)))))
        )
        self.assertRaises(TargetLost, self.guide.update)
        self.gone()

    def test_window_change_during_read_fails_closed(self):
        self.setup_guide()
        self.source.request()
        self.surface.proof.return_value = layout(x=40)
        self.source.reader.poll.return_value = (self.now, response(layout(), 2))
        self.assertRaisesRegex(TargetLost, "during", self.source.poll)
        self.gone()
        self.assertIsNone(self.surface.listener)

    def test_takeover_close_and_restart_preserve_generation_fence(self):
        row = self.setup_guide()
        old = self.source
        self.assertRaises(ValueError, UiaTargets, self.surface, TargetRegistry())
        self.assertRaises(ValueError, UiaTargets, Mock(), TargetRegistry())
        self.guide.board.place(12, 12)
        self.measure()
        self.assertRaises(TargetLost, self.guide.update)
        self.gone()
        self.guide.close()
        fresh = self.setup_guide()
        self.assertNotEqual(row["generation"], fresh["generation"])
        old.close()
        self.assertRaises(TargetLost, old.poll)
        self.assertIs(self.surface.listener, self.source)
        self.assertEqual(self.guide.link.delivered, 3)
        self.guide.link.disarm()
        self.assertRaises(TargetLost, self.guide.update)
        self.gone()

    def test_startup_failure_releases_ownership(self):
        self.reader.side_effect = OSError("no helper")
        self.assertRaises(OSError, UiaTargets, self.surface, self.registry)
        self.assertIsNone(self.surface.listener)
        self.reader.side_effect = None
        self.setup_guide()
        self.assertEqual(self.guide.link.delivered, 3)


class ReaderChecks(TestCase):
    def reader(self, body=b""):
        r = object.__new__(AccessibilityReader)
        r.ready = True
        r.serial = 1
        r.pending = 1.0
        r.deadline = 1.5
        r.closed = False
        r.pipe = 1
        r.clock = lambda: 1.1
        r.buffer = bytearray()
        r.process = Mock()
        r.process.poll.return_value = None
        r.process.stdout = BytesIO(body)

        def peek(handle, buf, maxbytes, n, available, left):
            available._obj.value = len(r.process.stdout.getvalue()) - r.process.stdout.tell()
            return True

        r.peek = peek
        return r

    def test_one_partial_response_only(self):
        reader = self.reader(b'{"seq":')
        self.assertIsNone(reader.poll())
        reader.process.stdout = BytesIO(b"1}\r\n")
        self.assertEqual(reader.poll(), (1.0, {"seq": 1}))
        self.assertIsNone(reader.pending)
        reader.process.stdout = BytesIO(b'{"seq":1}\n')
        self.assertRaises(TargetLost, reader.poll)

    def test_timeout_malformed_oversized_duplicate_or_wrong_order(self):
        for raw in (
            b'{"seq":0}\n',
            b'{"seq":true}\n',
            b'{"seq":1,"seq":1}\n',
            b"{}\n{}\n",
            b"[" * 8700,
            b"hello\n",
            b"[]\n",
        ):
            self.assertRaises(ValueError, self.reader(raw).poll)
        reader = self.reader()
        self.assertRaises(TargetLost, reader.request)
        reader.deadline = 1.0
        self.assertRaisesRegex(TargetLost, "timed out", reader.poll)
        reader.process.poll.return_value = 1
        self.assertRaisesRegex(TargetLost, "stopped", reader.poll)

    def test_only_explicit_windows_mode(self):
        with patch("aurora_buddy_uia_practice.launch", return_value=0) as launch, redirect_stderr(
            StringIO()
        ):
            self.assertEqual(main(["--track-uia"]), 0)
            for flags in (
                ["--track-dom"],
                ["--track-card"],
                ["--record-card", "a.mp4"],
                ["--verify-card", "b.mp4"],
                ["--headless"],
                ["--frame", "a.png"],
                ["--dom-target", "preview"],
                ["--voice-track"],
                ["--codex"],
                ["--demo"],
                ["--continuous"],
                ["--seconds", "35"],
                ["--character", "Cinder owl"],
            ):
                self.assertRaises(SystemExit, main, ["--track-uia", *flags])
            launch.assert_called_once_with()


@skipUnless(os.name == "nt", "Requires an owned Win32 practice card.")
class NativeWindowsTests(TestCase):
    """Actual UI Automation and native buttons. Never force focus, send input or capture pixels."""

    def setUp(self):
        self.root = root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        root.attributes("-alpha", 0)
        self.app = app = WindowsPractice(root)
        self.addCleanup(app.close)
        root.deiconify()
        root.update_idletasks()
        app.open()
        root.update()
        self.surface = app.surface

    def spin(self, check, timeout=8):
        until = time.perf_counter() + timeout
        while time.perf_counter() < until:
            self.root.update()
            result = check()
            if result:
                return result
            time.sleep(0.004)
        self.fail("Timed out while pumping the owned window.")

    def source(self):
        session = UiaTargets(self.surface, TargetRegistry(clock=time.perf_counter))
        self.addCleanup(session.close)
        self.spin(lambda: session.poll() or session.reader.ready)
        return session

    def read(self, session):
        session.request()
        return self.spin(session.poll)

    def test_two_measured_roles_event_delivery_and_actual_same_place_replacement(self):
        s = self.source()
        first = self.read(s)
        self.assertEqual([e.object_id for e in first.elements], ["preview", "review"])
        self.assertEqual(first.mapping.surface, "practice")
        self.assertEqual(first.mapping.bounds(first.elements[1].bounds)[0], Rect(676, 238, 866, 318))
        old = self.surface.changes
        self.surface.position("review", 636, 194)
        self.spin(lambda: self.surface.changes > old)
        second = self.read(s)
        self.assertEqual(first.elements[1].instance, second.elements[1].instance)
        self.assertEqual(second.mapping.bounds(second.elements[1].bounds)[0], Rect(636, 194, 826, 274))
        self.surface.replace("review")
        self.root.update()
        last = self.read(s)
        self.assertNotEqual(second.elements[1].instance, last.elements[1].instance)
        self.assertEqual(second.elements[1].bounds, last.elements[1].bounds)
        self.assertTrue(s.metrics["events"])
        s.close()
        self.assertIsNotNone(s.reader.process.poll())
        self.assertFalse(s.reader.job.handle)
        self.assertFalse(self.surface.listener)
        self.app.close()
        self.assertFalse(self.surface.hook)

    def test_offline_ownership_cover_and_foreground_stop(self):
        surface = self.surface
        self.assertRaises(ValueError, ButtonSurface, self.app.c)
        with patch.object(surface, "active", return_value=False):
            self.app.start("review")
            self.assertFalse(self.app.guide or self.app.timer)
            self.assertIn("forward", self.app.c.itemcget(self.app.card.copy, "text"))
        with patch.object(surface, "active", return_value=True), patch.object(
            surface, "_clear", return_value=True
        ):
            self.app.starts[0].invoke()
            g = self.app.guide
            self.app.start("preview")
            self.assertIs(self.app.guide, g)
            self.spin(lambda: self.app.last)
            self.app.change("move")
            self.spin(lambda: self.app.last and self.app.last["mark_revision"] == 2)
            self.assertEqual(g.link.delivered, 3)
            self.assertTrue(g.duplicate_suppressed)
            self.assertTrue(self.app.c.find_withtag("ink"))
        with patch.object(surface, "active", return_value=False):
            self.spin(lambda: not self.app.guide)
        self.assertFalse(self.app.c.find_withtag("ink") or self.app.timer)
        self.assertTrue(g.link.closed)
        self.assertIsNotNone(g.source.reader.process.poll())
        surface.cover("review")
        self.root.update()
        proof = surface.proof()
        self.assertFalse(surface._clear(surface.live["review"][0], dict(proof.controls)["review"].bounds))
        surface.uncover()

    def test_shutdown_while_starting_and_duplicate_close(self):
        with patch.object(self.surface, "active", return_value=True):
            self.app.start("preview")
            source = self.app.guide.source
            self.app.end.invoke()
            self.assertIsNotNone(source.reader.process.poll())
            self.assertIsNone(self.app.timer)
            self.assertIsNone(self.surface.listener)
            self.app.close()
            self.app.close()
            self.assertFalse(self.surface.live or self.surface.hook)

    def test_reader_exit_cannot_reissue_pending_request(self):
        source = self.source()
        source.request()
        source.reader.job.close()
        source.reader.process.wait(timeout=3)
        self.assertRaises(TargetLost, source.poll)
        self.assertFalse(self.surface.listener)
        self.assertRaises(TargetLost, source.request)

    def test_unowned_handle_refuses_and_surface_close_stops_pending_worker(self):
        self.assertRaises(ValueError, AccessibilityReader, self.surface.parent)
        source = self.source()
        source.request()
        self.surface.close()
        self.assertTrue(source.closed)
        self.assertIsNotNone(source.reader.process.poll())
        self.assertIsNone(self.surface.hook)
        self.assertFalse(self.surface.live)
        self.assertRaises(TargetLost, source.poll)

    def test_title_badge_keyboard_and_toolbar_fit(self):
        self.assertTrue(self.root.title().startswith(self.app.badge))
        self.assertEqual(self.app.c.itemcget(self.app.card.time, "text"), self.app.badge)
        self.assertTrue(self.root.bind("<Escape>"))
        self.assertTrue(self.root.bind("<Return>"))
        controls = self.app.starts + self.app.actions + [self.app.end, self.app.info]
        self.assertTrue(all(widget.winfo_ismapped() for widget in controls))
        for a, b in zip(controls, controls[1:]):
            self.assertLessEqual(a.winfo_x() + a.winfo_width(), b.winfo_x())
        self.assertLessEqual(controls[-1].winfo_x() + controls[-1].winfo_width(), 960)
