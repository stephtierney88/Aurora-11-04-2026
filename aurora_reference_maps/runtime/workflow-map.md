# Runtime workflows

For a Chat request, follow the selected input through its queue claim, model call,
and saved outcome. The Chat catalog and history identify the owning Chat and turn.
Use the Chat module index in `aurora_reference_maps/runtime/skeleton-chats.md` to locate the responsible functions.

For a file edit, inspect the saved proposal, preview the change, then apply the
reviewed revision explicitly. The direct writer records the backup and outcome.
Open `aurora_reference_maps/runtime/skeleton-direct.md` for the direct execution modules.

## Live Ink

Use [Live Ink](../../docs/notes/aurora_buddy_live_ink.md) and the [field guide](../../for_skydiver.md).

## Window tracking

See the [operator contract](../../docs/notes/aurora_buddy_window_tracking.md). `PickedClient` measures one chosen client. `WindowTrack` publishes to `TargetRegistry` and maps window percentages to the primary display. `LiveInk.submit` checks the ID and digest before dispatch. `LiveLinks.project` resolves drawing groups and gaze. Loss or release cancels inherited guidance. A replay cannot acquire a new window.

## Individual mark ownership

Each edit names one ID and its current revision. Check the layer lock, new geometry, segment count and expiration before reserving anything. Edits retain their original expiry.

## Attachments and gaze

The attachment owner resolves a named source once. Followers, eyes and markers share the same projected position. Losing a source also retires dependent guidance.

## Independent part motion

The motion sampler composes parent and local transforms before applying the outer rotation. Reparenting preserves world pose. A recreated part needs a fresh identity.

## Compound cues

The shared ledger admits the flight, gaze, drawing and scheduled text together. Cancel interrupts the presentation and keeps the original mark available for editing.

## Reusable scenes

Open and review a file before playing it. Local validation checks assets and step references. The player reserves fresh IDs, stops on loss and retains spent receipts. Saved selections exclude native targets.

## Live Ink rendering

The local renderer accepts only bounded data and bundled code. It checks model identity and frame freshness before upload. Hide or Stop retires the projection.

## Orbit Lab

[Motion guide](../../docs/notes/aurora_buddy_rotation_lab.md) · [Scenes](../../docs/notes/aurora_buddy_reusable_scenes.md). `change_motion` samples the old joint before a new rate. `Turbine.model` emits the part and assembly transforms. Riverlight returns a single measured point with the same display packet. `Trail.observe` retains up to 512 observations. The plots follow model time.

## Object tracking

An operator drop opens one UI Automation reader. `PickedObject.advance` verifies the original host, runtime identity, visibility and age. `WindowTrack._observe` publishes a client-local `Element` to the shared registry. An updated physical location does not renew a delayed accessibility sample. A foreground detour retires the reference, guide, worker and pending caption. The same receipt cannot revive it. [Checks](../../tests/test_buddy_live_ink_objects.py) · [Practice](../../docs/notes/aurora_buddy_window_tracking.md#practice-moving-and-switching).

## Window lesson

`--track-lesson` → `WindowLesson` → two explicit drops on owned buttons. Each pick checks the host and child before starting the reader. A focus switch retires the first guide and rejects its stale tag. Two frames and one dismissal use ordinary receipts. [Tests](../../tests/test_buddy_live_ink_lesson.py) · [UI](../ui/workflow-map.md#guided-drag).

## Speed dial

`parse_dial` → `LiveInk.submit` → `decide` → `Dial.update` → `paint_dial`. The existing ledger protects openings and edits. The rotor uses the exported origin and one Z joint. The trail is simulated and scoped to the current session. [Controls](../ui/workflow-map.md#dial-panel) · [Tests](../../tests/test_buddy_live_ink_dial.py).

## Property links

[Typed links](../../docs/notes/aurora_buddy_property_links.md) · [Links drawer](../ui/workflow-map.md#link-editor) · [Bindings](../../aurora_buddy_bindings.py) · [Tests](../../tests/test_buddy_live_ink_bindings.py)

`LiveInk.submit` checks identity before `prepare` validates the live endpoints. `PropertyLinks` rejects cycles, unit errors and second writers. `mounted` samples the previous pose before changing rates. `begin` binds finite flight signals once. `expire` releases them on landing or loss. Direct links persist through a completed scene. Unlink holds, restore resumes the prior motor. The painter can bridge a linked rate change with only the matching color tile for 160 ms from sampling. No old label or gaze projection is reused.

[Two gears](../../docs/notes/aurora_buddy_gears.md) → [dial admission](#speed-dial) → `GearDial.update` → `PropertyLinks.resolve` → `paint_gears`. Only matching RPM properties on this live pair connect. No cycles, second driver or inherited link on restore. [Controls](../ui/workflow-map.md#gear-controls) · [Tests](../../tests/test_buddy_live_ink_gears.py).

## Gestures

[Teach](../../docs/notes/aurora_buddy_gestures.md) → `template` → `make` → `Pick.select` → `ScenePlayer.control`. Check direct receipts or choose recorded rows. No saved window binding. Missing targets stop remaining work and preserve spent IDs. [Drawer](../ui/workflow-map.md#teach) · [Tests](../../tests/test_buddy_live_ink_gestures.py).

## Motion

[Guide](../../docs/notes/aurora_buddy_motion.md) → [validated signals](../../aurora_avatar_dynamics.py) → [physical route](../../aurora_avatar_routes.py). The original Live Ink ledger governs delivery. Sample a finite clock and damped response without changing receipts during playback. On [redirect](../../docs/notes/aurora_buddy_motion.md#receipts-and-interruption), use the physical viewport and current projected targets. [Gaze sets](../../aurora_buddy_ink_links.py) require all targets. [Editor](../ui/workflow-map.md#motion-editor) · [Motion checks](../../tests/test_buddy_live_ink_dynamics.py) · [Gaze checks](../../tests/test_buddy_live_ink_watch_sets.py).

## Flows

[Guide](../../docs/notes/aurora_buddy_flow.md) → [parse and prepare](../../aurora_buddy_flow.py) → LiveInk admission → commit once → [bounded painting](../../aurora_buddy_flow_render.py). Preserve numeric turbine flow. Check surface, layer, capacity and revision. Pause freezes phase only. Stop never releases spent IDs. [Editor](../ui/workflow-map.md#flow-editor) · [Tests](../../tests/test_buddy_live_ink_flows.py).

## Routes

[Guide](../../docs/notes/aurora_buddy_routes.md) → `LiveInk.route_points` → `aurora_avatar_routes.build` → `RoutePlan.position`. Preview and motion share physical distances for straight, smooth and cubic Bézier legs. A local opt-in admits versioned virtual cursor edits to the draft only. Check the current region, generation, movement owner and duplicate ID. [Editor](../ui/workflow-map.md#route-editor) · [Tests](../../tests/test_buddy_live_ink_routes.py).
