"""Cinder's data-only scene interchange, exact selection and one-play reservation boundary."""

from contextlib import closing, redirect_stdout, redirect_stderr
from dataclasses import replace
import io
import json
from pathlib import Path
from queue import Queue
import tempfile
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image

from aurora_buddy_ink_bar import rehearse
from aurora_buddy_ink_edits import drawings
from aurora_buddy_ink_entry import prepare_entry
from aurora_buddy_ink_render import ASSETS
from aurora_buddy_live_ink import LiveInk, POINT, TOOLS
from aurora_buddy_scene_file import (
    MAX_BYTES, Step, bind_assets, create, decode, from_sheet, load, normalize, remap, save,
)
from aurora_buddy_scene_player import inspect_or_save
from aurora_buddy_scene_snapshot import snapshot, validate_pose
from aurora_little_buddy import main
from tests import test_buddy_live_ink as fixtures


def lines(*pairs):
    return io.BytesIO(b"".join(
        (json.dumps(dict(at=at, line=text) if text is not None else dict(at=at)) + "\n").encode("utf8")
        for at, text in pairs
    ))


def lesson():
    return from_sheet(lines(
        (0, "p label 50 55 | Keep p@1"), (.15, "l cue on p@1 ms=1200 -> arrow | Read this once."),
        (.15, "l cue on p@1 ms=1200 -> arrow | Read this once."),
        (.4, "m slide p@1 60 55 2"), (2.5, "h cancel l"), (3., None),
    ))


class Files(TestCase):
    def test_private_metadata_and_duplicate_free_immutable_export(self):
        doc = lesson()
        self.assertEqual((doc.duration, len(doc.steps)), (3000, 4))
        self.assertEqual(doc.steps[0].line, "g1 label 50 55 | Keep p@1")
        self.assertIn("on g1@1", doc.steps[1].line)
        self.assertEqual(doc.steps[-1].line, "g4 cancel g2")
        self.assertEqual(decode(doc.encode()), doc)
        self.assertEqual(decode(doc.encode()).encode(), doc.encode())
        self.assertNotIn("Keep", json.dumps(doc.describe()))
        self.assertNotIn("Read this", json.dumps(doc.describe()))
        self.assertNotIn("epoch", json.loads(doc.encode()))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "new scene.json"
            save(doc, path)
            self.assertEqual(load(path), doc)
            with self.assertRaises(FileExistsError):
                save(doc, path)
            self.assertEqual(path.read_bytes(), doc.encode())
            with self.assertRaises(ValueError):
                save(doc, path.with_suffix(".cmd"))
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_strict_data_bounds_tampering_and_duplicate_fields(self):
        encoded = lesson().encode()
        data = json.loads(encoded)
        for raw in (
            b"", b"[]", b"0" * (MAX_BYTES + 1), b'{"format":"other",' + encoded[1:],
            b'{"data":' + b'[' * 1300 + b']'*1300 + b'}',
            encoded.replace(b"Read this", b"Alter it"), encoded.replace(b"cue", b"exec"),
            encoded.replace(b'"ms":0', b'"ms":true'), encoded.replace(b'"ms":0', b'"ms":0.0'),
            encoded.replace(b'"ms":0', b'"ms":NaN'), encoded.replace(b'cinder-scene-v1', b'new-version'),
            json.dumps(dict(data, settings={"shown": True})).encode(),
            json.dumps(dict(data, assets={"mesh": "file:///example"})).encode(),
            json.dumps(dict(data, duration_ms=20)).encode(),
            json.dumps(dict(data, pose={"joint": "hub"})).encode(),
            json.dumps(dict(data, steps=data["steps"] * 100)).encode(),
            json.dumps(dict(data, source="selection")).encode(),
        ):
            with self.subTest(raw=raw[:28]), self.assertRaises(ValueError):
                decode(raw)

    def test_import_rejects_cross_scene_refs_scripts_conflicts_and_invalid_time(self):
        for pair in (
            ((0, "a say | Good"), (.1, "a say | Changed")),
            ((0, "a cancel missing"),), ((0, "a remove other"),), ((0, "z edit later@1 @sky"),),
            ((0, "z recall 0123456789abcdef"),), ((0, "z stop_scene parent"),),
            ((0, "a cue on q@1 -> pulse"),), ((0, "a motor stale.hub z 60"),),
            ((0, "a import unknown"),), ((0, "a pulse 10 10\nx clear"),),
            ((.3, "a star 77 60"), (.27, None)), ((True, "a star 20 45"),),
            ((.0001, "a say | Example"),), ((float("nan"), "k clear"),),
            ((1801, "x clear"),), ((0, None),),
        ):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                from_sheet(lines(*pair))
        for raw in (b'{"at":0,"line":"a clear","path":"x"}\n', b' ' * 4097, b"\n" * 512):
            with self.assertRaises(ValueError):
                from_sheet(io.BytesIO(raw))
        with self.assertRaises(ValueError):
            normalize([Step(i, f"c{i} say | Hi") for i in range(257)])

    def test_remap_touches_only_reference_slots(self):
        ref = {"p": "fresh", "t": "new", "x": "y"}
        for body, result in (
            ("cue on p@1 look_at t.blade -> label | p | p@1 and t.blade",
             "cue on fresh@1 look_at new.blade -> label | p | p@1 and t.blade"),
            ("attach p@12 t.arm keep", "attach fresh@12 new.arm keep"),
            ("parent p.arm t.p", "parent fresh.arm new.p"),
            ("orbit p@3 radius=126", "orbit fresh@3 radius=126"),
            ("layer p", "layer p"), ("label 20 40 | p@3 | t", "label 20 40 | p@3 | t"),
            ("edit x@2 @mint | p", "edit y@2 @mint | p"),
            ("remove p", "remove fresh"), ("cancel p", "cancel fresh"),
            ("look 20 40", "look 20 40"), ("turn p y 20 local", "turn p y 20 local"),
        ):
            self.assertEqual(remap("old " + body, "key", ref), "key " + result)

    def test_asset_identity_is_decoded_content_only_and_checked_at_review(self):
        with Image.new("RGBA", (3, 2), "#cafefe") as image:
            doc = create("sheet", [Step(0, "a image 40 50")], 0, image=image)
            bind_assets(doc, image=image.copy())
            image.putpixel((0, 0), (1, 2, 3, 4))
            for candidate in (image, None):
                with self.assertRaises(ValueError):
                    bind_assets(doc, image=candidate)
            self.assertEqual(set(dict(doc.assets)), {"png"})
        mesh = dict(format="cinder-mesh-v1", meshes=[dict(layer="hub", vertices=[0, 0, 0])])
        scene = create("sheet", [Step(0, "s model")], 0, mesh=mesh)
        bind_assets(scene, mesh=dict(reversed(list(mesh.items()))))
        self.assertNotIn(b"vertices", scene.encode())
        mesh["meshes"][0]["vertices"][1] = 2
        with self.assertRaises(ValueError):
            bind_assets(scene, mesh=mesh)

    def test_only_rigid_pose_data(self):
        identity = [1, 0, 0, 22, 0, 1, 0, 2, 0, 0, 1, -1, 45]
        validate_pose(dict(joints={"hub": identity}, turn=3., travel=12.1))
        for key, value in ((0, -1), (0, .8), (0, False), (0, 0.), (3, 1e20), (9, .5), (2, float('nan')), (12, 361)):
            row = identity.copy()
            row[key] = value
            with self.subTest(index=key), self.assertRaises(ValueError):
                validate_pose(dict(joints={"hub": row}, turn=0, travel=0))


