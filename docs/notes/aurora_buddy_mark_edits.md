# Edit one Live Ink drawing

[Launch Cinder](../../launch_cinder.cmd) · [Live Ink](aurora_buddy_live_ink.md) · [Field guide](../../for_skydiver.md) · Offline examples (development reference omitted from this snapshot)

## Choose a drawing

In the expanded Windows bar, select **Show** and draw something. Open **Marks**
and select a row, or enter the case-sensitive drawing ID and press **Find**.
For example, `A` finds the current version of A. `A@2` finds only revision 2.
The selected row shows its remaining lifetime. Hidden and locked layers are
read-only. Change their visibility or lock explicitly before editing.

**Map** shows the current drawing area in miniature. It uses Buddy geometry
without desktop pixels. The colored dot marks the center of the geometry, or
the anchor for a label, pointer or arrow. The center of a moving track refers
to the whole track. Drag a dot to move it, or the selected square to resize.
Use **List** for overlapping centers. The simplified outlines omit effects,
lettering, animated poses and automatic placement offsets.

Edit the enabled fields. **Apply** sends one change. **Reset** restores the
accepted values to the form. Leaving the editor drops the draft. The map,
search and fields send no input to another window. The separate full-screen
overlay continues to pass clicks through. The controller itself remains
interactive.

## Use the same commands

Each command needs a new command ID. In the unconnected Windows bar, Auto ID
can supply the first word. Use explicit IDs in attached input and headless
rehearsals. The following session assumes a fresh, visible layer.

```text
title label 38 56 @pink | Check this
hand point 55 56 size=32 angle=auto gap=20 @gold
fix edit title@1 x=57 y=33 size=21 @gold | Runner
move1 move hand@1 57 33
small resize hand@2 75
away remove hand@3
back restore hand@4
```

In `fix edit title@1`, `fix` identifies the edit, `title` identifies the
drawing and `1` is the revision the sender inspected. The result is `title@2`.
Inspect the current reference after any change. A command receipt confirms
admission. A visible pixel requires a separate display check.

| Operation | Meaning |
| --- | --- |
| `move ID@rev x y` | Move the anchor or bounding center in the active region. Use 0–100 per axis with at most one decimal place. |
| `resize ID@rev percent` | Scale about the current center. Use 10–400, with 100 as the current size. A point uses its display size. A picture uses its artwork size even on a track. |
| `resize ID@rev w h` | Set an absolute span as percentages of the region. This changes the bounds of a box, stroke, path, target rectangle or motion track. Keep a flat axis at zero. |
| `edit ID@rev options` | Combine `x=` and `y=`, `scale=`, a supported style, a palette color and optional label replacement. Omit unchanged properties. No arbitrary properties or scripts. |
| `remove ID@rev` / `restore ID@rev` | Suppress or restore that one group. Each operation advances its revision. The panel buttons use this form. |
| `remove ID` | Original permanent removal of the whole drawing, including an edited or undone one. |

### Style and lifetime

- `@sky`, `@gold` and the other palette colors change ink. Pictures keep their
  colors. `width=1` through `width=16` sets stroke weight where enabled.
- Use `size=` for a label (11–36), arrow length (24–260), spotlight radius
  (12–120), glove or animated pointer (12–120), orrery (32–320) or PNG
  (32–480). Sizes scale with the display. A picture preserves aspect ratio.
  Choose either size or proportional scale for a single point or picture.
- Only gloves accept `angle=auto` or −360 to 360 degrees and `gap=0` through
  `gap=96`. An offset moves the artwork relative to the anchor.
- Only an existing label accepts replacement text after `|`, up to 64
  printable characters. This leaves speech alone. The label stays at its
  screen anchor by default. [Attachments](aurora_buddy_attachments.md) can
  follow a drawing or local 3D part. Crowding can still cause overlap.
- A path is one drawing with one slot per segment. A change preserves the
  layer, order, original deadlines and timing of strokes and effects. No
  drawing can gain time by editing, removing, restoring or retrying.
- Undo and redo change drawing visibility on the active layer. They do not
  reverse text edits. Reversible removal shares that layer's redo list.
  A new drawing on the layer retires those suppressed marks. Clear, Hide,
  a coordinate reset or expiry can also retire a target. The eight-mark
  limit includes suppressed marks. The session still admits up to 320 IDs.

## Ownership and retries

Attached `{"status":true}` and headless results include a `marks` list with
`id`, `revision`, `ref`, `tool`, `layer`, `state`, `segments`, `center` and
applicable style values. Label bodies stay out of this list. A new edit with a
stale reference is refused. A retry with the same ID and normalized command
is a duplicate even if the drawing has since changed. Reuse of that ID with
different material conflicts. Inspect the current state after an uncertain
delivery. Never invent a newer reference to bypass a refusal.

The [runtime contract](../../aurora_reference_maps/runtime/workflow-map.md#individual-mark-ownership)
and [bar workflow](../../aurora_reference_maps/ui/workflow-map.md#live-ink-bar)
trace this to one receipt authority. An interrupted delivery disarms the
projection. Only the operator can rearm it. A lost selection never falls
through to a different drawing or another application's annotations.
