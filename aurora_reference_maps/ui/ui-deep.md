# Control Panel paths

Start at the [lite map](ui-lite.md) or use the [UI symbol index](ui-symbol-index.tsv) for main-window callbacks. Extracted widgets live in the [helper modules](../runtime/skeleton-navigation.md). Search the [full helper skeleton](../runtime/control-plane-function-skeleton.jsonl) when following a callback across files.

| Task | Follow these objects | What to verify |
| --- | --- | --- |
| Refresh or inspect a stale panel | `AuroraControlPanel.refresh_now`, `refresh_loop`, `render_state` | State timestamp, read errors, visible draft and last effective values. |
| Change settings | Switchboard → `_submit_settings_transaction` → shared settings owner | Preview, acknowledgement, returned version and rollback availability. |
| Switch Chats | `ChatWorkspacePane` → `ChatComposerPane` | Selected Chat, draft, queue and effective route. Check the original owner on late replies. |
| Inspect context | Saved context or composer → `ContextShelfWindow` | Available sources, draft projection, frozen queued material and recorded evidence have different lifetimes. |
| Review an edit | `EditSelectionReview` → `EditProposalReview` | Before, after, diff, target revision and explicit approval. Refresh the preview after a change. |
| Pop out a console | `ConsoleViewOwner` → `ChatConsolePane` | The active view preserves selection, pending requests and draft state. |
| Resolve interrupted input | Outbox → Recoverable input → Recovery archives | Identify uncertain deliveries before retry. Activation needs a fresh reviewed version. |
| Manage reminders | Advanced settings → Support Aurora | Local opt-out and snooze. An explicit profile click opens the browser. |

Open workspace and Legacy stacked layout share underlying controls. The panel can observe a previous state while a request is in flight. Use the matching receipt to evaluate completion. See [human setup](../../README_FOR_HUMANS.md) for first launch and [upgrade instructions](../../UPGRADING.md) for archive compatibility.

## Cinder Live Ink

[Local entry](../../docs/notes/aurora_buddy_live_ink.md) · [Window pins](../../docs/notes/aurora_buddy_window_tracking.md) · [Orbit Lab](../../docs/notes/aurora_buddy_rotation_lab.md) · [Workflows](workflow-map.md)

Use **Show → 2D demo** for a local flight. **Drag to object** waits for a verified Windows item. **Draft arrow** prepares the center point. Send confirms it. [Picker and loss](workflow-map.md#object-picker) · [Guided correction](workflow-map.md#guided-drag).

[Orbit and rotor sliders](workflow-map.md#dial-panel) stay in the owning bar. The projected diagram is click-through.
[Gear controls](workflow-map.md#gear-controls) share the slider. Press and release must refer to the same revision.
[Teach](workflow-map.md#teach) selects gestures, timings and current targets. Stop stays available in Compact.
[Typed links](workflow-map.md#link-editor) · [Motion](workflow-map.md#motion-editor) previews timing and mixes layers locally. Use Marks to choose gaze targets.

[Flow](workflow-map.md#flow-editor) edits streams, particles and waves. Support links live in Guide and Say & tune.

[Route](workflow-map.md#route-editor) edits waypoints on a small map. Preview and Draft line spend no IDs.
