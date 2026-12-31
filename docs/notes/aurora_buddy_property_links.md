# Connect motors and flight signals in Little Buddy

Windows Preview 450 · [Setup](../../README_LITTLE_BUDDY.md) · [Part controls](aurora_buddy_part_motion.md) · [Motion](aurora_buddy_motion.md) · [Two gears](aurora_buddy_gears.md) · [Scenes](aurora_buddy_reusable_scenes.md)

## Watch the rotors

![Two linked rotors with signed rate bars. The gold rotor drives the mint rotor at minus seven thirds of its rate.](../../assets/little_buddy/links-demo.gif)

The bars in this preview show the readback from a rendered example. In the desktop controller the numbers appear in **Parts → Links…**. Use [the still image](../../assets/little_buddy/links-demo.png) for a stationary view.

1. Install the [optional 3D renderer](../../README_LITTLE_BUDDY.md) and open **Cinder**. In a fresh session choose **Scenes → Examples → Rotor links**. Selecting the example is only a review.
2. Choose **Show**, then **Play** at the bottom. Give the renderer a moment to start. The gold rotor spins about Z. The mint rotor turns about X. Each has its own center. Keep the controls below the rotors. When the link takes over, +90°/s drives −210°/s. When gold reverses to −60°/s, mint turns at +140°/s.
3. Watch the pink dot. The reversal lasts from 7.5 to 16.5 seconds. When the 20-second scene ends, choose **Links** beside **Compact**. You can also open **Parts** between Marks and Scenes, then **Links…**. The current link shows its actual ID, source, destination, signed values, axis and previous speed.
4. Choose **Draft restore** on the right, then **Send** by the command field. Mint resumes +18°/s from its current pose. **Draft unlink → Send** would hold it still instead. **Hide** clears the overlay. **Exit** or **Esc** in the controller ends the session.

On a new, blank display try **Scenes → Examples → Flight instruments**. The blue wheel reads flight speed. The needle leans one way while Cinder accelerates, then crosses zero and leans the other way during braking. The links release at landing. [Rotor sheet](../../assets/little_buddy/rotor-links.jsonl) · [Flight sheet](../../assets/little_buddy/flight-links.jsonl)

## Make your own connection

With a sketch, turbine or installed mesh visible, open **Parts → Links…**. Pick the source first. Changing it loads appropriate starting values and the compatible destination type. A motor needs a second part. An upcoming flight can drive just one.

**Gain** scales the input. Use `-7/3` to reverse it and multiply by seven thirds. **Bias** adds a constant in the destination unit. **Low** and **High** limit the result. The clamp applies before the next link in a chain. Set **Axis** and **Space** on the follower, or keep its current settings. A fresh joint defaults to Z in local space. The picker shows a live result for a current rate and a labeled example for a future route. Only **Draft link → Send** applies the decision.

A motor link transfers a rate. A [parent](aurora_buddy_part_motion.md) carries a child's position and orientation. Use both only when you want both effects. The rates here describe the joint's own motion. A parent, the common model spin and an animated camera can all change the apparent speed onscreen.

## First commands

Paste one numbered line at a time into the shown bar. These lines work in a fresh session. Use the references from your own **Parts** list in an existing model. Wait for 3D to load.

```text
base sketch 55 40 65
A block main 0 0 0 55 4 4 @gold
B block tail 45 20 0 3 15 2 @mint
m motor A.main y 90
n motor B.tail z 18
pair link A.main.speed B.tail.speed gain=-7/3 axis=x
```

Try `rev motor A.main y -60`. Inspect either `motion3d.parts` or `property_links`. Repeating the original `pair` ID and command is safe. To release the link use **one** of these.

- `end unlink pair` parks the target. `unlink pair hold` has the same meaning.
- `end unlink pair restore` restores the previous motor, axis and space while keeping the current pose, pivot and parent. It leaves the link disconnected.

For an intentional reconnection use a fresh ID. The new link captures the target's settings at that moment.

## Flight inputs

Set up the links **before** sending a route. From the short example above, release `pair` first. Wait for the model to load, turn off **Steady** and ensure model playback is running.

