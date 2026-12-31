# Make Cinder and several marks follow one target

[Windows Live Ink](aurora_buddy_live_ink.md) · [Edit a drawing](aurora_buddy_mark_edits.md) · [Field guide](../../for_skydiver.md) · 16-second replay (development reference omitted from this snapshot)

## Try a moving group

Open [Cinder](../../launch_cinder.cmd), choose **Show** and expand the bar.
Use **Marks** to see each drawing's ID and revision. On a fresh bar, send
one line at a time. Watch the glove, halo and label travel together.

```text
hub pulse 32 54 @gold
box halo 27 46 37 62 @sky
track attach box@1 hub@1
tag label 32 26 @mint | Power cell
caption attach tag@1 hub@1 keep
hand point 32 54 size=24 angle=30 gap=19 @gold
guide attach hand@1 hub@1
eyes look_at hub@1
circle orbit hub@1 radius=146
east slide hub@1 69 49 2.4
```

The moving pulse is now `hub@2`. Its three followers each stay at revision
2 during the slide. Send `leave detach tag@2` while it moves to leave the
label where it is. Try `back slide hub@2 45 61 2.1` to redirect the rest.
The slide begins at the current position, even partway through a previous one.

### Use the controls instead

1. Select a follower in **Marks**. In **Target**, choose the current reference
   of its leader. Pick an anchor and press **Attach**. Check **Keep gap** first
   to retain the current spacing. A second follower can use the same leader.
2. Choose the target for **Watch** or **Orbit**. These act on Cinder. Use
   **Free gaze** and **Stop flight** independently.
3. Select the leader, change X or Y in the editor, set **Travel** in seconds
   and press **Slide to X / Y**. **Apply** keeps its immediate-edit behavior.
   Apply style changes separately. Use **Detach** before moving a follower
   independently. Style edits can stay attached.
4. Use **Map** for a miniature view of linked centers. Dashed lines show
   relationships. Switch back to **List** for coincident points. The editor
   uses Buddy geometry and never needs a screenshot or a desktop drag.

List example (development reference omitted from this snapshot) · Map example (development reference omitted from this snapshot)

## Follow a moving part

Use [Parts](aurora_buddy_part_motion.md) to turn or drive a named solid or
mesh layer. The same target survives a pivot change or a new parent. When a
parent is dropped, its children keep their current poses and their own
identities. A mark attached directly to the removed part becomes lost.

In a fresh visible session, wait for the turbine to appear before the
last three lines. The ring tracks a single blade as the whole model moves.

```text
rotor turbine 61 50 52
speed spin 36
modelview view -25 16
ring ring 47 45 53 55 @gold
trace attach ring@1 rotor.blade
watch look_at rotor.blade
pan glide 40 50 50 2.6
```

Copy part references from **Target** or `tracking.parts`. A part uses the
command ID that first created it, then a dot and the exact part name.
For a loaded mesh created by `unit model`, a layer named runner is
`unit.runner`. In a sketch, `pin ball hub 0 0 0 8` creates `pin.hub`.
Repeating a solid tracks its first instance. Model placement uses the
screen. A part has one projected anchor. A linked label can sit above or
below the model with a line to the actual point.

## Watch a set

Use **Marks → Target** to choose one target, press **Add target**, then add the others. **Watch set** locks the eyes on the mean of their projected centers. **Clear list** clears the choices for the next command. **Free gaze** releases the current lock.

```text
a star 22 28
b ring 65 42
eyes look_set a@1 b@1
shift slide b@1 78 66 2
free release_gaze
```

Wait for the slide before the final line. Cinder watches the midpoint as the ring moves. A [flight](aurora_buddy_motion.md) can run while Cinder looks elsewhere. Use `look_at rotor.blade` for one rotating blade, `look_set A.arm C.beacon` for two existing moving parts, or mix a mark and a part. For a particular screen position, `look 40 35` remains available.

