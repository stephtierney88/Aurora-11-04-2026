"""No network, provider, screen pixels, OS input or speaker device is needed."""
import io
import json
import math
from queue import Queue
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from aurora_avatar_markup import MarkupBoard
from aurora_avatar_effects import location
from aurora_buddy import Companion
from aurora_buddy_audio import WindowsVoice
from aurora_buddy_direct import DirectWindow
from aurora_buddy_link import DirectLink, MAX_LINE, Stdio, read_requests


def visual(key, *args, after=0):
    return dict(id=key,visual=list(args),after_ms=after)


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.t=10.
        self.now=lambda:self.t
        self.b=Companion(clock=self.now,wall=self.now)
        self.board=MarkupBoard(clock=self.now,wall=self.now)
        self.board.show_character(True)
        self.d=DirectLink(self.b,self.board,clock=self.now,wall=self.now)
        self.addCleanup(self.board.close)
        self.addCleanup(self.b.close)
        self.addCleanup(self.d.close)
        self.d.arm()
        self.t+=.05

    def test_scheduled_reactions_use_one_clock_and_release_only_their_target(self):
        events=[visual('guide','brackets',220,340,710,900),
                visual('star','heart',310,340,560,700),visual('eyes','point_at','star@1'),
                visual('move','move','orbit','star@1',115,1000),
                dict(id='speak',text="Only this mark moves.",emote="here"),
                visual('shift','revise','star',1,{'points':[410,310,660,610]},after=800),
                visual('fade','dismiss','star@2',after=1400)]
        self.assertEqual(len(self.d.submit({'cues':events})),7)
        self.assertEqual([v['decision']for v in self.d.advance()],['accepted']*4+['started'])
        self.assertEqual(self.d.status()['watching'],'star')
        self.t+=.9
        self.assertEqual(self.d.advance()[0]['id'],'shift')
        self.assertEqual(self.d.status()['revisions'],{'guide':1,'star':2})
        self.t+=.6
        self.assertEqual(self.d.advance()[0]['id'],'fade')
        self.assertEqual(self.d.status()['revisions'],{'guide':1})
        self.assertFalse(self.d.status()['watching'] or self.d.status()['movement'])
        self.assertFalse(self.d.status()['display_confirmed'] or self.d.status()['audio_confirmed'])
        self.assertFalse(self.b.voice.enabled)

    def test_prior_ids_never_refresh_even_when_new_work_is_scheduled(self):
        a=visual('a','look_right')
        b=visual('b','pin',250,550,after=50)
        self.d.submit({'cues':[a,b]})
        self.assertEqual(self.d.submit(visual('a','look',0))[0]['decision'],'duplicate')
        self.assertEqual(self.d.submit(b)[0]['decision'],'duplicate')
        self.assertEqual(len(self.d.pending),2)
        self.d.advance()
        self.t+=.05
        self.d.advance()
        stop=self.board.suggestions[0].expires
        self.t+=1
        self.d.submit(b)
        self.assertEqual(self.d.advance(),[])
        self.assertEqual(stop,self.board.suggestions[0].expires)
        with self.assertRaises(ValueError):self.d.submit(dict(b,after_ms=51))
        self.d.disarm()
        self.d.arm()
        self.t+=.1
        self.assertEqual(self.d.submit(b)[0]['decision'],'duplicate')
        self.assertFalse(self.board.suggestions or self.d.pending)

    def test_bad_shape_or_conflict_leaves_no_scheduled_prefix(self):
        self.d.submit(dict(id="taken",emote="hey"))
        self.d.advance()
        for bad in (dict(id="taken",text="different"),visual("bad","blackout",10,20,500,800),
                    dict(control="enable_sound"),dict(id='x',text='Hi',voice=True),
                    dict(id='y',visual=['show_overlay']),visual("bad","move","slow"),
                    visual("bad","pin",2,3,after=True),visual("bad","pin",2,3,after=5001),
                    dict(id="x",text="a",visual=["erase"]),dict(id="a",emote="../path"),
                    dict(id="pre",visual=["look",10])):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.d.submit({'cues':[visual("pre","look",30),bad]})
            self.assertFalse(self.d.pending)
            self.assertNotIn('pre',self.d._reserved['visual'])

    def test_no_prompt_echo_in_reply_state_or_reservations(self):
        item=dict(id='reply',text='secret placeholder',after_ms=500)
        accepted=self.d.submit(item)
        self.assertNotIn('placeholder',repr((accepted,self.d.status(),self.d._reserved,self.d.pending)))
        self.t+=.5
        self.assertNotIn('placeholder',repr((self.d.advance(),self.d.status())))
        self.assertEqual(self.b.bubble.text,'s')
        self.b.control("all")
        self.assertEqual(self.b.bubble.text,'secret placeholder')

    def test_operator_takeover_fences_delayed_work_per_channel(self):
        self.d.submit({'cues':[visual('v','pin',15,20,after=1000),
                              dict(id='hello',emote='hey',after_ms=1000)]})
        self.t+=.15
        self.board.place(500,100)
        self.t+=1
        self.assertEqual([x['decision'] for x in self.d.advance()],['interrupted','started'])
        self.assertEqual(self.b.accepted,1)
        self.assertFalse(self.board.suggestions)
        self.d.submit(dict(id="b",emote="done",after_ms=200))
        self.b.dismiss()
        self.t+=.21
        self.assertEqual(self.d.advance()[0]['decision'],'interrupted')
        self.assertFalse(self.b.bubble)

    def test_old_rows_and_delayed_cues_do_not_survive_takeover_or_lag(self):
        stamp=self.t
        generation=self.d.generation
        self.d.submit(visual('later','move','hop',after=1200))
        self.d.disarm()
        with self.assertRaises(ValueError):self.d.submit(visual('x','erase'))
        self.assertEqual(self.d.dropped,1)
        self.d.arm()
        self.t+=.05
        with self.assertRaises(ValueError):self.d.submit(visual('late','erase'),received=stamp,generation=generation)
        self.d.submit(visual('miss','pin',35,35,after=150))
        self.t+=2
        self.assertEqual(self.d.advance()[0]['decision'],'late')
        self.assertFalse(self.board.suggestions)
        with self.assertRaises(ValueError):self.d.submit(visual('delay','erase'),received=stamp)
        self.d.close()
        with self.assertRaises(ValueError):self.d.arm()
        self.assertFalse(self.d.pending)

    def test_waiting_budget_is_bounded(self):
        rows=[visual(str(i),'pin',i,i+10,after=4000)for i in range(16)]
        self.d.submit(dict(cues=rows))
        with self.assertRaises(ValueError):self.d.submit(visual("overflow","pin",2,6))
        self.assertEqual(len(self.d.pending),16)
        self.assertEqual(self.d.submit(rows[3])[0]['decision'],'duplicate')
        self.t+=4.1
        self.assertEqual(len(self.d.advance()),16)
        self.assertEqual(list(self.d.status()['revisions']),[str(i) for i in range(8,16)])

    def test_reader_chunks_unicode_duplicates_length_and_partial_end(self):
        valid=dict(id='u',text="🌙"*1500)
        body=(json.dumps(valid,ensure_ascii=False)+'\r\n{"status":true}\n').encode()
        self.assertEqual(list(read_requests(io.BytesIO(body))),[valid,{'status':True}])
        for raw in (b'{}\n{',b'{"id":"x","id":"y"}\n',b'[]\n',b'\xff\n',
                    b'{}'+b' '*MAX_LINE+b'\n',b' '*MAX_LINE+b'{}'):
            with self.assertRaises(ValueError):list(read_requests(io.BytesIO(raw)))

    def test_bounded_backlog_and_emergency_stop_never_wait_for_tk(self):
        for data,reason in ((b'{"status":true}\n'*10,'input backlog'),
                           (b'{"stop":true}\n','stopped'),(b'','end of input'),(b'bad\n','invalid input')):
            stream=Stdio(io.BytesIO(data),io.BytesIO(),self.d)
            stream.start()
            try:
                self.assertTrue(stream.halt.wait(1))
                self.assertEqual(stream.reason,reason)
            finally:stream.close()
            self.assertFalse(stream.reader.is_alive() or stream.writer.is_alive())

    def test_longer_playback_and_later_offsets_must_be_operator_enabled(self):
        self.assertFalse(self.d.status()['continuous'])
        pulse=visual('a','pulse',250,330)
        with self.assertRaises(ValueError):self.d.submit(dict(pulse,hold_ms=12000))
        self.d.submit(pulse)
        self.d.advance()
        self.assertAlmostEqual(self.board.suggestions[0].expires,self.t+5.)
        self.board.continuous=True
        for invalid in (False,6000.,0,5000,30001,None):
            with self.subTest(hold=invalid),self.assertRaises(ValueError):
                self.d.submit(dict(visual('b','pulse',230,430),hold_ms=invalid))
        for invalid in (dict(id='a',emote='look',hold_ms=10000),dict(id='b',emote='nice',after_ms=5001),
                        dict(visual('c','erase'),hold_ms=12000),
                        dict(visual('r','revise','a',1,{'color':'Mint'}),hold_ms=9000),
                        dict(visual('m','move','hop'),hold_ms=8500),
                        visual('n','pulse',300,300,after=20001)):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):self.d.submit(invalid)
        self.assertFalse(self.d.pending)

    def test_continuous_laps_and_midcourse_redirect_preserve_identity_and_deadline(self):
        self.board.continuous=True
        start=self.t
        offer=dict(cues=[
            dict(visual('t','pulse',420,480,'beacon'),hold_ms=15000),
            dict(visual('orbit','move','orbit','t@1',110,2000),hold_ms=15000),
            dict(visual('eye','point_at','t@1'),hold_ms=15000),
            visual('change','slide','t@1',680,490,1800,after=6500),
            visual('correct','slide','t@2',530,320,1200,after=7400),
            visual('old','slide','t@2',700,400,1300,after=8500)])
        self.d.submit(offer)
        self.d.advance()
        mark,=self.board.suggestions
        original=self.board.motion.watch.target
        previous=None
        for k in range(1,751):
            self.t=start+k/50
            before=original.position(self.board.suggestions,self.t,False)
            outcome=self.d.advance()
            xy,pose=self.board.character_frame()
            if k==750:break
            current=self.board.suggestions[0]
            tx,ty=target=location(current,self.t,False)
            if outcome:
                self.assertEqual(target,before,'No positional jump at retarget')
            self.assertEqual((current.key,current.expires),(mark.key,mark.expires))
            if 25<k<735:
                dx,dy=(tx-xy[0])*1.28,(xy[1]-ty)*.72
                self.assertAlmostEqual(math.hypot(dx,dy),110.,places=5)
                self.assertEqual(pose.gaze,round(math.degrees(math.atan2(dy,dx)))%360)
                self.assertTrue(pose.pointing)
                if previous:self.assertLess(math.dist(xy,previous),18.)
                previous=xy
            if k==370:self.assertLess(math.dist(target,(550.,485.)),1e-8)
            if k==500:
                self.assertEqual(target,(530,320))
                self.assertEqual(current.revision,3)
                self.assertTrue(all(i['decision']=='duplicate' for i in self.d.submit(offer)))
                self.assertEqual(self.d.dropped,1)
                self.assertLessEqual(min(self.board.motion.deadlines(self.t,False))-self.t,.042)
        self.assertEqual(xy,self.board.avatar_at)
        self.assertFalse(self.board.motion.move or self.board.motion.watch or self.board.suggestions)
        self.assertFalse(self.d.pending or self.d.advance())

    def test_reduced_motion_stays_home_and_hide_fences_all_later_locations(self):
        self.board.continuous=True
        self.board.reduced=True
        self.d.submit(dict(cues=[dict(visual('star','pointer',250,400),hold_ms=22000),
            dict(visual('lap','move','figure8','star@1',125),hold_ms=19000),
            visual('fix','slide','star@1',620,360,2000,after=100),
            visual('pending','slide','star@2',430,370,600,after=12500)]))
        self.d.advance()
        self.t+=.2
        self.d.advance()
        self.assertEqual(self.board.character_frame()[0],self.board.avatar_at)
        self.assertEqual(location(self.board.suggestions[0],self.t,True),(620,360))
        self.assertEqual(len(self.board.motion.deadlines(self.t,True)),1)
        self.d.disarm()
        self.t+=14
        self.assertFalse(self.d.advance() or self.board.suggestions or self.board.motion.move)
        self.assertEqual(self.d.dropped,1)

    def test_switching_to_desktop_never_projects_an_old_practice_mark(self):
        self.board.draw('box',(650,330,840,570))
        self.d.submit(dict(cues=[visual('a','pin',111,111),visual('old','pin',227,227,after=1450)]))
        self.d.advance()
        g=self.d.generation
        self.d.change_surface(True)
        self.assertEqual(self.d.status()['surface'],'primary')
        self.assertEqual(self.d.dropped,1)
        self.assertFalse(self.board.suggestions)
        self.assertEqual(len(self.board.ink),1)
        self.t+=.1
        with self.assertRaises(ValueError):self.d.submit(visual('x','pin',100,100),generation=g)
        with self.assertRaises(ValueError):self.d.submit(dict(visual('y','pin',150,150),surface='practice'))
        self.d.submit(dict(visual('z','pin',280,210),surface='primary'))
        self.assertEqual(self.d.advance()[0]['decision'],'accepted')
        self.d.change_surface(False)
        self.assertEqual(self.d.status()['surface'],'practice')
        self.assertFalse(self.board.suggestions or self.board.listening)
        self.assertEqual(len(self.board.ink),1)

    def test_slide_requires_a_current_pointer_version_and_time_to_complete(self):
        self.d.submit(dict(cues=[visual('mark','heart',110,190,410,640),
                                 visual('p','pulse',510,410)]))
        self.d.advance()
        for target in ('mark@1','absent@1','p@2'):
            self.d.submit(visual('bad'+target[0],'slide',target,500,400,180))
            self.assertEqual(self.d.advance()[0]['decision'],'skipped')
        for row in (['p',200,300,140],['p@1',220,230,70],['p@1',1,0,3900],['p@1',400,True,230]):
            with self.assertRaises(ValueError):self.d.submit(visual('w','slide',*row))
        self.t+=4.7
        self.d.submit(visual('late','slide','p@1',680,110,500))
        self.assertEqual(self.d.advance()[0]['decision'],'skipped')
        self.assertEqual(self.board.suggestions[1].revision,1)

    def test_partial_stream_close_aborts_pending_commands(self):
        raw=b'{"id":"first","visual":["move","hop"]}\n{"id":"partial"'
        io_link=Stdio(io.BytesIO(raw),io.BytesIO(),self.d)
        io_link.start()
        try:
            self.assertTrue(io_link.halt.wait(1))
            self.assertEqual(io_link.reason,'invalid input')
            self.assertFalse(self.board.motion.move)
        finally:io_link.close()


