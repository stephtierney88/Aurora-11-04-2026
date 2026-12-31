# Pick a window in Cinder Live Ink

Windows · [Start Live Ink](aurora_buddy_live_ink.md) · [Operator guide](../../for_skydiver.md#window-coordinates-on-windows-441) · [Linked drawings](aurora_buddy_attachments.md)

## Follow an object

Use **Show** in Screen mode. Pick one scope at a time on the primary display.

| Drag from | Release over | What 50, 50 means |
| --- | --- | --- |
| Drag to window | Window content | Center of the whole client |
| Drag to window with Shift held on release | A distinct native Windows child | Center of that child |
| Drag to object | A supported accessible item | Center of the selected item, even inside a scrolling view |

1. Hold **Drag to object** and release over a visible button, link or image. Keep the view still until the role, dimensions and tag appear. **Cancel** ends a pending read. If the accessibility provider cannot identify an item, no drawing is accepted for it. You can make a different explicit pick.
2. Verify the role and size. A button's own text or icon can resolve to the containing button. **Draft arrow** fills the entry with a center-point command. Adjust the percentages and check the pixel preview before **Send**. The same `window TAG` grammar works for a frame, path, pointer or cue.
3. Try scrolling the selected window. The original object must stay visible and retain its identity. The drawing follows measured bounds as the item moves, resizes or reflows. A separate unrelated window coming forward ends the selection. Going back does not bring the guide back. **Marks → Detach** freezes a visible mark before release.

The controller and selected window are the two allowed foreground windows. A popup or helper can interrupt the pick. Cinder does not select a different item by text, an old point or a nearby label. The attached pipe can read the current tag and issue a numbered drawing. Only a local operator can select an object. Read `window.scope`, `role`, `client_px`, `object_px` and `object_revision` for a verified object. The last two rectangles use primary-display pixels. The tag and object identity cannot be saved in a reusable scene.

## Rehearse a correction

For a Windows checkout with `--track-lesson` in `.\launch_little_buddy.cmd --help`, run the command below on a clean primary display of at least 1152 × 700. Preview 442 includes the [earlier exercise](#practice-moving-and-switching). Close other Buddy controllers first.

```powershell
.\launch_little_buddy.cmd --track-lesson
```

Two local cards and a guided Live Ink strip open for up to 90 seconds. The strip starts its own timed layer. The person supplies every drag and focus change. Keep the cards visible. **Stop** or **Esc** in the strip exits early. Leave Skydive off.

1. Press **1 Drag to object** in the bottom strip, hold the left button, move onto the outlined white **Review** in A, then release. A click alone or a drop on the other card draws nothing. Wait for Cinder to finish the caption.
2. Click **Move A**. Watch the corners follow Review as both the card and the button inside it move.
3. Click **Switch to B**. The first guide should vanish. B's other Review must stay unmarked.
4. From **4 Drag to object**, hold and drag again, now onto **Preview** in B. Only Preview should have gold corners. Each guide lasts up to 24 seconds, with a warning in the last ten.
5. Click **Dismiss guide** in B. The drawing and explanation clear. Choose **Hide** in the strip to end tracking and remove Cinder, then **Stop** to finish.

The lesson alone sends preset frames after verification. Normal Live Ink keeps selection, draft and Send separate. A pass checks the Windows hit target beneath painted ink, rejects a stale tag, ignores retries and keeps all three decision IDs reserved through Hide. The report contains stages, counts and time. It cannot judge readability. There is no desktop capture, automated input, recorder or provider call.

[Lesson source](../../aurora_buddy_window_lesson.py) · [Offline cases](../../tests/test_buddy_live_ink_lesson.py)

## Practice moving and switching

Close any other Buddy controller and run `.\launch_little_buddy.cmd --track-object` on a clean Windows display at least 1152 × 700. This exercise uses two local cards and a bottom strip. No account, screen recording, capture, synthetic input or model call is needed.

1. In the strip click **Select A’s Review**, or hold **1 Drag from here** and release on the white **Review** button under **Drop here** on card A. Only this exercise offers the known-button shortcut. Wait for the corners.
2. Click **Move A**. Both the card and its button move. The frame should remain attached to the same button.
3. Click **Switch to B**. B has another Review button. The frame should disappear.
4. Click **Return to A**. Expect no guide. The exercise resends the original decision to verify duplicate suppression.

The exercise closes after 75 seconds at most, with up to 22 seconds left once the guide appears. **Stop** and **Esc** in the controller close early. A pass requires real foreground changes and an ignored retry. The JSON report contains stage names, timing and counts. It does not identify other windows or prove what a person saw.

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

The object reader uses Windows UI Automation in a temporary local process. It retains the selected element and checks its role, runtime identity, host, ancestry, bounds, clipping and hit tests. Parent and child positions are measured in physical pixels. Native motion can update the position between reads while the original 450 ms freshness limit still applies. The reader closes on release, loss, Clear, Hide or exit. [Microsoft documents that runtime IDs can be reused](https://learn.microsoft.com/en-us/dotnet/api/system.windows.automation.automationelement.getruntimeid). Treat the binding as a short continuous observation.

Support depends on the application's accessibility provider. Broad panes, password controls, inaccessible surfaces, separate-process subtrees and ambiguous ownership can be rejected. A custom canvas or a virtualized list that silently reuses one accessible item for new content may not expose the intended subject. Hit testing is sampled. Release before changing documents. This option does not connect to browser tabs, scan the entire accessibility tree or turn on visual tracking.

The tracker requests geometry and identity without reading target text, titles, images or keystrokes. It does not click, block input, scroll or invoke a component. Only local controls can start a pick. Live Ink stays click-through. A blank document can be a convenient visual background, but it can still receive clicks and edits. Use inert content and a clean display for demonstrations.

[Object tests](../../tests/test_buddy_live_ink_objects.py) · [Window tests](../../tests/test_buddy_live_ink_window.py) · [Runtime owners](../../aurora_reference_maps/runtime/workflow-map.md#window-tracking) · [Controller](../../aurora_reference_maps/ui/workflow-map.md#window-picker)
