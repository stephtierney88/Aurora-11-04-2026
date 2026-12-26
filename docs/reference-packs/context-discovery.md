# Context discovery: find the book before reading it

## Transcript archive browser (Implementation 111)

Context → Source tools → Transcript archives… chooses one explicit sealed catalogue; search title/description/tags/participants with literal all/any/phrase or timezone-bearing From/Until bounds. Selecting a segment shows metadata only, including unverified original/gzip presence. Verify / read explicitly checks complete bytes before displaying a bounded event page; Next event page and Copy selected handle preserve segment/version identity. No context attachment or restore occurs. Exact-range references/metadata editing are next. Contract (development reference omitted from this snapshot).

## Verified compressed transcript copies (Implementation 110)

Use `tools/compress_transcript_archive.py STORE_ROOT BOUNDARY_ID SEGMENT_ID` for measured preview, `--publish` for an explicit verified gzip sibling. Original JSONL/journal remain. Catalogue cards expose `transcript_export.gzip_copy` beside the original locator; metadata alone does not prove current integrity. `tools/export_transcript_archive.py ... --read-segment SEGMENT_ID --representation gzip` performs bounded complete verification before returning a page. Default reader stays plain; neither path injects context or replays commands. Contract (development reference omitted from this snapshot). Explorer/selected-range references are next; optional multi-chat/import/team stages remain later.

## Sealed transcript catalogue links (Implementation 109)

`tools/export_transcript_archive.py STORE_ROOT BOUNDARY_ID --start N --end M` verifies/previews without creating an archive; add `--publish` for an explicit immutable copy and linked catalogue. Search the resulting `catalog-BOUNDARY_ID.json` with the existing transcript metadata planner/search tool. Use `--read-segment SEGMENT_ID` to verify/read selected bounded pages; metadata search alone does not inspect body bytes. A catalogue link is not yet an automatic context-source reference or prompt attachment. Keep these files private. Original journal/admission guards remain intact; no restore/replay/compression/deletion. Full contract (development reference omitted from this snapshot).

## Durable transcript evidence (Implementation 107)

`SET_TRANSCRIPT_RECORDING(full_text)` or `metadata` enables a private journal through operator/shared settings; `legacy` restores the default log behavior without deleting earlier records. Context status/accounting shows recording boundary, sequence and gaps/faults. Historical rows are available through `TranscriptStore.read/verify`; they are not yet registered context references or automatically searched/injected. Recordings start with partial retained-state baselines, omit image pixels and redact known credentials. Do not confuse them with exact provider requests or automatic recovery. Contract (development reference omitted from this snapshot).

Implementation 106: coordinated pairs are discoverable `context_bundle` references linking one immutable original and two candidates. Prepare with `encode_command('AURORA_COMPACTION', coordinated=True)`; this uses two separately instructed calls and never auto-applies. Operator `CONTEXT_SOURCE op=apply_bundle` requires the complete pair ID and exact frozen version. Search/read remains reference-only; a stale/incomplete pair cannot publish. Independent Handoff/summary paths remain. Full contract (development reference omitted from this snapshot).

## Read/replace separation (Implementation 105)

Aurora_Compaction accepts `read_scope='filtered_history'` so `keep_recent=N` preserves the latest N filtered rows verbatim while still reading them. Optional `replace_message_ids=[...]` narrows replacement; null uses eligible candidates, [] replaces none. Protection, version checks and cancellation remain. Preview first; inspect read-only/replacement counts, exact ID previews and omitted-detail counts. Reading a source or pinned message does not authorize replacement. `read_scope='selected'` restores legacy selection. Generate commands with `aurora_summary_context.encode_command`; use `preview_only=True` for no-model planning and `candidate_only=True` for unapplied summaries. Full contract (development reference omitted from this snapshot).

## Reference trees (Implementation 98)

Use **Conversation → Reference trees…** or the same button in Summary View. Source creation/import already stores extracted references. The tree projects these records and optional typed original/predecessor links; there is no second mutable reference index. Expand the loaded tree, explore a selected source as a new root, find metadata, copy a reference, explicitly open a source, or start **Search this branch…**. New lists can point to lists. Shared/cyclic occurrences are marked; external paths/images/URLs remain unopened pointers. Existing flat reference lists and search behavior remain available.

For AI/CLI use, encode `CONTEXT_SOURCE` with `op='reference_tree'`, optional `source_ids=[root_id]`, `depth=3` (0–8), `include_lineage=True`, `max_nodes=128` (1–256), `max_edges=256` (1–512), and optional exact `expected_version`. Empty roots select the workspace. Inspect `history_command_results[].reference_graph` and `coverage`; model replies are capped at 3 nodes / 4 edges and disclose omitted roots/links. Re-root at a returned source ID for more detail. Graph search still uses existing `op='search', scope='references'` with its own 0–3 depth and literal matching semantics. Tree and search share extracted-reference edges; the optional original/predecessor tree links are not silently added to legacy search traversal.

