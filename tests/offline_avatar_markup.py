"""Real guarded inbox, session snapshot and full UI. Projection stays disabled."""
import argparse
import json
import os
from pathlib import Path
import sys
import time


def panel(work):
    from offline_runtime_smoke import CONTRACT_IMPORT_GUARD
    os.chdir(work)
    sys.path.insert(0,str(work))
    exec(CONTRACT_IMPORT_GUARD,globals())
    import aurora2_control_panel as ui
    import tkinter as tk
    from aurora_buddy_feed import read_feed
    from aurora_buddy_audio import WindowsVoice
    from aurora_avatar_markup_panel import MarkupWindow
    from aurora_control_plane import append_bridge_request, journal_offsets, wait_for_command_receipt
    from unittest.mock import patch
    app = ui.AuroraControlPanel()
    app.attributes("-alpha",0.)
    errors=[]
    app.report_callback_exception=lambda cls,err,tb:errors.append(str(err))
    checks=[]
    def check(label,value):
        if not value:
            raise AssertionError(label)
        checks.append(label)
        (work/"markup-checks.json").write_text(json.dumps(checks),encoding="utf8")
    def wait(predicate):
        until=time.monotonic()+20
        while time.monotonic()<until:
            app.update()
            app.refresh_now()
            if errors:
                raise AssertionError(errors[:1])
            if predicate():
                return True
            time.sleep(.04)
        return False
    def send(command,number,expected=1):
        offsets=journal_offsets(work)
        req=append_bridge_request(work,command,raw=True,client_id="practice",
                                  request_id="practice-cue-"+str(number))
        receipt=wait_for_command_receipt(work,req["request_id"],client_id=req["client_id"],
                                         offsets=offsets,timeout_seconds=22)
        rows=[r for r in receipt.get("memory_command_results",[]) if r["command"] in ("VISUAL_CUE","BUDDY_SAY")]
        if len(rows)!=expected or any(not r.get("success") for r in rows):
            raise AssertionError(str(receipt)[-950:])
        return rows[0]["readback"]
    try:
        check("Runtime exposes an empty mailbox",wait(lambda:app.state_cache.get("visual_cues",{}).get("through")==0))
        first=send("VISUAL_CUE(pre, reticle, 220, 300)",1)
        check("No automatic pad or display confirmation",not getattr(app,"_markup_window",None) and not first["display_confirmed"])
        check("First offer exported",wait(lambda:app.state_cache["visual_cues"]["through"]==1))
        with patch.object(MarkupWindow,"deiconify",lambda self:None):
            w=app.open_markup()
        w.attributes("-alpha",0.)
        w.deiconify()
        check("Controller is unique and projection off",app.open_markup() is w and not w.layer)
        w.avatar_toggle.invoke()
        w.listen.invoke()
        check("Arming does not replay older marks",w.board.listening and not w.board.marks())
        send("VISUAL_CUE(focus, look_upright)",2)
        check("Fresh role cue reaches pose",wait(lambda:w.board.expression_now().gaze==45))
        send("VISUAL_CUE(guide, corners, 125, 200, 550, 700)",3)
        check("Fresh gesture reaches pad",wait(lambda:len(w.board.suggestions)==1))
        same=send("VISUAL_CUE(guide, corners, 125, 200, 550, 700)",4)
        check("Same cue via new outer ID is suppressed",same["duplicate"] and same["sequence"]==3)
        w.board.draw("blackout",(200,200,420,380))
        send("VISUAL_CUE(remove, erase)",5)
        check("AI erase retains manual blackout",wait(lambda:w.board.received==3)
              and [m.tool for m in w.board.marks()]==["blackout"])
        app.hide_markup()
        send("VISUAL_CUE(extra, face_set, confused)",6)
        check("Hide disarms pending and future cues",wait(lambda:app.state_cache["visual_cues"]["through"]==5)
              and not w.board.listening and w.board.expression_now().face=="happy" and not w.layer)
        first=send("BUDDY_SAY(b0, hey)",7)
        check("Bubble offer starts no window or sound",
              not getattr(app,"_little_buddy",None) and first["sequence"]==1
              and not first["display_confirmed"] and not first["audio_confirmed"])
        check("Only cue objects reach the lightweight reader", wait(lambda:read_feed()["buddy_cues"]["through"]==1)
              and set(read_feed())=={"buddy_cues","visual_cues"})
        reveal,attributes=tk.Toplevel.deiconify,tk.Toplevel.attributes
        def invisible(win):
            attributes(win,"-alpha",0.)
            reveal(win)
        def transparent(win,*args):
            if args[:1]==("-alpha",) and len(args)==2:
                return attributes(win,"-alpha",0.)
            return attributes(win,*args)
        with patch.object(tk.Toplevel,"deiconify",invisible),patch.object(tk.Toplevel,"attributes",transparent), \
                patch.object(WindowsVoice,"start",side_effect=AssertionError("Unwanted playback")) as audio:
            buddy=app.open_little_buddy()
            check("One silent controller, one existing pad",
                  wait(lambda:buddy.winfo_ismapped()) and buddy is app.open_little_buddy()
                  and buddy.markup() is w and not buddy.sound.get() and not buddy.listen.get())
            buddy.arm_button.invoke()
            check("Arm fences old speech",buddy.buddy.epoch and not buddy.buddy.bubble)
            command=r'BUDDY_SAY(b1, {"text":"First, look here.\n\nA second section.","emote":"look"})'
            send(command,8)
            check("Scoped runtime offer reaches muted bubble",wait(lambda:buddy.popup.visible)
                  and buddy.buddy.bubble.original=="First, look here.\n\nA second section."
                  and not audio.called and len(buddy.buddy.bubble.parts)==2)
            bubble=buddy.buddy.bubble
            duplicate=send(command,9)
            check("Repeated macro via fresh outer ID is suppressed",
                  duplicate["duplicate"] and duplicate["sequence"]==2 and buddy.buddy.bubble is bubble)
            buddy.control("all")
            check("Full view preserves exact text",bubble.text==bubble.original)
            w.listen.invoke()
            send("VISUAL_CUE(hand, glove, 725, 350, stick, Sky, 56, 70, 4, 15); "
                 "VISUAL_CUE(glow, cloud, 250, 390, spray, Mint, 56, 50, 3, 0, 620, 400); "
                 "VISUAL_CUE(bell, pulse, 725, 350, ripple)",10,3)
            check("Three simultaneous pointer effects sit below operator cover",
                  wait(lambda:len(w.board.suggestions)==3)
                  and w.board.marks()[-1].tool=="blackout" and not w.layer)
            send("VISUAL_CUE(retire, dismiss, glow)",11)
            check("Targeted removal preserves the other pointers",
                  wait(lambda:[m.cue_id for m in w.board.suggestions]==["hand","bell"]))
            send('VISUAL_CUE(box, shape, {"kind":"brackets","points":[150,200,840,680],"motion":"breathe","color":"#99ccff"}); '
                 'VISUAL_CUE(left, corner, 100, 300, 30, 48); VISUAL_CUE(line, filled_arrow, 320, 200, 590, 450)',13,3)
            check("Separate frame, L and filled arrow arrive together",wait(
                  lambda:[m.tool for m in w.board.suggestions[-3:]]==["brackets","corner","filled_arrow"]))
            send('VISUAL_CUE(resize, revise, box, 1, {"padding":24,"opacity":12,"fill":"#ccff00"}); '
                 'VISUAL_CUE(late, revise, box, 1, {"padding":1}); '
                 'VISUAL_CUE(rotate, revise, left, 1, {"angle":120,"size":72})',14,3)
            check("Revision check protects newer styling while one L rotates",wait(
                  lambda:any(m.cue_id=="left" and m.angle==120 and m.size==72 for m in w.board.suggestions))
                  and any(m.cue_id=="box" and m.revision==2 and m.padding==24 and m.opacity==12
                          for m in w.board.suggestions))
            buddy.character.set("Prism phantom")
            buddy._choose_character()
            w.character.set("Cinder owl")
            w.show_face.set(True)
            w.set_character()
            check("Independent character choices never arm sound or projection",
                  buddy.stage.find_withtag("buddy") and w.board.character=="Cinder owl"
                  and not w.layer and not audio.called)
            send("VISUAL_CUE(keep, brackets, 245, 205, 800, 810); "
                 "VISUAL_CUE(love, heart, 300, 270, 680, 720); "
                 "VISUAL_CUE(watch, point_at, love@1); "
                 "VISUAL_CUE(fly, move, orbit, love@1, 120, 2500)",15,4)
            check("Runtime gaze and orbit follow the same heart",
                  wait(lambda:w.board.motion.watch and w.board.motion.move
                       and w.board.motion.watch.target.name=="love"
                       and w.board.motion.watch.target.key==w.board.motion.move.target.key))
            expiry=w.board.motion.move.until
            same=send("VISUAL_CUE(fly, move, orbit, love@1, 120, 2500)",16)
            check("Repeated flight does not extend its deadline",same["duplicate"]
                  and w.board.motion.move.until==expiry)
            send('VISUAL_CUE(heartMove, revise, love, 1, {"points":[360,270,740,720]}); '
                 'VISUAL_CUE(newer, pulse, 765, 330, ripple)',17,2)
            check("A newer mark does not redirect the revised target",
                  wait(lambda:any(m.cue_id=="love" and m.revision==2 for m in w.board.suggestions))
                  and w.board.motion.watch and w.board.motion.watch.target.name=="love")
            before=w.board.missed
            send("VISUAL_CUE(staleHeart, dismiss, love@1)",18)
            check("A late removal cannot erase a revised mark",
                  wait(lambda:w.board.missed==before+1) and "changed" in w.feed_note.get()
                  and any(m.cue_id=="love" and m.revision==2 for m in w.board.suggestions))
            send("VISUAL_CUE(clearHeart, dismiss, love@2)",19)
            check("Only the heart and its dependent tracks disappeared",
                  wait(lambda:not w.board.motion.watch and not w.board.motion.move)
                  and not any(m.cue_id=="love" for m in w.board.suggestions)
                  and {"keep","newer"}.issubset({m.cue_id for m in w.board.suggestions})
                  and w.board.marks()[-1].tool=="blackout" and not w.layer and not audio.called)
            send("VISUAL_CUE(gone, look_at, love@2)",20)
            check("A lost target does not fall back to the newer pulse",
                  wait(lambda:w.board.missed==before+2) and not w.board.motion.watch
                  and "revision" in w.feed_note.get())
            send("VISUAL_CUE(targetBox, brackets, 706, 335, 940, 702); "
                 "VISUAL_CUE(outside, smart_arrow, mark, targetBox@1); "
                 "VISUAL_CUE(beacon, pulse, 645, 440); "
                 "VISUAL_CUE(shiftBeacon, slide, beacon@1, 551, 452, 620)",21,4)
            check("The guidance arrow ends outside Review and the pointer slides in place",
                  wait(lambda:w.board.arrow_layouts().get('outside',{}).get('direction')==0)
                  and w.board.arrow_layouts()['outside']['points'][2]<706
                  and any(m.cue_id=='beacon' and m.revision==2 for m in w.board.suggestions))
            send('VISUAL_CUE(swap, revise, targetBox, 1, {"points":[8,335,252,702]})',22)
            check("A near-edge target changes the arrow side",
                  wait(lambda:w.board.arrow_layouts().get('outside',{}).get('direction')==180)
                  and w.board.arrow_layouts()['outside']['points'][2]>252)
            send("VISUAL_CUE(chosen, dismiss, targetBox@2)",23)
            check("Target loss removes the dependent arrow only",
                  wait(lambda:not w.board.arrow_layouts()) and any(
                      m.cue_id=='beacon' for m in w.board.suggestions)
                  and w.board.marks()[-1].tool=='blackout' and not w.layer)
            app.hide_markup()
            send("BUDDY_SAY(b2, done)",12)
            check("Emergency hide fences later offers",
                  wait(lambda:app.state_cache["buddy_cues"]["through"]==3)
                  and not buddy.buddy.epoch and not buddy.popup.visible and not w.board.listening
                  and not w.board.suggestions and w.board.ink and not buddy.poll and not audio.called)
            buddy.close()
            check("Buddy close releases owner and timers", app._little_buddy is None and buddy.closed
                  and not buddy.timer and not buddy.poll and not buddy.lease._release)
        w.close()
        check("Closing detaches owners",w.closed and getattr(app,"_markup_window",None) is None and not errors)
    finally:
        app.on_close()


def run(report):
    from offline_temporary_reviewers import fixture
    with fixture(report) as f:
        f.start("markup")
        process=f.spawn("ink-panel",[str(Path(__file__).resolve()),"--worker",str(f.work)])
        process.wait(timeout=175)
        saved=f.work/"markup-checks.json"
        if saved.exists():
            f.report["panel_checks"]=json.loads(saved.read_bytes())
            f.save()
        if process.returncode:
            raise AssertionError((f.work/"ink-panel.log").read_text("utf8",errors="replace")[-1450:])
        f.check("No synthetic or live provider calls",not f.packets())
        f.shutdown()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--worker",type=Path)
    parser.add_argument("--report",type=Path)
    options=parser.parse_args()
    if options.worker:
        panel(options.worker)
    elif options.report:
        run(options.report)
    else:
        parser.error("Supply a fresh --report path.")
