# Runtime ownership and failure boundaries

Start with [the overview](overview.md) and open the [module index](skeleton-navigation.md) for exact source locations. The full helper and runtime skeletons are searchable when the caller is unknown.

| Question | Start here | Evidence to check |
| --- | --- | --- |
| What can run? | `aurora_command_catalog`, `aurora_command_contracts`, `aurora_control_plane` | Binding, current policy, admission result and terminal receipt. |
| Which settings apply? | `aurora_settings_registry`, `aurora_settings_transactions`, `aurora_default_profiles` | Scope, old and proposed values, version, effective readback and available rollback. |
| Where did a Chat turn go? | `aurora_chat_catalog`, `aurora_chat_inputs`, `aurora_chat_history` | Selected Chat, queue identity, attempt, history head and confirmed delivery. |
| Which material reached preparation? | `aurora_chat_context_projection`, `aurora_chat_context_preview`, `aurora_context_accounting` | Selected versions, missing material, token estimates and recorded request evidence where available. |
| Which model route was used? | `aurora_message_routes`, `aurora_chat_settings`, `aurora_chat_runtime` | Effective route, frozen plan and provider response metadata. A sign-in alone gives no billing decision. |
| Who owns a file change? | `aurora_chat_edit_applications`, `aurora_direct_edit_scope`, `aurora_direct_write_guard` | Exact target, source revision, review ticket, write receipt and verified backup. |
| What survives a restart? | `aurora_input_recovery`, `aurora_recovery_reconciliation`, `aurora_readback_recovery` | Durable identity, interrupted or uncertain state, activation settings and explicit resolution. |
| Where is an original? | `aurora_transcript_store`, `aurora_transcript_archive`, `aurora_selective_read` | Journal identity, segment digest, bounded range and any coverage gaps. |
| Which work can be stopped? | `aurora_runtime_work`, `aurora_input_ownership`, `aurora_worker_admission_owner` | Exact cancellation generation, active work, held input owner and final cleanup evidence. |

## Tracing an unexpected result

Locate the original request and owner before looking up its latest receipt. Compare the recorded request version with the currently observed state. Inspect gaps or uncertain outcomes before deciding whether to retry. The [interaction tree](runtime-interaction-tree.md) distinguishes the common routes.

## Optional integrations

The browser lab has a separate headless fixture and explicit observation ownership. The read-only Blender, FL Studio and OBS adapters have separate configuration and availability checks. A fixture result only describes its own environment. For settings and supported syntax, consult the shipped [reference packs](../../docs/reference-packs/) and [command catalog](../commands/commands.json).

## Cinder Live Ink

[Local entry](../../docs/notes/aurora_buddy_live_ink.md) · [Window pins](../../docs/notes/aurora_buddy_window_tracking.md) · [Orbit Lab](../../docs/notes/aurora_buddy_rotation_lab.md) · [Workflows](workflow-map.md)

`PickedObject` → `ObjectReader` → `WindowTrack` binds one Windows item inside its client. The display layer uses the original decision ID across new positions. [Object motion](workflow-map.md#object-tracking) · [Two-card lesson](workflow-map.md#window-lesson).

[Temporary speed dial](workflow-map.md#speed-dial) → signed rate, recent path and constant-speed forecast.
[Two gears](workflow-map.md#property-links) → exact signed RPM ratio, unlink, identity loss and explicit reconnect.
[Gestures](workflow-map.md#gestures) → accepted steps, target-free copy, new live reference and one play.
[Typed links](workflow-map.md#property-links) · [Motion](workflow-map.md#motion) → timing, numbered bands and springs. Named gaze sets track projected centers independently.

[Flows](workflow-map.md#flows) → shared routes, distinct effect revisions, one ID ledger, bounded lifetime.

[Routes](workflow-map.md#routes) → preview the physical path, then fly with one decision and one clock.
