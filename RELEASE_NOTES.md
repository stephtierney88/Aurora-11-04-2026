# Aurora 2 · Preview 388 · December 26, 2026

This Windows developer preview brings independent Chats, context inspection, and reviewed file edits into the Control Panel. The release tag is `preview-2026.12.26-r388`. See the [upgrade steps](UPGRADING.md) before opening an existing recovery store.

## What changed since Preview 84

- Open **Chats** to keep drafts, saved context, history, queue entries and route choices by conversation. Check the effective Subscription or API route before sending. A new request can use the shared sequential model slot once it is free.
- Inspect the context shelf before sending. Review available sources, draft and queued versions, and recorded evidence. Description and Summary views can link back to bounded originals. Request inclusion is a separate choice.
- Use the docked or pop-out console to discover and inspect Chat data. Moving the console preserves drafts, selections and pending observations.
- Select files under an authorized workspace root for bounded reading. Review a single-file proposal, compare the diff, then explicitly preview and apply it. Inspect the resulting receipt and backup. Direct file and Python tools require their own configuration.
- Search historical messages, annotations and transcript metadata. Optional recording, verified archives, compact history and expanded planning horizons provide additional ways to manage long sessions.
- Durable recovery now supports verified archive activation. The original read-only preview remains available. Restart and cancellation handling preserve evidence of uncertain delivery. A concurrent first-open fix protects transcript initialization.
- The optional **Support Aurora** reminder has a weekly cap, a 30-day snooze and a permanent opt-out. Profile links open on request. Reminders run in the Control Panel and stay out of model requests.

## Operating boundaries

The catalogue contains 445 runtime and 19 desktop bindings. The panel exposes 27 views and 76 registered settings. Existing legacy controls and command aliases remain available. Use [the operator guide](README_FOR_AI.md) for discovery and [the human guide](README_FOR_HUMANS.md) for setup.

Checks covered isolated installation, guarded synthetic runtime and panel workflows, duplicate handling, archive recovery, and snapshot integrity. Test inputs and providers were synthetic. Live provider endurance, broad display scaling and desktop calibration remain separate checks. Temporary child reviewers and concurrent agent workspaces are planned in the [roadmap](docs/notes/aurora_runtime_roadmap.md).

## Release verification

The public snapshot includes a file list, SHA-256 digests and the release identity in `SNAPSHOT.json`. See [versioning](VERSIONING.md) for the relationship between the source revision, snapshot and tag.
