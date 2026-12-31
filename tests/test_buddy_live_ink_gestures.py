"""Recorded selection, deliberate target choice and transport parity for Cinder gestures."""

from dataclasses import replace
from io import BytesIO
import json
import math
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from aurora_buddy_gesture import (MAX_BYTES, Pick, bind, decode, from_receipt,
                                  load, make, save, teach, template)
from aurora_buddy_gesture_panel import display, rows
from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_links import LinkRequest
from aurora_buddy_ink_render import ASSETS
from aurora_buddy_live_ink import LiveInk, read_line
from aurora_buddy_motion3d import Sample
from aurora_buddy_scene_file import Step, create, remap
from tests import test_buddy_live_ink as fixtures


EXAMPLE = ASSETS / "show-and-loop.gesture.json"
FIRST = "old cue fly 21 42 look 62 39 face happy ms=1100 bend=-87 drift=5 seed=7 -> pulse 62 39 @gold | First."
SECOND = "other cue flight=figure8 ms=2900 radius=110 -> point 62 39 size=28 angle=auto gap=9 | Second."


def recording(*times):
    return create("recording", [Step(t, line) for t, line in zip(times, (FIRST, SECOND))], max(times)+500)


def gesture():
    return teach(recording(150, 2350), [0, 1])


def sheet(*events):
    return BytesIO(b"\n".join(json.dumps(dict(at=t, **({"line": line} if line else {}))).encode()
                              for t, line in events))


