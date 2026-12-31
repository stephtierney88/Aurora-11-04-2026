# Aurora 2 Runtime Overview

Preview 442 · December 30, 2026. Start with the [operator guide](../../README_FOR_AI.md) and [workflows](workflow-map.md). The catalog covers 447 runtime and 19 desktop bindings. Browse the [module index](skeleton-navigation.md) for bounded symbol lookup.

## Main paths

| Responsibility | Implementation entry points |
| --- | --- |
| Chat lifecycle | aurora_chat_operator.py, aurora_chat_catalog.py, aurora_chat_inputs.py, aurora_chat_runtime.py |
| Context preview | aurora_chat_context_projection.py, aurora_chat_context_preview.py |
| Workspace and reviewed edits | aurora_chat_workspace_lifecycle.py, aurora_chat_edit_applications.py, aurora_direct_runtime.py |
| Transcript history | aurora_transcript_store.py, aurora_transcript_archive.py, aurora_transcript_message_search.py |
| Runtime/bootstrap | aurora2.py; launch_aurora2.cmd; aurora_preflight.py |
| Operator control | aurora_control_plane.py, aurora_cli.py, aurora_command_protocol.py |
| Discovery/contracts | aurora_command_catalog.py, aurora_command_contracts.py; commands/commands.json |
| Shared settings | aurora_settings_registry.py, aurora_settings_transactions.py; Preview/Apply/Undo |
| Work and inputs | aurora_runtime_work.py, aurora_input_ownership.py |
| Capture | aurora_capture_provenance.py, aurora_capture_geometry.py, aurora_capture_store.py |
| Bounded tasks/readbacks | aurora_task_continuation.py |
| Conversation/history | aurora_conversation.py, aurora_conversation_delivery.py, aurora_delivery_receipts.py, aurora_history_controls.py |
| Recovery | aurora_input_recovery.py, aurora_recovery_reconciliation.py, aurora_recovery_panel.py |
| Execution history | aurora_execution_inspector.py, aurora_execution_evidence.py, aurora_execution_recording.py, aurora_recording_store.py, aurora_recording_browser.py |
| Goals/scenes | aurora_goal_store.py, aurora_gameplay_scene.py |
| Retrieval | aurora_episodic_retrieval.py, aurora_search_query.py, aurora_retrieval_commands.py, aurora_retrieval_results.py |
| Providers | aurora_codex_oauth.py (legacy), aurora_chatgpt_auth.py / aurora_chatgpt_transport.py (Aurora subscription), aurora_subscription_worker.py (optional bounded inference), aurora_responses_reasoning.py |
| Offline console | aurora_validation_console.py, aurora_validation_worker.py, aurora_validation_web/ |

## Flow and evidence

Input enters the shared inbox/admission path, then command preparation/worker execution produces correlated receipts. Settings have observed state/version and supported same-session rollback. Held inputs retain original ownership/routing through cancellation; uncertain cleanup must not be reported as released.

`enqueue_or_execute_command` stamps batch/task/origin request identities. `ingest_command_result` preserves sanitized typed receipts. Optional `CommandReadbacks` selects bounded same-task results for `send_prompt_to_chatgpt`; preparation/submission/response/uncertainty stay distinct. The serialized turn wrapper records local starts and provider-reported usage, with missing values unknown. Discovery scope and legacy continuation remain defaults.

`CaptureService` owns acquisition/request/lifecycle generations. Capture/drawing/persistence carry immutable frames and geometry; publication cannot acknowledge the wrong request or use pre-action pixels as a fresh observation. Optional time/attempt limits default to zero. Active native calls can survive cancellation; hard OS-call interruption is not implemented.

`evaluate_turn_scheduler` respects queue/result/observation boundaries. Optional bounded turn/time admission and readback wakes can continue a visible task without unnecessary periodic waits. New images still require new inference. Optional declared done/wait/approval/error outcomes, command reservations, reported-token thresholds, progress/latency evidence and independent plan/proposal carry policies now share that task authority. They do not independently verify success, hard-limit spending or cancel already admitted work. Optional durable queued-input recovery, cancellation and explicit retry are implemented; full task-state resume remains open.

`auth.subscription_policy=bounded` owns one hidden inference child with read-idle/deadline limits and local cancellation; `legacy` remains default. Complete output is revalidated in the parent. Authentication/catalog preflight stays in the parent under its own timeouts. There is no automatic request replay, billing fallback or claim of provider-side cancellation.

## Memory and compatibility

Recursive goal save/load and nested ID allocation are repaired. Everyday memory commands have scoped receipts, complete argument checks and explicit unchanged/failure states. Advisory hierarchy dispatch and preserved explicit horizons are selectable, with legacy defaults and personal/system profile support. Optional coherent projection, recent-journal ordering, completion annotation and horizon/goal identity are implemented. Inspect horizon provenance, manual and derived sources and active limits through the current status and command catalog. History edit/pin uses revisions; old exact-timestamp commands retain their semantics. Ordinary-message/person/date-range search and deletion are not implied by episodic filtering.

All commands, legacy policies, action modes and valid configurations remain. Feature visibility, enablement, permissions, billing and scheduling are separate. Read current state rather than inferring it from a UI selection or historical log.

## Validation boundary

The guarded preview checks cover isolated launch, context and recovery workflows. Validate live provider access, display calibration and long sessions for the chosen environment.

Use the adjacent generated map, call tree, symbol index and function skeletons to locate functions. `tools/generate_aurora_references.py --check` verifies the exported source and references agree.

## Cinder Live Ink

[Local entry](../../docs/notes/aurora_buddy_live_ink.md) · [Window pins](../../docs/notes/aurora_buddy_window_tracking.md) · [Orbit Lab](../../docs/notes/aurora_buddy_rotation_lab.md) · [Workflows](workflow-map.md)

`PickedObject` → `ObjectReader` → `WindowTrack` binds one Windows item inside its client. The display layer uses the original decision ID across new positions. [Object motion](workflow-map.md#object-tracking) · [Two-card lesson](workflow-map.md#window-lesson).

[Temporary speed dial](workflow-map.md#speed-dial) → signed rate, recent path and constant-speed forecast.
[Two gears](workflow-map.md#property-links) → exact signed RPM ratio, unlink, identity loss and explicit reconnect.
[Gestures](workflow-map.md#gestures) → accepted steps, target-free copy, new live reference and one play.
[Typed links](workflow-map.md#property-links) · [Motion](workflow-map.md#motion) → timing, numbered bands and springs. Named gaze sets track projected centers independently.

[Flows](workflow-map.md#flows) → shared routes, distinct effect revisions, one ID ledger, bounded lifetime.

[Routes](workflow-map.md#routes) → preview the physical path, then fly with one decision and one clock.
