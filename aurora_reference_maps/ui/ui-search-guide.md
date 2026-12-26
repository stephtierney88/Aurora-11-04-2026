# Find Control Panel code

Start at [UI lite](ui-lite.md) → [workflow map](workflow-map.md) → [family/module index](../runtime/skeleton-navigation.md). Main callbacks are in `aurora2_control_panel.py`; extracted clients and widgets are in the helper skeleton. The complete `ui-function-skeleton.jsonl` remains searchable, alongside the full helper JSONL.

```powershell
& 'C:/Anaconda/envs/aurora/python.exe' -E -X utf8 tools/aurora_maps/navigation.py --module aurora_chat_console_panel.py --query poll --limit 5
```

Use `--offset`/`next_offset` for more records. Hash-checked pages are bounded32 KiB; source freshness requires the repository reference `-Check`. Search `file`, `qualname`, line ranges and unresolved calls, then read the exact code. Static `super()`/callback/receiver references are not automatically local calls.

Useful routes: `AuroraControlPanel.refresh_now` for snapshot ingestion; `send_raw` and `_submit_settings_transaction` for submission; `ConsoleViewOwner._move` for dock/popout; `ChatComposerPane` for scoped queue behavior. Registry metadata owns the current76 settings; historical22-setting notes describe an earlier subset.

[Runtime search details](../runtime/search-guide.md), [full symbol index](ui-symbol-index.tsv), [call-tree hints](ui-generated-call-tree.md), historical search guide (development reference omitted from this snapshot). Regenerate via the repository wrapper, then verify. Current source/contracts own behavior and authority; maps aid navigation.
