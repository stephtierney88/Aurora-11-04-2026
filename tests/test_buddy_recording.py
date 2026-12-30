"""Guarded recording tests, with no visible projection, speakers or live provider."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import aurora_buddy_recording as studio
from aurora_avatar_markup_view import KEY
from aurora_buddy_card import (
    COUNT,
    FPS,
    HEIGHT,
    HIDE,
    RETIRE,
    SECONDS,
    SHOW,
    SPEECH,
    WIDTH,
    Take,
    progress,
    target_y,
)
from aurora_buddy_audio import LIBRARY
from aurora_little_buddy import main
from aurora_buddy_playback import RATE, LocalMedia, VoiceTrack, inspect_frame, samples, verify_audio


class RehearsalTests(unittest.TestCase):
    def test_same_identity_on_moving_target_then_retire_and_stop(self):
        for size in ((1280, 720), (1920, 1080), (1120, 660)):
            with self.subTest(viewport=size):
                i = 0

                def clock():
                    return 1000 + i / FPS

                voice = VoiceTrack(False, clock)
                origin = ((size[0] - WIDTH) // 2, (size[1] - HEIGHT) // 2)
                t = Take(origin, size, voice, clock=clock, wall=clock)
                try:
                    for i in range(COUNT):
                        t.advance(i)
                        status = t.link.status()
                        if SHOW <= i < HIDE:
                            self.assertEqual(status["watching"], "button")
                            self.assertEqual(status["movement"], "figure8")
                            if i < RETIRE:
                                guide = status["smart_arrows"]["guide"]
                                _, _, x, y = guide["points"]
                                self.assertLess(x * size[0] / 1000 - origin[0], 676)
                                self.assertAlmostEqual(
                                    y * size[1] / 1000 - origin[1], target_y(i), delta=1.1
                                )
                            else:
                                self.assertFalse(status["smart_arrows"])
                                self.assertEqual(set(status["revisions"]), {"button"})
                        if i >= HIDE:
                            self.assertFalse(
                                any(
                                    (
                                        status["listening"],
                                        status["pending"],
                                        status["visual"],
                                        status["watching"],
                                        t.board.visible,
                                        t.board.suggestions,
                                    )
                                )
                            )
                    self.assertTrue(t.duplicate)
                    self.assertEqual((t.version, t.link.dropped, t.buddy.accepted), (62, 0, 3))
                    self.assertFalse(voice.played)
                    self.assertRaises(ValueError, t.link.submit, dict(id="late", visual=["pin", 400, 500]))
                finally:
                    t.close()

    @unittest.skipUnless(LIBRARY.is_dir(), "Optional Cinder pack is absent.")
    def test_real_start_events_are_the_only_voice_source(self):
        i = 0

        def clock():
            return 2000 + i / FPS

        track = VoiceTrack(True, clock)
        track.origin = clock()
        t = Take((110, 51), (1280, 720), track, clock=clock, wall=clock)
        self.addCleanup(t.close)
        for i in range(COUNT):
            t.advance(i)
        self.assertEqual(track.played, [(name, f / FPS) for f, name in SPEECH])
        self.assertTrue(all(c["correlation"] > 0.999 for c in verify_audio(track.pcm)["clips"]))

    @unittest.skipUnless(LIBRARY.is_dir(), "Optional Cinder pack is absent.")
    def test_clip_missing_moved_or_with_unexpected_background_fails(self):
        audio = np.zeros(RATE * SECONDS, dtype="<i2")
        self.assertRaises(ValueError, verify_audio, audio)
        for frame, name in SPEECH:
            pos = int(frame * RATE / FPS)
            data = samples(name)
            audio[pos : pos + len(data)] = data
        self.assertRaises(ValueError, verify_audio, np.roll(audio, RATE // 4))
        audio[-2] = 4000
        self.assertRaisesRegex(ValueError, "between", verify_audio, audio)
        audio[-2] = 0
        audio[RATE : 3 * RATE] = 0
        self.assertRaises(ValueError, verify_audio, audio)

    @unittest.skipUnless(LIBRARY.is_dir(), "Optional Cinder pack is absent.")
    def test_wrong_emote_and_late_start_fail(self):
        from aurora_buddy_audio import clip

        v = VoiceTrack(True, lambda: 20.0)
        v.origin = 20.0 - SHOW / FPS
        self.assertRaises(ValueError, v.start, clip("here")[0])
        v.origin = 10.0
        self.assertRaises(ValueError, v.start, clip("look")[0])
        self.assertEqual(v.played, [])


class SurfaceTests(unittest.TestCase):
    def test_reject_foreign_owner_before_geometry_and_reject_moved_card(self):
        api = Mock()
        bounds = (40, 80, 1000, 620)
        api.owner.return_value = os.getpid() + 1
        self.assertRaises(RuntimeError, studio.check_owner, api, 75, bounds)
        api.client_rect.assert_not_called()
        api.owner.return_value = os.getpid()
        api.client_rect.return_value = (0, 0, 960, 540)
        self.assertRaises(RuntimeError, studio.check_owner, api, 75, bounds)
        self.assertRaises(RuntimeError, studio.check_owner, api, None, bounds)
        studio.check_owner(api, 75, (0, 0, 960, 540))

    def test_focus_dpi_and_position_interrupt_capture(self):
        r = object.__new__(studio.Recorder)
        r.abort = None
        r.deadline = float("inf")
        r.api = Mock()
        r.client = Mock(hwnd=101, rect=(1, 1, 2, 2))
        r.card = Mock()
        r.scale = 96
        r.layer = Mock()
        r.api.user.GetForegroundWindow.return_value = 101
        r.api.dpi.return_value = 96
        r.api.client_rect.return_value = r.client.rect
        r.guard()
        r.layer.verify.assert_called_once()
        for method, value in (
            (r.api.dpi, 120),
            (r.api.user.GetForegroundWindow, 99),
            (r.api.client_rect, (2, 1, 3, 2)),
        ):
            prior = method.return_value
            method.return_value = value
            self.assertRaises(RuntimeError, r.guard)
            method.return_value = prior
        r.deadline = 0
        self.assertRaises(RuntimeError, r.guard)
        r.layer.verify.assert_called_once()

    def test_only_approved_ink_inside_the_card_may_reach_the_output(self):
        bounds = (100, 60, 1060, 600)
        base = Image.new("RGB", (WIDTH, HEIGHT), "#091427")
        ink = Image.new("RGB", (1200, 720), KEY)
        ink.putpixel((11, 11), (198, 55, 170))
        self.assertRaises(ValueError, studio.composite, base, ink, bounds, True)
        self.assertRaises(ValueError, studio.composite, base, None, bounds, True)
        ink.putpixel((480, 260), (255, 213, 93))
        view = studio.composite(base.copy(), ink, bounds, True)
        self.assertEqual(view.getpixel((380, 200)), (255, 213, 93))
        self.assertEqual(view.getpixel((11, 11)), base.getpixel((11, 11)))
        self.assertRaises(ValueError, studio.composite, base, ink, bounds, False)
        ink.putpixel((481, 260), (255, 0, 0))
        self.assertRaises(ValueError, studio.composite, base, ink, bounds, True)
        ink.putpixel((481, 260), (255, 213, 93))
        ink.putpixel((301, 78), (255, 213, 93))
        self.assertRaises(ValueError, studio.composite, base, ink, bounds, True)
        self.assertRaises(ValueError, studio.composite, base, ink, (-1, 0, 959, 540), True)

    def test_timeout_or_lag_cannot_write_a_frame(self):
        r = object.__new__(studio.Recorder)
        r.guard = Mock()
        r.stream = Mock()
        r.take = Mock()
        r.origin = 0
        r.stamps = [0.0]
        with patch.object(studio.time, "monotonic", return_value=0.36):
            self.assertRaisesRegex(ValueError, "fell behind", r.tick)
        r.stream.write.assert_not_called()
        r.take.advance.assert_not_called()

    def test_no_reentry_after_start_or_cancel(self):
        r = object.__new__(studio.Recorder)
        r.root = Mock()
        r.abort = None
        r.attempt = 5.0
        r.begin()
        r.cancel()
        r.attempt = None
        r.begin()
        r.root.after.assert_not_called()
        r.root.quit.assert_called_once()


class SavedFileTests(unittest.TestCase):
    def test_launcher_passes_only_explicit_card_requests_to_the_recording_gate(self):
        with patch.object(studio, "execute", return_value=0) as check:
            self.assertEqual(main(["--record-card", str(self.dest)]), 0)
            check.assert_called_once_with(self.dest, record=True, voice=False)
            check.reset_mock()
            self.assertEqual(main(["--verify-card", str(self.file), "--voice-track"]), 0)
            check.assert_called_once_with(self.file, record=False, voice=True)
            check.reset_mock()
            with patch("sys.stderr"):
                for flags in (
                    ["--voice-track"],
                    ["--codex", "--voice-track"],
                    ["--record-card", "a.mp4", "--headless"],
                    ["--record-card", "a.mp4", "--verify-card", "b.mp4"],
                    ["--verify-card", "a.mp4", "--seconds", "45"],
                    ["--record-card", "a.mp4", "--codex"],
                    ["--verify-card", "a.mp4", "--demo"],
                ):
                    self.assertRaises(SystemExit, main, flags)
            check.assert_not_called()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.file = self.folder / "movie.mp4"
        self.file.write_bytes(b"original take")
        self.dest = self.folder / "new.mp4"

    def test_existing_destination_rejected_before_any_window_or_encoder(self):
        with patch.object(studio, "capture") as grab, patch.object(studio, "LocalMedia") as media:
            for path in (self.file, self.dest.with_suffix(".mov")):
                self.assertRaises(ValueError, studio.run, path, record=True, voice=False)
            grab.assert_not_called()
            media.assert_not_called()

    def test_late_conflict_and_bad_copy_keep_every_prior_file(self):
        digest = hashlib.sha256(self.file.read_bytes()).hexdigest()
        self.assertRaises(ValueError, studio.publish, self.file, self.dest, "failed")
        self.assertFalse(self.dest.exists())
        self.dest.write_bytes(b"late owner")
        self.assertRaises(FileExistsError, studio.publish, self.file, self.dest, digest)
        self.assertEqual(self.dest.read_bytes(), b"late owner")
        self.assertEqual(set(self.folder.iterdir()), {self.file, self.dest})
        self.assertEqual(self.file.read_bytes(), b"original take")

    def test_invalid_media_cannot_be_published(self):
        with patch.object(studio, "capture", return_value={}), patch.object(studio, "LocalMedia") as media:
            media.return_value.jobs = []
            media.return_value.encode.return_value = self.file
            media.return_value.verify.side_effect = ValueError("no arrow")
            self.assertRaisesRegex(ValueError, "no arrow", studio.run, self.dest, record=True, voice=False)
            self.assertFalse(self.dest.exists())

    def test_reject_unexpected_tracks_and_missing_metadata_before_decode(self):
        media = object.__new__(LocalMedia)
        media.run = Mock(return_value=b'{"streams":[{},{}]}')
        self.assertRaisesRegex(ValueError, "tracks", media.verify, self.file, voice=False)
        media.run.return_value = b'{"streams":[{"codec_name":"h264","codec_type":"video"}]}'
        self.assertRaisesRegex(ValueError, "video stream", media.verify, self.file, voice=False)
        self.assertEqual(media.run.call_count, 2)

    def test_corrupt_playback_cannot_substitute_receipts_for_pixels(self):
        # Include every region needed by the decoder, then break one at a time.
        i = SHOW + 4
        rgb = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
        rgb[494:499, 48 : progress(i)] = (99, 243, 205)
        rgb[238:318, 676:866] = (23, 105, 199)
        rgb[269:285, 741:828] = 245
        rgb[270:284, 370:444] = 187
        rgb[274:282, 539:642] = (255, 213, 93)
        rgb[230:302, 118:183] = (246, 136, 57)
        for x in (666, 876):
            for y in (228, 328):
                rgb[y - 3 : y + 3, x - 3 : x + 3] = (83, 206, 255)
        inspect_frame(rgb, i)
        for x, y, w, h, reason in (
            (529, 250, 135, 50, "arrow"),
            (658, 218, 21, 21, "corner"),
            (48, 185, 205, 180, "Cinder"),
            (734, 258, 126, 43, "label"),
            (47, 492, 864, 12, "progress"),
            (676, 230, 54, 99, "Review"),
        ):
            broken = rgb.copy()
            broken[y : y + h, x : x + w] = 0
            self.assertRaisesRegex(ValueError, reason, inspect_frame, broken, i)
        self.assertRaises(ValueError, inspect_frame, rgb, i + 1)
        self.assertRaises(ValueError, inspect_frame, rgb[1:], i)

    def test_close_releases_only_acquired_display_leases(self):
        if os.name != "nt":
            self.skipTest("Windows recording entry point")
        first, second = Mock(), Mock()
        second.acquire.side_effect = ValueError("busy")
        with patch.object(studio, "DisplayLease", side_effect=[first, second]), patch.object(
            studio.tk, "Tk"
        ) as app:
            self.assertRaisesRegex(ValueError, "busy", studio.capture, self.dest, VoiceTrack(False))
            first.close.assert_called_once()
            second.close.assert_not_called()
            app.assert_not_called()
            self.assertFalse(self.dest.exists())
