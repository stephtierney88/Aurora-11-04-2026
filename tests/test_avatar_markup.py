"""Offline presentation tests. No provider, real input or desktop capture."""
from types import SimpleNamespace
import os
import tkinter as tk
from tkinter import ttk
import time
import unittest
from unittest.mock import patch

from aurora_avatar_markup import (CueMailbox, FACES, LOOKS, MarkupBoard, parse_cue, snap)
from aurora_avatar_markup_panel import MarkupWindow, TOOLS
from aurora_avatar_markup_view import _configure_owned, _primary_rect, _Windows, REQUIRED, ScreenLayer
from aurora_command_contracts import validate_command_arguments


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.now=100.
        self.sender=CueMailbox(clock=lambda:self.now)
        self.board=MarkupBoard(clock=lambda:self.now,wall=lambda:self.now)
        self.addCleanup(self.board.close)

    def offer(self,*args):
        self.now+=.1
        self.sender.offer(list(args))
        return self.board.consume(self.sender.snapshot())

    def arm(self):
        self.board.arm(self.sender.snapshot())

    def test_closed_arg_schema_and_command_preflight(self):
        for bad in ([],["id","exec"],["id","look","nan"],["id","pin",True,0],
                    ["id","pin",-1,0],["id","pin",10,1001],["id","face_set","run.exe"],
                    ["id","line",0,0,0,0],["id","corners",5,5,8,5],
                    ["id","whiteout",1,2,3,4],["id","blackout",1,2,3,4],
                    ["id","pen",1,1,4,4],["id","show_overlay"],["id","hide_overlay"]):
            with self.subTest(action=bad), self.assertRaises(ValueError):
                validate_command_arguments("VISUAL_CUE",bad)
        for name,degree in LOOKS.items():
            self.assertEqual(parse_cue(["id","look_"+name]),("id","look",(degree,)))
        validate_command_arguments("VISUAL_CUE",["id","look","-45"])
        self.assertEqual(parse_cue(["id","look","-45"])[2],(315,))

    def test_duplicate_and_changed_id_do_not_extend_lifetime(self):
        self.arm()
        self.assertEqual(self.offer("a","reticle",500,500),1)
        mark,=self.board.marks()
        self.now+=4
        duplicate=self.sender.offer(["a","reticle",500,500])
        self.assertTrue(duplicate["duplicate"])
        self.assertFalse(duplicate["display_confirmed"])
        self.assertEqual(self.board.consume(self.sender.snapshot()),0)
        self.assertEqual(self.board.marks(),(mark,))
        with self.assertRaises(ValueError):
            self.sender.offer(["a","pin",500,500])
        self.now+=1.1
        self.assertFalse(self.board.marks())

    def test_owner_layers_erase_undo_and_cover_priority(self):
        self.board.draw("blackout",(600,500,100,200))
        self.board.draw("whiteout",(100,100,250,400))
        self.board.draw("reticle",(350,350))
        self.arm()
        self.offer("a","arrow",10,10,800,800)
        self.offer("b","spotlight",400,400)
        self.assertEqual([m.tool for m in self.board.marks()][-2:],["blackout","whiteout"])
        self.offer("c","undo")
        self.assertEqual(len(self.board.suggestions),1)
        self.offer("d","erase")
        self.assertEqual(len(self.board.marks()),3)
        self.board.draw("erase",(190,270))
        self.assertEqual(len(self.board.marks()),2)
        self.board.undo()
        self.assertEqual(len(self.board.marks()),3)
        self.board.clear()
        self.assertFalse(self.board.marks())
        self.board.undo()
        self.assertEqual(len(self.board.marks()),3)
        self.assertFalse(self.board.listening)

    def test_older_exports_and_runtime_restarts_do_not_replay(self):
        self.offer("before","pin",11,11)
        self.arm()
        self.assertEqual(self.board.consume(self.sender.snapshot()),0)
        stale=self.sender.snapshot()
        self.assertEqual(self.offer("active","pin",12,12),1)
        with self.assertRaises(ValueError):
            self.board.consume(stale)
        self.assertFalse(self.board.listening)
        self.assertFalse(self.board.marks())
        self.arm()
        with self.assertRaises(ValueError):
            self.board.consume(CueMailbox().snapshot())
        self.assertFalse(self.board.listening)

    def test_role_motion_manual_drag_hide_and_expiry(self):
        board=self.board
        board.show_character(True)
        self.arm()
        self.offer("first","look_upright")
        self.offer("face","face_set","wink")
        self.assertEqual((board.expression_now().face,board.expression_now().gaze),("wink",45))
        board.local_command("point",150)
        self.assertTrue(board.expression_now().pointing)
        board.dragging=True
        self.assertEqual(self.offer("later","look","right"),0)
        board.dragging=False
        board.show_character(False)
        self.assertEqual(self.offer("hidden","face_set","sleepy"),0)
        self.assertFalse(board.visible)
        board.show_character(True)
        self.offer("face-2","face_set","surprised")
        self.now+=6
        self.assertEqual(board.expression_now().face,"happy")

    def test_delivery_gap_or_malformed_export_revokes_no_user_changes(self):
        self.board.draw("box",(0,0,1000,1000))
        self.arm()
        for n in range(20):
            self.sender.offer([str(n),"pin",n,4])
        with self.assertRaises(ValueError):
            self.board.consume(self.sender.snapshot())
        self.assertFalse(self.board.listening)
        self.assertEqual(len(self.board.marks()),1)
        self.arm()
        tampered=self.sender.snapshot()
        tampered["cues"][0]["args"]=["id","blackout",0,0,1000,1000]
        with self.assertRaises(ValueError):
            self.board.consume(tampered)
        self.assertFalse(self.board.listening)
        self.assertEqual(len(self.board.marks()),1)

    def test_snap_pen_eraser_and_undo_depth(self):
        self.assertEqual(snap(98,901,25),(100,900))
        self.board.draw("pen",(12,13,21,29,100,112),grid=10)
        self.assertEqual(self.board.marks()[0].points,(10,10,20,30,100,110))
        self.assertTrue(self.board.draw("erase",(60,70)))
        with self.assertRaises(ValueError):
            self.board.draw("pen",(12,13)*513)
        for n in range(96):
            self.board.draw("pin",(n,100))
        with self.assertRaises(ValueError):
            self.board.draw("pin",(98,100))
        self.assertEqual(sum(self.board.undo() for _ in range(40)),32)

    def test_native_projection_refuses_foreign_or_unconfirmed_styles(self):
        flags=[]
        api=SimpleNamespace(owner=lambda h:99,style=lambda h:0,set_style=lambda h,v:flags.append(v),
                            key=lambda h:self.fail("No projection should be armed"))
        for handle,parent,pid in ((0,14,99),(14,14,99),(11,14,21)):
            with self.assertRaises(OSError):
                _configure_owned(handle,parent,api,pid)
        self.assertFalse(flags)
        with self.assertRaises(OSError):
            _configure_owned(11,14,api,99)
        self.assertEqual(flags,[REQUIRED])


