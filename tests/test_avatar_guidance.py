"""Smart arrows on synthetic targets. No window discovery, input or pixel capture."""
from dataclasses import replace
import math
import tkinter as tk
from types import SimpleNamespace
import unittest

from aurora_avatar_guidance import Aim,placement
from aurora_avatar_markup import Ink, MarkupBoard, dragged, parse_cue
from aurora_avatar_markup_panel import MarkupWindow
from aurora_avatar_markup_view import paint
from aurora_avatar_raster import render_overlay
from aurora_command_contracts import validate_command_arguments
from aurora_little_buddy import Rehearsal


def guide(points,**opts):
    return Ink(1,"smart_arrow",tuple(points),"Gold",6,aim=Aim(**opts))


class PlacementTests(unittest.TestCase):
    def test_every_edge_in_wide_tall_and_small_viewports_keeps_tail_and_wings_inside(self):
        for w,h in ((1280,720),(320,480),(900,270),(270,900),(4096,2160),(420,240)):
            for x in (0,12,220,498,782,987,1000):
                for y in (0,15,220,501,780,978,1000):
                    for width in (1,6,16):
                        item=replace(guide((x,y),gap=42),width=width)
                        out=placement(item,w,h)
                        self.assertIsNotNone(out,(w,h,x,y,width))
                        a,b,u,v=out.pixels
                        dist=math.hypot(u-a,v-b)
                        dx,dy=(a-u)/dist,(b-v)/dist
                        cx,cy=x*w/1000,y*h/1000
                        # Shaft and tip form a ray through the exact target.
                        self.assertAlmostEqual((cx-u)*dy,(cy-v)*dx,places=6)
                        self.assertLess((cx-u)*dx+(cy-v)*dy,0)
                        weight=max(1,round(width*max(.38,min(w/1280,h/720))))
                        pad=(weight+2)/2
                        tip=min(dist*.4,max(10.,weight*4.2))
                        for px,py in ((a,b),(u,v),(u+tip*(dx-.57*dy),v+tip*(dy+.57*dx)),
                                      (u+tip*(dx+.57*dy),v+tip*(dy-.57*dx))):
                            self.assertTrue(pad<px<w-pad and pad<py<h-pad,(item,out,w,h))

    def test_automatic_flips_and_explicit_shortens_or_omits(self):
        self.assertEqual(placement(guide((968,500)),1280,720).direction,0)
        self.assertEqual(placement(guide((12,500)),1280,720).direction,180)
        fixed=placement(guide((70,500),direction=0),1280,720)
        self.assertTrue(fixed.shortened)
        self.assertEqual(fixed.direction,0)
        self.assertIsNone(placement(guide((0,500),direction=0),1280,720))
        self.assertIsNone(placement(guide((0,0,1000,1000)),1280,720))
        self.assertIsNone(placement(guide((190,250)),2,1))

    def test_zero_requested_gap_at_all_four_corners_still_clears_the_stroke(self):
        for p in ((0,0),(0,1000),(1000,0),(1000,1000)):
            for w,h in ((300,175),(1280,720),(720,1360)):
                for weight in (1,7,16):
                    mark=replace(guide(p,gap=0),width=weight)
                    result=placement(mark,w,h)
                    self.assertIsNotNone(result)
                    self.assertIn(result.direction,(45,135,225,315))
                    self.assertTrue(all(0<q<1000 for q in result.normalized(w,h)))

    def test_no_painted_ink_in_button_or_gap_even_at_oblique_angles(self):
        b=MarkupBoard()
        self.addCleanup(b.close)
        for w,h in ((320,180),(1280,720),(450,670)):
            for angle in range(0,360,15):
                b.ink=(guide((350,360,650,640),direction=angle,gap=18),)
                im=render_overlay(b,(w,h))
                self.assertTrue(im.getbbox(),(w,h,angle))
                gap=math.floor(12*max(.38,min(w/1280,h/720)))
                rect=(round(w*.35)-gap,round(h*.36)-gap,round(w*.65)+gap,round(h*.64)+gap)
                self.assertIsNone(im.crop(rect).getbbox(),(w,h,angle,im.getbbox()))
                self.assertEqual(placement(b.ink[0],w,h).direction,angle)

    def test_closed_schema_preserves_old_literal_arrows(self):
        for args in (['point',510,350],['rect',150,320,540,670,'left',0,80,'#091222',3],
                     ['mark','a@2','up',28,80,'Mint'],[460,80],[520,280,110,640]):
            validate_command_arguments('VISUAL_CUE',['x','smart_arrow',*args])
            key,name,row=parse_cue(['x','smart_arrow',*args])
            self.assertEqual(parse_cue([key,name,*row]),(key,name,row))
        for args in (['rect',10,20,10,400],['mark','bad@0'],['point',True,50],
                     ['mark','a','auto',-1],['mark','a','auto',4,5],['mark','a','north'],
                     ['mark','a','right',5,110,'Green?',3],['point',200,20,'right',2,60,'Sky',True]):
            with self.subTest(args=args),self.assertRaises(ValueError):
                parse_cue(['x','smart_arrow',*args])
        self.assertEqual(parse_cue(['old','filled_arrow',100,150,450,480])[2][:4],(100,150,450,480))

    def test_gui_body_picking_and_undo_use_painted_path_not_the_target(self):
        b=MarkupBoard()
        self.addCleanup(b.close)
        b.draw('smart_arrow',(706,357,930,710))
        rect=b.ink[0]
        for viewport in ((1280,720),(500,390)):
            path=placement(rect,*viewport).normalized(*viewport)
            x,y,u,v=path
            self.assertIsNone(b.pick(815,530,viewport))
            self.assertEqual(b.pick((x+u)/2,(y+v)/2,viewport),rect)
        b.edit(rect,dragged(rect,(706,357),(803,405)))
        self.assertEqual(b.ink[0].points,(803,405,930,710))
        self.assertTrue(b.undo())
        self.assertEqual(b.ink,(rect,))
        self.assertTrue(b.draw('erase',(round((x+u)/2),round((y+v)/2)),viewport=viewport))
        self.assertFalse(b.ink)
        self.assertTrue(b.undo())
        b.draw('smart_arrow',(210,260))
        self.assertEqual(b.ink[-1].aim.gap,42)


