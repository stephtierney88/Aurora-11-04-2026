# Pokemon Playbook Lite

## Optional dialogue timing and goal projection (Implementation 96)

For typewriter text, `OBSERVE_SCREEN_QUIET(frame_id,3,0.25,0.5)` can collect at most 12 fresh captures in one standalone command, then return its exact final frame/receipt for the next inference. Requires request-only capture and verified geometry/provenance. Quiet is sampled pixels only, not dialogue completion or absence of choices; inspect before pressing anything. `OBSERVE_SCREEN_CHANGE`, explicit screenshots/settle and heartbeat modes remain. This has guarded offline evidence, not new native gameplay acceptance.

`SET_INFERRED_GOAL_POLICY(explicit_only)` is an operator/session option (startup `AURORA_INFERRED_GOAL_POLICY=explicit_only`) that stops ordinary narrative words like “missing” from creating persistent generic goals. Explicit goals/associated-goal fields still work. Old generic Apriority strings remain labeled origin/freshness unverified; they are not proof of a present blockage. `legacy` restores old promotion/projection. Per-entry provenance and escalation freshness remain future work.

## November 9 — optional client-area fit (Implementation 92)

For a verified emulator target, `SET_CAPTURE_TARGET(foreground_client)` with `SET_CAPTURE_RESIZE_POLICY(fit)` captures the Win32 client and preserves its proportions within the configured maximum canvas. On this host a measured 480×320 FireRed client becomes 1152×768, without the large OS menu/title area. Actual physical crop/scale remain in each frame. `foreground`/`stretch`, old flag resolution and legacy geometry remain; do not generalize this target to browser tasks needing their toolbar. Capture contract (development reference omitted from this snapshot).

The native supervisor accepts explicit `--capture-target foreground_client --capture-resize-policy fit`; its readiness guard requires that exact selected kind plus owned HWND/PID and fresh acquisition. It must not weaken to “any foreground window.” Saved fixtures/defaults without these options keep `foreground`/`stretch`. Live inference starts only after readiness. Grid labels are regenerated for a fit canvas, and guarded checks cover queued-policy freezing, physical origins, cancellation/failure and legacy behavior. Provider overload still stops safely; one-shot recovery is planned (development reference omitted from this snapshot), not silently enabled.

## November 9 — compact Init and task-flow menu taps (Implementation 91)

With `task_flow`, fresh title/main_menu scenes permit one explicit `GB:press(up|down|left|right)` without a repeat argument. Current system and visual prompts share this guidance; confirm/back, action locks, Auto/Assist/Safe, focus and owned-input cleanup retain their existing authority. Legacy policy still uses `GB:move_key(direction, 1)` for directional menu navigation. That command includes a 1.35-second legacy delay and estimates tile movement; it is not a menu-selection measurement. Unknown scenes, repeated taps and longer holds do not gain this new admission.

Scoped Terra 6.1 low/subscription production-worker testing verified Bag → Key Items → Oak's Parcel → closed menus, using directional taps and explicit task completion in 44.38 seconds. A separate ten-minute attempt reached a wild battle but stopped at 244.71 seconds on provider overload; it did not finish the acceptance duration. Guided context search/read plus one goal and four descriptive horizons worked. Review (development reference omitted from this snapshot). Do not infer autonomous encoded-command construction, parcel delivery, Astra restoration or long-session reliability from this evidence.

The measured game client was 480×320, but capture still resized the 516×538 outer window to 1366×768. Next qualify an optional client-area/aspect-preserving path before longer runs. Keep the existing capture route available. The compact shipped Init now fits its default system cap; validate the complete file against that cap whenever adding guidance so system_once can remove only an exact duplicate safely.

## Native production-worker testing (Implementation 50)

The user requested a scoped 25-minute Pokémon test without Codex CUA. The opt-in supervisor in `tests/live_pokemon_production.py` uses Aurora's actual capture/drawing/scheduler/command workers and saved subscription transport. Read the review (development reference omitted from this snapshot) for the timed result, earlier diagnostic attempts, interventions and limits; this does not grant blanket future native authorization or qualify all desktop input.

Measure the **game client** before starting: on this host, VBA's high-DPI wrapped menu reduced a nominal 480×320 view to 480×263 and clipped the battle/dialogue bottom. Correcting measured client height, using high latest-image detail, focusing the client once and parking the pointer outside materially improved visibility. Existing `AURORA_GAME_CLICK_TO_FOCUS=false` disables repeated center clicks for that isolated profile; use it only after verifying focus/input. Turning off the cursor label does not hide its glyph. Preserve legacy focus/scaling paths for other environments.

Use zero heartbeat explicitly for the command-driven test; the CLI now shares the setting coercion. A bounded task stops when inference is paused, so turning it back on alone is not durable same-task resume. A screenshot receipt is not visual success. Goal priority/significance are optional opaque labels; supply them when requested. Use the separate mid/long horizon commands and inspect their stored readback instead of treating prose in general context as those fields.

## Longer task-flow proof (private Implementation 33)

The repaired ten-minute continuation won Gary's battle, healed and won a Route 1 wild battle using Sol 6.1 low, with no sampled pending proposals or fixture approvals. Scene evidence now ignores quoted NPC dialogue, recognizes closed dialogue and accepts dialogue over a location. Use explicit current `Scene:` labels, and quote full horizon prose, e.g. `UPDATE_PINNED_SHORT_TERM("Finish the battle, then leave Oak's lab.")`. Under task_flow the four horizon commands preserve comma prose; legacy keeps first-argument behavior. Check actual stored content, not only save/load success. Sol low → one Astra medium → Sol low was independently reverified with returned model IDs. See `docs/reviews/2026-11-04/implementation-33.md` for exact results and remaining production-worker limitations; these adapter tests are not full AT2 acceptance.