class ProjectionTests(unittest.TestCase):
    """Synthetic mixed layouts and effective DPI, with no display changes."""
    def layer(self, size=(1920,1080), dpi=144):
        w,h=size
        rect=(0,0,w,h)
        layout=((10,True,rect),(11,False,(-1600,-120,0,780)))
        layer=ScreenLayer.__new__(ScreenLayer)
        layer.controller=30;layer.wrapper=40
        layer.owner=SimpleNamespace(wrapper=30,winfo_ismapped=lambda:True,
            winfo_screenwidth=lambda:w,winfo_screenheight=lambda:h)
        layer.window=SimpleNamespace(wrapper=40,winfo_ismapped=lambda:True)
        layer.canvas=SimpleNamespace(wrapper=40,winfo_width=lambda:w,winfo_height=lambda:h,winfo_id=lambda:42)
        layer.api=SimpleNamespace(root=lambda win:win.wrapper,owner=lambda handle:os.getpid(),
            style=lambda handle:REQUIRED,keyed=lambda handle:True,displays=lambda:layout,
            dpi=lambda handle:dpi,client_rect=lambda handle:rect)
        layer.rect=_primary_rect(layer.owner,layout)
        layer.dpi=dpi
        layer.displays=layout
        return layer

    def test_primary_mapping_and_effective_scaling(self):
        for size in ((1280,720),(3840,2160),(1080,1920),(1365,768)):
            for dpi in (96,120,144,192,None):
                with self.subTest(size=size,dpi=dpi):
                    layer=self.layer(size,dpi)
                    layer.verify()
                    layer.api.dpi=lambda handle:108
                    with self.assertRaises(OSError):layer.verify()

    def test_primary_mismatch_and_ambiguous_topology_fail_closed(self):
        layer=self.layer()
        for displays in ((),((1,False,layer.rect),),((1,True,layer.rect),(2,True,layer.rect)),
                         ((1,True,(0,0,1280,720)),),((1,True,(-1,0,1919,1080)),)):
            with self.assertRaises(OSError):_primary_rect(layer.owner,displays)

    def test_foreign_wrapper_and_controller_or_mapping_loss_stop_preview(self):
        for callback,value in (
            ("owner",-1),("style",REQUIRED & ~0x20),("keyed",False),("displays",()),
            ("displays",((10,True,(0,0,1920,1080)),)),("client_rect",(20,0,1940,1080)),
        ):
            with self.subTest(callback=callback):
                layer=self.layer()
                setattr(layer.api,callback,lambda *args:value)
                with self.assertRaises(OSError):layer.verify()
        for member in ("owner","window","canvas"):
            layer=self.layer()
            getattr(layer,member).wrapper=50
            with self.assertRaises(OSError):layer.verify()
        layer=self.layer()
        layer.canvas.winfo_width=lambda:1800
        with self.assertRaises(OSError):layer.verify()
        layer=self.layer()
        layer.owner.winfo_ismapped=lambda:False
        with self.assertRaises(OSError):layer.verify()


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.root.withdraw()
        self.root.attributes("-alpha",0.)
        self.root.geometry("80x80+10+10")
        self.root.deiconify()
        self.addCleanup(self.root.destroy)
        self.errors=[]
        self.root.report_callback_exception=lambda kind,err,tb:self.errors.append((kind.__name__,str(err)))
        self.sender=CueMailbox()
        self.root.state_cache={"visual_cues":self.sender.snapshot()}
        self.layers=[]
        def layer_factory(owner):
            self.assertIs(owner,self.w)
            layer=SimpleNamespace(closed=False,frames=[],checks=[])
            layer.verify=lambda:layer.checks.append(True)
            layer.close=lambda:setattr(layer,"closed",True)
            layer.render=lambda board:layer.frames.append(board.marks())
            self.layers.append(layer)
            return layer
        with patch.object(MarkupWindow,"deiconify",lambda self:None):
            self.w=MarkupWindow(self.root,layer_factory=layer_factory)
        self.w.attributes("-alpha",0.)
        self.w.deiconify()
        self.addCleanup(self.w.close)
        self.settle()

    def settle(self):
        for _ in range(3):
            self.root.update()
        self.assertFalse(self.errors)

    def test_opt_in_projection_overlay_only_and_escape(self):
        w=self.w
        self.assertFalse(w.board.listening)
        self.assertFalse(self.layers)
        w.board.draw("whiteout",(200,200,300,300))
        w.show_button.invoke()
        self.assertEqual(len(self.layers),1)
        self.assertEqual(len(self.layers[0].frames[-1]),1)
        w.listen.invoke()
        w.toggle_size()
        self.settle()
        w.escape()
        self.assertTrue(self.layers[0].closed)
        self.assertFalse(w.board.listening)
        self.assertFalse(w.closed)
        self.assertEqual(len(w.board.marks()),1)
        w.escape()
        self.assertTrue(w.closed)
        self.assertFalse(w.board.ink)

    def test_every_tool_draws_and_all_expressions_stay_local(self):
        w=self.w
        for tool in TOOLS:
            w.mode.set(tool)
            w.tool_changed()
            w.begin(SimpleNamespace(x=15,y=10))
            w.move(SimpleNamespace(x=55,y=40))
            w.end(SimpleNamespace(x=75,y=65))
        self.assertFalse(self.layers)
        self.assertTrue(w.pad.find_withtag("ink"))
        w.tabs.select(w.pets)
        self.settle()
        for character in ("Orbit","Pixel cat","Cinder owl"):
            w.character.set(character)
            for face in FACES:
                w.example.set(f"face_set({face})")
                w.try_command()
                self.assertEqual(w.board.expression.face,face)
            for verb in ("look_right","look_upright","look(81)","point(215)"):
                w.example.set(verb)
                w.try_command()
        self.assertTrue(w.mirror.find_withtag("ink"))
        self.assertEqual(w.board.expression.gaze,215)
        self.assertFalse(self.layers)

    def test_pixel_owl_local_animation_reduced_motion_and_undrawn_background(self):
        from aurora_avatar_pixel_owl import sprite, WIDTH, HEIGHT, PALETTE
        w=self.w
        w.character.set("Cinder owl")
        w.avatar_toggle.invoke()
        self.assertTrue(w.pad.find_withtag("cinder"))
        self.assertIsNotNone(w.timer)
        frames=[sprite(w.board.expression_now(),n) for n in range(8)]
        self.assertGreater(len(set(frames)),4)
        for frame in frames:
            self.assertEqual(len(frame),HEIGHT)
            self.assertTrue(all(len(row)==WIDTH for row in frame))
            self.assertEqual(frame[0].strip(),"")
            self.assertTrue(set("".join(frame))<=set(PALETTE)|{" "})
        w.reduce_toggle.invoke()
        self.assertIsNone(w.timer)
        self.assertTrue(w.pad.find_withtag("cinder"))
        w.avatar_toggle.invoke()
        self.assertFalse(w.pad.find_withtag("cinder"))

    def test_stable_ink_survives_animation_and_covers_always_finish_on_top(self):
        from aurora_avatar_markup import Ink
        from aurora_avatar_markup_view import paint
        now=[0.]
        board=MarkupBoard(clock=lambda:now[0])
        board.draw('pen',(0,0,40,60,600,400,900,940))
        board.draw('blink_line',(10,90,1000,100))
        board.draw('whiteout',(200,200,720,700))
        board.draw('blackout',(230,230,740,725))
        board.character='Cinder owl';board.show_character(True)
        c=self.w.pad
        paint(c,board,guide=50)
        fixed=[item for item in c.find_withtag('ink') if 'foreground' not in c.gettags(item)]
        covers=c.find_withtag("operator-cover")
        self.assertEqual(len(covers),2)
        self.assertEqual(c.find_all()[-2:],covers)
        self.assertEqual(c.itemcget('pulse-on','state'),'normal')
        now[0]=.6
        pending=Ink(0,'arrow',(0,0,550,500),'Mint',4)
        paint(c,board,guide=50,pending=pending)
        self.assertEqual(fixed,[item for item in c.find_withtag('ink') if 'foreground' not in c.gettags(item)])
        self.assertEqual(c.find_all()[-2:],covers)
        self.assertEqual(c.itemcget('pulse-on','state'),'hidden')
        self.assertEqual(c.itemcget('pulse-off','state'),'normal')
        board.reduced=True
        paint(c,board,guide=50)
        self.assertEqual(c.itemcget('pulse-on','state'),'normal')
        self.assertEqual(c.itemcget('pulse-off','state'),'hidden')
        before=c.find_all()
        now[0]=2.0
        paint(c,board,guide=50)
        self.assertEqual(c.find_all(),before)
        board.undo()
        paint(c,board,guide=50)
        self.assertEqual(len(c.find_withtag("operator-cover")),1)
        board.show_character(False);board.clear()
        paint(c,board)
        self.assertFalse(c.find_withtag("ink"))

    def test_canvas_resize_and_grid_redraw_have_no_stale_geometry(self):
        from aurora_avatar_markup_view import paint
        c=tk.Canvas(self.root,bd=0,highlightthickness=0)
        c.place(x=0,y=0,width=60,height=50)
        self.settle()
        board=MarkupBoard();board.draw('blackout',(0,0,500,500))
        paint(c,board,guide=100)
        self.assertEqual(c.coords('operator-cover'),[0.,0.,30.,25.])
        self.assertEqual(len(c.find_all()),19)
        c.place_configure(width=80,height=40)
        self.settle();paint(c,board)
        self.assertEqual(c.coords('operator-cover'),[0.,0.,40.,20.])
        self.assertEqual(len(c.find_all()),1)
        c.destroy()
        self.assertIsNone(c._aurora_frame)

    def test_owl_pixels_alpha_alignment_and_interpreter_lifetime(self):
        from aurora_avatar_markup import Expression
        from aurora_avatar_pixel_owl import _owl_image,draw_owl,sprite,PALETTE,WIDTH,HEIGHT
        c=tk.Canvas(self.root)
        names=set(self.root.tk.call('image','names'))
        pose=Expression(face='wink',gaze=35,pointing=True)
        image=_owl_image(c,pose,3,2)
        self.assertEqual((image.width(),image.height()),(2*WIDTH,2*HEIGHT))
        for y,row in enumerate(sprite(pose,3)):
            for x,key in enumerate(row):
                self.assertEqual(image.transparency_get(x*2,y*2),key==' ')
                if key!=' ':
                    self.assertEqual(image.get(x*2+1,y*2+1),tuple(bytes.fromhex(PALETTE[key][1:])))
        self.assertIs(_owl_image(c,pose,11,2),image)
        draw_owl(c,180,140,1,pose,3)
        self.assertEqual(c.bbox('cinder'),(180-WIDTH,140-HEIGHT,180+WIDTH,140+HEIGHT))
        c.delete('ink')
        del image
        for n in range(24):
            _owl_image(c,Expression(gaze=n),n,1+n%9)
            self.assertLessEqual(len(c._cinder_images),8)
            self.assertLessEqual(sum(WIDTH*HEIGHT*k[2]**2 for k in c._cinder_images),1024*1024)
        draw_owl(c,180,140,15,pose,5)
        self.assertGreater(len(c.find_withtag('cinder')),1)
        c.destroy()
        self.assertFalse(c._cinder_images)
        self.assertFalse(set(self.root.tk.call('image','names'))-names)

    def test_projection_failure_keeps_pad_and_retires_listening(self):
        w=self.w
        w.listen.invoke()
        w.show()
        def lost(board):
            raise OSError("Lost click-through")
        w.layer.render=lost
        w.render()
        self.assertTrue(self.layers[0].closed)
        self.assertFalse(w.board.listening)
        self.assertIsNone(w.layer)
        self.assertIn("Lost click-through",w.status.get())

    def test_slow_paint_at_expiry_does_not_strand_a_temporary_mark_or_face(self):
        w=self.w
        clock=[1.];wall=[100.]
        w.board=MarkupBoard(clock=lambda:clock[0],wall=lambda:wall[0])
        w.board.show_character(True)
        sender=CueMailbox(clock=lambda:wall[0])
        w.board.arm(sender.snapshot())
        wall[0]+=.01
        sender.offer(["mark","reticle",250,300])
        sender.offer(["face","face_set","wink"])
        self.assertEqual(w.board.consume(sender.snapshot()),2)
        w.show()
        layer=w.layer
        frames=[]
        def slow(board):
            frames.append((len(board.marks()),board.expression_now().face))
            if len(frames)==1:clock[0]+=5.1
        layer.render=slow
        w.render()
        self.assertEqual(frames,[(1,"wink")])
        time.sleep(.02)
        self.settle()
        self.assertEqual(frames[-1],(0,"happy"))
        self.assertFalse(w.board.suggestions)

    def test_escape_from_owned_controls_and_compact_mode_never_erases_local_ink(self):
        w=self.w
        w.board.draw("line",(25,25,200,200))
        for widget in (w.command,w.pad,w.tool_choice,w.hide_button):
            w.tabs.select(w.pets if widget is w.command else w.page)
            if widget is w.hide_button:w.toggle_size()
            w.listen.invoke()
            w.show()
            self.settle()
            widget.focus_set()
            self.settle()
            if w.focus_get() is not widget:
                self.skipTest("Tk did not grant focus to the owned test widget.")
            widget.event_generate("<Escape>")
            self.settle()
            self.assertFalse(w.closed or w.layer or w.board.listening)
            self.assertEqual(len(w.board.ink),1)

    def test_static_projection_validates_without_repainting_and_retires_on_loss(self):
        w=self.w
        w.board.draw("blackout",(100,100,300,300))
        w.listen.invoke()
        with patch("aurora_avatar_markup_panel.LAYER_CHECK_MS",35):
            w.show()
            self.settle()
            layer=w.layer;frames=len(layer.frames)
            self.assertIsNotNone(w.timer)
            time.sleep(.06)
            self.settle()
            self.assertTrue(layer.checks)
            self.assertEqual(len(layer.frames),frames)
            def lost():raise OSError("Display layout changed")
            layer.verify=lost
            time.sleep(.06)
            self.settle()
        self.assertTrue(layer.closed)
        self.assertIsNone(w.layer)
        self.assertFalse(w.cues.get() or w.board.listening)
        self.assertIsNone(w.timer)
        self.assertIn("Covers are off",w.status.get())
        self.assertEqual([m.tool for m in w.board.marks()],["blackout"])
        self.assertFalse(w.hide_button.instate(["!disabled"]))
        w.show()
        self.assertIsNot(layer,w.layer)
        self.assertFalse(w.board.listening)

    def test_hide_during_open_cannot_be_overridden_by_a_late_projection(self):
        w=self.w
        factory=w.factory
        def interleaved(owner):
            layer=factory(owner)
            w.escape()
            return layer
        w.factory=interleaved
        w.listen.invoke()
        w.show()
        self.assertTrue(self.layers[0].closed)
        self.assertFalse(self.layers[0].frames)
        self.assertFalse(w.cues.get() or w.board.listening)
        self.assertIsNone(w.layer)
        self.assertIsNone(w.timer)
        self.assertFalse(w.closed)
        w.factory=factory
        w.show()
        self.assertIs(w.layer,self.layers[-1])

    def test_hidden_controller_cannot_show_a_layer(self):
        self.w.withdraw()
        self.settle()
        self.w.show()
        self.assertFalse(self.layers)

    def test_failure_drawing_pad_cannot_strand_an_unwatched_projection(self):
        w=self.w
        w.listen.invoke()
        w.show()
        with patch("aurora_avatar_markup_panel.paint",side_effect=RuntimeError("pad fault")):
            with self.assertRaises(RuntimeError):w.render()
        self.assertTrue(self.layers[0].closed)
        self.assertIsNone(w.timer)
        self.assertIsNone(w.layer)
        self.assertFalse(w.board.listening)

    def test_compact_and_narrow_controls_and_map_shutdown(self):
        w=self.w
        for size in ("460x520","820x580"):
            w.geometry(size)
            self.settle()
            self.assertGreaterEqual(w.page.canvas.xview()[1],.99)
            self.assertLessEqual(w.fold.winfo_x()+w.fold.winfo_width(),w.hide_button.winfo_x())
        w.show()
        w.withdraw()
        self.settle()
        self.assertTrue(self.layers[0].closed)
        self.assertIsNone(w.layer)

    def test_safety_controls_fit_scaled_text_in_full_and_compact_modes(self):
        w=self.w
        style=ttk.Style(w)
        style.theme_use("clam")
        style.configure("SwitchPrepare.TButton",padding=(10,5))
        controls=(w.badge,w.show_button,w.fold,w.hide_button)
        for pixels in (14,18,22,28,36):
            style.configure("CompactHeader.TLabel",font=("Segoe UI Semibold",-pixels-2))
            style.configure("TButton",font=("Segoe UI",-pixels))
            for compact in (False,True):
                if w.compact!=compact:w.toggle_size()
                w.geometry("440x59" if compact else "420x520")
                for action in (w.show,w.hide):
                    action()
                    self.settle()
                    for widget in controls:
                        with self.subTest(pixels=pixels,compact=compact,text=widget.cget('text')):
                            self.assertTrue(widget.winfo_ismapped())
                            self.assertGreaterEqual(widget.winfo_width(),widget.winfo_reqwidth())
                            self.assertGreaterEqual(widget.winfo_height(),widget.winfo_reqheight())
                            self.assertLessEqual(widget.winfo_x()+widget.winfo_width(),w.safety.winfo_width())
                            self.assertLessEqual(widget.winfo_y()+widget.winfo_height(),w.safety.winfo_height())
                    self.assertLessEqual(w.safety.winfo_height()+20,w.winfo_height())
        w.show()
        def lost():raise OSError("Scale changed")
        w.layer.render=lost
        w.render()
        self.assertTrue(w.compact)
        self.assertEqual(w.badge.cget("text"),"Covers off")
        self.assertIsNone(w.layer)

    def test_single_timer_and_shutdown_when_active(self):
        w=self.w
        w.board.draw("blink_line",(1,1,50,50))
        w.render()
        old=w.timer
        self.assertIsNotNone(old)
        w.reduce_toggle.invoke()
        self.assertNotIn(old,self.root.tk.call("after","info"))
        self.assertIsNone(w.timer)
        w.listen.invoke()
        self.sender.offer(["x","look_right"])
        w.receive(self.sender.snapshot())
        self.assertFalse(w.board.visible)
        w.show()
        w.destroy()
        self.settle()
        self.assertTrue(self.layers[0].closed)
        self.assertTrue(w.board.closed)
        self.assertIsNone(w.timer)

    def offscreen_position(self, api):
        # Exercise only a miniature beyond the entire virtual desktop. Keep
        # monitor metadata, Tk sizing and native styles real. Never send input.
        layout=api.displays()
        x=min(-4400,min(rect[0] for _,_,rect in layout)-400)
        y=min(-3800,min(rect[1] for _,_,rect in layout)-300)
        if min(x,y)<-31000:self.skipTest("No safe bounded off-screen fixture position.")
        return x,y

    @unittest.skipUnless(os.name=="nt","Windows-only style test")
    def test_idle_controller_destroys_real_offscreen_window_on_lost_passthrough(self):
        x,y=self.offscreen_position(_Windows())
        w=self.w
        w.factory=ScreenLayer
        w.board.draw("blackout",(80,80,280,400))
        w.listen.invoke()
        with patch("aurora_avatar_markup_view._primary_rect",return_value=(x,y,x+160,y+100)):
            try:
                w.show()
                self.settle()
                layer=w.layer
                self.assertIsNotNone(layer)
                self.assertTrue(w.board.listening)
                self.assertEqual(layer.api.client_rect(layer.wrapper),(x,y,x+160,y+100))
                layer.api.set_style(layer.wrapper,layer.api.style(layer.wrapper)&~0x20)
                until=time.monotonic()+1.5
                while w.layer and time.monotonic()<until:
                    self.root.update()
                    time.sleep(.005)
                self.assertIsNone(w.layer)
                self.assertFalse(layer.window.winfo_exists())
                self.assertFalse(w.board.listening)
                self.assertIsNone(w.timer)
                self.assertEqual(len(w.board.ink),1)
                self.assertEqual(w.badge.cget("text"),"Covers off")
                self.assertFalse(self.errors)
            finally:
                w.hide()

    @unittest.skipUnless(os.name=="nt","Windows-only style test")
    def test_offscreen_window_flags_for_opaque_and_clear_ink(self):
        api=_Windows()
        x,y=self.offscreen_position(api)
        from ctypes import wintypes as wt
        import ctypes
        api.user.WindowFromPoint.argtypes=(wt.POINT,)
        api.user.WindowFromPoint.restype=wt.HWND
        underneath=tk.Toplevel(self.root)
        self.addCleanup(underneath.destroy)
        underneath.withdraw()
        underneath.overrideredirect(True)
        underneath.geometry(f"160x100+{x}+{y}")
        underneath.deiconify()
        self.settle()
        lower=api.root(underneath)
        self.assertEqual(api.owner(lower),os.getpid())
        self.assertEqual(api.client_rect(lower),(x,y,x+160,y+100))
        def hits():
            self.settle()
            windows=[]
            for dx in (20,140):
                child=api.user.WindowFromPoint(wt.POINT(x+dx,y+42))
                self.assertEqual(api.owner(child),os.getpid())
                windows.append(api.user.GetAncestor(child,2))
            return windows
        self.assertEqual(hits(),[lower,lower])
        with patch("aurora_avatar_markup_view._primary_rect",return_value=(x,y,x+160,y+100)):
            layer=ScreenLayer(self.root)
            try:
                self.assertLess(layer.window.winfo_rootx()+layer.window.winfo_width(),0)
                self.w.board.draw("blackout",(0,0,500,1000))
                layer.render(self.w.board)
                layer.verify()
                self.assertTrue(layer.canvas.find_withtag("ink"))
                self.assertEqual(layer.api.style(layer.wrapper)&REQUIRED,REQUIRED)
                self.assertTrue(layer.api.keyed(layer.wrapper))
                # The first point is inside solid ink, the second is color-keyed.
                # Prove the oracle can detect a bad surface before trusting the pass.
                self.assertEqual(hits(),[lower,lower])
                layer.api.set_style(layer.wrapper,layer.api.style(layer.wrapper)&~0x20)
                self.assertEqual(hits(),[layer.wrapper,lower])
                with self.assertRaisesRegex(OSError,"click-through"):layer.verify()
            finally:
                layer.close()
            self.assertFalse(layer.window.winfo_exists())
            self.assertEqual(hits(),[lower,lower])
