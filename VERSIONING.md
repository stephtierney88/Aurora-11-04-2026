# Aurora release identity

Current release: **Aurora 2 · Preview 442 · December 30, 2026**.
Immutable annotated Git tag: **`preview-2026.12.30-r442`**.

Release dates use America/Los_Angeles; the build also records UTC time. The family is `aurora2`, the channel is `preview`, and the serial is a monotonically increasing implementation/release identifier. Branches use `codex/<purpose>`; Git ancestry records lineage without embedding branch ancestry in long names. A preview serial is not a claim of semantic-version compatibility or production readiness.

`aurora_control_plane.release_info()` supplies the Control Panel title and runtime export identity. Public `SNAPSHOT.json` records the same identity, source revision and SHA-256 of every exported file except the manifest itself. The release commit supplies the immutable Git identity; inserting its own hash into its contents would be circular.

Private development and public snapshots have separate Git histories. Each release tag points to the corresponding commit in its own repository. Public source is explicitly selected and sanitized; private ancestry, credentials, runtime state, recordings and captures never belong in the public export. A private publication record links source commit, public commit, tag and manifest digest. Tags are not moved: corrections receive a new serial/tag.

Settings schema: `aurora_settings_registry_v1`. Recovery reads v1 and v2 stores. Deliberate verified archive activation produces `aurora_input_recovery_v3`. Keep the original and all linked segments together. The [upgrade guide](UPGRADING.md) describes the required restart settings and how to retain duplicate protection.
