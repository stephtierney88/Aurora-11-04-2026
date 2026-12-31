# Two gears with Cinder

[Launch Cinder](../../launch_cinder.cmd) · [Windows setup](../../README_LITTLE_BUDDY.md) · [Speed dial](aurora_buddy_speed_dial.md) · [Assistant guide](../../for_skydiver.md#two-gears)

For independent 3D joints and one-flight signals, use [Typed links](aurora_buddy_property_links.md). The 2D gear dial keeps its RPM commands, exact tooth ratios and ordinary Stop controls.

## Try it by hand

Choose **Show → Gears** in the Windows Live Ink bar. Look for **Gears** or `entry.gears` in the installed command guide first. Preview 442 predates this experiment. The standard 2D setup works offline. The projected gears are click-through. Use the bar for all adjustments, including in Compact.

1. Follow the white dots. The teal gear A has 20 teeth and turns at +24 RPM. Gold B has 40 teeth and turns at −12 RPM. A makes two turns for each turn of B.
2. Drag across zero. The numbers preview both speeds while the gears keep moving at the committed rates. Release on the rail to apply once. Move above the rail and release to cancel. You can also tab to the slider and use Left or Right for 1 RPM, Shift for 10, or 0 to stop the driver.
3. Choose **Swap teeth**. With A still at 24 RPM in either direction, B now turns at 48 RPM in the opposite direction. Use **−** or **+** beside either count to try different ratios.
4. Choose **Unlink**. B holds its angle and A keeps its speed. Choose **Control B**, set a speed, then choose **Link B → A**. The slider now controls B and the equation shows how fast A turns.
5. **Pause** freezes both poses. Adjustments change the settings for **Play**. **Reset** restores the original tooth counts and puts the opening speed on the currently selected gear. It restarts the motion, keeps any current link direction and leaves missing or disconnected gears that way. **Dismiss** removes just this dial. **Hide** closes the projection. **Exit** ends the local session.

Positive RPM means counterclockwise. Negative means clockwise. The driver takes whole speeds from −120 to +120. Each gear takes 18–48 teeth. A connected output may be fractional or exceed the slider range, up to 320 RPM in magnitude. Steady mode holds the poses while showing the settings.

## Send commands

Start in Screen mode without a pick, another dial, a 3D model or a scene in progress. Each line starts with a fresh command ID. Run these lines in order in a new session with no intervening edits.

```text
g dial gears 20 40 24
r dial g@1 rate -24
s dial g@2 teeth 40 20
u dial g@3 unlink
c dial g@4 select b
b dial g@5 rate 36
l dial g@6 link b.rpm a.rpm
p dial g@7 pause
j dial g@8 play
```

The last setting drives 20-tooth B at +36 RPM and 40-tooth A at −18 RPM. Use `d dial g@9 dismiss` to close it. Short form `g dial gears` uses 20, 40 and 24. You can also supply just the two tooth counts.

Read the current reference in the strip or `dial.ref` after each manual change. An accepted edit increases the revision. A matching retry keeps its original ID and does nothing, even after dismissal. Changed content under a spent ID fails. A fresh ID with an old revision fails without spending that ID. A press that outlives its revision cannot apply the replacement button action. A released drag after focus loss, Hide or a display change cannot resume on a new owner.

## What the link means

For two external gears the output speed is **−driver RPM × driver teeth ÷ output teeth**. They pass the same number of teeth per minute. Reversing which gear drives the other reverses the ratio. The display rounds to two decimal places where needed. Status gives the exact multiplier in `dial.link.numerator` and `dial.link.denominator`, the direction in `source` and `target`, and each gear's instance, tooth count, signed RPM and angle under `dial.gears`.

The two RPM properties share a simulation clock. Reconnecting or resizing keeps the driver angle and shifts the output by at most half a tooth to meet the nearest gap. Independent gears separate on screen. This teaching model illustrates angular speed. It does not simulate torque, inertia or load.

Only `a.rpm` and `b.rpm` can be connected here. Tooth counts and angles are separate from the RPM link. Unlink before changing driver. A second writer, incompatible units or a cycle is refused. No formula, executable callback, external window property or saved scene is accepted as a source.

To check loss after the example above, send `x dial g@9 drop b`. A stops, the link is gone and `dial.link` is null. `y dial g@10 restore b` gives B a fresh identity at rest. Reconnect explicitly with `z dial g@11 link b.rpm a.rpm`, then choose a new speed. A restored part never inherits the old link. One gear must remain while the dial is open.

## Check a frame offline

In PowerShell at the checkout root, choose a new output name if needed. This runs the local renderer and prints a summary. Expect two accepted commands, one duplicate, reference `g@2` and B at −48 RPM.

```powershell
@'
{"at":0,"line":"g dial gears"}
{"at":0.5,"line":"s dial g@1 teeth 40 20"}
{"at":0.6,"line":"s dial g@1 teeth 40 20"}
{"at":1.5}
'@ | .\launch_little_buddy.cmd --live-ink --headless --frame gears.png
```
