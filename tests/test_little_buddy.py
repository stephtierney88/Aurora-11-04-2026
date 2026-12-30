"""Deterministic speech, clipping, owner and offline runner checks. No audio output."""
import io
import json
from pathlib import Path
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch
import wave

from aurora_avatar_markup import CueMailbox
from aurora_buddy import Companion
from aurora_buddy_audio import DIGESTS, LIBRARY, Voice, clip
from aurora_buddy_feed import DisplayLease, read_feed
from aurora_buddy_speech import (Bubble, EMOTES, LIMIT, Reading, SpeechMailbox,
                                content, parse_say)
from aurora_command_contracts import validate_command_arguments, command_failure_stops_batch
from aurora_little_buddy import DEMO, Rehearsal, inputs


class ClockCase(unittest.TestCase):
    def setUp(self):
        self.now=100.
        self.clock=lambda:self.now

    def later(self, seconds):
        self.now+=seconds


class ReaderTests(ClockCase):
    def test_default_graphemes_hold_and_full_preserve_source(self):
        text="A\u0301👩🏽‍💻👍🇺🇸\n\nLine two.\nLine three.\n\nExtra."
        b=Bubble(text, clock=self.clock)
        self.assertEqual(b.text,"A\u0301")
        self.later(.03)
        b.advance()
        self.assertEqual(b.text,"A\u0301👩🏽‍💻")
        self.later(20)
        b.advance()
        self.assertEqual(b.index,0)
        self.assertTrue(b.revealed)
        self.later(1.79)
        b.advance()
        self.assertEqual(b.index,0)
        self.later(.02)
        b.advance()
        self.assertEqual((b.index,b.text),(1,"L"))
        b.control("all")
        self.assertEqual(b.text,text)
        self.assertTrue(b.done)
        b.control("back")
        self.assertEqual(b.text,"Extra.")
        b.control("back")
        self.assertTrue(b.paused)
        self.assertEqual(b.text,"Line two.\nLine three.")
        b.control("replay")
        self.assertEqual((b.index,b.full,b.paused),(0,False,False))

    def test_pause_freezes_stream_and_hold(self):
        b=Bubble("Hello world!\n\nMore!",clock=self.clock)
        for finish in (False, True):
            if finish:b.control("section")
            b.control("pause")
            current=b.text
            self.later(90)
            b.advance()
            self.assertEqual(b.text,current)
            b.control("pause")
            b.advance()
            self.assertEqual(b.text,current)
        self.later(1.9)
        b.advance()
        self.assertEqual(b.index,1)

    def test_manual_pages_and_whole(self):
        for mode in ("Manual","Pages","Full"):
            b=Bubble("Line 1\n\nLine 2",Reading(mode),clock=self.clock)
            if mode=="Full":
                self.assertTrue(b.done and b.full)
                self.assertEqual(b.text,b.original)
                continue
            self.assertEqual(b.text,"L" if mode=="Manual" else "Line 1")
            for _ in range(3):
                self.later(4)
                b.advance()
            self.assertEqual(b.index,0)
            b.control("section")
            self.assertEqual(b.index,1)
            b.control("section")
            self.assertEqual(b.text,"Line 2")

    def test_shortcuts_and_ranges(self):
        for keys in ("Both","Section","All","Off"):
            r=Reading(keys=keys)
            self.assertEqual(bool(r.shortcut("Right")),keys in ("Both","Section"))
            self.assertEqual(bool(r.shortcut("End")),keys in ("Both","All"))
            self.assertEqual(r.shortcut("space"),"pause")
            self.assertEqual(r.shortcut("Home"),"replay")
        for settings in (dict(keys="other"),dict(rate=0),dict(rate=True),dict(hold=float("nan")),
                         dict(mode="auto"),dict(hold=20)):
            with self.assertRaises(ValueError):
                Reading(**settings)

    def test_apply_pacing_does_not_restart_text(self):
        b=Bubble("On the way.\n\nNext.",clock=self.clock)
        self.later(.1)
        b.advance()
        text=b.text
        b.configure(Reading(mode="Manual",rate=80,keys="All"))
        b.advance()
        self.assertEqual(b.text,text)
        b.configure(Reading(mode="Full"))
        b.control("replay")
        self.assertEqual(b.text,b.original)
        b.configure(Reading(),reduced=True)
        self.assertEqual(b.text,"On the way.")

    def test_long_unbroken_text_and_dense_lines_do_not_lose_content(self):
        source=("👩‍💻"*110+" x"*1800+"\n"+"a\n"*12).strip()
        b=Bubble(source)
        self.assertEqual("".join("".join(p) for p in b.parts),source)
        self.assertTrue(all(0<len(p)<=220 for p in b.parts))
        self.assertLessEqual(max("".join(p).count("\n") for p in b.parts),5)
        b.control("all")
        self.assertEqual(b.text,source)
        self.assertEqual(content("A\r\n\r\nB")[0],"A\n\nB")

    def test_strict_plain_text_and_json(self):
        self.assertTrue(command_failure_stops_batch("BUDDY_SAY"))
        for key in EMOTES:
            self.assertEqual(parse_say(["hi",key])[2:],(EMOTES[key][0],key))
        for bad in ([],["x",""],["x","../x.wav"],["a" * 49,"hey"],["x","[]"],["x","xx",3],
                    ["x",'{"text":"a","text":"b"}'],["x",'{"text":"hi","enabled":true}'],
                    ["x",'{"emote":"unknown"}'],["x",'{"text":2}'],["x",'{"emote":false}'],
                    ["x",'{"text":" " }'],["x",'{"text":"\\u0000"}'],["x",'{"text":"\\ud800"}'],
                    ["x",'{"text":"\\u202econtent"}'],["x",json.dumps({"text":"x"*(LIMIT+1)})]):
            with self.subTest(case=str(bad)[:35]), self.assertRaises(ValueError):
                validate_command_arguments("BUDDY_SAY",bad)
        self.assertEqual(parse_say(["x",r'{"text":"Click? No.\\n\\nA; B#C."}'])[2],r"Click? No.\n\nA; B#C.")


