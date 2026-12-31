"""Synthetic clocks, owned Tk canvases and isolated RGBA output only."""
import json
import math
from dataclasses import replace
import tkinter as tk
import unittest

from aurora_avatar_ink import heart_path
from aurora_avatar_markup import CueMailbox, MarkupBoard, dragged, parse_cue
from aurora_avatar_markup_view import paint
from aurora_avatar_markup_panel import MarkupWindow
from aurora_avatar_motion import PATHS, REACTIONS, Target
from aurora_avatar_raster import render_overlay
from aurora_command_contracts import validate_command_arguments
from aurora_little_buddy import Rehearsal


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.t=10.
        self.mail=CueMailbox(clock=lambda:self.t)
        self.b=MarkupBoard(clock=lambda:self.t,wall=lambda:self.t)
        self.addCleanup(self.b.close)
        self.b.character='Cinder owl'
        self.b.show_character(True)
        self.b.arm(self.mail.snapshot())
        self.t+=.01

    def offer(self,*args):
        self.mail.offer(args)
        return self.b.consume(self.mail.snapshot())

    def frame(self,w=1280,h=720):
        return self.b.character_frame((w,h))


    def test_identical_instant_redirect_keeps_position_on_wide_square_and_portrait(self):
        from aurora_avatar_motion import CharacterMotion

        for size in [(1280,720),(1600,900),(1000,1000),(900,1600),(2048,640)]:
            with self.subTest(size=size):
                motion=CharacterMotion()
                common=(200,500),self.b.expression,()
                self.assertTrue(motion.offer('move',('swoop',800,500,1000,-54,0,7),
                                              *common,0,10,False,local=True))
                before=motion.sample(*common,.5,False,list(size))[0]
                original=motion.move
                self.assertFalse(motion.offer('move',('glide',875,350,900),*common,.5,10,False,
                                               local=False,frame_at=lambda _:self.fail('Local owns this flight')))
                self.assertIs(motion.move,original)
                self.assertTrue(motion.offer('move',('glide',875,350,900),*common,.5,10,False,local=True))
                after=motion.sample(*common,.5,False,size)[0]
                self.assertEqual(after,before)
                self.assertEqual(motion.move.origin,before)
                self.assertEqual(motion.sample(*common,1.5,False,size)[0],(875.,350.))

    def test_redirect_resamples_at_offer_time_and_ignores_invalid_viewports(self):
        self.b.place(200,500)
        self.b.local_command('move','swoop',800,500,1000,-54,0,7)
        size=(900,1600)
        self.t+=.2
        first=self.frame(*size)[0]
        for invalid in [(0,720),(900,float('nan')),(float('inf'),900)]:
            with self.assertRaises(ValueError):self.frame(*invalid)
        self.assertEqual(self.b.motion.viewport,size)
        self.t+=.3
        move=self.b.motion.move
        expected=move.position((),self.b.avatar_at,size,self.t,False)
        self.assertGreater(math.dist(expected,first),10)
        self.b.local_command('move','glide',875,350,900)
        self.assertEqual(self.frame(*size)[0],expected)
        self.assertEqual(self.b.avatar_at,(200,500))

    def test_link_resize_before_repaint_supplies_the_redirect_viewport(self):
        from aurora_buddy_link import DirectLink

        # Exercise the size handoff only. No listener or companion session.
        link=DirectLink(None,self.b,clock=lambda:self.t,wall=lambda:self.t)
        self.b.place(200,500)
        self.b.local_command('move','swoop',800,500,1000,-54,0,7)
        self.t+=.5
        self.assertEqual(self.frame(1280,720)[0],(500.,425.))
        link.viewport=(900,1600)
        self.b.local_command('move','glide',875,350,900)
        self.assertEqual(self.frame(900,1600)[0],(500.,476.26953125))

    def test_portrait_watch_retarget_starts_at_rendered_bearing_and_keeps_other_owner(self):
        self.b.place(250,750)
        self.t+=.05
        self.assertTrue(self.offer('first','look_at',750,250))
        self.t+=.2
        _,before=self.frame(900,1600)
        self.assertEqual(before.gaze,61)
        self.assertEqual(self.b.expression_now().gaze,before.gaze)
        self.b.local_command('move','glide',750,450,900)
        original=self.b.motion.move
        self.t+=.02
        pos,pose=self.frame(900,1600)
        self.assertTrue(self.offer('second','point_at',100,300))
        self.assertEqual(self.b.motion.watch.initial,pose.gaze)
        self.assertEqual(self.frame(900,1600)[1].gaze,pose.gaze)
        self.assertEqual(self.frame(900,1600)[0],pos)
        self.assertIs(self.b.motion.move,original)
        self.assertEqual(self.offer('take','move','glide',300,300,900),0)
        self.assertIs(self.b.motion.move,original)
        self.t+=.2
        self.assertTrue(self.frame(900,1600)[1].pointing)

    def test_seeded_flight_is_bounded_frame_rate_independent_and_repeat_safe(self):
        from aurora_avatar_motion import swoop_position
        args=['flight','move','swoop',710,450]
        validate_command_arguments('VISUAL_CUE',args)
        self.assertTrue(self.offer(*args))
        self.assertTrue(self.mail.offer([*args,1100,-54,7,0])["duplicate"])
        with self.assertRaises(ValueError):
            self.mail.offer([*args,1100,-54,7,1])
        start=self.b.avatar_at
        self.t+=.52
        first=self.frame()[0]
        self.assertEqual(self.frame()[0],first)
        self.assertNotEqual(first,start)
        self.t+=.65
        for w,h in ((1280,720),(1920,1080),(820,1024)):
            x,y=self.frame(w,h)[0]
            self.assertAlmostEqual(x,710)
            self.assertAlmostEqual(y,450)
        self.assertEqual(swoop_position((40,50),(250,353),0,180,22,91),(40,50))
        self.assertEqual(swoop_position((40,50),(250,353),1,180,22,91),(250,353))
        self.assertEqual(swoop_position((40,50),(40,50),.3,180,22,91),(40,50))
        self.assertNotEqual(swoop_position((0,0),(500,500),.5,-52,10,5),
                            swoop_position((0,0),(500,500),.5,-52,10,6))
        self.offer("stopflight","stop_motion")
        self.assertEqual(self.frame()[0],start)

    def test_hover_uses_tenths_hz_and_retains_gaze_lock(self):
        from aurora_avatar_motion import hover_offset
        self.assertAlmostEqual(hover_offset(.25,9,10,0,5)[1],9.)
        self.assertAlmostEqual(hover_offset(.75,9,10,0,5)[1],-9.)
        self.assertTrue(self.offer('lookflight','look_at',890,151))
        self.assertTrue(self.offer('bobflight','move','hover'))
        self.assertTrue(self.mail.offer(['bobflight','move','hover',7,8,2,0,3000])['duplicate'])
        home=self.b.avatar_at
        self.t+=.81
        (x,y),pose=self.frame()
        self.assertNotEqual((x,y),home)
        self.assertLessEqual(abs(x-home[0])*1.28,2.001)
        self.assertLessEqual(abs(y-home[1])*.72,9.001)
        self.assertEqual(pose.gaze,round(math.degrees(math.atan2((y-151)*720,(890-x)*1280)))%360)
        self.b.reduced=True
        self.assertEqual(self.frame()[0],home)
        self.b.reduced=False
        self.t+=2.2
        self.assertEqual(self.frame()[0],home)
        self.assertIsNone(self.b.motion.move)

    def test_flight_parameter_boundaries_reject_bad_values_before_reservation(self):
        for row in (["swoop",1], ["swoop",200,400,1100,-181],["swoop",200,400,1100,1,25],
                    ["hover",25],["hover",6,0],["hover",6,21],["hover",6,8,4,False],
                    ["hover",6,8,4,1,4001], ["swoop",440,210,690,20,1,9999,0]):
            with self.assertRaises(ValueError):self.mail.offer(["edge","move",*row])
        self.assertFalse(self.mail.offer(["edge","move","swoop",440,210,690,20,1,9999])["duplicate"])

    def test_normalized_command_shapes_are_closed_and_duplicate_safe(self):
        for name in REACTIONS:
            args=['clip-'+name,'move',name]
            validate_command_arguments('VISUAL_CUE',args)
            self.assertFalse(self.mail.offer(args)['duplicate'])
            self.assertTrue(self.mail.offer([*args,str(REACTIONS[name])])['duplicate'])
        for kind in PATHS:
            args=['circle-'+kind,'move',kind,'pulse-1','120']
            self.assertFalse(self.mail.offer(args)['duplicate'])
            self.assertTrue(self.mail.offer([*args,'2200'])['duplicate'])
            with self.assertRaises(ValueError):self.mail.offer([*args,'2201'])
        self.assertEqual(len(self.mail.validate(self.mail.snapshot())[2]),7)
        for values in (['glide',1,1001],['glide',1,2,0],['glide',1,2,False],['orbit','x',10],
                ['hop',1900],['hop',1,1],['touch','desktop'],['glide',True,2],
                ['triangle','window.exe',180],['orbit','t',120,4500],['figure8','x',300]):
            with self.subTest(values=values),self.assertRaises(ValueError):
                validate_command_arguments('VISUAL_CUE',['x','move',*values])
        for values in (['look_at'],['look_at','non-valid.id'],['point_at',2,1001],
                ['release_gaze',1],['stop_motion','x'],['look_at','other','nose']):
            with self.assertRaises(ValueError):parse_cue(['x',*values])

    def test_eye_bearing_uses_current_display_aspect_and_independent_direct_control(self):
        self.b.place(250,750)
        self.t+=.01
        self.offer('g','point_at',750,250)
        self.t+=.15
        self.assertEqual(self.frame(900,900)[1].gaze,45)
        self.assertEqual(self.frame(1600,900)[1].gaze,29)
        self.assertEqual(self.frame(900,1600)[1].gaze,61)
        self.offer('expression','face_set','surprised')
        self.assertTrue(self.frame()[1].pointing)
        self.assertEqual(self.frame()[1].face,'surprised')
        self.offer('direct','look_left')
        self.assertIsNone(self.b.motion.watch)
        self.assertEqual(self.frame()[1].gaze,180)
        self.assertFalse(self.frame()[1].pointing)

    def test_orbit_tracks_a_moving_pulse_and_returns_with_no_anchor_write(self):
        home=self.b.avatar_at
        self.offer('beacon','pulse',380,485,'ripple','Sky',52,80,2,0,680,460)
        self.offer('lock','point_at','beacon')
        self.offer('flight','move','orbit','beacon',111,2600)
        origin=self.t
        target=self.b.motion.watch.target
        for k in range(13,65):
            self.t=origin+k*.04
            (x,y),pose=self.frame()
            tx,ty=target.position(self.b.suggestions,self.t,False)
            dx,dy=(tx-x)*1.28,(y-ty)*.72
            self.assertAlmostEqual(math.hypot(dx,dy),111,places=5)
            self.assertEqual(pose.gaze,round(math.degrees(math.atan2(dy,dx)))%360)
            self.assertTrue(pose.pointing)
            self.assertEqual(home,self.b.avatar_at)
        self.t=origin+5.01
        self.assertEqual(self.frame(),(home,self.b.expression))
        self.assertIsNone(self.b.motion.move)
        self.assertIsNone(self.b.motion.watch)

    def test_named_anchor_follows_exact_revision_dismiss_and_cannot_reattach(self):
        self.offer('keep','brackets',50,50,150,130)
        self.offer('target','box',700,600,300,200)
        self.offer('gaze','look_at','target','top')
        self.offer('fly','move','triangle','target',86,1900)
        anchor=self.b.motion.watch.target
        self.assertEqual(anchor.position(self.b.suggestions,self.t,False),(500,200))
        self.offer('update','revise','target',1,'{"points":[400,250,500,500]}')
        self.assertEqual(anchor.position(self.b.suggestions,self.t,False),(450,250))
        self.assertEqual(self.offer('stale','revise','target',1,'{"points":[0,0,2,2]}'),0)
        self.assertEqual(self.offer('dismiss','dismiss','target'),1)
        self.assertIsNone(self.b.motion.watch)
        self.assertIsNone(self.b.motion.move)
        self.assertEqual(self.offer('gaze','look_at','target','top'),0)
        self.assertEqual(self.offer('unknown','look_at','target'),0)
        self.assertEqual([m.cue_id for m in self.b.suggestions],['keep'])

    def test_stop_gaze_and_flight_independently_and_reject_hidden(self):
        self.offer('eye','look_at',500,500)
        self.offer('glide','move','glide',600,400,600)
        self.t+=.7
        self.assertEqual(self.frame()[0],(600.,400.))
        self.offer('stop','release_gaze')
        self.assertIsNone(self.b.motion.watch)
        self.assertEqual(self.frame()[0],(600.,400.))
        self.offer('again','point_at',0,10)
        self.offer('land','stop_motion')
        self.assertEqual(self.frame()[0],self.b.avatar_at)
        self.assertIsNotNone(self.b.motion.watch)
        self.b.show_character(False)
        self.t+=.01
        self.assertEqual(self.offer('hidden','move','hop'),0)
        self.assertEqual(self.offer('hidden2','look_at',3,4),0)
        self.assertIsNone(self.b.motion.watch)
        self.assertFalse(self.b.visible)

    def test_revision_checks_admission_and_valid_updates_retain_the_lock(self):
        self.offer('star','pulse',260,630)
        self.offer('focus','point_at','star@1')
        first=self.b.motion.watch
        self.assertIsNotNone(first)
        self.offer('edit','revise','star',1,'{"points":[725,255]}')
        self.assertEqual(self.offer('stale','point_at','star@1','right'),0)
        self.assertEqual(self.offer('oldmove','move','orbit','star@1',95),0)
        self.assertIsNone(self.b.motion.move)
        self.assertIs(first,self.b.motion.watch)
        self.assertEqual(self.offer('fresh','move','orbit','star@2',95),1)
        self.assertEqual(first.target.key,self.b.motion.move.target.key)
        self.assertEqual(self.offer('late','dismiss','star@1'),0)
        self.assertEqual(self.b.suggestions[0].revision,2)
        self.assertEqual(self.offer('lost','dismiss','star@2'),1)
        self.assertFalse(self.b.motion.watch or self.b.motion.move)
        self.assertIn('gone',self.b.target_notice)
        self.assertEqual(self.offer('stale','point_at','star@1','right'),0)
        self.assertEqual(self.offer('missing','look_at','star@2'),0)
        self.assertFalse(self.b.motion.watch)
        with self.assertRaises(ValueError):self.mail.offer(['stale','point_at','star@2','right'])

    def test_qualified_targets_are_strict_and_cannot_be_producer_ids(self):
        for action in (['look_at','star@1'],['point_at','star@2','tip'],
                       ['move','figure8','star@3',85,3000],['dismiss','star@2048']):
            validate_command_arguments('VISUAL_CUE',['ok',*action])
        for target in ('star@0','star@02','@1','star@','star@2049','star@1@2','x'*49+'@1'):
            for cmd in ('look_at','point_at','dismiss'):
                with self.subTest(target=target,cmd=cmd),self.assertRaises(ValueError):
                    parse_cue(['bad',cmd,target])
        with self.assertRaises(ValueError):parse_cue(['star@1','pin',400,500])

    def test_a_named_target_cannot_choose_between_two_matching_marks_or_change_identity(self):
        self.offer('t','box',200,100,500,300)
        item,=self.b.suggestions
        replacement=replace(item,key=item.key+1,points=(710,400,890,480),revision=2)
        lock=Target.resolve(('t@1','tip'),(item,))
        for rows in ((replacement,item),(item,replacement),(item,item)):
            self.assertIsNone(Target.resolve(('t','center'),rows))
            self.assertIsNone(Target.resolve(('t@1','center'),rows))
            self.assertIsNone(lock.find(rows))
        self.assertIsNone(lock.find((replacement,)))
        self.assertEqual(lock.position((item,),self.t,False),(500,300))

    def test_invalid_feed_disarms_before_applying_a_prefix_and_keeps_operator_marks(self):
        self.b.draw('blackout',(240,140,620,470))
        self.offer('t','pin',280,300)
        self.offer('a','look_at','t')
        count=self.b.received
        data=self.mail.snapshot()
        data.update(through=5,cues=[
            dict(seq=3,issued=self.t,args=['new','face_set','confused']),
            dict(seq=4,issued=self.t,args=['collision','pin',50,100]),
            dict(seq=5,issued=self.t,args=['collision','pin',950,900])])
        with self.assertRaisesRegex(ValueError,'Repeated'):self.b.consume(data)
        self.assertEqual(self.b.received,count)
        self.assertFalse(self.b.motion.watch or self.b.listening or self.b.suggestions)
        self.assertEqual([m.tool for m in self.b.marks()],['blackout'])
        self.b.arm(self.mail.snapshot())
        with self.assertRaises(ValueError):self.b.arm(data)
        self.assertFalse(self.b.listening)

    def test_id_reuse_across_trimmed_snapshots_and_rearming_is_not_a_new_target(self):
        self.offer('t','pin',400,500)
        self.offer('x','dismiss','t')
        self.t+=10
        self.b.disarm()
        self.b.arm(self.mail.snapshot())
        self.t+=.01
        bad=self.mail.snapshot()
        bad.update(through=3,cues=[dict(seq=3,issued=self.t,args=['t','pin',800,200])])
        with self.assertRaisesRegex(ValueError,'Reused'):self.b.consume(bad)
        with self.assertRaises(ValueError):self.b.arm(bad)
        self.assertFalse(self.b.listening or self.b.suggestions)
        self.mail=CueMailbox(clock=lambda:self.t)
        self.b.arm(self.mail.snapshot())
        self.t+=.01
        self.assertEqual(self.offer('t','pin',800,200),1)
        self.assertFalse(self.b.motion.watch)

    def test_target_loss_retires_an_older_ai_point_but_keeps_operator_direction(self):
        self.b.local_command('look',123)
        self.t+=.01
        self.offer('manual','point',32)
        self.offer('t','pin',400,500)
        self.offer('look','point_at','t')
        self.offer('face','face_set','curious')
        self.t+=.25
        self.assertTrue(self.frame()[1].pointing)
        self.offer('remove','dismiss','t')
        pose=self.frame()[1]
        self.assertEqual((pose.gaze,pose.pointing,pose.face),(123,False,'curious'))
        self.assertIsNone(self.b.motion.watch)

    def test_eviction_and_expiry_release_only_dependent_tracks(self):
        self.offer('first','pin',690,150)
        self.t+=.2
        self.offer('second','pin',280,690)
        self.t+=.3
        self.offer('a','look_at','first')
        self.offer('b','move','triangle','second',100)
        for i in range(7):self.offer(f'other{i}','spotlight',i*112,290)
        self.assertIsNone(self.b.motion.watch)
        self.assertEqual(self.b.motion.move.target.name,'second')
        self.t+=4.71
        self.assertEqual(self.frame()[0],self.b.avatar_at)
        self.assertIsNone(self.b.motion.move)
        self.assertEqual(len(self.b.suggestions),7)

    def test_stale_local_dismiss_cannot_cancel_an_unrelated_track(self):
        self.offer('beacon','pin',230,310)
        self.b.local_command('move','glide',500,200)
        self.b.local_command('look_at','beacon@1')
        with self.assertRaises(ValueError):self.b.local_command('dismiss','beacon@2')
        self.assertIsNotNone(self.b.motion.watch)
        self.b.local_command('dismiss','beacon@1')
        self.assertIsNone(self.b.motion.watch)
        self.assertEqual(self.b.motion.move.kind,'glide')

    def test_local_controls_preempt_suggestions_and_late_packets(self):
        self.offer('go','move','glide',500,200)
        self.b.local_command('look_at',900,600)
        self.b.local_command('move','orbit',500,450,120,2300)
        self.t+=.2
        self.assertEqual(self.offer('dont','move','hop'),0)
        self.assertEqual(self.offer('stay','release_gaze'),0)
        self.assertEqual(self.offer('no','look_right'),0)
        self.b.local_command('stop_motion')
        self.assertIsNotNone(self.b.motion.watch)
        self.b.local_command('release_gaze')
        self.assertIsNone(self.b.motion.watch)
        self.mail.offer(['old','move','glide',400,300])
        self.t+=.01
        self.b.place(204,218)
        self.assertEqual(self.b.consume(self.mail.snapshot()),0)
        self.assertEqual(self.frame()[0],(204,218))

    def test_reactions_are_bounded_end_at_home_and_never_queue_later_actions(self):
        home=self.b.avatar_at
        for name,ms in REACTIONS.items():
            self.assertEqual(self.offer(name,'move',name),1)
            start=self.t
            distances=[]
            for i in range(21):
                self.t=start+ms*i/20000
                distances.append(math.dist(self.frame()[0],home))
            self.assertGreater(max(distances),0)
            self.assertLess(max(distances),55)
            self.t=start+ms/1000+.01
            self.assertEqual(self.frame()[0],home)
            self.assertFalse(self.b.motion.deadlines(self.t,False))

    def test_path_clock_is_sampling_independent_and_reduced_motion_stays_still(self):
        for i,name in enumerate(PATHS):
            self.b.local_command('stop_motion')
            self.b.local_command('move',name,500,410,95,2200)
            start=self.t
            later=self.b.motion.move.position((),self.b.avatar_at,(1280,720),start+1.1,False)
            for _ in range(11):
                self.t+=.1
                self.frame()
            here=self.frame()[0]
            self.assertAlmostEqual(here[0],later[0])
            self.assertAlmostEqual(here[1],later[1])
            self.b.reduced=True
            self.assertEqual(self.frame()[0],self.b.avatar_at)
            self.assertEqual(len(self.b.motion.deadlines(self.t,True)),1)
            self.b.reduced=False

    def test_drags_expiry_epoch_changes_and_duplicate_moves(self):
        self.offer('a','move','glide',220,250)
        stop=self.b.motion.move.until
        self.t+=1
        self.assertEqual(self.offer('a','move','glide',220,250,650),0)
        self.assertEqual(self.b.motion.move.until,stop)
        self.b.dragging=True
        self.b.control()
        self.assertFalse(self.offer('stale','look_at',500,700))
        self.assertIsNone(self.b.motion.move)
        self.b.dragging=False
        self.offer('again','move','bob')
        with self.assertRaises(ValueError):self.b.consume(CueMailbox().snapshot())
        self.assertIsNone(self.b.motion.move)
        self.assertFalse(self.b.listening)

    def test_heart_progress_then_move_and_remove_only_that_suggestion(self):
        self.b.show_character(False)
        self.b.draw('line',(100,900,800,900))
        self.t+=.1
        self.offer('guide','brackets',50,60,930,820)
        self.offer('love','heart',320,240,670,700)
        initial=render_overlay(self.b)
        self.assertFalse(initial.getpixel((640,360))[3])
        self.t+=.8
        whole=render_overlay(self.b)
        self.assertEqual(whole.getpixel((640,360))[3],32)
        self.assertEqual(self.b.suggestions[-1].revision,1)
        end=self.b.suggestions[-1].expires
        self.offer('shift','revise','love',1,'{"points":[110,160,410,650],"opacity":25}')
        self.assertEqual(self.b.suggestions[-1].revision,2)
        self.assertEqual(self.b.suggestions[-1].expires,end)
        self.assertEqual(render_overlay(self.b).getpixel((640,360))[3],0)
        self.offer('off','dismiss','love')
        self.assertEqual([m.tool for m in self.b.marks()],['line','brackets'])
        self.assertEqual(self.offer('love','heart',320,240,670,700),0)
        self.assertEqual(len(self.b.ink),1)
        self.assertEqual(heart_path((0,0,100,100)),heart_path((100,100,0,0)))

    def test_heart_style_is_closed_and_preserves_operator_undo(self):
        for raw in ({'kind':'box','motion':'draw'}, {'kind':'heart','motion':'shake'},
                    {'kind':'heart','angle':1}, {'kind':'heart','outline':False,'opacity':0}):
            with self.assertRaises(ValueError):parse_cue(['h','shape',json.dumps(dict(raw,points=[4,8,30,80]))])
        self.offer('cute','shape','{"kind":"heart","points":[200,280,430,730],"fill":"Pink","motion":"draw"}')
        self.b.draw('heart',(240,160,670,610))
        old=self.b.ink[0]
        self.b.edit(old,dragged(old,(240,160),(120,80)))
        self.assertNotEqual(old,self.b.ink[0])
        self.offer('erase','erase')
        self.assertEqual(len(self.b.ink),1)
        self.b.undo()
        self.assertEqual(self.b.ink,(old,))

    def test_headless_rehearsal_reports_only_local_state_and_loses_follow_on_hide(self):
        r=Rehearsal()
        self.addCleanup(r.close)
        r.step(dict(at=.01,id='target',visual=['pulse',600,450]))
        r.step(dict(at=.02,id='eyes',visual=['look_at','target']))
        r.step(dict(at=.03,id='motion',visual=['move','orbit','target',140]))
        frame=r.step(dict(at=1))
        self.assertEqual((frame['watching'],frame['movement']),('target','orbit'))
        self.assertNotEqual(frame['pad_position'],r.board.avatar_at)
        end=r.step(dict(at=1.1,control='hide'))
        self.assertIsNone(end['watching'])
        self.assertIsNone(end['movement'])
        self.assertFalse(end['armed'] or end['display_confirmed'] or end['audio_confirmed'])
        with self.assertRaises(ValueError):r.step(dict(at=1.09))


