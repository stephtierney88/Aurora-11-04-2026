"""Local Tk checks under invisible test windows. No runtime, capture or OS input."""
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from aurora_avatar_scene_panel import InteractionLab
from aurora_panel_layout import FlowBar


class InteractionWindowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.withdraw()
        self.root.attributes("-alpha",0.)
        self.root.geometry("80x30+45+45")
        self.root.deiconify()
        self.errors = []
        self.root.report_callback_exception = lambda kind,v,tb:self.errors.append((kind.__name__,str(v)))
        with patch.object(InteractionLab,"deiconify",lambda w:None):
            w = self.window = InteractionLab(self.root)
        self.addCleanup(w.close)
        w.attributes("-alpha",0.)
        w.deiconify()
        self.settle(.10)
        self.assertTrue(w.winfo_ismapped())

    def settle(self,delay=.04):
        end=time.monotonic()+delay
        while time.monotonic()<end:
            self.root.update()
            self.assertFalse(self.errors)
            time.sleep(.003)

    def page(self,target):
        self.window.tabs.select(target)
        self.settle()

    def test_three_views_have_distinct_layers_and_idle_work_stops(self):
        w = self.window
        human,coach,anim = w.canvases.values()
        self.assertTrue(human.find_withtag("avatar"))
        self.assertTrue(human.find_withtag("diver"))
        self.assertFalse(coach.find_withtag("avatar"))
        self.assertTrue(coach.find_withtag("diver"))
        self.assertTrue(anim.find_withtag("avatar"))
        self.assertFalse(anim.find_withtag("diver"))
        self.assertIsNone(w.timer)
        previous = [c.draws for c in w.canvases.values()]
        for _ in range(4):
            w.refresh()
        self.assertEqual(previous,[c.draws for c in w.canvases.values()])
        self.assertFalse(self.errors)

    def test_play_pause_step_landing_abort_takeover_new_scene(self):
        w = self.window
        w.play.invoke()
        self.settle(.14)
        self.assertEqual(w.lab.phase,"running")
        self.assertGreater(w.lab.elapsed,0)
        self.assertIsNotNone(w.timer)
        w.play.invoke()
        self.assertEqual(w.lab.phase,"paused")
        self.assertIsNone(w.timer)
        w.step.invoke()
        w.step.invoke()
        self.assertEqual(w.lab.elapsed,3.2)
        self.assertIn("landing zone",w.caption.get())
        self.assertTrue(w.canvases["human"].find_withtag("annotations"))
        w.step.invoke()
        w.step.invoke()
        self.assertIn("Touchdown",w.caption.get())
        w.abort.invoke()
        self.assertIsNone(w.timer)
        self.assertEqual(w.lab.phase,"aborted")
        roles = w.actors()
        w.take.invoke()
        self.assertEqual(len(w.actors()),1)
        self.assertTrue(w.play.instate(["disabled"]))
        self.assertFalse(w.canvases["coach"].find_withtag("diver"))
        w.take.invoke()
        self.assertNotEqual(w.actors()["coach"],roles["coach"])
        earlier = w.lab
        w.fresh.invoke()
        self.assertNotEqual(w.lab.epoch,earlier.epoch)
        self.assertEqual(w.lab.phase,"ready")
        self.assertTrue(earlier.avatar.closed)

    def test_controlled_reduced_motion_hide_and_clear_marks(self):
        w = self.window
        w.motion.invoke()
        self.assertTrue(w.play.instate(["disabled"]))
        w.step.invoke()
        w.step.invoke()
        self.assertEqual(w.lab.phase,"paused")
        self.assertGreater(w.lab.next_update(w.lab.human),1000)
        w.visibility.invoke()
        self.assertFalse(w.canvases["human"].find_withtag("avatar"))
        self.assertFalse(w.canvases["human"].find_withtag("annotations"))
        w.arrow.invoke()
        self.assertTrue(w.canvases["human"].find_withtag("annotations"))
        w.clear.invoke()
        self.assertIsNone(w.timer)
        self.assertFalse(w.canvases["human"].find_withtag("annotations"))
        w.fresh.invoke()
        self.assertTrue(w.lab.reduced)
        self.assertFalse(w.lab.avatar.visible)

    def test_edits_cross_view_preserve_target_and_show_conflict_and_duplicate(self):
        w = self.window
        self.page(w.editor)
        e = w.edit
        e.preview("paint")
        e.target.set("banner")
        e.selected()
        self.assertIn("title",e.value.get())
        e.apply.invoke()
        self.assertEqual(w.lab.observe(w.lab.human)["objects"]["title"].paint,"Mint")
        e.retry.invoke()
        self.assertIn("duplicate",w.status.get())
        self.assertEqual(w.lab.revision,1)
        e.race.invoke()
        self.assertEqual(w.lab.revision,2)
        self.assertIn("conflict",w.receipts[0])
        e.undo.invoke()
        e.apply.invoke()
        self.assertIn("Conflict",w.status.get())
        self.page(w.activity)
        self.assertIn("duplicate",w.log.get("1.0","end"))
        self.assertIn("conflict",w.log.get("1.0","end"))
        self.assertEqual(w.log.cget("state"),"disabled")

    def test_invalid_value_replaces_nothing_and_new_picker_invalidates_old_preview(self):
        w = self.window
        self.page(w.editor)
        e = w.edit
        e.preview("paint")
        e.target.set("zone")
        e.y.set("10")
        e.preview("position")
        self.assertIn("landing strip",w.status.get())
        self.assertTrue(e.apply.instate(["disabled"]))
        self.assertEqual(w.lab.revision,0)
        e.caption.set("x"*50)
        e.target.set("title")
        e.preview("label")
        self.assertTrue(e.apply.instate(["disabled"]))
        e.caption.set("Private practice")
        e.preview("label")
        e.apply.invoke()
        e.undo.invoke()
        e.apply.invoke()
        self.assertEqual(w.lab.observe(w.lab.human)["objects"]["title"].label,"Find the flag")

    def test_actor_switch_mute_filter_sync_revoke_and_new_handle(self):
        w = self.window
        self.page(w.editor)
        w.edit.preview("paint")
        w.edit.actor.set("Animator")
        w.edit.changed()
        self.assertFalse(w.edit.pending.get(w.actors()["animator"]))
        self.assertTrue(w.edit.apply.instate(["disabled"]))
        w.edit.preview("paint")
        w.edit.zoom.invoke()
        original = w.actors()["animator"]
        self.assertGreater(w.lab.state(original).camera[2],1)
        self.assertEqual(w.lab.state(w.lab.human).camera[2],1)
        self.page(w.inspect)
        listener = w.listeners["animator"]
        listener.filters.set("Flight")
        listener.apply.invoke()
        self.assertIn("No matching",w.status.get())
        listener.filters.set("Celebrate only")
        listener.apply.invoke()
        self.assertIn("celebrate",listener.info.get())
        self.assertNotIn("position",listener.info.get())
        listener.mute.invoke()
        self.assertIn("Muted",listener.info.get())
        listener.mute.invoke()
        self.assertFalse(w.lab.describe(original)["needs_sync"])
        listener.revoke.invoke()
        self.assertNotIn("animator",w.actors())
        w.rejoin.invoke()
        self.assertNotEqual(original,w.actors()["animator"])
        self.page(w.editor)
        self.assertNotIn(original,w.edit.pending)

    def test_human_drag_while_running_pause_escape_and_actual_drop(self):
        w = self.window
        w.play.invoke()
        canvas = w.canvases["human"]
        def event(kind, target):
            x,y=canvas.screen(target)
            canvas.event_generate(kind,x=round(x),y=round(y))
            self.settle()
        initial = w.lab.observe(w.lab.human)["objects"]["avatar"].position
        event("<ButtonPress-1>",initial)
        self.assertEqual(w.lab.phase,"paused")
        event("<B1-Motion>",(.4,.55))
        self.assertEqual(w.lab.avatar.dragging,"avatar")
        self.assertEqual(w.lab.observe(w.lab.human)["objects"]["avatar"].position,initial)
        w._escape()
        self.assertFalse(w.closed)
        self.assertIsNone(w.lab.avatar.dragging)
        event("<ButtonPress-1>",initial)
        event("<B1-Motion>",(.43,.52))
        event("<ButtonRelease-1>",(.44,.54))
        self.assertEqual(w.lab.revision,1)
        self.assertIsNone(w.lab.avatar.dragging)
        self.assertAlmostEqual(w.lab.observe(w.lab.human)["objects"]["avatar"].position[0],.44,places=2)
        event("<ButtonPress-3>",(.35,.65))
        self.assertTrue(canvas.find_withtag("annotations"))
        self.assertFalse(w.canvases["coach"].find_withtag("annotations"))

    def test_edit_form_drafts_are_private_and_do_not_survive_reconnect(self):
        w = self.window
        self.page(w.editor)
        e = w.edit
        e.caption.set("Human entry")
        e.actor.set("Animator")
        e.changed()
        self.assertNotEqual(e.caption.get(),"Human entry")
        e.caption.set("Only in this animator")
        e.paint.set("Rose")
        e.actor.set("You")
        e.changed()
        self.assertEqual(e.caption.get(),"Human entry")
        self.assertEqual(e.paint.get(),"Mint")
        e.actor.set("Animator")
        e.changed()
        self.assertEqual(e.caption.get(),"Only in this animator")
        self.page(w.inspect)
        w.listeners["animator"].revoke.invoke()
        w.rejoin.invoke()
        self.page(w.editor)
        self.assertNotIn("Only in this animator",e.caption.get())
        w.fresh.invoke()
        self.assertFalse(e.drafts)
        self.assertFalse(e.pending)

    def test_invalid_drag_releases_user_capture(self):
        w = self.window
        w._pointer("press","zone",(.69,.82),(.69,.82))
        w._pointer("move",None,(.4,.45),(.4,.45))
        w._pointer("release",None,(.4,.45),(.4,.45))
        self.assertIn("landing strip",w.status.get())
        self.assertIsNone(w.drag)
        self.assertFalse(w.lab.previews(w.lab.human))
        self.assertEqual(w.lab.revision,0)

    def test_layout_all_tabs_including_narrow(self):
        w = self.window
        for width,height in ((940,590),(500,520),(430,480)):
            w.geometry(f"{width}x{height}+30+30")
            self.settle(.09)
            for page in (w.stage,w.editor,w.inspect,w.activity):
                self.page(page)
                self.assertGreater(page.canvas.xview()[1], .99, (width,str(page),page.canvas.xview()))
                stack = [page.inner,w.actions]
                while stack:
                    node = stack.pop()
                    stack.extend(node.winfo_children())
                    if isinstance(node, FlowBar):
                        for item in node.items:
                            if item.winfo_ismapped():
                                self.assertLessEqual(item.winfo_x()+item.winfo_width(),node.winfo_width()+1)
                if page is w.stage:
                    self.assertEqual(w._stacked,width<750)
                    for c in w.canvases.values():
                        self.assertGreater(c.winfo_height(),80)
                        self.assertTrue(c.find_withtag("sky"))

    def test_unmap_and_close_reap_callbacks_and_private_handles(self):
        w = self.window
        w.play.invoke()
        self.settle(.1)
        w.withdraw()
        self.settle()
        self.assertIsNone(w.timer)
        self.assertEqual(w.lab.phase,"paused")
        w.deiconify()
        self.settle()
        self.assertEqual(w.lab.phase,"paused")
        w.play.invoke()
        callback = w.timer
        self.assertIsNotNone(callback)
        w.close()
        w.close()
        self.settle()
        self.assertNotIn(callback,self.root.tk.call("after","info"))
        self.assertFalse(w.lab._views)
        self.assertTrue(w.lab.avatar.closed)
        self.assertIsNone(w.layout_timer)

    def test_direct_teardown_while_motion_active(self):
        w = self.window
        w.play.invoke()
        w.destroy()
        self.settle()
        self.assertTrue(w.closed)
        self.assertIsNone(w.timer)
        self.assertTrue(w.lab.avatar.closed)