class Recipes(TestCase):
    def test_copy_rebases_time_and_keeps_only_portable_options(self):
        take = recording(1200, 3400)
        old = take.encode()
        g = teach(take, [0, 1])
        self.assertEqual(g, gesture())
        self.assertEqual(take.encode(), old)
        self.assertEqual([r.ms for r in g.steps], [0, 2200])
        data = g.encode()
        for token in (b"21 42", b"62 39", b"g1 ", b"source", b"look_at"):
            self.assertNotIn(token, data)
        self.assertIn(b"bend=-87 drift=5 seed=7", data)
        self.assertIn(b"size=28 angle=auto gap=9", data)
        self.assertEqual(decode(data), g)
        self.assertEqual(teach(take, [1]).steps, (replace(g.steps[1], ms=0),))

    def test_only_supported_steps_and_distinct_source_rows(self):
        take = recording(0, 1800)
        for selected in ([], [1, 1], [1, 0], [-1], [False], [2]):
            with self.assertRaises(ValueError):
                teach(take, selected)
        for source in ("selection", "sheet"):
            with self.assertRaises(ValueError):
                teach(replace(take, source=source), [0])
        for line in ("k clear", "k layer k", "k path 10 10 80 80", "k ring 10 20 50 55",
                     "k dial gears", "k sketch", "k image 40 40", "k drop hub",
                     "k remove a", "k undo", "k cancel c", "k region 10 10 70 70"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                template(read_line(line))
        with self.assertRaises(ValueError):
            make([Step(0, "say | No target")])

    def test_invalid_timing_and_even_spacing(self):
        for delay in (0, 19000):
            take = recording(0, delay)
            with self.assertRaises(ValueError):
                teach(take, [0, 1])
            g = teach(take, [0, 1], evenly=True)
            self.assertEqual(g.steps[1].ms, 3500)
            self.assertEqual(make(rows(display(g.steps))), g)
        for invalid in ("1 look", "0 look\n0 look", "0 look\n-2 look", "0 clear", "",
                        "0 look\n1 look\n2 look\n3 look\n4 look\n5 look\n6 look"):
            with self.assertRaises(ValueError):
                make(rows(invalid))

    def test_renumbering_never_rewrites_the_label_or_narration(self):
        old = read_line("a cue on x@3 look_at y@1 -> label @pink | x@3 | Keep y@1 literal.")
        parsed = bind(template(old), "k", LinkRequest(source="new@9"))
        self.assertEqual(parsed.value.follow.source, "new@9")
        self.assertEqual(parsed.value.watch.source, "new@9")
        self.assertEqual(parsed.value.drawing.value, "x@3")
        self.assertEqual(parsed.speech, "Keep y@1 literal.")
        self.assertNotIn("x@3", template(old).partition("|")[0])
        with self.assertRaises(ValueError):
            template(read_line("k label 10 20 | One | Two"))

    def test_write_once_and_strict_schema(self):
        g = gesture()
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder, "demo.gesture.json")
            save(g, p)
            self.assertEqual(load(p), g)
            with self.assertRaises(FileExistsError):
                save(g, p)
            self.assertEqual(list(p.parent.iterdir()), [p])
        blob = g.encode()
        for bad in (blob.replace(b"87", b"81"), b"x" * (MAX_BYTES+1),
                    blob.replace(b'"ms":0', b'"ms":true'),
                    blob.replace(b'"ms":0', b'"ms":0,"path":"other"'),
                    blob.replace(b'"format":', b'"format":"x","format":'),
                    blob.replace(b'cue face', b'cue fly 10 50 face')):
            with self.assertRaises(ValueError):
                decode(bad)
        with self.assertRaises(ValueError):
            replace(g, steps=g.steps[:1]).encode()

    def test_tuned_motion_canonical_receipts_and_validation(self):
        a = read_line("q cue drift=04 seed=007 bend=-0 -> star 45 36")
        b = read_line("q cue bend=0 seed=7 drift=4 -> star 45 36")
        self.assertEqual(a.signature(), b.signature())
        self.assertNotEqual(a.signature(), read_line("q cue drift=4 seed=8 bend=0 -> star 45 36").signature())
        for options in ("bend=-181", "bend=181", "drift=-1", "drift=25", "seed=10000",
                        "seed=-1", "bend=1 bend=1", "drift=1.5", "flight=glide seed=1",
                        "flight=figure8 bend=3", "flight=triangle radius=241", "flight=triangle ms=899",
                        "flight=figure8 fly 10 20", "flight=spiral", "seed=1/0"):
            with self.subTest(options=options), self.assertRaises(ValueError):
                read_line(f"q cue {options} -> point 55 42")

    def test_rehearsal_sparse_time_and_exact_stop_boundary(self):
        g = gesture()
        line = f"go gesture {g.tag} on center@1"
        base = [(0, "center star 45 48"), (.1, line), (.2, line)]
        result = rehearse(sheet(*base, (10, "")), gesture=g)
        self.assertEqual(result["gesture"]["play"]["phase"], "finished")
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(len(result["marks"]), 3)
        self.assertNotIn("First.", json.dumps(result))
        result = rehearse(sheet(*base, (2.30, "z stop_scene go"), (10, "")), gesture=g)
        self.assertEqual(result["gesture"]["play"]["sent"], 1)
        self.assertEqual(result["gesture"]["play"]["phase"], "stopped")
        self.assertEqual(len(result["marks"]), 2)