class PlaybackTests(ClockCase):
    def setUp(self):
        super().setUp()
        self.backend=unittest.mock.Mock()
        self.voice=Voice(clock=self.clock,backend=self.backend)
        self.b=Companion(clock=self.clock,wall=self.clock,voice=self.voice)
        self.addCleanup(self.b.close)
        self.sender=SpeechMailbox(clock=self.clock)
        self.b.arm(self.sender.snapshot())

    def offer(self, key, *, emote="hey", text=""):
        self.later(.03)
        result=self.sender.offer([key,"say",text,emote])
        self.b.receive(self.sender.snapshot())
        return result

    def test_raw_text_not_retained_as_duplicate_key(self):
        self.offer("a",text="some text")
        self.assertNotIn("some text",repr(self.sender._seen))
        self.assertNotIn("some text",repr(self.b.events))
        self.later(9)
        self.assertFalse(self.sender.snapshot()["cues"])
        self.assertFalse(self.sender._recent)
        self.assertTrue(self.offer("a",text="some text")["duplicate"])
        with self.assertRaises(ValueError):self.offer("a",text="changed")

    @patch("aurora_buddy_audio.clip",return_value=(Path("fake.wav"),.61))
    def test_one_play_per_fresh_cue_even_after_replay_and_remute(self,_):
        self.voice.enable(True)
        self.offer("cue")
        self.assertTrue(self.offer("cue")["duplicate"])
        self.b.control("all")
        self.b.control("replay")
        self.assertEqual(self.backend.start.call_count,1)
        self.b.hide()
        self.backend.stop.assert_called_once()
        self.b.hide()
        self.b.arm(self.sender.snapshot())
        self.b.receive(self.sender.snapshot())
        self.assertIsNone(self.b.bubble)
        self.assertFalse(self.voice.enabled)
        self.assertEqual(self.backend.start.call_count,1)

    @patch("aurora_buddy_audio.clip",return_value=(Path("fake.wav"),.5))
    def test_voice_cooldown_no_overlap_and_failure_still_shows_text(self,_):
        self.b.preview(emote="hey")
        self.backend.start.assert_not_called()
        self.voice.enable(True)
        self.b.preview(emote="done")
        self.later(.1)
        self.b.preview(emote="oops")
        self.assertEqual(self.b.audio,"Skipped busy voice")
        self.assertEqual(self.backend.start.call_count,1)
        self.backend.stop.assert_called_once()
        self.later(1.6)
        self.backend.start.side_effect=RuntimeError("driver")
        self.b.preview(emote="look")
        self.assertIn("unavailable",self.b.audio)
        self.assertEqual(self.b.bubble.original,"Look at this!")

    @patch("aurora_buddy_audio.clip",return_value=(Path("fake.wav"),.5))
    def test_bounded_waiting_never_retroactively_unmutes(self,_):
        self.offer("a")
        for key in "bcde":
            self.offer(key)
        self.assertEqual(len(self.b.waiting),3)
        self.assertEqual(self.b.skipped,1)
        self.voice.enable(True)
        self.later(.2)
        self.b.advance()
        self.later(2)
        self.b.advance()
        self.assertEqual(self.b.key,"b")
        self.backend.start.assert_not_called()
        self.later(11)
        self.b.advance()
        self.assertFalse(self.b.waiting)
        self.assertEqual(self.b.skipped,3)
        self.assertEqual(self.backend.start.call_count,0)

    @patch("aurora_buddy_audio.clip",return_value=(Path("fake.wav"),.5))
    def test_mute_retains_waiting_captions_without_deferred_sound(self,_):
        self.b.sound(True)
        self.offer("first")
        self.offer("next")
        self.b.sound(False)
        self.b.sound(True)
        self.later(.4)
        self.b.advance()
        self.later(2.2)
        self.b.advance()
        self.assertEqual(self.b.key,"next")
        self.assertEqual(self.b.audio,"Muted")
        self.backend.start.assert_called_once()

    def test_epoch_gap_rollback_invalid_or_reused_id_disarms(self):
        for change in ("epoch","gap","rollback","invalid","reused"):
            self.b.arm(self.sender.snapshot())
            self.offer(change)
            data=self.sender.snapshot()
            if change=="epoch":data["epoch"]="a"*32
            elif change=="gap":data["through"]+=1
            elif change=="rollback":data.update(through=0,cues=[])
            elif change=="invalid":data["cues"][-1]["args"][2]=""
            else:
                data["through"]+=1
                data["cues"]=[dict(data["cues"][-1],seq=data["through"])]
            if change=="invalid":data["cues"][-1]["args"][3]="../play.exe"
            with self.subTest(change=change),self.assertRaises(ValueError):self.b.receive(data)
            self.assertFalse(self.b.epoch or self.b.bubble or self.b.clip)

    def test_stale_wall_future_attach_and_local_control_fences(self):
        self.offer("old")
        self.b.disarm()
        self.b.arm(self.sender.snapshot())
        self.b.receive(self.sender.snapshot())
        self.assertIsNone(self.b.bubble)
        self.later(.1)
        self.sender.offer(["late","say","","look"])
        self.b.dismiss()
        self.b.receive(self.sender.snapshot())
        self.assertIsNone(self.b.bubble)
        self.later(.1)
        self.sender.offer(["future","say","","oops"])
        future=self.sender.snapshot()
        future["cues"][-1]["issued"]+=1
        self.b.receive(future)
        self.assertIsNone(self.b.bubble)
        self.b.preview("Mine")
        self.b.disarm()
        self.assertEqual(self.b.bubble.original,"Mine")

    def test_takeover_stops_sequence_never_erases_source_and_close_is_final(self):
        stage=self.b.stage
        self.offer("point",emote="look")
        self.later(.48)
        frame=self.b.frame()
        self.assertTrue(frame.pose.pointing)
        self.assertEqual(frame.mark.points,stage.box)
        self.b.takeover()
        self.assertFalse(self.b.frame().mark or self.b.clip or self.b.epoch)
        with self.assertRaises(ValueError):self.b.preview("old target",target=stage)
        self.b.close()
        with self.assertRaises(ValueError):self.b.preview("closed")
        with self.assertRaises(ValueError):self.b.arm(self.sender.snapshot())

    def test_reduced_motion_and_interruption(self):
        self.b.reduced=True
        self.b.preview("Read now.\n\nNext.", "look")
        f=self.b.frame()
        self.assertEqual((f.phase,f.lift,f.caption),(0,0,"Read now."))
        self.assertTrue(f.mark)
        self.later(3.)
        self.assertEqual(self.b.frame().caption,f.caption)
        self.assertFalse(self.b.clip)
        self.b.hide()
        self.assertEqual(self.b.frame().caption,"")

    @unittest.skipUnless(LIBRARY.is_dir(),"Optional private Cinder pack is absent.")
    def test_reviewed_clip_set_lengths_format_and_no_audio_output(self):
        self.assertEqual(set(EMOTES),set(DIGESTS))
        for key in EMOTES:
            path,seconds=clip(key)
            self.assertLess(.5,seconds)
            self.assertLess(seconds,1.25)
            with wave.open(str(path),"rb") as f:
                self.assertEqual((f.getnchannels(),f.getsampwidth(),f.getframerate()),(1,2,48000))
                data=f.readframes(f.getnframes())
                self.assertTrue(any(data))
                self.assertEqual(data[:2]+data[-2:],b"\0"*4)

    def test_missing_substituted_or_unknown_clip_never_falls_back(self):
        with tempfile.TemporaryDirectory() as root,patch("aurora_buddy_audio.LIBRARY",Path(root)):
            self.voice.enable(True)
            self.assertIn("unavailable",self.voice.play("look"))
            (Path(root)/"look.wav").write_bytes(b"fake")
            self.assertIn("unavailable",self.voice.play("look"))
            self.assertIn("unavailable",self.voice.play("../hey.wav"))
            self.backend.start.assert_not_called()


