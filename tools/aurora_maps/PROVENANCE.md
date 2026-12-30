# Aurora reference generator provenance

The runtime/UI AST mapper was brought into this repository on September 5, 2026
from the user-maintained `aurora2-program-map-deep/scripts/generate_maps.py` skill.
Its original SHA-256 was
`57bf98bd07419f1bf6a8e7026069d178f1013d7737eb83911f3f1700c4ba47ab`.

The repository now owns its checkout-relative configuration, portable skeleton
paths, command-binding extraction, validation and publication. The former
skill's catalog generator is superseded by `aurora_command_catalog.py`, which
uses the actual runtime and desktop dispatch tables rather than treating help
headings as callable commands.

Use `tools/generate_aurora_references.py` for generation or `--check` for a
non-publishing verification. Curated lite/deep maps live in
`aurora_reference_maps`; reference packs are authored in `docs/reference-packs`.
Installed skill references are optional exports, not generator inputs.

Version 1.2 reads the runtime syntax tree once per generation. The mapper and
catalog use that same tree. A changed runtime digest during extraction stops
publication. Named-definition discovery visits statement containers including
exception handlers and match cases. The separate per-scope call walk and
independent coverage audit still examine expression bodies.

Run the driver from the checkout being maintained. The root PowerShell wrapper
honors `AURORA_PYTHON`; `-Force` regenerates, `-Check` compares staged output without
publishing or changing generated-file timestamps, and `-SyncSkills` explicitly
exports to existing installed skill reference directories. `-Watch` is opt-in;
stop an owned watcher when the editing task ends.

Generation validates every required input before publishing, rejects duplicate
dispatch bindings, uses normalized content hashes and publishes the manifest last.
An interrupted publication is detected by the next check. The stdlib-only driver
is tested under isolated Python in a moved checkout with spaces and no installed
Codex skill tree. That proof does not cover a clean install of Aurora's runtime
dependencies. Function skeleton effect hints are navigation aids; only explicit
reviewed command contracts establish parameter/effect coverage.

Publication creates a short-lived sibling file in the destination directory, then
atomically replaces the target. Do not move private staging files directly into
the published tree: their Windows ACL can deny the normal user access when the
generator runs as a sandbox account. September 5 cross-account verification found
and repaired 14 such outputs without changing their contents; publication now
inherits destination-directory access rules.

Implementation370 audits representation as well as freshness. Recursive lexical
collection includes nested/conditional definitions; body-scoped return/call hints
exclude nested bodies, preserve receivers and expose unresolved targets. This is
not a dynamic call graph: inheritance, aliases, callbacks, decorators/defaults and
cross-module execution order require source review. Signature abbreviation is marked.

The original full skeletons remain compatible search views. `navigation.py` derives
a family/module index and at-most32 KiB JSONL pages, with hashes and bounded lookup.
Curated workflow maps explain owners and evidence; generated prefix families alone
do not establish them. All derived files join the manifest/check/publication path.
Only obsolete navigation outputs whose current bytes match the prior manifest are
retired; modified/unowned files are preserved. `audit_aurora_references.py --strict`
independently checks definition locations, omissions, duplicates and static root-local
import reachability. Neither structural coverage nor freshness certifies runtime safety.
