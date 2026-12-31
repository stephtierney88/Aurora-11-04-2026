"""One live and headless tool guide. Examples use sample data and never submit a cue."""

from __future__ import annotations

from aurora_avatar_markup import COLORS, FACES

BRIEF = (
    "When I ask for Little Buddy, Little Buddyz or Cinder, use the visible Little Buddy / Cinder Live Ink bar. "
    "Select Type or Expand if compact. I control Show, Hide, Clear, extra time and Exit. Proceed only while Hide is visible. "
    "Guide has for_skydiver.md and editable examples. With Auto ID checked you can type point 44 45 size=32 angle=auto gap=16. "
    "Otherwise use the next unused ID and one command. Press Enter once. Check the ID and result. "
    "Duplicate means nothing replayed. Never give an uncertain retry a new ID. "
    "Screen x y are percentages from top left. Use label x y | text for a short anchored label. "
    "Expand then Marks shows ID@revision. Map previews drags until Apply. To move one mark use e.g. move 1@1 60 40. "
    "Check its new revision before another edit. Remove with a revision can be restored until expiry or replacement. "
    "To move marks together attach a follower to a target using both current references. "
    "Watch or orbit one target, then slide the leader. A lost follower stays hidden until recovery. "
    "Parts lists 3D references. Use motor PART z 45 for degrees per second. Parts drafts a cue. Send once. "
    "For temporary controls use dial orbit 12 or dial gears. Let the person drag the speed slider. "
    "Use Route for multi-stop flight. Motion edits timing, layers and a spring. Fly once starts it. Stop flight cancels it. "
    "For a timed explanation try cue fly 26 44 -> halo 68 42 | Watch this. "
    "The drawing shares the cue ID. Stop cue or cancel ID stops the presentation and leaves the mark. "
    "For an operator-reviewed scene use recall TAG on a blank canvas. Stop scene ends the sequence. "
    "Play a reviewed gesture once with gesture TAG on ID@revision. Stop gesture cancels future steps. "
    "Use only that bar. No other apps, shell, recording or external services. "
    "Stop on request, missing controls, timeout or trouble."
)

