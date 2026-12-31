# Fly, point and explain in one Live Ink cue

[Windows bar](aurora_buddy_live_ink.md) · [Operator guide](../../for_skydiver.md#fly-point-and-explain-on-windows-439) · [Runtime map](../../aurora_reference_maps/runtime/workflow-map.md#compound-cues) · [UI map](../../aurora_reference_maps/ui/workflow-map.md#compound-cue-controls) · Offline review (development reference omitted from this snapshot)

## Try it

To reuse the style and timing on a different mark or projected part, see [Teach a gesture](aurora_buddy_gestures.md).

Open **Cinder → Show → Guide → Cues**. Pick an example and check the
entry before pressing Enter once. With Auto ID on you can omit the first word
`tour` in this example.

`tour cue fly 25 60 ms=1200 face happy -> halo 70 40 @mint | Watch the center.`

The halo appears near the right side of the display. Cinder looks at it,
flies to the left and streams the words in a bubble on arrival. The coordinates
are percentages of the current screen or region from its top left.
The bar interprets a fixed grammar locally. The text after `|` is for
the audience. It does not invoke another agent or start a voice service.

**Stop cue** leaves the mark where it is. From a numbered command line,
`halt cancel tour` has the same effect while that cue is active. Use
`edit1 move tour@1 63 44` later to move the mark. `hide1 remove tour@2`
hides that revision and `show1 restore tour@3` restores it before expiry.
Plain `remove tour` permanently removes that drawing. A session stop or
a separate helper's Stop has a wider scope than **Stop cue**.

## Choose what moves

| Goal | Example with explicit ID |
| --- | --- |
| Let Cinder choose a nearby approach | `a cue -> arrow 67 44 \| Follow this edge.` |
| Glide and watch a separate point | `b cue fly 19 50 look 48 30 flight=glide -> ring 72 52` |
| Explain as soon as movement starts | `c cue flight=orbit radius=100 say=now -> pulse 55 50 \| Watch this loop.` |
| Trace three segments and watch the last tip | `d cue -> path 12 64 30 23 54 40 70 35 @pink` |
| Give a mark a title and an explanation | `e cue -> label 59 42 \| Axle \| This is the axis of rotation.` |

Examples are independent. Send one at a time. A new presentation can
interrupt an older one. Individual `fly`, `look_at`, `orbit`, `say`,
drawing, editing and layer commands still work.

- Put options between `cue` and `->` in any order. Use each option once.
  After the arrow choose one ordinary drawing. There are no nested cues,
  loops, general action lists or free-form code.
- `fly X Y` sets the destination. The default flight is `flight=swoop`.
  `flight=glide` takes the direct path. Either takes `ms=350` to `ms=3500`,
  default 1,640 ms. Swoop also accepts `bend=-80 drift=6 seed=37`.
  See [motion ranges](aurora_buddy_gestures.md#motion-controls) for limits and hover.
  `flight=orbit`, `flight=triangle` and `flight=figure8` use a point or box mark
  as their center. They take 900–3,500 ms, default 3,100 ms. Omit `fly`. The optional
  `radius=24` to `radius=240` defaults to 140 in the motion system's
  normalized units.
- The default gaze follows the drawing. Use `look X Y` or `look_at REF`
  for a different focus. `face NAME` uses one of the existing faces.
  The default is `curious`, or `love` for a heart.
- `say=arrival` is the default. `say=now` starts the optional text with the
  mark. Steady mode skips the flight animation and starts text immediately.
  Use up to 200 characters. A label uses the first field as its title
  (up to 64 characters) and an optional second field as the explanation.
- A mark retains the ordinary 24-second lifetime, even after cancellation,
  editing or a retry. The move and face retain the usual short hold. Gaze
  can continue while the mark is active. The bar shows the cue ID and phase.
  In Compact it gives priority to the ID, the text countdown and **Stop cue**.

## Follow an exact target

Select an existing drawing in **Marks** or a visible 3D target in **Parts**.
Use **Draft cue**, edit it, then press Send once. The draft keeps the selected
reference. If the target changes before Send, recheck it first.

- `p cue on axle@2 right -> pulse @sky` links a pulse to the right side of
  that mark. Use `center`, `left`, `right`, `top`, `bottom` or `tip` as
  supported by the target. Omit drawing coordinates with `on`.
- `q cue on m.moon fly 86 40 face focused -> point size=28 angle=auto gap=12 @pink | Watch the moon.`
  keeps the glove and gaze on the visible moon created by `m`. The owl flies
  to a fixed destination. To circle a moving mark use `flight=orbit`.
- `r cue on axle@2 look_at hub@1 -> ring` separates the ring from the gaze.
  A current 3D sample is required for a model reference. Full-screen percentages
  by themselves do not establish a link to a browser, person or window.

[Attachments](aurora_buddy_attachments.md) keep tracking the same identity
during a slide or edit. An unavailable target cancels the presentation.
If a missing projected point later returns, normal attachment rules apply
to the drawing. No caption, flight or face is replayed.

## Retries, corrections and scope

Each cue has one public ID shared by its drawing. The controller checks
the whole request before delivery. A path still uses one slot per segment
within the eight-mark limit. Cleanup, drawing, gaze, movement, face and
optional text must fit one 16-action batch. A rejected draft consumes no
receipt. A fault after reservation disarms the layer and keeps the ID.

A matching retry does nothing, including after Clear or Hide. Changing text,
timing, placement or target with the same ID is a conflict. Use a fresh ID
for a deliberate correction. The previous drawing stays editable. An unrelated
edit or slide can continue without restarting the countdown. If a correction
and a pending explanation are due together, cancellation takes priority.
A caption at least a second late is dropped. Stop, expiry and target loss
never enqueue an old explanation behind a newer one.

The bar's **Stop cue** uses the displayed ID without consuming another slot.
It still works at the 320-command limit. In a pipe or cue sheet always number
the cancel command itself. The optional `compound` field in status reports
the cue ID, phase and active state. During playback it also reports the tool,
flight, caption state and milliseconds remaining. No label or caption body
is returned. An attached controller receives `cue_stopped` for a local stop.

## Replay the moon lesson

Watch the silent 22-second replay (development reference omitted from this snapshot)
or use the [numbered sheet](../../assets/little_buddy/compound.jsonl).
The video adds a background, time ruler, headings and command summaries.
The projected model, pose, marks and streaming text come from Live Ink.

From the repository root in Windows Command Prompt, with a fresh output name,

```bat
launch_little_buddy.cmd --live-ink --headless --frame moon-final.png < assets\little_buddy\compound.jsonl
```

This writes one transparent PNG and prints a status summary. The sheet uses
a projected 3D point, so it needs `--frame` and the local offline renderer.
Headless validation alone has no visible 3D sample. The check admits 36
commands, ignores one retry and ends with `again` tracking `m.moon`.
It does not start a desktop projection, browser search, recording or Skydive.