class MotionPanelTests(unittest.TestCase):
    def test_timer_and_preview_controls_are_local(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        root.state_cache={}
        w=MarkupWindow(root,layer_factory=lambda *_:self.fail('screen projection'))
        self.addCleanup(w.destroy)
        w.withdraw()
        w.show_face.set(True);w.character.set('Cinder owl');w.set_character()
        for text in ('look_at(500,430)','move(orbit,500,430,140,2400)','face_set(happy)'):
            w.example.set(text);w.try_command()
        self.assertIsNotNone(w.board.motion.watch)
        self.assertIsNotNone(w.board.motion.move)
        w.stop_track('release_gaze')
        self.assertIsNone(w.board.motion.watch)
        self.assertIsNotNone(w.board.motion.move)
        w.stop_track('stop_motion')
        self.assertIsNone(w.board.motion.move)
        w.example.set('heart(200,250,600,750)');w.try_command()
        paint(w.pad,w.board)
        self.assertEqual(w.board.ink[0].tool,'heart')
        self.assertIsNone(w.layer)
        self.assertFalse(w.board.listening)

    def test_stale_hint_is_visible_even_if_the_whole_batch_was_skipped(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        w=MarkupWindow(root,layer_factory=lambda *_:self.fail('no desktop'))
        self.addCleanup(w.destroy)
        w.withdraw()
        w.show_face.set(True)
        w.set_character()
        now=[10.]
        w.board.clock=w.board.wall=lambda:now[0]
        mail=CueMailbox(clock=w.board.clock)
        w.board.arm(mail.snapshot())
        now[0]+=.01
        mail.offer(['star','pin',140,150])
        w.receive(mail.snapshot())
        mail.offer(['bad','point_at','star@2'])
        w.receive(mail.snapshot())
        self.assertIn('1 skipped',w.feed_note.get())
        self.assertIn('revision',w.feed_note.get())
        w.example.set('point_at(star@1)')
        w.try_command()
        self.assertEqual(w.board.motion.watch.target.name,'star')
        now[0]+=5.1
        w.render()
        self.assertIn('gone',w.feed_note.get())
        self.assertIsNone(w.board.motion.watch)
        self.assertIsNone(w.layer)
