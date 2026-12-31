"""Regression gates for the live and headless path effects, editor and optional profiles."""

from __future__ import annotations

import io
import json
import math
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from aurora_avatar_effects import particle_share
from aurora_buddy_flow import STYLES, MAX_PARTICLES
from aurora_buddy_flow_render import Path as Sampler, paint, crest, particles
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_render import ASSETS, InkPainter
from aurora_buddy_live_ink import LiveInk, read_line, project
from aurora_buddy_scene_file import Step, create, decode
from aurora_buddy_support import read_profiles, Support
from tests import test_buddy_live_ink as fixtures

LINE = "s flow stream 14 50 50 30 87 50"
DOTS = "d flow particles 12 52 40 72 88 62 seed=17 density=56 spread=14 trail=24 @gold"
WAVE = "w flow wave 14 23 83 21 speed=-135 wavelength=180 amp=22 width=3 @sky"
CUBIC = "k flow wave 10 50 55 55 87 49 a2=70,35 b1=50,22 curve=bezier"


class Flows(TestCase):
    def setUp(self):
        self.now = 1.0
        self.ink = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.ink.close)
        self.size = (1280, 720)
        self.ink.show(*self.size)
        self.now = 2.0
        self.bank = self.ink.flows

    def send(self, *items):
        for line in items:
            self.assertEqual(self.ink.submit(line), "accepted", line)

    def expect_failure(self, line):
        before = self.ink.used.copy(), self.bank.live.copy()
        with self.assertRaises(ValueError, msg=line):
            self.ink.submit(line)
        self.assertEqual(before, (self.ink.used, self.bank.live))

    def test_numeric_turbine_flow_and_older_path_coexist(self):
        self.assertEqual(read_line("t flow 18").tool, "flow")
        self.send("spin turbine", "t flow 18", "path1 path 20 30 45 40 58 47", WAVE)
        self.assertEqual(self.ink.model.flow, 18)
        self.assertEqual(self.ink.kinds["path1"], "path")
        self.assertEqual(self.bank.live["w"].style.kind, "wave")
        self.assertEqual(self.ink.submit("t flow 18"), "duplicate")
        self.expect_failure("t flow wave 10 20 40 80")

    def test_default_canonical_form_auto_id_and_changed_digest(self):
        self.send(LINE)
        self.now += 2.0
        same = "s flow stream 14.0 50 50 30 87.0 50 spacing=52 curve=smooth @Mint width=4 ms=24000 speed=110"
        old = self.bank.live["s"]
        self.assertEqual(self.ink.submit(same), "duplicate")
        self.assertIs(old, self.bank.live["s"])
        automatic = prepare_entry(same[2:], self.ink.used, automatic=True)
        self.assertTrue(automatic.automatic)
        self.assertEqual(automatic.cmd.key, "s")
        self.assertEqual(automatic.state(self.ink.used), "duplicate")
        self.expect_failure(LINE + " speed=112")
        self.assertEqual(self.ink.submit(automatic.numbered("new")), "accepted")

    def test_effects_do_not_implicitly_fly_or_consume_marks(self):
        self.send("hi fly 50 55 ms=2000")
        prior = self.ink.board.motion.move
        self.send(DOTS, WAVE, LINE)
        self.assertIs(prior, self.ink.board.motion.move)
        self.assertFalse(self.ink.board.suggestions)
        self.assertEqual(list(self.bank.live), ["d", "w", "s"])
        self.expect_failure("four flow wave 4 67 60 34")
        self.send("bye flow stop w@1", "four flow wave 4 67 60 34")
        self.assertEqual(len(self.bank.live), 3)

    def test_settings_and_refusals_do_not_spend_ids(self):
        for suffix in [
            "",
            "stream",
            "stream 12 23",
            "stream 2 2 2 2",
            "wave 2 2 4 3 1",
            "wave 2 3 8 4 amp=0",
            "wave 2 3 8 4 spacing=23",
            "wave 1 2 3 4 ms=60001",
            "stream 11 20 31 45 speed=0",
            "particles 1 3 6 7 speed=-601",
            "wave 2 3 8 4 @mint @sky",
            "stream 2 3 8 4 @apple",
            "particles 1 2 3 4 density=81",
            "particles 1 2 3 4 trail=2 trail=2",
            "wave 2 3 8 4 a1=12,14",
            "stream 1 2 3 4 pace=ease",
            "stream 2 3 4 5 0 0 @sky seed=47",
            "stop g@1 | no",
            "resume x@0",
            "edit w@1 wave 0 0 25 25 ms=5000",
            "pause x",
            "speed x@1",
            "reverse x@2",
            "particles 1 3 4 7 seed=4.5",
            "wave 0 0 12 33 curve=bezier b7=25,28",
            "wave " + " ".join(str(i) for i in range(20)),
        ]:
            with self.subTest(value=suffix):
                self.expect_failure("k flow " + suffix)
        self.send(CUBIC)

    def test_hold_reverse_and_speed_are_phase_continuous(self):
        self.send(DOTS)
        self.now += 1.7

        def phase():
            return self.bank.live["d"].phase(self.now)

        at = phase()
        self.send("p flow pause d@1")
        self.now += 3.1
        self.assertEqual(phase(), at)
        self.send("u flow reverse d@2", "k flow resume d@3")
        self.assertAlmostEqual(phase(), at)
        self.now += 1.0
        self.assertAlmostEqual(phase(), at - 110)
        self.send("z flow speed d@4 88")
        self.now += 1.0
        self.assertAlmostEqual(phase(), at - 22)
        self.assertEqual(self.ink.submit("p flow pause d@1"), "duplicate")
        self.expect_failure("other flow stop d@1")
        self.expect_failure("conflict flow speed d@5 88")
        self.expect_failure("u flow reverse d@5")
        self.assertFalse(self.bank.live["d"].paused)

    def test_edit_keeps_time_layer_reference_and_no_implicit_restart(self):
        self.send("one layer ink", CUBIC, "two layer notes")
        initial = self.bank.live["k"]
        self.now += 0.35
        self.send("change flow edit k@1 stream 5 36 45 42 71 17 @gold")
        updated = self.bank.live["k"]
        self.assertEqual((updated.layer, updated.ref, updated.until), ("ink", "k@2", initial.until))
        self.assertEqual(updated.phase(self.now), initial.phase(self.now))
        self.assertNotEqual(updated.plan, initial.plan)
        self.expect_failure("late flow edit k@1 particles 25 35 75 30")
        self.send("s flow stop k@2")
        self.assertFalse(self.bank.live)
        self.assertEqual(self.ink.submit(CUBIC), "duplicate")
        self.assertEqual(self.ink.submit("s flow stop k@2"), "duplicate")
        self.assertFalse(self.bank.live)

    def test_steady_and_paused_deadlines_are_real_time(self):
        self.ink.board.reduced = True
        self.send(WAVE + " ms=1100", "p flow pause w@1")
        self.assertTrue(self.ink.cue_status()["flows"][0]["steady"])
        self.now += 1.1
        self.assertNotIn("flows", self.ink.cue_status())
        self.ink.tick()
        self.assertFalse(self.bank.live)

    def test_lock_hide_show_and_protected_clear(self):
        self.send(DOTS, "l layer rear", WAVE, "b back rear")
        self.assertEqual([f.key for f in self.bank.visible(self.ink, self.now)], ["w", "d"])
        self.send("h hide rear")
        self.assertEqual([f.key for f in self.bank.visible(self.ink, self.now)], ["d"])
        self.expect_failure("r flow reverse w@1")
        self.send("s show rear", "lock1 lock rear")
        self.expect_failure("c clear")
        self.expect_failure("r flow pause w@1")
        self.send("stop flow stop w@1", "c clear")
        self.assertFalse(self.bank.live)

    def test_region_clear_hide_and_generation_never_restore_ids(self):
        self.send(LINE, "a region 5 5 40 40")
        self.assertFalse(self.bank.live)
        self.send(WAVE, "reset screen", DOTS)
        self.ink.link.viewport = (1440, 900)
        self.ink.tick()
        self.assertFalse(self.bank.live)
        self.send("j flow wave 12 22 50 50")
        self.ink.hide()
        self.assertFalse(self.bank.live)
        self.ink.show(*self.size)
        for line in [DOTS, WAVE, LINE, "j flow wave 12 22 50 50"]:
            self.assertEqual(self.ink.submit(line), "duplicate")
        self.assertFalse(self.bank.live)

    def test_steep_cubic_clipped_to_region_at_both_scales(self):
        self.send("reg region 20 25 80 75", "fx flow wave 0 0 100 0 curve=bezier a1=30,0 b1=70,5 amp=75 @sky")
        item = self.bank.live["fx"]
        for size in (self.size, (640, 360)):
            im = Image.new("RGBA", size)
            paint(im, item, self.now + 0.2, False, 80)
            x, y, u, v = im.getbbox()
            self.assertTrue(
                x >= 0.2 * size[0] and u <= 0.8 * size[0] and y >= 0.25 * size[1] and v <= 0.75 * size[1]
            )
        self.send("small region 20 25 20.1 25.1")
        self.expect_failure("a flow stream 0 0 5 7")

    def test_particle_budget_and_reproducibility(self):
        self.send(DOTS)
        f = self.bank.live["d"]
        path = Sampler(f.plan)
        options = f.style.values()
        source = list(particles(path, 10, options, MAX_PARTICLES))
        self.assertEqual(len(source), 56)
        self.assertEqual(source, list(particles(path, 10, options, 1000)))
        self.assertNotEqual(source, list(particles(path, 10, {**options, "seed": 15}, 1000)))
        old = [SimpleNamespace(tool="cloud") for i in range(8)]
        budget = particle_share(old, 3)
        self.assertEqual(len(list(particles(path, 0, options, budget))), budget)
        self.assertLessEqual(11 * budget, 320)
        self.assertEqual(particle_share(old), 40)

    def test_wave_propagates_with_fixed_ends(self):
        self.send(WAVE)
        path = Sampler(self.bank.live["w"].plan)
        for t in range(-4, 5):
            self.assertEqual(crest(path, 0, t, 10, 100), 0)
            self.assertEqual(crest(path, path.length, t, 10, 100), 0)
        self.assertAlmostEqual(crest(path, 225, 0, 10, 100), crest(path, 245, 20, 10, 100))
        self.assertAlmostEqual(crest(path, 225, 50, 10, 100), -10)

    def test_render_changes_motion_and_freezes_steady_across_time(self):
        self.send(LINE, WAVE, DOTS)
        for item in self.bank.live.values():

            def sample(t, quiet=False):
                im = Image.new("RGBA", (640, 360))
                paint(im, item, t, quiet, 80)
                self.assertTrue(im.getbbox())
                return im.tobytes()

            self.assertNotEqual(sample(self.now), sample(self.now + 0.28))
            self.assertEqual(sample(self.now, True), sample(self.now + 2.0, True))
            self.assertEqual(sample(self.now), sample(self.now))

    def test_cached_pixels_do_not_survive_expiry_or_stop(self):
        q = self.ink
        q.board.reduced = True
        pt = InkPainter((640, 360))
        raw = pt.paint(q, changes_only=True).tobytes()
        self.send(WAVE)
        self.assertNotEqual(pt.paint(q, changes_only=True).tobytes(), raw)
        self.assertIsNone(pt.paint(q, changes_only=True))
        self.send("stop flow stop w@1")
        self.assertEqual(pt.paint(q, changes_only=True).tobytes(), raw)
        self.send(DOTS + " ms=1100")
        pt.paint(q, changes_only=True)
        self.now += 1.5
        self.assertEqual(pt.paint(q, changes_only=True).tobytes(), raw)
        self.assertIsNone(pt.paint(q, changes_only=True))

    def test_scene_remap_stop_and_repeat(self):
        steps = [Step(0, LINE), Step(2, LINE), Step(430, "b flow reverse s@1"), Step(820, "c flow pause s@2")]
        scene = decode(create("recording", steps, 2700).encode())
        self.assertEqual(len(scene.steps), 3)
        self.ink.scenes.stage(self.ink, scene)
        initial = "take recall " + scene.tag
        self.send(initial)
        self.ink.scenes.advance(self.ink)
        self.now += 0.51
        self.ink.scenes.advance(self.ink)
        live = next(iter(self.bank.live.values()))
        self.assertEqual(live.revision, 2)
        self.assertNotEqual(live.key, "s")
        self.send("end stop_scene take")
        self.assertFalse(self.bank.live)
        self.assertEqual(self.ink.submit(initial), "duplicate")
        self.assertFalse(self.bank.live)
        with self.assertRaises(ValueError):
            create("recording", [Step(0, "s flow pause missing@1")], 1000)

    def test_headless_and_redacted_status(self):
        with tempfile.TemporaryDirectory() as folder:
            stream = (ASSETS / "flow-lab.jsonl").read_bytes()
            out = Path(folder) / "only.png"
            report = rehearse(io.BytesIO(stream), frame=out)
            self.assertTrue(out.is_file())
            self.assertEqual((report["accepted"], report["duplicates"]), (3, 1))
            self.assertEqual([v["style"] for v in report["flows"]], list(STYLES))
            self.assertFalse(report["marks"])
            self.assertTrue(all("coords" not in f and "token" not in f for f in report["flows"]))


