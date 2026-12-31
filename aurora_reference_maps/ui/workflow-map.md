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

## Guided drag

In the [guided correction](../../docs/notes/aurora_buddy_window_tracking.md#rehearse-a-correction), hold the strip picker and drop on Review in A. Move A, switch to B and drag again onto Preview in B. Dismiss the guide, Hide, then Stop. Only this exercise automatically sends the preset cues. [Runtime](../runtime/workflow-map.md#window-lesson).

## Dial panel

[Speed dial](../../docs/notes/aurora_buddy_speed_dial.md) → `DialPanel` in the Live Ink bar. A drag previews RPM locally. Release once to commit against the current revision. Moving off the rail vertically or losing focus cancels. Dismiss removes the diagram. [Runtime](../runtime/workflow-map.md#speed-dial).

## Link editor

[Parts → Links](../../aurora_buddy_connection_panel.py) · [Authority](../runtime/workflow-map.md#property-links) · [Example](../../docs/notes/aurora_buddy_property_links.md)

`ConnectionPanel.sync_shortcut` shows the current link beside Compact. Choose source, destination, gain, bias and clamp. Preview checks the candidate. Draft link, Draft unlink and Draft restore fill the entry only. Send uses the existing ID ledger. Hide releases projection and link state.

## Gear controls

**Show → Gears** → `DialPanel.sync_gears` → current speed, teeth, Swap teeth or Unlink. Choose the other driver when disconnected. `hold` and `invoke` reject stale releases. Use the [operator guide](../../docs/notes/aurora_buddy_gears.md) or [runtime path](../runtime/workflow-map.md#property-links).

## Teach

**Teach → Example → Show → New practice ring → Play once** or review selected recorded steps. Changed text and timing require fresh review. **Stop gesture** cancels future steps. [Guide](../../docs/notes/aurora_buddy_gestures.md) · [Runtime](../runtime/workflow-map.md#gestures).

## Motion editor

**Route → Motion → Float → See layers → Play** previews locally. [MotionPanel](../../aurora_buddy_motion_panel.py) compares the inputs by time or distance, then shows the result on Path or Offset. Only active rows reach Fly once. **Marks → Target** in [FollowControls](../../aurora_buddy_ink_follow.py) can collect a set for one explicit watch. [Runtime](../runtime/workflow-map.md#motion) · [Guide](../../docs/notes/aurora_buddy_motion.md).

## Flow editor

**Show → Route** offers Flight, Stream, Particles and Wave. [FlowPanel](../../aurora_buddy_flow_panel.py) previews without spending IDs. Start and Update submit one decision through the same bar. Check the current revision before changing the selected path. Compact retains Pause, Reverse and Stop. [Runtime](../runtime/workflow-map.md#flows) · [Guide](../../docs/notes/aurora_buddy_flow.md).

**Guide → Support** or **Say & tune → Support** reveals optional creator links. [Support](../../aurora_buddy_support.py) rechecks the [profiles](../../aurora_support_profiles.py) before passing a chosen URL to the browser. No startup prompt.

## Route editor

**Show → Route**. Drag a numbered waypoint in the small map. Bézier adds two controls. [Handle input](../../aurora_buddy_route_grips.py) is opt-in. Choose Grab on screen for solid handles or Virtual cursor to stay click-through. **Draft line** prepares a command. **Fly once** starts a single trip. **Stop flight** remains in Compact. [Guide](../../docs/notes/aurora_buddy_routes.md) · [Runtime](../runtime/workflow-map.md#routes).
