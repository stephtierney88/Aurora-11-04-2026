# Live Ink · Cinder on a transparent desktop

[Start](../../README_LITTLE_BUDDY.md) [Field guide](../../for_skydiver.md) [Owners](../../aurora_reference_maps/runtime/workflow-map.md#live-ink) [Bar](../../aurora_reference_maps/ui/workflow-map.md#live-ink-bar) [Tests](../../tests/test_buddy_live_ink.py) 433 (development reference omitted from this snapshot) [Queue](aurora_runtime_roadmap.md#current-queue).

## Quick start

[Cinder](../../launch_cinder.cmd) or `launch_little_buddy.cmd --live-ink` (Windows).
Close other controllers first. Cinder takes the Buddy and visual leases.
**Show** starts 180 seconds on the primary display.
Use `--seconds 300` for five minutes or choose 15–1,800 seconds. From a fresh
local bar, **2D demo** runs [20 seconds](../../assets/little_buddy/first-flight.jsonl)
with 22 seconds left. **3D demo** plays the [30s turbine](../../assets/little_buddy/riverlight.jsonl)
with 45 seconds left and the optional renderer. Manual entry interrupts. Both
end hidden. No provider, recording, desktop capture, sound or input injection.

**Guide** has 13 topics, editable examples, `for_skydiver.md` and
**Copy brief**. Only Copy brief replaces clipboard text. A row fills the
entry. Check its ID, then press Enter once. **Guide → Cues** combines flight,
gaze, a drawing and timed text. Use **Draft cue** in Marks or Parts.
**Stop cue** leaves the drawing. [Examples and controls](aurora_buddy_compound_cues.md).
**Scenes** saves [marks and lessons](aurora_buddy_reusable_scenes.md). Review, Show, then Play.
**Add layers** keeps older marks. Give live helpers the goal, time limit and context.
Never assume shared history, files or guide access.
[Drag to window](aurora_buddy_window_tracking.md). [Spin](aurora_buddy_rotation_lab.md) [Dials](aurora_buddy_speed_dial.md) [Gears](aurora_buddy_gears.md) [Teach](aurora_buddy_gestures.md) [Route](aurora_buddy_routes.md) [Flow](aurora_buddy_flow.md).
See [Skydive settings and steering](https://learn.chatgpt.com/docs/features/skydive)
and [OpenAI's Windows guide](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows).

**Compact** keeps Type, Expand, Hide, Exit and the session timer. Minimizing the bar
disarms the drawing. **Hide** clears projection and closes its renderer.
**Clear** on the bar discards the scene, including protected ink, and advances
the generation. Command `clear` respects locks and clears 2D ink. IDs remain
reserved through Clear, Hide and Show. Only a new controller starts a new ID
space. **Exit**, closing the bar or Esc with the bar focused ends the session.
A separate Skydive task needs its own Stop and mic check. No automatic retry.

## Local command entry and timing

On Windows, **Type** in Compact exposes the entry, preview and result. **Fold**
closes just that row. **Expand** restores the main controls. With **Auto ID**
on, type `point 44 45`. The entry previews the proposed ID and 2D position
in primary-display pixels. A path shows its first and last points. This is a
coordinate conversion only. Nothing clicks or samples the desktop. A preview
does not reserve a cue, establish a target or guarantee acceptance.

Send or Enter submits once. Check the accepted ID before using `remove`.
Re-entering the same normalized instruction without an ID reuses its most
recent matching receipt for this controller, even after expiry, Clear, Hide
or a region change. A duplicate leaves the line selected. Use **Repeat · Fresh ID**
and then Send for an intentional new action. This applies to repeated undo
and layer commands too. Never use a new ID to recover an uncertain delivery.
Numbered lines keep their authority. If both readings are legal, for example
`layer clear`, the bar asks for an explicit prefix or Auto ID off. The pipe,
demo, rehearsals and attached bar keep the numbered grammar.

The clock turns amber at 30 seconds and red at 10, with a text warning in
both layouts. Only the person at a default local session may select **+1 min**
during its last 60 seconds. Each press adds one minute, up to 30 minutes from
first Show. No automatic extension, new cue lifetime or extra ID budget.
Explicit `--seconds`, attached input and demo playback cannot extend.
Time runs while hidden. Nothing here changes an external session or its costs.

## Smaller pointers and readable labels

Use `1 point 44 45 size=32 angle=auto gap=16 @sky` or keep the original
`1 point 44 45`. Size 12–120 defaults to 55. Gap 0–96 defaults to 0.
Both scale from a 1280 × 720 canvas. Angle −360 to 360 defaults to 35 degrees,
measured counterclockwise from right. Explicit angles can clip. Auto tries
clear sides and may increase the gap at an edge. The underlying point and
gaze stay anchored. `2 label 44 45 @gold | Rotor blade` draws a one-mark
callout with a dark backplate and up to 64 printable characters. It uses the
current layer and usual 24-second expiry. It leaves speech and gaze alone.
By default its anchor is fixed. Labels try to avoid the controller, owl, other
labels, gloves and 3D area. With no free space, overlap remains possible.
Undo, redo, hide, locks and `3 remove 2` operate on the mark. Only Little
Buddy ink is affected. Offline review (development reference omitted from this snapshot).

## Edit a single mark

Open **Expand → Marks**. Use the list, exact ID search or the Map view.
Draft changes and press **Apply** once. `move 7@1 65 40` with Auto ID on
moves the center of drawing 7 at revision 1. The attached status and headless
report expose `marks` without label text. See [editing, resizing and
restoration](aurora_buddy_mark_edits.md) for all options and failure behavior.

[Link and move drawings](aurora_buddy_attachments.md) in Marks → Target.
Use Attach, Watch, Orbit or Slide. A mark can follow another drawing or a
named local 3D part. Status separates authored geometry from live positions.
[Parts](aurora_buddy_part_motion.md) controls independent motors, pivots and parents.
**Guide → Rig** has an example.

## Pick a rendering path

- **Quick indication.** Use Grid and a stroke, pulse or smart arrow. Coordinates
  describe the screen at that moment. An app can move underneath, so remove or
  redraw after a change. Shared targets (development reference omitted from this snapshot) have their
  own identity and loss checks. This bar does not bind or capture outside apps.
- **Fresh sketch.** Place a hub and a single spoke. Repeat around an axis,
  add the rim, turn it, then glide it to free space. Shape growth, shifts,
  repeated geometry and gaze run locally. A sketch holds up to 24 named
  solids with 128 instances. The included 2D vector tools have independent
  ordering, undo and hiding. SVG files and scripts are outside this format.
- **Detailed mechanism.** One prepared scene shares the screen with marks,
  a bubble and the pet. The worker keeps one request and the latest result.
  Stale moving frames and old scenes cannot supply current anchors. **Steady**
  reduces motion. **Warm 3D** starts the context early. **Guide → Reuse still
  frames** skips unchanged uploads. Even displays at least 3,200 px wide use
  half-size drawing with 2× upload unless **Full pixels** is on. Live 3D
  samples up to 768 px wide, prepared PNGs up to 1,152.
  [Rendering, fallback and timing](aurora_buddy_rendering.md).
- **Browser lesson.** Build a single offline file with
  `python -B tools/build_buddy_lab.py NEW.html`. Open in a WebGL2 browser and
  choose **Build it**. This portable view has its own drag, pause and layer
  controls. The teal guide, spinning runner and water streaks illustrate the
  principle of a [propeller turbine](https://www.energy.gov/cmei/water/types-hydropower-turbines).
  They do not predict flow, torque or power. The interactive file and a silent
  scripted example accompany the private review.

## Local setup and assets

Use the Aurora Python environment with Pillow and Tk. For Live Ink 3D,
install Python Playwright as listed in
[optional dependencies](../../requirements-worker-browser.txt) and Google Chrome
with WebGL2. The worker creates and removes a temporary, offline, sandboxed
profile. It never connects to an existing browser profile. The portable
lesson embeds its own scripts. It requires neither Python nor Blender.

```text
launch_little_buddy.cmd --live-ink --ink-guide
launch_little_buddy.cmd --live-ink --ink-image art.png
launch_little_buddy.cmd --live-ink --ink-mesh parts.json --ink-guide
launch_little_buddy.cmd --live-ink --ink-mesh parts.json
```

Use one still PNG up to 8 MiB, 4,194,304 pixels and 4,096 pixels on either
side. Keep alpha for cutouts. The built-in orrery is a 24-frame Blender atlas
with a precomputed AGB Scene Look treatment. Its
[builder](../../tools/render_buddy_orrery.py) and
[optional AGB grading tool](../../tools/grade_buddy_atlas.py) are offline asset
preparation. No running AGB editor or Portal connection is involved.

To import a trusted Blender scene, group related geometry under clearly named
root objects, then use a new output filename. Review layer names before sharing.

```text
blender -b --offline-mode --factory-startup --disable-autoexec scene.blend --python-exit-code 2 --python tools/export_buddy_mesh.py -- NEW.json
```

Append `--selected` for selected visible meshes. The
[exporter](../../tools/export_buddy_mesh.py) evaluates one pose, positions,
normals, triangle indices and flat material colors. It bakes object transforms
and converts coordinates. It omits scripts, textures, rig animations and external
links. The [reader](../../aurora_buddy_water.py) checks identifiers, fields,
finite bounds and indices. Limit the file to 8 MiB, 80,000 triangles, 32 named
layers and 192 material batches. Blender export accepts at most 128 objects.
For a new scene see the [turbine builder](../../tools/build_buddy_turbine.py).
The runtime reuses [Three.js](https://threejs.org/docs/pages/InstancedMesh.html)
r186 from the local AGB vendor package with [its MIT notice](../../assets/little_buddy/three-LICENSE.txt).

## Attached stream and headless checks

`--live-ink --ink-stdio` accepts UTF-8 JSON lines over its launching process's
pipes. Keep stdin open and read replies. Wait for the local operator's **Show**
and the `ready` event before submitting a cue. Ask for available tools and
status, including loaded names, without revealing file paths. For example,

```jsonl
{"tools":true}
{"status":true}
{"line":"1 build 6 | Watch the shaft."}
{"line":"2 focus blade"}
{"line":"3 glide 72 40 40 1.3"}
{"stop":true}
```

These are separate exchanges. Wait for each reply and observable progress.
The separate `--ink-guide` command prints a catalog once and exits.
The attached path rejects stale reads at one second and generation changes,
and stops on invalid input framing, closed input or backlog. A cue reply
describes admission. It cannot prove a displayed pixel. No pipe instruction
arms the surface. Commands have an ID of 1–22 letters, digits, underscores
or hyphens and a 512-character line limit. Up to 320 distinct instructions
can be accepted. Duplicate decisions do not retime, redraw or speak again.

`--live-ink --headless` reads up to 511 lines, each up to 4,096 bytes.
Use nondecreasing seconds and optional commands. A final sample can advance
time without sending another cue.

```jsonl
{"at":0,"line":"a build 6"}
{"at":2,"line":"b focus blade"}
{"at":5.5}
```

For a transparent PNG, use a new filename. From Command Prompt in Aurora,

```bat
launch_little_buddy.cmd --live-ink --headless --frame NEW.png < assets\little_buddy\riverlight.jsonl
python -B tools/preview_buddy_live_ink.py NEW.mp4
```

The second command needs FFmpeg. Both outputs are simulated from the bundled
cue sheet. The movie includes a presentation background and no audio.
Neither command reads desktop pixels or certifies a live session.

## Platform boundary

The Windows layer uses an owned, non-activating, click-through
[layered window](https://learn.microsoft.com/en-us/windows/win32/winmsg/window-features).
The bar remains interactive. Display changes, ownership loss, projection
failure and sustained slow frames disarm it. Other topmost windows, protected
desktops and exclusive applications can obscure it. The standalone HTML
lesson rendered on Windows and macOS. The native Mac port is separate.
