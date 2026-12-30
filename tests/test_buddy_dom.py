"""ST2 adapter checks on the disposable offline card. No personal profiles or desktop surfaces."""

from __future__ import annotations

from contextlib import contextmanager, redirect_stderr
from dataclasses import replace
from io import StringIO
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from aurora_buddy_dom import BUTTONS, CARD, DomTargets, isolated_card, practice_map
from aurora_buddy_dom_practice import DomGuide, execute, rehearse
from aurora_buddy_targets import Element, Identity, Rect, Snapshot, TargetLost, TargetRegistry
from aurora_little_buddy import main

ENGINE = os.environ.get("AURORA_DOM_TEST_BROWSER", "chromium")


@contextmanager
def optional_browser():
    """A named browser qualification must never silently skip the requested engine."""
    try:
        yield
    except RuntimeError as exc:
        if "AURORA_DOM_TEST_BROWSER" not in os.environ and (
            "optional requirements-worker-browser" in str(exc)
            or "Executable doesn't exist" in str(exc.__cause__)
        ):
            raise unittest.SkipTest(str(exc)) from exc
        raise


class PracticeContracts(unittest.TestCase):
    def test_viewport_containment_portrait_and_wide(self):
        for viewport, fit in (((400, 800), (460, 0, 820, 720)), ((1200, 300), (0, 200, 1280, 520))):
            m = practice_map(viewport, (1280, 720))
            self.assertEqual(m.surface, "practice")
            self.assertEqual(m.placement.xyxy, fit)
            self.assertEqual(m.point(viewport[0] / 2, viewport[1] / 2), (500, 500))
            self.assertEqual(m.unproject(640, 360), (viewport[0] / 2, viewport[1] / 2))
            self.assertRaises(TargetLost, m.bounds, Rect(-1, 0, 100, 100))
        for viewport in ((0, 720), (10.25, 100), (True, 10), (1, 16384)):
            self.assertRaises(TargetLost, practice_map, viewport, (1280, 720))

    def test_ambiguity_is_scoped_and_breaks_continuity_before_the_next_read(self):
        registry = TargetRegistry(clock=lambda: 10.0)
        view = registry.open("browser.dom", "first", "card")
        key = Identity(view, "button", "review")
        other = Identity(registry.open("browser.dom", "other", "card"), "button", "review")
        button = Element("review", "button", "initial", Rect(10, 10, 50, 50))
        frame = Snapshot(view, 1, 10.0, practice_map((120, 90), (1280, 720)), (button,), True)
        self.assertEqual(registry.publish(frame), "accepted")
        old = registry.acquire(key, 1)
        for bad in ((other,), (key, key), [key], ("review",)):
            self.assertRaises(ValueError, replace, frame, ambiguous=bad)
        conflict = replace(frame, revision=2, ambiguous=(key,))
        self.assertEqual(registry.publish(conflict), "accepted")
        self.assertEqual(registry.publish(conflict), "duplicate")
        self.assertRaisesRegex(ValueError, "Conflicting", registry.publish, replace(conflict, ambiguous=()))
        self.assertRaisesRegex(TargetLost, "Ambiguous", registry.read, key)
        registry.publish(replace(frame, revision=3))
        self.assertRaises(TargetLost, old.current)
        self.assertEqual(registry.acquire(key, 3).current().since, 3)

    def test_cli_route_is_opt_in_and_mutually_exclusive(self):
        with patch("aurora_buddy_dom_practice.execute", return_value=0) as run, redirect_stderr(StringIO()):
            self.assertEqual(main(["--track-dom"]), 0)
            run.assert_called_once_with("chromium", "review", None)
            self.assertEqual(
                main(
                    [
                        "--track-dom",
                        "firefox",
                        "--dom-target",
                        "preview",
                        "--headless",
                        "--frame",
                        "view.png",
                    ]
                ),
                0,
            )
            run.assert_called_with("firefox", "preview", Path("view.png"))
            for args in (
                ["--dom-target", "review"],
                ["--track-dom", "file://example"],
                ["--track-dom", "--dom-target", "title"],
            ):
                self.assertRaises(SystemExit, main, args)
            for extra in (
                ["--codex"],
                ["--character", "Cinder owl"],
                ["--track-card"],
                ["--demo"],
                ["--seconds", "20"],
                ["--continuous"],
                ["--voice-track"],
                ["--verify-card", "a.mp4"],
                ["--record-card", "a.mp4"],
            ):
                self.assertRaises(SystemExit, main, ["--track-dom", *extra])
            self.assertEqual(run.call_count, 2)

    def test_never_overwrite_outputs_even_on_racing_creation(self):
        with tempfile.TemporaryDirectory() as d, redirect_stderr(StringIO()), patch(
            "aurora_buddy_dom_practice.rehearse"
        ) as run:
            f = Path(d) / "proof.png"
            f.write_bytes(b"old")
            self.assertEqual(execute("chromium", "review", f), 2)
            self.assertEqual(execute("chromium", "review", f.with_suffix(".txt")), 2)
            run.assert_not_called()
            self.assertEqual(f.read_bytes(), b"old")
            new = Path(d) / "new.png"

            def create_other(*a, **kw):
                new.write_bytes(b"other")
                return {}, b"replacement"

            run.side_effect = create_other
            self.assertEqual(execute("chromium", "review", new), 2)
            self.assertEqual(new.read_bytes(), b"other")

    def test_missing_engine_or_failed_guide_never_select_another_route(self):
        with self.assertRaises(ValueError), isolated_card("unregistered"):
            self.fail()
        with patch(
            "aurora_buddy_dom_practice.rehearse", side_effect=RuntimeError("engine missing")
        ) as runner, redirect_stderr(StringIO()) as stderr:
            self.assertEqual(execute("webkit", "preview"), 2)
            runner.assert_called_once_with("webkit", "preview", picture=False)
            self.assertIn("engine missing", stderr.getvalue())


class CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        card = isolated_card(ENGINE)
        with optional_browser():
            cls.page = card.__enter__()
        cls.addClassCleanup(card.__exit__, None, None, None)
        print("Isolated DOM check", ENGINE, cls.page.context.browser.version, flush=True)

    def setUp(self):
        self.page.set_viewport_size({"width": 1280, "height": 720})
        self.page.goto(CARD.as_uri(), wait_until="load")
        self.registry = TargetRegistry()

    def attach(self):
        source = DomTargets(self.page, self.registry)
        self.addCleanup(source.close)
        return source

    def guide(self, target="review", **kwargs):
        guide = DomGuide(self.page, target, **kwargs)
        self.addCleanup(guide.close)
        return guide

    def assert_gone(self, g):
        status = g.link.status()
        self.assertFalse(status["targets"] or status["watching"] or status["smart_arrows"])
        self.assertNotIn("button", status["revisions"])
        self.assertFalse(status["pending"] or status["display_confirmed"])

    def test_both_roles_remain_exact_across_layouts_and_a_matching_heading(self):
        self.page.locator("h1").evaluate("h => h.textContent='Review'")
        source = self.attach()
        for w, h in ((1280, 720), (800, 600), (412, 800), (960, 540), (1440, 720)):
            self.page.set_viewport_size(dict(width=w, height=h))
            frame = source.observe()
            self.assertEqual(len(frame.elements), 2)
            for key, label in BUTTONS.items():
                obs = self.registry.read(source.identity(key))
                self.assertEqual(obs.since, 1)
                expected = self.page.get_by_role("button", name=label, exact=True).bounding_box()
                x, y = expected["x"], expected["y"]
                bounds = (x, y, x + expected["width"], y + expected["height"])
                for actual, val in zip(obs.native.xyxy, bounds):
                    self.assertAlmostEqual(actual, val, delta=0.1)
                self.assertEqual(obs.mapping.surface, "practice")
                for position in (obs.projected.xyxy[:2], obs.projected.xyxy[2:]):
                    self.assertTrue(0 <= position[0] <= 1280 and 0 <= position[1] <= 720)
                self.assertEqual(obs.identity.role, "button")
        self.assertEqual(self.page.locator("#hits").inner_text(), "Target activations · 0")
        self.assertRaises(ValueError, source.identity, "Review heading")

    def test_compared_with_native_card_at_equal_layout(self):
        import tkinter as tk
        from aurora_buddy_card import TestCard

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Needs Tk for calibration: {exc}")
        self.addCleanup(root.destroy)
        root.withdraw()
        card = TestCard(root, root.quit)
        self.page.set_viewport_size(dict(width=960, height=540))
        self.page.add_style_tag(
            content="""
            main>section>button {position:fixed; top:238px; width:190px; height:80px;z-index:2}
            #review {left:676px} #preview {left:300px}
            .row,#note,footer{display:none}
        """
        )
        source = self.attach()
        native = practice_map((960, 540), (1280, 720))
        for frame in (0, 100, 130):
            card.update(frame)
            self.page.locator("#review").evaluate("(b,y)=>b.style.top=y+'px'", card.y - 40)
            source.observe()
            for control in card.elements():
                obs = self.registry.read(source.identity(control.object_id))
                self.assertEqual(obs.native, control.bounds)
                self.assertEqual((obs.projected, obs.normalized), native.bounds(control.bounds))
        self.assertEqual(len(tuple(card.elements())), 2)

    def test_motion_zoom_and_scroll_move_one_mark_and_never_renew(self):
        g = self.guide()
        first = g.start()
        original = g.board.suggestions[0]
        key = g.source.identity("review")
        rows = [first]
        for change in (
            "document.body.style.height='1800px';window.scrollTo(0,60)",
            "document.body.style.zoom=1.25",
            "document.getElementById('review').style.transform='translateX(-20px)'",
        ):
            self.page.evaluate(change)
            rows.append(g.update())
        self.assertAlmostEqual(first["source_bounds"][1] - rows[1]["source_bounds"][1], 60, delta=0.2)
        self.assertGreater(rows[2]["source_bounds"][3] - rows[2]["source_bounds"][1], 95)
        self.page.set_viewport_size(dict(width=940, height=650))
        rows.append(g.update())
        self.assertEqual([r["mark_revision"] for r in rows], [1, 2, 3, 4, 5])
        self.assertEqual(len({r["instance"] for r in rows}), 1)
        self.assertEqual(len({r["generation"] for r in rows}), 1)
        self.assertEqual(g.update()["mark_revision"], 5)
        self.assertEqual(g.link.delivered, 3)
        self.assertTrue(g.duplicate_suppressed)
        self.assertEqual(
            (original.key, original.expires), (g.board.suggestions[0].key, g.board.suggestions[0].expires)
        )
        self.assertEqual(g.board.suggestions[1].points, rows[-1]["normalized"])
        self.assertEqual(g.board.motion.watch.target.find(g.board.suggestions), g.board.suggestions[0])
        self.assertRaises(TargetLost, g.source.registry.acquire, key, 1)
        self.assertRaises(ValueError, g.link.submit, dict(id="button", visual=["pin", 200, 100]))
        self.assertRaises(TargetLost, g.start)

    def test_ambiguity_does_not_dismiss_unrelated_mark_or_follow_duplicate(self):
        g = self.guide()
        g.board.draw("box", (20, 20, 50, 50))
        ink = g.board.ink
        g.start()
        g.link.submit(dict(id="spare", visual=["pin", 130, 450]))
        g.link.advance()
        self.page.evaluate(
            """() => {
            const decoy=document.createElement('button');decoy.setAttribute('aria-label','Review');
            document.body.prepend(decoy);
        }"""
        )
        self.assertRaisesRegex(TargetLost, "Ambiguous", g.update)
        self.assert_gone(g)
        self.assertEqual(g.board.ink, ink)
        self.assertEqual(g.link.status()["revisions"], {"spare": 1})
        self.page.locator("body>button").evaluate("node=>node.remove()")
        self.assertRaises(TargetLost, g.update)
        self.assert_gone(g)
        self.assertEqual(
            g.link.submit(dict(id="spare", visual=["pin", 130, 450]))[0]["decision"], "duplicate"
        )

    def test_replacement_and_between_poll_removal_break_identity(self):
        for change in (
            "b=>b.replaceWith(b.cloneNode(true))",
            "b=>{let parent=b.parentElement;b.remove();parent.append(b)}",
        ):
            with self.subTest(change=change):
                g = self.guide()
                old = g.start()
                self.page.locator("#review").evaluate(change)
                self.assertRaises(TargetLost, g.update)
                self.assert_gone(g)
                self.assertRaises(TargetLost, g.binding.current)
                replacement = g.source.registry.read(g.source.identity("review"))
                self.assertEqual(replacement.native.xyxy, old["source_bounds"])
                self.assertNotEqual(replacement.instance, old["instance"])
                self.assertRaises(TargetLost, g.update)
                g.close()
                fresh = self.guide()
                self.assertNotEqual(fresh.start()["generation"], old["generation"])
                fresh.close()

    def test_obscured_clipped_hidden_and_renamed_controls(self):
        for expr in (
            "b=>b.hidden=true",
            "b=>b.style.opacity=0",
            "b=>b.parentElement.style.visibility='hidden'",
            "b=>b.setAttribute('aria-hidden','true')",
            "b=>b.setAttribute('role','heading')",
            "b=>b.setAttribute('aria-label','Preview')",
            "b=>b.style.transform='translateY(-260px)'",
            "b=>b.style.pointerEvents='none'",
            """b=>{const r=b.getBoundingClientRect(),cover=document.createElement('div');
                Object.assign(cover.style,{position:'fixed',left:(r.x+34)+'px',top:(r.y+24)+'px',
                    width:'20px',height:'6px',pointerEvents:'none',background:'black'});
                document.body.append(cover)}""",
            """b=>{const box=b.getBoundingClientRect(),mask=document.createElement('div');
                Object.assign(mask.style,{position:'fixed',left:(box.x+box.width/2-6)+'px',
                    top:(box.y+box.height/2-6)+'px',width:'12px',height:'12px',background:'black'});
                document.body.append(mask)}""",
            "b=>{b.parentElement.style.overflow='hidden';b.style.transform='translateX(185px)'}",
        ):
            with self.subTest(expr=expr):
                self.page.reload()
                g = self.guide()
                g.start()
                self.page.locator("#review").evaluate(expr)
                self.assertRaises(TargetLost, g.update)
                self.assert_gone(g)
                g.close()

    def test_same_url_reload_then_old_close_cannot_retire_new_generation(self):
        old = self.attach()
        sel = self.registry.acquire(old.identity("review"), old.observe().revision)
        self.page.reload()
        self.assertRaises(TargetLost, sel.current)
        new = self.attach()
        self.assertNotEqual(new.view, old.view)
        self.assertRaises(TargetLost, old.observe)
        old.close()
        self.assertEqual(new.observe().revision, 1)
        self.assertEqual(self.registry.read(new.identity("review")).identity.view, new.view)
        self.assertRaises(ValueError, DomTargets, self.page, self.registry)

    def test_one_producer_per_page_even_across_registries(self):
        g = self.guide()
        g.start()
        self.assertRaisesRegex(ValueError, "already", DomTargets, self.page, TargetRegistry())
        self.assertEqual(g.update()["mark_revision"], 1)
        g.close()
        fresh = self.guide()
        fresh.start()
        g.close()
        self.assertRaisesRegex(ValueError, "already", DomTargets, self.page, self.registry)
        self.assertEqual(fresh.update()["mark_revision"], 1)

    def test_second_page_is_a_stop_even_if_closed_before_next_poll(self):
        g = self.guide()
        g.start()
        temp = self.page.context.new_page()
        try:
            temp.set_content("<h1>Review</h1><button id='review'>Review</button>")
            self.assertRaises(TargetLost, g.binding.current)
            self.assertRaises(TargetLost, DomTargets, temp, self.registry)
        finally:
            temp.close()
        self.assertRaises(TargetLost, g.update)
        self.assert_gone(g)

    def test_same_url_in_unowned_context_is_ineligible(self):
        other = self.page.context.browser.new_context(
            offline=True, service_workers="block", accept_downloads=False
        )
        try:
            tab = other.new_page()
            tab.goto(CARD.as_uri(), timeout=2500)
            self.assertRaises(TargetLost, DomTargets, tab, self.registry)
        finally:
            other.close()

    def test_inactive_original_releases_even_if_focus_returns(self):
        g = self.guide()
        g.start()
        self.page.evaluate("() => window.dispatchEvent(new Event('blur'))")
        self.assertRaises(TargetLost, g.update)
        self.assert_gone(g)

    def test_reminder_change_is_independent_and_large_document_fails_closed(self):
        g = self.guide()
        first = g.start()
        find = self.page.get_by_role

        def countdown(*args, **kw):
            self.page.locator("#clock").evaluate("e=>e.textContent='8 s left'")
            return find(*args, **kw)

        with patch.object(self.page, "get_by_role", side_effect=countdown):
            self.assertEqual(g.update()["instance"], first["instance"])
        self.page.evaluate(
            "() => {for(let i=0;i<129;++i)document.body.append(document.createElement('div'))}"
        )
        self.assertRaisesRegex(TargetLost, "limit", g.update)
        self.assert_gone(g)

    def test_surface_stop_and_user_takeover_keep_reserved_cues(self):
        for action in ("surface", "stop", "control", "resize"):
            with self.subTest(action=action):
                g = self.guide()
                g.start()
                if action == "surface":
                    g.link.change_surface(True)
                elif action == "stop":
                    g.link.disarm()
                elif action == "resize":
                    g.link.viewport = (1024, 720)
                else:
                    g.board.place(570, 630)
                self.assertRaises(TargetLost, g.update)
                self.assert_gone(g)
                self.assertRaises(TargetLost, g.start)
                self.assertRaises(ValueError, g.link.submit, dict(id="button", visual=["pin", 130, 450]))
                self.assertEqual(g.link.delivered, 3)
                g.close()

    def test_duplicate_conflict_reorder_and_expiry(self):
        now = [10.0]
        registry = TargetRegistry(clock=lambda: now[0])
        source = DomTargets(self.page, registry)
        self.addCleanup(source.close)
        first = source.observe()
        selection = registry.acquire(source.identity("preview"), first.revision)
        now[0] += 0.25
        self.assertEqual(registry.publish(first), "duplicate")
        self.assertRaisesRegex(ValueError, "Conflicting", registry.publish, replace(first, elements=()))
        now[0] += 0.25
        self.assertRaises(TargetLost, selection.current)
        next_frame = source.observe()
        self.assertRaises(TargetLost, selection.current)
        self.assertRaisesRegex(ValueError, "Out-of-order", registry.publish, first)
        self.assertEqual(next_frame.revision, first.revision + 1)

    def test_discard_read_that_exceeded_ttl_or_mutated_while_sampling(self):
        g = self.guide()
        g.start()
        clock = g.source.registry.clock
        with patch.object(g.source.registry, "clock", side_effect=(clock(), clock() + 1)):
            self.assertRaises(TargetLost, g.update)
        self.assert_gone(g)
        g.close()
        source = self.attach()
        frame = source.observe()
        binding = self.registry.acquire(source.identity("review"), frame.revision)
        find = self.page.get_by_role

        def mutate(*args, **kwargs):
            self.page.locator("#review").evaluate("b=>b.setAttribute('aria-label','Other')")
            return find(*args, **kwargs)

        with patch.object(self.page, "get_by_role", side_effect=mutate):
            self.assertRaisesRegex(TargetLost, "during measurement", source.observe)
        self.assertRaises(TargetLost, binding.current)

    def test_time_fence_stays_strict_on_coarse_clock(self):
        g = self.guide(clock=lambda: 55.0)
        self.assertRaises(ValueError, g.start)
        self.assertTrue(g.link.closed)
        self.assert_gone(g)
        for _ in range(4):
            fresh = self.guide()
            self.assertEqual(fresh.start()["mark_revision"], 1)
            fresh.close()

    def test_ttl_and_close_never_follow_old_positions_after_target_removal(self):
        g = self.guide()
        g.start()
        self.page.locator("#review").evaluate("b=>b.remove()")
        self.assertRaises(TargetLost, g.update)
        self.assert_gone(g)
        self.assertEqual(g.source.registry.read(g.source.identity("preview")).identity.object_id, "preview")
        g.close()
        g.close()
        self.assertFalse(self.page.is_closed())


