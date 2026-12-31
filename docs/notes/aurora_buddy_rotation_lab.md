# Orbit Lab · one moving point, three views

Windows Preview 441 · [Live Ink](aurora_buddy_live_ink.md) · [Rig basics](aurora_buddy_part_motion.md) · [Saved scenes](aurora_buddy_reusable_scenes.md) · [Temporary speed controls](aurora_buddy_speed_dial.md)

## Try the station

Open [Cinder](../../launch_cinder.cmd) and use **Scenes** to open [Orbit Lab](../../assets/little_buddy/orbit-lab.scene.json). Review the cue list, choose **Show** on a blank layer, then **Play**. The 20-second lesson uses the local 3D renderer. It needs the Python Playwright package, installed Chrome and WebGL2. No provider, live web page, camera or microphone is needed. A [numbered command sheet](../../assets/little_buddy/orbit-lab.jsonl) is included too. Use **Guide → Spin** to build a smaller version one command at a time.

The pink light sits on the first panel. Its supporting spar turns about local Z at 36 degrees per second. The whole model turns about Y at the same rate. Relative to the original unit radius, its world position is

`(x, y, z) = (cos² t, sin t, −sin t cos t)`

where `t` is the angle of either motor. The same point draws three different paths.

| Plane | Relation | What to look for |
| --- | --- | --- |
| XY | x = 1 − y² | A parabolic arc traversed in both directions. |
| XZ | (x − ½)² + z² = ¼ | A circle traced twice per turn. |
| YZ | z² = y² (1 − y²) | A figure eight crossing through the origin. |

Try `omega all 0 60 0` while the spar still runs at 36. That gives a 3 to 5 ratio and a 30-second common period. The rolling display keeps at most 20 seconds, so inspect a section at a time. A tilted spin such as `omega all 0 15 30` is a different experiment. Turn the spar motor off with `motor spar stop` to isolate it. With a single constant vector, a point follows a circle around one axis, or stays still if it lies on that axis.

## Choose the right motion

Replace PART with a current part name, its creation reference such as `s4.spar`, or `all` for the outer assembly. Use explicit IDs in files and pipes. The Windows entry can supply an ID if Auto ID is checked.

| Command body | Meaning |
| --- | --- |
| `rotate all z 45` then `rotate all y 30` | Accumulate two relative steps about parent axes. Reversing them generally gives a different answer. |
| `rotate all axis 0 1 1 45 local` | Rotate 45° around a tilted axis expressed in the current local frame. Its nonzero direction is normalized. |
| `orient all 30 45 90` | Set the absolute joint orientation. Apply X, then Y, then Z about fixed parent axes, equivalent to Rz Ry Rx for column vectors. Hold that joint and preserve the location of its pivot. |
| `omega all 0 15 30` | Use one signed angular velocity vector in degrees per second. Its magnitude is about 33.54°/s. The existing pose is sampled before changing rate. |
| `pivot spar origin`, `motor spar z 36`, `parent tip spar` | Rotate the spar around the model origin. Its child inherits that motion. Attach before starting the motors to begin in the authored pose. |
| `omega all 0 0 0` or `motor all stop` | Hold the outer joint. Child motors and original drives can continue. |
| `trace tip 10` | Start a fresh ten-second rolling trace on the current part. Show all three projections. |
| `project tip yz` or `project tip all` | Change the displayed planes while retaining this trace. On a new visible part this starts a ten-second trace. |
| `trace tip off` or `project tip off` | Clear that trace. Hiding or dropping the named part also clears it. |

`rotate` and `omega` default to parent space. Append `local` to turn about the joint's own axes. The outer assembly's parent is the world frame. Original `motor` and `turn` still default to local. Values accept one decimal. The limit is 720° per step or 720°/s for the combined rate. Axis components and pivot coordinates run from −100 through 100. Use a point at the origin for a central orbit or set a displaced pivot for an eccentric one. A spin around a part's center leaves that center fixed. For a visible path add an offset marker, then parent it to the rotating part.

The new outer joint wraps the existing model, its individual joints and its legacy animation. `drive` keeps its old phase reset on reassignment. Use `spin 0` to freeze that drive and `rotate` or `omega` to continue from a current pose. `unrig all` still clears the entire added rig. Pause freezes model time. Steady suppresses continuous animation.

## What the plots measure

The renderer reports the named marker in world space before projecting it through the camera. For a sketch this is the first copy's marker, for an imported mesh the named layer's center, and for the turbine a named focus point. Markers, gaze and plots refer to the same frame. Camera movement or sliding the model around the screen does not create a false orbit.

The three orthographic plots use a shared scale. The pink dot is the latest observed position. Only measured frames are retained, for 1–20 seconds of model time, capped at 512 points. Missing frames can break a stroke. A single headless still has just one sample. Watch the running scene to see a path accumulate. A captured scene preserves the pose, rates, plane and sample duration. Each replay starts with an empty observation history.

[Motion and projection checks](../../tests/test_buddy_live_ink_rotations.py) · [Runtime owners](../../aurora_reference_maps/runtime/workflow-map.md#orbit-lab)
