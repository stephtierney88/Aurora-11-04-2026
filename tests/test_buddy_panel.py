"""Hidden, owned Tk controls. No native input, speaker, desktop layer or provider."""
import tkinter as tk
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from aurora_avatar_markup import CueMailbox
from aurora_avatar_markup_panel import MarkupWindow
from aurora_buddy_audio import WindowsVoice
from aurora_buddy_bubble import placement
from aurora_buddy_panel import BuddyWindow
from aurora_buddy_speech import SpeechMailbox


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.runtime=SpeechMailbox()
        self.visual=CueMailbox()
        self.fail=False
        self.errors=[]
        self.root=tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception=lambda k,e,t:self.errors.append((k.__name__,str(e)))
        self.addCleanup(self._dispose)
        attributes,init=tk.Toplevel.attributes,tk.Toplevel.__init__
        def invisible(win,*args,**kwargs):
            init(win,*args,**kwargs)
            attributes(win,"-alpha",0.)
        def transparent(win,*args):
            if args[:1]==("-alpha",) and len(args)==2:
                return attributes(win,"-alpha",0.)
            return attributes(win,*args)
        self.patches=[patch.object(tk.Toplevel,"__init__",invisible),
                      patch.object(tk.Toplevel,"attributes",transparent),
                      patch.object(WindowsVoice,"start",side_effect=AssertionError("real audio")),
                      patch.object(WindowsVoice,"stop",side_effect=AssertionError("real audio"))]
        for guard in self.patches:guard.start()
        self.w=BuddyWindow(self.root,standalone=True,feed=self.feed)
        self.w.geometry("410x314+90+155")
        self.settle()

    def _dispose(self):
        try:
            if not getattr(getattr(self,"w",None),"closed",False):
                self.root.destroy()
        finally:
            for guard in reversed(self.patches):guard.stop()
        self.assertFalse(self.errors)

    def settle(self):
        for _ in range(3):self.root.update()
        self.assertFalse(self.errors)

    def feed(self):
        if self.fail:raise OSError("disconnected")
        return dict(buddy_cues=self.runtime.snapshot(),visual_cues=self.visual.snapshot())

    def poll(self):
        self.w._cancel("poll")
        self.w._poll()
        self.settle()

    def test_show_stream_shortcuts_scroll_and_hide(self):
        w=self.w
        self.assertFalse(w.listen.get() or w.sound.get() or w.popup.visible)
        w.welcome()
        self.settle()
        self.assertEqual(w.popup.front.geometry(),w.popup.glass.geometry())
        self.assertTrue(w.popup.visible)
        self.assertFalse(w.buddy.bubble.full)
        w.shortcut(SimpleNamespace(widget=w,keysym="space"))
        self.assertTrue(w.buddy.bubble.paused)
        w.shortcut(SimpleNamespace(widget=w,keysym="Right"))
        self.assertTrue(w.buddy.bubble.revealed)
        w.popup.controls["section"].invoke()
        self.assertEqual(w.buddy.bubble.index,1)
        w.shortcut(SimpleNamespace(widget=w,keysym="End"))
        self.assertTrue(w.buddy.bubble.full)
        w._local("Many paragraphs.\n\n"*165)
        w.popup.controls["all"].invoke()
        self.settle()
        self.assertTrue(w.popup.scroll.winfo_ismapped())
        self.assertEqual(w.popup.copy.yview()[0],0.)
        w.popup._scroll("scroll",1,"pages")
        self.assertGreater(w.popup.copy.yview()[0],0.)
        w.popup.dismiss_button.invoke()
        self.assertFalse(w.popup.visible or w.buddy.bubble)
        w.actions["Show hint"].invoke()
        w.hide_button.invoke()
        self.assertFalse(w.timer or w.poll or w.popup.visible or w.buddy.bubble)

    def test_owned_window_exit_releases_timers_and_second_open(self):
        w=self.w
        with self.assertRaises(ValueError):BuddyWindow(self.root)
        w.hint()
        w.markup()
        w.arm_button.invoke()
        self.assertTrue(w.timer and w.poll)
        w.exit_button.invoke()
        self.assertFalse(w.timer or w.poll or w.lease._release)
        self.assertTrue(w.closed and w.buddy.closed and w.popup.closed)

    def test_markup_and_voice_have_independent_arming_and_no_replay(self):
        w=self.w
        p=w.markup()
        self.settle()
        self.assertIs(p,w.markup())
        p.listen.invoke()
        self.assertTrue(p.board.listening)
        self.assertFalse(w.buddy.epoch)
        self.runtime.offer(["old","say","","oops"])
        w.arm_button.invoke()
        self.assertFalse(w.buddy.bubble)
        self.settle()
        self.visual.offer(["a","glove",220,300,"thumb"])
        self.runtime.offer(["new","say","","hey"])
        self.poll()
        self.assertEqual(len(p.board.suggestions),1)
        self.assertEqual(w.buddy.emote,"hey")
        self.assertFalse(p.layer)
        self.fail=True
        self.poll()
        self.assertFalse(w.listen.get() or p.board.listening or w.popup.visible or w.poll)
        self.assertIn("lost",w.status.cget("text"))
        w.arm_button.invoke()
        self.assertFalse(w.listen.get())

    def test_muting_reduced_motion_reading_choices_and_editor_drafts(self):
        w=self.w
        w.voice_button.invoke()
        self.assertTrue(w.buddy.voice.enabled)
        w.voice_button.invoke()
        w.edit()
        self.settle()
        w.keys.set("Off")
        w.mode.set("Pages")
        w.opacity.set(32)
        w.emote.set("Text only")
        w.text.delete("1.0","end")
        w.say_button.invoke()
        self.assertTrue(w.editor)
        self.assertIn("Enter",w.edit_note.cget("text"))
        w.text.insert("1.0","Draft\n\nLater")
        w.say_button.invoke()
        self.settle()
        self.assertIsNone(w.editor)
        self.assertEqual(w.buddy.bubble.text,"Draft")
        self.assertEqual(w.popup.opacity,.32)
        w.shortcut(SimpleNamespace(widget=w,keysym="End"))
        self.assertFalse(w.buddy.bubble.full)
        w.popup.controls["all"].invoke()
        self.assertEqual(w.buddy.bubble.text,"Draft\n\nLater")
        w.edit()
        self.assertEqual(w.text.get("1.0","end-1c"),"Draft\n\nLater")
        w.reduce.set(True)
        w.motion()
        w.emote.set("done")
        w.say(clip_only=True)
        self.assertEqual(w.buddy.frame().caption,"All done!")
        self.assertEqual(w.buddy.frame().lift,0)

    def test_while_minimized_feed_and_voice_do_not_survive(self):
        w=self.w
        w.arm_button.invoke()
        w.hint()
        w.voice_button.invoke()
        w.withdraw()
        self.settle()
        self.assertFalse(w.timer or w.poll or w.listen.get() or w.popup.visible or w.sound.get())
        w.deiconify()
        self.settle()
        self.assertFalse(w.popup.visible or w.timer)

    def test_narrow_controls_clear_the_edges_and_keep_focus_targets(self):
        w=self.w
        w.hint()
        self.settle()
        for b in (*w.actions.values(),w.arm_button,w.pin_button,w.voice_button,w.exit_button,w.hide_button,
                  *w.popup.controls.values(),w.popup.dismiss_button):
            self.assertTrue(b.winfo_ismapped())
            self.assertGreaterEqual(b.winfo_x(),0)
            self.assertGreaterEqual(b.winfo_width(),b.winfo_reqwidth()-3)
            self.assertLessEqual(b.winfo_width()+b.winfo_x(),b.master.winfo_width())
        for rect in ((20,10,430,330),(12,399,430,280),(810,240,450,340)):
            x,y,bw,bh,_=placement(rect,(1280,720))
            self.assertTrue(0<=x<1280-bw and 0<=y<720-bh)

    def test_keep_on_top_is_local_explicit_and_released_on_hide(self):
        w=self.w
        w.hint()
        self.settle()
        layers=(w,w.popup.glass,w.popup.front)
        self.assertFalse(w.pinned.get() or any(x.attributes("-topmost") for x in layers))
        w.pin_button.invoke()
        self.settle()
        self.assertTrue(w.pinned.get())
        self.assertTrue(all(x.attributes("-topmost") for x in layers if x.winfo_ismapped()))
        self.assertFalse(w.sound.get() or w.buddy.epoch)
        w.hide()
        self.settle()
        self.assertFalse(w.pinned.get() or w.attributes("-topmost") or w.popup.visible)

    def test_edit_pointer_shape_sample_and_covers(self):
        w=self.w
        p=w.markup()
        self.settle()
        c=p.pad
        def point(x,y):
            return SimpleNamespace(x=x*c.winfo_width()/1000,y=y*c.winfo_height()/1000)
        p.mode.set("Box")
        p.tool_changed()
        p.begin(point(120,140))
        p.end(point(420,400))
        original=p.board.ink[0]
        p.mode.set("Select / move")
        p.tool_changed()
        p.begin(point(250,250))
        p.end(point(290,290))
        self.settle()
        self.assertEqual(p.selection.points,(160,180,460,440))
        self.assertEqual(len(c.find_withtag("handles")),4)
        p.begin(point(460,440))
        p.end(point(710,550))
        p.color.set("Violet")
        p.fill.set("Sky")
        p.opacity.set("12")
        p.style_button.invoke()
        self.assertEqual((p.selection.color,p.selection.opacity,p.selection.points),("Violet",12,(160,180,710,550)))
        for _ in range(3):p.undo()
        self.assertEqual(p.board.ink,(original,))
        p.mode.set("Glove")
        p.tool_changed()
        p.rainbow.set(True)
        p.begin(point(410,230))
        p.end(point(730,250))
        self.assertEqual(p.board.ink[-1].color,"Rainbow")
        p.mode.set("Blur sample")
        p.tool_changed()
        p.begin(point(400,200))
        p.end(point(740,520))
        self.settle()
        self.assertTrue(c.find_withtag("test-card"))
        self.assertFalse(c.find_withtag("operator-cover"))
        p.sample_button.invoke()
        self.settle()
        self.assertTrue(c.find_withtag("operator-cover"))
        self.assertFalse(c.find_withtag("test-card"))
        ids=c.find_all()
        self.assertGreater(min(ids.index(i) for i in c.find_withtag("operator-cover")),
                           max(ids.index(i) for i in c.find_withtag("effect")))

    def test_visual_lease_contention_release_and_rearm(self):
        p=self.w.markup()
        self.settle()
        second=MarkupWindow(self.w)
        self.settle()
        p.listen.invoke()
        second.listen.invoke()
        self.assertTrue(p.board.listening)
        self.assertFalse(second.board.listening)
        self.assertIn("owns",second.status.get())
        p.hide()
        second.listen.invoke()
        self.assertTrue(second.board.listening)
        second.close()
        self.assertFalse(second.visual_lease._release)

    def test_one_corner_handle_rotates_and_resizes_without_an_anchor_rectangle(self):
        from aurora_avatar_markup import handles
        p=self.w.markup()
        self.settle()
        def point(x,y):
            return SimpleNamespace(x=x*p.pad.winfo_width()/1000,y=y*p.pad.winfo_height()/1000)
        p.mode.set("Single L")
        p.tool_changed()
        p.begin(point(440,500))
        p.end(point(440,500))
        self.settle()
        mark=p.board.ink[-1]
        p.mode.set("Select / move")
        p.tool_changed()
        p.begin(point(*handles(mark,p._viewport())[0]))
        p.end(point(440,410))
        self.settle()
        self.assertEqual(p.selection.angle,90)
        self.assertEqual(p.selection.points,(440,500))
        self.assertEqual(len(p.pad.find_withtag("handles")),2)
        self.assertGreater(p.selection.size,mark.size)
        p.undo()
        self.assertEqual(p.board.ink[-1],mark)

    def test_multiple_frames_and_arrows_dynamic_beneath_privacy_cover(self):
        from aurora_avatar_markup import ARROWS
        p=self.w.markup()
        self.settle()
        p.board.draw("brackets",(125,220,420,500),color="Sky",motion="breathe",tint=True,padding=15)
        p.board.draw("corners",(620,130,790,790),color="Rainbow",motion="flash",tint=True,padding=9)
        for name in ARROWS:
            p.board.draw(name,(40,650,780,390),width=4)
        p.board.draw("blackout",(300,200,780,560))
        p.render()
        self.settle()
        self.assertTrue(p.timer)
        c=p.pad
        ids=c.find_all()
        self.assertGreater(ids.index(c.find_withtag("operator-cover")[0]),ids.index(c.find_withtag("effect")[-1]))
        p.reduce_toggle.invoke()
        self.settle()
        self.assertIsNone(p.timer)
