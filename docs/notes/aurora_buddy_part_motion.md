# Independent 3D motion in Little Buddy

[Orbit Lab](aurora_buddy_rotation_lab.md) adds outer assembly turns, vector rates, orientation and three measured projections. Earlier drive and part commands retain their existing meanings. [Typed links](aurora_buddy_property_links.md) let one shaft drive another on a different axis. You can also bind a motor or angle to the next flight. Only the follower is reserved.

[Windows Live Ink](aurora_buddy_live_ink.md) · 22-second replay (development reference omitted from this snapshot) · [Clockwork cue sheet](../../assets/little_buddy/clockwork.jsonl) · [Operator field guide](../../for_skydiver.md)

Use a [temporary speed dial](aurora_buddy_speed_dial.md#try-a-rotor) for a single rotating mesh layer. Its rate is in RPM. The ordinary motor still takes degrees per second.

## Two shafts on different axes

An older sketch with `drive blade y` turns only the named blade assembly. A separately drawn tail needs its own joint. For a fresh sketch with two independent bars, try the following. The thin gold bar turns about Y while the pink bar turns about Z. Each defaults to its own center.

```text
s sketch 50 49 78
view1 view -22 19
m block main -15 25 0 96 2 7 @gold
t block tail 62 0 10 4 34 2 @pink
a motor m.main y 90
b motor t.tail z -210
```

Send `h motor t.tail stop` to hold only the tail, then `j motor t.tail z -210` to restart it. Use a fresh ID because the first start already has a receipt. If the tail is two separate bars sharing a hub, parent the second to the first. Use an explicit hub pivot if the driving bar is off-center. The [gear ratio example](aurora_buddy_gears.md) works on a different 2D pair and does not wire 3D shaft speeds together. [Teach](aurora_buddy_gestures.md) can address an already visible projected part.

## Try it on a fresh bar

Open [Cinder](../../launch_cinder.cmd), select **Show** and expand the bar.
**Guide → Rig** has editable examples. **Parts** lists each solid or layer.
Select a row, set the values and choose a button to fill the command line.
Review it and press **Send** once. A row includes its parent's name after
the arrow. The selected row shows its creation handle and motor phase.

The paddle inherits the arm's motion while turning on its own X axis (development reference omitted from this snapshot)

For a quick demonstration, enter each line separately. Keep the IDs at
the start of each line. Wait for the sketch to appear before adding the ring.

```text
start sketch 50 48 72
A rod arm 0 0 0 48 0 0 3 @sky
B block paddle 48 0 0 6 28 8 @gold
C ball beacon 48 12 0 4 @mint
mount pivot A.arm origin
link1 parent B.paddle A.arm
link2 parent C.beacon B.paddle
carry motor A.arm z 35
roll motor B.paddle x -120 local
mark ring 47 45 53 55 @gold
track attach mark@1 C.beacon
watch look_at C.beacon
```

The arm carries the paddle around the origin. The paddle rolls around its
own center. Its beacon, the gold ring and Cinder's gaze follow both motions.
Try these commands in order.

| Cue | What to watch |
| --- | --- |
| `hold motor B.paddle stop` | The paddle stops rolling. Its parent keeps carrying it. |
| `free parent B.paddle none` | The paddle and beacon stay at the pose where they were released. |
| `tip turn B.paddle y 25 parent` | The paddle turns 25° around the inherited Y axis. |
| `rejoin parent B.paddle A.arm` | The paddle keeps its current pose and inherits subsequent arm motion. |
| `reverse motor B.paddle x 120` | The paddle resumes in the opposite direction. |
| `undoRig unrig all` | The sketch returns to its original drive and offsets. The mark keeps its own expiry. |

## Choose a control

The examples above use exact handles. A bare part name such as `arm` resolves
against the current scene when a fresh cue arrives. Use the creation handle
for delayed work. `A.arm` means the arm created by command A. A new arm
with the same name cannot receive an old handle's instruction.

Each command below omits its own ID. Manual **Auto ID** can supply it.
Number every pipe or rehearsal line explicitly.

| Command | Behavior |
| --- | --- |
| `motor PART AXIS SPEED [SPACE]` | Run one motor on a part. Use signed degrees per second. A new rate or axis takes effect at the current pose. Zero holds it. |
| `motor PART stop` | Freeze that motor in place. Inherited movement, gliding and the legacy drive can continue. |
| `turn PART AXIS DEGREES [SPACE]` | Rotate once by a relative angle. An active motor keeps running. |
| `pivot PART center` | Use the authored center, the default. For a stroke this is the center of its control-point bounds. |
| `pivot PART origin` or `pivot PART X Y Z` | Choose a hinge at the model origin or a specific point in the original model. Changing the hinge preserves the current pose. |
| `parent CHILD PART` or `parent CHILD none` | Inherit a part's rigid motion or release the child. The current position and orientation are preserved. One parent per child, multiple children per parent. Cycles are refused. |
| `unrig PART` or `unrig all` | Remove the specified added pose, motor, pivot and parent, or remove them all. This deliberately resets placement. Children still linked to a reset part follow that reset. |

An axis is `x`, `y` or `z`. Angles and rates span −720 through 720 with
at most one decimal. Positive values use a right-handed rotation. Use
`local` (default) for axes that have turned with the part. Use `parent` for
axes inherited before the part's independent turns. For example, after a
90° Z turn, local X points along the original Y. Another turn around local
X then differs from one around parent X.

## Coordinates and existing controls

- **Sketch.** Pivot components use −100 through 100 in the same space as
  solids. `shift` carries a part's children. `repeat` still creates radial
  copies around the origin. A motor moves the copies together. Use
  `pivot spokes origin` for a wheel. The tracking point stays on copy zero.
- **Prepared mesh.** Launch with a [validated Blender export](aurora_buddy_live_ink.md#local-setup-and-assets).
  Every named layer is one part across all of its material batches. Its
  center comes from the combined layer bounds. The complete model is
  centered at zero and its bounding-box diagonal spans 200 motion units.
  Read the displayed rest center before choosing custom pivot coordinates.
  For a mesh created by `m model`, try `motor m.runner x 60` if that layer
  exists. The original file remains unchanged.
- **Built-in turbine.** Use `shaft`, `runner`, `guide` or `housing`. The
  runner owns the tracked `blade` point. Water remains a flow effect.
  Pivot coordinates use the original turbine units. Center is usually best.
  Set `spin 0` before driving a component independently if you want to
  isolate it from the existing rotation. `spin auto` restores flow coupling.
- **Legacy controls.** An existing named drive still uses its original
  anchor. Whole-scene drive rotates the assembly once. `spin` retains its
  original 0–100 scale. Independent speeds use degrees per second.
  `pause` and `play` stop and resume the scene clock. **Steady** shows
  committed poses without ongoing animation. Turning Steady off returns
  to the current model time. Use pause to freeze an exact instant.
- **Visibility.** Hiding a part hides its own geometry. It can still carry
  visible children. Dropping a sketch parent releases direct children in
  place. Descendants retain their remaining links. An annotation on the
  removed part becomes [lost](aurora_buddy_attachments.md#check-a-receipt-or-recover-a-target).
  Objects can move outside the view or behind another surface. Projected
  anchors provide no depth-occlusion test.

## Receipts and inspection

A matching ID and normalized instruction return a duplicate before resolving
the target. Changing a command under the same ID conflicts. A duplicate
cannot turn a second time, adopt a new part, or restart a motor after Stop.
Use **Fresh ID** only for an intentional repetition. **Hide**, a local
Clear, switching model kinds or `off` retires the corresponding scene.
The existing text command `clear` still clears 2D ink. Ending a session
discards its temporary scene and ledger.

The attached status and headless results expose `motion3d.parts` for an
active model. Each row reports handle, visibility, center, parent, pivot,
axis, space, signed speed, motor phase and whether the part is configured.
Phase is accumulated motor travel modulo 360°. A configured part's
`frame` contains three row-major rows of four numbers. These transform its
original coordinates through its parent chain before global drive, exploded
spacing and camera projection. Use `tracking.centers` for current 2D
followers. A data-only receipt cannot confirm a rendered point.

The replay check (development reference omitted from this snapshot) includes
the exact cue sheet, frame comparisons and limits.
[Runtime ownership](../../aurora_reference_maps/runtime/workflow-map.md#independent-part-motion) · [Windows controls](../../aurora_reference_maps/ui/workflow-map.md#parts-drawer) · [Current queue](aurora_runtime_roadmap.md#current-queue)
