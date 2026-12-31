# Cinder speed dial

[Live Ink](aurora_buddy_live_ink.md) · [3D parts](aurora_buddy_part_motion.md) · [Commands for an assistant](../../for_skydiver.md#temporary-speed-dial) · [Tests](../../tests/test_buddy_live_ink_dial.py)

For two connected speeds, see [Gears](aurora_buddy_gears.md). All three dials share the same slider, command IDs and release checks. A held button cannot apply an action from a newer revision.

## Try it on Windows

Open [Cinder](../../launch_cinder.cmd). Choose **Show → Orbit dial**. The ordinary 2D setup is enough. No account, browser, model provider or recording is needed. The dial lives only in this session. If the button is missing, check that your checkout lists `dial` in `.\launch_little_buddy.cmd --live-ink --ink-guide`. The published Preview 442 predates this tool.

1. Drag the speed slider in the bar. The filled dot keeps the committed rate. The dotted arc and hollow gold marker preview the next quarter-second at the proposed rate. Release on the rail to commit once. Move above it and release to cancel.
2. Drag across zero. Positive values turn counterclockwise, negative values turn clockwise. The radius stays fixed. The teal trail shows up to the last half-second of simulated motion. The inner gold track separates predicted positions from the bead's path.
3. Click **Pause** to hold the pose. Change the rate while paused, then **Play**. **Reset** returns to the original angle and rate, clears the trace and resumes. **Dismiss** closes the dial and its own model. Other independent drawings stay in place.
4. **Hide** disarms the projection. **Exit** or **Esc** in the bar ends the local session. The existing countdown, Stop, Clear and display-loss rules still apply. No separate observation service runs.

The slider accepts whole revolutions per minute from −120 through 120. Tab to the rail. Left or Right changes one RPM, Shift adds steps of ten, 0 sets zero, Home and End set the limits, and Space toggles playback. A right-click on the rail or loss of focus cancels a pending drag. The dial panel stays accessible in Compact. Only the bar takes input. The projected dial and model remain click-through.

## Give Cinder a dial

Use Screen coordinates without an active window pick, another dial, a 3D model, recording or scene playback. Check the target on the strip before each change. One example with explicit command IDs follows.

```text
a dial orbit 24
b dial a@1 rate -12
c dial a@2 pause
d dial a@3 rate 30
e dial a@4 play
f dial a@5 reset
g dial a@6 dismiss
```

An orbit starts at 12 RPM unless a rate is supplied. The opening ID and current revision form the reference. Each accepted adjustment creates a new revision. The local slider follows the same rule. Check `dial.ref` in status after any manual action. A matching retry with the original ID does nothing, even after dismissal or Hide. Reusing it for a different payload fails. A fresh command pointing to an old revision is refused without using the new ID. To intentionally reopen, choose the dial button or supply a fresh opening ID.

This session-local control is excluded from reusable scenes. Ordinary 3D commands can take over the resulting model. That ends the dial and prevents a delayed release from changing the replacement. Use **Clear** for the whole bar or `off` for an ordinary model. A new display generation invalidates outstanding gestures. The operator can dismiss a dial even when all 320 command slots are spent.

## Try a rotor

A single-layer [Blender mesh](aurora_buddy_live_ink.md) with the shaft along the exported Z axis can use **Rotor dial**. Launch with `--live-ink --ink-mesh YOUR-MESH.json`. This path needs the [local WebGL renderer](../../README_LITTLE_BUDDY.md#add-3d-to-the-desktop). Click **Show → Rotor dial** or send `r dial rotor -72`. Use `dial orbit` for the 2D version even when a mesh is loaded.

The original coordinate origin becomes the pivot after centering and scaling. Keep it inside the supported ±100-unit range. The dial applies a constant signed speed, default −72 RPM, using the same rig as the Parts drawer. It does not import a Blender timeline. For more layers, another shaft axis or a different pivot, use **Parts** and the existing `pivot`, `motor` and `omega` commands.

## Reading the numbers

Angular speed is six times RPM in degrees per second. A rate of −72 RPM turns 108° clockwise in 0.25 seconds. The prediction assumes the displayed rate stays constant. Paused and Steady previews describe motion if played. Nothing about an external device is measured.

The local timeline keeps up to 64 recent speed segments. A dense burst can shorten the visible past. No screen history, pointer path or handles enter the trace. The rotor diagram uses the rendered model sample when available. A delayed or replaced frame cannot establish a new binding.