class BrowserRunTests(unittest.TestCase):
    def test_scale_factor_does_not_multiply_css_bounds_and_closed_page_retires_binding(self):
        with optional_browser(), isolated_card(ENGINE, device_scale=2) as page:
            registry = TargetRegistry()
            source = DomTargets(page, registry)
            try:
                frame = source.observe()
                bound = registry.acquire(source.identity("review"), frame.revision)
                expected = page.get_by_role("button", name="Review", exact=True).bounding_box()
                self.assertEqual(source.metrics["device_scale"], 2)
                row = bound.current()
                self.assertAlmostEqual(row.projected.left, expected["x"], delta=0.5)
                self.assertEqual(row.native, row.projected)
                page.close()
                self.assertRaises(TargetLost, bound.current)
                self.assertRaises(TargetLost, source.observe)
            finally:
                source.close()

    def test_end_to_end_receipt_and_stable_png(self):
        with optional_browser():
            report, png = rehearse(ENGINE, "preview", picture=True)
        from io import BytesIO
        from PIL import Image

        self.assertEqual(report["delivered"], 3)
        self.assertEqual(report["activations"], 0)
        self.assertTrue(report["duplicate_suppressed"] and report["replacement_released"])
        self.assertEqual([s["mark_revision"] for s in report["samples"]], [1, 2, 3, 4, 5])
        self.assertEqual({s["object_id"] for s in report["samples"]}, {"preview"})
        self.assertTrue(all(s["watching"] == "button" and s["arrow"]["points"] for s in report["samples"]))
        self.assertEqual(report["surface"], "practice")
        self.assertFalse(report["display_confirmed"])
        with Image.open(BytesIO(png)) as image:
            self.assertEqual(image.size, (1280, 720))
            self.assertEqual(image.format, "PNG")
            image.verify()
