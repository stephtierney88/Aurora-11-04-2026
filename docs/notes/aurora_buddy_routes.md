# Fly a route with Cinder

[Windows setup](../../README_LITTLE_BUDDY.md) · [Live Ink](aurora_buddy_live_ink.md) · [Guide for operators](../../for_skydiver.md) · [Sample commands](../../assets/little_buddy/route-lab.jsonl)

## Move a waypoint

Open [Cinder](../../launch_cinder.cmd) with the Windows 2D install. **Route** sits beside **Teach**. Choose **Flight** to move Cinder or [Stream, Particles or Wave](aurora_buddy_flow.md) to animate a separate path. A flow has an editable start. A flight starts at Cinder. Preview 442 predates both.

1. Choose **Show → Route** on the full bar. The editor opens with four destinations. Find the small map inside the bar. The amber number is selected.
2. Drag **2** downward on that map. Watch the dots change on the desktop. The overlay stays click-through. Turn off **Show path** for a private preview inside the bar.
3. Click **Smooth** to try **Straight**, or **Even speed** to try **Ease ends**. The buttons show the current values. Check the travel time, path length and screen-edge clearance.
4. Choose **Fly once** at bottom right. The editor folds and the flight starts from Cinder's current position. **Stop flight** remains available in Compact. **Hide** clears the projection. **Exit** or Esc with the bar focused ends the session.

You can open **Route** before Show. That gives you a map without starting the display timer. The map uses the current Screen or Region. The desktop preview starts only after Show. If the route goes near the expanded bar, move the bar or adjust a point. Cinder can travel behind a window that covers the projection. Clearance measures room for the avatar inside the primary display. It cannot certify that a label, a real button or another window is unobstructed.

## Edit precisely

| Goal | Action |
| --- | --- |
| Add a destination | Click an empty spot on the map. **Insert** adds a midpoint on the selected leg, using the preceding leg at the end. |
| Select or move | Click a number or use **‹ / ›**. Enter percentages in **X %** and **Y %**, then **Set point**. With map focus, arrow keys nudge by 0.1 percentage point. Shift makes that 1 point. |
| Reorder or delete | **Earlier**, **Later**, **Remove** or the Delete key on the map. Nonadjacent stops may revisit the same place. Separate adjacent stops. |
| Reject a drag | Release outside the map, right-click or leave focus. A competing accepted decision cancels a pending drag. |
| Recover a shape | The editor has 40 point edits of Undo and Redo. **Start over** empties the map. **Example** restores four points and 3,800 ms. Example and Load entry start a new edit history. |
| Reuse a line | Paste a route in the main box. **Load entry** copies the points, settings, explicit ID and optional text into the editor. **Draft line** prepares the revised text for inspection. Check it, then **Send**. |

Close preserves a draft for the same area. A changed region or display invalidates it. The bar's Clear and Hide discard the editor draft. Neither frees previously used IDs. The bar will keep an unrelated typed command. Clear the text yourself before replacing it, or load the route you meant to edit.

## Choose who can edit the projection

The primary overlay always passes clicks through to other apps. Both optional modes start off. Choose **Show** and **Show path** first. Each mode lasts up to 60 seconds or the remaining session time, whichever ends first. Arming one releases the other. Switching off both keeps the original map controls.

| Mode | What responds |
| --- | --- |
| Default | Edit inside the bar. The desktop dots and outlined numbers only display the route. |
| Grab on screen | Only the **solid** numbered circles and two solid diamonds on the chosen Bézier leg take ordinary pointer events. Drag one and release. A right-click on a handle turns grabbing off. The guide itself stays click-through. |
| Virtual cursor | A gold crosshair marks the selected point or handle. Keep mouse focus on the map for keyboard nudges, use X and Y, or allow an attached sender to adjust a named target with a fresh revision. This creates no desktop hit areas. |

The solid shapes are tiny separate Windows controls. Moving them does not move the OS cursor by code. There is no global hook, click forwarding or click protection over other apps. Native grabbing treats an automation click like any ordinary click. Cinder cannot infer who generated it. Choose **Virtual cursor** if edits should arrive only through the bar or an explicitly attached sender.

Stay on the primary display and release clear of the bar. A grip hidden by the bar can still be adjusted on the map. A missed drop, invalid location or loss of focus during a desktop drag restores the previous shape. Turning **Show path** off, folding the editor, an intervening command, a changed area or reaching the time limit disarms the handles. No path edit spends a flight ID. A pinned window, active scene or active route must be released before enabling desktop handles.

## Shape a cubic Bézier

1. In **Route**, tick **Bézier**. Select waypoint **2**. Its incoming leg runs from point 1 to point 2.
2. Drag **A** on the map to change the departure from 1. Drag **B** to shape the approach to 2. With **Grab on screen**, use the two solid blue diamonds on the desktop. With **Virtual cursor**, choose **A**, **B** or **Point** in the bar and use the arrow keys or enter precise percentages.
3. Choose **Reset bend** for this leg to put its handles back at one third and two thirds of the straight chord. Undo restores both. Uncheck **Bézier** to use the previous automatic curve. The manual handles stay in the open draft until you reset or replace it.