class TransportTests(unittest.TestCase):
    def test_feed_reads_bounded_prefix_only_and_rejects_old_or_truncated(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder).resolve()/"export.json"
            sender=SpeechMailbox()
            for i in range(16):
                sender.offer([str(i),"say","🥰"*LIMIT,""])
            obj=dict(buddy_cues=sender.snapshot(),visual_cues=CueMailbox().snapshot(),extra="other")
            readable=json.dumps(obj,indent=2).split('  "extra"')[0]
            path.write_bytes(readable.encode()+b"\xff"*20)
            data=read_feed(path,wall=lambda:path.stat().st_mtime+1)
            self.assertEqual(set(data),{"buddy_cues","visual_cues"})
            self.assertEqual(data["buddy_cues"]["through"],16)
            for delta in (-2,9):
                with self.assertRaises(ValueError):read_feed(path,wall=lambda:path.stat().st_mtime+delta)
            for invalid in ("{}",readable[:152],readable.replace("buddy_cues","something")):
                path.write_text(invalid)
                with self.assertRaises(ValueError):read_feed(path,wall=lambda:path.stat().st_mtime+1)

    def test_exclusive_display_owner_releases_and_never_releases_another(self):
        for surface in ("buddy","visual","projection"):
            a,b=DisplayLease(surface),DisplayLease(surface)
            self.addCleanup(a.close)
            self.addCleanup(b.close)
            a.acquire()
            with self.assertRaises(ValueError):b.acquire()
            b.close()
            with self.assertRaises(ValueError):b.acquire()
            a.close()
            b.acquire()
            b.close()

    def test_demo_and_headless_gate(self):
        demo=Rehearsal()
        self.addCleanup(demo.close)
        r=[demo.step(row) for row in DEMO]
        self.assertEqual(r[3]["decision"],"duplicate")
        self.assertTrue(r[2]["target"] and r[2]["pointing"])
        self.assertIsNone(r[4]["target"])
        self.assertGreater(r[6]["lift"],0)
        self.assertEqual(r[7]["section"],2)
        self.assertEqual(r[-1]["accepted"],2)
        self.assertFalse(r[-1]["armed"] or r[-1]["visible_chars"])
        self.assertTrue(all(not x["display_confirmed"] and not x["audio_confirmed"] for x in r))

    def test_no_arbitrary_command_or_out_of_order_rehearsal(self):
        session=Rehearsal()
        self.addCleanup(session.close)
        for raw in (b'{"at":1,"at":2}',b"[0,1]",b"x"*104001):
            with self.assertRaises(ValueError):list(inputs(io.BytesIO(raw)))
        for event in ({"at":0,"control":"unmute"},{"at":1,"id":"x","text":"a","cmd":"open"},
                      {"at":1,"id":"x","visual":["blackout",0,0,400,100]}, {"at":-1},
                      {"at":1,"id":"a","visual":["bad"],"text":"hello"},{"at":float("nan")}):
            with self.assertRaises(ValueError):session.step(event)
        session.step(dict(at=1,control="drag"))
        self.assertEqual(session.step(dict(at=2,id="b",emote="hey",revision=1))["decision"],"stale target")
        self.assertEqual(session.step(dict(at=3,id="b",emote="hey"))["decision"],"disarmed")
        session.step(dict(at=4,control="restart"))
        self.assertFalse(session.buddy.epoch)