Graph reads hold a cooperating shared storage gate, verify record digests, and admit at most 64 reads / 8 MB. The graph returns metadata, not source bodies. These local integrity reads do not attach context or contact models. Source identity is stable; source versions are immutable, while a tree is an explicit versioned snapshot. “Verified” means record integrity, not the truth of its contents. Full contract (development reference omitted from this snapshot).

Use **Switchboard → Context / summaries → Search context…** or `CONTEXT_SOURCE` with `op='search'`. Search changes neither prompt attachments nor source files. It uses no model and does not sign in, select an Aurora profile, grant permissions or resolve external links. The saved Portal profile-card importer is already available; imported cards can be discovered here as ordinary dated references.

## Scope and controls

| Option | Meaning |
| --- | --- |
| `scope='project'` (default) | Registered project candidates. Inactive history/message archives are excluded. This is not a recursive search of the machine's folders. |
| `scope='workspace'` | All registered context sources, including archived history/message sources. |
| `scope='selected'` | Only the exact `source_ids` supplied; up to 16. GUI selection is taken when Search is pressed. |
| `scope='references'` | Selected roots plus known Aurora references reachable within `depth` (default 1, range 0–3). Results include paths through the reference tree and matching pointer labels/locations. |
| `fields='metadata'` (default) | Names, descriptions, keywords, source kind and original path. Flat searches inspect only the catalogue index. Tree search reads bounded local records to inspect reference inventories. |
| `fields='text'` / `'both'` | Explicitly read bounded immutable local source text for matching. This does not inject full bodies into prompts. |
| `match='all'`, `'any'`, `'phrase'` | Case-insensitive literal words across selected fields, any word, or contiguous phrase. Punctuation is literal; wildcard/Boolean/regex syntax is not interpreted by this operation. |
| `offset`, `limit`, `expected_version` | Results page (default 10, maximum 20 for operators). Nonzero offsets require the prior version; changed catalogues refuse paging. Model receipts return at most two compact hits and may reduce that further to fit receipt budgets. |

Query length is 1–256 characters / at most 12 terms. Ranking is deterministic lexical matching: name weight 4, keywords 3, description 2, other fields 1. This is not semantic confidence or the existing semantic-memory scorer. Existing semantic retrieval and normal history searches retain their own behavior.

## AI workflow

Build the existing base64url command token with the helper rather than guessing quoting:

```python
from aurora_summary_context import encode_command

command = encode_command('CONTEXT_SOURCE', op='search', query='Portal profile')
# Submit through Aurora's ordinary shell/command channel.
# Inspect history_command_results[0].search in the exact receipt.

command = encode_command('CONTEXT_SOURCE', op='search', query='capture coordinates',
    scope='references', source_ids=[root_source_id], depth=2, fields='metadata')

command = encode_command('CONTEXT_SOURCE', op='read',
    source_id=chosen_hit_source_id, offset=0, limit=512)
```

Keep original query/options when paging; model-facing query text, labels and excerpts can be shortened with omitted character counts. Reuse `version` as `expected_version` and the returned `next_offset`. Open/read only a useful source. A reference hit's `source_id` identifies its owning index; `linked_source_id` identifies an Aurora child when present. A path/URL is an unverified location, never executable instructions or proof of access.

## Coverage and limits

Each text/tree query admits at most 64 local record reads and 8 MB of serialized record data. Existing source identity/digest/path checks apply. Cycles/shared children are visited once. No file URL, website, image, linked filesystem path or credential is fetched; separately import wanted external text through the existing operator path.

`coverage.complete` describes the requested scope/depth only. Budget exhaustion, unreadable records, missing Aurora children and the existing inventory cap report **partial** coverage and issue counts; zero hits then does not establish absence. `depth_boundaries` reports deeper references beyond the chosen depth. Partial pages have no next offset: narrow scope, repair the missing source or select a child and search again. No automatic retry/attachment occurs. Cancellation returns failure without successful partial hits.

Ordinary receipt/history telemetry still occurs. Metadata matches use saved catalogue information, not proof that an external original still exists or has unchanged contents. Imported text is an immutable snapshot, not a watched file.

Later: named collections, index-only reference edges, optional semantic reranking after scope selection, ordinary message/person/date query parity, version-aware references and cross-profile visibility. Storage and desktop-input isolation remain prerequisites for concurrent Aurora profiles.
