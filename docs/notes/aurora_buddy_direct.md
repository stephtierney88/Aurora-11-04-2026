# Codex and the standalone Little Buddy

[Beginner setup](../../README_LITTLE_BUDDY.md) · [Live Ink commands](../../for_skydiver.md)

## Pick the sender

| Sender | How to connect it | What runs |
| --- | --- | --- |
| Current Codex conversation | Have Codex start a foreground Buddy session with `--codex` and keep its input and output attached. | One local process and an operator window. No Aurora provider call, API key, auth forwarding, open port or shared inbox. |
| Aurora with a subscription | Launch the regular Buddy, choose Listen to Aurora for speech and Allow temporary AI cues on the pad for visual offers. | The existing Aurora feed receives `BUDDY_SAY` and `VISUAL_CUE`. Select and check the Aurora subscription route separately. |
| Aurora with an API key | Use the same regular Buddy and choose the API route explicitly in Aurora. | Billing belongs to the selected Aurora request. Buddy does not choose a model, change a billing route or retry with another one. |
| Local replay | Use `--headless` and timed JSON lines. | Simulated clock, optional transparent PNG, no controller. |
| Correction rehearsal (development reference omitted from this snapshot) | Use `--rehearse-correction` with an optional new MP4 path. | One simulated session tests explicit reselection, stale IDs and Stop. No stdin, projection or live sender. |

The direct link describes the attached process, not an authenticated Codex
identity. It cannot establish how this chat is billed. Any local caller that
launches this version and owns its standard input can send these same hints.
It cannot attach to an existing window. Close the previous Buddy first.
The regular Control Panel entry and default standalone launch remain unchanged.

## Start, pause and exit

From the Aurora folder with its Python environment, use this command in a
session that can keep stdin open. On Windows the regular launcher also
accepts these arguments.

```powershell
.\launch_little_buddy.cmd --codex --seconds 300 --character "Cinder owl"
```

The command starts a visible practice controller. It initially listens to
the attached input with sound off and the desktop layer off. A parent
process should use UTF-8 pipes, read replies continuously and wait for
`ready` before writing. An interactive terminal may echo or wrap what you
type. Use fictional examples. Protect transcripts like any other command log.

- **Allow Codex cues** pauses or resumes the local link. **Sound off**,
  **Keep on top**, character choice and **Say & tune…** are operator controls.
- **Markup…** opens the normal pad on the same board. The operator can
  choose **Show overlay** and **Compact** for the primary display.
  **Fold** keeps the main Stop control accessible with a smaller footprint.
  The overlay should pass clicks through. The controls and speech bubble
  accept input and can cover parts of the display.
- **Hide + stop** or Escape in the controller cancels queued offers, mutes
  sound, hides the bubble and projection, and disarms both channels.
  Closing a separate pad disarms visual cues. The caller cannot rearm.
- **Exit**, a closed input stream, a stop request or the time limit ends
  the direct session. It defaults to 300 seconds. The accepted range is
  15–1800 seconds. A session does not resume on restart.

## Send one JSON object per line

Wait for `ready` to learn the initial viewport. Read both the scheduling
receipt and later delivery results. A list under `cues` combines speech with up to 16 total
items. The optional `after_ms` gives each item an offset of 0–5000 ms from
that line by default. One invalid or conflicting entry rejects the batch before scheduling.
Later, an individual gesture can be refused because the operator took over or
the target is no longer current. Samples and receipts contain IDs and local
decisions. They do not establish display, audibility or user perception.

```jsonl
{"cues":[{"id":"review","visual":["brackets",666,339,952,734]},{"id":"eyes","visual":["point_at","review@1"]},{"id":"say","text":"The blue Review button.","emote":"look"},{"id":"hand","visual":["glove",811,359,"stick","Sky",82,83,2,278],"after_ms":350}]}
{"status":true}
{"stop":true}
```

Use a new ID per channel for each decision. Retries with the same normalized
content and timing are duplicates. Changing a used ID is an error. A missed
deadline does not queue a later retry. Each channel has 2,048 IDs for this
session. The reader accepts at most 4,096 bounded lines. Falling behind,
malformed JSON or a broken connection ends the session. The replies contain
no speech body. The sender can see its own offers, not the underlying desktop.

## Follow a moving target

Add `--continuous` alongside `--codex` for an extended local rehearsal.
This gives the caller more time to update a target using coordinates it
already knows. It does not start a provider, acquire frames, detect an
object or keep the process alive beyond the session limit.

```jsonl
{"cues":[{"id":"lantern","surface":"practice","visual":["pulse",760,450,"beacon"],"hold_ms":15000},{"id":"guide","visual":["smart_arrow","mark","lantern@1"],"hold_ms":15000},{"id":"watch","visual":["look_at","lantern@1"],"hold_ms":15000},{"id":"fly","visual":["move","orbit","lantern@1",110,2200],"hold_ms":15000}]}
{"id":"adjust","visual":["slide","lantern@1",85,450,1150],"after_ms":700}
{"status":true}
{"id":"clear","visual":["dismiss","lantern@2"]}
```

Wait for the slide's delivery before using revision 2. The pointer, gaze,
flight and smart arrow (development reference omitted from this snapshot) update together. A status
reply exposes the current `revisions`, `smart_arrows` and `target_notice`.
If there is no fit, change the placement request using a fresh ID.
The additional `targets` record is empty for ordinary direct input. The
native card (development reference omitted from this snapshot),
browser practice (development reference omitted from this snapshot),
Windows accessibility (development reference omitted from this snapshot) and synthetic pixel tracker (development reference omitted from this snapshot)
create in-process bindings to their own controls or image patches.
Observations, pixels, forecasts, handles and bindings cannot enter via stdin. No change to ordinary cue IDs or duplicate handling.

- Omit `hold_ms` for the regular five-second maximum. In continuous mode
  a **new** visual mark, gaze lock or geometric path can request 6,000–30,000
  ms. Extended orbits, triangles and figure eights repeat locally.
  Corrections and repeats never renew that deadline.
- Visual offsets can reach 20,000 ms in this mode. Speech stays capped at
  5,000 ms. Admission and due-time checks reject stale work. The controller
  closes after three consecutive timer gaps over 550 ms.
- An optional `surface` on a visual row requires `practice` or `primary` to
  match the current view. A switch clears old AI marks and pending visual
  cues. It preserves their duplicate reservations. Recheck `surface` and
  `viewport` before issuing fresh cues. Hiding the pad's projection disarms
  visual input. The pad and the controller can be folded independently.
- **Escape** applies inside an owned window. It is not a global shortcut.
  The operator still owns projection, listening and sound. Full Stop ends
  pending work on both channels. Exit ends the process.

Continuous checks (development reference omitted from this snapshot) ·
Windows click and Escape (development reference omitted from this snapshot) ·
Pipe ownership and restart (development reference omitted from this snapshot).

See target identity and movement (development reference omitted from this snapshot),
overlay controls (development reference omitted from this snapshot),
guarded and visible checks (development reference omitted from this snapshot)
and the two-Chat walkthrough (development reference omitted from this snapshot).
