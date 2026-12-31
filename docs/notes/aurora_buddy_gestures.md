# Teach Cinder a gesture

[Launch Cinder](../../launch_cinder.cmd) · [Standalone setup](../../README_LITTLE_BUDDY.md) · [Record cues](aurora_buddy_reusable_scenes.md#record-cues) · [Compound cues](aurora_buddy_compound_cues.md) · [Assistant instructions](../../for_skydiver.md#teach-a-gesture)

A gesture is a short sequence that a person can review, edit and use on a new target. A scene can rebuild a diagram. A gesture leaves the current diagram in place and draws attention to a part you choose. Use a Windows checkout with **Teach** beside **Scenes**. The older Preview 442 ZIP predates these controls.

## Try it in a minute

1. Click **Teach** beside **Scenes** on the main bar. In Compact, choose **Expand** first.
2. Click **Example** and read the two steps from the [included gesture](../../assets/little_buddy/show-and-loop.gesture.json). The example is already reviewed.
3. Click **Show** at the top. Then click **2 New practice ring** below the steps. A blue ring appears already selected. Its countdown is beside the controls. If the ring expires, use the same button to create another.
4. Click **3 Play once**. Cinder approaches with a pulse and flies a figure eight while the glove points at the ring. **Stop gesture** cancels the remaining steps. The marks already drawn keep their usual expiry.
5. For a different target, enter `second star 30 52 @gold` in the main box and send it. Click **Choose target → second@1 → 3 Play once**. **Hide** disarms the overlay. **Exit** ends the session.

The practice ring is an ordinary numbered drawing. Cinder reselects it while it is still available. Playing on a target twice takes a deliberate fresh play ID. No ID entry or menu is needed for a first practice run.

## Teach from something you did

- **From a take.** Start **Scenes → Record cues** on a blank, shown layer. Send the commands below, waiting a few seconds between them. Choose **End take**, select both rows and press **Teach gesture**. **Play take** runs the original recording instead. The original recording stays available in Scenes. Save the recording and the gesture separately if you want both.
- **From a previous command.** In the same session open **Teach** with no recorded rows selected. Put a previously accepted numbered line in the main entry, including its original ID. Choose **Add sent line** without pressing Enter. Cinder compares the parsed command with the original receipt. No command runs. Add another distinct line the same way. Do this before Exit.
- **From a file.** Use **Scenes → Open…** for a saved recording and select its rows. Use **Teach → Open…** for a saved gesture. An open file never starts playback. Review text before using or sharing it.

```text
a cue face happy ms=1050 bend=-83 drift=8 seed=37 -> pulse 35 48 @mint | Watch the center.
b cue face curious flight=figure8 radius=105 ms=2850 say=now -> point 35 48 size=29 angle=auto gap=12 @gold | Same target, different path.
```

Only explicit **Record cues** keeps a take. For normal commands Cinder stores command digests and which IDs were accepted directly. It cannot reconstruct an unknown line from the ID alone. An unplayed scene step, declined edit or altered command cannot supply a direct receipt. No keyboard, window, microphone or desktop recorder runs.

## Review and change the gesture

The copy uses one step per line. The first number is the start time in milliseconds. The first step starts at 0, and later steps must increase through at most 18000. Select one to six distinct rows in recorded order. Times shift to the first selected step. Equal timestamps or a span above 18 seconds produce a clearly marked draft with 3.5-second spacing. **Even timing** applies that spacing explicitly.

Edit the time, flight, face, text or drawing style in the drawer. A short example follows.

```text
0     fly ms=1100 bend=-70 drift=6 seed=37
1400  hover height=7 rate=8 drift=2 seed=37 ms=1700
3300  cue flight=triangle radius=95 ms=2800 face happy -> point size=26 angle=auto @gold | Right here.
```

Press **1 Review**. Inspect the resulting steps, then **Save as…** to a new JSON file or choose a target and play. A changed draft needs review again. **‹ Scenes** returns to the take. **Discard** inside Teach removes only the gesture draft and staged gesture. It never deletes a file.

Supported steps include fly, hover, look, orbit, face, say and single-center marks such as pulse, point, star, halo, arrow, ring, frame, highlight, spot, heart and label. At least one step must use the selected target. Ordinary centered drawings become compound cues. The original center, explicit flight destination and gaze coordinates are removed. Cinder picks a fresh approach and watches the chosen target. A standalone fly lands beside the target at its current location. A following mark or orbit continues to track it. Hover stays at its starting position for the duration.

Arbitrary paths, two-corner boxes, imported pictures, model edits, layer operations, temporary dials, window picks and other play commands cannot become steps. Use a full scene for those supported there. Caption and label text stays literal, including any IDs or names you typed into the text.

## Motion controls

A [route](aurora_buddy_routes.md) has fixed stops in an area. Keep it in a recorded scene. Teach takes steps that can be rebound to a fresh target. A route, its preview and the act of dragging a waypoint do not supply such a step. Use [Motion](aurora_buddy_motion.md) for independent timing curves, four layers and a spring.

| Control | Values | Effect |
| --- | --- | --- |
| `fly 68 42` or `fly on beacon@1` | Optional `ms=350` to `3500`, default 1830 | Swoop to a percentage point or approach a current target. |
| `bend=-80 drift=6 seed=37` | Bend −180…180, drift 0…24, seed 0…9999 | Bend is perpendicular to travel. Drift mixes smooth waves. The same seed and starting conditions reproduce the path. Both fade at the endpoints. |
| `hover height=7 rate=8 drift=2 seed=37 ms=3000` | Height 0…24, rate 1…20 tenths of Hz, drift 0…12, seed 0…9999, duration 500…4000 ms | Rate 8 means 0.8 cycles per second. Set drift to zero for even bobbing. |
| `cue flight=swoop` or `flight=glide` | 350…3500 ms, default 1640 | Swoop accepts bend, drift and seed. Glide is direct. |
| `flight=orbit`, `flight=triangle`, `flight=figure8` | 900…3500 ms, default 3100. Radius 24…240, default 140 | Approach a centered mark and follow one circuit. Omit the fly destination. |

A seed chooses variation within the existing motion model. It does not control the target. The screen margin, short-flight limits and Steady mode remain active. These paths move the avatar. For 3D pivots, rotations and inherited motion see [part controls](aurora_buddy_part_motion.md).

## Rehearse without displaying anything

The following PowerShell example prints the gesture tag and then uses it in a local rehearsal. Choose a new PNG name. The repeated play line is intentional.

```powershell
$file = 'assets\little_buddy\show-and-loop.gesture.json'
$info = .\launch_little_buddy.cmd --live-ink --ink-guide --ink-gesture $file | ConvertFrom-Json
$tag = $info.gesture.tag
@"
{"at":0,"line":"beacon ring 60 45 @sky"}
{"at":0.5,"line":"go gesture $tag on beacon@1"}
{"at":0.6,"line":"go gesture $tag on beacon@1"}
{"at":8}
"@ | .\launch_little_buddy.cmd --live-ink --headless --ink-gesture $file --frame gesture.png
```

Expect two accepted input lines and one duplicate. The gesture reports two steps sent and a finished play. The first play reserves a parent ID and one child per step in the same 320-command session. A repeat with the same ID and content never replays. Changing the tag, target or anchor under that ID fails. An intentional repeat on the same target drafts a fresh ID for a separate Send.

For an attached sender, the person chooses `--ink-gesture FILE.json` at launch. Check `gesture.tag` in status. Send `ID gesture TAG on ID@revision` or `ID gesture TAG on creator.part`. A mark also accepts left, right, top, bottom or tip after its reference. Use `ID stop_scene PLAY_ID` to interrupt. The existing command never accepts a filename. A 3D target requires its current rendered projection.

Target loss, a changed revision, a new display, Stop, session expiry and manual corrections cancel remaining steps. Reserved IDs stay spent. The existing active layer, eight-mark capacity, redo history, operator control and session deadline are checked before starting. Retarget deliberately after a loss. Saved gestures have no active target, drawing ID, original screen location or permission to act on another app.
