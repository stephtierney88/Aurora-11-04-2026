"""Offline handoff, cancellation and saved-picture acceptance checks."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch, Mock

import numpy as np

from aurora_buddy_correction import Correction, rehearse, START, CHANGE, STALE, QUEUE, STOP, LATE, COUNT
from aurora_buddy_correction_card import render, inspect_correction, verify_take
from aurora_buddy_playback import LocalMedia
from aurora_buddy_targets import TargetLost
from aurora_little_buddy import main
import aurora_buddy_recording as studio


class PassTests(TestCase):
    def setUp(self):
        self.take = Correction()
        self.addCleanup(self.take.close)

    def step(self, n):
        for i in range(self.take.index + 1, n + 1):
            state = self.take.advance(i)
        return state

    def test_one_session_releases_the_old_binding_before_a_new_selection(self):
        before = self.step(CHANGE - 1)
        generation = self.take.link.generation
        old = self.take.selection
        state = self.step(CHANGE)
        new = self.take.selection
        self.assertEqual(generation, self.take.link.generation)
        self.assertEqual(before["watching"], "review")
        self.assertEqual(state["watching"], "preview")
        self.assertEqual(set(state["targets"]), {"preview"})
        self.assertEqual(set(state["smart_arrows"]), {"preview-arrow"})
        self.assertEqual(state["revisions"], {"preview": 1, "preview-arrow": 1})
        self.assertNotEqual(old.current().identity, new.current().identity)
        self.assertEqual(old.current().revision, new.current().revision)
        old_end, clear, fresh = self.take.events[-3:]
        self.assertEqual([r["target"] for r in (old_end, clear, fresh)], ["review", None, "preview"])
        self.assertEqual({r["frame"] for r in (old_end, clear, fresh)}, {CHANGE + 1})
        self.assertFalse(clear["arrows"] or clear["watching"])
        self.assertEqual(state["delivered"], 7)
        self.assertFalse(state["display_confirmed"] or state["audio_confirmed"])

    def test_expired_target_and_old_revision_skip_after_movement_without_renewal(self):
        self.step(CHANGE)
        marks = self.take.board.suggestions
        stale = self.step(STALE)
        self.assertGreater(stale["revisions"]["preview"], 1)
        self.assertEqual(stale["pending"], 0)
        self.assertEqual(stale["watching"], "preview")
        self.assertEqual(stale["dropped"], 2)
        self.assertEqual(stale["skipped_stale"], 2)
        for before, after in zip(marks, self.take.board.suggestions):
            self.assertEqual((before.key, before.expires), (after.key, after.expires))
        event = self.take.events[-1]
        self.assertEqual(
            [(x["id"], x["decision"]) for x in event["deliveries"]],
            [("old-target", "skipped"), ("old-revision", "skipped")],
        )
        for name in (
            "duplicate_snapshot",
            "older_snapshot_refused",
            "conflicting_snapshot_refused",
            "stale_selection_refused",
            "conflicting_id_refused",
        ):
            self.assertTrue(event[name])
        self.assertRaises(
            ValueError, self.take.link.submit, dict(id="old-target", visual=["point_at", "preview@1"])
        )

    def test_every_duplicate_frame_and_request_is_inert(self):
        for i in range(COUNT):
            now = self.take.advance(i)
            prior = list(self.take.events)
            self.assertEqual(self.take.advance(i), now)
            self.assertEqual(self.take.events, prior)
        self.assertEqual(self.take.repeats, 13)
        self.assertEqual(now["delivered"], 7)
        self.assertEqual(now["dropped"], 4)

    def test_out_of_order_input_cannot_skip_to_stop_or_replay_a_completed_pass(self):
        before = self.step(START)
        for index in (-1, 0, START - 1, START + 2, STOP, True, 1.0, COUNT):
            self.assertRaises(ValueError, self.take.advance, index)
        self.assertEqual(self.take.advance(START), before)
        self.step(COUNT - 1)
        self.take.close()
        self.assertRaises(ValueError, self.take.advance, COUNT - 1)

    def test_stopped_session_clears_both_channels_and_reservations_survive_rearm(self):
        pending = self.step(STOP - 1)
        previous = self.take.link.generation
        self.assertEqual(pending["pending"], 2)
        self.assertEqual(pending["dropped"], 2)
        current = self.take.selection
        state = self.step(STOP)
        self.assertEqual(state["cancelled_at_stop"], 2)
        self.assertEqual(
            [item["channel"] for item in self.take.events[-1]["retired"]], ["visual", "speech"]
        )
        self.assertRaises(TargetLost, current.current)
        self.assertFalse(self.take.board.visible or self.take.board.suggestions)
        for i in range(STOP, COUNT):
            s = self.take.advance(i)
            self.assertFalse(
                any(
                    s[k]
                    for k in (
                        "listening",
                        "visual",
                        "pending",
                        "targets",
                        "revisions",
                        "watching",
                        "voice_enabled",
                        "speech_waiting",
                        "speech_started",
                        "smart_arrows",
                    )
                )
            )
        self.assertEqual(self.take.events[-1]["frame"], LATE + 1)
        self.assertRaises(ValueError, self.take.link.submit, self.take.first)
        self.take.link.arm()
        self.assertRaises(ValueError, self.take.link.submit, self.take.first, generation=previous)
        for request in (self.take.first, self.take.waiting, self.take.old_target, self.take.old_revision):
            self.assertTrue(all(x["decision"] == "duplicate" for x in self.take.link.submit(request)))
        self.assertFalse(self.take.link.pending or self.take.link.advance())

    def test_wrong_guide_cannot_be_passed_off_as_a_correction(self):
        self.step(CHANGE - 1)
        with patch.object(self.take, "_correct"):
            self.assertRaisesRegex(RuntimeError, "guide|counts", self.take.advance, CHANGE)

    def test_lost_target_interrupts_instead_of_recovering_by_label(self):
        self.step(START)
        self.take.registry.close(self.take.view)
        self.assertRaises(TargetLost, self.take.advance, START + 1)
        self.assertFalse(self.take.link.status()["targets"])

    def test_one_early_stop_drops_work_and_does_not_resume_on_a_pending_frame(self):
        self.step(QUEUE)
        self.take.link.disarm()
        self.assertRaises(RuntimeError, self.take.advance, QUEUE + 1)
        self.assertFalse(self.take.link.status()["listening"] or self.take.link.pending)

    def test_render_failure_retires_resources_and_propagates(self):
        def interrupt(index, board, state):
            if index == QUEUE:
                self.assertEqual(state["pending"], 2)
                raise OSError("interrupted write")

        with patch("aurora_buddy_correction.Correction", return_value=self.take):
            self.assertRaisesRegex(OSError, "interrupted write", rehearse, interrupt)
        self.assertTrue(
            self.take.closed and self.take.link.closed and self.take.board.closed and self.take.buddy.closed
        )
        self.assertFalse(self.take.link.pending)
        self.assertRaises(TargetLost, self.take.selection.current)

    def test_operator_disarm_or_restart_at_the_correction_cannot_select_preview(self):
        for action in ("disarm", "arm"):
            with self.subTest(action=action):
                take = Correction()
                self.addCleanup(take.close)
                for i in range(CHANGE):
                    take.advance(i)
                getattr(take.link, action)()
                self.assertRaisesRegex(RuntimeError, "operator", take.advance, CHANGE)
                self.assertTrue(take.closed)
                self.assertFalse(take.link.pending or take.board.visible)
                self.assertEqual(take.link.delivered, 3)
                self.assertRaises(ValueError, take.advance, CHANGE)

    def test_release_before_handoff_and_partial_failure_do_not_replay(self):
        self.step(CHANGE - 1)
        self.take.board.release_targets("Switched away")
        self.assertRaisesRegex(RuntimeError, "released", self.take.advance, CHANGE)
        self.assertTrue(self.take.closed)
        self.assertFalse(self.take.link.pending)

        take = Correction()
        self.addCleanup(take.close)
        for i in range(CHANGE):
            take.advance(i)
        with patch.object(take.link, "bind_target", side_effect=TargetLost("selection lost")):
            self.assertRaises(TargetLost, take.advance, CHANGE)
        self.assertTrue(take.closed)
        self.assertFalse(take.link.pending or take.board.suggestions)
        self.assertRaises(ValueError, take.advance, CHANGE)

    def test_receipt_is_deterministic_and_omits_speech_content(self):
        result = rehearse()
        self.assertEqual(rehearse(), result)
        self.assertNotIn("Late example", json.dumps(result))
        self.assertEqual(result["source"], "synthetic.buttons")
        self.assertEqual(result["clean_tail_frames"], 60)
        self.assertEqual(result["cancelled_at_stop"], 2)
        self.assertEqual(result["duplicate_cues_suppressed"], 13)
        self.assertEqual(result["skipped_stale"], 2)
        self.assertEqual(result["events"][-1]["action"], "complete")


class PictureTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pictures = {}

        def collect(i, board, state):
            if i in (0, 1, START, CHANGE - 1, CHANGE, STALE, QUEUE, STOP, LATE, COUNT - 1):
                cls.pictures[i] = np.asarray(render(i, board, state))

        rehearse(collect)

    def test_clear_frames_surround_the_two_different_guides(self):
        for i, img in self.pictures.items():
            self.assertGreater(inspect_correction(img, i), 0)
        self.assertTrue(np.array_equal(self.pictures[0][132:348], self.pictures[LATE][132:348]))

    def test_damaged_labels_arrows_corners_motion_or_owl_fail(self):
        for rect, message in (
            ((355, 185, 500, 222), "label"),
            ((215, 182, 316, 218), "arrow"),
            ((305, 141, 345, 178), "corner"),
            ((60, 190, 178, 300), "Cinder"),
            ((272, 447, 305, 484), "counter"),
            ((329, 145, 380, 309), "button"),
            ((40, 486, 920, 507), "progress"),
        ):
            x, y, x1, y1 = rect
            bad = self.pictures[STALE].copy()
            bad[y:y1, x:x1] = 0
            with self.subTest(rect=rect):
                self.assertRaisesRegex(ValueError, message, inspect_correction, bad, STALE)

    def test_stale_guide_or_guide_after_stop_is_never_a_pass(self):
        for src, dst, x0, x1 in (
            (START, CHANGE, 552, 912),
            (CHANGE, STOP, 209, 549),
            (START, LATE, 45, 185),
        ):
            img = self.pictures[dst].copy()
            img[145:336, x0:x1] = self.pictures[src][145:336, x0:x1]
            self.assertRaises(ValueError, inspect_correction, img, dst)

    def test_tinted_edges_are_tolerated_but_blank_or_still_active_count_fails(self):
        image = self.pictures[STOP].copy()
        counter = image[448:481, 506:530]
        counter[3:5, 2:5] = (206, 187, 255)
        inspect_correction(image, STOP)
        counter[:] = self.pictures[QUEUE][448:481, 506:530]
        self.assertRaisesRegex(ValueError, "wrong cue counter", inspect_correction, image, STOP)
        counter[:] = 0
        self.assertRaisesRegex(ValueError, "missing cue counter", inspect_correction, image, STOP)

    def test_short_repeated_and_wrong_sized_frames_fail(self):
        self.assertRaisesRegex(ValueError, "wrong size", inspect_correction, self.pictures[0][:-1], 0)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trial.rgb"
            path.write_bytes(self.pictures[0].tobytes())
            self.assertRaisesRegex(ValueError, "Truncated", verify_take, path)
            with path.open("ab") as f:
                f.write(self.pictures[0].tobytes())
            self.assertRaisesRegex(ValueError, "progress|Repeated", verify_take, path)


class LauncherTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve() / "new.mp4"
        self.output = StringIO()
        silence = redirect_stdout(self.output)
        silence.__enter__()
        self.addCleanup(silence.__exit__, None, None, None)

    def test_logic_only_opens_no_media_window_socket_or_device(self):
        with patch.object(studio, "capture") as grab, patch.object(studio, "LocalMedia") as media, patch(
            "tkinter.Tk"
        ) as root, patch("socket.socket") as socket:
            self.assertEqual(main(["--rehearse-correction"]), 0)
            for mock in (grab, media, root, socket):
                mock.assert_not_called()
        result = json.loads(self.output.getvalue())
        self.assertEqual(result["status"], "passed")
        self.assertFalse(result["acquisition"]["display_confirmed"])

    def test_printed_error_never_includes_a_success(self):
        with patch("aurora_buddy_correction.rehearse", side_effect=RuntimeError("cancelled")):
            self.assertEqual(main(["--rehearse-correction"]), 2)
        self.assertEqual(json.loads(self.output.getvalue()), dict(status="stopped", reason="cancelled"))

    def test_modes_and_output_paths_are_explicit(self):
        with patch.object(studio, "execute", return_value=0) as media, redirect_stderr(StringIO()):
            for mode in ("--rehearse-correction", "--verify-correction"):
                self.assertEqual(main([mode, str(self.path)]), 0)
                media.assert_called_once_with(
                    self.path, record=mode == "--rehearse-correction", voice=False, correction=True
                )
                media.reset_mock()
                for flags in (
                    ["--codex"],
                    ["--continuous"],
                    ["--track-visual"],
                    ["--track-dom"],
                    ["--track-card"],
                    ["--track-uia"],
                    ["--dom-target", "review"],
                    ["--seconds", "16"],
                    ["--headless"],
                    ["--voice-track"],
                    ["--record-card", "x.mp4"],
                    ["--verify-card", "x.mp4"],
                    ["--frame", "x.png"],
                    ["--character", "Cinder owl"],
                    ["--demo"],
                ):
                    self.assertRaises(SystemExit, main, [mode, str(self.path), *flags])
                media.assert_not_called()
            self.assertRaises(SystemExit, main, ["--verify-correction"])
            self.assertRaises(SystemExit, main, ["--rehearse-correction", "--verify-correction", "x.mp4"])
            media.assert_not_called()

    def test_overwrite_bad_input_and_voice_refused_before_media(self):
        with patch.object(studio, "LocalMedia") as media, patch.object(studio, "capture") as grab:
            self.assertEqual(main(["--verify-correction", str(self.path)]), 2)
            self.assertEqual(main(["--rehearse-correction", str(self.path.with_suffix(".png"))]), 2)
            self.assertRaises(ValueError, studio.run, self.path, record=True, voice=True, correction=True)
            self.path.write_bytes(b"preserve")
            self.assertEqual(main(["--rehearse-correction", str(self.path)]), 2)
            self.assertEqual(self.path.read_bytes(), b"preserve")
            media.assert_not_called()
            grab.assert_not_called()

    def test_interrupted_render_cannot_reach_encoder_capture_or_publish(self):
        with patch.object(studio, "LocalMedia") as media, patch.object(
            studio, "capture"
        ) as grab, patch.object(studio, "publish") as publish, patch(
            "aurora_buddy_correction_card.render", side_effect=OSError("interrupted")
        ):
            media.return_value.jobs = []
            self.assertEqual(main(["--rehearse-correction", str(self.path)]), 2)
            media.return_value.encode.assert_not_called()
            grab.assert_not_called()
            publish.assert_not_called()
            folder = json.loads(self.output.getvalue().splitlines()[0])["temp"]
            self.assertFalse(self.path.exists() or Path(folder).exists())

    def test_failed_decode_cannot_publish_or_fall_back_to_native_recording(self):
        with patch.object(studio, "LocalMedia") as media, patch.object(
            studio, "capture"
        ) as grab, patch.object(studio, "publish") as publish, patch(
            "aurora_buddy_correction_card.render_take"
        ) as render_take:
            media.return_value.jobs = []
            media.return_value.verify.side_effect = ValueError("unexpected arrow")
            self.assertEqual(main(["--rehearse-correction", str(self.path)]), 2)
            render_take.assert_called_once()
            grab.assert_not_called()
            publish.assert_not_called()
            self.assertFalse(self.path.exists())
            self.assertTrue(media.return_value.verify.call_args.kwargs["correction"])

    def test_verify_only_checks_the_expected_decoder_without_rendering(self):
        self.path.write_bytes(b"movie")
        with patch.object(studio, "LocalMedia") as media, patch.object(
            studio, "capture"
        ) as grab, patch.object(studio, "publish") as publish, patch(
            "aurora_buddy_correction_card.render_take"
        ) as render_take:
            media.return_value.jobs = []
            media.return_value.verify.return_value = {"decoded_frames": COUNT}
            self.assertEqual(main(["--verify-correction", str(self.path)]), 0)
            media.return_value.verify.assert_called_once_with(self.path, voice=False, correction=True)
            media.return_value.encode.assert_not_called()
            render_take.assert_not_called()
            grab.assert_not_called()
            publish.assert_not_called()
            self.assertEqual(self.path.read_bytes(), b"movie")

    def test_voice_mode_cannot_be_added_via_the_decoder(self):
        media = object.__new__(LocalMedia)
        media.run = Mock()
        self.assertRaisesRegex(ValueError, "silent", media.verify, self.path, voice=True, correction=True)
        media.run.assert_not_called()
