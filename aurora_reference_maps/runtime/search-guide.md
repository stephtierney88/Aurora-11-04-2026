# Search Aurora references without loading the full project

Start with the lite map, then [skeleton navigation](skeleton-navigation.md). Choose a family/module; each derived JSONL page is at most32 KiB. The machine [index](skeleton-index.json) is larger and intended for lookup tooling, not initial prompt ingestion.

From the repository, bounded exact-module lookup:

```powershell
& 'C:/Anaconda/envs/aurora/python.exe' -E -X utf8 tools/aurora_maps/navigation.py --module aurora_chat_workspace_lifecycle.py --query submit --limit 5
```

`--offset` follows `next_offset`; limit1..50 plus a record-byte bound. It reads only selected-module pages, verifies their hashes, reports source hash and does not import or execute Aurora. Run reference `-Check` before relying on source line anchors. Page verification alone is not current-source verification.

For broader search, use `rg -n 'pattern'` against the complete `runtime-function-skeleton.jsonl`, `control-plane-function-skeleton.jsonl` or `../ui/ui-function-skeleton.jsonl`. Filter by `file`/`qualname`; open only matching source ranges. Helpers include extracted panels, not only backend code. `aurora2.py` and the main Control Panel have separate full skeletons.

Records contain exact definition locations, lexical names, arguments, first docstring line, return hints, resolved/unresolved local calls and heuristic effects. `<locals>` identifies nested definitions. Conditional definitions are represented, not asserted active. Long signature fragments flag truncation; inspect source for complete defaults/annotations. Receiver aliases, callbacks, inherited methods, registries and cross-module calls are not proven edges. No effect hint grants permission.

[Current workflow map](workflow-map.md) supplies reviewed cross-module ownership paths. [Deep domains](runtime-domains.md) retain historical detail; previous search guide (development reference omitted from this snapshot) preserves older search recipes, whose counts/forecasts are historical.

Refresh: `regenerate_aurora_skill_refs.ps1 -Force -SyncSkills`, then `-Check`.
Structural audit: `python tools/audit_aurora_references.py --strict --report <new-report.json>`.
That audit tests registered definitions/ranges and static root-local import reachability; it is not a complete behavioral/security audit. Audit scope (development reference omitted from this snapshot).
