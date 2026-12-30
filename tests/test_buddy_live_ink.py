"""Live Ink contracts. No real desktop, provider, browser or operator input required."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
from queue import Queue
import re
import tempfile
import threading
import time
import tkinter as tk
from unittest import TestCase
from unittest.mock import patch, Mock

from PIL import Image

from aurora_avatar_markup import COLORS
from aurora_buddy_ink_bar import InkBar, rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_guide import BRIEF, guide, next_id
from aurora_buddy_ink_render import InkPainter, bubble_box, glove_layout, halo_frame, load_png
from aurora_buddy_live_ink import LiveInk, SCREEN, TOOLS, POINT, read_line
from aurora_buddy_turbine import Turbine
from aurora_buddy_water import ASSETS, ModelFrame, ModelWorker, read_mesh
from aurora_little_buddy import main

ROOT = Path(__file__).resolve().parents[1]


class Session(TestCase):
    def setUp(self):
        self.now = 1.0
        self.q = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.q.close)
        self.q.show(1280, 720)
        self.advance(0.05)

    def advance(self, t):
        self.now += t
        self.q.tick()

    def send(self, *lines):
        for line in lines:
            self.advance(0.01)
            self.assertEqual(self.q.submit(line), "accepted", line)

    def refused(self, *lines):
        for line in lines:
            with self.assertRaises(ValueError, msg=str(line)):
                self.q.submit(line)


class InkContracts(Session):
    def test_legacy_point_and_canonical_options_use_the_same_receipts(self):
        self.send("g point 44 45")
        glove = self.q.board.suggestions[0]
        self.assertEqual((glove.effect.size, glove.effect.angle), (55, 35))
        self.assertFalse(self.q.board.gloves)
        self.assertEqual(self.q.submit("g point 44 45 gap=0 size=55 angle=35"), "duplicate")
        self.send("small point 44 45 size=28 angle=-90 gap=16 @sky")
        self.assertEqual(
            self.q.submit("small point 44 45 angle=270 gap=16 size=28 @Sky"), "duplicate"
        )
        self.refused("small point 44 45 size=28 angle=270 gap=17 @sky")
        hand = self.q.board.suggestions[-1]
        spec = self.q.board.gloves[hand.cue_id]
        shown, _ = glove_layout(hand, spec, (1280, 720), 1)
        self.assertEqual((shown.effect.size, shown.effect.angle), (28, 270))
        self.assertAlmostEqual(shown.points[1] * .72, 324 - 16)
        self.assertEqual(hand.points, (440, 450))
        self.send("u undo")
        self.assertEqual(len(self.q.board.marks()), 1)
        self.send("r redo", "x remove small")
        self.assertFalse(self.q.board.gloves)
        self.assertEqual(self.q.board.marks(), (glove,))

    def test_glove_auto_keeps_the_hand_inside_for_edges_and_clear_of_bar(self):
        for i, corner in enumerate(["0 0", "100 0", "0 100", "100 100", "50 50"]):
            self.send(f"g{i} point {corner} size=32 angle=auto gap=16")
        for w, h in [(1280, 720), (1920, 1080), (3840, 2160), (1024, 640)]:
            for m in self.q.board.marks():
                with self.subTest(size=(w, h), mark=m.cue_id):
                    args = (m, self.q.board.gloves[m.cue_id], (w, h), min(w / 1280, h / 720))
                    chosen, (x, y, u, v) = glove_layout(*args)
                    self.assertTrue(0 <= x < u <= w and 0 <= y < v <= h)
                    if m.points == (500, 500):
                        changed, _ = glove_layout(*args, avoid=[(x, y, u, v)])
                        self.assertNotEqual(chosen.effect.angle, changed.effect.angle)
                    self.assertEqual(self.q.board.gloves[m.cue_id].angle, None)

    def test_styling_and_labels_are_bounded_before_delivery(self):
        for suffix in ("size=11", "size=121", "gap=-1", "gap=97", "angle=361",
                       "angle=nan", "angle=1.1", "gap=5 gap=6", "gap=1 size=4",
                       "x=1", "size=auto", "40 50", "@mint size=32"):
            self.refused("g point 44 45 " + suffix)
        self.refused("g pulse 44 45 size=33", "g label 40 30", "g label 4 2 | " + "x" * 65,
                     "g label 4 2 | private\nother", "g label 40 80 | hidden\u202e")
        self.assertFalse(self.q.used or self.q.groups or self.q.link.delivered)

    def test_labels_are_timed_ink_and_never_enter_speech_or_status(self):
        self.send("s say | One.", "n layer notes", "m label 44 45 @gold | Upper bearing")
        bubble = self.q.buddy.bubble
        self.assertIsNotNone(bubble)
        self.assertEqual(self.q.submit("m label 44.0 45 @Gold | Upper bearing"), "duplicate")
        self.assertNotIn("Upper bearing", repr(self.q.link.snapshot()))
        self.assertNotIn("Upper bearing", repr(self.q.board.layers.status()))
        self.assertNotIn("Upper bearing", repr(self.q.used))
        self.refused("m label 44 45 @gold | Lower bearing")
        self.assertIs(bubble, self.q.buddy.bubble)
        self.send("k lock notes")
        self.refused("r remove m", "c clear", "u undo", "z label 20 30 | More")
        self.send("k2 unlock notes", "h hide notes")
        self.assertFalse(self.q.board.marks())
        self.send("v show notes", "u undo", "r redo")
        self.assertEqual(len(self.q.board.marks()), 1)
        self.send("q remove m")
        self.assertFalse(self.q.board.labels)
        self.send("again label 80 98 | Text", "xy point 99 49 angle=auto")
        self.advance(25)
        self.assertFalse(self.q.board.labels or self.q.board.gloves or self.q.groups)
        self.assertEqual(self.q.submit("again label 80 98 | Text"), "duplicate")

    def test_dense_label_layout_is_opaque_on_light_or_dark_and_releases_text(self):
        for n, text in enumerate(("Inlet guide", "Rotor blade", "Central hub", "Generator",
                                  "Outer rim", "Power shaft", "Axle bearing", "Outlet")):
            self.send(f"L{n} label 1 2 @mint | {text}")
        self.refused("extra label 10 10 | Full")
        for size in ((512, 288), (720, 405), (1280, 720)):
            p = InkPainter(size)
            first = p.paint(self.q).copy()
            self.assertEqual(len(p._labels), 8)
            boxes = [item[-1] for item in p._labels.values()]
            for i, (a, b, c, d) in enumerate(boxes):
                self.assertTrue(0 <= a < c <= size[0] and 0 <= b < d <= size[1])
                for x, y, u, v in boxes[:i]:
                    self.assertTrue(c <= x or a >= u or d <= y or b >= v)
                core = first.crop((a + 5, b + 5, c - 5, d - 5))
                self.assertEqual(core.getchannel("A").getextrema(), (255, 255))
                low, high = core.convert("L").getextrema()
                self.assertLess(low, 45)
                self.assertGreater(high, 190)
            self.assertEqual(first.tobytes(), p.paint(self.q).tobytes())
        self.send("del undo", "other label 0 100 | " + "W" * 64)
        p.paint(self.q)
        self.assertNotIn("ink_L7_0", self.q.board.labels)
        self.assertNotIn("ink_L7_0", p._labels)
        self.send("all clear")
        p.paint(self.q)
        self.assertFalse(p._labels or self.q.board.labels)

    def test_offline_label_and_tuned_point_acceptance_and_undo(self):
        lines = ["one point 44 45 size=30 gap=12 angle=auto", "two label 44 45 | Mast",
                 "two label 44 45 | Mast", "three undo"]
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "pose.png"
            rows = [dict(at=i * .5, line=line) for i, line in enumerate(lines)]
            report = rehearse(io.BytesIO("\n".join(json.dumps(row) for row in rows).encode()), frame=output)
            self.assertEqual((report["accepted"], report["duplicates"]), (3, 1))
            self.assertEqual(report["layers"]["undone"], ["two"])
            self.assertNotIn("Mast", repr(report))
            self.assertTrue(output.is_file())

    def test_entry_recognizes_all_examples_without_relaxing_the_transport(self):
        for group in guide(image=True, mesh=("runner",))["topics"].values():
            for line in group["examples"]:
                with self.subTest(line=line):
                    draft = prepare_entry(line, {}, automatic=True)
                    self.assertEqual(draft.cmd, read_line("1 " + line))
                    self.assertTrue(draft.automatic)
                    self.assertFalse(self.q.used)
        for line in ["point 44 45", "undo", "say | Hi"]:
            self.refused(line)
            with self.assertRaises(ValueError):
                prepare_entry(line, {}, automatic=False)
            with self.assertRaises(ValueError):
                rehearse(io.BytesIO(json.dumps({"at": 0, "line": line}).encode()))

    def test_entry_never_reassigns_a_conflict_or_executes_an_ambiguous_line(self):
        self.send("2 point 44 45", "face point 55 35")
        for raw in ("layer clear", "layer undo", "remove redo", "point 9 5\n",
                    "a" * 513, "point 8 4 | " + "x" * 201):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                prepare_entry(raw, self.q.used, automatic=True)
        self.assertEqual(prepare_entry("layer clear", {}, automatic=False).cmd.key, "layer")
        for raw in ("2 point 1 2", "face point 1 2"):
            draft = prepare_entry(raw, self.q.used, automatic=True)
            self.assertFalse(draft.automatic)
            self.assertEqual(draft.state(self.q.used), "conflict")
            self.refused(draft.line)
        self.assertEqual(set(self.q.used), {"2", "face"})

    def test_entry_reuses_canonical_ids_after_expiry_and_fences(self):
        self.send("1 point 44 45 @mint | Hi", "3 point 44 45 @mint | Hi")
        self.advance(25)
        self.q.hide()
        self.q.show(1024, 640)
        self.advance(.1)
        draft = prepare_entry(" POINT  44.0  45 @Mint | Hi  ", self.q.used, automatic=True)
        self.assertEqual(draft.cmd.key, "3")
        self.assertEqual(self.q.submit(draft.line), "duplicate")
        self.assertFalse(self.q.groups or self.q.buddy.bubble or self.q.board.suggestions)
        different = prepare_entry("point 44 45 @mint | Changed", self.q.used, automatic=True)
        self.assertEqual(different.cmd.key, "2")
        self.assertEqual(len(self.q.used), 2)

    def test_atomic_id_conflicts_and_lifetime(self):
        self.send("a path 20 20 30 30 40 65 @mint | Follow me.")
        born = self.q.board.suggestions
        spoken = self.q.buddy.bubble
        self.assertEqual(
            self.q.submit("a path 20.0 20 30 30 40 65 @Mint | Follow me."), "duplicate"
        )
        self.refused("a path 20 20 30 30 41 65", "a say | Altered")
        self.assertEqual(born, self.q.board.suggestions)
        self.assertIs(spoken, self.q.buddy.bubble)
        self.advance(25)
        self.assertFalse(self.q.board.suggestions or self.q.board.strokes or self.q.groups)
        self.refused("b remove a", "b undo", "b redo")
        self.assertNotIn("b", self.q.used)
        self.send("b face wink")

    def test_rearm_disarms_visual_speech_and_model_and_keeps_deduplication(self):
        self.send("s build 5 | Watch.", "m star 14 20")
        g = self.q.link.generation
        self.q.hide()
        self.refused("x ring 50 50", "s build 5 | Watch.")
        self.assertFalse(self.q.board.suggestions or self.q.model or self.q.buddy.bubble)
        self.q.show(1280, 720)
        self.advance(0.05)
        self.assertGreater(self.q.link.generation, g)
        self.assertEqual(self.q.submit("m star 14 20"), "duplicate")
        self.assertFalse(self.q.board.suggestions)
        self.refused("s build 5")
        self.q.board.dragging = True
        self.refused("x pulse 32 45")
        self.q.board.dragging = False
        self.send("x pulse 32 45")

    def test_no_executables_urls_stacked_commands_or_bad_input(self):
        self.refused(
            "",
            None,
            {},
            False,
            "a clear | no",
            "b region 12 12 12 55",
            "b model",
            "b image 1 1",
            "c import os",
            "c shell",
            "d model file:///example",
            "e path 1 1 1 1",
            "f ring 1 101",
            "g fly nan 0",
            "h line 0 1.03 4 5",
            "i face coffee",
            "j point -1 2",
            "k say | \n",
            "a say | \u202e",
            "m say | " + "x" * 201,
            "A" * 23 + " clear",
            "n screen\nm clear",
            "a load C:/user.png",
            "b blackout 1 2 3 4",
            "c ring 23 45 @wrong",
            "d shape <script>",
        )
        self.assertFalse(self.q.used or self.q.link.pending)
        self.assertEqual(self.q.link.delivered, 0)

    def test_regions_only_affect_markup(self):
        self.send("a build 2", "b ring 20 50", "c region 80 90 20 10", "d line 0 100 100 0")
        self.assertEqual(self.q.region, (200, 100, 800, 900))
        self.assertEqual(self.q.board.suggestions[0].points, (200, 900, 800, 100))
        self.assertEqual(self.q.model.anchor, (50.0, 48.0, 55.0))
        self.send("e screen")
        self.assertEqual(self.q.region, SCREEN)
        self.assertFalse(self.q.groups or self.q.board.suggestions)
        self.assertTrue(self.q.model)

    def test_path_grows_in_order_and_undo_is_one_action(self):
        self.send("p path 10 10 50 10 90 10 @sky")
        self.advance(0.2)
        first = self.q.board.marks()
        self.assertEqual(len(first), 1)
        self.assertTrue(100 < first[0].points[2] < 500)
        self.assertEqual(first[0].color, "Sky")
        self.send("u undo")
        self.assertFalse(self.q.board.marks())
        self.advance(2)
        self.send("r redo")
        self.assertEqual(len(self.q.board.marks()), 2)
        self.send("d remove p")
        self.assertFalse(self.q.board.strokes or self.q.groups)

    def test_protected_layers_do_not_erase_siblings(self):
        self.send("a halo 20 30", "b layer info", "c heart 36 68", "d lock info")
        self.refused("e remove c", "f undo", "g clear", "h screen", "i star 90 10", "j back info")
        self.send("l layer main", "u undo", "s hide info")
        self.assertFalse(self.q.board.marks())
        self.send("o show info", "e unlock info", "g back info", "r redo")
        self.assertEqual([m.cue_id for m in self.q.board.marks()], ["ink_c_0", "ink_a_0"])
        self.send("f front info", "i remove c")
        self.assertEqual(self.q.board.layers.status()["drawings"], {"a": "main"})

    def test_bound_gaze_ends_on_hide_and_does_not_resume(self):
        self.send("m comet 10 15 60 70")
        self.assertTrue(self.q.board.motion.watch)
        self.send("h hide main", "r show main")
        self.assertFalse(self.q.board.motion.watch)
        self.assertTrue(self.q.board.marks())

    def test_replacing_an_undone_path_is_bounded(self):
        p = "path 10 20 20 30 30 40 40 50 50 60 60 70 70 80 80 90"
        self.send("p " + p, "u undo", "r " + p + " | Again")
        self.assertEqual(len(self.q.board.suggestions), 7)
        self.assertNotIn("p", self.q.groups)
        self.refused("f redo", "b path 1 2 3 4 5 6")
        self.send("new pulse 10 20")
        self.refused("f star 15 50")
        self.assertEqual(len(self.q.board.suggestions), 8)

    def test_layer_and_session_budgets(self):
        for i in range(7):
            self.send(f"{i} layer notes{i}")
        self.refused("z layer ninth")
        for i in range(7, 320):
            self.send(f"{i} layer main")
        self.refused("z layer main")
        self.assertEqual(self.q.submit("319 layer main"), "duplicate")
        self.assertEqual(next_id(self.q.used), "320")

    def test_all_gestures_paint_and_clear(self):
        for i, t in enumerate(sorted(TOOLS)):
            with self.subTest(tool=t):
                self.q.image_ready = True
                paint = InkPainter((800, 450), ASSETS / "orrery.png")
                self.send(f"{i} {t} " + ("45 65" if t in POINT else "20 25 45 39") + " | Hello.")
                self.advance(0.6)
                im = paint.paint(self.q)
                self.assertEqual(im.mode, "RGBA")
                self.assertEqual(im.getextrema()[3], (0, 255))
                self.send(f"c{i} clear")

    def test_reduced_and_pulse(self):
        self.assertEqual(halo_frame(0, True), halo_frame(1.5, True))
        self.assertEqual(halo_frame(0), halo_frame(3))
        self.assertNotEqual(halo_frame(0), halo_frame(1.5))
        self.q.board.reduced = True
        self.send("d path 30 40 50 60 70 50")
        self.assertEqual(len(self.q.board.marks()), 2)

    def test_bubble_stays_in_bounds_and_avoids_operator(self):
        box = bubble_box((1280, 720), (1260, 700), (320, 125), [(940, 560, 1280, 720)])
        self.assertTrue(0 <= box[0] < box[2] <= 1280 and 0 <= box[1] < box[3] <= 720)
        self.assertTrue(box[2] <= 940 or box[3] <= 560)
        self.send("p say | One.", "t say | Two.")
        self.advance(0.4)
        self.assertEqual(self.q.buddy.bubble.text, "Two.")
        self.advance(5)
        self.assertIsNone(self.q.buddy.bubble)

    def test_highlights_do_not_make_holes_in_the_model(self):
        self.send("a turbine 60 50 52", "b highlight 48 42 72 55 @gold")
        self.advance(0.7)
        visual = ModelFrame(
            self.q.model, Image.new("RGBA", (100, 80), "#00ff00ff"), {}, self.now, False
        )
        image = InkPainter((800, 450)).paint(self.q, model_frame=visual)
        self.assertEqual(image.getpixel((480, 225))[-1], 255)
        self.assertGreater(image.getpixel((480, 225))[0], 0)
        self.assertEqual(image.getpixel((0, 0))[-1], 0)


class ModelTests(Session):
    def test_rate_changes_preserve_phase_and_pause_freezes_build(self):
        self.send("a build 6")
        self.advance(1.0)
        self.assertAlmostEqual(self.q.model.progress(self.now), 1 / 6)
        x = self.q.model.phase(self.now)
        self.q.submit("b flow 25")
        self.assertEqual(self.q.model.phase(self.now), x)
        self.send("c pause")
        paused = self.q.model.model(self.now)
        self.advance(7)
        self.assertEqual(paused, self.q.model.model(self.now))
        self.send("d play", "e spin 40", "f spin auto")
        self.advance(6)
        self.assertEqual(self.q.model.progress(self.now), 1.0)
        self.send("g stage 25")
        self.assertEqual(self.q.model.progress(self.now), 0.25)

    def test_warming_does_not_eat_the_start_of_a_build(self):
        self.send("a build 7")
        self.q.warming = self.now
        self.advance(2)
        self.send("b view -22 21")
        self.q.ready()
        self.assertEqual(self.q.model.progress(self.now), 0)
        self.assertEqual(self.q.model.yaw, -22)
        self.advance(1)
        self.assertAlmostEqual(self.q.model.progress(self.now), 1 / 7)

    def test_visible_focus_and_hidden_components(self):
        self.send("a turbine", "b focus blade")
        self.refused(
            "c part blade off", "d focus missing", "e drive all y", "f flow 120", "g view 0 92"
        )
        self.send("h part runner off")
        self.assertEqual(self.q.model.focus, "none")
        self.refused("i focus blade")
        self.send("j part runner on", "k focus runner", "l off")
        self.assertIsNone(self.q.model)

    def test_glide_follows_focus_and_can_be_redirected(self):
        size = (1600, 900)
        self.send("a turbine 30 50 30", "b focus blade", "c glide 70 50 50 2")
        model = self.q.model
        self.assertEqual(model.position(self.now), (30, 50, 30))
        self.advance(1)
        for val, exp in zip(model.position(self.now), (50, 50, 40)):
            self.assertAlmostEqual(val, exp)
        m = ModelFrame(model, None, {"blade": [0.5, 0.5]}, self.now, False)
        self.assertEqual(m.anchor(size, self.now), (800, 450))
        self.q.submit("d glide 25 28 40 1.5")
        self.assertEqual(self.q.model.position(self.now), model.position(self.now))
        self.assertEqual(self.q.model.position(self.now, True), (25, 28, 40))
        self.advance(2)
        self.assertEqual(self.q.model.position(self.now), (25, 28, 40))
        self.assertIsNone(replace(m, points={"blade": [1.3, 0.6]}).anchor(size))
        self.refused("e glide 25 25 20 0")

    def test_edge_and_primary_size(self):
        for x, y in ((0, 0), (100, 100), (50, 50), (0, 100)):
            for w, h in ((3840, 2160), (1600, 900), (720, 1280), (3440, 1440)):
                a, b, rw, rh = Turbine((x, y, 96), 0.0).viewport((w, h))
                self.assertTrue(0 <= a < a + rw <= w and 0 <= b < b + rh <= h)

    def test_mesh_dispatch_distinct_from_sketch_and_procedural_turbine(self):
        self.q.mesh_parts = ("fork", "wheel")
        self.send(
            "a model 80 30 35", "b drive wheel x", "c spin 23", "d part fork off", "e focus wheel"
        )
        s = self.q.model.model(self.now)
        self.assertEqual(s["model"], "mesh")
        self.assertEqual(s["layers"], {"fork": False, "wheel": True})
        self.refused("f focus blade", "g build", "h flow 0", "i spin auto", "j drive xxx z")
        self.send("k sketch")
        self.assertEqual(self.q.model.model(self.now)["model"], "sketch")
        self.assertFalse(self.q.model.parts or self.q.model.hidden)
        self.send("l turbine")
        self.assertEqual(self.q.model.model(self.now)["model"], "turbine")

    def test_sketch_repetition_offsets_and_drop_clear_attachment(self):
        self.send(
            "a sketch",
            "b rod bar 0 0 0 70 0 0 3 @mint",
            "c repeat bar 8 z",
            "d drive bar z",
            "e spin 30",
            "f focus bar",
            "g shift bar 5 9 3",
        )
        self.assertEqual(self.q.model.solids[0].state(self.q.model.age, True)["copies"], 8)
        self.advance(1.7)
        s = self.q.model.model(self.now)["solids"][0]
        self.assertEqual(s["offset"], (5, 9, 3))
        self.assertEqual(s["copies"], 8)
        self.assertEqual(s["color"], COLORS["Mint"])
        self.send("h drop bar")
        self.assertEqual(
            (self.q.model.drive, self.q.model.spin, self.q.model.focus), ("all", 0, "none")
        )
        self.assertFalse(self.q.model.solids)

    def test_invalid_primitive_shapes_and_limits_are_atomic(self):
        self.send("a sketch")
        self.refused(
            "b stroke wire 0 0 0 0 0 0",
            "b ball all 0 0 0 1",
            "b block screw 1 2 3 4 5 0",
            "c rod spoke 2 2 2 2 2 2 1",
            "d hoop rim 20 40 50 8 8",
            "e ball bead 0 0 101 1",
        )
        self.assertFalse(self.q.model.solids)
        for i in range(5):
            self.send(f"s{i} ball a{i} 0 50 0 1", f"r{i} repeat a{i} 24 x")
        self.send("h ball bead 0 0 0 2")
        self.refused("e repeat bead 9 y", "e repeat bead 25 x", "e ball bead 0 0 0 2")
        self.assertEqual(self.q.model.solids[-1].copies, 1)

    def test_worker_rejects_old_settings_and_reuses_static_frame(self):
        class Engine:
            def __enter__(self):
                return self

            def render(self, s, t, size, reduced):
                return ModelFrame(s, None, {}, t, reduced)

            def __exit__(self, *args):
                pass

        worker = ModelWorker(Engine)
        self.addCleanup(worker.close)
        self.send("a build 1", "b flow 0")

        def sample():
            return worker.sample(self.q.model, self.now, (1024, 720), False)

        self.assertIsNone(sample())
        self.advance(2)
        end = time.perf_counter() + 2
        while time.perf_counter() < end:
            frame = sample()
            if frame and frame.sampled == self.now:
                break
            time.sleep(0.01)
        self.assertEqual(frame.sampled, self.now)
        self.advance(9)
        self.assertIs(sample(), frame)
        self.send("c view 30 30")
        self.assertIsNone(sample())
        worker.close()
        self.assertFalse(worker._thread.is_alive())


class Tools(TestCase):
    def test_walkthroughs_in_manual_execute_in_fresh_sessions(self):
        path = ROOT / guide()["manual"]
        self.assertLess(path.stat().st_size, 24576)
        steps = re.findall(r"\x60{3}text\n(.*?)\n\x60{3}", path.read_text("utf8"), re.S)
        self.assertEqual(len(steps), 3)
        for lines in steps:
            rows = [dict(at=n, line=line) for n, line in enumerate(lines.splitlines())]
            result = rehearse(io.BytesIO("\n".join(json.dumps(r) for r in rows).encode()))
            self.assertEqual(result["accepted"], len(rows))
            self.assertFalse(result["duplicates"] or result["projected"] or result["recording"])

    def test_catalog_uses_actual_asset_availability(self):
        current = guide(used={"1", "3"})
        self.assertEqual(current["next_id"], "2")
        self.assertEqual(current["topics"]["Assets"]["examples"], ["orrery 32 40 64 47"])
        enriched = guide(image=True, mesh=("motor", "hub"))
        self.assertIn("drive motor x", enriched["topics"]["Assets"]["examples"])
        for group in enriched["topics"].values():
            for command in group["examples"]:
                self.assertEqual(read_line("1 " + command).key, "1")
        self.assertIn(current["manual"], BRIEF)

    def test_guide_has_no_display_dependency(self):
        with redirect_stdout(io.StringIO()) as stdout, patch(
            "tkinter.Tk", side_effect=AssertionError
        ):
            self.assertEqual(main(["--live-ink", "--ink-guide"]), 0)
        self.assertEqual(json.loads(stdout.getvalue())["manual"], guide()["manual"])

    def test_launch_options_stay_separate(self):
        for flags in (
            ["--ink-stdio"],
            ["--ink-guide"],
            ["--ink-mesh", "mesh.json"],
            ["--live-ink", "--headless", "--ink-stdio"],
            ["--live-ink", "--codex"],
            ["--live-ink", "--ink-guide", "--ink-stdio"],
            ["--live-ink", "--headless", "--demo"],
            ["--live-ink", "--seconds", "14"],
            ["--live-ink", "--seconds", "1801"],
            ["--live-ink", "--pet-guide"],
            ["--live-ink", "--frame", "x.png"],
        ):
            with self.subTest(flags=flags), redirect_stderr(io.StringIO()), self.assertRaises(
                SystemExit
            ):
                main(flags)

    def test_movie_script_and_rehearsal(self):
        with (ASSETS / "riverlight.jsonl").open("rb") as f:
            report = rehearse(f)
        self.assertEqual((report["at"], report["accepted"], report["duplicates"]), (30, 38, 0))
        self.assertEqual(report["model"]["model"], "sketch")
        self.assertEqual(report["layers"]["hidden"], ["demo"])

    def test_rehearsal_rejects_out_of_order_and_extra_fields(self):
        for blob in (
            b'{"at":2}\n{"at":1}',
            b'{"at":500}',
            b'{"at":false}',
            b'{"at":NaN}',
            b'{"at":2,"at":0}',
            b'{"at":0,"capture":true}',
            b'{"at":1}\n' * 512,
            b" " * 4097,
        ):
            with self.assertRaises(ValueError):
                rehearse(io.BytesIO(blob))

    def test_rgba_frame_exclusive_with_deduplication(self):
        payload = b'{"at":0,"line":"a ring 50 50"}\n{"at":0,"line":"a ring 50 50"}'
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "owned.png"
            r = rehearse(io.BytesIO(payload), frame=path)
            self.assertEqual((r["accepted"], r["duplicates"]), (1, 1))
            with Image.open(path) as pic:
                self.assertEqual(pic.mode, "RGBA")
                self.assertEqual(pic.getextrema()[-1], (0, 255))
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                rehearse(io.BytesIO(payload), frame=path)
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(ValueError):
                load_png(path, atlas=True)

    def test_mesh_accepts_triangles_and_rejects_code_invalid_indices_and_layers(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "model.json"
            tri = dict(
                layer="fin",
                vertices=[0, 0, 0, 0, 1, 0, 1, 1, 0],
                normals=[0, 0, 1] * 3,
                indices=[0, 1, 2],
                color="#00eeff",
            )

            def export(**edits):
                file.write_text(
                    json.dumps({"format": "cinder-mesh-v1", "meshes": [{**tri, **edits}]}), "ascii"
                )
                return read_mesh(file)

            self.assertEqual(export()[1], ("fin",))
            for invalid in [
                dict(url="https://invalid.invalid"),
                dict(layer="../fin"),
                dict(layer="none"),
                dict(indices=[0, 1, 3]),
                dict(vertices=[0] * 9),
                dict(normals=[False] * 9),
                dict(color="inherit"),
                dict(indices=[True, 1, 2]),
                dict(normals=[float("inf")] * 9),
            ]:
                with self.assertRaises(ValueError):
                    export(**invalid)


class Controls(TestCase):
    """Use a transparent owner with no real projection, native input or clipboard access."""

    def setUp(self):
        try:
            root = tk.Tk()
            root.attributes("-alpha", 0.0)
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        self.root = root
        self.layer = Mock(size=(1280, 720))
        self.layer.api.client_rect.return_value = (380, 580, 930, 700)
        self.clock = 2.0
        self.worker = Mock(ready=True, failed=False)
        self.worker.sample.return_value = None
        for name, replacement in [
            ("AlphaLayer", self.layer),
            ("DisplayLease", Mock()),
            ("ModelWorker", self.worker),
        ]:
            mocker = patch("aurora_buddy_ink_bar." + name, return_value=replacement)
            mocker.start()
            self.addCleanup(mocker.stop)
        with patch("aurora_buddy_ink_bar.LiveInk", lambda: LiveInk(clock=lambda: self.clock)):
            bar = InkBar(root, 180, extendible=True)
        self.bar = bar
        self.addCleanup(bar.exit)
        root.after_cancel(bar.timer)
        bar.timer = None
        root.update()

    def show(self):
        self.bar.show()
        self.clock += 0.05
        self.assertIs(self.bar.layer, self.layer)

    def editor(self, *commands):
        self.show()
        for line in commands:
            self.clock += .01
            self.assertEqual(self.bar.issue(line), "accepted")
        self.bar.marks_button.invoke()
        self.root.update()
        result = self.bar.editor
        self.assertTrue(result.frame.winfo_ismapped())
        return result

    def field(self, entry, value):
        entry.delete(0, "end")
        entry.insert(0, value)

    def parts(self):
        self.show()
        for line in ("s sketch", "A rod arm 0 0 0 45 0 0 3", "B ball tip 45 0 0 7"):
            self.clock += .01
            self.assertEqual(self.bar.issue(line), "accepted")
        self.bar.draw()
        self.bar.parts_button.invoke()
        self.root.update()
        dock = self.bar.parts
        self.assertTrue(dock.frame.winfo_ismapped())
        self.assertEqual(dock.refs, ("A.arm", "B.tip"))
        dock.list.selection_set(0)
        dock.choose()
        return dock

    def test_parts_panel_drafts_motor_pivot_turn_and_parent_only_until_send(self):
        dock = self.parts()
        bar, fields = self.bar, dock.fields
        old = bar.ink.model
        self.assertEqual(fields["x"].get(), "22.5")
        fields["mode"].set("origin")
        dock.pivot_mode()
        self.assertEqual([fields[k].get() for k in "xyz"], ["0", "0", "0"])
        fields["mode"].set("xyz")
        dock.pivot_mode()
        for k, value in zip("xyz", ("4", "2.5", "-3")):
            self.field(fields[k], value)
        dock.buttons["pivot"].invoke()
        self.assertEqual(bar.line.get(), "1 pivot A.arm 4 2.5 -3")
        self.assertIs(bar.ink.model, old)
        self.assertEqual(len(bar.ink.used), 3)
        bar.send.invoke()
        self.assertEqual(bar.ink.part_status()["parts"]["arm"]["pivot"], (4., 2.5, -3.))
        fields["axis"].set("x")
        fields["space"].set("parent")
        self.field(fields["speed"], "-120")
        dock.buttons["motor"].invoke()
        self.assertEqual(bar.line.get(), "2 motor A.arm x -120 parent")
        bar.send.invoke()
        self.clock += .5
        bar.draw()
        self.assertIn("300.0", dock.summary.cget("text"))
        dock.buttons["turn"].invoke()
        self.assertEqual(bar.line.get(), "3 turn A.arm x 30 parent")
        bar.send.invoke()
        dock.buttons["turn"].invoke()
        self.assertIn("Duplicate", bar.hud.cget("text"))
        self.assertIn("Already sent", bar.message.get())
        unchanged = bar.ink.model
        bar.send.invoke()
        self.assertIs(bar.ink.model, unchanged)
        dock.buttons["stop"].invoke()
        bar.send.invoke()
        self.assertFalse(bar.ink.part_status()["parts"]["arm"]["speed"])
        fields["parent"].set("B.tip")
        dock.buttons["parent"].invoke()
        self.assertEqual(bar.line.get(), "5 parent A.arm B.tip")
        bar.send.invoke()
        self.assertEqual(bar.ink.part_status()["parts"]["arm"]["parent"], "tip")
        dock.buttons["unrig"].invoke()
        bar.send.invoke()
        self.assertFalse(bar.ink.model.joints)

    def test_parts_drop_and_same_name_replacement_never_redirect_a_prepared_command(self):
        dock = self.parts()
        bar = self.bar
        dock.buttons["motor"].invoke()
        line = bar.line.get()
        self.assertEqual(line, "1 motor A.arm z 45 local")
        bar.issue("x drop arm")
        bar.issue("y ball arm 10 10 0 7")
        self.assertFalse(dock.selected)
        self.assertEqual(dock.refs, ("B.tip", "y.arm"))
        self.assertEqual(bar.line.get(), line)
        bar.send.invoke()
        self.assertNotIn("1", bar.ink.used)
        self.assertIn("replaced", bar.message.get())
        self.assertFalse(bar.ink.model.joints)
        bar.clear()
        self.assertFalse(dock.refs or dock.selected)

    def test_parts_bad_fields_tabs_hide_and_timeout_do_not_reserve_anything(self):
        dock = self.parts()
        bar = self.bar
        used = dict(bar.ink.used)
        bar.line.set("ACCEPTED DRAFT")
        for raw in ("7 | extra", "turn", "2 4", "999", "nan"):
            self.field(dock.fields["speed"], raw)
            dock.buttons["motor"].invoke()
            self.assertEqual(bar.line.get(), "ACCEPTED DRAFT")
        bar.toggle_marks()
        self.assertFalse(dock.frame.winfo_manager() or dock.selected)
        bar.toggle_parts()
        self.assertFalse(bar.editor.frame.winfo_manager())
        bar.help()
        self.assertFalse(dock.frame.winfo_manager())
        bar.toggle_parts()
        self.assertFalse(bar.examples.winfo_manager())
        bar.toggle_size()
        self.assertFalse(dock.frame.winfo_manager())
        bar.toggle_size()
        bar.toggle_parts()
        bar.hide()
        self.assertFalse(dock.frame.winfo_manager() or dock.refs or bar.ink.model)
        self.assertEqual(bar.ink.used, used)
        self.show()
        self.assertEqual(bar.issue("m turbine"), "accepted")
        bar.toggle_parts()
        self.assertNotIn("m.blade", dock.refs)
        self.assertNotIn("m.water", dock.refs)
        dock.list.selection_set(0)
        dock.choose()
        self.clock = bar.end
        dock.buttons["motor"].invoke()
        self.assertTrue(bar.done)
        self.assertFalse(bar.layer or bar.ink.model)
        self.assertEqual(len(bar.ink.used), len(used) + 1)

    def test_pipe_part_status_duplicate_generation_and_stop(self):
        dock = self.parts()
        bar = self.bar
        pipe = bar.pipe = Mock(incoming=Queue(), halt=threading.Event())
        gen = bar.ink.link.generation
        for packet in ({"line": "spin1 motor A.arm x 90 | PRIVATE"}, {"line": "spin1 motor A.arm x 90.0 local | PRIVATE"},
                       {"line": "bind parent B.tip A.arm"}, {"status": True}):
            pipe.incoming.put((self.clock, gen, packet))
        bar.pump()
        self.assertEqual([c.kwargs["decision"] for c in pipe.reply.call_args_list[:-1]],
                         ["accepted", "duplicate", "accepted"])
        data = pipe.reply.call_args.kwargs
        self.assertEqual(data["model"], "sketch")
        self.assertEqual(data["motion3d"]["parts"]["tip"]["parent"], "arm")
        self.assertEqual(data["motion3d"]["parts"]["arm"]["speed"], 90)
        self.assertNotIn("PRIVATE", repr(pipe.reply.call_args_list))
        bar.clear()
        pipe.incoming.put((self.clock, gen, {"line": "stale turn B.tip z 30"}))
        bar.pump()
        self.assertNotIn("stale", bar.ink.used)
        self.assertFalse(dock.selected or dock.refs)
        pipe.halt.set()
        bar.pump()
        self.assertTrue(bar.done)
        self.assertIsNone(bar.layer)

    def test_edit_panel_pick_by_id_and_apply_one_revision(self):
        dock = self.editor("aa label 40 20 | Upper", "bb label 40 20 | Lower")
        self.field(dock.query, "bb")
        self.bar.line.set("say | Preserve this draft")
        dock.find()
        self.assertEqual(dock.current["ref"], "bb@1")
        self.assertEqual(dock.inputs["text"].get(), "Lower")
        self.assertEqual(dock.inputs["gap"].cget("state"), "disabled")
        self.field(dock.inputs["text"], "Corrected")
        self.field(dock.inputs["x"], "64")
        self.field(dock.inputs["scale"], "125")
        dock.palette["Sky"].invoke()
        self.assertEqual(len(self.bar.ink.used), 2)
        dock.apply.invoke()
        self.root.update()
        self.assertEqual(self.bar.ink.board.labels, {"ink_aa_0": "Upper", "ink_bb_0": "Corrected"})
        self.assertEqual(self.bar.line.get(), "say | Preserve this draft")
        self.assertEqual(dock.current["ref"], "bb@2")
        self.assertEqual(dock.current["center"], [64., 20.])
        self.assertEqual((dock.current["size"], dock.current["color"]), (20, "Sky"))
        self.assertIn("bb@2", self.bar.message.get())
        dock.apply.invoke()
        self.assertEqual(len(self.bar.ink.used), 3)
        self.assertIn("Nothing changed", self.bar.message.get())
        dock.remove.invoke()
        dock.remove.invoke()
        self.assertEqual(dock.current["state"], "removed")
        self.assertEqual(dock.inputs["text"].get(), "")
        self.assertEqual([m.cue_id for m in self.bar.ink.board.marks()], ["ink_aa_0"])
        dock.restore.invoke()
        self.assertEqual(dock.current["ref"], "bb@4")
        self.assertEqual(dock.inputs["text"].get(), "Corrected")
        self.assertEqual(len(self.bar.ink.used), 5)

    def test_follow_panel_double_clicks_cannot_restart_or_renumber(self):
        panel = self.editor("a pulse 30 45", "b label 40 30 | Drive")
        f = panel.follow
        panel.select("b")
        f.target.set("a@1")
        f.keep.set(True)
        f.buttons["attach"].invoke()
        self.assertEqual(panel.current["ref"], "b@2")
        self.assertEqual(panel.inputs["x"].cget("state"), "disabled")
        self.assertEqual(f.buttons["slide"].cget("state"), "disabled")
        for action in ("attach", "look_at", "orbit"):
            f.buttons[action].invoke()
            self.clock += .1
            ink = self.bar.ink
            before = len(ink.used), ink.link.delivered, ink.board.motion.watch, ink.board.motion.move
            f.buttons[action].invoke()
            self.assertEqual(before, (len(ink.used), ink.link.delivered,
                                      ink.board.motion.watch, ink.board.motion.move))
        self.assertEqual(len(self.bar.ink.used), 5)
        f.buttons["stop_motion"].invoke()
        self.assertIsNone(self.bar.ink.board.motion.move)
        f.buttons["release_gaze"].invoke()
        self.assertIsNone(self.bar.ink.board.motion.watch)
        f.buttons["detach"].invoke()
        self.assertEqual(panel.current["ref"], "b@3")
        self.assertEqual(panel.inputs["x"].cget("state"), "normal")
        self.assertFalse(self.bar.ink.links.parents)

    def test_group_draft_in_map_matches_slide_and_keeps_own_deadline(self):
        panel = self.editor("p point 24 30", "t label 34 15 | Hi", "link attach t@1 p@1 keep")
        panel.toggle_map()
        self.root.update()
        panel.select("p")
        canvas = panel.map
        start_x, start_y = canvas.centers["p@1"]
        label_x, label_y = canvas.centers["t@2"]
        _, _, w, h = canvas.area
        canvas.press(Mock(x=start_x, y=start_y))
        canvas.drag(Mock(x=start_x + w * .4, y=start_y + h * .3))
        canvas.release()
        self.assertAlmostEqual(canvas.centers["t@2"][0], label_x + w * .4)
        self.assertAlmostEqual(canvas.centers["t@2"][1], label_y + h * .3)
        self.assertEqual(self.bar.ink.tracking_status()["centers"]["t"], [34., 15.])
        end = self.bar.end
        panel.follow.seconds.set("2")
        panel.follow.buttons["slide"].invoke()
        self.assertEqual(panel.current["ref"], "p@2")
        self.clock += 1
        self.bar.draw()
        self.assertEqual(self.bar.ink.tracking_status()["centers"]["t"], [54., 30.])
        self.assertAlmostEqual(canvas.centers["t@2"][0], label_x + w * .2)
        self.clock += 1
        self.bar.draw()
        self.assertEqual(self.bar.ink.tracking_status()["centers"]["t"], [74., 45.])
        self.assertEqual(self.bar.end, end)
        panel.select("t")
        pt = canvas.centers["t@2"]
        canvas.press(Mock(x=pt[0], y=pt[1]))
        self.assertIsNone(canvas.grabbed)
        self.assertIn("leader", self.bar.message.get())

    def test_target_menu_stale_correction_expiry_and_lost_follower(self):
        panel = self.editor("a ring 32 22", "b label 48 33 | Name")
        panel.select("b")
        f = panel.follow
        f.target.set("a@1")
        self.bar.issue("e move a@1 40 30")
        self.assertEqual(f.target.get(), "")
        self.assertEqual(f.buttons["attach"].cget("state"), "disabled")
        f.target.set("a@2")
        self.bar.ink.submit("x edit a@2 @pink")
        f.buttons["attach"].invoke()
        self.assertFalse(self.bar.ink.links.parents)
        self.assertEqual(f.target.get(), "")
        f.target.set("a@3")
        f.buttons["attach"].invoke()
        self.bar.issue("drop remove a")
        self.assertFalse(panel.current)
        panel.select("b")
        self.assertEqual(panel.current["state"], "lost")
        self.assertIn("recover", f.state.cget("text"))
        f.buttons["detach"].invoke()
        self.assertEqual(panel.current["center"], [48., 33.])
        self.clock += 25
        self.bar.draw()
        self.assertFalse(panel.current or f.options or f.target.get())

    def test_attached_status_and_generation_do_not_leak_label_or_replay(self):
        dock = self.editor("m turbine", "t label 30 40 | PRIVATE_NOTE")
        bar = self.bar
        self.assertIn("m.blade", dock.follow.options)
        p = bar.pipe = Mock(incoming=Queue(), halt=threading.Event())
        gen = bar.ink.link.generation
        for body in ({"line":"a attach t@1 m.blade"}, {"line":"a follow t@1 m.blade"},
                     {"line":"g look_at m.blade"}, {"status":True}):
            p.incoming.put((self.clock, gen, body))
        bar.pump()
        self.assertEqual([c.kwargs["decision"] for c in p.reply.call_args_list[:-1]],
                         ["accepted", "duplicate", "accepted"])
        data = p.reply.call_args.kwargs
        self.assertEqual(data["tracking"]["gaze"], "m.blade")
        self.assertFalse(data["tracking"]["resolved"]["watch"])
        self.assertNotIn("PRIVATE_NOTE", repr(p.reply.call_args_list))
        bar.clear()
        p.incoming.put((self.clock, gen, {"line":"again look_at m.blade"}))
        bar.pump()
        self.assertNotIn("again", bar.ink.used)
        self.assertFalse(bar.ink.links.parents or dock.follow.options)
        p.halt.set()
        bar.pump()
        self.assertTrue(bar.done)
        self.assertFalse(bar.ink.links.tracks or bar.ink.links.parts)

    def test_map_select_drag_and_resize_are_read_only_until_apply(self):
        dock = self.editor("a frame 20 25 40 55", "b label 62 43 | Stay")
        dock.mode.invoke()
        self.root.update()
        view = dock.map
        self.assertTrue(view.winfo_ismapped())
        before = self.bar.ink.board.suggestions
        x, y = view.centers["a@1"]
        view.press(Mock(x=x, y=y))
        self.assertEqual(dock.current["ref"], "a@1")
        _, _, w, h = view.area
        view.drag(Mock(x=x + w * .15, y=y + h * .1))
        view.release()
        self.assertEqual([float(dock.inputs[k].get()) for k in ("x", "y")], [45., 50.])
        cx, cy = view.centers["a@1"]
        u, v = view.handle
        view.press(Mock(x=u, y=v))
        view.drag(Mock(x=cx + (u-cx)*1.5, y=cy + (v-cy)*1.5))
        view.release()
        self.assertEqual(dock.inputs["scale"].get(), "150")
        self.assertEqual(before, self.bar.ink.board.suggestions)
        self.assertEqual(set(self.bar.ink.used), {"a", "b"})
        dock.apply.invoke()
        one, sibling = self.bar.ink.board.suggestions
        self.assertIs(sibling, before[1])
        self.assertEqual(one.points, (300, 275, 600, 725))
        self.assertEqual((one.revision, one.expires), (2, before[0].expires))
        self.assertEqual(dock.current["ref"], "a@2")
        dock.mode.invoke()
        self.root.update()
        self.assertTrue(dock.list.winfo_ismapped())
        self.assertFalse(view.centers or view.handle)

    def test_map_region_edges_cancel_and_unavailable_rows(self):
        dock = self.editor("d region 20 10 80 90", "a line 60 50 40 20",
                           "l layer locked", "b label 70 50 | Keep", "c lock locked")
        dock.mode.invoke()
        self.root.update()
        view = dock.map
        self.assertEqual(set(view.centers), {"a@1"})
        x, y = view.centers["a@1"]
        view.press(Mock(x=x, y=y))
        view.drag(Mock(x=-1000, y=-1000))
        for key, lo in [("x", 10), ("y", 15)]:
            self.assertAlmostEqual(float(dock.inputs[key].get()), lo, delta=.11)
        dock.reset.invoke()
        self.assertFalse(view.grabbed)
        self.assertEqual((dock.inputs["x"].get(), dock.inputs["y"].get()), ("50", "35"))
        view.press(Mock(x=x, y=y))
        self.bar.issue("z remove a")
        self.bar.issue("un unlock locked")
        self.assertFalse(dock.current or view.grabbed)
        view.drag(Mock(x=2, y=3))
        self.assertEqual(set(view.centers), {"b@1"})
        self.assertEqual(self.bar.ink.mark_status()[0]["center"], [70., 50.])
        self.assertEqual(dock.apply.cget("state"), "disabled")

    def test_map_handle_resizes_pointer_and_avoids_neighbor(self):
        dock = self.editor("h point 55 56 size=32 angle=auto", "f halo 51 36 65 58 @gold")
        dock.mode.invoke()
        self.root.update()
        view = dock.map
        dock.select("f")
        import math
        self.assertGreater(math.dist(view.centers["h@1"], view.handle), 2 * view.radius + 1)
        dock.select("h")
        x, y = view.centers["h@1"]
        u, v = view.handle
        view.press(Mock(x=u, y=v))
        view.drag(Mock(x=x+(u-x)*2, y=y+(v-y)*2))
        view.release()
        self.assertEqual(dock.inputs["size"].get(), "64")
        dock.apply.invoke()
        self.assertEqual(dock.current["size"], 64)
        self.assertEqual(self.bar.ink.board.gloves["ink_h_0"].size, 64)
        x, y = view.centers["h@2"]
        view.press(Mock(x=x, y=y))
        self.clock += 25
        self.bar.draw()
        self.assertFalse(dock.current or view.centers or view.grabbed)
        view.drag(Mock(x=37, y=52))
        self.assertEqual(len(self.bar.ink.used), 3)

    def test_editor_validates_before_submission_and_reset_does_not_send(self):
        dock = self.editor("p point 50 40 size=41 gap=8 angle=auto @gold")
        dock.list.selection_set(0)
        dock.choose()
        self.assertEqual(dock.inputs["angle"].get(), "auto")
        for bad in ["-100", "45 gap=7", "40 | Hi", "9999", ""]:
            self.field(dock.inputs["size"], bad)
            dock.apply.invoke()
            self.assertEqual(len(self.bar.ink.used), 1)
        dock.reset.invoke()
        self.assertEqual(dock.inputs["size"].get(), "41")
        self.field(dock.inputs["gap"], "19")
        self.field(dock.inputs["angle"], "-45")
        dock.apply.invoke()
        self.assertEqual((dock.current["angle"], dock.current["gap"]), (315, 19))
        self.field(dock.query, "other")
        dock.remove.invoke()
        self.assertEqual(len(self.bar.ink.used), 2)
        dock.find()
        self.assertIsNone(dock.current)
        self.assertEqual(dock.apply.cget("state"), "disabled")

    def test_earlier_row_expires_without_redirecting_pending_draft(self):
        dock = self.editor("old pulse 20 22")
        self.clock += 2
        self.bar.issue("new label 44 45 | One")
        self.bar.issue("last label 45 44 | Two")
        dock.select("new")
        self.field(dock.inputs["text"], "First")
        self.clock += 22.5
        self.bar.draw()
        self.root.update()
        self.assertEqual(dock.current["ref"], "new@1")
        self.assertEqual(dock.list.curselection(), (0,))
        self.assertEqual(dock.inputs["text"].get(), "First")
        dock.apply.invoke()
        self.assertEqual(self.bar.ink.board.labels["ink_new_0"], "First")
        self.assertEqual(self.bar.ink.board.labels["ink_last_0"], "Two")
        self.clock += 2
        self.bar.draw()
        self.assertIsNone(dock.current)
        self.assertEqual(dock.inputs["text"].get(), "")
        self.assertEqual(dock.list.size(), 0)

    def test_editor_cannot_rearm_after_clear_hide_or_the_deadline(self):
        dock = self.editor("a label 55 60 | One")
        dock.select("a")
        self.field(dock.inputs["text"], "Two")
        self.bar.clear()
        dock.apply.invoke()
        self.assertFalse(self.bar.ink.groups or dock.current)
        self.clock += .1
        self.bar.issue("b label 55 60 | New")
        dock.select("b")
        self.bar.hide()
        dock.remove.invoke()
        self.assertFalse(self.bar.layer or dock.current or dock.frame.winfo_manager())
        self.assertEqual(dock.inputs["text"].get(), "")
        self.show()
        self.bar.issue("c label 55 60 | Three")
        self.bar.toggle_marks()
        dock.select("c")
        self.field(dock.inputs["text"], "Four")
        self.clock = self.bar.end
        dock.apply.invoke()
        self.assertTrue(self.bar.done)
        self.assertFalse(self.bar.layer or self.bar.ink.groups)
        self.assertEqual(set(self.bar.ink.used), {"a", "b", "c"})

    def test_pipe_and_local_draft_race_never_retargets(self):
        dock = self.editor("a label 40 45 | FIRST", "b pulse 40 45")
        bar = self.bar
        dock.select("a")
        self.field(dock.inputs["text"], "SECOND")
        pipe = bar.pipe = Mock(incoming=Queue(), halt=threading.Event())
        for body in ({"line": "pipe edit a@1 | THIRD"}, {"line": "pipe edit a@1 | THIRD"},
                     {"line": "bad move a@1 70 35"}, {"status": True}):
            pipe.incoming.put((self.clock, bar.ink.link.generation, body))
        bar.pump()
        self.assertEqual([c.kwargs.get("decision") for c in pipe.reply.call_args_list[:-1]],
                         ["accepted", "duplicate", "refused"])
        self.assertEqual(pipe.reply.call_args.kwargs["marks"][0]["ref"], "a@2")
        self.assertFalse(dock.current)
        self.assertNotIn("THIRD", str(pipe.reply.call_args_list))
        self.assertEqual(dock.inputs["text"].get(), "")
        dock.apply.invoke()
        self.assertEqual(bar.ink.board.labels["ink_a_0"], "THIRD")
        dock.select("a@1")
        self.assertFalse(dock.current)
        dock.select("a@2")
        self.field(dock.inputs["text"], "FOURTH")
        bar.ink.submit("early edit a@2 | FIFTH")
        dock.apply.invoke()
        self.assertFalse(dock.current)
        self.assertEqual(bar.ink.board.labels["ink_a_0"], "FIFTH")
        self.assertEqual(set(bar.ink.used), {"a", "b", "pipe", "early"})
        pipe.halt.set()
        bar.pump()
        self.assertTrue(bar.done)

    def test_marks_are_optional_and_preserve_layer_ownership_and_hide_on_compact(self):
        dock = self.editor("a path 15 25 35 45 55 65", "b lock main")
        generation = self.bar.ink.link.generation
        self.assertEqual(dock.list.size(), 1)
        dock.select("a")
        self.assertEqual(dock.apply.cget("state"), "disabled")
        self.bar.issue("c unlock main")
        dock.select("a")
        self.field(dock.inputs["scale"], "75")
        dock.apply.invoke()
        self.assertEqual([m.revision for m in self.bar.ink.board.suggestions], [2, 2])
        self.bar.help()
        self.assertFalse(dock.current or dock.frame.winfo_manager())
        self.bar.toggle_marks()
        self.assertFalse(self.bar.examples.winfo_manager())
        self.bar.toggle_size()
        self.root.update()
        self.assertFalse(dock.frame.winfo_ismapped())
        self.assertTrue(self.bar.stop.winfo_ismapped() and self.bar.toggle.winfo_ismapped())
        self.assertEqual(generation, self.bar.ink.link.generation)

    def test_cue_draft_uses_selected_mark_and_stale_send_never_retargets(self):
        dock = self.editor("a label 44 45 | Private label")
        bar = self.bar
        dock.select("a@1")
        dock.cue.invoke()
        line = bar.line.get()
        self.assertEqual(line, "1 cue on a@1 -> pulse @gold")
        self.assertIn("on a@1", bar.hud.cget("text"))
        self.assertEqual(set(bar.ink.used), {"a"})
        bar.issue("x move a@1 20 30")
        bar.apply()
        self.assertEqual(bar.line.get(), line)
        self.assertNotIn("1", bar.ink.used)
        self.assertFalse(bar.ink.playback.current)
        dock.select("a@2")
        dock.cue.invoke()
        self.assertIn("on a@2", bar.line.get())
        bar.apply()
        self.assertEqual(bar.ink.tracking_status()["attachments"]["1"]["target"], "a@2")
        dock.select("a@2")
        dock.cue.invoke()
        self.assertIn("Duplicate", bar.hud.cget("text"))
        bar.apply()
        self.assertNotIn("2", bar.ink.used)

    def test_parts_cue_draft_refuses_a_missing_sample_and_preserves_creation_id(self):
        dock = self.parts()
        bar = self.bar
        bar.line.set("untouched")
        dock.buttons["cue"].invoke()
        self.assertEqual(bar.line.get(), "untouched")
        self.worker.sample.return_value = ModelFrame(
            bar.ink.model, Image.new("RGBA", (80, 50)), {"arm": (.5, .48)}, self.clock, False
        )
        bar.draw()
        dock.buttons["cue"].invoke()
        self.assertEqual(bar.line.get(), "1 cue on A.arm -> pulse @gold")
        bar.issue("x drop arm")
        bar.issue("y ball arm 0 0 0 5")
        bar.apply()
        self.assertNotIn("1", bar.ink.used)
        self.assertIn("on A.arm", bar.line.get())
        self.assertIsNone(bar.cue_key)

    def test_compact_stop_targets_only_the_presented_id_and_preserves_the_draft(self):
        self.show()
        bar = self.bar
        bar.line.set("cue fly 22 39 ms=900 -> arrow 70 40 | Hello")
        self.assertIn("text +0.9s", bar.hud.cget("text"))
        self.assertIn("896, 288", bar.hud.cget("text"))
        bar.apply()
        self.assertEqual(bar.cue_key, "1")
        self.assertIn("Flying", bar.cue_label)
        bar.toggle_size()
        self.root.update()
        self.assertTrue(bar.cue_stop.winfo_ismapped())
        bar.issue("new cue -> halo 25 25 | New")
        bar.stop_cue("1")
        self.assertEqual(bar.cue_key, "new")
        bar.line.set("3 label 52 55 | Next")
        bar.cue_stop.invoke()
        self.assertIsNone(bar.cue_key)
        self.assertEqual(bar.line.get(), "3 label 52 55 | Next")
        self.assertEqual(set(bar.ink.used), {"1", "new"})
        self.assertEqual(set(bar.ink.groups), {"1", "new"})
        self.clock += 2
        bar.draw()
        self.assertFalse(bar.ink.buddy.accepted or bar.ink.link.pending)
        self.assertTrue(bar.layer)

    def test_compound_guide_draft_retry_and_expiry_in_compact_entry(self):
        self.show()
        bar = self.bar
        bar.help()
        bar.topic("Cues")
        bar.list.selection_set(0)
        bar.choose(None)
        initial = bar.line.get()
        self.assertFalse(bar.ink.used or bar.ink.link.pending)
        bar.apply()
        bar.choose(None)
        self.assertEqual(bar.line.get(), initial)
        self.assertIn("Duplicate", bar.hud.cget("text"))
        bar.apply()
        self.assertEqual(len(bar.ink.link.pending), 1)
        bar.toggle_size()
        bar.toggle_quick()
        self.root.update()
        self.assertTrue(bar.entry.winfo_ismapped() and bar.cue_stop.winfo_ismapped())
        self.clock = bar.end
        bar.refresh()
        self.assertTrue(bar.done)
        self.assertFalse(bar.ink.link.pending or bar.cue_key or bar.ink.buddy.accepted)

    def test_compact_long_id_keeps_the_countdown_and_stop_in_both_layouts(self):
        self.show()
        bar = self.bar
        key = "W" * 22
        bar.issue(f"{key} cue ms=3500 -> highlight 44 45 | Arrival.")
        self.assertIn("highlight", bar.cue_label)
        bar.toggle_size()
        for quick in (False, True):
            if quick:
                bar.toggle_quick()
            self.root.update()
            self.assertIn(key, bar.cue_label)
            self.assertIn("Text in 3.5s", bar.cue_label)
            self.assertNotIn("highlight", bar.cue_label)
            self.assertTrue(bar.cue_stop.winfo_ismapped())
            self.assertGreaterEqual(bar.cue_stop.winfo_width(), bar.cue_stop.winfo_reqwidth())
        bar.toggle_size()
        self.assertIn("highlight", bar.cue_label)

    def test_compound_pipe_reports_redacted_state_and_operator_stop_without_replay(self):
        self.show()
        bar = self.bar
        bar.pipe = pipe = Mock(incoming=Queue(), halt=threading.Event())
        generation = bar.ink.link.generation
        text = "c cue -> label 40 50 | SecretTitle | SecretExplanation"
        for command in ({"line": text}, {"line": text}, {"status": True}):
            pipe.incoming.put((self.clock, generation, command))
        bar.pump()
        first, retry, status = pipe.reply.call_args_list
        self.assertEqual(first.kwargs["decision"], "accepted")
        self.assertEqual(retry.kwargs["decision"], "duplicate")
        self.assertEqual(status.kwargs["compound"]["caption"], "pending")
        self.assertNotIn("Secret", repr(pipe.reply.call_args_list))
        bar.cue_stop.invoke()
        self.assertEqual(pipe.reply.call_args.args, ("cue_stopped",))
        self.clock += 2
        pipe.incoming.put((self.clock, generation, {"line": text}))
        bar.pump()
        self.assertEqual(pipe.reply.call_args.kwargs["decision"], "duplicate")
        self.assertFalse(bar.ink.buddy.accepted or bar.ink.link.pending)
        self.assertTrue(bar.layer)

    def test_compound_due_cannot_run_past_display_loss_or_attached_stop(self):
        self.show()
        bar = self.bar
        bar.issue("a cue -> halo 60 40 | Wait")
        self.clock = bar.ink.playback.current.due
        self.layer.verify.side_effect = OSError("Lost owner")
        bar.refresh()
        self.assertIsNone(bar.layer)
        self.assertFalse(bar.ink.buddy.accepted or bar.ink.link.pending)
        self.layer.verify.side_effect = None
        self.show()
        bar.pipe = pipe = Mock(incoming=Queue(), halt=threading.Event())
        bar.issue("b cue -> ring 60 40 | Later")
        self.clock = bar.ink.playback.current.due
        pipe.halt.set()
        bar.draw()
        self.assertTrue(bar.done)
        self.assertFalse(bar.ink.buddy.accepted or bar.ink.link.pending)

    def test_manual_dock_and_guide_do_not_change_ownership(self):
        bar = self.bar
        self.assertIsNone(bar.layer)
        bar.apply()
        self.assertFalse(bar.ink.used)
        self.show()
        self.root.update()
        generation = bar.ink.link.generation
        bar.help()
        self.root.update()
        bar.topic("Cinder")
        bar.list.selection_set(0)
        bar.choose(None)
        self.assertTrue(bar.entry.get().startswith("1 fly"))
        bar.apply()
        bar.draw()
        self.assertEqual(len(bar.ink.used), 1)
        self.assertEqual(bar.entry.get(), "")
        bar.read_manual()
        self.root.update()
        self.assertIn("Cinder on the desktop", bar.manual.get("1.0", "end"))
        self.assertLessEqual(
            self.root.winfo_rooty() + self.root.winfo_height(), self.root.winfo_screenheight()
        )
        with patch.object(self.root, "clipboard_clear") as clear, patch.object(
            self.root, "clipboard_append"
        ) as append:
            bar.copy_brief()
            clear.assert_called_once_with()
            append.assert_called_once_with(BRIEF)
        for name in guide()["topics"]:
            bar.topic(name)
            self.root.update()
            self.assertTrue(bar.list.size())
        bar.toggle_size()
        self.root.update()
        self.assertTrue(bar.compact and bar.stop.winfo_ismapped() and bar.toggle.winfo_ismapped())
        self.assertFalse(bar.entry.winfo_ismapped())
        self.assertEqual(bar.ink.link.generation, generation)
        bar.toggle_size()
        bar.draw()
        self.assertEqual(bar.ink.link.generation, generation)
        self.assertTrue(bar.entry.winfo_ismapped())
        self.assertTrue(self.layer.present.called)

    def test_demo_stops_hidden_and_keeps_ids_reserved(self):
        bar = self.bar
        self.show()
        bar.demo()
        self.assertTrue(bar.compact)
        for i in range(122):
            self.clock += 0.25
            bar.draw()
            if bar.layer is None:
                break
        self.assertIn("finished", bar.message.get())
        self.assertEqual(len(bar.ink.used), 38)
        self.assertFalse(bar.layer or bar.playlist or bar.ink.model or bar.compact)
        self.worker.close.assert_called_once()
        self.show()
        bar.demo()
        self.assertIsNone(bar.playlist)

    def test_interrupted_demo_cannot_resume_or_accept_duplicate_replacement(self):
        bar = self.bar
        self.show()
        bar.demo()
        self.clock += 0.1
        bar.draw()
        self.assertIsNotNone(bar.ink.model)
        bar.unmap(Mock(widget=self.root))
        self.assertFalse(bar.layer or bar.playlist or bar.ink.model)
        end = bar.end
        self.show()
        self.clock += 5.0
        bar.draw()
        self.assertEqual(bar.end, end)
        self.assertIsNone(bar.ink.model)
        self.assertIsNone(bar.issue("grow build 7"))
        self.assertEqual(bar.issue("grow build 8"), "duplicate")
        self.assertIsNone(bar.ink.model)

    def test_pipe_status_fence_and_stop(self):
        bar = self.bar
        self.show()
        pipe = bar.pipe = Mock(incoming=Queue(), halt=threading.Event())
        generation = bar.ink.link.generation
        queue = pipe.incoming
        queue.put((self.clock, generation, {"line": "1 star 20 30"}))
        bar.clear()
        self.clock += 0.1
        cur = bar.ink.link.generation
        self.assertNotEqual(cur, generation)
        queue.put((self.clock - 2, cur, {"line": "2 star 12 30"}))
        queue.put((self.clock, cur, {"line": "3 build 4", "extra": 1}))
        queue.put((self.clock, cur, {"line": "4 pulse 30 70"}))
        queue.put((self.clock, cur, {"tools": True}))
        queue.put((self.clock, cur, {"status": True}))
        bar.pump()
        self.assertEqual(set(bar.ink.used), {"4"})
        self.assertEqual(
            [item.args[0] for item in pipe.reply.call_args_list[-2:]], ["tools", "status"]
        )
        self.assertEqual(
            sum(call.kwargs.get("decision") == "refused" for call in pipe.reply.call_args_list), 3
        )
        pipe.halt.set()
        bar.pump()
        self.assertTrue(bar.done)
        self.assertIsNone(bar.layer)
        pipe.close.assert_called_once()

    def test_still_frames_recheck_owner_and_editors_and_allow_full_refresh(self):
        self.show()
        bar = self.bar
        bar.steady.set(True)
        bar.changed()
        bar.draw()
        self.layer.present.assert_called_once()
        self.layer.verify.reset_mock()
        with patch.object(bar.parts, "sync") as parts, patch.object(bar.editor, "sync") as marks:
            bar.draw()
            self.layer.verify.assert_called_once()
            self.layer.present.assert_called_once()
            marks.assert_called_once()
            parts.assert_called_once()
        self.layer.api.client_rect.return_value = (240, 20, 820, 180)
        bar.draw()
        self.assertEqual(self.layer.present.call_count, 2)
        bar.reuse.set(False)
        bar.draw()
        bar.draw()
        self.assertEqual(self.layer.present.call_count, 4)
        self.assertFalse(bar.ink.used)

    def test_idle_ownership_failure_disarms_before_any_redraw(self):
        self.show()
        bar = self.bar
        bar.issue("a build")
        bar.draw()
        self.layer.verify.side_effect = OSError("Owner changed")
        bar.refresh()
        self.assertFalse(bar.layer or bar.ink.board.listening)
        self.layer.present.assert_called_once()
        self.layer.close.assert_called_once()
        self.worker.close.assert_called_once()
        self.assertEqual(set(bar.ink.used), {"a"})

    def test_early_render_request_is_only_for_an_accepted_change_and_releases_on_clear(self):
        self.show()
        bar = self.bar
        bar.issue("a turbine")
        bar.draw()
        self.assertEqual(bar.issue("b view 20 30"), "accepted")
        self.assertEqual(bar.issue("b view 20 30"), "duplicate")
        self.assertIsNone(bar.issue("b view 21 30"))
        self.assertEqual(bar.issue("b2 view 15 20"), "accepted")
        self.assertEqual(bar.issue("c label 50 50 | Hub"), "accepted")
        self.worker.request.assert_not_called()
        self.root.update_idletasks()
        self.worker.request.assert_called_once()
        self.assertIs(self.worker.request.call_args.args[0], bar.ink.model)
        self.assertEqual(bar.issue("b3 view 7 20"), "accepted")
        self.assertEqual(bar.issue("d off"), "accepted")
        self.assertEqual(bar.issue("d off"), "duplicate")
        self.root.update_idletasks()
        self.worker.request.assert_called_once()
        self.worker.discard.assert_called_once()
        bar.clear()
        self.assertEqual(self.worker.discard.call_count, 2)
        self.assertEqual(bar.issue("a turbine"), "duplicate")
        self.assertIsNone(bar.ink.model)
        self.worker.close.assert_not_called()

    def test_urgent_tick_is_single_for_new_local_marks_and_never_for_retries_or_pipe(self):
        self.show()
        bar = self.bar
        bar.timer = self.root.after(9000, bar.refresh)
        old = bar.timer
        with patch.object(self.root, "after", wraps=self.root.after) as after:
            self.assertEqual(bar.issue("a label 45 50 | Main"), "accepted")
            self.assertTrue(bar.quick_tick)
            self.assertNotEqual(old, bar.timer)
            self.assertEqual(bar.issue("b label 25 50 | Second"), "accepted")
            self.assertEqual(bar.issue("a label 45 50 | Main"), "duplicate")
            after.assert_called_once_with(2, bar.refresh)
            self.root.after_cancel(bar.timer)
            bar.timer = None
            bar.refresh()
            self.assertFalse(bar.quick_tick)
            after.reset_mock()
            self.assertEqual(bar.issue("b label 25 50 | Second"), "duplicate")
            self.assertIsNone(bar.issue("b label 92 92 | Other"))
            bar.reuse.set(False)
            bar.issue("c label 10 50 | Third")
            bar.reuse.set(True)
            bar.pipe = Mock(halt=threading.Event())
            bar.issue("d label 50 80 | Fourth")
            after.assert_not_called()

    def test_view_wait_is_bounded_and_ends_when_a_matching_frame_arrives(self):
        self.show()
        bar = self.bar
        bar.issue("a turbine")
        bar.draw()
        bar.issue("b view 16 20")
        self.root.update_idletasks()
        self.assertAlmostEqual(bar.view_until - self.clock, .096)
        with patch.object(self.root, "after", return_value="test") as after:
            bar.refresh()
            after.assert_called_once_with(7, bar.refresh)
            self.clock += .1
            bar.refresh()
            after.assert_called_with(24, bar.refresh)
            bar.timer = None
        bar.issue("c view 18 21")
        self.root.update_idletasks()
        self.worker.sample.return_value = ModelFrame(
            bar.ink.model, Image.new("RGBA", (128, 80)), {}, self.clock, False
        )
        bar.draw()
        self.assertEqual(bar.view_until, 0)

    def test_pending_view_cannot_survive_hide_or_resume_in_a_different_generation(self):
        self.show()
        bar = self.bar
        bar.issue("a turbine")
        bar.draw()
        bar.issue("b view 16 20")
        self.assertIsNotNone(bar.pending_view)
        bar.hide()
        self.assertIsNone(bar.pending_view)
        self.show()
        self.root.update_idletasks()
        self.worker.request.assert_not_called()
        self.assertEqual(bar.issue("b view 16 20"), "duplicate")
        self.assertIsNone(bar.ink.model)

    def test_frame_expiring_during_composition_cannot_present_or_leave_linked_labels(self):
        self.show()
        bar = self.bar
        bar.issue("a turbine")
        bar.draw()
        bar.issue("l label 50 30 | Tip")
        bar.issue("at attach l@1 a.blade")
        self.worker.sample.return_value = ModelFrame(
            bar.ink.model, Image.new("RGBA", (128, 80), "yellow"),
            {"blade": (.62, .44)}, self.clock, False,
        )
        original = bar.painter.paint

        def slow(*args, **kwargs):
            image = original(*args, **kwargs)
            if kwargs.get("model_frame"):
                self.assertTrue(bar.painter._labels)
                self.clock += .56
            return image

        with patch.object(bar.painter, "paint", side_effect=slow):
            bar.draw()
        self.assertFalse(bar.painter._labels or bar.painter._model_key)
        self.assertFalse(bar.ink.links.observed(self.clock))
        self.assertEqual(self.layer.present.call_count, 2)

    def test_stop_during_paint_suppresses_upload_and_closes_once(self):
        self.show()
        bar = self.bar
        bar.pipe = pipe = Mock(halt=threading.Event())
        bar.issue("a build 4")
        draw = bar.painter.paint

        def interrupted(*args, **kw):
            frame = draw(*args, **kw)
            pipe.halt.set()
            return frame

        with patch.object(bar.painter, "paint", side_effect=interrupted):
            bar.draw()
        self.assertTrue(bar.done)
        self.layer.present.assert_not_called()
        pipe.close.assert_called_once()
        self.worker.close.assert_called_once()
        self.layer.close.assert_called_once()

    def test_expiry_during_idle_tick_closes_instead_of_reusing_the_last_upload(self):
        self.show()
        bar = self.bar
        bar.draw()
        with patch.object(bar.painter, "paint", side_effect=lambda *a, **kw: setattr(self, "clock", bar.end)):
            bar.refresh()
        self.assertTrue(bar.done)
        self.assertIsNone(bar.timer)
        self.layer.present.assert_called_once()
        self.layer.close.assert_called_once()

    def test_sustained_lag_still_disarms_static_output(self):
        self.show()
        bar = self.bar
        bar.steady.set(True)
        bar.changed()
        for _ in range(4):
            self.clock += .6
            bar.refresh()
            self.root.after_cancel(bar.timer)
            bar.timer = None
        self.assertIsNone(bar.layer)
        self.layer.present.assert_called_once()
        self.layer.close.assert_called_once()

    def test_display_loss_precedes_use_and_disarms_the_model(self):
        self.show()
        self.bar.issue("x build")
        self.layer.verify.side_effect = OSError("Changed geometry")
        self.assertIsNone(self.bar.issue("y pulse 20 20"))
        self.assertNotIn("y", self.bar.ink.used)
        self.assertFalse(self.bar.ink.board.listening or self.bar.layer)
        self.layer.close.assert_called_once()
        self.worker.close.assert_called_once()

    def test_local_deadline_even_if_hidden(self):
        self.show()
        self.bar.hide()
        self.clock += 180
        self.bar.refresh()
        self.assertTrue(self.bar.done)
        self.assertIsNone(self.bar.layer)

    def test_numberless_manual_entry_receipts_and_intentional_repeats(self):
        self.show()
        bar = self.bar
        bar.line.set("point 44 45 | Hi")
        self.assertIn("Auto ID 1", bar.hud.cget("text"))
        self.assertIn("563, 324 px", bar.hud.cget("text"))
        self.assertFalse(bar.ink.used or bar.ink.board.suggestions)
        bar.send.invoke()
        self.assertIn("Accepted ID 1", bar.message.get())
        bar.apply()
        self.assertEqual(len(bar.ink.used), 1)
        old = bar.ink.buddy.bubble
        count = bar.ink.link.delivered
        bar.line.set("point 44.0 45 | Hi")
        bar.apply()
        self.assertIn("Duplicate ID 1", bar.message.get())
        self.assertEqual(bar.ink.link.delivered, count)
        self.assertIs(old, bar.ink.buddy.bubble)
        self.assertEqual(len(bar.ink.board.suggestions), 1)
        bar.fresh.invoke()
        self.assertTrue(bar.entry.get().startswith("2 point"))
        self.assertEqual(len(bar.ink.used), 1)
        bar.apply()
        self.assertEqual(set(bar.ink.used), {"1", "2"})
        bar.clear()
        bar.line.set("point 44 45 | Hi")
        bar.apply()
        self.assertFalse(bar.ink.groups or bar.ink.buddy.bubble)
        self.assertIn("Duplicate ID 2", bar.message.get())

    def test_invalid_input_stays_editable_without_consuming_an_id(self):
        self.show()
        bar = self.bar
        bar.line.set("point 44")
        bar.apply()
        self.assertIn("Not sent", bar.message.get())
        self.assertEqual(bar.line.get(), "point 44")
        self.assertFalse(bar.ink.used)
        bar.auto.invoke()
        bar.line.set("point 44 45")
        bar.apply()
        self.assertFalse(bar.ink.used)
        bar.line.set("p point 44 45")
        bar.apply()
        self.assertIn("p", bar.ink.used)
        bar.line.set("p point 50 35")
        bar.apply()
        self.assertIn("already used", bar.message.get())
        self.assertEqual(len(bar.ink.board.suggestions), 1)

    def test_screen_and_region_preview_is_read_only_even_in_compact_entry(self):
        self.show()
        bar = self.bar
        bar.issue("a region 80 90 20 10")
        bar.toggle_size()
        bar.toggle_quick()
        self.root.update()
        generation = bar.ink.link.generation
        self.assertTrue(bar.compact and bar.quick and bar.entry.winfo_ismapped())
        self.assertTrue(bar.toggle.winfo_ismapped() and bar.stop.winfo_ismapped())
        self.assertFalse(any(q.winfo_ismapped() for q in bar.secondary))
        bar.line.set("line 0 0 100 100")
        self.assertIn("Region → 256, 72 → 1024, 648 px", bar.hud.cget("text"))
        bar.line.set("region 0 0 100 100")
        self.assertIn("Screen → 0, 0 → 1279, 719 px", bar.hud.cget("text"))
        bar.line.set("view -35 12")
        self.assertNotIn("px", bar.hud.cget("text"))
        self.assertEqual(list(bar.ink.used), ["a"])
        bar.toggle_quick()
        bar.toggle_size()
        self.root.update()
        self.assertTrue(all(q.winfo_ismapped() for q in bar.secondary))
        self.assertEqual(bar.ink.link.generation, generation)

    def test_last_minute_click_cannot_rearm_or_replay_or_lift_the_ceiling(self):
        self.show()
        bar = self.bar
        bar.issue("n point 48 37")
        gen = bar.ink.link.generation
        end = bar.end
        bar.add_time()
        self.assertEqual(bar.end, end)
        bar.toggle_size()
        self.clock = end - 30
        bar.update_clock()
        self.assertEqual(bar.clock_mood, "warning")
        self.assertIn("left", bar.clock.get())
        self.assertEqual(bar.extend.cget("state"), "normal")
        self.clock += 20
        bar.update_clock()
        self.assertEqual(bar.clock_mood, "urgent")
        bar.extend.invoke()
        bar.add_time()
        self.assertEqual(bar.end, end + 60)
        self.assertEqual(bar.clock_mood, "normal")
        self.assertEqual(bar.ink.link.generation, gen)
        self.assertEqual(bar.issue("n point 48 37"), "duplicate")
        for _ in range(31):
            self.clock = bar.end - 1
            bar.add_time()
        self.assertEqual(bar.end, end + 1620)
        self.assertEqual(bar.extend.cget("state"), "disabled")
        bar.hide()
        self.clock = bar.end
        bar.show()
        self.assertTrue(bar.done)
        self.assertIsNone(bar.layer)

    def test_expiry_during_display_check_refuses_instead_of_sending(self):
        self.show()
        bar = self.bar
        self.clock = bar.end - .1
        self.layer.verify.side_effect = lambda: setattr(self, "clock", bar.end)
        bar.line.set("star 31 42")
        bar.apply()
        self.assertTrue(bar.done)
        self.assertFalse(bar.ink.used or bar.ink.link.delivered)
        self.layer.close.assert_called_once()

    def test_hidden_demo_pipe_and_timed_launch_keep_original_deadline(self):
        from aurora_little_buddy import main
        with patch("aurora_buddy_ink_bar.launch", return_value=0) as start:
            for extra in ([], ["--seconds", "180"], ["--seconds", "15"], ["--ink-stdio"], ["--headless"]):
                self.assertEqual(main(["--live-ink", *extra]), 0)
                self.assertEqual(start.call_args.kwargs["extendible"], not extra)
        self.show()
        bar = self.bar
        end = bar.end
        self.clock = end - 50
        bar.demo()
        bar.add_time()
        bar.hide()
        bar.add_time()
        self.show()
        pipe = bar.pipe = Mock(incoming=Queue(), halt=threading.Event())
        bar.add_time()
        pipe.incoming.put((self.clock, bar.ink.link.generation, {"line": "point 12 30"}))
        pipe.incoming.put((self.clock, bar.ink.link.generation, {"extend": True}))
        bar.pump()
        self.assertEqual(bar.end, end)
        self.assertFalse(bar.ink.used)
        self.assertEqual(pipe.reply.call_count, 2)
        self.assertTrue(all(c.kwargs["decision"] == "refused" for c in pipe.reply.call_args_list))