class Playback(TestCase):
    def setUp(self):
        self.t = 1.
        self.ink = q = LiveInk(clock=lambda: self.t)
        self.addCleanup(q.close)
        q.show(1280, 720)
        self.t = 2.
        self.g = gesture()
        self.play = f"go gesture {self.g.tag} on x@1"
        q.scenes.stage_gesture(self.g)

    def send(self, *lines):
        for line in lines:
            self.assertEqual(self.ink.submit(line), "accepted", line)

    def reject(self, *lines):
        q = self.ink
        old = q.used.copy(), q.groups.copy(), q.scenes.current
        for line in lines:
            with self.subTest(line=line), self.assertRaises(ValueError):
                q.submit(line)
            self.assertEqual((q.used, q.groups, q.scenes.current), old)

    def after(self, t):
        self.t += t
        self.ink.scenes.advance(self.ink)
        self.ink.tick()

    def test_receipt_intake_ignores_drafts_conflicts_duplicate_and_unplayed_steps(self):
        q = self.ink
        self.send(FIRST)
        self.assertEqual(q.submit(FIRST), "duplicate")
        self.assertEqual(from_receipt(q, FIRST)[1], self.g.steps[0].line)
        self.assertEqual(q.direct_ids, {"old"})
        self.reject("old point 40 40", "bad point 102 42")
        for value in (SECOND, FIRST.replace("First.", "Changed."), "old point 40 40"):
            with self.assertRaises(ValueError):
                from_receipt(q, value)
        self.send("x star 62 49", self.play)
        child = q.scenes.current.entries[1][1]
        cancel = "z stop_scene go"
        self.send(cancel)
        self.assertIn(child.key, q.used)
        self.assertNotIn(child.key, q.direct_ids)
        self.assertEqual(q.submit(cancel), "duplicate")
        self.assertEqual(q.submit(self.play), "duplicate")
        self.assertIsNone(q.scenes.current)
        self.assertFalse(q.link.pending)
        self.assertNotIn(child.key, q.groups)

    def test_reserved_ids_and_explicit_repeat_keep_the_new_target(self):
        q = self.ink
        self.send("x star 22 33", "y star 70 50", self.play)
        run = q.scenes.current
        self.assertEqual(len(q.used), 5)
        self.assertEqual(q.board.motion.move.flight, (-87, 5, 7))
        self.assertEqual(q.links.parents[run.entries[0][1].key].source, "x")
        self.assertEqual(prepare_entry(self.play[3:], q.used, automatic=True).state(q.used), "duplicate")
        self.reject(self.play.replace("x@1", "y@1"), self.play.replace("go ", "other "))
        self.after(2.2)
        self.assertEqual(q.board.motion.move.kind, "figure8")
        self.assertEqual(run.sent, 2)
        self.after(5)
        self.assertEqual(q.scenes.last_gesture["phase"], "finished")
        self.send(self.play.replace("go ", "fresh ").replace("x@1", "y@1"))
        second = q.scenes.current
        self.assertNotEqual(run.entries[0][1].key, second.entries[0][1].key)
        self.assertEqual(q.links.parents[second.entries[0][1].key].source, "y")
        self.assertEqual(q.submit(self.play), "duplicate")
        self.assertIs(q.scenes.current, second)

    def test_reviewed_gesture_coexists_with_recording(self):
        q = self.ink
        saved = recording(0, 3500)
        q.scenes.stage(q, saved)
        self.send("x star 50 50", self.play)
        state = q.cue_status()
        self.assertNotIn("play", state["scene"])
        self.assertEqual(state["gesture"]["play"]["sent"], 1)
        with self.assertRaises(ValueError):
            q.scenes.stage_gesture(None)
        self.send("new stop_scene go")
        q.scenes.stage_gesture(None)
        self.assertIs(q.scenes.scene, saved)
        self.assertEqual(q.submit(self.play), "duplicate")
        self.reject(self.play.replace("go ", "newer "))
        with self.assertRaises(ValueError):
            remap(self.play, "g1", {"x": "g2"})

    def test_unsupported_partial_steps_hidden_marks_and_budget_do_not_spend_ids(self):
        q = self.ink
        self.send("x star 50 50", "h hide main")
        self.reject(self.play, self.play + " | speech", self.play.replace("x@1", "x"))
        self.send("s show main", "l lock main")
        self.reject(self.play)
        self.send("u unlock main")
        q.scenes.deadline = self.t+1.
        self.reject(self.play)
        q.scenes.deadline = None
        self.send(*(f"k{i} star 40 42" for i in range(6)))
        self.reject(self.play)
        self.assertEqual(len(q.board.suggestions), 7)
        self.send("o undo")
        self.reject(self.play)
        self.send("clear clear", "z star 50 50")
        for i in range(318 - len(q.used)):
            q.used[f"reserved{i}"] = b"held"
        self.reject(self.play.replace("x@1", "z@1"))

    def test_fresh_target_and_manual_interruption(self):
        q = self.ink
        self.send("x star 42 55")
        pick = Pick.select(q, LinkRequest(source="x@1"))
        self.send("r move x@1 52 55")
        with self.assertRaises(ValueError):
            pick.check(q)
        self.reject(self.play)
        self.send(self.play.replace("x@1", "x@2"))
        self.t += 1.1
        self.send("new label 30 40 | A manual edit")
        self.after(3.)
        self.assertEqual(q.scenes.last_gesture["sent"], 1)
        self.assertEqual(q.scenes.last_gesture["phase"], "interrupted")
        self.assertFalse(q.playback.pending)
        self.assertIn("new", q.groups)

    def test_live_reference_rechecks_on_expiry_and_late_ticks(self):
        q = self.ink
        self.send("x star 42 55")
        self.t += 23.8
        self.send(self.play)
        self.after(.4)
        self.assertEqual(q.scenes.last_gesture["phase"], "target_lost")
        self.assertTrue(q.board.listening)
        self.assertFalse(q.link.pending)
        self.send("y star 50 50", self.play.replace("go ", "f ").replace("x@1", "y@1"))
        self.after(4.)
        self.assertEqual(q.scenes.last_gesture["phase"], "late")

    def test_dial_clear_and_display_generation(self):
        q = self.ink
        self.send("x star 46 54", "d dial gears")
        self.reject(self.play)
        self.send("done dial d@1 dismiss", self.play)
        q.hide()
        q.show(1280, 720)
        self.after(.1)
        self.assertEqual(q.submit(self.play), "duplicate")
        self.assertFalse(q.groups or q.link.pending)
        self.reject(self.play.replace("go ", "next "))
        self.assertEqual(q.scenes.last_gesture["phase"], "hidden")

    def test_live_part_needs_current_projection_at_admission_and_on_later_steps(self):
        q = self.ink
        self.send("camera sketch", "z ball hub 5 7 0 8")
        play = self.play.replace("x@1", "z.hub")
        self.reject(play)
        q.links.observation = q.model, self.t, False, {"z.hub": (540, 510)}
        self.send(play)
        self.assertEqual(q.links.parents[q.scenes.current.entries[0][1].key].source, "z.hub")
        q.links.observation = None
        self.after(.1)
        self.assertEqual(q.scenes.last_gesture["phase"], "target_lost")
        self.assertFalse(q.link.pending)
        self.assertTrue(q.board.listening)
        self.assertTrue(q.model)
        self.send("drop drop hub", "new ball hub 1 0 0 6")
        q.links.observation = q.model, self.t, False, {"new.hub": (540, 510)}
        self.reject(play.replace("go ", "again "))

    def test_center_paths_and_hover_controls_remain_distinct(self):
        q = self.ink
        for n, name in enumerate(("orbit", "triangle", "figure8")):
            self.send(f"a{n} cue flight={name} radius=110 ms=3000 -> ring 50 50")
            self.assertEqual(q.board.motion.move.kind, name)
            self.after(.45)
            self.assertIsNotNone(q.board.character_frame((1280, 720)))

    def test_two_perpendicular_motors_and_independent_stop(self):
        q = self.ink
        self.send("s sketch", "m block main -15 25 0 96 2 7", "t block tail 62 0 10 4 34 2",
                  "a motor m.main y 90", "b motor t.tail z -210")

        def tip(name, pos):
            return Sample(q.model, self.t).frame(name).point(pos)

        self.after(.25)
        main = tip("main", (33, 25, 0))
        tail = tip("tail", (62, 17, 10))
        self.assertAlmostEqual(main[2], -48*math.sin(math.radians(22.5)))
        self.assertAlmostEqual(tail[0], 62+17*math.sin(math.radians(52.5)))
        self.send("h motor t.tail stop")
        self.after(.25)
        self.assertNotEqual(main, tip("main", (33, 25, 0)))
        self.assertEqual(tail, tip("tail", (62, 17, 10)))
        self.assertEqual(q.submit("b motor t.tail z -210"), "duplicate")
        self.send("j motor t.tail z -210")
        self.after(.25)
        self.assertNotEqual(tail, tip("tail", (62, 17, 10)))


