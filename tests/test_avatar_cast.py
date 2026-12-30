"""Original local characters. Verify actual RGBA pixels, selection, cache and redraw boundaries."""
import tkinter as tk
import unittest
from unittest.mock import patch

from aurora_avatar_cast import SIZE, ROSTER, draw_cast, sprite
from aurora_avatar_markup import CHARACTERS, Expression, FACES, MarkupBoard, parse_cue
from aurora_avatar_markup_view import paint
from aurora_avatar_raster import render_overlay
from aurora_buddy_panel import BuddyWindow
from aurora_little_buddy import Rehearsal


class SpriteTests(unittest.TestCase):
    def test_every_sprite_has_transparent_margin_and_continuous_alignment(self):
        for name in ROSTER:
            with self.subTest(character=name):
                poses=[]
                for phase in range(8):
                    f=sprite(name,Expression('happy',0,False),phase)
                    self.assertEqual((f.mode,f.size),('RGBA',SIZE))
                    alphas=set(f.getchannel('A').getdata())
                    if name=='Prism phantom':
                        self.assertGreater(len(alphas),64)
                        self.assertTrue({0,255}.issubset(alphas))
                    else:self.assertEqual(alphas,{0,255})
                    poses.append(f)
                self.assertGreaterEqual(len({f.tobytes() for f in poses}),5)
                self.assertEqual(poses[0].tobytes(),sprite(name,Expression(),8).tobytes())
                for a,b in zip(poses,poses[1:]+[poses[0]]):
                    self.assertLessEqual(max(abs(x-y)for x,y in zip(a.getbbox(),b.getbbox())),7)
                for i,face in enumerate(FACES):
                    for j in range(8):
                        frame=sprite(name,Expression(face,j*45,True),(i+j)%8)
                        left,top,right,bottom=frame.getbbox()
                        self.assertTrue(0<left<right<SIZE[0] and 0<top<bottom<SIZE[1],
                                        (face,j,(left,top,right,bottom)))
                        self.assertGreater(frame.getchannel('A').histogram()[255],1000)

    def test_different_expressions_gaze_and_idle_frames_with_immutable_cache(self):
        shapes=[]
        for name in ROSTER:
            frames={s:sprite(name,Expression(s),0).tobytes() for s in FACES}
            self.assertNotEqual(frames['happy'],frames['love'],name)
            self.assertNotEqual(frames['happy'],frames['goofy'],name)
            self.assertNotEqual(frames['wink'],frames['sleepy'],name)
            self.assertNotEqual(frames['happy'],sprite(name,Expression('happy',180)).tobytes(),name)
            altered=sprite(name,Expression())
            altered.putpixel((0,0),(255,255,255,255))
            self.assertEqual(sprite(name,Expression()).getpixel((0,0))[3],0)
            shapes.append(frames['happy'])
        self.assertEqual(len(set(shapes)),len(ROSTER))
        with self.assertRaises(ValueError):sprite('other',Expression())

    def test_local_selection_never_grants_a_model_an_avatar_or_projection_switch(self):
        r=Rehearsal()
        self.addCleanup(r.close)
        self.assertEqual(r.board.character,'Cinder owl')
        self.assertEqual(MarkupBoard().character,'Orbit')
        for i,name in enumerate(CHARACTERS):
            with self.assertRaises(ValueError):parse_cue(['switch','character',name])
            v=r.step(dict(at=i,character=name))
            self.assertEqual(v['character'],name)
            self.assertFalse(v['display_confirmed'] or v['audio_confirmed'])
            for face in ('love','goofy','happy'):
                r.step(dict(at=i+.05,id=f'e{i}{face}',visual=['face_set',face]))
                self.assertEqual(r.board.expression_now().face,face)
                self.assertTrue(render_overlay(r.board,(360,240)).getbbox())
        with self.assertRaises(ValueError):r.step(dict(at=15,character='not an avatar'))
        with self.assertRaises(ValueError):r.step(dict(at=15,character=CHARACTERS[0],control='arm'))

    def test_drawn_cast_and_owned_covers_share_a_single_inert_surface(self):
        t=[0.]
        b=MarkupBoard(clock=lambda:t[0])
        self.addCleanup(b.close)
        b.show_character(True)
        b.place(500,500)
        b.draw('blackout',(450,400,550,600))
        for name in ROSTER:
            b.character=name
            b.reduced=True
            first=render_overlay(b,(600,400))
            self.assertEqual(first.getpixel((300,200)),(0,0,0,255))
            t[0]+=.21
            self.assertEqual(first.tobytes(),render_overlay(b,(600,400)).tobytes())
            b.reduced=False
            self.assertTrue(render_overlay(b,(600,400)).getbbox())
        b.clear()
        for corner in [(0,0),(1000,1000)]:
            b.place(*corner)
            self.assertIsNotNone(render_overlay(b,(320,180)).getbbox())


class CastWindowTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors=[]
        self.root.report_callback_exception=lambda kind,exc,tb:self.errors.append(str(exc))

    def test_user_switch_keeps_defaults_drafts_and_armed_states_independent(self):
        with patch('aurora_buddy_audio.WindowsVoice.start',side_effect=AssertionError('no audio')):
            win=BuddyWindow(self.root,standalone=True,feed=lambda:self.fail('no feed'))
            # Destroy just this Toplevel. The fixture owns its separate root cleanup.
            self.addCleanup(win.destroy)
            self.root.update()
            self.assertEqual(win.character.get(),'Cinder owl')
            self.assertEqual(tuple(win.character_choice['values']),CHARACTERS)
            win.draft='Keep my draft'
            pad=win.markup()
            self.root.update()
            self.assertEqual(pad.board.character,'Orbit')
            self.assertFalse(pad.board.visible or pad.board.listening or pad.layer)
            for name in ROSTER:
                win.character.set(name)
                win.character_choice.event_generate('<<ComboboxSelected>>')
                self.root.update()
                self.assertTrue(win.stage.find_withtag('buddy'))
                self.assertFalse(win.sound.get() or win.listen.get())
                self.assertEqual(pad.board.character,'Orbit')
                self.assertEqual(win.draft,'Keep my draft')
            pad.character.set('Signal smile')
            pad.show_face.set(True)
            pad.set_character()
            self.root.update()
            self.assertTrue(pad.pad.find_withtag('buddy'))
            self.assertIsNotNone(pad.timer)
            pad.reduce_toggle.invoke()
            self.root.update()
            self.assertIsNone(pad.timer)
            self.assertEqual(win.character.get(),ROSTER[-1])
            win.hide()
            self.assertIsNone(pad.layer)
            self.assertFalse(self.errors)

    def test_tk_image_cache_is_bounded_and_released_across_switches(self):
        canvas=tk.Canvas(self.root,width=600,height=400)
        canvas.pack()
        for i in range(40):
            canvas.delete('foreground')
            draw_cast(canvas,200,200,1 if i%6 else 5,ROSTER[i%len(ROSTER)],Expression('happy',i*5),i)
            self.assertLessEqual(len(canvas._buddy_images),8)
            self.assertLessEqual(sum(im.width()*im.height() for im in canvas._buddy_images.values()),1024**2)
            self.assertEqual(len(canvas.find_withtag('buddy')),1)
        canvas.destroy()
        self.assertFalse(canvas._buddy_images)
        self.assertFalse(self.errors)

    def test_movement_and_expression_edits_do_not_repaint_stable_ink(self):
        clock=[3.]
        b=MarkupBoard(clock=lambda:clock[0])
        self.addCleanup(b.close)
        b.character='Puppeteer'
        b.show_character(True)
        b.draw('brackets',(300,200,600,500))
        canvas=tk.Canvas(self.root,width=600,height=400)
        canvas.pack()
        paint(canvas,b)
        def local_ink():return [i for i in canvas.find_withtag('ink') if 'foreground' not in canvas.gettags(i)]
        stable=local_ink()
        self.assertTrue(stable)
        b.local_command('move','hop')
        for i in range(6):
            clock[0]+=.06
            if i==2:b.local_command('face_set','love')
            paint(canvas,b)
            self.assertEqual(stable,local_ink())
            self.assertEqual(len(canvas.find_withtag('buddy')),1)
