# Choosing a pace for Little Buddy

[Windows setup and routes](../../README_LITTLE_BUDDY.md) · [Operator commands](../../for_skydiver.md) · [Window tracking](aurora_buddy_window_tracking.md)

## A good first lesson

Start with **Medium reasoning, low verbosity, and a fresh screenshot only when the scene changes**. Use one small action and one short sentence, then let the person respond. For a known target, let Cinder handle the motor, pointer, gaze and animation locally. These are starting estimates for supervised teaching. Available controls depend on your model and connection.

> Start with one useful mark. Explain it in one sentence of at most 15 words. Wait for me to say “continue.” If I correct you, move or replace the same mark. If you lose the target, stop and ask. Do not click the underlying app, start a recording or change my settings.

Try the same three actions on a blank page before comparing setups. Point, switch to a second target on request, then stop. Compare time to first useful mark, correction delay, missed targets, caption length and the app's usage readout. Change one setting at a time. Use the short test only if the person wants it.

## Reasoning, response length and live steering

| Task | Starting choice | Tradeoff |
| --- | --- | --- |
| Known coordinates, simple pointer, one correction | Low | Usually a good tempo for simple decisions. Add context or increase effort if it keeps choosing the wrong target. |
| Interactive explanation or a few related marks | Medium | A useful balance between response time and spatial planning. Check clarity before adding more narration. |
| Complex diagram, unfamiliar UI, checking the math | High | Allow a longer think before the explanation. Carry out the finished plan with short cues. |
| Difficult geometry, debugging or a demanding review | Extra High or Max where available | Reserve the longer wait for decisions where it matters. Validate with a rehearsal before going live. |
| Building and testing a lesson across many steps | Persistent mode if offered | Suited to work that benefits from repeated checking. Use a clear finish condition. It has its own work mode outside Aurora’s effort selector. |
| Frequent interruptions, live pointing or “that one instead” | Skydive, supervised | Responsive steering can be worth the usage for a short segment. Prepare the scene first and stop between segments. |

[OpenAI’s reasoning guide](https://developers.openai.com/api/docs/guides/reasoning) describes the speed and effort tradeoff. [Model choices in Codex](https://learn.chatgpt.com/docs/models) and [Persistent reasoning](https://developers.openai.com/api/docs/guides/persistent-reasoning) describe longer-running work. More reasoning can take longer without requiring longer captions. Set **Session verbosity** to Low in Aurora where supported. For any route, specify a word limit and pause explicitly. Check the next effective request before drawing conclusions about a particular model.

## Screenshot timing in Aurora

The raw Windows runtime defaults to `heartbeat` capture and low base reasoning. A saved profile, command line or session setting can override both. **Command-driven preset** and the **Dynamic** preset select `request_only` with demand capture enabled. Check **Agent controls → Screenshots** before starting. These are Aurora settings. They do not reconfigure Codex or Skydive.

| Choice | Good fit | Watch for |
| --- | --- | --- |
| `request_only` | Static explanations, a UI that changes after your action, or a sensitive desktop | Use **Request fresh screenshot** after the page settles or when the user changes the target. A request can also come from an enabled policy. A previous image can be stale. With demand disabled there is no new requested frame. |
| `heartbeat` | A short, consented check of a scene that changes without a command | Captures can include unrelated changes. Faster sampling adds work and can cause more model turns, depending on the scheduler. Restrict the source and duration. End the check and restore your prior settings. |
| No desktop observation | Scripted cues, replay, a known location or a locally animated model | Cinder can keep drawing. The sender needs a new observation or user input to learn that the underlying page has changed. |

Screenshot capture, model turns and local paint updates run independently. **Turn seconds** set to zero disables periodic model wakeups. It does not disable periodic screenshots. Under **per_capture**, a new eligible frame can wake the model. A rendered frame alone does not mean an inference request was sent. Check the effective route and receipts. The Command-driven preset also changes turn triggering and task flow, so review its scope before applying. See [capture and scheduler controls](../../aurora_agent_controls.py), [capture policy](../../aurora_settings_registry.py) and [the runtime defaults](../../aurora2.py).

## Keep live usage deliberate

For Skydive, try **Default** speed where available, use a clean display and have Stop ready. Start it for the interactive portion, such as correcting a target or asking a follow-up while Cinder explains. When the local animation can carry on, end the external task and stop listening. [OpenAI’s Skydive guide](https://learn.chatgpt.com/docs/features/skydive) says that listening in the background counts toward usage even during silence. A remaining drawing cannot tell you whether a session is running. Check the app's own controls. Cinder's timer cannot stop Skydive.

A small usage budget can cover a different workflow. Prepare the station with ordinary turns, start its local replay and ask for a new explanation only when the user changes the question. Whether one setup costs less in practice depends on the route, duration and workload. No fixed credit rate or benchmark is implied here.