TOPICS = {
    "Cinder": (
        "Move or look at x y, or stream a short caption. Use fly to move without changing the gaze.",
        (
            "fly 18 35 | Hi! I'm Cinder.",
            "route 28.8 24.4 46.4 36.5 63.3 16.2 82.6 28.6 ms=3800",
            "route 24 28 48 56 75 25 curve=straight pace=ease ms=5200",
            "route 25 47 83 58 curve=bezier a2=40.6,30.5 b2=67,73.7 pace=ease ms=5100",
            "look 72 39",
            "orbit 52 47",
            "face wink",
            "say | Which part should we look at?",
            "dial orbit 12",
            "flow stream 18 45 43 26 67 50 86 35 @sky",
            "flow particles 15 60 40 45 65 60 85 42 spread=20 density=48 @gold",
            "flow wave 12 37 87 37 amp=22 wavelength=132 speed=-100 @mint",
            "dial gears 20 40 24",
            "route 34 35 69 44 85 26 timing=24,0,70,100 band1=wave,y,12,1.5 ms=5500",
            "route 32 62 78 64 pace=ease band1=grain,y,8,48 band2=bump,y,-38,57,7 spring=3,0.4,bands ms=6200",
        ),
    ),
    "Cues": (
        "One ID. Fly and watch a drawing, then explain on arrival. Use say=now for earlier text. "
        "Stop cue keeps the mark. On needs a visible target from Marks or Parts.",
        (
            "cue -> halo 68 42 @mint | Watch the center.",
            "fly 68 42 ms=1250 bend=-80 drift=6 seed=37",
            "fly on 1@1 ms=1200 drift=0",
            "hover height=7 rate=8 drift=2 seed=37 ms=3000",
            "cue bend=-90 drift=6 seed=37 ms=1200 -> pulse 65 42 @mint",
            "cue flight=figure8 radius=108 ms=2850 -> star 55 48 @gold",
            "cue flight=triangle radius=88 ms=2900 -> ring 50 42",
            "cue fly 23 42 ms=1200 -> arrow 67 44 | Look here.",
            "cue flight=glide face focused -> point 56 47 size=30 angle=auto gap=14",
            "cue flight=orbit radius=128 say=now -> ring 57 46 | Follow my eyes.",
            "cue look 68 32 -> path 21 65 42 44 68 32 @gold | Follow the path.",
            "cue -> label 55 50 | Axle | This is our axis.",
            "cue on 1@1 right -> pulse @sky | The right edge.",
            "cue on rotor.blade -> point size=26 angle=auto | Here is one blade.",
            "cancel 1",
        ),
    ),
    "Draw": (
        "Point accepts size=12–120, angle=auto or degrees and gap=0–96. Label takes up to 64 characters. Region changes the 2D area and clears ink.",
        (
            "arrow 72 38 | Check the top corner.",
            "halo 18 20 43 44 @mint",
            "point 34 35",
            "point 44 45 size=32 angle=auto gap=16 @sky",
            "label 44 45 @gold | Rotor blade",
            "path 24 64 34 57 48 62 58 39 @sky",
            "heart 65 52 @pink",
            "frame 23 29 45 52",
            "ring 71 52",
            "highlight 17 32 43 36 @gold",
            "line 32 29 63 41",
            "region 10 15 85 72",
            "screen",
        ),
    ),
    "Motion": (
        "Aim at x y. For a moving trail give its start and end. Still marks and trails last up to 24 seconds.",
        (
            "comet 25 45 60 52 @sky",
            "pulse 48 46",
            "trail 20 60 73 49",
            "arc 20 60 73 49",
            "beam 35 60 68 60",
            "star 45 37",
            "spot 53 38",
        ),
    ),
    "Edit": (
        "Use the current ID@revision in Marks. Move by center. Resize by percent or width and height. Edit text on labels only. Check the new revision after each change.",
        (
            "move 1@1 55 42",
            "resize 1@2 125",
            "edit 1@3 @gold | Rotor blade",
            "remove 1@4",
            "restore 1@5",
            "edit 2@1 x=55 y=42 size=30 angle=auto gap=12 @sky",
            "resize 3@1 28 14",
            "edit 4@1 width=5 @mint",
        ),
    ),
    "Follow": (
        "Use exact refs from Marks or status. Attach follower first, then target. Keep preserves spacing. Slide uses x y and seconds. Part handles include their creation ID.",
        (
            "attach 2@1 1@1",
            "attach 3@1 1@1 top 0 -6",
            "attach 4@1 1@1 keep",
            "look_at 1@1",
            "slide 1@1 72 48 1.2",
            "orbit 1@2 radius=148",
            "detach 2@2",
            "attach 2@3 rotor.blade",
            "look_at rotor.blade",
            "look_set rotor.blade 1@1",
            "release_gaze",
            "stop_motion",
        ),
    ),
    "Layers": (
        "Undo and redo act on the current drawing layer. Remove uses the original drawing ID. Clear erases all unlocked ink together.",
        (
            "layer notes",
            "lock notes",
            "unlock notes",
            "back notes",
            "front notes",
            "hide notes",
            "show notes",
            "layer main",
            "undo",
            "redo",
            "remove 1",
            "clear",
        ),
    ),
    "Turbine": (
        "Build takes seconds. Stage, flow and explode use 0–100. Focus on guide, shaft, runner, blade, housing or water.",
        (
            "build 6 | Watch the runner come together.",
            "focus blade | Follow one blade.",
            "flow 32",
            "part housing off",
            "explode 65",
            "part housing on",
            "flow 80",
            "spin auto",
            "stage 52",
            "focus water",
            "turbine 55 43 46",
        ),
    ),
    "3D sketch": (
        "Start with sketch. Name each part. Use x y z from −100 to 100, then size or radius. Repeat around x, y or z.",
        (
            "sketch 50 45 65",
            "ball hub 0 0 0 13 @gold",
            "rod spoke 10 0 0 66 0 0 3 @sky",
            "repeat spoke 6 z",
            "hoop rim 0 0 0 66 2 @mint",
            "drive all z",
            "spin 35",
            "block box 0 0 0 15 20 10",
            "stroke wire 0 0 0 0 50 20 30 50 40",
            "shift box 24 22 30",
            "drop box",
        ),
    ),
    "Rig": (
        "Start with a sketch. Pivot uses original coordinates. Parent carries a child. "
        "Motor uses signed degrees/s. Parts → Links previews a connection. Use current IDs.",
        (
            "sketch 50 48 68",
            "rod arm 0 0 0 48 0 0 3 @sky",
            "block paddle 48 0 0 6 28 8 @gold",
            "pivot arm origin",
            "parent paddle arm",
            "motor arm z 35",
            "motor paddle x -120 local",
            "turn paddle y 25 parent",
            "motor paddle stop",
            "parent paddle none",
            "pivot arm center",
            "link A.main.speed B.tail.speed gain=-7/3 axis=x",
            "unlink pair restore",
            "link next.speed W.wheel.speed via=roll gain=1/2 axis=z",
            "link next.accel N.needle.lean via=tilt gain=-1/5 clamp=-38,38",
            "unrig paddle",
            "unrig all",
        ),
    ),
    "Spin": (
        "Each line is a draft. The pink tip turns locally about Z while the whole assembly turns about Y. "
        "Trace shows three views of the same moving point. Use rotate for a step, omega for a continuous rate.",
        (
            "sketch 45 49 59",
            "ball tip 60 0 0 6 @pink",
            "pivot tip origin",
            "motor tip z 36",
            "omega all 0 36 0",
            "trace tip 10",
            "project tip yz",
            "project tip all",
            "trace tip off",
            "motor tip stop",
            "orient all 0 0 0",
            "rotate all axis 0 1 1 45",
            "omega all 0 15 30",
            "motor all stop",
        ),
    ),
    "View": (
        "Applies to the current 3D object. Glide to screen x y, width %, seconds. View sets yaw and pitch in degrees. Off removes 3D.",
        (
            "glide 72 36 45 1.5",
            "view -38 17",
            "spin 25",
            "pause",
            "play",
            "focus none",
            "explode 48",
            "off",
        ),
    ),
    "Assets": (
        "Orrery uses a Blender sprite with an AGB shader treatment. Custom assets must be loaded at launch.",
        ("orrery 32 40 64 47",),
    ),
}


