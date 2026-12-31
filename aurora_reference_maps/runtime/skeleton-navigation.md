# Aurora skeleton navigation

Choose a family, then a module page. Every symbol page is at most32 KiB. The original runtime/UI/helper JSONL files remain complete search views; do not load all pages by default.

| Family | Modules / definitions |
| --- | --- |
| [Runtime, transport and device boundaries](skeleton-runtime.md) | 26 / 2086 |
| [Chats, console and workspace requests](skeleton-chats.md) | 57 / 1040 |
| [Agent/provider ownership and reviewed jobs](skeleton-agents.md) | 32 / 558 |
| [Direct file and process workers](skeleton-direct.md) | 14 / 228 |
| [Context selection, summaries and message policy](skeleton-context.md) | 14 / 197 |
| [Transcripts, archives and conversation cards](skeleton-history.md) | 41 / 623 |
| [Memory, Horizons, search and references](skeleton-retrieval.md) | 33 / 432 |
| [Commands, settings, recovery and receipts](skeleton-control.md) | 26 / 517 |
| [Control Panel layout and shared widgets](skeleton-ui.md) | 117 / 2669 |
| [External read-only adapters](skeleton-adapters.md) | 8 / 178 |

Machine index: [skeleton-index.json](skeleton-index.json) (larger; query by module).
Search complete views: [runtime](runtime-function-skeleton.jsonl), [helpers](control-plane-function-skeleton.jsonl), [Control Panel](../ui/ui-function-skeleton.jsonl).

Source/record hashes and page sizes are verified by the repository reference generator. Records describe static definitions, not runtime availability or permission. Unresolved calls, optional branches and callbacks require a targeted source read.