```text
b route 25 47 83 58 curve=bezier a2=40.6,30.5 b2=67,73.7 pace=ease ms=5100
```

Each leg ends at the numbered destination. Leg 1 starts at Cinder's current position. A handle uses the same percentage space and safety margins as a stop. Omitted handles use the chord thirds. Explicit handles are fixed positions in the area. Reordering a destination carries its handle pair along, removing it drops that pair. The manual curve can loop or pass outside the rectangle between its endpoints. Inspect the dots before sending. Auto Smooth keeps each leg inside that rectangle.

## Attached virtual cursor

The operator opens **Route** on the existing `--live-ink --ink-stdio` bar and enables **Virtual cursor** while the map is visible. A sender cannot arm this mode with a command. Read `{"status":true}` and use the current `route_cursor.token` in place of `TOKEN` below. This example adjusts point 2. Use `a2` or `b2` for a handle when Bézier is on.

```json
{"cursor":{"token":"TOKEN","target":"p2","x":45.5,"y":36}}
```

A successful edit returns `edited` with a new revision. Use that token for the next edit. A used or expired token and a malformed edit are refused. The existing pipe also rejects inputs one second old or from another display generation. On uncertainty, read status and review the visible result before deciding again. The cursor reply contains no caption or typed command. It does not dispatch a flight. The operator can choose **Fly once**, or the sender can submit a separate numbered route through the normal command channel. This is an editing protocol for an existing attached session. It opens no listener or network connection.

## Command and timing

```text
r1 route 29.5 31.8 45.8 64 66.4 33 86 56.9 curve=smooth pace=even ms=4300 | Follow the bends.
```

- Give one to eight destinations, each an X and a Y from 0 to 100 with up to one decimal. The origin is implicit. Screen percentages start at top left. With Region active, the same percentages refer to that rectangle. A target too close to the display edge, a collapsed projected leg or invalid timing is rejected before spending an ID.
- **curve** defaults to **smooth**. Each cubic leg goes through its destinations without overshooting either coordinate. **straight** keeps each leg linear. Both measure length in physical pixels, so a tall and a wide display can give different segment times.
- **pace** defaults to **even**. Longer legs get proportionally more time. **ease** accelerates once and slows once over the entire route. **ms** is the total travel time, 500–9,000 ms, default 3,200. After arrival, the suggestion holds briefly and returns home during its last 300 ms. The homeward motion is outside the authored route.
- An optional caption follows the vertical bar. No recording, desktop sampling, web access or synthetic mouse input is needed. **Steady** allows inspection and suppresses travel. Local movement takes priority.
- Use **path** for an ink stroke, **fly** for a swoop or an approach to a target and **route** for absolute stops in an area. A route does not follow a moving object. [Teach](aurora_buddy_gestures.md) uses retargetable steps. Use [Scenes → Record cues](aurora_buddy_reusable_scenes.md#record-cues) to keep an accepted route and its timing.

## Retries and interruption

Preview, text drafting and edits use no IDs. One flight uses one decision, even with eight stops. A matching retry returns duplicate without restarting. Different details under a spent ID conflict. Auto ID recognizes an equivalent route even after Clear or Hide. For a deliberate repeat use **Fresh ID → Send**. **Fresh ID** alone only fills the box. The local session still has one 320-decision limit.

Send `r2 stop_motion` with a fresh ID to end a flight from the command line. A button for an old flight cannot cancel its successor. A new movement replaces the old movement. Changing the drawing area retires the old route. Use the scene's own Stop control for a running scene.

## Offline rehearsal

From a Windows Command Prompt in this folder's project root, choose a new output filename.

```bat
launch_little_buddy.cmd --live-ink --ink-guide
launch_little_buddy.cmd --live-ink --headless --frame NEW.png < assets\little_buddy\route-lab.jsonl
```

The guide includes `entry.route`. The sample contains straight travel, one duplicate and smooth travel. Expect two accepted decisions, one duplicate and route ID `s` at 9.1 seconds. The saved frame shows Cinder's final position. Only a visible Route editor projects a dotted preview. Attached and headless clients send explicit IDs and can read the active `route` summary, including count, curve, pace, milliseconds, length, clearance and Steady state.

[Runtime](../../aurora_reference_maps/runtime/workflow-map.md#routes) · [Editor](../../aurora_reference_maps/ui/workflow-map.md#route-editor) · [Regression tests](../../tests/test_buddy_live_ink_routes.py)

Geometry and timing are independent. A leg's Bézier handles shape the path. **Route → Motion** adjusts time against distance for the whole trip. Try **Float → See layers → Play** before Show. Compare a slow wave with a fast one by unticking row 2 under Use. [Flight dynamics](aurora_buddy_motion.md) covers timing handles, playback, derivatives, springs and the sample command file.
