# Stream, particles and traveling wave

[Windows setup](../../README_LITTLE_BUDDY.md) · [Route and Bézier controls](aurora_buddy_routes.md) · [Live Ink](aurora_buddy_live_ink.md) · [Three paths](../../assets/little_buddy/flow-lab.jsonl)

![Cinder demonstrates a stream, moving particles and a wave](../../assets/little_buddy/flow-demo.gif)

## Try it with the mouse

1. Open [Cinder](../../launch_cinder.cmd). Choose **Show → Route**. The bar starts in **Flight**. Choose **Stream**, **Particles** or **Wave** to preview an effect. You can set up the draft before Show too.
2. Set **Start X %** and **Y %** for the source. Drag a numbered destination on the small map. Use **Bézier** and drag A or B for finer control. **Show path** switches the provisional projection off without discarding the draft.
3. Choose a color, signed speed and effect settings. **Time ms** is the total lifetime of the effect. **Draft line** prepares an editable instruction. **Start flow** applies it once. Neither adjusting the preview nor switching styles sends a command.
4. The strip shows the flow ID and revision, speed and remaining time. **Pause** freezes the effect. The lifetime still runs. **Reverse** changes the direction of travel. **Edit** brings the shape back to the map. **Update flow** keeps the original deadline. **Stop flow** removes just that path. In Compact, the pause, direction and stop controls remain available.
5. Up to three effects can run together. To add another, choose **Route** again. Use **Next** in the strip to select a different active effect. Cinder can fly, look and explain independently.

By default only the bar is interactive. **Grab on screen** temporarily enables solid handles. **Virtual cursor** keeps ordinary desktop clicks passing through, with separate [revision-checked edits](aurora_buddy_routes.md#attached-virtual-cursor). No gesture or effect turns these modes on automatically.

## Choose what moves

| Style | What the viewer sees | Options and defaults |
| --- | --- | --- |
| `stream` | Arrows follow the tangent. Useful for direction, air or a sequence of operations. | `spacing=52` (18–240), `width=4` (1–12) |
| `particles` | Colored points travel along a band. Short tails show direction. Try tracing parcels through a pipe. | `density=32` (4–80), `spread=12` (0–64), `trail=16` (0–60), `seed=37` (0–9999) |
| `wave` | A crest travels along the line. White markers stay at fixed distances along the path and move across it. Both ends taper to the path. | `amp=15` (1–80), `wavelength=105` (24–520), `width=4` (1–12) |

Distances and speeds use a 1280 × 720 reference canvas, scaled uniformly to fit. X and Y are percentages of the current screen or region. A positive speed travels toward the last point. Use a negative speed to reverse. Speed defaults to 110, with whole values from −600 to 600 except zero. Use Pause to freeze. A new effect uses 24,000 ms by default, from 1,000 to 60,000 ms. The session can end sooner. These are visual explanations, with no underlying fluid solver or screen sampling.

## Use the command bar or a harness

Send one numbered line at a time while the layer is shown. For the attached pipe, put each complete line in a `line` JSON field. Read the reply before sending the next one.

```text
river flow stream 14 55 46 32 82 55 curve=smooth speed=120 @mint
dust flow particles 14 72 49 52 82 72 density=56 spread=15 trail=25 @gold
wire flow wave 14 22 82 22 amp=20 wavelength=130 speed=-90 @sky
```

Give one explicit starting pair, followed by one to eight destinations. Coordinates accept one decimal place. Adjacent points must stay distinct in the current region. Curves are `smooth`, `straight` or `bezier`. Manual handles such as `a2=42,24 b2=75,70` belong to the leg that ends at point 2. Optional text after a vertical bar uses the ordinary caption channel.

Use the latest `ref` under `flows` in status. This example assumes the three preceding commands are still active.

```text
a flow reverse river@1
b flow pause dust@1
c flow speed wire@1 165
d flow edit river@2 stream 14 55 46 32 82 55 curve=bezier a2=51,72 b2=68,28 speed=-120 @mint
e flow resume dust@2
f flow stop wire@2
```

Each accepted control has its own command ID. The original flow ID stays stable and each change advances its revision. Edits replace the full shape and style, without an `ms` argument. The clock preserves distance across changes, with no reset on pause or reversal. A changed shape or wavelength can shift where a crest appears. An uncertain retry must keep its original line and ID. An intentional repeat needs a fresh decision. A spent ID cannot bring back a stopped path, even after Hide and Show.

**Existing meanings remain available.** `flow 60` sets the water flow of an existing turbine. `path` draws ink. `route` moves the owl. `flow wave` and the other named styles leave the owl where it is. Use **Stop flow** for path effects and **Stop flight** for the owl.

## Scope, replay and cleanup

- Effects sit above a model and below foreground marks. Their own order follows the drawing layers. A hidden layer hides its effects while their timers continue. Unlock and show the layer before editing. **Stop flow** remains available even on hidden or locked layers.
- Each effect is clipped to the chosen region. A screen or region change, accepted clear, Hide or display loss retires the effect. **Steady** shows a stationary directional sample. Dots share the existing particle budget with older marks.
- A path effect uses a temporary track separate from the eight ordinary marks. Use **Scenes → Record cues** for a timed sequence. The scene rewrites only references to earlier steps. The recording excludes previews and duplicate retries. Stopping playback drops its owned effects. Use **Teach** for relocatable gestures.
- **Esc** in the controller or **Exit** ends the local session. External AI controls and recorders have their own Stop buttons.

## Local check

In Windows Command Prompt beside `launch_little_buddy.cmd`, choose a new PNG filename.

```bat
launch_little_buddy.cmd --live-ink --headless --frame NEW.png < assets\little_buddy\flow-lab.jsonl
```

Expect three accepted effects, one duplicate, an empty mark list and three flow records. This is a transparent still with no desktop capture. The illustrated example above uses a synthetic background and labels.
