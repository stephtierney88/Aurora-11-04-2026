# Upgrade to Aurora Preview 450

Use a **new folder** so old state/settings cannot silently affect the new preview. Do not run both copies against the same inbox, ports or runtime files.

The new links and motion settings are optional. Existing commands and scenes need no migration. Open newer linked scenes with Preview 450 or later.

1. In the old panel, Pause inference, Cancel work, then Stop runtime. Close its panel after shutdown. Keep other applications running.
2. Rename the old folder, for example `Aurora-preview84-backup`, or leave it untouched elsewhere. Keep its credentials and valuable state private. There is no need to delete it.
3. Download tag `preview-2026.12.30-r450` into `Aurora-preview450`, or clone the public repository into that new folder and check out the tag. Do not copy the old `.venv`, caches, inbox, PID files or runtime exports into it.
4. Follow [README_FOR_HUMANS.md](README_FOR_HUMANS.md) to create the environment, install requirements, run preflight and launch `launch_aurora2_ui.cmd` using `AURORA_PYTHON`. Confirm the title says Preview 450.
5. Configure your own credentials securely or complete sign-in. Start paused, inspect auth/model/settings, and demonstrate the cancellation/default-reset controls before a bounded live task.

Existing valid legacy configurations remain supported, but inspect and import settings deliberately after the clean start. Preserve originals before migrating memory or recovery data. Durable recovery v1/v2 remains supported. Preview leaves the format intact. Explicit activation creates a v3 store with linked segments. For v3, retain the complete directory and set both `AURORA_INPUT_RECOVERY=durable` and `AURORA_INPUT_RECOVERY_ARCHIVES=verified` before launching again. Keep a separate backup of the pre-upgrade store. Opening an older copy after new work can lose duplicate evidence. Never retry an uncertain old input merely because it is in another folder: the protection depends on retaining the correct identity store. Do not share a live recovery store between two runtimes.

If you prefer Git updates in an existing checkout, first back up local changes and private data, stop its runtime, then fetch and inspect the new tag. Avoid destructive reset/clean commands. A clean separate checkout is the easiest way to compare releases or return to the previous one.

After the new version works and you have preserved anything valuable, you may delete the exact old backup folder yourself. Deletion is optional; do not delete shared credential stores, emulator saves or unrelated project folders. This update contains no user state to restore automatically.
