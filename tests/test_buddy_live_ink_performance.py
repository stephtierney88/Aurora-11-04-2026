"""Offline frame fidelity, admission and latest-only scheduling for Live Ink."""

from dataclasses import replace
from random import Random
import threading
import time
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from aurora_avatar_pixel_owl import draw_owl
from aurora_avatar_raster import Raster
from aurora_buddy_ink_render import InkPainter
from aurora_buddy_live_ink import LiveInk, POINT, TOOLS
from aurora_buddy_turbine import Turbine
from aurora_buddy_water import ModelFrame, ModelWorker, scale_model


class Tiles(TestCase):
    def test_bilinear_matches_full_rgba_for_edges_alpha_empty_dense_and_rounding(self):
        rng = Random(438)
        for i, (sw, sh, dw, dh) in enumerate((
            (53, 41, 53, 41), (53, 41, 25, 20), (97, 100, 120, 200),
            (31, 17, 617, 395), (79, 55, 887, 506), (400, 90, 400, 470),
            (73, 458, 526, 458), (107, 93, 801, 524), (149, 135, 659, 527),
        )):
            with self.subTest(source=(sw, sh), dest=(dw, dh)):
                src = Image.new("RGBA", (sw, sh), (120, 1, 20, 0))
                span = sw if i == 8 else sw // 3
                x = (0, sw - span, sw // 3)[i % 3]
                if i != 3:
                    pixels = rng.randbytes(span * sh * 4)
                    src.paste(Image.frombytes("RGBA", (span, sh), pixels), (x, 0))
                else:
                    src.putpixel((sw - 1, 0), (100, 0, 250, 1))
                dst = (dw, dh)
                tile, left = scale_model(src, dst)
                whole = Image.new("RGBA", dst)
                whole.paste(tile, (left, 0))
                self.assertEqual(whole.tobytes(), src.resize(dst, Image.Resampling.BILINEAR).tobytes())
        empty = Image.new("RGBA", (41, 20))
        self.assertEqual(scale_model(empty, (600, 400))[0].size, (1, 1))

    def test_fixed_tile_bound_to_its_bitmap_and_size_with_glide_and_memory_fallbacks(self):
        scene = Turbine((50, 50, 72), 1.)
        frame = ModelFrame(scene, Image.new("RGBA", (48, 30), "red"), {"hub": (.5, .5)}, 3., False)
        size = (1280, 720)
        requested = scene.viewport(size)[2:]
        ready = frame.prepared(size)
        with patch("aurora_buddy_water.scale_model", side_effect=AssertionError):
            self.assertEqual(ready.tile(requested)[0].size, requested)
        self.assertEqual(ready.anchor(size), frame.anchor(size))
        self.assertEqual(ready.tile((55, 47))[0].size, (55, 47))
        new = replace(ready, bitmap=Image.new("RGBA", (81, 50), "blue"))
        self.assertEqual(new.tile(requested)[0].getpixel((30, 30)), (0, 0, 255, 255))
        self.assertIs(frame.prepared((7680, 4320)), frame)
        glide = replace(frame, settings=replace(scene, origin=(15, 25, 22), glide_span=3))
        self.assertIs(glide.prepared(size), glide)

    def test_dense_split_finishes_exact_premultiplied_edges_only_for_the_matching_size(self):
        scene = Turbine((50, 50, 52), 1.)
        rng = Random(438)
        bitmap = Image.frombytes("RGBA", (768, 480), rng.randbytes(768 * 480 * 4))
        frame = ModelFrame(scene, bitmap, {}, 1., False)
        for size in ((1920, 1080), (1661, 898)):
            dims = scene.viewport(size)[2:]
            ready = frame.prepared(size)
            self.assertEqual(ready._tile[2][0].mode, "RGBa")
            painted, offset = ready.tile(dims)
            self.assertEqual((offset, painted.mode), (0, "RGBA"))
            self.assertEqual(painted.tobytes(), bitmap.resize(dims, Image.Resampling.BILINEAR).tobytes())
            self.assertIs(ready.tile(bitmap.size)[0], bitmap)
        self.assertEqual(frame.prepared((3840, 2160))._tile[2][0].mode, "RGBA")

    def test_owl_matches_raster_at_clipped_edges_and_opaque_overlaps_with_a_pixel_cap(self):
        ink = LiveInk()
        self.addCleanup(ink.close)
        pose = ink.board.character_frame()[1]
        small = (318, 251)
        painter = InkPainter(small)
        for n in range(37):
            p = replace(pose, gaze=10 * n % 360)
            where = ((0, 0), (110, 80), (318, 250))[n % 3]
            painter.scale = 2.9  # Exercise the tighter pixel bound on a small test surface.
            canvas = Image.new("RGBA", small, (72, 172, 14, 105))
            painter.frame.paste(canvas)
            draw_owl(Raster(canvas), *where, painter.scale, p, n % 8)
            painter._owl(*where, p, n % 8)
            self.assertEqual(painter.frame.tobytes(), canvas.tobytes())
        self.assertLessEqual(len(painter._owls), 24)
        self.assertLessEqual(sum(t.width * t.height for t in painter._owls.values()), 1_048_576)


class Refresh(TestCase):
    def setUp(self):
        self.t = 2.
        self.ink = self.session()
        self.painter = InkPainter((640, 360))
        self.reference = InkPainter((640, 360))

    def session(self):
        ink = LiveInk(clock=lambda: self.t)
        self.addCleanup(ink.close)
        ink.show(640, 360)
        return ink

    def send(self, *lines):
        for line in lines:
            self.t += .01
            self.assertEqual(self.ink.submit(line), "accepted", line)

    def draw(self, **kw):
        result = self.painter.paint(self.ink, changes_only=True, **kw)
        control = self.reference.paint(self.ink, **kw)
        self.assertEqual(self.painter.frame.tobytes(), control.tobytes())
        return result

    def test_idle_duplicate_grid_owner_and_generation_are_independent(self):
        self.assertIsNotNone(self.draw())
        self.assertIsNone(self.draw())
        self.assertIsNotNone(self.draw(grid=True))
        self.assertIsNone(self.draw(grid=True))
        self.ink.board.reduced = True
        self.send("r label 50 50 | North")
        self.assertIsNotNone(self.draw())
        self.assertEqual(self.ink.submit("r label 50 50 | North"), "duplicate")
        self.assertIsNone(self.draw())
        with self.assertRaises(ValueError):
            self.ink.submit("r label 50 50 | South")
        self.assertIsNone(self.draw())
        self.ink = self.session()
        self.ink.board.reduced = True
        self.send("r label 50 50 | South")
        self.assertIsNotNone(self.draw())
        self.ink.hide()
        self.ink.show(640, 360)
        self.assertIsNotNone(self.draw())
        self.assertFalse(self.painter._labels)
        self.assertEqual(self.ink.submit("r label 50 50 | South"), "duplicate")

    def test_edit_slide_watch_hide_restore_and_expiry_sample_actual_geometry(self):
        self.send("p ring 25 35 35 44", "l label 45 40 | Tip",
                  "a attach l@1 p@1 right 4 0", "w look_at l@2", "s slide p@1 70 60 2")
        for i in range(23):
            self.t += .1
            self.draw()
        self.send("n edit l@2 | Arm")
        self.assertIsNotNone(self.draw())
        self.send("h remove l@3")
        self.assertIsNotNone(self.draw())
        self.send("v restore l@4")
        self.assertIsNotNone(self.draw())
        self.ink.board.reduced = True
        self.draw()
        self.t += 25.
        self.assertIsNotNone(self.draw())
        self.assertFalse(self.painter._labels)
        self.assertEqual(self.ink.submit("s slide p@1 70 60 2"), "duplicate")
        self.assertIsNone(self.draw())

    def test_all_tools_continuous_effects_and_bubble_match_unconditional_paint(self):
        self.ink.image_ready = True
        for painter in (self.painter, self.reference):
            painter.asset = Image.new("RGBA", (90, 40), "gold")
        for i, name in enumerate(sorted(TOOLS)):
            with self.subTest(name=name):
                coords = "44 35" if name in POINT else "20 25 55 66"
                if name == "label":
                    coords += " | Tip"
                self.send(f"a{i} {name} {coords}")
                for dt in (.05, .24, .031, .031, .48, 1.5, .02):
                    self.t += dt
                    self.draw()
                self.send(f"c{i} clear")
        self.send("say1 say | A little longer so the bubble keeps streaming.")
        for _ in range(6):
            self.t += .04
            self.assertIsNotNone(self.draw())
        for _ in range(12):
            self.t += .5
            self.draw()
        self.assertIsNone(self.painter._caption)

    def test_stale_projection_replaced_scene_and_wrong_mode_remove_cached_pixels(self):
        self.send("a turbine", "l label 35 32 | Tip", "at attach l@1 a.blade", "g look_at a.blade")
        f = ModelFrame(self.ink.model, Image.new("RGBA", (128, 80), "yellow"),
                       {"blade": (.62, .44)}, self.t, False)
        self.assertIsNotNone(self.draw(model_frame=f))
        self.assertIsNone(self.draw(model_frame=f))
        self.t += .56
        self.assertIsNotNone(self.draw(model_frame=f))
        self.assertFalse(self.painter._labels)
        f = replace(f, sampled=self.t)
        self.assertIsNotNone(self.draw(model_frame=f))
        self.ink.board.reduced = True
        self.assertIsNotNone(self.draw(model_frame=f))
        self.assertIsNone(self.painter._model_key)
        f = replace(f, reduced=True)
        self.assertIsNotNone(self.draw(model_frame=f))
        self.send("view view 22 33")
        self.assertIsNotNone(self.draw(model_frame=f))
        self.assertIsNone(self.painter._model_key)


class Renderer:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()
        self.block = threading.Event()
        self.calls = []
        self.warms = 0

    def __enter__(self):
        if not self.release.wait(2):
            raise RuntimeError("test start timeout")
        return self

    def __exit__(self, *_):
        self.finished.set()

    def warm(self):
        self.warms += 1

    def render(self, scene, now, size, reduced):
        self.calls.append((scene, now, size, reduced))
        self.started.set()
        if not self.block.wait(2):
            raise RuntimeError("test render timeout")
        return ModelFrame(scene, Image.new("RGBA", (64, 40), "gold"), {}, now, reduced)


class Worker(TestCase):
    def setUp(self):
        self.renderer = Renderer()
        self.scene = Turbine((50., 48., 72.), 0., paused=True)
        self.size = (1280, 720)

    def start(self, demand=False):
        self.worker = ModelWorker(lambda: self.renderer, prepare=True, warm_requested=demand)
        self.addCleanup(self.worker.close)
        self.addCleanup(self.renderer.block.set)
        self.addCleanup(self.renderer.release.set)

    def until(self, check):
        end = time.monotonic() + 2
        while time.monotonic() < end:
            result = check()
            if result:
                return result
            time.sleep(.003)
        self.fail("worker did not reach expected state")

    def sample(self, t=1., size=None, steady=False):
        return self.worker.sample(self.scene, t, size or self.size, steady)

    def test_cold_primes_latest_scene_without_publishing_it_and_idle_does_not_signal(self):
        self.start(True)
        self.assertIsNone(self.sample())
        self.scene = replace(self.scene, yaw=-10.)
        self.assertIsNone(self.sample())
        self.renderer.release.set()
        self.assertTrue(self.renderer.started.wait(1))
        self.assertIs(self.renderer.calls[0][0], self.scene)
        self.assertFalse(self.worker.ready)
        self.renderer.block.set()
        self.until(lambda: self.worker.ready)
        self.assertEqual(self.renderer.warms, 0)
        self.assertIsNone(self.worker._result)
        self.scene = replace(self.scene, at=2.)
        frame = self.until(lambda: self.sample(2.))
        self.assertIs(frame.settings, self.scene)
        self.assertEqual(frame.sampled, 2.)
        self.assertIsNotNone(frame._tile)
        with patch.object(self.worker._event, "set", side_effect=AssertionError):
            for i in range(80):
                self.assertIs(self.sample(3. + i), frame)
        self.assertEqual(len(self.renderer.calls), 2)

    def test_explicit_warm_and_inflight_supersession_keep_latest_view_and_resolution(self):
        self.start()
        self.renderer.release.set()
        self.until(lambda: self.worker.ready)
        self.assertEqual(self.renderer.warms, 1)
        self.assertIsNone(self.sample())
        self.assertTrue(self.renderer.started.wait(1))
        other = (1040, 620)
        for i in range(45):
            self.scene = replace(self.scene, yaw=i)
            self.assertIsNone(self.sample(i+2., other, True))
        self.renderer.block.set()
        latest = self.until(lambda: self.sample(50., other, True))
        self.assertEqual(len(self.renderer.calls), 2)
        self.assertIs(latest.settings, self.scene)
        self.assertTrue(latest.reduced)
        self.assertIsNone(self.sample(51., self.size, True))
        next_frame = self.until(lambda: self.sample(51., self.size, True))
        self.assertIsNot(next_frame, latest)
        self.assertEqual(self.renderer.calls[-1][2], self.size)
        self.assertIsNone(self.sample(52., self.size, False))

    def test_discard_retires_inflight_work_without_deadlocking_an_identical_resubmission(self):
        self.start()
        self.renderer.release.set()
        self.sample()
        self.assertTrue(self.renderer.started.wait(1))
        self.worker.discard()
        self.worker.request(self.scene, 2., self.size, False)
        self.renderer.block.set()
        frame = self.until(lambda: self.sample(2.))
        self.assertEqual(frame.sampled, 2.)
        self.worker.discard()
        self.assertIsNone(self.worker._result)
        self.assertIsNone(self.worker._request)
        retry = self.until(lambda: self.sample(2.))
        self.assertIsNot(retry, frame)

    def test_stop_during_inflight_render_discards_the_frame_and_wakes_the_worker(self):
        self.start()
        self.renderer.release.set()
        self.sample()
        self.assertTrue(self.renderer.started.wait(1))
        self.worker._stop.set()
        self.renderer.block.set()
        self.worker.close()
        self.assertTrue(self.renderer.finished.is_set())
        self.assertIsNone(self.worker._result)
        self.assertIsNone(self.sample())
        self.assertFalse(self.worker._thread.is_alive())

    def test_failure_during_preparation_is_reported_and_closes_renderer(self):
        self.start()
        self.renderer.release.set()
        self.renderer.block.set()
        with patch.object(ModelFrame, "prepared", side_effect=RuntimeError("bad tile")):
            self.sample()
            self.assertTrue(self.renderer.finished.wait(1))
            self.until(lambda: self.worker.failed)
        with self.assertRaises(RuntimeError):
            self.sample()