```text
roll link next.speed A.main.speed gain=1/2 via=roll clamp=0,360 axis=y
lean link next.accel B.tail.lean gain=-1/5 via=tilt clamp=-32,32 axis=z
trip route 40 24 80 45 timing=24,0,72,100 ms=6000
```

| Source | Unit and range | Destination | Required mapping |
| --- | --- | --- | --- |
| `creator.part.speed` | Signed degrees per second, ±720 | `.speed` | Direct. Omit via |
| `next.speed` | Nonnegative screen pixels per second | `.speed` | `via=roll` |
| `next.accel` | Signed screen pixels per second squared | `.lean` | `via=tilt` |
| `next.offset_x` or `next.offset_y` | Signed reference pixels, ±64 | `.lean` | `via=deflect` |

Speed and acceleration follow the centerline. The same trip on a larger display can yield higher rates. Adjust gain and limits for the intended viewport. Offsets measure the final displacement after the [signal and spring mix](aurora_buddy_motion.md), in the 1280 × 720 reference scale. A plain route has no offset. For example, `flex link next.offset_y B.tail.lean via=deflect gain=-1/2` tilts the part by half a degree for each reference pixel of upward movement.

A flight link waits quietly and parks its receiver. The next accepted `route` consumes it. An invalid route, a duplicate, a preview or a normal `fly` cannot start it. A running link releases on arrival, Stop, takeover, model pause, display loss or a switch to Steady. Use `stop_motion` to clear waiting inputs. An existing static connection between two motors can continue to follow the now-held joint. The same route ID cannot be reused to start another flight.

Cinder samples the actual route clock at 120 Hz. Rotation integrates the bounded rate through each sample. Lean is a relative angle about the chosen pivot. It eases in and returns to the starting orientation at the endpoints. An early unlink or a mid-flight interruption holds the pose at that instant. The source clock keeps the result independent of refresh rate.

## Limits and recovery

- Use 1–22 letters, digits, underscores or hyphens for a command ID. Keep the ID on retries. Equivalent ratios, reordered options and explicit default limits share a signature. The same ID with a different command conflicts. An invalid proposal leaves the current graph and the ID ledger intact.
- A scene accepts up to 12 connections. Each receiver has one writer. A source may drive more than one receiver. Chains use the previous link's limited result. A loop, a stale handle or an incompatible unit is refused. Use a real model joint such as `runner`. Water and the projected blade marker are visual references.
- Gain defaults to 1 and accepts ±1000. Bias defaults to 0. Bias and limits stay inside ±720°/s or ±60°. Use a decimal with up to four fractional places or a signed ratio with a positive denominator. Both ends of `clamp=LOW,HIGH` use destination units and low must be strictly less than high. A zero gain is valid.

- Set the **driver** with `motor` or `omega`. A manual rate or absolute orientation on the **receiver** requires unlinking first. **Hold** or `motor B.tail stop` releases that incoming link. A linked child retains its pivot, parent and current pose. Unrig, dropping a part or hiding a part retires its connections. Showing or recreating it does not reconnect them. **Clear**, **Hide** and a display change retire all links.
- A static source can change while paused. The new speed applies on Play. Steady holds the geometry. The status reports configured values separately from pause and Steady. When a route source is waiting, the candidate field shows a labeled example.
- A saved model selection keeps the static graph, the current joint frames and the earlier motor settings. A recording or sheet can include the full route and its one-shot links. Replay remaps only IDs, preserving captions. Stopping a scene releases the links it owns. A completed scene cannot leave its unused `next` input waiting for a later manual flight.

## Run without a desktop overlay

Run these lines from the folder containing `launch_little_buddy.cmd` in Windows Command Prompt. Both print JSON. Without a frame request these checks need no 3D renderer.

```bat
launch_little_buddy.cmd --live-ink --headless < assets\little_buddy\rotor-links.jsonl
launch_little_buddy.cmd --live-ink --headless < assets\little_buddy\flight-links.jsonl
```

The first accepts 32 instructions and leaves one direct link at −210°/s. The second accepts 26 and ends with the wheel held and the needle centered. Use `--ink-guide` with Live Ink to check `entry.property_links` or inspect the same fields in an attached session. The attached pipe and cue sheets require explicit IDs. The local picker only drafts commands. No link reads desktop pixels, clicks another window, runs supplied code or calls a model.
