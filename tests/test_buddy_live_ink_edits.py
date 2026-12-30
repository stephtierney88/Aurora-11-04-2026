"""Exact group identity, edit admission and rendering without an interactive surface."""

import io
import json
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_render import ASSETS, InkPainter, bubble_box
from aurora_buddy_live_ink import LiveInk, POINT, TOOLS


class Revisions(TestCase):
    def setUp(self):
        self.now = 2.
        self.q = LiveInk(clock=lambda: self.now)
        self.addCleanup(self.q.close)
        self.q.show(1280, 720)
        self.board = self.q.board

    def send(self, *lines):
        for line in lines:
            self.now += .01
            self.assertEqual(self.q.submit(line), "accepted", line)

    def unchanged(self):
        return (self.board.suggestions, self.board.layers.status(), self.q.mark_status(),
                dict(self.board.labels), dict(self.board.gloves), dict(self.board.sizes),
                dict(self.q.used), self.q.link.delivered, self.q.link.dropped,
                self.q.link._serial, self.q.link.generation)

    def refuse(self, *lines):
        before = self.unchanged()
        for line in lines:
            with self.subTest(line=line):
                with self.assertRaises(ValueError):
                    self.q.submit(line)
                self.assertEqual(self.unchanged(), before)
                self.assertFalse(self.q.link.pending)

    def test_edit_preserves_sibling_order_lease_and_command_digests(self):
        first = "a label 24 37 | Bearing"
        change = "e edit a@1 size=22 x=55 y=45 @gold | Axle"
        self.send(first, "b layer notes", "h ring 19 20", "s say | This keeps playing.")
        old, sibling = self.board.suggestions
        digest = self.q.used["a"]
        bubble, pose = self.q.buddy.bubble, self.board.motion.move
        self.send(change)
        new, other = self.board.suggestions
        self.assertIs(sibling, other)
        self.assertEqual(self.q.used["a"], digest)
        self.assertEqual((new.key, new.cue_id, new.expires), (old.key, old.cue_id, old.expires))
        self.assertEqual((new.revision, new.points, new.color), (2, (550, 450), "Gold"))
        self.assertEqual(self.board.labels[new.cue_id], "Axle")
        self.assertIs(self.q.buddy.bubble, bubble)
        self.assertIs(self.board.motion.move, pose)
        self.assertEqual(self.board.layers.active, "notes")
        self.assertEqual(self.board.layers.owners["a"], "main")
        before = self.unchanged()
        for line in [first, change, "e edit a@1 @Gold y=45.0 x=55 size=022 | Axle"]:
            self.assertEqual(self.q.submit(line), "duplicate")
        self.assertEqual(self.unchanged(), before)
        self.refuse("a edit a@2 @mint", "e edit a@2 @mint", "other edit a@1 @mint")
        self.send("other edit a@2 @mint")
        self.assertEqual(self.q.mark_status()[0]["ref"], "a@3")

    def test_new_and_retrying_manual_commands_share_one_ledger_even_after_clear(self):
        self.send("s point 20 40")
        raw = "edit s@1 size=31 angle=auto gap=8 @mint"
        draft = prepare_entry(raw, self.q.used, automatic=True)
        self.assertTrue(draft.automatic)
        self.send(draft.line)
        self.assertEqual(self.q.mark_status()[0]["angle"], "auto")
        self.send("clear1 clear")
        again = prepare_entry("edit s@1 @Mint gap=8 angle=auto size=31", self.q.used, automatic=True)
        self.assertEqual(again.state(self.q.used), "duplicate")
        self.assertEqual(again.cmd.key, draft.cmd.key)
        self.assertEqual(self.q.submit(again.line), "duplicate")
        self.refuse("again " + raw, raw)
        self.assertFalse(self.q.groups or self.board.gloves)
        self.q.hide()
        self.q.show(1280, 720)
        self.send("s2 point 20 40")
        self.assertEqual(self.q.submit(again.line), "duplicate")
        self.assertEqual(self.q.mark_status()[0]["ref"], "s2@1")

    def test_never_choose_another_mark_when_the_reference_is_bad(self):
        self.send("a label 15 20 | Hi", "A label 15 20 | There")
        self.refuse("m move a 2 3", "m move a@0 2 3", "m move a@01 2 3", "m move a@2 2 3",
                    "m move a@2049 2 3", "m move z@1 2 3", "m move ink_a_0@1 2 3",
                    "m move a@1 2.55 3", "m move a@1 -1 2", "m move a@1 3 101",
                    "m move a@1 2 3 | talk", "m edit a@1 x=3", "m edit a@1 x=4 x=5 y=4",
                    "m edit a@1 @red @sky", "m edit a@1 angle=45", "m edit a@1 size=50",
                    "m edit a@1 size=12 size=14", "m edit a@1", "m edit a@1 width=2",
                    "m edit a@1 size=12 scale=100", "m edit a@1 color=Sky",
                    "m edit a@1 | " + "x" * 65, "m resize a@1 0", "m resize a@1 401",
                    "m resize a@1 10 12", "m restore a@1", "m remove a@1 | txt")
        self.send("m edit A@1 | Back")
        self.assertEqual(self.board.labels, {"ink_a_0": "Hi", "ink_A_0": "Back"})

    def test_paths_translate_and_resize_all_vertices_once_without_restarting(self):
        self.send("p path 60 30 40 20 20 50 @gold")
        starts = dict(self.board.strokes)
        self.send("m move p@1 50 55", "r resize p@2 20 60", "e edit p@3 @pink width=6")
        self.assertEqual([m.points for m in self.board.suggestions], [(600, 450, 500, 250),
                                                                     (500, 250, 400, 850)])
        self.assertEqual([m.revision for m in self.board.suggestions], [4, 4])
        self.assertEqual(len(self.board.marks()), 1)
        self.assertEqual(self.q.mark_status()[0]["segments"], 2)
        for key, stroke in starts.items():
            self.assertEqual(self.board.strokes[key], replace(stroke, color="Pink"))
        self.now += 2.
        self.assertEqual([(m.width, m.color) for m in self.board.marks()], [(6, "Pink")] * 2)
        self.refuse("x move p@4 2 10", "x resize p@4 400", "x resize p@4 0 30",
                    "x edit p@4 size=55", "x edit p@4 x=42 y=32 | Caption")
        self.send("x resize p@4 50")
        self.assertEqual(self.q.mark_status()[0]["center"], [50., 55.])
        self.send("remove1 remove p")
        self.assertFalse(self.board.strokes or self.q.kinds)

    def test_preflight_collapse_never_reserves_the_first_segment(self):
        self.send("path1 path 20 25 55 25 55.1 25")
        self.refuse("tiny resize path1@1 10", "tiny resize path1@1 10 15")
        self.send("tiny resize path1@1 40 0")
        self.assertEqual([m.revision for m in self.board.suggestions], [2, 2])

    def test_move_and_dimensions_use_the_existing_region(self):
        self.send("r region 20 10 80 90", "a highlight 10 20 20 40", "m move a@1 50 50",
                  "s resize a@2 60 40", "c edit a@3 @pink width=5")
        shape = self.board.suggestions[0]
        self.assertEqual(shape.points, (320, 340, 680, 660))
        self.assertEqual((shape.fill, shape.color, shape.opacity), ("Pink", "Pink", 12))
        self.refuse("b move a@4 29 45", "b edit a@4 x=40 y=40 scale=200")
        self.send("b edit a@4 x=30 y=80 scale=50")
        self.assertEqual(self.board.suggestions[0].points, (290, 660, 470, 820))
        self.send("end screen")
        self.refuse("new move a@5 30 20")
        self.assertFalse(self.q.mark_status())

    def test_selective_remove_restore_and_normal_undo_do_not_mutate_siblings(self):
        self.send("p path 10 10 45 30 50 35", "s label 30 40 | Keep", "a remove p@1")
        self.assertEqual([m.cue_id for m in self.board.marks()], ["ink_s_0"])
        self.refuse("m move p@2 50 60", "b remove p@2", "c restore p@1")
        self.send("b restore p@2", "u undo")
        self.assertEqual(self.board.layers.suppressed, ["s"])
        self.send("r redo")
        self.refuse("m edit s@1 | Stale")
        self.send("m edit s@3 | Changed", "d remove p@3", "old remove s")
        self.assertEqual(self.q.mark_status()[0]["state"], "removed")
        self.send("re redo")
        self.assertEqual(self.q.mark_status()[0]["ref"], "p@5")
        self.assertFalse(self.board.labels)

    def test_locked_hidden_and_replaced_groups(self):
        self.send("l layer guide", "p point 25 45", "u edit p@1 angle=auto size=34",
                  "b layer main", "s pulse 50 20", "lock1 lock guide")
        self.refuse("mm edit p@2 @red", "mm remove p@2", "mm move p@2 40 50", "mm remove p")
        self.send("unlock1 unlock guide", "h hide guide")
        self.refuse("mm resize p@2 110", "mm remove p@2")
        self.send("sh show guide", "mm remove p@2", "other line 0 0 100 100")
        self.assertIn("p", self.q.groups)
        self.send("lh lock guide")
        self.refuse("rr restore p@3")
        self.send("uh unlock guide", "original layer guide", "new pulse 60 60")
        self.assertNotIn("p", self.q.groups)
        self.assertFalse(self.board.gloves)
        self.assertEqual(set(self.q.groups), {"s", "other", "new"})
        self.refuse("r restore p@3")

    def test_original_expiry_wins_over_removal_restore_and_duplicates(self):
        self.send("a label 44 33 | OLD")
        until = self.board.suggestions[0].expires
        self.now = until - .2
        self.send("e edit a@1 size=25 | NEW", "r remove a@2", "b restore a@3")
        self.assertEqual(self.board.suggestions[0].expires, until)
        self.now = until
        self.q.tick()
        self.assertFalse(self.board.labels or self.board.sizes or self.q.mark_status())
        self.refuse("end move a@4 22 55", "end restore a@4")
        self.assertEqual(self.q.submit("e edit a@1 size=25 | NEW"), "duplicate")
        self.assertFalse(self.q.groups)

    def test_group_retires_at_first_missing_segment(self):
        self.send("s label 0 0 | Private", "p path 20 10 55 20 70 25")
        a, b, c = self.board.suggestions
        self.board.suggestions = a, replace(b, expires=self.now), c
        self.q.tick()
        self.assertEqual(self.board.suggestions, (a,))
        self.assertFalse(self.board.strokes)
        self.refuse("retry move p@1 20 30")

    def test_interrupted_group_delivery_disarms_and_never_replays_a_partial_edit(self):
        self.send("a path 20 20 40 40 60 20")
        original = self.board._revise
        def interrupted(name, version, raw):
            if name.endswith("_1"):
                return False
            return original(name, version, raw)
        with patch.object(self.board, "_revise", side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                self.q.submit("m move a@1 50 50")
        self.assertFalse(self.board.listening or self.board.suggestions or self.q.link.pending)
        self.assertFalse(self.q.groups or self.q.kinds or self.board.strokes)
        self.q.show(1280, 720)
        self.assertEqual(self.q.submit("m move a@1 50 50"), "duplicate")
        self.refuse("m move a@1 10 10", "r move a@1 50 50")

    def test_edited_drawing_retains_id_and_budget_at_capacity(self):
        self.send("a path 10 10 15 20 20 25 25 30 30 35 35 40 40 45 45 50", "b pulse 20 25")
        self.send("s edit a@1 scale=110 width=8 @sky")
        self.refuse("extra ring 10 10")
        self.assertEqual(len(self.board.suggestions), 8)
        self.send("d remove a@2", "c path 30 30 40 20 60 45")
        self.assertEqual(set(self.q.groups), {"b", "c"})
        self.assertEqual(len(self.board.suggestions), 3)
        self.assertFalse(set(self.board.strokes) - set(self.q.groups["c"]))
        for i in range(320 - len(self.q.used)):
            self.send(f"f{i} layer main")
        self.refuse("x edit b@1 @sky")
        self.assertEqual(self.q.submit("s edit a@1 scale=110 width=8 @Sky"), "duplicate")

    def test_all_tools_move_and_resize_without_renewing_the_hold(self):
        self.q.image_ready = True
        painter = InkPainter((800, 450), ASSETS / "orrery.png")
        for i, kind in enumerate(sorted(TOOLS - {"look", "fly", "orbit"})):
            with self.subTest(tool=kind):
                points = "45 65" if kind in POINT else "20 25 45 39"
                self.send(f"i{i} {kind} {points}" + (" | Hello" if kind == "label" else ""))
                old = self.board.suggestions[0]
                self.send(f"m{i} move i{i}@1 53 61", f"s{i} resize i{i}@2 125")
                self.now += .3
                mark = self.board.suggestions[0]
                self.assertEqual((mark.key, mark.expires), (old.key, old.expires))
                row, = self.q.mark_status()
                self.assertEqual((row["tool"], row["revision"], row["center"]), (kind, 3, [53., 61.]))
                self.assertEqual(painter.paint(self.q).mode, "RGBA")
                self.send(f"r{i} remove i{i}@3", f"b{i} restore i{i}@4", f"end{i} remove i{i}")
                self.assertFalse(self.q.mark_status() or self.board.sizes)

    def test_text_is_local_and_label_cache_changes_on_size_alone(self):
        self.send("l label 52 35 @gold | PRIVATE_LABEL")
        painter = InkPainter((1280, 720))
        painter.paint(self.q)
        tile = painter._labels["ink_l_0"][2]
        self.send("e resize l@1 150")
        painter.paint(self.q)
        self.assertGreater(painter._labels["ink_l_0"][2].height, tile.height)
        self.send("m edit l@2 @pink | CORRECTED_LABEL")
        painter.paint(self.q)
        self.assertEqual(painter._labels["ink_l_0"][0], "CORRECTED_LABEL")
        self.assertIsNone(self.q.buddy.bubble)
        for item in [self.q.mark_status(), self.q.link.snapshot(), self.q.link.status(), self.q.used]:
            self.assertNotIn("PRIVATE_LABEL", repr(item))
            self.assertNotIn("CORRECTED_LABEL", repr(item))
        self.send("d remove l@3")
        painter.paint(self.q)
        self.assertFalse(painter._labels)

    def test_moving_artwork_arrow_and_glove_styles_and_bound_gaze(self):
        self.send("a arrow 17 22", "b point 44 55 size=39 gap=15 angle=auto", "c orrery 25 35 50 65")
        gaze = self.board.motion.watch
        self.send("p edit b@1 size=36 @gold", "z edit a@1 size=147 width=8",
                  "spin edit c@1 x=50 y=50 size=120")
        self.assertIs(self.board.motion.watch, gaze)
        hand = self.board.gloves["ink_b_0"]
        self.assertEqual((hand.size, hand.gap, hand.angle), (36, 15, None))
        self.assertEqual(next(m for m in self.board.marks() if m.aim).aim.length, 147)
        self.refuse("bad edit c@2 @gold", "bad edit a@2 size=23", "bad edit b@2 width=11")
        self.send("del remove c@2")
        self.assertIsNone(self.board.motion.watch)
        self.send("restore restore c@3")
        self.assertIsNone(self.board.motion.watch)

    def test_distinct_image_sizes_use_bounded_cache(self):
        self.q.image_ready = True
        self.send("p image 50 45", "s image 10 22", "a edit s@1 size=72")
        painter = InkPainter((1280, 720), ASSETS / "orrery.png")
        painter.paint(self.q)
        self.assertEqual({img.width for img in painter.frames.values()}, {72, 280})
        for i in range(52):
            self.send(f"r{i} edit p@{i + 1} size={i + 36}")
            painter.paint(self.q)
        self.assertLessEqual(len(painter.frames), 48)
        self.assertLessEqual(painter._sprite_pixels, 12_000_000)

    def test_headless_receipts_preserve_original_ids_without_local_text(self):
        lines = ["title label 44 52 | PRIVATE", "x edit title@1 @sky | EDITED",
                 "x edit title@1 @sky | EDITED", "m move title@2 60 50"]
        data = b"\n".join(json.dumps(dict(at=i / 2, line=line)).encode() for i, line in enumerate(lines))
        report = rehearse(io.BytesIO(data))
        self.assertEqual((report["accepted"], report["duplicates"]), (3, 1))
        row, = report["marks"]
        self.assertEqual((row["ref"], row["center"]), ("title@3", [60., 50.]))
        self.assertNotIn("PRIVATE", repr(report))
        self.assertNotIn("EDITED", repr(report))
        self.assertFalse(report["projected"] or report["recording"])

    def test_moving_a_finished_trace_does_not_restart_it(self):
        from aurora_avatar_effects import location
        self.send("a comet 20 15 40 45")
        self.now += 5
        source, = self.board.suggestions
        self.assertEqual(location(source, self.now, False), (400, 450))
        self.send("m move a@1 50 50")
        result, = self.board.suggestions
        self.assertEqual(result.effect.start, source.effect.start)
        self.assertEqual(location(result, self.now, False), (600, 650))

    def test_bubble_can_use_a_free_corner_when_a_label_fills_the_center(self):
        obstacles = [(294, 82, 1114, 594), (438, 600, 533, 632), (508, 44, 619, 76)]
        a, b, c, d = bubble_box((1280, 720), (204, 374), (354, 96), obstacles)
        self.assertTrue(0 <= a < c <= 1280 and 0 <= b < d <= 720)
        for x, y, u, v in obstacles:
            self.assertTrue(c <= x or a >= u or d <= y or b >= v)
