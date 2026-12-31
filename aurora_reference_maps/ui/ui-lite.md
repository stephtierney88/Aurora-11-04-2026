# Aurora 2 Control Panel — lite map

Preview 442 · December 30, 2026. The panel provides 27 views and 76 registered settings. Use Ctrl+K to find a tool. Open workspace and Legacy stacked layout share command and settings owners. See the [workflow guide](workflow-map.md) and [module index](../runtime/skeleton-navigation.md).

| Surface | Main source and behavior |
| --- | --- |
| Chats and Files | aurora_chat_workspace_panel.py, aurora_chat_composer_panel.py, aurora_chat_context_preview_panel.py |
| Proposals and file review | aurora_chat_edit_selection_panel.py, aurora_chat_edit_panel.py |
| Console and local support | aurora_chat_console_views.py, aurora_support_panel.py |
| Main shell/header | aurora2_control_panel.py; Conversation-first startup, compact/expanded header, Panel options and persistent runtime controls |
| Agent controls | aurora_agent_controls.py; auth/model/effort, one-turn overrides, execution/flow and bounded-task controls |
| Sign-in | aurora_chatgpt_panel.py; explicit login/registration, account selection and token-free status; does not enable inference or select billing |
| Conversation | aurora_conversation.py, aurora_conversation_delivery.py; current/retained/history views and session outbox/delivery stages |
| Mini-preview/editor | aurora_conversation_navigator.py; readable or legacy compact view, docking/popout/jump and revision-checked edit/pin |
| Switchboard | aurora_switchboard.py; flow/context inspection, model drafts, switches, command prepare/submit and receipts |
| Shared layout | aurora_panel_layout.py; work-area fitting, width-aware labels, scroll containers and settled repaint |
| Settings/recovery | shared registry/transactions and default profiles; Preview/Apply/Undo, scoped reset, effective receipts |
| Execution inspector | aurora_execution_inspector.py and history/recording modules; frozen evidence, explicit snapshots, optional recording and read-only history |
| Recovery outbox | aurora_recovery_panel.py; status, explicit preview/apply, uncertainty and diagnostic acknowledgement |
| Dashboard | shared sanitized dashboard snapshots; stable rows/selection and expanded receipt inspector |

Conversation is the eligible chat portion, not the entire exact inference payload. Context chips expose bounded prepared components; flow arrows describe observed configuration, not full causal telemetry. Current model, requested model and provider-reported model are separate evidence.

Mini-preview defaults to readable excerpts. Dock/collapse/popout and View options retain the compact colored map, metadata and transcript formats. Model context windows are estimates. Archived/deleted views do not prove inclusion in a request. Decay remains append-triggered, with separate pinned/image controls.

Outbox/Awaiting reply retain submitted text and initial delivery stages in the panel session. Optional durable recovery adds restart holding, queued cancellation, explicit versioned retry, exact-receipt reconciliation, readiness and capacity. Activate an archive from Recoverable input after reviewing and acknowledging its version. See [upgrade steps](../../UPGRADING.md) for restart settings. Message editing keeps sender and editor separate and fails on stale revision rather than overwriting silently.

Switchboard marks unapplied drafts amber. Preview and Apply use versioned settings; model selectors apply their own subset. Raw-command yellow prepares and green submits. A submission receipt is not proof of physical success. Reset lists its reviewed controls without wiping credentials/files/history; it is a scoped baseline, not every Advanced setting.

Optional task outcomes/budgets and carry policies use the shared settings authority. Advisory hierarchy, preserved explicit horizons and bounded subscription policy are searchable Advanced controls; they retain legacy defaults. The subscription choice is session-only/next-request. SHOW_TASK_STATUS and Raw State expose bounded correlated progress, missing evidence and unverified declared outcomes. Task-held proposals still require deliberate operator handling.

Remaining polish: less vertical stacking, reachable Apply/Undo/results on small displays, keyboard/focus coverage, very short preview legends, mixed-DPI and live-load rendering. Existing synthetic refresh checks are useful but do not certify every Windows driver/monitor combination.

See [human guide](../../README_FOR_HUMANS.md), [release notes](../../RELEASE_NOTES.md), [roadmap](../../docs/notes/aurora_runtime_roadmap.md) and adjacent generated UI skeleton/call-tree/index.

## Cinder Live Ink

[Local entry](../../docs/notes/aurora_buddy_live_ink.md) · [Window pins](../../docs/notes/aurora_buddy_window_tracking.md) · [Orbit Lab](../../docs/notes/aurora_buddy_rotation_lab.md) · [Workflows](workflow-map.md)

Use **Show → 2D demo** for a local flight. **Drag to object** waits for a verified Windows item. **Draft arrow** prepares the center point. Send confirms it. [Picker and loss](workflow-map.md#object-picker) · [Guided correction](workflow-map.md#guided-drag).

[Orbit and rotor sliders](workflow-map.md#dial-panel) stay in the owning bar. The projected diagram is click-through.
[Gear controls](workflow-map.md#gear-controls) share the slider. Press and release must refer to the same revision.
[Teach](workflow-map.md#teach) selects gestures, timings and current targets. Stop stays available in Compact.
[Typed links](workflow-map.md#link-editor) · [Motion](workflow-map.md#motion-editor) previews timing and mixes layers locally. Use Marks to choose gaze targets.

[Flow](workflow-map.md#flow-editor) edits streams, particles and waves. Support links live in Guide and Say & tune.

[Route](workflow-map.md#route-editor) edits waypoints on a small map. Preview and Draft line spend no IDs.
