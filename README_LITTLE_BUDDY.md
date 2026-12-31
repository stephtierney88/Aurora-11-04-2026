# Little Buddy for Windows

[**Little Buddy repository**](https://github.com/stephtierney88/Little-Buddy) · [Windows starter ZIP](https://github.com/stephtierney88/Little-Buddy/releases/download/preview-2026.12.30-r450/Little-Buddy-450.zip) · [Small engine ZIP](https://github.com/stephtierney88/Aurora-11-04-2026/releases/download/preview-2026.12.30-r450/Little-Buddy-Windows-450.zip) · [Full Aurora release](https://github.com/stephtierney88/Aurora-11-04-2026/releases/tag/preview-2026.12.30-r450) · [Ask Codex](#ask-your-assistant-to-set-it-up)

Little Buddy (LB) comes with Aurora and can also run on its own. **Cinder** is the owl. **Live Ink** is the command bar for drawing over other windows and moving 3D objects. The regular Buddy controller is where you pick a character, practice cues or listen for offers from Aurora.

**First time?** Extract the **Windows starter ZIP** and open **START_HERE.html**. The browser lesson works immediately. For the desktop owl, open that folder in Codex and use the prompt on the start page. With Python 3.11 or 3.12 and Tk installed, **Setup.cmd** creates a private environment and tests it. **Cinder.cmd** then opens the Live Ink bar. The guide below uses paths relative to the starter’s **buddy** folder.

The **small engine ZIP** keeps the original flat layout and **START_HERE.txt** for existing users. Extract the whole ZIP. Both downloads use the same engine. Get full Aurora for the Control Panel and its subscription or API connections.

## Try it before installing anything

Download the release ZIP and **extract the whole folder**. Open [Riverlight.html](assets/little_buddy/Riverlight.html) from that folder in a WebGL2 browser. GitHub's file viewer shows the source. The downloaded file runs the lesson.

1. Choose **Build it** to assemble the turbine.
2. Select **One blade**. Follow the marker as the runner turns.
3. Drag to turn the camera, try **Side** and **Pause**, then toggle a layer.

The lesson stays in its tab and works offline. It contains the geometry, renderer, license and owl. No install or sign-in is needed.

## Pick a connection

| Goal | Open | Who sends the instructions |
| --- | --- | --- |
| Try desktop drawings yourself | [launch_cinder.cmd](launch_cinder.cmd) | You enter short commands. The computer draws them locally. |
| Have Codex draw with Live Ink | The visible bar or `--live-ink --ink-stdio` | Your assistant sends commands after you choose Show. |
| Have Codex drive the regular Buddy | A fresh attached `--codex` session | Your local caller sends speech, gestures and visual cues to a practice surface or an enabled overlay. |
| Use Aurora with subscription inference | Aurora Control Panel and the regular Buddy | Choose the subscription route in Aurora. Enable the listeners you need. |
| Use Aurora with an API key | The same panel and regular Buddy | Choose API explicitly in Aurora. API usage is billed separately. |

Standalone drawing runs locally. Connected AI usage depends on the sender. A download grants no account or desktop access. Give the guide to your assistant explicitly.

## Choose the pace

Try **Medium reasoning, short captions and on-demand screenshots**. Use Low for simple moves, High for planning and short supervised Skydive sessions for live corrections. The local demo needs none of these services.

**If you use full Aurora**, open **Agent controls**. For a static lesson choose **Screenshots → request_only** with demand capture enabled. Use **Request fresh screenshot** when the view changes. Aurora’s raw default is periodic. **Command-driven preset** also changes turn triggering and task flow. Check the effective settings before applying a preset. These settings do not change Codex or Skydive. [Compare setups and usage](docs/notes/aurora_buddy_live_settings.md).

## Ask your assistant to set it up

Give an assistant with access to the **extracted folder** this prompt. Choose a route from the table first, or start offline.

> Read README_LITTLE_BUDDY.md and for_skydiver.md in this folder. Start with the Windows standalone 2D path. Check Python and Tk, use a project-local virtual environment and install requirements-little-buddy.txt. Run the local demo and the duplicate check below. Tell me what worked, then open Cinder and wait for me to choose Show. Start with a single pointer over a blank document. Leave the mouse alone. Do not sign in, start inference or recording, switch billing routes, or use Skydive. If I later ask for 3D, check installed Chrome and the optional dependencies, then try the bundled Orbit Lab scene. Close only the helpers you started.

For a different route, add “After the offline test, help me connect **Codex direct**”, “**Aurora subscription**” or “**Aurora API**”. You handle sign-in and enabling inference. If your assistant can only chat, use the steps below yourself.

## Install the small desktop version

Use Windows 10 or 11 with Python 3.11 or 3.12, including Tk. Open PowerShell **in the extracted folder**, where you see `launch_cinder.cmd`. Keep the files together. The first package install needs internet access.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-little-buddy.txt
.\.venv\Scripts\python.exe -c "import tkinter, PIL, numpy, regex"
$env:AURORA_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
.\launch_little_buddy.cmd --demo
```

With Python 3.11, use `py -3.11` in the first line. Reuse a suitable existing `.venv`. The import check should return quietly. The demo prints decisions and exits.

### See the owl on your desktop

Open **launch_cinder.cmd**, choose **Show → 2D demo** and watch for 20 seconds. Cinder points at a cluster of sparks, follows it and flies around it. This uses only the small install. **Hide** stops early. When the demo finishes, choose **Show** to draw your own marks. Reopen the bar for another demo. A fresh bar with 22 seconds remaining can start 2D. The 30-second **3D demo** needs [the optional renderer](#add-3d-to-the-desktop) and at least 45 seconds remaining.

### First drawing and duplicate check

Run this small offline test. It creates a **new** transparent PNG in this folder. Use another filename if it already exists.

```powershell
@'
{"at":0,"line":"1 arrow 50 50 | Here is the center."}
{"at":0.1,"line":"1 arrow 50 50 | Here is the center."}
{"at":1.1}
'@ | .\launch_little_buddy.cmd --live-ink --headless --frame first-mark.png
```

Look for `"accepted": 1`, `"duplicates": 1` and `"frame_saved": true`. Nothing is projected, recorded or sent to a provider. Keep the same ID and same instruction for an uncertain retry. An intentional second action needs a new ID. Reusing an ID with different content causes a conflict.

Open `launch_cinder.cmd` if needed. Move the control bar aside and put a blank document behind it if you like. Select **Show**. With **Auto ID** checked, replace the current entry and try each line separately.

```text
cue fly 25 64 face curious -> point 60 40 size=28 @gold | Look here.
halo 55 35 65 45 @mint
face wink
```

**Want another wink?** Enter `face wink` again. **Repeat · Fresh ID** prepares a new decision. Check the line, then press **Send**. Clear removes artwork while keeping earlier IDs reserved. If you are unsure whether the last command arrived, keep its original ID.

The origin is the top left. X grows to the right and Y grows down. **Marks** lets you edit one drawing. Use **Drag to window** for a whole client or hold Shift at release for a native child. To follow a button inside a scrolling window, use **Drag to object**. Wait for its role and dimensions, then **Draft arrow → Send**. A verified object uses its own percentages, so 50, 50 stays in its center. [Practice with two local cards](docs/notes/aurora_buddy_window_tracking.md#practice-moving-and-switching).

**Clicks pass through the artwork.** A blank Notepad page is useful for contrast. It can receive keystrokes and clicks. **Hide** disarms the layer. **Esc** in the controller or **Exit** closes it. Stop a separate AI session or recorder with its own controls. The bar's timer only limits the local session.

**Practice without an AI.** Try the [guided correction](docs/notes/aurora_buddy_window_tracking.md#rehearse-a-correction). Drag from the strip to Review in A, then switch cards and point out Preview in B. The strip supplies the captions.

### Change speed while Cinder explains

On a checkout with the [temporary speed dial](docs/notes/aurora_buddy_speed_dial.md), choose **Show → Orbit dial**. Drag the slider across zero to reverse the bead. The solid teal path shows its recent motion. The gold marker predicts the next quarter-second at the proposed rate. Release once to apply, or move off the rail and release to cancel. Try **Pause → Reset → Dismiss**. The small 2D install is enough.

If you see **Gears**, try [two linked speeds](docs/notes/aurora_buddy_gears.md) on the same 2D install. Dismiss any open dial first. Choose **Show → Gears** and follow the white dots. A turns twice for each turn of B. **Swap teeth** flips the ratio. Choose **Unlink → Control B**, set a new speed, then **Link B → A** to make B the driver. The projected gears stay click-through.

### Teach Cinder a gesture

On a Windows checkout with **Teach** beside **Scenes**, choose **Teach → Example → Show → New practice ring → Play once**. The ring is selected for you. The highlighted button and the countdown guide the next step. Use **Stop gesture** to interrupt. [Learn from accepted commands](docs/notes/aurora_buddy_gestures.md) to change the timing, caption or flight and apply it to another drawing or visible 3D part. The example uses the standard 2D install.

### Plan a flight

On an updated Windows checkout, choose **Show → Route** beside **Teach**. Drag the amber number on the small map. The dotted desktop preview changes with it. **Bézier** adds two handles per leg. To drag the handles directly over your desktop, tick **Grab on screen**. Grab only the solid shapes. Untick the box or choose **Virtual cursor** for click-through. **Fly once** commits the trip. **Stop flight** works in Compact. Try switching **Smooth** to **Straight** or change **Time ms** to 5000. The [Route guide](docs/notes/aurora_buddy_routes.md) includes keyboard controls, the difference between `path` and `route`, and a [headless rehearsal](assets/little_buddy/route-lab.jsonl). This uses only the small 2D install.

### Mix a flight

In **Route → Motion**, choose **Float → See layers → Play**. You can leave the desktop off. Untick row 2 under **Use** to see just the slow sway. Tick it to bring back the faster tremor. **Gravel** puts bumps on a road. Drag A to change the speed and choose **By distance** to see where each bump lives. **Path** shows Cinder. When ready, **Show → Fly once** uses the active rows.

The [Motion guide](docs/notes/aurora_buddy_motion.md) covers a [sample flight](assets/little_buddy/motion-lab.jsonl), custom timing and springs. For the eyes, use `look_at rotor.blade` with a visible blade or **Marks → Target → Add target** for each member and **Watch set** to watch their center. See [gaze examples](docs/notes/aurora_buddy_attachments.md#watch-a-set). Ask an attached assistant to check `entry.motion` before using new commands.

### Connect two rotors

With the optional 3D renderer, choose **Scenes → Examples → Rotor links → Show → Play**. Keep the bar below the model. Follow the pink dot from 7½ to 16½ seconds to see the gold rotor reverse. The other rotor turns on a different axis at −7/3 of its speed.

After the 20-second scene, choose **Links** beside **Compact**, then **Draft restore** on the right. Check the command and press **Send** beside the entry. The mint rotor returns to +18°/s. **Draft unlink** would stop it in place. See [typed links and flight instruments](docs/notes/aurora_buddy_property_links.md).

![Two rotors changing direction, with signed speeds](assets/little_buddy/links-demo.gif)

### Animate the path

Choose **Show → Route → Stream**. Drag a numbered point, set a speed and choose **Start flow**. Try **Reverse** and **Edit**. **Particles** carries material along a path. **Wave** shows a crest passing markers that move across the path. See the [command examples](docs/notes/aurora_buddy_flow.md) or paste `flow wave 16 42 83 42 amp=28 wavelength=135 speed=120 @sky` with **Auto ID** checked.

![Cinder compares a stream, particles and a wave](assets/little_buddy/flow-demo.gif)

**Optional support.** Choose **Guide → Support** in Live Ink or **Say & tune → Support** in Little Buddy to see the creator’s public profile links. Opening a profile is a separate choice. There are no startup reminders, counters or payment requirements in Little Buddy. Set `AURORA_SUPPORT_DISABLED=1` before launching to hide the button.

## Add 3D to the desktop

The 2D layer works without Chrome. For desktop 3D, use installed **Google Chrome** with WebGL2 and add the Python browser dependencies in the same environment.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-worker-browser.txt
.\.venv\Scripts\python.exe -m pip check
.\launch_little_buddy.cmd --live-ink --headless --ink-scene assets\little_buddy\orbit-lab.scene.json --frame orbit-test.png
```

This check uses an isolated offline Chrome renderer. It renders a still and exits. A separate Playwright Chromium download is unnecessary for this renderer. Expect the first 3D draw to take longer while Chrome starts. **Warm 3D** is optional.

- **Station lesson** — open **Scenes** in Cinder and select [orbit-lab.scene.json](assets/little_buddy/orbit-lab.scene.json). Review the steps on a blank layer, then **Show** and **Play**. Watch for 20 seconds. A moving point needs several frames to draw its trail. [Orbit Lab](docs/notes/aurora_buddy_rotation_lab.md) explains the three plots.
- **Quick turbine** — send `build 6`, then `focus blade`. Explore `view -38 17`, `explode 40`, `pause` and `play`.
- **Blender mesh** — close the first controller. Run `.\launch_little_buddy.cmd --live-ink --ink-mesh assets\little_buddy\riverlight-mesh.json`. Select **Show** and send `model 50 48 58`, `motor runner x 36` and `focus runner` one at a time. **Parts** lists eight layers. Blender is only needed for [exporting your own geometry](tools/export_buddy_mesh.py).

## Connect Codex

Close any earlier Buddy. For a direct connection, the caller must keep **UTF-8 standard input and output** attached. If your assistant cannot keep pipes open, paste its commands into the visible bar.

### Live Ink

Ask the assistant to launch `.\launch_little_buddy.cmd --live-ink --ink-stdio --seconds 180`, read replies continuously, and wait for you to choose **Show** and for `ready`. Each request below is a separate line. Wait for its receipt before continuing. Send the last line only when done.

```jsonl
{"tools":true}
{"status":true}
{"line":"hint1 arrow 65 42 | Start here."}
{"stop":true}
```

Use `--ink-guide` with `--live-ink` to print the catalog once. See [the operator field guide](for_skydiver.md). The pipe has no ability to arm the overlay or choose a window on its own. It cannot infer which object is under a coordinate.

### Regular Buddy direct

Ask Codex to launch `.\launch_little_buddy.cmd --codex --seconds 300` with pipes attached. Wait for `ready`. Send one line at a time using the **direct cue** format.

```jsonl
{"cues":[{"id":"where","visual":["reticle",720,260]},{"id":"hello","text":"Here is the target."}]}
{"status":true}
{"stop":true}
```

This path uses **0–1000** visual coordinates. Start on the practice surface. The operator can use **Markup → Show overlay** for the desktop. **Hide + stop** cancels pending suggestions. The optional `--continuous` path accepts caller updates and still requires the caller to supply target information. [Direct connection details](docs/notes/aurora_buddy_direct.md).

## Connect Aurora

1. Follow the [full Windows setup](README_FOR_HUMANS.md). Aurora needs `requirements-preview.txt` in the same environment. Start the runtime with inference paused.
2. Choose **one** route for the Chat. For **subscription**, use the OpenAI sign-in flow yourself and check the effective subscription route and available model. For **API**, use your own configured key outside the source tree and select API explicitly. Do not paste credentials into a prompt or the Buddy bar. Stop if the route shown is unexpected.
3. Open **Control Panel → Panel options → Little Buddy** or use `launch_little_buddy.cmd` from the same installation. Choose **Listen to Aurora** for new speech. In **Markup → Character & AI**, enable **Allow temporary AI cues** if you want visual offers. Sound and desktop projection are separate choices.
4. Try one local offer at a time in **Aurora's command console**.

```text
BUDDY_SAY(greeting1, {"text":"Look near the top right."})
VISUAL_CUE(guide01, reticle, 720, 260)
```

The regular listeners use the existing Aurora feed. They receive new offers while armed. The Live Ink command bar accepts its own grammar. Turning on a listener does not automatically convert a Chat reply into Live Ink commands. Check the delivery result before retrying and the effective route before enabling inference. Pause inference and disarm the listeners when finished.

## What comes in the ZIP

| Included | Where to try it |
| --- | --- |
| Cinder and code-drawn characters including Prism phantom, Signal smile, Puppeteer and three cats | Regular Buddy character selector. The Live Ink bar features Cinder. |
| Ten short generated voice clips, including Hey, Got it and Your turn | Regular Buddy with sound enabled. Text bubbles work with sound off. |
| Riverlight lesson, renderer, foil data, eight-layer mesh and Three.js license | [Companion assets](assets/little_buddy) |
| A Blender-rendered orrery sprite sheet with a baked shader treatment and an Earth–Moon image | `orrery 50 50` or the [field guide](assets/little_buddy/field-guide.html) |
| Station, clock and timed examples | [Reusable scenes](docs/notes/aurora_buddy_reusable_scenes.md), [compound cues](docs/notes/aurora_buddy_compound_cues.md) and the small numbered sheets in the asset folder |

The wider Portal and AGB asset libraries, private chats, personal screenshots and recordings, source Blender projects, account data and the separate Mac port are outside this package. No Portal installation is needed.

## If something goes wrong

- **A launcher closes immediately** — run `.\launch_little_buddy.cmd --live-ink --ink-guide` in PowerShell to see the error. Check the Python path, Tk and the dependency install.
- **Already running** — return to the existing controller or exit it normally. Do not delete locks or kill unrelated Python or Chrome processes.
- **Nothing appears** — check Show, time remaining, the primary display and target visibility. Move the bar away. A window change can retire a pick. Choose a new target deliberately.
- **3D fails** — open Riverlight first to check WebGL2. Check installed Chrome and the optional packages. Keep using the 2D tools while sorting out 3D.
- **The timer expired** — reopen a session and review any uncertain actions before sending more. Neither a local timer nor closing a layer can stop another service.

[Main guide](README.md) · [Upgrade](UPGRADING.md) · [Operator guide](README_FOR_AI.md)
