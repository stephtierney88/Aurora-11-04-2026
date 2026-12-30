# Interaction paths

Use the [generated call tree](runtime-generated-call-tree.md) for static call hints and [runtime domains](runtime-domains.md) to identify the owner. Check dispatch tables, callbacks and the chosen provider path in source.

## Conversation and independent Chats

- Conversation → delivery/outbox → admission and recovery → eligible inference → delivery evidence.
- Chats → selected Chat and context → frozen input → FIFO claim → model request → saved history and confirmed response.
- History reader → explicit selection and limits → bounded original reads → accepted result with evidence.
- Workspace read → selected root and observed revisions → admitted read → saved result → bounded original inspection.
- Edit request → target and revision → proposed change → separate review → explicit Apply → backup, write and receipt.

## Context and inspection

- Metadata search → inspect identity and coverage → retrieve a bounded original → optionally include the reviewed material in a later request.
- Transcript recording → journal → verified segment and optional compressed copy → metadata search and exact reads.
- Execution inspector → recorded task, frame, request and receipt references → read-only historical detail.
- Read console → same-session request handle → bounded result. Docking and popping out transfer the observer.

## Interruption and recovery

Stop and cancel target current owners. An acknowledged cancellation can still leave evidence to reconcile if an effect already started. Check the terminal status before retrying. For archived duplicate identities, preserve linked files and follow the [restart instructions](../../UPGRADING.md).

## Cinder Live Ink

[Local entry](../../docs/notes/aurora_buddy_live_ink.md) · [Window pins](../../docs/notes/aurora_buddy_window_tracking.md) · [Orbit Lab](../../docs/notes/aurora_buddy_rotation_lab.md) · [Workflows](workflow-map.md)

`PickedObject` → `ObjectReader` → `WindowTrack` binds one Windows item inside its client. The display layer uses the original decision ID across new positions. [Object motion](workflow-map.md#window-tracking).