class Editor(TestCase):
    setUp = fixtures.Controls.setUp
    show = fixtures.Controls.show

    def open(self, kind):
        p = self.bar.routes
        p.toggle()
        p.flow.tabs[kind].invoke()
        self.root.update()
        return p, p.flow

    def test_draft_preview_apply_edit_and_single_receipt(self):
        b = self.bar
        p, f = self.open("stream")
        self.assertIsNotNone(p.preview)
        self.assertIsNone(b.ink.flows.preview)
        self.assertFalse(b.ink.used or b.ink.flows.live)
        self.show()
        b.draw()
        self.assertTrue(b.ink.flows.preview)
        p.x.set("29")
        self.assertEqual(b.ink.flows.preview.coords[2], 290)
        f.tabs["wave"].invoke()
        self.assertNotIn("spacing", p.command(p.draft))
        self.assertFalse(b.ink.used)
        saved = b.ink.flows.preview.plan
        p.controls["fly"].invoke()
        self.assertEqual(len(b.ink.used), 1)
        self.assertFalse(p.visible() or b.ink.flows.preview or b.ink.active_route)
        self.assertEqual(f.current.plan, saved)
        start = f.current
        self.clock += 0.1
        for op in ("pause", "reverse", "resume"):
            f.controls[op].invoke()
        self.assertEqual(f.current.style.speed, -110)
        self.assertEqual(f.current.revision, 4)
        self.assertFalse(f.current.paused)
        f.action("stop", start)
        self.assertIsNotNone(f.current)
        f.controls["edit"].invoke()
        f.tabs["particles"].invoke()
        f.options["particles", "density"].set("50")
        self.assertEqual(f.current.style.kind, "wave")
        self.assertEqual([v.style.kind for v in b.ink.flows.visible(b.ink, self.clock)], ["particles"])
        p.controls["fly"].invoke()
        self.assertEqual(f.current.style.kind, "particles")
        self.assertEqual(f.current.until, start.until)
        b.toggle_size()
        self.root.update()
        self.assertTrue(f.controls["stop"].winfo_ismapped())
        f.controls["stop"].invoke()
        self.assertFalse(b.ink.flows.live or b.ink.flows.preview or b.ink.active_route)
        self.assertEqual(len(b.ink.used), 6)

    def test_preview_switch_off_cancel_and_new_surface(self):
        self.show()
        p, f = self.open("wave")
        q = self.bar.ink
        self.assertTrue(q.flows.preview)
        p.check.invoke()
        self.assertIsNone(q.flows.preview)
        p.check.invoke()
        self.assertTrue(q.flows.preview)
        f.tabs[""].invoke()
        self.assertIsNone(q.flows.preview)
        self.assertIn("route", p.command(p.draft))
        f.tabs["particles"].invoke()
        f.speed.set("0")
        self.assertFalse(p.preview or q.flows.preview)
        self.assertEqual(str(p.controls["fly"]["state"]), "disabled")
        f.speed.set("254")
        p.arm(None)
        f.speed.set("133")
        p.fly()
        self.assertFalse(q.used)
        self.bar.issue("a region 10 10 80 80")
        self.assertFalse(p.visible() or q.flows.preview)
        self.bar.hide()
        self.assertFalse(f.current)

    def test_load_compact_and_duplicate_after_stop(self):
        self.show()
        b = self.bar
        p, f = self.open("stream")
        b.line.set(CUBIC + " | Only one path.")
        p.controls["load"].invoke()
        self.assertEqual(p.draft.handles, ((1, 500, 220), (2, 700, 350)))
        self.assertEqual(p.caption, "Only one path.")
        self.assertEqual(p.key, "k")
        p.controls["fly"].invoke()
        self.assertEqual(list(b.ink.flows.live), ["k"])
        f.controls["stop"].invoke()
        p.toggle()
        b.line.set(CUBIC + " | Only one path.")
        p.controls["load"].invoke()
        p.controls["fly"].invoke()
        self.assertIn("Duplicate", b.message.get())
        self.assertFalse(b.ink.flows.live)
        b.fresh_id()
        b.apply()
        self.assertEqual(len(b.ink.flows.live), 1)
        self.assertFalse(p.visible() or b.ink.flows.preview)

    def test_editor_ignores_empty_or_invalid_source_and_keeps_unrelated_entry(self):
        self.show()
        p, f = self.open("particles")
        b = self.bar
        b.line.set("x say | My draft")
        f.source_x.set("100.1")
        self.assertFalse(b.ink.flows.preview)
        f.source_x.set("10")
        f.speed.set("10 20")
        self.assertFalse(b.ink.flows.preview)
        f.speed.set("20")
        p.controls["entry"].invoke()
        self.assertEqual(b.line.get(), "x say | My draft")
        p.controls["fly"].invoke()
        self.assertEqual(b.line.get(), "x say | My draft")
        self.assertTrue(f.current)
        self.clock += 25
        b.draw()
        self.assertFalse(f.current or f.controls)

    def test_controls_next_stop_others_and_full_ledger(self):
        self.show()
        b = self.bar
        for cmd in [LINE, DOTS, WAVE]:
            self.assertEqual(b.issue(cmd), "accepted")
        f = b.routes.flow
        self.assertEqual(f.current.key, "w")
        f.controls["next"].invoke()
        self.assertEqual(f.current.key, "s")
        f.controls["stop"].invoke()
        self.assertEqual(set(b.ink.flows.live), {"w", "d"})
        for i in range(320 - len(b.ink.used)):
            b.ink.used["used" + str(i)] = b"spent"
        f.controls["stop"].invoke()
        self.assertEqual(len(b.ink.flows.live), 1)
        b.clear()
        self.assertEqual(len(b.ink.used), 320)
        self.assertFalse(b.ink.flows.live or f.controls)

    def test_virtual_cursor_changes_wave_without_native_input(self):
        self.show()
        p, f = self.open("wave")
        p.bezier_button.invoke()
        p.cursor.invoke()
        g = p.grips
        token = g.status()["route_cursor"]["token"]
        event = dict(token=token, target="a1", x=30, y=21)
        g.offer(event)
        with self.assertRaises(ValueError):
            g.offer(event)
        self.assertTrue(p.preview.flow)
        self.assertTrue(p.preview.plan.controls)
        self.assertFalse(self.bar.ink.used or g.buttons)

    def test_support_profiles_need_a_revealed_button_and_stable_config(self):
        from tkinter import Frame

        with tempfile.TemporaryDirectory() as folder, patch(
            "aurora_buddy_support.webbrowser.open"
        ) as browser, patch.dict(os.environ, {"AURORA_SUPPORT_DISABLED": "0"}):
            cfg = Path(folder) / "profiles.json"
            data = dict(
                schema="aurora.public-support.v1",
                url="https://ko-fi.com/example",
                alternatives=["https://github.com/sponsors/example"],
                credit="@Example",
            )
            cfg.write_text(json.dumps(data), "utf8")
            host = Frame(self.root)
            host.pack()
            button = Support(host, host, path=cfg)
            self.root.update()
            button.links[0].invoke()
            self.assertFalse(browser.called)
            button.button.invoke()
            self.root.update()
            self.assertFalse(browser.called)
            button.links[1].invoke()
            browser.assert_called_once_with(data["alternatives"][0], new=2)
            cfg.write_text(json.dumps(dict(data, url="https://venmo.com/u/Other")), "utf8")
            button.links[0].invoke()
            self.assertEqual(browser.call_count, 1)
            with patch.dict(os.environ, {"AURORA_SUPPORT_DISABLED": "1"}):
                self.assertIsNone(Support(host, host, path=cfg).button)
            for value in (
                "https://bank.example/profile",
                "https://ko-fi.com/name?amount=100",
                "file:///example",
                "https://ko-fi.com/na\nme",
            ):
                cfg.write_text(json.dumps(dict(data, url=value)), "utf8")
                self.assertIsNone(read_profiles(cfg))
            self.assertEqual([cfg], list(Path(folder).iterdir()))
            self.assertFalse(self.bar.ink.used)

    def test_take_contains_no_flow_preview_or_duplicate_receipts(self):
        self.show()
        b = self.bar
        b.scenes.record()
        p, f = self.open("stream")
        f.tabs["wave"].invoke()
        self.assertFalse(b.scenes.take.rows)
        p.controls["fly"].invoke()
        original = b.scenes.take.rows[0].line
        self.assertEqual(b.issue(original), "duplicate")
        self.assertEqual(len(b.scenes.take.rows), 1)
        self.clock += 0.1
        f.controls["reverse"].invoke()
        b.scenes.end_take(b.scenes.take)
        self.assertEqual(len(b.ink.scenes.scene.steps), 2)
