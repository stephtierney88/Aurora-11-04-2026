# Reusable Cinder scenes on Windows

[Orbit Lab](aurora_buddy_rotation_lab.md) is a third playable example. A selection saves the rotation settings and current joint pose. Trace history starts empty. [Live window tags](aurora_buddy_window_tracking.md) cannot be saved. Detach visible pins to freeze them first.

**Rotor links** and **Flight instruments** demonstrate [typed property links](aurora_buddy_property_links.md). A model selection keeps direct rates and earlier motor settings for Restore. Record the cues to keep a flight and its links together. Selection refuses waiting or in-flight links. Playback remaps the part and link IDs. Ending a scene releases its pending flight inputs. Stop also retires its direct links.

[Live Ink](aurora_buddy_live_ink.md) · [Command examples](../../for_skydiver.md#reuse-a-scene-on-windows-440) · [Runtime map](../../aurora_reference_maps/runtime/workflow-map.md#reusable-scenes) · [Control map](../../aurora_reference_maps/ui/workflow-map.md#scenes-drawer) · [Tests](../../tests/test_buddy_live_ink_scenes.py) · Review (development reference omitted from this snapshot)

A recorded [path flow](aurora_buddy_flow.md) gets a new ID when the scene runs. Pause, speed, reverse, edit and stop can refer only to an earlier effect in that recording and must match its current revision. A preview never enters a scene. Interrupting a scene clears the effects it owns.

A recorded [flight](aurora_buddy_motion.md) retains its timing, active signal slots, seed and spring. Local preview and muted rows stay out of the recording. For [gaze sets](aurora_buddy_attachments.md#watch-a-set) record the targets first. Playback remaps every member to the new scene IDs and leaves caption text unchanged.

## Try the clock

Open [Cinder](../../launch_cinder.cmd) and select **Scenes → Examples**.
Choose **Three hands · selected clock** for the moving model and a linked ring.
Choose **Three hands · guided tour** for a 15.3-second lesson using the same
geometry with four explanations. **Moon lesson** uses the earlier 22-second
[compound cue sheet](../../assets/little_buddy/compound.jsonl).

Review the rows. Use the horizontal scrollbar for long captions.
**Show** starts the local display. **Play** admits the scene once on an
empty canvas. A 3D sequence waits for renderer preparation. The session
clock continues during setup. Compact keeps the stop buttons visible.

Watch the comparison (development reference omitted from this snapshot)
· [Clock selection](../../assets/little_buddy/three-hands.scene.json)
· [Guided tour](../../assets/little_buddy/three-hands-tour.scene.json)
· [Source sheet](../../assets/little_buddy/three-hands.jsonl)

Review a staged example with the layer off (development reference omitted from this snapshot)

## Choose what to keep

| Goal | Controls | Saved content |
| --- | --- | --- |
| Keep a diagram | **Pick marks → Review selection → Save as** | Selected visible drawings, styles, label text, relative attachments, layer order and locks. |
| Keep a mechanism | Include the **3D** row in the selection | The entire model including hidden parts, camera settings, parent relationships, pivots, motor speeds, sampled joint poses and pause state. |
| Keep an explanation | **Record cues → End take → Save as** | Accepted commands and their timing from the first accepted line, including labels and explanations. |
| Use a prepared lesson | **Open** or **Examples** | A checked in-memory choice awaiting an explicit play. |

**Save as** writes a new JSON file. Existing names are refused. Opening,
picking, reviewing and recording never write automatically. Save before Exit
or the session deadline. **Discard** drops the local choice without deleting
a saved file. A selection with unsaved changes must be saved or discarded
before replacing it.

### Pick marks and the current model

Click rows to select or deselect them. Select the leader of each follower
and the model if the leader is a projected part. **Refresh** reloads the
current choices after a revision, expiry or model change. The selection
uses current geometry and the latest label text. Removed, hidden and lost
drawings, prior explanation text and deleted parts stay out.

A selection stores the authored endpoint of a slide, shift or glide.
It samples the current rigid joint poses and drive phase. It uses the current
build percentage to one decimal place. In-progress stroke, pulse or sprite
animations start fresh. A moving model continues from the saved pose after
explicit Play. A paused model stays paused. Steady remains a local control.

**Add layers** places a 2D selection alongside current work. Use the same
screen or region. The copied layers receive independent names, and the
previous active layer is restored. Existing locks and redo branches stay
intact. The old eight-layer and eight-mark limits apply across the result.
A path consumes a mark slot for each segment. If there is no room, nothing
is added.

### Record cues

A committed [route](aurora_buddy_routes.md) counts as one recorded line, even with eight stops. The starting position is sampled at play time. Edits, the dotted preview, and a duplicate Send add no rows. Leave room for the flight before sending a replacement movement.

To keep a short motion and apply it elsewhere, select one to six steps from the completed recording and click [Teach gesture](aurora_buddy_gestures.md). **Play take** plays the full original sequence. Show preserves your selected rows for the same recording. A different recording clears the selection. A new **Teach** shortcut also opens the gesture drawer. It has its own Review, Save as and Discard controls. The two documents share one playback slot and one ID ledger.

Start with a blank, shown canvas. Record cues collects accepted local
commands in memory. It omits drafts, refused commands and matching
retries. **End take** lets you inspect the result. Hide and Clear end
collection and keep a valid take for review. The explicit recording limit
is 256 distinct steps. No key logger, microphone or screen recorder runs.

A take includes the text and actions that produced the sequence, including
marks later removed. Review it before sharing. For a clean final diagram,
use **Pick marks** instead. The scene carries no desktop pixels, filenames,
login state, command ledger, device settings, listener or running timer.
A user can still put private information in a label or caption.

## Play, interrupt and retry

- **Play** needs a blank canvas. A timed sheet may contain layer changes,
  Clear or Undo. An occupied canvas is refused. Save existing work before
  using the operator's **Clear** or **Hide → Show** to reset the surface.
- **Stop scene** drops the remaining steps and the scene's active guidance.
  Existing drawings retain their original expiry. An already placed model
  remains editable. Use `pause` to freeze motors, `off` to remove the model,
  or **Hide** to end the projection. A separate Skydive task has its own Stop.
- An accepted manual correction, including **Stop cue** for the current
  presentation, ends the remaining sequence. Invalid input and a repeated
  ID do not interrupt a valid run. A step one second late is dropped along
  with the remainder. Stop remains available when all command slots are used.
- A second play needs a fresh ID. **New play** drafts that ID and waits for
  Send. Retrying the original request cannot restart text, reset an expiry
  or append another layer. Check the receipt if unsure.
- One parent and every step reserve IDs together in the 320-command session
  ledger. The remaining IDs stay consumed after Stop, Hide or a delivery
  fault. Each accepted play gives drawings and projected parts fresh IDs.
  Use **Marks**, **Parts** or status to read the new references.

## Commands and linked assets

With a reviewed file in the bar, replace `TAG` with its 16-character tag.
Use `go recall TAG` on a blank canvas, `place add_scene TAG` for a 2D
selection or `halt stop_scene go` to stop that specific play. Auto ID is
available only for local entry. The attached sender always supplies IDs.
Only an operator can choose a file. Do not put filenames in a cue.

A PNG is identified by the loaded RGBA pixels and dimensions. A Blender
export is identified by its validated data. The built-in atlas and turbine
foil data are checked when used. Supply the original user assets with
`--ink-image` and `--ink-mesh`. A document cannot select a path or supply
scripts, a URL or a replacement image. Its digest detects changed content.
It cannot establish authorship. Review unfamiliar scenes before playing.

From the repository root in **Windows Command Prompt**, choose new output
names. The first command inspects a file without displaying anything.
The second writes one final transparent PNG. The third converts a numbered
JSONL sheet. The fourth stages a file for an attached sender and waits
for the operator to select Show.

```bat
launch_little_buddy.cmd --live-ink --ink-guide --ink-scene assets\little_buddy\three-hands-tour.scene.json
launch_little_buddy.cmd --live-ink --headless --ink-scene assets\little_buddy\three-hands-tour.scene.json --frame clock-final.png
launch_little_buddy.cmd --live-ink --headless --ink-save-scene my-clock.json < assets\little_buddy\three-hands.jsonl
launch_little_buddy.cmd --live-ink --ink-stdio --ink-scene my-clock.json
```

The existing headless JSONL route works without scene flags. In the
attached controller, `{"status":true}` includes `scene.tag`, asset hashes,
step count and any `scene.play` progress. Commands and text stay out of
receipts. Headless scene admission counts the parent as well as its steps.
3D cues that need a projected point require an actual current model frame.
Use `--frame` to supply one during rehearsal. Inspection checks the logical
structure only.

## File and safety boundaries

`cinder-scene-v1` accepts a selection, a sheet or a recording. Maximum
384 KiB, 256 distinct steps, 512 characters per command and 30 minutes
in nondecreasing whole milliseconds. The sheet importer accepts the
existing `at` field in seconds to millisecond precision and a final time
without a command. Repeated identical IDs collapse, conflicting repeats
are rejected. Saved steps use canonical `g1`, `g2` and later IDs, and all
references must stay inside the file. Nested scene controls are refused.

The player validates a complete recipe on an isolated clock. It checks
assets again when a layer is rebuilt and checks identity, time and
ownership during delivery. A missing model frame never supplies a guessed
live point. The bar disarms on an unexpected delivery failure. Ordinary
drawing expiry, model limits, speech bounds and operator controls remain
in force. This Windows implementation has no browser or app target binding.