class Live(TestCase):
    def setUp(self):
        self.t = 1.
        self.q = LiveInk(clock=lambda: self.t)
        self.addCleanup(self.q.close)
        self.p = self.q.scenes
        self.q.show(1280, 720)
        self.t += .01

    def send(self, *commands):
        for line in commands:
            self.t += .01
            self.assertEqual(self.q.submit(line), "accepted", line)

    def reset(self):
        self.q.hide()
        self.q.show(1280, 720)
        self.t += .2

    def advance(self, seconds):
        self.t += seconds
        self.p.advance(self.q)
        self.q.tick()

    def play(self, scene, name="play", **assets):
        self.p.stage(self.q, scene, **assets)
        self.send(f"{name} recall {scene.tag}")

    def test_stage_is_inert_and_failure_preserves_display_and_previous_scene(self):
        self.send("prior cue -> halo 50 60 | Existing.")
        self.p.stage(self.q, lesson())
        before = self.q.playback.current
        old = self.p.scene
        used = dict(self.q.used)
        for lineset in (
            ["a point 40 50", "b move a@2 45 30"],
            ["l layer notes", "k lock notes", "z halo 33 55"],
            ["d sketch", "b ball arm 0 0 0 4", "c parent arm arm"],
            ["q sketch", "b ball arm 0 0 0 4", "x cue on b.lost -> pulse"],
            [f"d{i} point 22 30" for i in range(9)],
        ):
            scene = create("sheet", [Step(0, s) for s in lineset], 0)
            with self.assertRaises(ValueError):
                self.p.stage(self.q, scene)
        self.assertIs(self.p.scene, old)
        for tag in (old.tag, "0"*16):
            with self.assertRaises(ValueError):
                self.q.submit("go recall " + tag)
        self.assertEqual(self.q.used, used)
        self.assertIs(self.q.playback.current, before)
        self.assertTrue(self.q.board.listening)
        self.q.hide()
        self.p.stage(self.q, old)
        with self.assertRaises(ValueError):
            self.q.submit("go recall " + old.tag)
        self.assertFalse(self.q.board.listening or self.q.link.pending)

    def test_reservation_and_exact_retry_cannot_replay_or_inject_a_future_step(self):
        scene = lesson()
        self.play(scene)
        run = self.p.current
        prefix = self.p.status()["scene"]["play"]["prefix"]
        self.assertEqual((len(self.q.used), run.sent), (5, 1))
        self.assertEqual(self.q.submit(f"play recall {scene.tag}"), "duplicate")
        with self.assertRaises(ValueError):
            self.q.submit("play recall " + "0"*16)
        retry = prepare_entry(f"recall {scene.tag}", self.q.used, automatic=True)
        self.assertEqual((retry.cmd.key, retry.state(self.q.used)), ("play", "duplicate"))
        self.assertEqual(self.q.submit(f"{prefix}2 cue on {prefix}1@1 ms=1200 -> arrow | Read this once."), "duplicate")
        self.assertEqual(self.q.submit(f"{prefix}3 slide {prefix}1@1 60 55 2"), "duplicate")
        with self.assertRaises(ValueError):
            self.q.submit(f"{prefix}4 clear")
        self.assertIs(run, self.p.current)
        self.assertEqual(run.sent, 1)
        self.advance(.2)
        self.assertEqual(self.q.links.parents[prefix+"2"].source, prefix+"1")
        self.send("s stop_scene play")
        self.assertEqual(self.q.submit("s stop_scene play"), "duplicate")
        self.assertFalse(self.q.link.pending or self.p.current)
        self.advance(3)
        self.assertFalse(self.q.buddy.accepted)
        self.assertEqual(self.q.mark_status()[0]["revision"], 1)
        self.reset()
        self.assertEqual(self.q.submit(retry.line), "duplicate")
        self.assertFalse(self.q.groups)
        self.send(f"b recall {scene.tag}")
        self.assertNotEqual(self.p.current.entries[0][1].key, prefix+"1")
        self.assertEqual(self.q.submit("s stop_scene play"), "duplicate")
        with self.assertRaises(ValueError):
            self.q.submit("new stop_scene play")
        self.assertEqual(self.p.current.key, "b")
        self.advance(.2)
        self.advance(.3)
        self.advance(.9)
        self.assertEqual(self.q.buddy.accepted, 1)
        self.advance(1.1)
        self.advance(.5)
        self.assertEqual(self.p.last["phase"], "finished")
        self.assertFalse(self.q.link.pending or self.q.buddy.bubble)
        self.assertNotIn("Read this", json.dumps(self.p.status()))

    def test_time_lag_generation_id_capacity_and_display_guard(self):
        scene = lesson()
        self.p.stage(self.q, scene)
        self.p.deadline = self.t + 1
        with self.assertRaises(ValueError):
            self.q.submit(f"short recall {scene.tag}")
        self.assertFalse(self.q.used)
        self.p.deadline = None
        self.send(f"lag recall {scene.tag}")
        self.advance(1.3)
        self.assertEqual(self.p.last["phase"], "late")
        self.assertEqual(len(self.q.groups), 1)
        self.reset()
        self.send(f"use recall {scene.tag}")
        self.q.caption_allowed = lambda: False
        self.advance(.2)
        self.assertFalse(self.p.current or self.q.link.pending)
        self.reset()
        self.q.caption_allowed = None
        self.send(f"test recall {scene.tag}")
        self.q.link.viewport = (1080, 760)
        self.advance(.2)
        self.assertEqual(self.p.last["phase"], "interrupted")
        self.reset()
        self.q.used.update({f"n{i}": b"occupied" for i in range(316 - len(self.q.used))})
        with self.assertRaises(ValueError):
            self.q.submit("bad recall " + scene.tag)
        self.assertFalse(self.q.groups)
        self.q.used.pop("n0")
        self.send("end recall " + scene.tag)
        self.assertEqual(len(self.q.used), 320)
        self.p.stop(self.q, "end")
        self.assertFalse(self.p.current)
        self.assertEqual(self.q.submit("end recall " + scene.tag), "duplicate")

    def test_new_manual_decision_wins_and_unaccepted_one_does_not(self):
        scene = lesson()
        self.play(scene)
        self.advance(.2)
        with self.assertRaises(ValueError):
            self.q.submit("bad move absent@1 80 50")
        self.assertTrue(self.p.current)
        self.send("yes fly 27 40 | This wins.")
        self.advance(3)
        self.assertEqual(self.q.buddy.key, "cap_yes")
        self.assertFalse(self.p.current or self.q.link.pending)
        self.assertEqual(self.q.board.motion.move.target.point, (270, 400))
        self.assertEqual(self.q.buddy.accepted, 1)

    def test_changed_image_or_wrong_asset_cannot_enter_the_ledger(self):
        with Image.new("RGBA", (12, 12), "#abcdff") as pic:
            scene = create("sheet", [Step(0,"a image 30 40")], 0, image=pic)
            self.p.stage(self.q, scene, image=pic)
            pic.putpixel((5, 6), (1, 2, 3, 4))
            with self.assertRaises(ValueError):
                self.p.rebind(image=pic)
            with self.assertRaises(ValueError):
                self.q.submit("invalid recall "+scene.tag)
            self.assertFalse(self.q.used or self.q.groups)

    def test_delivery_failure_clears_the_layer_and_skipped_steps_stay_consumed(self):
        scene = lesson()
        self.play(scene)
        with patch.object(self.q.link, "advance", return_value=[]):
            with self.assertRaises(RuntimeError):
                self.advance(.2)
        self.assertFalse(self.q.board.listening or self.p.current or self.q.link.pending or self.q.groups)
        self.assertEqual(len(self.q.used), 5)
        self.reset()
        self.assertEqual(self.q.submit("play recall "+scene.tag), "duplicate")
        self.assertFalse(self.q.groups)

    def test_all_drawing_tools_round_trip_geometry_style_and_region_without_narration(self):
        def details():
            d = next(drawings(self.q))
            info = d.describe(self.q.board, self.q.region)
            prop = {k: v for k, v in info.items() if k not in {"ref", "id", "revision"}}
            return [m.points for m in d.marks], self.q.board.labels.get(d.marks[0].cue_id), prop

        with Image.new("RGBA", (5, 5), "#abcde5") as pic:
            for kind in sorted(TOOLS-{"fly", "look", "orbit"}):
                with self.subTest(tool=kind):
                    self.q.image_ready = True
                    coords = "30 48" if kind in POINT else "25 33 48 66"
                    if kind == "path":
                        coords = "8 18 42 44 52 55 77 17"
                    self.send(f"r{kind} region 11 12 77 68", f"{kind} {kind} {coords}" + (
                        " | Preserve this label" if kind == "label" else " | Exclude this speech."))
                    props = details()[2]
                    options = {"width": 8, "size": 34, "gap": 27, "angle": "auto"}
                    edit = [f"{key}={value}" for key, value in options.items() if key in props]
                    if "color" in props:
                        edit.append("@violet")
                    self.send(f"e{kind} edit {kind}@1 " + " ".join(edit))
                    before = details()
                    doc = snapshot(self.q, [kind+"@2"], image=pic)
                    self.assertNotIn(b"Exclude", doc.encode())
                    self.reset()
                    self.play(decode(doc.encode()), "play"+kind, image=pic)
                    self.assertEqual(self.q.region, (110, 120, 770, 680))
                    self.assertEqual(details(), before)
                    self.assertFalse(self.q.buddy.bubble or self.q.board.motion.move or self.q.board.motion.watch)
                    self.reset()

    def test_selection_excludes_unselected_text_and_pins_leaders_layers_and_order(self):
        self.send("p label 55 34 | Select", "s label 40 50 | Private", "x layer lower",
                  "f point 25 55 angle=auto", "a attach f@1 p@1 left 2 -4", "down back lower",
                  "k lock main")
        for refs in (["f@2"], ["f@1", "p@1"], ["p@1", "p@1"], []):
            with self.assertRaises(ValueError):
                snapshot(self.q, refs)
        doc = snapshot(self.q, ["p@1", "f@2"])
        self.assertNotIn(b"Private", doc.encode())
        self.assertIn(b"Select", doc.encode())
        self.reset()
        self.play(doc)
        self.assertEqual(self.q.board.layers.order, ["lower", "main"])
        self.assertEqual(self.q.board.layers.locked, {"main"})
        leader = next(d.name for d in drawings(self.q) if d.kind == "label")
        follower = next(d.name for d in drawings(self.q) if d.kind == "point")
        link = self.q.links.parents[follower]
        self.assertEqual((link.source, link.anchor, link.offset), (leader, "left", (20, -40)))
        self.assertNotIn(leader, {"p", "s", "f"})
        with self.assertRaises(ValueError):
            self.q.submit(f"bad move {leader}@1 50 50")

    def test_selected_rig_keeps_exact_local_pose_and_rates_without_deleted_history(self):
        self.send("a sketch 60 45 63", "z ball removed 1 2 3 4", "hidden drop removed",
                  "p ball sun 0 0 0 15", "b rod arm 0 0 0 70 0 0 2",
                  "v view -35 24", "c shift sun -7 9 0", "u repeat arm 6 z",
                  "j parent arm sun", "h pivot sun 1 4 7", "m motor sun z 25",
                  "n turn arm y 47 parent", "o motor arm y -23 local",
                  "f focus sun", "g label 33 30 | Lamp", "l attach g@1 p.sun 0 -4")
        self.t += 5.1
        before = self.q.model.model(self.t)
        later = self.q.model.model(self.t + .35)
        doc = snapshot(self.q, ["g@2"], model=True)
        self.assertNotIn(b"removed", doc.encode())
        self.assertNotIn(b"p.sun", doc.encode())
        self.reset()
        self.play(decode(doc.encode()))
        self.assertEqual(self.q.model.model(self.t), before)
        self.assertEqual(next(iter(self.q.links.parents.values())).source, self.q.links.parts["sun"])
        self.assertNotEqual(self.q.links.parts["sun"], "p.sun")
        after = self.q.model.model(self.t + .35)
        for name in ("sun", "arm"):
            for a, b in zip(after["transforms"][name], later["transforms"][name]):
                self.assertAlmostEqual(a, b, places=8)

    def test_selected_paused_turbine_is_quiet_and_unlinked_on_loss(self):
        self.send("x turbine", "v view -55 31", "z stage 80", "f flow 18", "h part housing off",
                  "b pivot runner origin", "a motor runner x 180")
        self.advance(2.2)
        self.send("s pause")
        original = self.q.model.model(self.t)
        doc = snapshot(self.q, [], model=True)
        self.reset()
        self.play(doc)
        self.assertTrue(self.q.model.paused)
        self.assertEqual(self.q.model.model(self.t+3), original)
        self.assertIn("foils", dict(doc.assets))
        self.assertNotEqual(self.q.links.parts["blade"], "x.blade")

    def test_recorded_cancel_wins_on_arrival_and_new_id_intentional_replay(self):
        scene = from_sheet(lines((0, "a cue ms=1200 -> point 30 40 | No"), (1.2, "x cancel a"), (2, None)))
        self.play(scene)
        self.advance(1.2)
        self.advance(.8)
        self.assertEqual(self.q.buddy.accepted, 0)
        self.assertEqual(self.p.last["phase"], "finished")
        used = set(self.q.used)
        self.reset()
        self.send(f"intent recall {scene.tag}")
        self.assertEqual(len(set(self.q.used)-used), 3)
        self.advance(1.2)
        self.assertFalse(self.q.buddy.bubble)

    def test_missing_projection_never_uses_preflight_location_for_playback(self):
        scene = from_sheet(lines((0, "a turbine"), (.2, "b cue on a.blade -> arrow | No"), (4, None)))
        self.play(scene)
        self.advance(.3)
        self.assertTrue(self.p.current.waiting)
        self.assertFalse(self.q.groups or self.q.buddy.accepted)
        self.advance(1.1)
        self.assertEqual(self.p.last["phase"], "late")
        self.assertFalse(self.q.groups or self.q.link.pending)
        with self.assertRaises(ValueError):
            rehearse(None, scene=scene)


