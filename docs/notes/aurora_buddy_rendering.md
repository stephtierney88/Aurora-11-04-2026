# Cinder Live Ink on Windows · Rendering

[Live Ink](aurora_buddy_live_ink.md) · [Runtime ownership](../../aurora_reference_maps/runtime/workflow-map.md#live-ink-rendering) · [Bar](../../aurora_reference_maps/ui/workflow-map.md#frame-refresh) · 438 measurements (development reference omitted from this snapshot) · [Queue](aurora_runtime_roadmap.md#current-queue)

## Pick the right control

| Goal | Control | Effect on this session |
| --- | --- | --- |
| Keep the owl animated while reducing idle work | Leave **Guide → Reuse still frames** on | Windows keeps the last upload when the sampled picture is unchanged. Motion and clocks still advance. |
| Compare a suspected stale redraw | Turn **Reuse still frames** off | Every active tick repaints and uploads. This does not reissue any command. |
| Hold attention on a diagram | **Steady** | Reduces motion independently of redraw reuse. A held pose can stay visible without additional uploads. |
| Have 3D ready before the explanation | **Warm 3D** | Starts the local renderer while the layer is open. Wait for ready. Cold first use otherwise primes the requested scene when available. |
| Reduce the cost of a 4K overlay | Leave **Full pixels** off | An even primary display at least 3,200 pixels wide uses half the width and height and expands during upload. Full pixels restores native drawing resolution. Neither changes the 768 px live model sampling cap. |
| Release local 3D resources | **Hide** or exit | Hide closes the owned layer and worker. Clear and Off drop pending scene pixels while allowing the renderer to stay warm. Clear retains consumed IDs. |

Reuse defaults on for each new bar. Expand the bar to use **Guide**. There is
no new pipe command, saved preference or provider dependency. The headless
PNG path always produces an image. Live markup still sits on the primary
Windows display. External window tracking and Mac projection have separate
qualification.

## What may be reused

- The existing timer still handles the controller clock, Stop, lag and display
  ownership. Even a quiet frame expires marks, samples motion and tracking,
  updates the drawers and verifies that the click-through window is still ours.
  Moving the bar, changing the grid, losing a tracked point or editing a label
  changes the picture. Streaming speech and time-varying effects keep painting.
- A burst of accepted scene edits can share one request to draw the latest
  view. Each command still passes through `LiveInk.submit`. Retrying the same
  ID cannot replay a motion or extend a lease. A different payload under that
  ID is refused. Clear, Hide and Off cancel the pending callback.
- With reuse enabled, a local mark can bring the existing timer forward once.
  While a new warm view is pending, the controller can check again after 7 ms
  for up to 96 ms. The usual active target is 24 ms. These local shortcuts
  do not accelerate attached input or change the worker's 33 ms frame budget.
- The 3D worker holds one pending request and one result. It drops obsolete
  work on a scene change, mode change, viewport change, Clear or Off.
  Scaling uses the same bilinear filter and premultiplied color. An active
  zoom uses the current viewport. A prepared tile is limited to 24 MiB.
  The owl cache holds at most 24 poses and 1,048,576 pixels per painter.
- Projection uses the original model viewport, including transparent margins.
  A slow composition gets a final freshness check. If the model sample is
  stale, its labels and gaze lose that projection. Stop and expiry still take
  precedence over upload. Do not resend a cue just because the model is warming.

## Linked rotors

Local, moving [linked parts](aurora_buddy_property_links.md) with a ready worker and **Reuse still frames** can check for a new frame every 16 ms. This leaves two chances per 33 ms worker interval. Heavy draws, Steady, paused or idle models and attached input keep their existing timing. Results depend on the machine.

A speed change can arrive before its new WebGL frame. During that gap the painter can keep just the last visible color tile for at most 160 ms from its sample. The previous and new models must match that exact rate change in the same session. This also covers starting a linked flight and landing normally. No old projection can place a label, trail, pointer or gaze. All other ink is recomputed. A camera edit, replacement, Clear, Hide, cancellation or lost display invalidates the handoff. Turn off frame reuse to compare without it. A cold renderer may take time to deliver the first frame.

## Repeat the offline comparison

Run in the Aurora Python environment from the project root. The first command
compares unconditional and adaptive composition in memory. The second adds the
bundled Clockwork and turbine examples in an isolated offline Chrome context
with Playwright and WebGL2. No existing browser profile or desktop pixels
are used. Choose `1280`, `1920` or `3840` for the canvas width.

```powershell
python tests/offline_live_ink_performance.py
python tests/offline_live_ink_performance.py --models --width 1920
```

The [probe](../../tests/offline_live_ink_performance.py) checks identical RGBA
output at 26 simulated times per case, including two warm-up paints. It reports
24 timed compositions and counts reused frames. Model generation and preparation
are timed separately. The comparison is within the installed version. It excludes
operator input, scheduling, native upload and monitor delay. See the
Windows review (development reference omitted from this snapshot) for the separate
before and after trials and the distinction between first use and warmed work.
The ownership review (development reference omitted from this snapshot)
separates Aurora issues from Windows Portal and App Game Builder observations.

### Reading the function skeleton

The generator infers side effects from words and partial words. In the 438
symbol page, `scale_model` has `model_api` and `gameplay_input` hints. The first
matches its name. The second matches the letters `gb` in the argument of
`image.convert("RGBa").resize`. Check the [actual helper](../../aurora_buddy_water.py)
and [rendering owner](../../aurora_reference_maps/runtime/workflow-map.md#live-ink-rendering).
It only touches images in memory. A future inference review should compare
both false matches and missed real calls before changing the shared rules.
