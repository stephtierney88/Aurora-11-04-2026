"""No desktop. Verify geometry, revision ownership, expiry, aliases and actual pixels."""
import unittest

from PIL import ImageChops

from aurora_avatar_effects import STYLES, location
from aurora_avatar_ink import corner_geometry
from aurora_avatar_markup import (ARROWS, CueMailbox, MarkupBoard, dragged,
                                  handles, parse_cue)
from aurora_avatar_raster import render_overlay, test_card as make_card
from aurora_command_contracts import validate_command_arguments
from aurora_little_buddy import Rehearsal


class EffectTests(unittest.TestCase):
    def setUp(self):
        self.now=200.
        self.clock=lambda:self.now
        self.board=MarkupBoard(clock=self.clock,wall=self.clock)
        self.addCleanup(self.board.close)
        self.sender=CueMailbox(clock=self.clock)
        self.board.arm(self.sender.snapshot())

    def offer(self,*args):
        self.now+=.05
        self.sender.offer(args)
        return self.board.consume(self.sender.snapshot())

    def test_all_poses_render_individually_without_input_or_artwork(self):
        signatures=set()
        for tool,styles in STYLES.items():
            for style in styles:
                with self.subTest(tool=tool,style=style):
                    self.board.clear()
                    self.board.local_command(tool,500,500,style,"Sky",72,64,4,0)
                    frame=render_overlay(self.board,(600,340))
                    self.assertIsNotNone(frame.getbbox())
                    self.assertEqual(frame.mode,"RGBA")
                    self.assertEqual(frame.getpixel((0,0))[3],0)
                    signatures.add(frame.tobytes())
        self.assertEqual(len(signatures),sum(map(len,STYLES.values())))
        self.assertGreaterEqual(len(signatures),27)

    def test_dot_paths_stay_in_sync_across_refresh_rates_reduction_and_slide(self):
        from aurora_avatar_effects import trace_point
        for style in ("dot","trail","comet","arc","sweep"):
            key='dot-'+style
            self.assertEqual(self.offer(key,'pulse',250,500,style,'Sky',48,84,4,-90,750,500),1)
            mark=self.board.suggestions[-1]
            t=self.now
            self.assertEqual(location(mark,t,False),(250,500))
            self.assertEqual(location(mark,t+.01,True),(750,500))
            self.assertEqual(location(mark,t+3,False),(750,500))
            mid=location(mark,t+.8,False)
            self.assertAlmostEqual(mid[0],500)
            self.assertAlmostEqual(mid[1],500-(320/.72*(2**.5-1) if style in ('arc','sweep') else 0),places=6)
            for i in range(50):location(mark,t+3*i/50,False)
            self.assertEqual(location(mark,t+.8,False),mid)
            self.assertTrue(self.sender.offer([key,'pulse',250,500,style,'Sky',48,84,4,-90,750,500])['duplicate'])
            start=location(mark,self.now+.05,False)
            self.assertEqual(self.offer(key+'turn','slide',key+'@1',640,360,1050),1)
            moved=self.board.suggestions[-1]
            self.assertEqual(moved.expires,mark.expires)
            self.assertEqual(location(moved,self.now,False),start)
            self.assertEqual(self.offer(key+'old','slide',key+'@1',10,15,1050),0)
            self.assertEqual(self.offer(key+'end','dismiss',key+'@2'),1)
        self.assertFalse(self.board.marks())

    def test_curve_at_edges_stationary_end_and_comet_fade(self):
        from aurora_avatar_effects import trace_point
        from dataclasses import replace
        self.offer("comet","pulse",120,250,"comet","Sky",48,90,4,0,835,645)
        mark=self.board.suggestions[-1]
        for xy in [(0,0,1000,1000),(0,100,998,125),(250,1000,999,990),(111,818,348,42),(55,95,55,95)]:
            for angle in (0,10,80,180,250,359):
                curve=replace(mark,points=xy,effect=replace(mark.effect,style="sweep",angle=angle))
                for i in range(41):
                    self.assertTrue(all(-1e-6<=v<=1000.000001 for v in trace_point(curve,i/40)))
        self.now+=1.4
        moving=render_overlay(self.board,(640,360)).getbbox()
        self.now+=1.6
        after=render_overlay(self.board,(640,360)).getbbox()
        self.assertGreater(moving[2]-moving[0],after[2]-after[0]+20)
        self.now+=4
        self.assertIsNone(render_overlay(self.board,(640,360)).getbbox())

    def test_independent_arms_angles_and_edits(self):
        self.offer("nw","corner",125,250,0,48)
        self.offer("se","corner",850,875,180,72)
        a,b=self.board.suggestions
        self.assertEqual(corner_geometry(a,1000,1000,1),(((173,250,125,250,125,298),),()))
        self.assertEqual(corner_geometry(b,1000,1000,1)[0][0],(778,875,850,875,850,803))
        self.offer("tilt","revise","nw",1,'{"angle":45,"size":90,"motion":"breathe","color":"Rainbow"}')
        tilted,other=self.board.suggestions
        self.assertEqual(other,b)
        self.assertEqual((tilted.angle,tilted.size,tilted.motion,tilted.color),(45,90,"breathe","Rainbow"))
        self.assertEqual(tilted.expires,a.expires)
        self.assertEqual(self.offer("bad","revise","nw",2,'{"fill":"Sky"}'),0)

    def test_two_opposed_or_four_separate_corners_leave_target_clear(self):
        for kind, count in (("brackets",2),("corners",4)):
            self.board.clear()
            self.board.draw(kind,(200,200,800,800),color="#99CCFF",padding=14,width=2)
            marks,box=corner_geometry(self.board.ink[0],1000,1000,1)
            self.assertEqual(len(marks),count)
            self.assertEqual(box,(186,186,814,186,814,814,186,814))
            self.assertEqual(marks[0][2:4],(186,186))
            self.assertEqual(marks[1][2:4],(814,814))
            view=render_overlay(self.board,(1280,720))
            self.assertEqual(view.getpixel((640,360))[3],0)
            self.assertEqual(view.getpixel((640,130))[3],0)
            self.assertEqual(view.getpixel((242,130))[3],255)
            self.assertEqual(view.getpixel((1038,590))[3],255)
            self.assertEqual(view.getpixel((1038,130))[3],255 if count==4 else 0)

    def test_pulse_does_not_clear_the_corners_and_freezes_with_reduced_motion(self):
        self.offer("frame","shape",'{"kind":"brackets","points":[200,200,800,800],"motion":"flash","opacity":12}')
        def frame():
            return render_overlay(self.board,(400,240))
        before=frame()
        self.assertTrue(before.getbbox())
        self.now+=.75
        after=frame()
        self.assertTrue(after.getbbox())
        self.assertEqual(before.getpixel((200,120))[3],0)
        self.assertEqual(after.getpixel((200,120))[3],32)
        self.board.reduced=True
        steady=frame()
        self.now+=.65
        self.assertEqual(frame().tobytes(),steady.tobytes())

    def test_stick_filled_dashed_curved_and_two_tip_arrows_are_distinct(self):
        outcomes=set()
        for tool in ARROWS:
            self.offer("create-"+tool,tool,220,230,680,710,"#99ccff",4)
            img=render_overlay(self.board,(500,400))
            self.assertTrue(img.getbbox())
            self.assertGreater(img.getpixel((340,284))[3],0)
            outcomes.add(img.tobytes())
            self.offer("move-"+tool,"revise","create-"+tool,1,'{"points":[680,710,110,280]}')
            self.assertNotEqual(render_overlay(self.board,(500,400)).tobytes(),img.tobytes())
            self.offer("erase-"+tool,"erase")
        self.assertEqual(len(outcomes),len(ARROWS))

    def test_invalid_or_excessive_properties_fail_before_dispatch(self):
        for bad in (["frost",1,2,3,4],["blur",1,2,3,4],["shape",'{"kind":"blackout","points":[1,2,3,4]}'],
                    ["glove",2,3,"thumb","red"],["glove",2,3,"thumb","Sky",500],
                    ["pointer",1,2,"arrow","Sky",32,99,4,0,1],["pulse",2,3,"glow"],
                    ["pointer",1,2,"arrow","Sky",32,100,0],["cloud",2,3,"mist","#010203"],
                    ["cloud",2,3,"spray","red",True],["glove",True,3],
                    ["shape",'{"kind":"box","points":[1,2,3,4],"color":"#fff"}'],
                    ["shape",'{"kind":"box","points":[1,2,3,4],"outline":false}'],
                    ["shape",'{"kind":"ellipse","points":[1,2,3,4],"opacity":100}'],
                    ["shape",'{"kind":"box","points":[1,2,3,4],"file":"C:/foo"}'],
                    ["revise","a",1,'{"size":42,"size":30}'],["revise","t",0,'{"width":3}'],
                    ["revise","a",1,'{"style":"run.exe"}'],["revise","x",2,'{"expires":999}'],
                    ["revise","a",1,'{"points":[false,1]}'],["dismiss","x",1],["dismiss","db/one"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_command_arguments("VISUAL_CUE",["id",*bad])
        self.assertEqual(parse_cue(["id","glove",11,44])[2],(11,44,"stick","Sky",48,72,4,0))

    def test_multiple_live_effects_revision_only_matches_live_target(self):
        self.board.draw("blackout",(0,0,400,400))
        self.board.draw("ellipse",(440,440,610,690))
        prior=self.board.ink
        self.offer("hand","glove",750,320,"wave")
        self.offer("guide","shape",'{"kind":"box","points":[120,130,320,310],"color":"#99ccff"}')
        self.offer("sky","cloud",200,210,"glow","Rainbow")
        self.assertEqual(self.board.marks()[-1],prior[0])
        hand,box,cloud=self.board.suggestions
        self.assertEqual(self.offer("patch","revise","guide",1,'{"points":[10,12,100,208],"fill":"#CCFF00","opacity":12}'),1)
        replacement=self.board.suggestions[1]
        self.assertEqual((replacement.revision, replacement.color, replacement.fill, replacement.opacity),
                         (2,"#99CCFF","#CCFF00",12))
        self.assertEqual((replacement.expires,replacement.key),(box.expires,box.key))
        self.assertEqual(self.offer("late","revise","guide",1,'{"color":"Mint"}'),0)
        self.assertEqual(self.offer("wrong","revise","guide",2,'{"size":50}'),0)
        self.assertEqual(self.offer("badtype","revise","hand",1,'{"style":"spray"}'),0)
        self.assertEqual(self.offer("no","revise",str(prior[0].key),1,'{"points":[3,4,100,100]}'),0)
        self.assertEqual(self.board.suggestions,(hand,replacement,cloud))
        self.offer("newhand","revise","hand",1,'{"points":[100,100],"style":"tap","color":"Rainbow"}')
        self.assertEqual(self.board.suggestions[0].effect.style,"tap")
        self.offer("retire","dismiss","sky")
        self.assertEqual([m.cue_id for m in self.board.suggestions],["hand","guide"])
        self.assertEqual(self.offer("restore","revise","sky",1,'{"size":30}'),0)
        self.now+=5.1
        self.assertEqual(self.offer("old","revise","guide",2,'{"color":"Gold"}'),0)
        self.assertFalse(self.board.suggestions)
        self.assertEqual(self.board.ink,prior)

    def test_duplicate_semantic_shape_does_not_replay_or_extend_lifetime(self):
        self.offer("id","shape",'{"kind":"box","points":[30,20,50,100],"fill":"#ccaa33"}')
        before=self.board.suggestions[0]
        self.now+=4.1
        duplicate=self.sender.offer(["id","shape",'{"points":[30,20,50,100],"fill":"#CCAA33","kind":"box"}'])
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(self.board.consume(self.sender.snapshot()),0)
        self.assertIs(before,self.board.suggestions[0])
        with self.assertRaises(ValueError):
            self.sender.offer(["id","shape",'{"kind":"box","points":[10,20,50,100]}'])
        self.now+=1
        self.assertFalse(self.board.marks())

    def test_erasing_at_current_motion_point_preserves_other_marks(self):
        self.offer("traveler","cloud",80,80,"mist","Sky",50,70,4,0,850,850)
        self.offer("second","pulse",240,240)
        mark=self.board.suggestions[0]
        self.now+=.75
        pos=location(mark,self.now,False)
        self.assertAlmostEqual(pos[0],465)
        self.assertFalse(self.board.draw("erase",(80,80)))
        self.assertTrue(self.board.draw("erase",tuple(map(round,pos))))
        self.assertEqual(self.board.suggestions[0].cue_id,"second")
        self.assertEqual(location(mark,self.now,True),(850,850))

    def test_pointer_budget_and_cover_order(self):
        for i in range(8):
            self.board.draw("pulse",(50+i*100,420))
            self.offer(f"mark-{i}","cloud",80+i*100,440)
        with self.assertRaises(ValueError):self.board.draw("pointer",(50,70))
        self.board.draw("whiteout",(0,0,1000,1000))
        image=render_overlay(self.board,(360,202))
        self.assertEqual(image.getextrema(),((255,255),)*4)
        self.offer("ninth","reticle",0,0)
        self.assertEqual(len(self.board.suggestions),8)
        self.assertEqual(self.board.suggestions[0].cue_id,"mark-1")
        self.offer("remove","erase")
        self.assertEqual(len(self.board.marks()),9)

    def test_reduced_motion_freezes_rainbow_travel_and_sprites(self):
        self.board.local_command("cloud",20,200,"fireflies","Rainbow",80,100,6,40,600,500)
        self.board.visible=True
        self.board.character="Cinder owl"
        def frame():
            self.now+=.34
            return render_overlay(self.board,(640,340)).tobytes()
        self.assertNotEqual(frame(),frame())
        self.board.reduced=True
        self.assertEqual(frame(),frame())

    def test_local_move_resize_restyle_and_undo_never_replaces_a_newer_edit(self):
        self.board.draw("box",(240,160,450,600))
        original=self.board.pick(300,300)
        self.assertEqual(len(handles(original)),4)
        self.assertEqual(dragged(original,(240,160),(240,160)),original)
        moved=dragged(original,(300,300),(900,900))
        self.assertEqual(moved.points,(790,560,1000,1000))
        self.board.edit(original,moved)
        with self.assertRaises(ValueError):self.board.edit(original,moved)
        resized=dragged(moved,(790,560),(220,320))
        self.assertEqual(resized.points,(220,320,1000,1000))
        self.board.edit(moved,resized)
        self.board.restyle(resized,dict(color="Sky",fill="Gold",opacity=12))
        self.assertEqual(self.board.ink[0].opacity,12)
        for prior in (resized,moved,original):
            self.assertTrue(self.board.undo())
            self.assertEqual(self.board.ink,(prior,))
        self.assertIsNone(self.board.pick(900,760))

    def test_gaussian_only_on_given_source_and_opaque_fallback(self):
        size=(540,300)
        source=make_card(*size)
        original=source.tobytes()
        self.board.draw("blur",(680,300,880,470),width=9)
        result=render_overlay(self.board,size,background=source)
        self.assertEqual(source.tobytes(),original)
        delta=ImageChops.difference(result.convert("RGB"),source.convert("RGB")).getbbox()
        self.assertIsNotNone(delta)
        self.assertTrue(367<=delta[0]<delta[2]<=476 and 90<=delta[1]<delta[3]<=141)
        no_source=render_overlay(self.board,size)
        self.assertEqual(no_source.crop((368,91,475,140)).getchannel("A").getextrema(),(255,255))
        self.assertEqual(no_source.getpixel((5,5))[3],0)

    def test_all_legacy_strokes_and_operator_covers_render_on_transparent_surface(self):
        self.board.draw("pen",(120,120,320,320,150,450))
        for tool in ("arrow","blink_line","line","underline","highlighter","brackets","corners","ellipse","box","highlight"):
            self.board.draw(tool,(620,710,80,410))
        for tool in ("pin","reticle","spotlight"):
            self.board.draw(tool,(40,60))
        for actor in ("Cinder owl","Orbit","Pixel cat"):
            self.board.character=actor
            self.board.visible=True
            self.board.local_command("point",25)
            self.assertTrue(render_overlay(self.board,(512,384)).getbbox())
        with self.assertRaises(ValueError):render_overlay(self.board,(80000,500))

    def test_ai_shape_fills_remain_translucent(self):
        self.offer("t","shape",'{"kind":"ellipse","points":[100,200,900,800],"outline":false,"fill":"#CCFF00","opacity":12}')
        self.assertEqual(render_overlay(self.board,(200,120)).getpixel((100,60)),(204,255,0,32))

    def test_scripted_revision_readback(self):
        demo=Rehearsal()
        self.addCleanup(demo.close)
        first=demo.step(dict(at=.1,id="hero",visual=["glove",240,450]))
        self.assertEqual(first["revisions"],{"hero":1})
        edit=demo.step(dict(at=.2,id="move",visual=["revise","hero",1,'{"points":[600,700]}']))
        self.assertEqual(edit["revisions"],{"hero":2})
        late=demo.step(dict(at=.3,id="late",visual=["revise","hero",1,'{"points":[300,450]}']))
        self.assertEqual((late["decision"],late["revisions"]),("skipped",{"hero":2}))