## Optional task flow (private Implementation 32)

Task flow's follow-up admits one explicit GB battle menu/confirm press or hold <=.25s; legacy still holds battle inputs. Broader battle actions remain reviewed/rejected. Current Init requires bare scene labels and numeric COMPLETE_GOAL IDs. Save/load success does not prove the model used the right goal ID; inspect the status/receipt.

The user resumed scoped native testing for this slice. Recommended test profile: Sol low, Astra medium on call, Regular speed, Auto execution with task_flow policy, requested capture enabled, per_capture scheduling and zero periodic turn heartbeat. Applying Command-driven preset does not select Auto or enable inference. Legacy admission/timing remain available. Explicit directional GB press/holds up to one second may run on fresh reported overworld scenes; unknown scenes and long/indefinite directional movement retain existing review/rejection. Use 2–4 actions on clear calibrated paths, one on menus/uncertain transitions, then inspect a fresh image. Update changed goals/route/horizons rather than rewriting them every turn; after two failures revise or request Astra. Current run results and fixture limitations are in `docs/reviews/2026-11-04/implementation-32.md`. Do not infer unrestricted future native authorization from this note.

## Current private scene policy (Implementation 26)

Default evidence mode reads fresh `Scene: overworld` / `Observation: bedroom stairs visible; no battle interface` sections before command admission. Plans, old receipts and arbitrary historical context are excluded. Missing, expired or conflicting reports remain unknown and reviewed; text reports are not independent visual or screenshot-freshness proof. `SET_GAMEPLAY_SCENE_POLICY(legacy)` restores the earlier heuristic explicitly. Scope/focus/input ownership checks remain active under both policies. Goal SAVE_TASKS/LOAD_TASKS now support recursive validated round trips and atomic writes; `SET_GOAL_SAVE_FORMAT(legacy)` retains the old file shape. Malformed existing files are preserved and rejected. Current guidance does not authorize another native gameplay run.

## Adaptive effort for gameplay

For an opted-in Astra Responses session, routine low effort may request a single high turn with SET_NEXT_REASONING_EFFORT(high, puzzle). Aurora validates the unlocked request in assist/auto mode and explicitly returns to the normal battle/review/dynamic policy afterward. A high-effort decision is not a fixed duration; check a fresh observation before delayed inputs. Held-input ownership and stale-observation gameplay proof remain open at 4B3/4B4; do not resume native capture automatically. See [adaptive reasoning](adaptive-reasoning-reference.md).

September 5, Implementation 08: explicit GB uses admitted game mapping, backend and confirmed focus, including when the configured game backend is PyAutoGUI. Explicit PYAG stays literal desktop input. Known mode selectors before unprefixed actions are projected in order; queued/timed actions retain their admitted route and report it in desktop_results.action_route. This has guarded/fake-input proof, not new live gameplay/calibration proof. Indefinite held-key ownership remains next.


## Purpose
- Give Aurora and operator-side models a compact gameplay guide for VBA-RR Pokemon runs without loading large code sections.

## Default profile
- FireRed is the default live-test profile.
- Blue remains supported for secondary regression and profile plumbing checks.

## Core input model

September 5 runtime contract update: existing `GB:` translation, configurable mappings and scan-code selection remain. Invalid arguments/keys reject the complete batch; an unconfirmed game focus sends no game input and does not fall back to another backend. Input failures block later batch commands and produce typed uncertain/not-started results. A submitted result does not prove movement, menu progress or the requested number of tiles. Timed input attempts release on cancellation; explicit indefinite holds still require a matching release using the same GB/backend context. Tile calibration and live gameplay proof are unchanged by this offline-tested repair.
- Aurora issues gameplay actions through `GB:` commands, then routes them into the emulator window through normal desktop focus plus keyboard input.
- `h` maps to Start in the current setup.
- Directional movement remains single-step by default unless a longer hold is explicitly chosen.
- VBA-RR gameplay input currently depends on the emulator window actually owning focus. A correct command can still fail to move the game if a menu, editor, or other window is foreground.

## FireRed notes
- FireRed is visually easier for the model than Blue because it has richer color and stronger scene contrast.
- In-game `SAVE` is not treated as trusted emulator persistence for soak runs.
- Operator save-state behavior is informational only:
- `F1` saves to slot 1.
- `Shift+F1` loads slot 1.
- `Shift+F2` through `Shift+F10` save to slots 2 through 10.
- `F2` through `F10` load from slots 2 through 10.
- These are operator/manual notes, not callable Aurora runtime commands.

## Suggested slot discipline
- FireRed main branch: slot 1.
- FireRed side experiments: slots 2 and 3.
- Blue main branch: slot 4.
- Blue side experiments: slots 5 and 6.
- Slots 7 through 10 remain free for future use.

## Recovery playbook
- If gameplay seems obstructed, first suspect wrong foreground window, dropdown menus, or editor/desktop dominance.
- Safe recovery order:
- refocus VBA-RR
- dismiss stray menu or dropdown with `Esc`
- click the emulator client area center if needed
- retry one small movement or Start press
- If a run remains obstructed, prefer diagnosis over spamming inputs.

## What to report during debugging
- visible scene guess
- foreground window guess
- whether gameplay looks unobstructed
- last input attempted
- whether the attempt visibly changed the scene
- safest next action if confidence is low

## Known weak points
- Foreground can look correct while a menu layer still steals input.
- Stale chat/runtime text can briefly mislabel the current view after recovery.
- Overlay/input logs can show a dispatched key even when the game itself did not respond.