class Controls(TestCase):
    """The existing hidden Tk fixture has no real desktop layer, browser or system input."""

    setUp = fixtures.Controls.setUp
    show = fixtures.Controls.show

    def test_review_play_stop_stale_click_and_two_step_repeat(self):
        bar = self.bar
        scenes = bar.scenes
        bar.scenes_button.invoke()
        scenes.review(lesson())
        self.root.update()
        self.assertTrue(scenes.frame.winfo_ismapped())
        self.assertFalse(bar.layer or bar.ink.used)
        scenes.play()
        self.assertFalse(bar.layer or bar.ink.used)
        self.show()
        scenes.play()
        self.root.update()
        first = bar.ink.scenes.current
        self.assertTrue(scenes.banner_stop.winfo_ismapped())
        self.assertEqual(len(bar.ink.used), 5)
        bar.toggle_size()
        self.root.update()
        self.assertTrue(scenes.banner_stop.winfo_ismapped())
        self.clock += .2
        bar.draw()
        self.assertTrue(bar.ink.link.pending)
        scenes.banner_stop.invoke()
        self.assertFalse(bar.ink.link.pending or bar.ink.scenes.current)
        self.assertTrue(bar.layer and bar.ink.groups)
        bar.clear()
        self.clock += .1
        bar.toggle_size()
        bar.scenes_button.invoke()
        scenes.play()
        self.assertIn(" recall ", bar.line.get())
        self.assertFalse(bar.ink.scenes.current or bar.ink.groups)
        bar.apply()
        active = bar.ink.scenes.current
        self.assertNotEqual(first.key, active.key)
        scenes.cancel(first.key)
        self.assertIs(active, bar.ink.scenes.current)
        self.assertFalse(first.entries[0][1].key in bar.ink.groups)
        bar.hide()
        self.assertFalse(bar.ink.scenes.current or bar.ink.link.pending or bar.ink.groups)
        self.show()
        self.assertFalse(bar.ink.scenes.current or bar.ink.groups)

    def test_record_only_unique_accepted_decisions_and_review_before_saving(self):
        self.show()
        bar, s = self.bar, self.bar.scenes
        s.open()
        s.buttons["record"].invoke()
        take = s.take
        self.assertIsNotNone(take)
        self.assertEqual(bar.issue("a cue -> label 50 45 | Caption | Later."), "accepted")
        self.assertEqual(bar.issue("a cue -> label 50 45 | Caption | Later."), "duplicate")
        self.assertIsNone(bar.issue("a say | Different"))
        self.clock += .35
        bar.cue_stop.invoke()
        self.clock += .2
        bar.issue("1 say | Keep me.")
        self.assertEqual(len(take.rows), 3)
        s.banner_stop.invoke()
        scene = bar.ink.scenes.scene
        self.assertTrue(s.dirty)
        self.assertEqual([row.ms for row in scene.steps], [0, 350, 550])
        self.assertEqual(scene.steps[1].line, "g2 cancel g1")
        self.assertNotIn(b"Different", scene.encode())
        s.example()
        self.assertIs(bar.ink.scenes.scene, scene)
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "sequence.json"
            with patch("aurora_buddy_scene_panel.filedialog.asksaveasfilename", return_value=str(dest)):
                s.write()
                self.assertFalse(s.dirty)
                self.assertEqual(load(dest), scene)
                s.write()
                self.assertIn("exists", bar.message.get())
            s.discard()
            bar.hide()
            with patch("aurora_buddy_scene_panel.filedialog.askopenfilename", return_value=str(dest)):
                s.choose()
            self.assertFalse(bar.layer or bar.ink.scenes.current)
            self.assertEqual(scene, bar.ink.scenes.scene)
        self.assertNotIn("Keep me", str(bar.ink.cue_status()))

    def test_stale_mark_or_model_selection_never_saves_different_content(self):
        self.show()
        bar, panel = self.bar, self.bar.scenes
        bar.issue("a label 35 50 | A")
        panel.open()
        panel.select()
        panel.rows.selection_set(0)
        bar.issue("b edit a@1 | B")
        panel.play()
        self.assertFalse(bar.ink.scenes.scene)
        self.assertIn("changed", bar.message.get())
        panel.select()
        panel.rows.selection_set(0)
        panel.play()
        self.assertTrue(panel.dirty)
        self.assertIn(b"| B", bar.ink.scenes.scene.encode())
        panel.discard()
        bar.issue("m sketch")
        panel.select()
        panel.rows.selection_set(0)
        bar.issue("p ball sun 0 0 0 9")
        panel.play()
        self.assertIn("model changed", bar.message.get())
        self.assertIsNone(bar.ink.scenes.scene)

    def test_preparing_waits_for_renderer_and_stop_prevents_late_start(self):
        self.show()
        bar, panel = self.bar, self.bar.scenes
        panel.example()
        self.worker.ready = False
        panel.play()
        self.clock += 2.
        bar.draw()
        self.assertEqual(bar.ink.scenes.current.sent, 0)
        self.assertIsNone(bar.ink.model)
        self.assertTrue(bar.ink.scenes.current.preparing)
        panel.banner_stop.invoke()
        self.worker.ready = True
        self.clock += .01
        bar.draw()
        self.assertFalse(bar.ink.scenes.current or bar.ink.model or bar.ink.groups)

    def test_take_ends_on_hide_or_clear_and_never_restarts(self):
        self.show()
        bar = self.bar
        for index, stop in enumerate((bar.clear, bar.hide)):
            self.clock += .1
            bar.scenes.record()
            self.assertTrue(bar.scenes.take)
            bar.issue(f"x{index} point 33 22")
            stop()
            self.assertFalse(bar.scenes.take)
            self.assertTrue(bar.scenes.dirty)
            self.assertEqual(bar.ink.scenes.scene.source, "recording")
            bar.scenes.discard()
        self.show()
        self.assertFalse(bar.ink.scenes.current or bar.ink.groups or bar.scenes.take)

    def test_attached_path_requires_pinned_document_and_returns_no_lines_or_text(self):
        self.show()
        bar, panel = self.bar, self.bar.scenes
        panel.review(lesson())
        bar.pipe = Mock(incoming=Queue(), halt=threading.Event())
        generation = bar.ink.link.generation
        panel.record()
        self.assertFalse(panel.take)
        body = "play recall " + lesson().tag
        for line in ("play recall /file", body, body):
            bar.pipe.incoming.put((self.clock, generation, {"line": line}))
        bar.pipe.incoming.put((self.clock, generation, {"status": True}))
        bar.pump()
        replies = bar.pipe.reply.call_args_list
        self.assertEqual([r.kwargs["decision"] for r in replies[:3]], ["refused", "accepted", "duplicate"])
        self.assertEqual(replies[-1].kwargs["scene"]["play"]["sent"], 1)
        self.assertNotIn("Keep p", str(replies))
        self.assertNotIn("Read this", str(replies))
        panel.banner_stop.invoke()
        self.assertEqual(bar.pipe.reply.call_args.args, ("scene_stopped",))
        self.assertFalse(bar.ink.scenes.current)