A set needs 2–8 distinct, current references. Each member has equal weight. A traveling mark contributes its moving head. An ordinary edit preserves identity. A missing model projection makes the watch temporarily unresolved. Losing, removing or hiding any member retires the whole lock. Restoring a similar part does not revive it. Check `tracking.gaze_set` and `tracking.resolved.watch`. Resending the same ID with the same members in a different order is a duplicate. A failed selection leaves the previous lock and ID history intact.

## Command reference

Each row omits the command's own fresh ID. Windows **Auto ID** supplies it
for manual entry. Pipes and replay files use explicit IDs. The first word
after `attach` names the drawing to move.

| Cue | Effect |
| --- | --- |
| `attach child@rev target [anchor] [keep]` | Center the child on the target, or preserve their current offset with `keep`. `follow` is the same command. |
| `attach child@rev target [anchor] dx dy` | Use signed offsets as percentages of the current drawing area. For example, `0 -8` places the child eight percentage points higher. |
| `detach child@rev` | Store the current visible position as a free drawing. For a lost link, recover its last authored geometry. |
| `move leader@rev x y` | Reposition a group immediately. Existing edits and resizes also update the anchors. |
| `slide leader@rev x y seconds` | Ease the whole group to a new center over 0.2–8 seconds. Use a leading zero for fractions. **Steady** shows the destination immediately. |
| `look_at target [anchor]` | Keep watching that identity through flight, expressions and other drawings. `look x y` still uses a fixed point. |
| `look_set target target [target …]` | Keep 2–8 named marks or parts in a single gaze lock. |
| `orbit target [anchor] [radius=140]` | Watch and circle the target. Radius accepts 24–240 in Buddy motion units. The original `orbit x y` keeps its original radius. |
| `release_gaze` / `stop_motion` | Release the eyes or stop Cinder's flight. Neither cancels a drawing's slide. |

Drawing targets use the current `ID@revision`. Supported anchors are
`center` (default), `left`, `right`, `top`, `bottom` and `tip`. A path's tip
is its last endpoint. A traveling effect uses its moving head. Coordinates
are percentages from the top left. Right and down are positive. A chained
follower can itself lead other drawings. Loops are refused.

## Check a receipt or recover a target

- Reusing the same ID and equivalent command returns a duplicate before
  looking up revisions. A different command under that ID conflicts.
  Motion frames spend no IDs and extend no deadlines. To make a deliberate
  change, inspect the latest reference first.
- A normal edit of a leader preserves its identity. Hidden or locked
  descendants block a group move. A proposed position outside the drawing
  area is refused when it can be checked. A follower that cannot fit in a
  particular frame stays hidden instead of being pinned to the wrong edge.
- Hiding, removing or losing the target ends that relationship, including
  dependent links. Showing it again, restoring it or creating a similar
  part never reassigns followers. A **Lost** drawing stays hidden until a
  deliberate **Detach**, new **Attach**, removal or expiry. Lost drawings
  count against the existing eight slots. Marks keep their 24-second life.
- A brief rendering gap is different. A missing or stale moving frame
  suppresses the affected pose until a fresh projection of that same part
  arrives. Wait for it before using **Keep gap** or detaching in place.
  These anchors do not test whether another surface hides the part in depth.
- In a status or headless result, `marks[].center` is the authored center
  (the final destination for a slide). `tracking.centers` gives the current
  geometric centers. `tracking.attachments` lists target, anchor, offset and
  whether the follower resolves. `gaze`, `orbit`, `resolved`, `slides` and
  `lost` describe active tracking. A data-only rehearsal has no rendered
  3D sample. A receipt alone cannot prove desktop visibility.
- This is Windows Live Ink tracking of Buddy's own marks and local parts.
  The transparent display passes clicks through. [Explicit window pins](aurora_buddy_window_tracking.md)
  add a moving leader. Unprefixed marks do not follow external content.

[Runtime ownership](../../aurora_reference_maps/runtime/workflow-map.md#attachments-and-gaze) · [Bar controls](../../aurora_reference_maps/ui/workflow-map.md#tracking-controls) · Verification (development reference omitted from this snapshot) · [Current queue](aurora_runtime_roadmap.md#current-queue)
