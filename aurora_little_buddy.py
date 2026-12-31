"""Start Little Buddy or rehearse its cue stream without Tk, audio or a provider."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from aurora_avatar_markup import CHARACTERS, CueMailbox, MarkupBoard
from aurora_buddy import Companion
from aurora_buddy_dom import BUTTONS, ENGINES
from aurora_buddy_speech import SpeechMailbox, parse_say, read_object

DEMO = (
    {"at": .1, "id": "guide", "emote": "look", "revision": 1},
    {"at": .28},
    {"at": .6},
    {"at": .7, "id": "guide", "emote": "look", "revision": 1},
    {"at": 2.25},
    {"at": 2.48, "id": "success", "emote": "done", "text": "All done!\n\nYour turn."},
    {"at": 2.76},
    {"at": 4.75},
    {"at": 5.20, "control": "all"},
    {"at": 5.4, "control": "hide"},
)


class Rehearsal:
    """Explicit simulated seconds. Nothing here connects to the machine's Aurora feed."""
    def __init__(self):
        self.at = 0.
        self.buddy = Companion(clock=self.clock, wall=self.wall)
        self.board = MarkupBoard(clock=self.clock, wall=self.wall)
        self.board.character = "Cinder owl"
        self.restart()
        self.arm()

    def clock(self):
        return self.at

    def wall(self):
        return 1_000_000. + self.at

    def restart(self):
        self.buddy.hide()
        self.board.disarm()
        self.board.show_character(False)
        self.speech = SpeechMailbox(clock=self.wall)
        self.visual = CueMailbox(clock=self.wall)

    def arm(self):
        self.buddy.arm(self.speech.snapshot())
        self.board.arm(self.visual.snapshot())
        self.board.show_character(True)

    def close(self):
        self.buddy.close()
        self.board.close()

    def step(self, row):
        at = row.get("at") if type(row) is dict else None
        if type(at) not in (float, int) or not self.at <= at <= 86400:
            raise ValueError("Supply increasing simulated seconds between 0 and 86400.")
        keys = set(row) - {"at"}
        revision = row.get("revision", self.buddy.stage.revision)
        if type(revision) is not int or not 1 <= revision <= 1000000:
            raise ValueError("Expected an integer target revision.")
        if keys == {"character"}:
            if row["character"] not in CHARACTERS:
                raise ValueError("Choose an available rehearsal character.")
        elif keys == {"control"}:
            action = row["control"]
            if action not in ("restart", "arm", "drag", "hide", "pause", "section", "back", "all", "replay"):
                raise ValueError("Unknown rehearsal control.")
        elif keys == {"id", "visual"} and type(row["visual"]) is list:
            cue = [row["id"], *row["visual"]]
            if len(cue)>2 and cue[1] in ("shape","revise") and type(cue[-1]) is dict:
                cue[-1]=json.dumps(cue[-1])
            self.visual.parse(cue)
        elif "id" in keys and keys <= {"id", "text", "emote", "revision"}:
            body = {k: row[k] for k in ("text", "emote") if k in row}
            cue = parse_say([row["id"], json.dumps(body)])
        elif keys:
            raise ValueError("Supply one timed cue, control or sample.")
        # Exercise the same 30 Hz reader in gaps between scripted actions.
        # A deliberately long gap represents a suspended event loop.
        if at - self.at <= 10:
            while self.at + 1 / 30 < at:
                self.at += 1 / 30
                self.buddy.advance()
        self.at = at
        self.buddy.advance()
        decision = "sample"
        sequence = None
        if "character" in keys:
            self.board.control()
            self.board.character=row["character"]
            decision="character"
        elif "control" in keys:
            decision = row["control"]
            if decision == "restart":
                self.restart()
            elif decision == "arm":
                self.arm()
            elif decision in ("drag", "hide"):
                if decision == "drag":
                    self.buddy.takeover()
                else:
                    self.buddy.hide()
                    self.board.show_character(False)
                self.board.disarm()
            else:
                self.buddy.control(decision)
        elif keys:
            is_visual = "visual" in keys
            if revision != self.buddy.stage.revision:
                decision = "stale target"
            elif not self.buddy.epoch:
                decision = "disarmed"
            else:
                box = self.visual if is_visual else self.speech
                result = box.offer(cue)
                sequence = result["sequence"]
                if result["duplicate"]:
                    decision = "duplicate"
                elif is_visual:
                    decision = "accepted" if self.board.consume(box.snapshot()) else "skipped"
                else:
                    self.buddy.receive(box.snapshot())
                    decision = self.buddy.events[-1][2]
        frame = self.buddy.frame()
        position,pose = self.board.character_frame()
        watch,move = self.board.motion.watch,self.board.motion.move
        return dict(at=at, id=row.get("id"), decision=decision, sequence=sequence,
                    armed=bool(self.buddy.epoch), revision=self.buddy.stage.revision,
                    pose=frame.pose.face, gaze=frame.pose.gaze, pointing=frame.pose.pointing,
                    lift=round(frame.lift, 3), target=frame.mark.points if frame.mark else None,
                    section=frame.section, sections=frame.count, visible_chars=len(frame.caption),
                    reader=frame.state, audio=self.buddy.audio, accepted=self.buddy.accepted,
                    marks=[mark.tool for mark in self.board.marks()],
                    revisions={m.cue_id:m.revision for m in self.board.suggestions},
                    character=self.board.character,
                    target_notice=self.board.target_notice,
                    smart_arrows=self.board.arrow_layouts(),
                    pad_position=tuple(round(x,3) for x in position),pad_pose=vars(pose),
                    watching=(watch.target.name or watch.target.point) if watch else None,
                    movement=move.kind if move else None, display_confirmed=False, audio_confirmed=False)