class Headless(TestCase):
    def test_round_trip_offline_without_browser_window_or_service(self):
        with tempfile.TemporaryDirectory() as td, patch("socket.socket.connect", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError), patch("tkinter.Tk", side_effect=AssertionError):
            dest = Path(td) / "demo.json"
            info = inspect_or_save(None, dest, lines((0, "l label 50 60 | Hello"), (.2, "m move l@1 30 40")))
            self.assertTrue(info["saved"])
            self.assertNotIn("Hello", json.dumps(info))
            self.assertFalse(info["recording"] or info["projected"])
            self.assertEqual(info['scene'], inspect_or_save(dest, None, None)['scene'])
            out = Path(td) / "proof.png"
            reply = rehearse(None, frame=out, scene=load(dest))
            self.assertEqual(reply["marks"][0]["center"], [30., 40.])
            self.assertEqual(reply["accepted"], 3)
            self.assertEqual(reply["scene"]["play"]["sent"], 2)
            self.assertTrue(reply["frame_saved"])
            self.assertNotIn("Hello", json.dumps(reply))
            with self.assertRaises(ValueError):
                rehearse(None, frame=out, scene=load(dest))

    def test_cli_inert_inspection_and_incompatible_modes(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "lesson.json"
            save(lesson(), p)
            out = io.StringIO()
            with redirect_stdout(out), patch("tkinter.Tk", side_effect=AssertionError):
                self.assertEqual(main(["--live-ink", "--ink-guide", "--ink-scene", str(p)]), 0)
            self.assertEqual(json.loads(out.getvalue())["scene"]["tag"], lesson().tag)
            for flags in (["--ink-scene", str(p)], ["--ink-save-scene", str(p)],
                          ["--live-ink", "--ink-save-scene", str(p)],
                          ["--live-ink", "--ink-save-scene", str(p), "--headless", "--frame", "bad.png"],
                          ["--live-ink", "--ink-save-scene", str(p), "--headless", "--ink-scene", str(p)],
                          ["--live-ink", "--ink-stdio", "--ink-guide", "--ink-scene", str(p)]):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    main(flags)
            self.assertEqual(load(p), lesson())

    def test_invalid_sheet_never_publishes_a_partial_file(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "demo.json"
            with self.assertRaises(ValueError):
                inspect_or_save(None, dest, lines((0, "x label 55 66 | Good"), (1, "y edit x@3 | Late")))
            self.assertFalse(dest.exists())

    def test_three_existing_sheets_preflight_without_rendering(self):
        with closing(LiveInk()) as ink, patch("subprocess.Popen", side_effect=AssertionError):
            for name, n in (("clockwork", 53), ("riverlight", 38), ("compound", 36)):
                with (ASSETS / (name+".jsonl")).open("rb") as stream:
                    doc = from_sheet(stream)
                ink.scenes.stage(ink, decode(doc.encode()))
                self.assertEqual(len(doc.steps), n)
                self.assertFalse(ink.board.listening or ink.used or ink.model)


class Additions(TestCase):
    def setUp(self):
        self.time = 1.
        self.ink = ink = LiveInk(clock=lambda: self.time)
        self.addCleanup(ink.close)
        ink.show(1280, 720)
        self.time += .1

    def load_scene(self, *, region=False):
        ink = self.ink
        if region:
            ink.submit("r region 10 20 80 90")
        ink.submit("a point 25 42")
        ink.submit("b label 35 30 | Left")
        ink.submit("c attach b@1 a@1 left 10 -12")
        doc = snapshot(ink, ["a@1", "b@2"])
        ink.scenes.stage(ink, doc)
        ink.hide()
        ink.show(1280,720)
        self.time += .1
        return doc

    def test_stamp_isolates_layers_links_undo_locks_and_old_gaze(self):
        ink = self.ink
        doc = self.load_scene()
        for cmd in ("private star 32 25", "k lock main", "l layer notes", "a1 label 22 44 | Draft",
                    "u undo", "c1 look_at private@1"):
            ink.submit(cmd)
        watch = ink.board.motion.watch
        old = ink.board.suggestions
        command = "add add_scene " + doc.tag
        self.assertEqual(ink.submit(command), "accepted")
        self.assertEqual(ink.submit(command), "duplicate")
        self.assertEqual(ink.board.suggestions[:2], old)
        self.assertEqual(ink.board.layers.active, "notes")
        self.assertEqual(ink.board.layers.locked, {"main"})
        self.assertEqual(ink.board.layers.suppressed, ["a1"])
        self.assertEqual(len(ink.board.layers.order), 3)
        self.assertIs(ink.board.motion.watch, watch)
        ink.submit("r redo")
        self.assertTrue(ink.board.layers.visible("a1"))
        self.assertEqual(len(ink.links.parents), 1)
        follower, link = next(iter(ink.links.parents.items()))
        self.assertEqual(ink.board.layers.owners[follower], ink.board.layers.owners[link.source])
        self.assertNotIn(ink.board.layers.owners[link.source], ("notes", "main"))

    def test_no_implicit_clearing_or_extra_capacity(self):
        ink = self.ink
        doc = self.load_scene()
        for i in range(7):
            ink.submit(f"k{i} point 22 55")
        before = ink.board.suggestions, dict(ink.used), ink.link._serial
        for verb in ("recall", "add_scene"):
            with self.assertRaises(ValueError):
                ink.submit("r "+verb+" "+doc.tag)
            self.assertEqual((ink.board.suggestions, ink.used, ink.link._serial), before)
        ink.scenes.stage(ink, lesson())
        with self.assertRaises(ValueError):
            ink.submit("r add_scene "+lesson().tag)

    def test_region_scope_and_locked_names(self):
        ink = self.ink
        doc = self.load_scene(region=True)
        with self.assertRaises(ValueError):
            ink.submit("no add_scene "+doc.tag)
        ink.submit("region region 10 20 80 90")
        ink.submit("mark label 50 45 | Keep")
        self.time += .05
        self.assertEqual(ink.submit("y add_scene "+doc.tag), "accepted")
        self.assertIn("mark", ink.groups)
        self.assertEqual(ink.region, (100, 200, 800, 900))
        self.assertEqual(ink.board.layers.active, "main")
        self.assertEqual(len(ink.groups), 3)

    def test_no_release_to_existing_layer_and_no_foreign_names(self):
        ink = self.ink
        doc = self.load_scene()
        for i in range(7):
            ink.submit(f"layer{i} layer foo{i}")
        self.assertEqual(len(ink.board.layers.order), 8)
        with self.assertRaises(ValueError):
            ink.submit("no add_scene "+doc.tag)
        self.assertEqual(len(ink.board.layers.order), 8)
        self.assertFalse(ink.groups)

    def test_manual_interruption_wins_at_exact_caption_deadline(self):
        ink = self.ink
        scene = from_sheet(lines((0, "a cue ms=1200 -> pulse 50 58 | No"), (2., None)))
        ink.scenes.stage(ink,scene)
        ink.submit("x recall "+scene.tag)
        self.time += 1.2
        ink.submit("another label 64 58 | Yes")
        self.assertFalse(ink.buddy.accepted or ink.link.pending or ink.scenes.current)
        self.assertIn("another", ink.groups)


class EdgeCases(TestCase):
    def test_writes_fail_cleanly_before_publication_and_honor_a_competing_writer(self):
        import os
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"scene.json"
            with patch("aurora_buddy_scene_file.os.fsync", side_effect=OSError("No space")):
                with self.assertRaises(OSError):
                    save(lesson(), path)
            self.assertFalse(list(Path(folder).iterdir()))
            publish = "rename" if os.name == "nt" else "link"
            def conflict(staged, dest):
                with dest.open("xb") as f:
                    f.write(b"another writer")
                raise FileExistsError("race")
            with patch("aurora_buddy_scene_file.os."+publish, side_effect=conflict):
                with self.assertRaises(FileExistsError):
                    save(lesson(), path)
            self.assertEqual(path.read_bytes(), b"another writer")
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_tied_rows_after_region_clear_or_screen_keep_order(self):
        for action in ("region 10 10 80 80", "screen", "clear"):
            with self.subTest(action=action):
                scene = from_sheet(lines((0, "c "+action), (0, "a say | After."), (1, None)))
                result = rehearse(None, scene=scene)
                self.assertEqual(result["scene"]["play"]["sent"], 2)
                self.assertEqual(result["scene"]["play"]["phase"], "finished")

    def test_same_event_burst_honors_stop_between_deliveries(self):
        with closing(LiveInk()) as ink:
            ink.show(1280, 720)
            scene = from_sheet(lines((0, "x star 20 20"), (0, "a say | Later.")))
            ink.scenes.stage(ink, scene)
            ink.caption_allowed = lambda: not ink.groups
            ink.submit("go recall "+scene.tag)
            self.assertEqual(ink.scenes.last["sent"], 1)
            self.assertEqual(ink.scenes.last["phase"], "interrupted")
            self.assertFalse(ink.buddy.accepted)
            self.assertEqual(len(ink.used), 3)

    def test_namespace_collision_cannot_consume_or_replay(self):
        with closing(LiveInk()) as ink:
            ink.show(1280,720)
            ink.submit("s123456_1 layer main")
            doc = lesson()
            ink.scenes.stage(ink, doc)
            with patch("aurora_buddy_scene_player.secrets.token_hex", return_value="123456"), \
                    self.assertRaises(ValueError):
                ink.submit("p recall "+doc.tag)
            self.assertEqual(list(ink.used), ["s123456_1"])
            self.assertFalse(ink.scenes.current or ink.groups)
            with patch("aurora_buddy_scene_player.secrets.token_hex", side_effect=["123456","789abc"]):
                ink.submit("p recall "+doc.tag)
            self.assertIn("s789abc_1", ink.groups)

    def test_new_selection_cannot_include_an_old_suppressed_or_expired_group(self):
        clock = [1.]
        with closing(LiveInk(clock=lambda:clock[0])) as ink:
            ink.show(1280,720)
            clock[0] += .1
            ink.submit("a star 20 20")
            ink.submit("b remove a@1")
            with self.assertRaises(ValueError):
                snapshot(ink, ["a@2"])
            ink.submit("c restore a@2")
            clock[0] += 25.
            with self.assertRaises(ValueError):
                snapshot(ink, ["a@3"])

    def test_preflight_fails_before_any_commit_when_channel_capacity_would_overflow(self):
        with closing(LiveInk())as ink:
            ink.show(1200,720)
            sc = lesson()
            ink.scenes.stage(ink, sc)
            ink.link._reserved["speech"].update({str(i): () for i in range(2048)})
            with self.assertRaises(ValueError):
                ink.submit("go recall "+sc.tag)
            self.assertFalse(ink.used or ink.groups or ink.link._reserved["visual"])

    def test_explicit_mesh_provenance_uses_read_mesh_and_rejects_a_changed_file(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mesh, scene = base / "mesh.json", base / "scene.json"
            part = dict(layer="blade", vertices=[0,0,0, 1,0,0, 0,1,0], normals=[0,0,1]*3,
                        indices=[0,1,2], color="#124BFC")
            data = dict(format="cinder-mesh-v1", meshes=[part])
            mesh.write_text(json.dumps(data), "ascii")
            doc = inspect_or_save(None, scene, lines((0, "a model"), (.1, "r motor a.blade z 70")), mesh=mesh)
            self.assertEqual(set(doc["scene"]["assets"]), {"mesh"})
            self.assertNotIn(str(mesh), scene.read_text("utf8"))
            self.assertNotIn("vertices", scene.read_text("utf8"))
            self.assertEqual(inspect_or_save(scene, None, None, mesh=mesh)["scene"], doc["scene"])
            part["vertices"][3] = 2
            mesh.write_text(json.dumps(data), "ascii")
            with self.assertRaises(ValueError):
                inspect_or_save(scene, None, None, mesh=mesh)
            part["uri"] = "unused"
            mesh.write_text(json.dumps(data), "ascii")
            with self.assertRaises(ValueError):
                inspect_or_save(scene, None, None, mesh=mesh)


class WindowEdges(TestCase):
    setUp = fixtures.Controls.setUp
    show = fixtures.Controls.show

    def test_examples_are_inert_and_new_play_requires_a_second_action_after_reopen(self):
        bar, s = self.bar, self.bar.scenes
        s.open()
        for index, count in enumerate((36, 40, 38)):
            s.menu.invoke(index)
            self.assertEqual(s.rows.size(), count)
            self.assertEqual(str(s.buttons["play"].cget("state")), "disabled")
            self.assertFalse(bar.layer or bar.ink.used or bar.ink.link.pending or bar.worker)
        self.show()
        self.assertEqual(str(s.buttons["play"].cget("state")), "normal")
        s.buttons["play"].invoke()
        self.assertTrue(bar.ink.scenes.current.preparing)
        self.assertFalse(bar.ink.model)
        s.banner_stop.invoke()
        ids = dict(bar.ink.used)
        s.menu.invoke(2)
        s.play()
        self.assertIn(" recall ", bar.line.get())
        self.assertEqual(bar.ink.used, ids)
        self.assertFalse(bar.ink.scenes.current or bar.ink.model)
        self.clock += .1
        bar.apply()
        self.assertTrue(bar.ink.scenes.current)
        self.assertEqual(len(bar.ink.used), 2*len(ids))
        bar.exit()
        self.assertTrue(bar.ink.link.closed)
        self.assertIsNone(bar.ink.scenes.scene)

    def test_local_stop_cue_prevents_a_later_recorded_cancel_from_disarming_the_bar(self):
        self.show()
        bar = self.bar
        bar.scenes.review(lesson())
        bar.scenes.play()
        self.clock += .2
        bar.draw()
        self.assertTrue(bar.cue_stop)
        bar.cue_stop.invoke()
        self.assertFalse(bar.ink.link.pending or bar.ink.scenes.current)
        self.clock += 2.5
        bar.draw()
        self.assertTrue(bar.layer and bar.ink.groups)
        self.assertFalse(bar.ink.buddy.accepted)

    def test_show_mismatch_blocks_only_the_scene_and_keeps_drawing_available(self):
        bar = self.bar
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "art.png"
            with Image.new("RGBA", (4, 4), "#acaefe") as pic:
                pic.save(image)
                scene = create("sheet", [Step(0, "a image 30 40")], 0, image=pic)
                bar.image = image
                bar.scenes.review(scene)
                pic.putpixel((2, 2), (1,2,3,4))
                pic.save(image)
            self.show()
            self.assertFalse(bar.ink.scenes.bound)
            self.assertIsNone(bar.issue("x recall "+scene.tag))
            self.assertFalse(bar.ink.used)
            self.assertEqual(bar.issue("a1 point 25 60"), "accepted")

    def test_scenes_no_save_or_play_from_a_stale_picker_modal(self):
        self.show()
        s = self.bar.scenes
        s.review(lesson())
        with tempfile.TemporaryDirectory() as td:
            target = Path(td)/"refused.json"
            def race(**_):
                self.clock = self.bar.end
                return str(target)
            with patch("aurora_buddy_scene_panel.filedialog.asksaveasfilename", side_effect=race):
                s.write()
            self.assertFalse(target.exists())
            self.assertTrue(self.bar.done)
            self.assertFalse(self.bar.layer)