class GuidanceTests(unittest.TestCase):
    def setUp(self):
        self.r=Rehearsal()
        self.addCleanup(self.r.close)

    def offer(self,key,*cue):
        return self.r.step(dict(at=self.r.at+.04,id=key,visual=list(cue)))

    def test_follow_revision_disappearance_and_independent_manual_ink(self):
        b=self.r.board
        b.draw('line',(42,54,161,192))
        self.offer('target','brackets',700,310,940,690)
        first=self.offer('help','smart_arrow','mark','target@1')
        self.assertEqual(first['smart_arrows']['help']['direction'],0)
        self.assertLess(first['smart_arrows']['help']['points'][2],700)
        self.offer('watch','look_at','help')
        after=self.offer('move','revise','target',1,dict(points=[15,210,220,560]))
        self.assertEqual(after['smart_arrows']['help']['direction'],180)
        self.assertGreater(after['smart_arrows']['help']['points'][2],220)
        self.assertEqual(self.offer('wrong','smart_arrow','mark','target@1')['decision'],'skipped')
        self.assertEqual(self.offer('chain','smart_arrow','mark','help')['decision'],'skipped')
        self.assertEqual(self.offer('changed','revise','help',1,dict(points=[100,100,200,200]))['decision'],'skipped')
        gone=self.offer('stop','dismiss','target@2')
        self.assertEqual(gone['revisions'],{})
        self.assertFalse(gone['watching'] or gone['smart_arrows'])
        self.assertEqual(gone['marks'],['line'])

    def test_live_effect_moves_continuously_and_duplicate_cannot_renew(self):
        self.offer('star','pulse',260,420,'beacon')
        self.offer('arrow','smart_arrow','mark','star@1',270)
        before=self.offer('slide','slide','star@1',760,520,1600)
        end=self.r.board.suggestions[1].expires
        half=self.r.step(dict(at=self.r.at+.8))
        x1=before['smart_arrows']['arrow']['points'][2]
        x2=half['smart_arrows']['arrow']['points'][2]
        self.assertAlmostEqual(x2-x1,250,places=2)
        self.assertEqual(self.offer('arrow','smart_arrow','mark','star@1','down')['decision'],'duplicate')
        self.assertEqual(end,self.r.board.suggestions[1].expires)
        self.assertNotIn('arrow',self.r.step(dict(at=5.05))['revisions'])

    def test_eviction_cannot_orphan_an_arrow(self):
        self.offer('anchor','pin',18,100)
        self.offer('help','smart_arrow','mark','anchor')
        for i in range(7):result=self.offer('pin'+str(i),'pin',481,492)
        self.assertFalse(result['smart_arrows'])
        self.assertEqual(len(result['revisions']),7)
        self.offer('other','pin',100,50)
        self.assertEqual(self.offer('late','smart_arrow','mark','pin0')['decision'],'skipped')
        self.assertEqual(len(self.r.board.suggestions),8)

    def test_a_fixed_heading_reports_no_fit_and_never_reverses(self):
        result=self.offer('pinpoint','smart_arrow','point',994,610,'left')
        self.assertIsNone(result['smart_arrows']['pinpoint'])
        self.assertFalse(result['display_confirmed'])
        self.assertEqual(self.offer('follow','smart_arrow','rect',811,180,960,510,'upright')
                         ['smart_arrows']['follow']['direction'],45)

    def test_panel_command_click_and_box_drag_are_local_and_reversible(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        w=MarkupWindow(root,layer_factory=lambda *_:self.fail('projection'))
        self.addCleanup(w.destroy)
        w.withdraw()
        w.mode.set("Smart arrow")
        w.tool_changed()
        self.assertIn('icon center',w.status.get())
        w.example.set('smart_arrow(rect,640,300,900,700,auto,14,90,Sky,6)')
        w.try_command()
        self.assertEqual(w.board.ink[0].aim.gap,14)
        w.pad.configure(width=510,height=320)
        # The canvas is hidden. Supply a test viewport without native events.
        w._viewport=lambda:(510,320)
        w.point=lambda e:(e.x,e.y)
        pt=SimpleNamespace(x=515,y=250)
        w.begin(pt)
        w.end(pt)
        self.assertEqual(w.board.ink[-1].points,(515,250))
        w.begin(pt)
        w.end(SimpleNamespace(x=669,y=610))
        self.assertEqual(w.board.ink[-1].points,(515,250,669,610))
        w.undo()
        self.assertEqual(len(w.board.ink),2)
        self.assertFalse(w.board.listening or w.layer)

    def test_tk_and_raster_tips_agree(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        widget=tk.Canvas(root)
        widget.winfo_width=lambda:800
        widget.winfo_height=lambda:450
        b=self.r.board
        b.show_character(False)
        self.offer('tip','smart_arrow','rect',740,300,940,720)
        mark=b.suggestions[0]
        x,y,u,v=placement(mark,800,450).pixels
        paint(widget,b)
        tip=next(i for i in widget.find_withtag('ink') if widget.type(i)=='polygon')
        self.assertEqual(widget.coords(tip)[2:4],[u,v])
        self.assertTrue(render_overlay(b,(800,450)).getpixel((int(u),int(v)))[3])