class TeachingDrawer(TestCase):
    setUp = fixtures.Controls.setUp

    def open(self):
        fixtures.Controls.show(self)
        self.bar.scenes.open()
        return self.bar.scenes, self.bar.scenes.gestures

    def target(self, ref):
        self.root.update()
        view = self.bar.scenes.gestures
        view.targets()
        for i in range(view.menu.index("end")+1):
            if view.menu.entrycget(i, "label").startswith(ref+" "):
                view.menu.invoke(i)
                return
        self.fail(f"Missing target {ref}")

    def test_show_preserves_recorded_rows_but_changing_the_take_clears_them(self):
        s = self.bar.scenes
        s.review(recording(0, 2700))
        s.open()
        s.rows.selection_set(0, 1)
        fixtures.Controls.show(self)
        self.assertEqual(s.rows.curselection(), (0, 1))
        s.render()
        self.assertEqual(s.rows.curselection(), (0, 1))
        s.review(recording(0, 3400))
        self.assertEqual(s.rows.curselection(), ())
        s.rows.selection_set(1)
        s.teach_button.invoke()
        self.assertEqual(len(rows(s.gestures.raw())), 1)
        self.assertEqual(s.rows.curselection(), ())

    def test_end_take_select_steps_review_and_play_once(self):
        s, view = self.open()
        bar = self.bar
        s.record()
        self.assertEqual(bar.issue(FIRST), "accepted")
        self.assertEqual(bar.issue(FIRST), "duplicate")
        self.assertIsNone(bar.issue("rejected clear bad"))
        self.clock += 2.2
        self.assertEqual(bar.issue(SECOND), "accepted")
        s.end_take(s.take)
        before = s.player.scene
        self.assertEqual(len(before.steps), 2)
        self.assertTrue(s.dirty)
        s.rows.selection_set(0, 1)
        s.teach_button.invoke()
        self.root.update()
        self.assertTrue(view.frame.winfo_ismapped())
        self.assertFalse(view.matches())
        self.assertTrue(view.dirty)
        view.controls["review"].invoke()
        self.assertTrue(view.matches())
        self.assertEqual(s.player.gesture.tag, gesture().tag)
        self.assertEqual(bar.issue("x star 41 51"), "accepted")
        self.target("x@1")
        view.controls["play"].invoke()
        self.assertEqual(s.banner_stop["text"], "Stop gesture")
        self.assertEqual(len(bar.ink.used), 6)
        self.assertIsNone(view.chosen)
        view.controls["play"].invoke()
        s.banner_stop.invoke()
        self.assertEqual(s.player.last_gesture["phase"], "stopped")
        self.target("x@1")
        view.controls["play"].invoke()
        self.assertIn("gesture", bar.line.get())
        self.assertIn("fresh ID", bar.message.get())
        self.assertIsNone(s.player.current)
        self.assertEqual(len(bar.ink.used), 6)
        view.controls["back"].invoke()
        self.assertIs(s.player.scene, before)
        self.assertTrue(s.dirty)

    def test_verified_line_and_edit_invalidates_play_and_save_until_review(self):
        s, view = self.open()
        bar = self.bar
        bar.issue(FIRST)
        s.teach_button.invoke()
        for line in (SECOND, FIRST.replace("First.", "No.")):
            bar.line.set(line)
            view.controls["add"].invoke()
            self.assertEqual(view.raw(), "")
        bar.line.set(FIRST)
        view.controls["add"].invoke()
        view.controls["add"].invoke()
        self.assertEqual(len(rows(view.raw())), 1)
        self.assertEqual(len(bar.ink.used), 1)
        view.controls["review"].invoke()
        bar.issue("x star 31 39")
        self.target("x@1")
        old = s.player.gesture.tag
        view.text.insert("end", " Updated.")
        self.root.update()
        self.assertIsNone(view.chosen)
        self.assertFalse(view.matches())
        self.assertIsNone(bar.issue(f"try gesture {old} on x@1"))
        self.assertNotIn("try", bar.ink.used)
        self.assertEqual(str(view.controls["save"]["state"]), "disabled")
        view.controls["review"].invoke()
        self.assertNotEqual(old, s.player.gesture.tag)
        self.assertEqual(s.player.gesture.steps[0].line.split("|")[-1].strip(), "First. Updated.")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "test.json")
            with patch("aurora_buddy_gesture_panel.filedialog.asksaveasfilename", return_value=str(path)):
                view.controls["save"].invoke()
            self.assertFalse(view.dirty)
            view.controls["discard"].invoke()
            self.assertIsNone(s.player.gesture)
            with patch("aurora_buddy_gesture_panel.filedialog.askopenfilename", return_value=str(path)):
                view.controls["read"].invoke()
            self.assertEqual(s.player.gesture, load(path))
            self.assertIsNone(view.chosen)
            self.assertFalse(s.player.current)

    def test_pick_goes_stale_on_edit_clear_and_hide(self):
        s, view = self.open()
        bar = self.bar
        s.teach_button.invoke()
        view.controls["sample"].invoke()
        self.assertEqual(s.player.gesture, load(EXAMPLE))
        bar.issue("x star 52 50")
        self.target("x@1")
        bar.issue("u move x@1 56 62")
        view.controls["play"].invoke()
        self.assertIsNone(s.player.current)
        self.assertEqual(len(bar.ink.used), 2)
        self.target("x@2")
        bar.clear()
        self.assertIsNone(view.chosen)
        self.clock += .03
        bar.issue("y star 48 52")
        self.target("y@1")
        bar.hide()
        self.assertIsNone(view.chosen)
        self.assertIsNone(s.player.current)
        self.assertEqual(s.player.gesture, load(EXAMPLE))

    def test_compact_preserves_stop_and_draft(self):
        s, view = self.open()
        self.bar.issue("x star 40 60")
        s.teach_button.invoke()
        view.controls["sample"].invoke()
        self.target("x@1")
        view.controls["play"].invoke()
        self.bar.toggle_size()
        self.root.update()
        self.assertTrue(s.banner_stop.winfo_ismapped())
        s.banner_stop.invoke()
        self.assertIsNone(s.player.current)
        self.assertTrue(view.matches())
        self.assertTrue(self.bar.ink.board.listening)



    def test_practice_flow_from_main_bar_without_ids_or_target_menu(self):
        b = self.bar
        s = b.scenes
        v = s.gestures
        b.teach_button.invoke()
        self.root.update()
        self.assertTrue(v.frame.winfo_ismapped())
        v.controls["sample"].invoke()
        self.assertIn("Show", v.status["text"])
        fixtures.Controls.show(self)
        self.assertEqual(str(v.controls["ring"]["state"]), "normal")
        v.controls["ring"].invoke()
        self.assertIsNotNone(v.chosen)
        self.assertEqual(len(b.ink.used), 1)
        self.assertIn("24 s", v.selected["text"])
        v.controls["ring"].invoke()
        self.assertEqual(len(b.ink.used), 1)
        self.clock += 25
        b.ink.tick()
        s.sync()
        self.assertIsNone(v.chosen)
        self.assertEqual(str(v.controls["play"]["state"]), "disabled")
        v.controls["ring"].invoke()
        self.assertEqual(v.chosen.request.source, "2@1")
        v.controls["play"].invoke()
        run = s.player.current
        self.assertEqual(run.sent, 1)
        self.clock += 3
        b.ink.scenes.advance(b.ink)
        self.assertEqual(run.sent, 2)
        self.assertEqual(len(b.ink.used), 5)
        self.assertEqual(v.chosen, None)
        s.banner_stop.invoke()
        self.assertIsNone(s.player.current)
        self.assertFalse(b.ink.link.pending)

    def test_both_show_orders_and_toolbar_take_the_same_selected_rows(self):
        b = self.bar
        s = b.scenes
        s.review(recording(0, 3000), dirty=True)
        s.open()
        s.rows.selection_set(0, 1)
        fixtures.Controls.show(self)
        b.teach_button.invoke()
        self.assertEqual(len(rows(s.gestures.raw())), 2)
        s.gestures.controls["review"].invoke()
        self.assertEqual(s.player.gesture, teach(s.player.scene, [0, 1]))
        self.assertTrue(s.dirty)


