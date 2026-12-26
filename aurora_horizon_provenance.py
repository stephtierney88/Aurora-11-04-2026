"""Validated caller-supplied horizon write evidence; never infer older origins.

Runtime recording is optional; callers explicitly supply known write evidence.
Creation, last content write and last mutation are distinct; none proves freshness.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone

EVIDENCE_FIELDS = frozenset({"kind", "actor", "operation", "recorded_at", "source_id", "source_version"})
PROVENANCE_FIELDS = frozenset({"origin", "last_content_write", "last_mutation"})


def validate_write_evidence(value, *, operations=None):
    """Return an independent validated event, rejecting partial/ambiguous data."""
    if not isinstance(value, dict) or set(value) != EVIDENCE_FIELDS:
        raise ValueError("Invalid horizon write evidence fields.")
    kind, operation = value["kind"], value["operation"]
    if kind not in ("explicit", "hierarchy") or operation not in ("replace", "append", "edit", "link", "hierarchy_sync"):
        raise ValueError("Unknown horizon write kind or operation.")
    if (kind == "hierarchy") != (operation == "hierarchy_sync"):
        raise ValueError("Horizon writer kind and operation disagree.")
    if operations is not None and operation not in operations:
        raise ValueError("Horizon evidence does not describe this operation.")
    for field in ("actor", "source_id", "source_version"):
        text = value[field]
        if text is not None and (not isinstance(text, str) or not text.strip() or len(text) > 512 or "\x00" in text):
            raise ValueError("Horizon evidence identifiers must be bounded nonempty text or null.")
    if value["source_version"] is not None and value["source_id"] is None:
        raise ValueError("A horizon source version requires its source identity.")
    stamp = value["recorded_at"]
    if not isinstance(stamp, str) or len(stamp) > 40 or "T" not in stamp:
        raise ValueError("Horizon evidence requires an explicit UTC recorded_at timestamp.")
    try:
        instant = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Invalid horizon evidence timestamp.") from None
    if instant.tzinfo is None or instant.utcoffset().total_seconds() != 0:
        raise ValueError("Horizon evidence recorded_at must use UTC.")
    return copy.deepcopy(value)


def make_write_evidence(kind, operation, *, actor=None, source_id=None, source_version=None, recorded_at=None):
    """Explicit caller opt-in; clock time describes recording, not the source event."""
    return validate_write_evidence({"kind": kind, "actor": actor, "operation": operation,
                                   "recorded_at": recorded_at if recorded_at is not None else datetime.now(timezone.utc).isoformat(),
                                   "source_id": source_id, "source_version": source_version})


def validate_provenance(value):
    """Unknown is null; last linkage changes cannot impersonate content edits."""
    if not isinstance(value, dict) or set(value) != PROVENANCE_FIELDS:
        raise ValueError("Invalid horizon provenance fields.")
    for name, event in value.items():
        if event is not None:
            operations = {"replace", "append", "hierarchy_sync"} if name == "origin" else (
                {"replace", "append", "hierarchy_sync", "edit"} if name == "last_content_write" else None)
            validate_write_evidence(event, operations=operations)
    return copy.deepcopy(value)


def updated_provenance(previous, evidence, *, content_changed, created=False):
    """Retain creation evidence; unrecorded mutations clear only affected claims."""
    result = validate_provenance(previous) if previous is not None else dict.fromkeys(PROVENANCE_FIELDS)
    event = validate_write_evidence(evidence) if evidence is not None else None
    if created:
        result["origin"] = copy.deepcopy(event)
    if content_changed:
        result["last_content_write"] = copy.deepcopy(event)
    result["last_mutation"] = copy.deepcopy(event)
    return validate_provenance(result)
