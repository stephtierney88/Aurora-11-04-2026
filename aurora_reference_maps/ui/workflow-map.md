# Control Panel workflows

In Chats, select a Chat to inspect its draft, pending inputs and recorded results.
Use the context shelf to preview the material selected for a request. The shared
console can dock or pop out while preserving its current request and draft.

In Advanced settings, open **Support Aurora / donations (optional)** to choose
reminder preferences or open the creator's public support profiles. Preferences
are stored locally. Look up callbacks in `aurora_reference_maps/runtime/skeleton-ui.md`.

## Live Ink bar

Use the [field guide](../../for_skydiver.md).

## Tracking controls

Use **Marks** to pick a current revision, inspect its leader or detach in place. A map drag is a preview. **Apply** sends the change.

## Compound cue controls

**Draft cue** prepares a line. Confirm the destination and caption before Send. **Stop cue** interrupts only the current presentation.

## Parts drawer

Use **Parts** to read current rates, pivots and parent relationships. The fields draft a command and preserve qualified references. Check the bar before sending.

## Scenes drawer

Check the listed steps, required assets and duration before Play. Choose **Add layers** only for compatible selected 2D marks. Stop a running lesson before opening another file.

## Frame refresh

The bar samples the current model and target geometry on the UI thread. The render worker coalesces requests. Only a current frame can contribute 3D targets or plots.

## Window picker

In [Live Ink](../../docs/notes/aurora_buddy_live_ink.md), `InkBar.pick_window` binds one visible client. Shift requires a distinct native child. Drafting and sending remain separate. `MarkEditor` offers Detach. `release_window` and Hide retire guidance. [Window controls](../../docs/notes/aurora_buddy_window_tracking.md) · [Orbit Lab](../../docs/notes/aurora_buddy_rotation_lab.md).

## Object picker

`InkBar.pick_object` starts a pending local check. `poll_object` binds the verified result or offers another deliberate pick. Only the operator can pick. **Draft arrow** fills the entry, **Send** submits and **Release** retires the selection. The [practice shortcut](../../docs/notes/aurora_buddy_window_tracking.md#practice-moving-and-switching) can select only the exercise's own button. `demo(flat=True)` runs without Chrome. **Repeat · Fresh ID** prepares a new decision. Clear never empties the ID ledger.