class FlightOptions(TestCase):
    def test_old_fly_signature_and_canonical_swoop(self):
        old = read_line("q fly 48 22")
        self.assertEqual(old.signature(), read_line("q fly 48 22 ms=1830 drift=7 seed=29").signature())
        a = read_line("q fly 48 22 ms=920 bend=0 seed=7 drift=3")
        b = read_line("q fly 48 22 seed=007 drift=03 bend=+0 ms=920")
        self.assertEqual(a.signature(), b.signature())
        self.assertNotEqual(a.signature(), old.signature())
        for raw in ("fly 48 22 ms=300", "fly 48 22 bend=-181", "fly 48 22 drift=25",
                    "fly on x", "fly on x@1 seed=3 seed=4", "hover height=25", "hover rate=0",
                    "hover drift=13", "hover seed=11000", "hover ms=4001", "hover rate=1.2"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                read_line("q "+raw)

    def test_teach_fly_hover_look_and_rebind_to_live_position(self):
        take = create("recording", [Step(0,"a fly 48 22 ms=800 seed=8 bend=40"),
                                     Step(1000,"b hover rate=12 height=8 seed=9"),
                                     Step(4200,"c look 62 50")], 5000)
        g = teach(take, [0,1,2])
        self.assertNotIn(b"48 22", g.encode())
        self.assertNotIn(b"62 50", g.encode())
        now = [1.]
        q = LiveInk(clock=lambda: now[0])
        self.addCleanup(q.close)
        q.show(1280,720)
        now[0] = 2.
        q.scenes.stage_gesture(g)
        q.submit("spot1 star 27 70")
        q.submit("r gesture "+g.tag+" on spot1@1")
        self.assertEqual(q.board.motion.move.flight, (40, 7, 8))
        self.assertAlmostEqual(q.board.motion.move.duration, .8)
        now[0] += 1
        q.scenes.advance(q)
        self.assertEqual(q.board.motion.move.kind, "hover")
        self.assertEqual(q.board.motion.move.flight, (8, 12, 2, 9))
        now[0] += 3.2
        q.scenes.advance(q)
        self.assertEqual(q.links.tracks["watch"][1].source, "spot1")
        self.assertEqual(len(q.groups), 1)
        self.assertEqual(remap("q fly on old@1 bottom bend=-45", "new", {"old": "k"}),
                         "new fly on k@1 bottom bend=-45")

    def test_review_normalizes_edited_fields_without_accepting_old_aim(self):
        g = make(rows("0 cue seed=75 drift=5 ms=800 -> halo @mint\n1200 hover rate=9"), edit=True)
        self.assertEqual(decode(g.encode()), g)
        self.assertIn("drift=5 seed=75", g.steps[0].line)
        self.assertIn("height=7 rate=9", g.steps[1].line)
        for line in ("0 cue fly 50 30 -> point", "0 cue -> point 20 70", "0 fly on old@1",
                     "0 cue on stale.part -> halo", "0 cue -> path 1 2 3 4", "0 hover rate=9"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                make(rows(line), edit=True)

    def test_seeded_drift_changes_the_route_but_not_the_endpoints(self):
        from aurora_avatar_motion import swoop_position
        start, end = (118., 340.), (932., 503.)
        def route(t, seed):
            return swoop_position(start, end, t, -70, 12, seed)
        for t in (0., 1.):
            for seed in (1, 37, 91):
                self.assertLess(math.dist(route(t, seed), start if not t else end), 1e-6)
        self.assertEqual(route(.55, 37), route(.55, 37))
        self.assertGreater(math.dist(route(.55, 1), route(.55, 37)), .1)
