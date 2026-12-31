# Flight dynamics in Little Buddy

Windows Live Ink · Introduced in 449. Check the installed `entry.motion` guide. Use [flight instruments](aurora_buddy_property_links.md#flight-inputs) to drive a wheel and needle from the next launch.

[Setup](../../README_LITTLE_BUDDY.md) · [Waypoints](aurora_buddy_routes.md) · [Flow](aurora_buddy_flow.md) · [Gaze](aurora_buddy_attachments.md#watch-a-set) · [Sample](../../assets/little_buddy/motion-lab.jsonl)

## Take a first flight

1. Open [Cinder](../../launch_cinder.cmd) and choose **Route → Motion**. You can leave the desktop layer off.
2. Choose **Gravel** and press **Play** beside **Path**. Drag the slider below the owl to inspect a moment. The left graph controls timing. The small owl on the right shows the resulting flight.
3. Drag the gold **A** or blue **B** on the left. Press A or B while the graph has focus, then use the arrow keys to adjust by one percentage point. Hold Shift for tenths. The four numeric boxes give time and distance percentages for A and B.
4. Switch **Path** to **Offset Y** to see small vibrations. Compare **Spring → Off** with **Bands**, then change damping. **Speed** and **Accel** show the underlying travel rate along the centerline. The offset plots show the final horizontal and vertical displacement in reference pixels. Positive Y points down.
5. **Back to path** restores waypoint editing. **Reset motion** preserves the waypoints, bend handles and travel time. Undo and Redo act on the open editor. They do not submit a cue. The geometry history and motion history are separate.
6. **Draft line** prepares a command if the entry is free. For an actual flight, select **Show → Fly once** or send a reviewed line. **Stop flight** is also available in Compact. **Hide** clears projection. **Esc** in the controller exits.

The desktop stays click-through by default. Opening Motion disarms temporary [grips](aurora_buddy_routes.md) and invalidates the virtual cursor ticket. Select them again on the waypoint map if wanted. The slider and graph are local controls. **Show path** can project a static guide while Show is active. **Steady** disables automatic preview playback and holds the owl at its operator position. Scrubbing remains available.

## Build a wobble one row at a time

Start with **Float → See layers**. Leave **Show** off while you experiment.

1. Untick **2** under **Use**, then press **Play**. Row 1 moves 15 reference pixels up and down at 1.2 cycles per second. Set its Rate to `0.6` for a slower sway. Set its ± px to `8` for a gentler one.
2. Tick **2** again. Row 2 adds 4 pixels across the path at 3 cycles per second. Try `5` for a quicker shiver. Set both axes to `y` to see them add along the same direction. **Offset Y** shows the result. **Path** shows Cinder.
3. For a cancellation experiment, use `y`, `10` px and `2` Hz on both Wave rows. Set the last fields to `0` and `180`. Two active rows now cancel. Set the second phase to `0` to make the waves reinforce each other.
4. Try **Gravel**. Row 1 rolls over long ripples, row 2 rattles over rough patches and row 3 jumps at 58% of the path. In **Layers**, tick **By distance** and drag A. The jump stays in place along the road. Untick **By distance** to see when the same jump happens. Steeper timing means Cinder crosses more ground per second.

**Layers** shows inputs on a shared scale before direction, spring, boundary limits and taper. The readouts use signed reference pixels. A very short wavelength may fade at high speed. Switching the graph or its horizontal axis changes only the view. Unticking a row removes it from **Fly once** and **Draft line** and keeps its numbers locally while editing. Picking a different type gives that row fresh defaults. Turn off a **Bands** spring before muting its last input.

## Three useful mixes

Send one line at a time. With Auto ID, omit the first word of each example. Keep the original ID on an uncertain retry.

```text
float route 34 28 61 37 82 29 ms=5000 timing=28,0,69,100 band1=wave,y,15,1.2 band2=wave,normal,4,3,45
gravel route 30 58 51 47 85 60 ms=6200 timing=25,0,72,100 band1=ripple,y,12,228 band2=grain,y,9,33 band3=bump,y,-42,58,6 seed=37 spring=3.1,0.38,bands
spring route 31 29 66 42 82 35 timing=17,0,63,100 band1=bump,normal,-35,63,4 spring=2.1,0.28,body ms=5900
```

**Float** combines two time-based sine waves. **Gravel** puts a long ripple, a rough surface and a particular bump on the road. **Spring** reacts to the underlying acceleration as well. The preset buttons change the motion settings only. The examples above also supply paths and durations.

## Timing and derivatives

The ordinary `route` uses even travel. `pace=ease` accelerates once and slows once. Use `timing=25,0,70,100` to replace pace with a cubic graph from (0%, 0%) to (100%, 100%). The time handles range from 5 to 95, at least five apart. The distance handles range from 0 to 100 and must be nondecreasing. `pace=bezier` is optional with this graph. Combining a custom graph with even or ease is refused.

The player solves the horizontal coordinate for elapsed time before reading the vertical coordinate. With path length L and duration T, the normalized graph slope is multiplied by L/T for speed. Its second derivative is multiplied by L/T² for signed acceleration. These values describe distance along the physical centerline in screen pixels, excluding lateral oscillation, turn acceleration and the post-flight return. Use the separate spatial `curve=bezier a2=40,25 b2=68,60` controls to bend leg 2. Both types of Bézier can be used together.

## Up to four independent layers

Use `band1` through `band4` once each. The general format is `band1=type,axis,amount,rate,phase`. Use up to two decimal places for the numeric motion fields. The original position grammar stays at one decimal. Each signed amount is up to 48 reference pixels in magnitude. Choose Off or omit the field to remove a band. X and Y follow the display. Along follows the path tangent. Normal points across it, down for a rightward horizontal trip.

| Type | Fourth field | Last field | Example |
| --- | --- | --- | --- |
| `wave` | 0.1–10 Hz | Phase in degrees | `band1=wave,y,6,1.5,90` |
| `noise` | 0.1–10 changes/s | Phase in degrees | `band2=noise,x,3,4` |
| `ripple` | 8–2200 px wavelength | Phase in degrees | `band3=ripple,normal,12,180` |
| `grain` | 8–2200 px spacing | Phase in degrees | `band4=grain,y,5,40` |
| `bump` | Center at 1–99% of the path | Half-width 0.5–40%, default 6 | `band2=bump,y,-35,60,7` |

Phase defaults to zero and accepts −360 to 360 degrees. Noise and grain interpolate seeded values. `seed=37` is the default. Use 0–9999 with one of those two types. Each numbered slot has a distinct sequence. Spatial bands use distance traveled on a 1280 × 720 reference canvas. Increasing speed changes how often the owl crosses each ripple. Waves and noise use elapsed seconds. The same route at half speed still meets the same bump at the same location.

## Spring response

`spring=3,0.45,body` sets natural frequency in Hz (0.5–8), damping ratio (0.1–2) and scope. Omitting the last field selects Body. Omitting spring entirely keeps direct motion.

- **Bands** filters only the combined displacement. It requires at least one band.
- **Body** also accounts for velocity changes as the underlying path accelerates, turns and brakes. With no bands the spring can still respond to a corner.
- Damping below one permits overshoot. At one the ideal step response is critically damped. Larger ratios return more slowly without oscillating. A softer spring has a lower frequency.

Motion is illustrative. The player uses a bounded 120 Hz response table with an exact damped transition for each held input step. Replaying the same command on the same geometry and starting pose does not depend on the frame schedule. Spatial frequencies beyond the sampler's range are attenuated. Fine vibration may still be hard to see at slow display refresh rates. Combined displacement is limited to 64 reference pixels, tapered at **every** destination and kept within the available display and region margins. A flight starting outside a region joins it along the base geometry. The duration stays within the original 500–9000 ms limit. No extra oscillation continues past the landing.

## Receipts and interruption

An attached operator uses the same line in the `line` field. Read `route.motion` for the normalized settings, progress, speed and acceleration. A plain old route has the same command signature and status shape as before. Preview, scrubbing and reset spend no IDs. A changed command needs a fresh ID. A second delivery of the same command cannot reset time or revive a stopped flight.

Record an accepted route with [Scenes](aurora_buddy_reusable_scenes.md). A new motion can supersede it. A redirect samples the prior track at the changeover instant in the current viewport. This preserves position. A new timing curve can still change speed immediately. Hide, display loss, region replacement and Stop retire it. A named gaze lock can remain active through a flight. The **Flow** editor uses its own speed and lifetime. Its streams, particles and waves do not inherit the flight settings.

For a local check in Windows Command Prompt beside the launcher, choose a new PNG path.

```bat
launch_little_buddy.cmd --live-ink --headless --frame NEW.png < assets\little_buddy\motion-lab.jsonl
```

Expect three accepted commands, one duplicate and the Gravel route on the last frame. The image is a transparent still with no desktop pixels or audio.