def inputs(stream):
    for index in range(4097):
        raw = stream.readline(104001)
        if not raw:
            return
        if index == 4096:
            raise ValueError("Rehearsal event budget exhausted.")
        if len(raw) > 104000:
            raise ValueError("Rehearsal line too long.")
        yield read_object(raw.decode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headless", action="store_true", help="Read simulated JSON events from stdin.")
    parser.add_argument("--codex", action="store_true", help="Open a visible, time-limited companion for the caller's JSON lines.")
    parser.add_argument("--continuous", action="store_true", help="With --codex, allow longer visual sequences and repeating paths.")
    parser.add_argument("--seconds", type=int, help="Limit for --codex (15–1800, default 300), --live-ink (15–1800, default 180) or --correction-trial (15–55, default 18).")
    parser.add_argument("--character", choices=CHARACTERS, help="Initial character for --codex.")
    parser.add_argument("--demo", action="store_true", help="Run a short headless rehearsal and exit.")
    parser.add_argument("--frame", type=Path, help="Save a new PNG of headless markup, DOM or synthetic visual practice.")
    card = parser.add_mutually_exclusive_group()
    card.add_argument("--flight-desk", action="store_true",
                      help="Open a click-through, primary-display flight controller. Projection starts off.")
    card.add_argument("--live-ink", action="store_true",
                      help="Cinder drawing bar or, with --headless, render timed local drawing commands.")
    parser.add_argument("--ink-image", type=Path, metavar="LOCAL.png",
                        help="One operator-selected PNG for the live-ink image cue.")
    parser.add_argument("--ink-mesh", type=Path, metavar="MESH.json",
                        help="One data-only Blender export for the live-ink model cue.")
    parser.add_argument("--ink-guide", action="store_true",
                        help="With --live-ink, print the data-only tool guide and quit.")
    parser.add_argument("--ink-stdio", action="store_true",
                        help="With --live-ink, accept attached JSON lines after the operator selects Show.")
    parser.add_argument("--ink-gesture", type=Path, metavar="GESTURE.json",
                        help="Stage a checked gesture. Each play still needs a fresh target.")
    parser.add_argument("--ink-scene", type=Path, metavar="SCENE.json",
                        help="Review a reusable scene, or replay it with --live-ink --headless.")
    parser.add_argument("--ink-save-scene", type=Path, metavar="NEW.json",
                        help="With --live-ink --headless, check a numbered sheet on stdin and save a new scene.")
    card.add_argument("--pet-guide", action="store_true",
                      help="Local Chrome field guide with a projected owl and speech. No recording or model.")
    card.add_argument("--stop-trial", action="store_true",
                      help="Show the supervised local Pulse counter. No automatic input or provider calls.")
    card.add_argument("--lesson-trial", type=Path, metavar="NEW.zip",
                      help="Record the Cinder Studio canvas, cue clicks and lesson clock, with no desktop or audio capture.")
    card.add_argument("--tour-trial", type=Path, metavar="NEW.json",
                      help="Direct Cinder's harbor tour on a supervised 55-second card. Save local choices only.")
    card.add_argument("--live-tour", type=Path, metavar="NEW.mp4",
                      help="Supervised live tools, up to 180 seconds. Record only the silent canvas, plus one receipt.")
    card.add_argument("--render-tour", type=Path, metavar="NEW.mp4",
                      help="Render Cinder's silent, captioned harbor tour offline with optional saved choices.")
    parser.add_argument("--tour-receipt", type=Path, metavar="TAKE.json",
                        help="Use an existing completed --tour-trial receipt with --render-tour.")
    card.add_argument("--rehearse-focus", action="store_true",
                      help="Check focus loss, guide retirement and a lingering annotation offline.")
    card.add_argument("--pointing-trial", nargs="?",const=True,type=Path,metavar="NEW.png",
                      help="One manual pointing reminder on a clean Windows card. Optional red trace only.")
    card.add_argument("--correction-trial", action="store_true",
                      help="One supervised correction reminder. No screen capture or provider calls by Aurora.")
    card.add_argument("--qualify-overlay", type=Path, metavar="NEW.mp4",
                      help="Check a separate test arrow on one focused Windows card. Esc cancels.")
    card.add_argument("--verify-overlay", type=Path, metavar="TAKE.mp4",
                      help="Verify the saved external marker test without opening any windows.")
    card.add_argument("--rehearse-correction", nargs="?", const=True, type=Path, metavar="NEW.mp4",
                      help="Check a correction, stale cues and Stop offline. Optionally save a silent replay.")
    card.add_argument("--verify-correction", type=Path, metavar="TAKE.mp4",
                      help="Decode and check the saved offline correction rehearsal.")
    card.add_argument("--track-visual", action="store_true",
                      help="Open synthetic tracking practice. Add --headless to score the three scenes.")
    card.add_argument("--track-uia", action="store_true",
                      help="Open the local Windows accessibility practice window.")
    card.add_argument("--track-object", action="store_true",
                      help="Practice one object pick and foreground change on two local Windows cards.")
    card.add_argument("--track-lesson", action="store_true",
                      help="Drag from Live Ink, correct a target across two owned Windows cards and dismiss it.")
    card.add_argument("--track-dom", nargs="?", const="chromium", choices=ENGINES,
                      help="Test the two buttons on an isolated headless browser card and print a JSON receipt.")
    parser.add_argument("--dom-target", choices=BUTTONS,
                        help="Choose the button for --track-dom (default review).")
    card.add_argument("--track-card", action="store_true",
                      help="Follow Review on an interactive local practice card. No recording or provider.")
    card.add_argument("--record-card", type=Path, metavar="NEW.mp4",
                      help="Record just the Windows rehearsal card and its Buddy layer after Enter.")
    card.add_argument("--verify-card", type=Path, metavar="TAKE.mp4",
                      help="Check a saved rehearsal without opening any windows.")
    parser.add_argument("--voice-track", action="store_true",
                        help="Include or require the three packaged emotes in a card recording.")
    args = parser.parse_args(argv)
    if args.ink_gesture and (not args.live_ink or args.ink_scene or args.ink_save_scene):
        parser.error("Use --ink-gesture with --live-ink, separately from scene files.")
    if args.live_ink:
        if (args.codex or args.continuous or args.character or args.demo or args.voice_track
                or args.dom_target or args.tour_receipt or args.frame and not args.headless
                or args.headless and args.ink_stdio):
            parser.error("Use --live-ink with --headless and optional --frame, or with optional --ink-stdio.")
        seconds = 180 if args.seconds is None else args.seconds
        if not 15 <= seconds <= 1800:
            parser.error("Choose 15–1800 seconds for Live Ink.")
        if args.ink_save_scene and (not args.headless or args.frame or args.ink_scene or args.ink_guide
                                   or args.seconds is not None):
            parser.error("Use --live-ink --headless --ink-save-scene NEW.json with an optional PNG or mesh.")
        if args.ink_save_scene or args.ink_scene and args.ink_guide:
            if args.ink_guide and (args.ink_stdio or args.headless or args.seconds is not None):
                parser.error("Use --live-ink --ink-guide --ink-scene SCENE.json to inspect a scene.")
            from aurora_buddy_scene_player import inspect_or_save
            try:
                result = inspect_or_save(args.ink_scene, args.ink_save_scene,
                                         sys.stdin.buffer if args.ink_save_scene else None,
                                         args.ink_image, args.ink_mesh)
                print(json.dumps(result, allow_nan=False))
                return 0
            except Exception as exc:
                reason = str(exc)[:140] if type(exc) is ValueError else "Check the scene, assets and new file name."
                print(json.dumps(dict(status="stopped", reason=reason)))
                return 2
        if args.ink_guide:
            if args.ink_stdio or args.headless or args.seconds is not None:
                parser.error("Use --live-ink --ink-guide with optional --ink-image or --ink-mesh.")
            from aurora_buddy_ink_guide import guide
            from aurora_buddy_ink_render import load_png
            from aurora_buddy_water import read_mesh
            try:
                if args.ink_image:
                    load_png(args.ink_image).close()
                mesh = read_mesh(args.ink_mesh)[1] if args.ink_mesh else ()
                info = guide(image=bool(args.ink_image), mesh=mesh)
                if args.ink_gesture:
                    from aurora_buddy_gesture import load
                    info["gesture"] = load(args.ink_gesture).describe()
                print(json.dumps(info))
                return 0
            except Exception:
                parser.error("Check the chosen image, mesh or gesture before requesting the guide.")
        from aurora_buddy_ink_bar import launch
        return launch(
            seconds, args.headless, args.frame, args.ink_image, args.ink_stdio, args.ink_mesh,
            extendible=args.seconds is None and not args.headless and not args.ink_stdio,
            **({"scene_path": args.ink_scene} if args.ink_scene else {}),
            **({"gesture_path": args.ink_gesture} if args.ink_gesture else {}),
        )
    if args.ink_image or args.ink_stdio or args.ink_mesh or args.ink_guide or args.ink_scene or args.ink_save_scene:
        parser.error("Drawing options require --live-ink.")
    if args.flight_desk or args.pet_guide:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target or args.tour_receipt):
            parser.error("Use --flight-desk or --pet-guide by itself.")
        if args.pet_guide:
            from aurora_buddy_pet import launch
            return launch()
        from aurora_buddy_desktop import run
        return run()
    if args.tour_receipt is not None and args.render_tour is None:
        parser.error("Use --tour-receipt only with --render-tour NEW.mp4.")
    if args.tour_trial is not None or args.render_tour is not None or args.live_tour is not None:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target):
            parser.error("Use --tour-trial, --live-tour or --render-tour by itself.")
        if args.live_tour is not None:
            from aurora_buddy_live_tour import record
            return record(args.live_tour)
        if args.tour_trial is not None:
            from aurora_buddy_tour import direct
            return direct(args.tour_trial)
        from aurora_buddy_tour_export import export
        return export(args.render_tour, args.tour_receipt)
    if args.stop_trial or args.lesson_trial is not None:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target):
            parser.error("Use --stop-trial or --lesson-trial NEW.zip by itself.")
        from aurora_buddy_stage import execute
        if args.lesson_trial is not None:
            return execute(args.lesson_trial)
        return execute()
    if args.rehearse_focus:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target):
            parser.error("Use --rehearse-focus by itself.")
        from aurora_buddy_focus import execute
        return execute()
    if args.pointing_trial is not None or args.correction_trial:
        if (args.codex or args.continuous or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target):
            parser.error("Use --pointing-trial [NEW.png] or --correction-trial by itself.")
        from aurora_buddy_point_trial import execute, trial_limit
        try:
            trial_limit(args.correction_trial, args.seconds)
        except ValueError as exc:
            parser.error(str(exc))
        if args.correction_trial:
            if args.seconds is not None:
                return execute(correction=True, seconds=args.seconds)
            return execute(correction=True)
        return execute(None if args.pointing_trial is True else args.pointing_trial)
    if args.qualify_overlay or args.verify_overlay:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target):
            parser.error("Use --qualify-overlay NEW.mp4 or --verify-overlay TAKE.mp4 alone.")
        from aurora_buddy_recording import execute
        return execute(args.qualify_overlay or args.verify_overlay,
                       record=args.qualify_overlay is not None, voice=False, external=True)
    if args.rehearse_correction is not None or args.verify_correction:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target):
            parser.error("Use --rehearse-correction [NEW.mp4] or --verify-correction TAKE.mp4 alone.")
        if args.rehearse_correction is True:
            from aurora_buddy_correction import execute
            return execute()
        from aurora_buddy_recording import execute
        return execute(args.rehearse_correction or args.verify_correction,
                       record=args.verify_correction is None, voice=False, correction=True)
    if args.track_visual:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.demo or args.voice_track or args.dom_target or (args.frame and not args.headless)):
            parser.error("Use --track-visual alone or with --headless and optional --frame NEW.png.")
        if args.headless:
            from aurora_buddy_visual_practice import execute
            return execute(args.frame)
        from aurora_buddy_visual_panel import launch
        return launch()
    if args.track_object or args.track_lesson:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target):
            mode = "--track-lesson" if args.track_lesson else "--track-object"
            parser.error(f"Use {mode} by itself for supervised Windows practice.")
        if args.track_lesson:
            from aurora_buddy_window_lesson import launch
        else:
            from aurora_buddy_object_practice import launch
        return launch()
    if args.track_uia:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track or args.dom_target):
            parser.error("Use --track-uia by itself for Windows accessibility practice.")
        from aurora_buddy_uia_practice import launch
        return launch()
    if args.track_dom:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.demo or args.voice_track):
            parser.error("Use --track-dom separately from the live controller, demo and recorder.")
        from aurora_buddy_dom_practice import execute
        return execute(args.track_dom, args.dom_target or "review", args.frame)
    if args.dom_target:
        parser.error("Use --dom-target only with --track-dom.")
    if args.track_card:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame or args.voice_track):
            parser.error("Use --track-card by itself for local practice.")
        from aurora_buddy_tracking import launch
        return launch()
    if args.record_card or args.verify_card:
        if (args.codex or args.continuous or args.seconds is not None or args.character
                or args.headless or args.demo or args.frame):
            parser.error("Record or verify the fixed card separately from other Buddy modes.")
        from aurora_buddy_recording import execute
        return execute(args.record_card or args.verify_card, record=args.record_card is not None,
                       voice=args.voice_track)
    if args.voice_track:
        parser.error("Use --voice-track only with --record-card or --verify-card.")
    if args.codex:
        if args.headless or args.demo or args.frame:
            parser.error("Use --codex separately from headless rehearsal and rendering.")
        if args.seconds is not None and not 15<=args.seconds<=1800:
            parser.error("Use 15 to 1800 seconds for a direct session.")
        from aurora_buddy_direct import launch_direct
        return launch_direct(args.seconds or 300, args.character or "Cinder owl", continuous=args.continuous)
    if args.seconds is not None or args.character or args.continuous:
        parser.error("Use --seconds, --character and --continuous with --codex.")
    if args.frame and (not args.headless or args.demo or args.frame.suffix.lower()!=".png"):
        parser.error("Use --headless --frame NEW.png with a scripted visual cue stream.")
    if not (args.headless or args.demo):
        from aurora_buddy_panel import launch
        return launch()
    scene = Rehearsal()
    try:
        for row in DEMO if args.demo else inputs(sys.stdin.buffer):
            print(json.dumps(scene.step(row), allow_nan=False), flush=True)
        if args.frame:
            from aurora_avatar_raster import render_overlay
            from io import BytesIO
            data=BytesIO()
            render_overlay(scene.board).save(data,format="PNG")
            with args.frame.open("xb") as output:
                output.write(data.getbuffer())
        return 0
    except OSError:
        print(json.dumps({"error": "Could not save a new PNG or read the rehearsal stream."}), file=sys.stderr)
        return 2
    except (ValueError, RecursionError) as exc:
        message = "Malformed rehearsal." if isinstance(exc, (UnicodeError, RecursionError)) else str(exc)
        print(json.dumps({"error": message, "display_confirmed": False}), file=sys.stderr)
        return 2
    finally:
        scene.close()


if __name__ == "__main__":
    sys.exit(main())