class Pipe:
    def __init__(self):
        self.pieces=Queue()

    def read(self,_):
        return self.pieces.get(timeout=6)

    def send(self,**record):
        self.pieces.put(json.dumps(record).encode()+b'\n')


class DirectPanelTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.root.withdraw()
        self.errors=[]
        self.root.report_callback_exception=lambda k,e,t:self.errors.append((str(k),str(e)))
        self.source,self.sink=Pipe(),io.BytesIO()
        self.addCleanup(self.finish)
        original=tk.Toplevel.__init__
        opacity=tk.Toplevel.attributes
        def hidden(obj,*a,**kw):
            original(obj,*a,**kw)
            opacity(obj,'-alpha',0.)
        def attributes(obj,*a):
            if len(a)==2 and a[0]=='-alpha':
                return opacity(obj,'-alpha',0.)
            return opacity(obj,*a)
        for guard in (patch.object(tk.Toplevel,'__init__',hidden),
                      patch.object(tk.Toplevel,'attributes',attributes),
                      patch.object(WindowsVoice,'start',side_effect=AssertionError("voice")),
                      patch('aurora_buddy_feed.read_feed',side_effect=AssertionError("feed"))):
            guard.start()
            self.addCleanup(guard.stop)
        self.w=DirectWindow(self.root,30,"Cinder owl",self.source,self.sink)
        self.until(lambda:self.w.winfo_ismapped() and b'"ready"' in self.sink.getvalue())

    def until(self,condition,seconds=2.5):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            self.root.update()
            self.assertFalse(self.errors,self.errors)
            if condition():return
            time.sleep(.009)
        self.fail('No state change. '+str(self.sink.getvalue()[-450:]))

    def finish(self):
        self.source.pieces.put(b'')
        w=getattr(self,'w',None)
        if w and not w.closed:w.close()
        try:self.root.destroy()
        except tk.TclError:pass
        self.assertFalse(self.errors,self.errors)
        if w:
            w.io.reader.join(timeout=1)
            self.assertFalse(w.timer or w.poll or w.pump or w.lease._release or w.visual._release)
            self.assertFalse(w.io.reader.is_alive() or w.io.writer.is_alive())

    def test_ready_reports_measured_geometry_and_projection_uses_its_own_bounds(self):
        from types import SimpleNamespace
        w=self.w
        ready=json.loads(self.sink.getvalue().splitlines()[0])
        self.assertEqual(ready['event'],'ready')
        self.assertEqual(ready['surface'],'practice')
        self.assertEqual(ready['viewport'],[w.stage.winfo_width(),w.stage.winfo_height()])
        self.assertGreater(min(ready['viewport']),1)
        pad=w.markup()
        self.until(lambda:pad.winfo_ismapped())
        pad.factory=lambda owner:SimpleNamespace(rect=(0,0,1600,900),
            render=lambda board:None,verify=lambda:None,close=lambda:None)
        pad.show()
        self.until(lambda:b'"primary"' in self.sink.getvalue())
        on=json.loads(self.sink.getvalue().splitlines()[-1])
        self.assertEqual((on['event'],on['surface'],on['viewport']),('surface','primary',[1600,900]))
        pad.hide()
        self.until(lambda:self.sink.getvalue().count(b'"practice"')>=2)
        off=json.loads(self.sink.getvalue().splitlines()[-1])
        self.assertEqual((off['surface'],off['viewport']),('practice',ready['viewport']))
        self.assertFalse(off['visual'])

    def test_embedded_canvas_speech_ack_and_hide(self):
        w=self.w
        self.source.send(cues=[visual("guide","heart",300,300,720,720),
                              visual("eyes","point_at","guide@1"),dict(id='u',text='Visible cue')])
        self.until(lambda:w.popup.visible and w.preview.motion.watch and b'"delivery"'in self.sink.getvalue())
        self.assertTrue(w.stage.find_withtag('ink'))
        self.assertFalse(w.sound.get() or w._markup_window)
        self.assertNotIn(b'Visible cue',self.sink.getvalue())
        self.source.send(id='old',visual=['move','hop'],after_ms=850)
        self.until(lambda:w.link.pending)
        w.hide_button.invoke()
        self.assertFalse(w.link.pending or w.preview.listening)
        self.assertFalse(w.popup.visible or w.preview.suggestions or w.visual._release)
        self.source.send(id="ignored",emote="hey")
        self.until(lambda:b'"refused"' in self.sink.getvalue())
        w.arm_button.invoke()
        self.source.send(id="old",visual=['move','hop'],after_ms=850)
        self.until(lambda:b'"duplicate"' in self.sink.getvalue())
        self.assertFalse(w.link.pending or w.preview.motion.move)

    def test_pad_and_direct_canvas_share_one_listener_and_never_auto_project(self):
        w=self.w
        pad=w.markup()
        self.until(lambda:pad.winfo_ismapped())
        self.assertIs(w.preview,pad.board)
        self.assertIs(w.visual,pad.visual_lease)
        self.assertTrue(pad.cues.get())
        self.assertFalse(pad.layer)
        self.source.send(id='v',visual=['pulse',370,460])
        self.until(lambda:pad.board.suggestions and pad.pad.find_withtag('effect'))
        pad.board.draw('line',(25,25,110,310))
        pad.character.set("Prism phantom")
        pad.set_character()
        self.until(lambda:w.character.get()=="Prism phantom")
        self.assertFalse(pad.layer or w.buddy.voice.enabled)
        pad.hide()
        self.source.send(id='test',visual=['erase'])
        self.until(lambda:b'"refused"' in self.sink.getvalue())
        self.assertFalse(w.visual._release)
        self.assertTrue(w.buddy.epoch)
        self.assertEqual(len(w.preview.ink),1)
        pad.close()
        self.assertFalse(w.preview.closed)
        self.assertFalse(w.preview.listening)
        self.assertIsNone(w._markup_window)
        w.hide()
        self.assertEqual(len(w.preview.ink),1)

    def test_ordinary_rehearsal_does_not_accept_operator_controls_from_input(self):
        self.source.send(control="arm")
        self.until(lambda:b'"refused"' in self.sink.getvalue())
        self.assertFalse(self.w.pinned.get() or self.w.sound.get() or self.w._markup_window)
        self.source.send(status=True)
        self.until(lambda:b'"status"'in self.sink.getvalue())
        for widget in (self.w.hide_button,self.w.exit_button,self.w.arm_button):
            self.assertTrue(widget.winfo_ismapped())
            self.assertLessEqual(widget.winfo_x()+widget.winfo_width(),widget.master.winfo_width())

    def test_fold_preserves_an_accessible_stop_and_keeps_the_session(self):
        w=self.w
        w.fold_button.invoke()
        self.until(lambda:not w.stage.winfo_ismapped())
        self.assertTrue(w.compact and w.hide_button.winfo_ismapped())
        self.assertLess(w.winfo_height(),290)
        self.assertTrue(w.preview.listening)
        w.fold_button.invoke()
        self.until(lambda:w.stage.winfo_ismapped())
        self.assertTrue(w.actions['Markup…'].winfo_ismapped())
        self.assertTrue(w.preview.listening)

    def test_projecting_and_hiding_via_a_scoped_layer_flushes_old_cues(self):
        from types import SimpleNamespace
        w=self.w
        self.source.send(id='guide',visual=['pulse',560,330])
        self.until(lambda:w.preview.suggestions)
        pad=w.markup()
        self.until(lambda:pad.winfo_ismapped())
        frames=[]
        pad.factory=lambda owner:SimpleNamespace(render=lambda board:frames.append(board.suggestions),
                                               verify=lambda:None,close=lambda:None)
        pad.show()
        self.until(lambda:len(frames)>0)
        self.assertFalse(frames[0])
        self.assertEqual(w.link.surface,'primary')
        self.source.send(id='wrong',surface='practice',visual=['pin',230,150])
        self.until(lambda:b'"refused"'in self.sink.getvalue())
        self.source.send(id='right',surface='primary',visual=['pin',200,150])
        self.until(lambda:frames[-1])
        self.assertEqual(frames[-1][0].cue_id,'right')
        pad.escape()
        self.assertFalse(pad.layer or w.preview.listening or w.preview.suggestions)
        self.assertEqual(w.link.surface,'practice')
