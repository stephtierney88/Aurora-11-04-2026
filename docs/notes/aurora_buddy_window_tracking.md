# Pick a window in Cinder Live Ink

Windows Preview 441 · [Start Live Ink](aurora_buddy_live_ink.md) · [Operator guide](../../for_skydiver.md#window-coordinates-on-windows-441) · [Linked drawings](aurora_buddy_attachments.md)

## Follow a selected client

1. Open [Cinder](../../launch_cinder.cmd) and choose **Show**. Use the primary display with both windows visible. Start in Screen coordinates. Sending `screen` clears existing 2D ink, so finish or save that work first.
2. Hold **Drag to window**, move onto the content area of the intended window and release. The pick handles geometry only. It does not activate the target or send a click, drawing or caption. A new row shows the tag, size, reported DPI, pick percentages and number of pinned drawings.
3. Choose **Draft arrow**. Check the screen pixel preview, then **Send**. Move or resize the window. An arrow at 50%, 50% stays at its client center. Ordinary unprefixed marks still use the screen or the current region.
4. For a child control, **Release** first. Pick again while holding **Shift** on mouse release. This requires a distinct visible Windows child handle owned by the same process and UI thread as its top-level window. Check that the scope reads **Control** and the displayed dimensions make sense. A custom drawing or browser page may expose a single large rendering surface. That handle cannot identify a button within the surface.
5. In **Marks**, choose **Detach** on a live mark to keep it at the current screen position. **Release** retires the remaining pins. A hidden, lost or expired selection cannot take another window's identity. Pick again for a new destination. **Hide** and **Esc** still disarm the local layer.

## Coordinates, retries and cleanup

Use the exact current tag. The example tag below is illustrative. Use a fresh decision ID for each new action, including intentional repeats. An ordinary retry keeps the original ID, tag, geometry and text.

| Example | Meaning |
| --- | --- |
| `a window 123456abcdef arrow 50 50` | Point just outside the middle of the client. |
| `b window 123456abcdef frame 10 25 90 75` | Size a corner frame from two relative corners. |
| `c window 123456abcdef cue fly 18 65 ms=950 -> point 64 36 size=29 @gold \| Read this dial.` | Fly to a mapped destination, follow the glove with Cinder's eyes and explain at arrival. |
| `d label 15 20 \| Rotor` then `e attach d@1 b@1 top 0 -3` | Keep an ordinary label near the moving frame. The offset uses the normal drawing area. |
| `f detach b@1` | Freeze every vertex in display coordinates. The revision advances once. Expiry and identity survive. |

Use `window TAG` before a drawing or a drawing cue. Omit cue options `on` and `look_at`. A normal `look_at b@1` or `orbit b@1` can still watch a pinned drawing. A flight destination is sampled at dispatch. A gaze on the drawing updates with its current geometry. Prefer an explicit mark as the leader if the owl must circle a moving point. Links and label edits use the ordinary revision and lock checks. Detach before manual movement, geometric resizing, reattachment or saving the mark in a scene. Drafting alone never allocates a receipt. Raw pipe lines require an ID. The pipe can read `window` in status and receives selection/release events. It cannot choose a window.

Release, loss and expiry preserve command receipts. The same command cannot keep a target alive. Reusing its ID with another tag conflicts. When a pin is lost its descendants lose their targets and pending cue text is cancelled. A lost drawing can be explicitly recovered as an ordinary mark at its original authored position with the existing **Detach** action. Check the new revision first. This differs from detaching a still-visible mark, which uses the current projection.

## What the layer observes

The bar uses the existing target registry for one generation at a time. It measures both client corners in display pixels, checks visibility and foreground ownership, then converts local percentages to Buddy's 0–1000 coordinates once. The top left is zero. A percentage of 100 denotes the far edge. Coverage uses the nearest interior pixel. DPI is informational. Applying DPI or the optional half-resolution paint scale to those coordinates again would displace the mark.

During a pick, native lifetime and foreground notifications invalidate the selection on a focus change to a third window or on hide/destruction. Missing geometry, minimization, a clipped display, stale observations (450 ms), a changed parent/owner, or a different display generation end the lease. Coverage is checked at the named anchors, vertices and bounding center. This is sampled hit testing. It cannot prove every pixel of a line is visible or distinguish an application reusing the same handle for different content. Release before navigating or scrolling to another subject.

The tracker reads no target text, titles, images or keystrokes. It does not click, block input, scroll or invoke a component. Only local controls can start a pick. Live Ink stays click-through. A blank document can be a convenient visual background, but it can still receive clicks and edits. Use inert content and a clean display for demonstrations.

[Window tests](../../tests/test_buddy_live_ink_window.py) · [Runtime owners](../../aurora_reference_maps/runtime/workflow-map.md#window-tracking) · [Controller](../../aurora_reference_maps/ui/workflow-map.md#window-picker)
