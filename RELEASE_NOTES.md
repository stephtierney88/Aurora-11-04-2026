# Aurora 2 · Preview 450 · December 30, 2026

This Windows developer preview brings independent Chats, context inspection, and reviewed file edits into the Control Panel. The release tag is `preview-2026.12.30-r450`. See the [upgrade steps](UPGRADING.md) before opening an existing recovery store.

[Try Riverlight offline](assets/little_buddy/Riverlight.html) or start with the [Windows companion guide](README_LITTLE_BUDDY.md). It explains the small install, optional renderer, sample mesh and AI connections.

## New since Preview 448

- Try **Route → Motion** to shape timing, mix four signals and add a spring. Watch a set of targets. Redirects keep the rendered pose on square and portrait displays. [Flight guide](docs/notes/aurora_buddy_motion.md)
- Use **Parts → Links…** to connect two motors or drive a wheel and needle from one flight. Preview units and signed values. Draft, then Send once. Unlink holds and Restore resumes the prior rate. Existing gear ratios, IDs and retries retain their meaning. [Two examples](docs/notes/aurora_buddy_property_links.md)
- A short color-only handoff keeps linked parts visible at reversals. The revised Windows flicker check and manual Restore still need a hands-on pass. The offline controller replay covered both.

## New since Preview 442

- [Little Buddy for Windows](https://github.com/stephtierney88/Little-Buddy) has its own public repository, an isolated setup, a local check, an offline start page and instructions for Codex and other assistants. Aurora still includes the companion and the [flat engine ZIP](https://github.com/stephtierney88/Aurora-11-04-2026/releases/download/preview-2026.12.30-r450/Little-Buddy-Windows-450.zip).
- [Track and switch](docs/notes/aurora_buddy_window_tracking.md#rehearse-a-correction), [adjust a speed dial](docs/notes/aurora_buddy_speed_dial.md) and [link two gears](docs/notes/aurora_buddy_gears.md). [Teach](docs/notes/aurora_buddy_gestures.md) can retarget reviewed commands.
- [Route](docs/notes/aurora_buddy_routes.md) edits waypoints and Bézier handles, with optional on-screen and virtual edits. [Flow](docs/notes/aurora_buddy_flow.md) animates up to three independent streams, particle paths or traveling waves. Signed speed, pause, edit and Stop preserve spent IDs. The original numeric turbine flow command still works.
- Optional **Support** appears in **Guide** and **Say & tune**. The local companion never opens a profile automatically.

## New since Preview 441

- [Standalone Windows download](https://github.com/stephtierney88/Aurora-11-04-2026/releases/download/preview-2026.12.30-r442/Little-Buddy-Windows-442.zip). Open **START_HERE.txt** in the extracted folder. **Show → 2D demo** introduces Cinder without Chrome. The original 30-second turbine lesson is under **3D demo**.
- [Drag to object](docs/notes/aurora_buddy_window_tracking.md#follow-an-object) follows a supported accessibility target in a moving window. A separate foreground window ends the selection. Try **Select A’s Review** in the [local exercise](docs/notes/aurora_buddy_window_tracking.md#practice-moving-and-switching).
- **Repeat · Fresh ID** appears when a command matches an earlier decision. It prepares a new line for intentional repeats. Send remains separate. Clear and Hide preserve the receipt ledger.
- Existing window and Shift picks, screen percentages, settings, commands, scene formats and older recovery stores keep their prior behavior. No live service starts with the local demo.

## New since Preview 388

- Open [Cinder](launch_cinder.cmd) for local desktop explanations, or use the Little Buddy controller in Panel options. Use the [field guide](for_skydiver.md) for the exact command spelling. Speech and visual offers share the existing ownership and dismissal controls.
- Edit individual drawings, follow a mark or 3D part, combine a flight with a caption, and save a selection or lesson in [Scenes](docs/notes/aurora_buddy_reusable_scenes.md). An operator can [pick a window or native child](docs/notes/aurora_buddy_window_tracking.md). Screen coordinates remain the default.
- Compare nested and tilted rotation in [Orbit Lab](docs/notes/aurora_buddy_rotation_lab.md). Reassigning the older drive still resets its phase. The new rotation controls preserve pose when changing rates.
- Give a temporary reviewer selected copies, inspect its result, and explicitly choose which passage to return to its parent. Check project and conversation context before sending. Keep uncertain requests under review.

## Earlier capabilities since Preview 84

- Open **Chats** to keep drafts, saved context, history, queue entries and route choices by conversation. Check the effective Subscription or API route before sending. A new request can use the shared sequential model slot once it is free.
- Inspect the context shelf before sending. Review available sources, draft and queued versions, and recorded evidence. Description and Summary views can link back to bounded originals. Request inclusion is a separate choice.
- Use the docked or pop-out console to discover and inspect Chat data. Moving the console preserves drafts, selections and pending observations.
- Select files under an authorized workspace root for bounded reading. Review a single-file proposal, compare the diff, then explicitly preview and apply it. Inspect the resulting receipt and backup. Direct file and Python tools require their own configuration.
- Search historical messages, annotations and transcript metadata. Optional recording, verified archives, compact history and expanded planning horizons provide additional ways to manage long sessions.
- Durable recovery now supports verified archive activation. The original read-only preview remains available. Restart and cancellation handling preserve evidence of uncertain delivery. A concurrent first-open fix protects transcript initialization.
- The optional **Support Aurora** reminder has a weekly cap, a 30-day snooze and a permanent opt-out. Profile links open on request. Reminders run in the Control Panel and stay out of model requests.

## Operating boundaries

The catalogue contains 447 runtime and 19 desktop bindings. The panel exposes 27 views and 76 registered settings. Existing legacy controls and command aliases remain available. Use [the operator guide](README_FOR_AI.md) for discovery and [the human guide](README_FOR_HUMANS.md) for setup.

This preview includes bounded offline checks of replay, motion, cancellation, recovery and duplicate handling. The Windows geometry check used owned windows with simulated foreground and drop selection. Test real focus and display scaling on your setup. A window pin follows the client area. Scrolling within it can change the subject. No input shield, provider session or recording starts with a pick. See the [roadmap](docs/notes/aurora_runtime_roadmap.md).

## Release verification

The public snapshot includes a file list, SHA-256 digests and the release identity in `SNAPSHOT.json`. See [versioning](VERSIONING.md) for the relationship between the source revision, snapshot and tag.