def next_id(used):
    """Show the caller a fresh numeric suggestion. Only admission reserves an ID."""
    return str(next(i for i in range(1, len(used) + 2) if str(i) not in used))


def guide(*, image=False, mesh=(), used=()):
    """Describe only attached external assets. Do not disclose paths or operator text."""
    topics = {title: dict(hint=hint, examples=list(rows)) for title, (hint, rows) in TOPICS.items()}
    assets = topics["Assets"]
    if image:
        assets["examples"].append("image 54 40")
    if mesh:
        name = "runner" if "runner" in mesh else mesh[0]
        assets["hint"] = (
            "Use model for the loaded mesh. Select a named layer to point or spin. "
            + ", ".join(mesh)
        )
        assets["examples"] += [
            "model 50 48 58",
            f"focus {name}",
            f"drive {name} x",
            "spin 32",
            f"part {name} off",
            f"part {name} on",
            f"pivot {name} center",
            f"motor {name} x -45",
        ]
    if len(mesh) == 1:
        assets["examples"].append("dial rotor -72")
    return dict(
        brief=BRIEF,
        next_id=next_id(used),
        entry=dict(
            numbered_line_required=True,
            auto_id="Windows bar only when Auto ID is checked. Number all pipe and rehearsal cues.",
            window="Drag to window picks a visible client. Shift on release requires a distinct native control. "
                   "Drag to object picks one accessible item. Wait for verification. "
                   "Read window.tag before sending "
                   "window TAG arrow 50 50 or window TAG cue -> point 50 50 | Here. Use object % when "
                   "scope is object and client % otherwise, in Screen mode. "
                   "Release drops pins. Detach ID@revision freezes one. A lost tag cannot be reused.",
            repeated="Same ID and cue do nothing. Use a fresh ID only for a deliberate new action.",
            scenes="Windows Scenes keeps a reviewed file inactive until Show and Play. With a loaded scene use "
                   "recall TAG on a blank layer or add_scene TAG for selected 2D drawings in the same region. "
                   "Use the exact scene.tag. Stop with stop_scene PLAY_ID. Send numbered lines when attached. "
                   "Check scene.play.sent and current marks and parts for the new IDs. File choices remain local.",
            dial="On Screen with no model, use dial orbit 12 or dial rotor -72 for one loaded Z-axis mesh. "
                 "Use the current dial.ref for dial ID@revision rate -24, pause, play, reset or dismiss. "
                 "Use a fresh command ID for an edit. Rates are whole RPM from -120 to 120. "
                 "A matching retry has no effect. The local slider previews until release.",
            gears="Start with dial gears 20 40 24 for A and B teeth, then A RPM. Read dial.ref. "
                  "Use dial ID@revision followed by rate RPM, teeth A B, unlink, select a or b, "
                  "link a.rpm b.rpm (or reverse), drop a or b, restore a or b, pause, play, reset or dismiss. "
                  "Use 18–48 teeth. The output rate is the negative input times driver teeth / output teeth. "
                  "Select changes the slider target only while unlinked. Restore never links automatically.",
            marks="Read marks in status. Use exact ID@revision and a new edit ID. Plain remove ID is permanent.",
            tracking="Use tracking.parts for model handles and tracking.centers for live positions. "
                     "look_at TARGET watches one identity. look_set A B [C ...] watches the mean of 2–8 visible "
                     "mark@revision or creator.part targets. Read tracking.gaze_set and resolved.watch. "
                     "Free with release_gaze. Ordinary comets already watch their moving heads unless locked. "
                     "Attach uses center by default, or top, bottom, left, right or tip. "
                     "Use keep or a signed offset pair. Slide takes 0.2 to 8 seconds.",
            compound="cue [fly x y] [look x y or look_at ref] [face name] [flight=swoop|glide|orbit|triangle|figure8] "
                     "[ms=350..3500] [say=now] -> drawing [| explanation]. Swoop accepts bend=-180..180, "
                     "drift=0..24 and seed=0..9999. Each centered path needs at least 900 ms, "
                     "accepts radius=24..240 and uses the drawing center instead of fly. "
                     "Use on ref [anchor] before -> for a visible linked target and omit drawing coordinates. "
                     "One cue ID is the drawing ID. Use a fresh ID for cancel ID. "
                     "Check compound in status. Stop cue keeps the drawing until removed or expired.",
            flight="fly x y or fly on REF approaches the chosen point. Optional ms=350..3500, "
                   "bend=-180..180, drift=0..24, seed=0..9999. For hover use height=0..24, rate=1..20 "
                   "in tenths of Hz, drift=0..12, seed=0..9999 and ms=500..4000.",
            route="route X Y [X Y ...] [curve=smooth|straight|bezier] [pace=even|ease] [ms=500..9000]. "
                  "1..8 points in current percentages. Defaults smooth, even, 3200 ms. "
                  "Path draws ink. Route flies Cinder from the current pose. "
                  "Manual Bézier uses a1=22,48 b1=36,18 on leg 1, etc. "
                  "Keep the owl inside the screen. Use Route → Load entry for local preview without sending. "
                  "Use stop_motion with a fresh ID to stop. Read route in status during flight.",
            motion="Route → Motion. Optional route fields only. timing=25,0,70,100 replaces pace with a cubic "
                   "time-distance graph. Both pairs are percentages. Times 5–95, separated by 5 or more. "
                   "Keep distance nondecreasing. Up to four layers: band1=wave,y,6,2[,phase] through band4. "
                   "Axis x, y, normal or along. Signed strength up to 48 reference px. Wave/noise use "
                   "0.1–10 Hz. Ripple/grain use 8–2200 px. Phase in degrees. Seed 0–9999 for noise/grain. "
                   "Use band2=bump,y,-35,60,6 for center 60%, half-width 6%. "
                   "spring=3,0.45,body sets Hz (0.5–8), damping (0.1–2), body or bands. "
                   "One ID, no live rewrites. All effects taper to each stop. Status route.motion gives nominal "
                   "path speed and acceleration. Try Route → Motion → Float → See layers → Play locally. Use ticked rows only. By distance changes the plot, never the command.",
            flow="flow stream|particles|wave X0 Y0 X1 Y1 [X2 Y2 ...] speed=110 ms=24000 @mint. "
                 "Explicit start, 1-8 destinations, current region, smooth/straight/bezier as in route. "
                 "Use Route to preview. Stream spacing=52 width=4. Particles density=32 spread=12 trail=16 seed=37. "
                 "Wave amp=15 wavelength=105 width=4. Speed is signed in 1280x720 design units per second. "
                 "Read flows from status. Use flow pause|resume|reverse|stop ID@revision or flow speed ID@revision -90. "
                 "Use flow edit ID@revision STYLE ... without ms to keep the deadline. A retry needs the same ID.",
            route_cursor="Desktop handles default off. A person can enable Grab on screen or Virtual cursor "
                         "for up to 60 seconds with Route shown. Virtual keeps click-through. "
                         "When status includes route_cursor, use {cursor:{token,target,x,y}} with a fresh "
                         "token to edit p1..p8, or a1/b1 etc. in Bézier. Coordinates are percentages. "
                         "Each edit is preview only. No cursor request arms a mode or sends a flight.",
            gesture="Choose Teach → Example → Show → New practice ring → Play once. Or teach from selected Record cues rows or a verified numbered entry. "
                    "Review first. Send gesture TAG on ID@revision or gesture TAG on creator.part. "
                    "The current gesture tag comes from status. Stop with stop_scene PLAY_ID. "
                    "Changing target requires a fresh ID. Keep retries identical.",
            property_links="Parts → Links. Read motion3d.parts for visible creation handles and property_links "
                         "for current IDs and effective values. Use link A.main.speed B.tail.speed gain=-7/3 axis=x "
                         "for signed deg/s. Or arm one route with link next.speed W.wheel.speed via=roll gain=1/2, "
                         "next.accel to .lean via=tilt, next.offset_x or next.offset_y to .lean via=deflect. "
                         "Gain and bias accept signed decimals or ratios. Optional clamp=LOW,HIGH uses output units "
                         "(±720 deg/s or ±60 deg). Choose a local or parent axis with axis=z space=local. "
                         "No caption. Unlink LINK_ID holds. Unlink LINK_ID restore resumes the earlier motor. "
                         "Retry using the same command ID. A new link after Stop needs a fresh ID.",
            motion3d="Use motion3d.parts for exact creation IDs, axes, speeds, pivots and parents. "
                     "Use motor PART axis degrees/s or turn PART axis degrees, then optional local or parent. "
                     "Signed rates and turns are limited to 720 in either direction. Pivot takes center, "
                     "origin or three original coordinates. Parent takes child then parent or none. "
                     "Motor PART stop holds the current pose. Unrig PART or all restores authored motion. "
                     "For the outer assembly use all. Rotate PART z 45 and rotate PART axis 0 1 1 45 accumulate. "
                     "Omega PART 0 15 30 is ONE rate vector in degrees/s. Rotate and omega default to parent. "
                     "Orient PART 30 45 90 sets and holds an absolute X then Y then Z rotation in parent space. "
                     "Trace PART 10 keeps up to ten seconds of rendered points. Project PART xy, xz, yz, all or off.",
        ),
        topics=topics,
        faces=FACES,
        colors=list(COLORS),
        mesh_layers=tuple(mesh),
        image_available=bool(image),
        manual="for_skydiver.md",
        operator_manual="docs/notes/aurora_buddy_live_ink.md",
    )
