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
