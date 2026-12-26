"""Explicit horizon/goal links; string lists remain the compatibility authority.

Callers serialize access with GOAL_LOCK. Bulk list changes invalidate that list's
links rather than guessing identity from text or position. Optional append publication
uses exact survivor ordinals through aurora_horizon_publication. Loading retains IDs,
but creates a new edit epoch so a pre-load command cannot silently apply.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid

from aurora_horizon_provenance import validate_write_evidence, validate_provenance, updated_provenance

HORIZON_FIELDS = {
    "immediate": "pinned_immediate_actions", "short": "pinned_short_term_actions",
    "medium": "mid_term_context", "long": "long_term_context",
}
IDENTITY_COMMANDS = frozenset({"SHOW_HORIZON_ENTRIES", "PREVIEW_HORIZON_REFRESH", "LINK_HORIZON_GOAL", "EDIT_HORIZON_ENTRY", "APPEND_HORIZON"})
IDENTITY_SCHEMA = "aurora_horizon_identity_v1"
PROVENANCE_IDENTITY_SCHEMA = "aurora_horizon_identity_v2"


def valid_uid(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def parse_identity_arguments(name, args):
    name, args = name.upper(), list(args)
    if any(not isinstance(value, str) or "\x00" in value for value in args):
        raise ValueError("Identity arguments must be text without NUL.")
    if name == 'APPEND_HORIZON':
        if (not 2 <= len(args) <= 3 or args[0].lower() not in HORIZON_FIELDS
                or (len(args) == 3 and re.fullmatch(r'[+-]?[0-9]+', args[2]) is None)):
            raise ValueError('Use APPEND_HORIZON(immediate|short|medium|long, "text; more text"[, integer_limit]).')
        return {'field': HORIZON_FIELDS[args[0].lower()], 'text': args[1],
                'limit': int(args[2]) if len(args) == 3 else None}
    if name in {"SHOW_HORIZON_ENTRIES", "PREVIEW_HORIZON_REFRESH"}:
        if len(args) > 3:
            raise ValueError("Use SHOW_HORIZON_ENTRIES([all|goals|immediate|short|medium|long[, offset, limit]]).")
        view = args[0].lower() if args else "all"
        offset, limit = int(args[1]) if len(args) > 1 else 0, int(args[2]) if len(args) > 2 else 50
        if view not in {"all", "goals", *HORIZON_FIELDS} or offset < 0 or not 1 <= limit <= 200:
            raise ValueError("Unknown view or page bounds; offset >= 0, limit 1..200.")
        if name == 'PREVIEW_HORIZON_REFRESH' and view == 'goals':
            raise ValueError('Preview supports all|immediate|short|medium|long, not goals.')
        return {"view": view, "offset": offset, "limit": limit}
    if name == "EDIT_HORIZON_ENTRY":
        if len(args) != 3 or not valid_uid(args[0]) or re.fullmatch(r"[0-9a-f]{64}", args[1]) is None or not args[2].strip():
            raise ValueError("Use EDIT_HORIZON_ENTRY(entry_id, entry_version, nonempty quoted text) from fresh SHOW_HORIZON_ENTRIES readbacks.")
        return {"entry_id": args[0], "expected_version": args[1], "text": args[2]}
    if name == "LINK_HORIZON_GOAL":
        if len(args) != 3 or not valid_uid(args[0]) or re.fullmatch(r"[0-9a-f]{64}", args[1]) is None:
            raise ValueError("Use LINK_HORIZON_GOAL(entry_id, entry_version, goal_uid|none) from fresh SHOW_HORIZON_ENTRIES readbacks.")
        target = None if args[2].lower() == "none" else args[2]
        if target is not None and not valid_uid(target):
            raise ValueError("Use the stable goal_uid from SHOW_HORIZON_ENTRIES(goals), not a numeric goal ID.")
        return {"entry_id": args[0], "expected_version": args[1], "goal_uid": target}
    raise ValueError("Unknown identity command.")


def describe_identity_contract(name):
    if name.upper() == 'APPEND_HORIZON':
        return {'parameter_validation': 'pre_dispatch', 'argument_style': 'positional',
                'min_arguments': 2, 'max_arguments': 3,
                'parameters': [{'name':'horizon','type':'string','required':True},
                               {'name':'text','type':'string','required':True},
                               {'name':'limit','type':'integer','required':False}],
                'effects': 'Append horizon notes through the selected identity policy; never execute plans',
                'semantics': 'Append semicolon-separated text, preserving existing normalization/first-winner dedupe. Optional limit uses legacy tail slicing: positive keeps last N, zero/omitted keeps all, negative drops first abs(N). goals.horizon_append selects legacy rebuild or preserved identities; recording separately controls new-entry attribution. Empty text may still normalize/dedupe/cap existing rows. UPDATE_* remains replacement. Result previews omit excess detail; SHOW_HORIZON_ENTRIES inspects exact retained rows.',
                'result': {'protocol':'aurora_memory_command_result_v1','receipt_field':'memory_command_results',
                           'failure_policy':'Invalid/cancelled preparation publishes nothing. Uncertain commit is not automatically replayed. SAVE_TASKS is separate.'}}
    if name.upper() == 'PREVIEW_HORIZON_REFRESH':
        return {'parameter_validation': 'pre_dispatch', 'argument_style': 'positional',
                'min_arguments': 0, 'max_arguments': 3,
                'parameters': [{'name': key, 'type': kind, 'required': False, 'default': default}
                    for key, kind, default in [('view','string','all'),('offset','integer',0),('limit','integer',50)]],
                'effects': 'Read-only horizon preservation comparison; never sync or apply',
                'semantics': 'Preview current-writer classes and capped incoming hierarchy; show keep/refresh counts, unknowns, overlap and cap pressure. No mutation, lazy identity creation or apply handle. Page up to 200 current/incoming rows; text previews max 1000 characters. Whole-source hashes and text equality do not establish per-task identity.',
                'result': {'protocol': 'aurora_memory_command_result_v1', 'receipt_field': 'memory_command_results',
                           'failure_policy': 'Invalid snapshot or cancellation fails without memory changes; no auto retry.'}}
    read = name.upper() == "SHOW_HORIZON_ENTRIES"
    edit = name.upper() == "EDIT_HORIZON_ENTRY"
    return {"parameter_validation": "pre_dispatch", "argument_style": "positional",
            "min_arguments": 0 if read else 3, "max_arguments": 3,
            "parameters": ([{"name": "view", "type": "string", "required": False, "default": "all"},
                            {"name": "offset", "type": "integer", "required": False, "default": 0},
                            {"name": "limit", "type": "integer", "required": False, "default": 50}] if read else
                           [{"name": key, "type": "string", "required": True} for key in ("entry_id", "entry_version", "text" if edit else "goal_uid_or_none")]),
            "effects": "Inspect memory identity" if read else "Edit one horizon entry, preserving explicit links and neighbors; no execution" if edit else "Link or unlink an existing horizon entry; never execute or complete a goal",
            "semantics": ("Inspect bounded entries or goals with stable IDs. Lazily creates metadata; does not change list text. Views: all, goals, immediate, short, medium, long; limit 1..200." if read else
                          "Replace exactly one existing entry's text using fresh entry/version. Preserve its ID, explicit goal link, position and neighbors; change increments revision. Quote commas; semicolons inside quoted text stay literal. Empty text, stale or reloaded tokens reject. No automatic deletion, goal completion or dispatch. Legacy bulk replacement remains available." if edit else
                          "Use fresh entry/version and goal_uid readbacks. Reject stale tokens/missing targets. Bulk list replacement invalidates affected links; versioned saves retain links, legacy saves omit them."),
            "result": {"protocol": "aurora_memory_command_result_v1", "receipt_field": "memory_command_results",
                       "failure_policy": "Syntax validated before batch effects; stale identity fails without mutation and stops the tail. No automatic retry."}}


class HorizonIdentityLedger:
    def __init__(self, stores, saved=None):
        self.epoch = uuid.uuid4().hex
        self.schema = IDENTITY_SCHEMA
        self.rows = {field: [] for field in HORIZON_FIELDS.values()}
        if saved is not None:
            self.rows = self.validate_saved(saved, stores)
            self.schema = saved["schema_version"]
        self.sync(stores)

    @staticmethod
    def validate_saved(saved, stores):
        if not isinstance(saved, dict) or set(saved) != {"schema_version", "rows"} or saved["schema_version"] not in (IDENTITY_SCHEMA, PROVENANCE_IDENTITY_SCHEMA):
            raise ValueError("Invalid horizon identity metadata.")
        rows = saved["rows"]
        if not isinstance(rows, dict) or set(rows) != set(HORIZON_FIELDS.values()):
            raise ValueError("Horizon identity fields do not match stores.")
        seen = set()
        for field, entries in rows.items():
            if not isinstance(entries, list) or len(entries) != len(stores[field]):
                raise ValueError("Horizon identity list length mismatch.")
            for entry, text in zip(entries, stores[field]):
                fields = {"entry_id", "text", "revision", "goal_uid"}
                allowed = (fields, fields | {"provenance"}) if saved["schema_version"] == PROVENANCE_IDENTITY_SCHEMA else (fields,)
                if not isinstance(entry, dict) or set(entry) not in allowed:
                    raise ValueError("Invalid horizon identity entry fields.")
                if "provenance" in entry:
                    validate_provenance(entry["provenance"])
                if not valid_uid(entry["entry_id"]) or entry["entry_id"] in seen:
                    raise ValueError("Horizon entry IDs must be unique.")
                seen.add(entry["entry_id"])
                if entry["text"] != text or type(entry["revision"]) is not int or entry["revision"] < 1:
                    raise ValueError("Horizon entry text/revision mismatch.")
                if entry["goal_uid"] is not None and not valid_uid(entry["goal_uid"]):
                    raise ValueError("Invalid linked goal UID.")
        return copy.deepcopy(rows)

    def sync(self, stores, *, evidence_by_field=None):
        """Reconcile bulk replacements; evidence is scoped to known whole-list writers.

        No evidence is the old path. Append/reorder inference is deliberately absent.
        Validate/prepare all rows before publishing any metadata changes.
        """
        evidence_by_field = {} if evidence_by_field is None else evidence_by_field
        if not isinstance(evidence_by_field, dict) or set(evidence_by_field) - set(HORIZON_FIELDS.values()):
            raise ValueError("Unknown horizon evidence field.")
        evidence = {field: validate_write_evidence(event, operations={"replace", "hierarchy_sync"})
                    for field, event in evidence_by_field.items()}
        invalidated = []
        replacement = dict(self.rows)
        schema = self.schema
        for field in HORIZON_FIELDS.values():
            values = stores[field]
            if [row["text"] for row in self.rows[field]] != values:
                invalidated.append(field)
                replacement[field] = [{"entry_id": uuid.uuid4().hex, "text": copy.deepcopy(text),
                                       "revision": 1, "goal_uid": None} for text in values]
                if field in evidence and replacement[field]:
                    for row in replacement[field]:
                        row["provenance"] = updated_provenance(None, evidence[field], content_changed=True, created=True)
                    schema = PROVENANCE_IDENTITY_SCHEMA
        self.rows, self.schema = replacement, schema
        return invalidated

    def export(self):
        return {"schema_version": self.schema, "rows": copy.deepcopy(self.rows)}

    def replace_stores(self, stores, replacements, *, evidence_by_field=None, check_cancel=None):
        """Prepare text and identity together, then publish under the caller's lock.

        Built-in lists retain their object identities. No inference for retained
        append/reorder content: callers omit evidence for those operations.
        This is in-memory publication, not a durable transaction or a merge.
        """
        if not isinstance(replacements, dict) or set(replacements) - set(HORIZON_FIELDS.values()):
            raise ValueError("Unknown horizon replacement field.")
        if any(type(stores[field]) is not list for field in HORIZON_FIELDS.values()):
            raise ValueError("Horizon stores must be built-in lists.")
        if any(type(values) is not list or any(not isinstance(text, str) for text in values)
               for values in replacements.values()):
            raise ValueError("Horizon replacements must be lists of text.")
        evidence_by_field = {} if evidence_by_field is None else evidence_by_field
        if not isinstance(evidence_by_field, dict) or set(evidence_by_field) - set(replacements):
            raise ValueError("Evidence must refer to a replaced horizon store.")
        if check_cancel is not None:
            check_cancel()
        prepared = {field: list(values) for field, values in replacements.items()}
        candidate = copy.copy(self)
        # Reconcile previously unobserved writes without attributing them, even
        # when this replacement happens to restore an older identical list.
        candidate.sync(stores)
        invalidated = candidate.sync(dict(stores, **prepared), evidence_by_field=evidence_by_field)
        if check_cancel is not None:
            check_cancel()
        for field, values in prepared.items():
            stores[field][:] = values
        self.rows, self.schema = candidate.rows, candidate.schema
        return invalidated

    def version(self, row):
        return hashlib.sha256(json.dumps([self.epoch, row], sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def inspect(self, goals, view="all", offset=0, limit=50):
        by_uid = {goal["uid"]: goal for goal in goals}
        if view == "goals":
            rows = [dict(goal, goal_uid=goal["uid"]) for goal in goals]
        else:
            rows = []
            for horizon, field in HORIZON_FIELDS.items():
                if view not in {"all", horizon}:
                    continue
                for row in self.rows[field]:
                    target = by_uid.get(row["goal_uid"])
                    rows.append(dict(copy.deepcopy(row), horizon=horizon, version=self.version(row),
                                     link_state="unlinked" if row["goal_uid"] is None else "resolved" if target else "missing",
                                     goal=copy.deepcopy(target)))
        return {"view": view, "total": len(rows), "offset": offset, "limit": limit,
                "omitted_before": min(offset, len(rows)), "omitted_after": max(0, len(rows)-offset-limit),
                "entries": rows[offset:offset+limit]}

    def link(self, entry_id, expected_version, goal_uid, goals, *, evidence=None):
        evidence = validate_write_evidence(evidence, operations={"link"}) if evidence is not None else None
        row = next((row for entries in self.rows.values() for row in entries if row["entry_id"] == entry_id), None)
        if row is None or self.version(row) != expected_version:
            raise ValueError("Horizon entry changed or was reloaded; inspect again before linking.")
        if goal_uid is not None and not any(goal["uid"] == goal_uid for goal in goals):
            raise ValueError("Linked goal no longer exists; inspect goals again.")
        before = dict(copy.deepcopy(row), version=self.version(row))
        changed = row["goal_uid"] != goal_uid
        if changed:
            provenance = (updated_provenance(row.get("provenance"), evidence, content_changed=False)
                          if evidence is not None or "provenance" in row else None)
            row["goal_uid"] = goal_uid
            row["revision"] += 1
            if provenance is not None:
                row["provenance"] = provenance
                self.schema = PROVENANCE_IDENTITY_SCHEMA
        return {"changed": changed, "before": before, "after": dict(copy.deepcopy(row), version=self.version(row))}

    def edit(self, stores, entry_id, expected_version, text, *, evidence=None):
        """Edit one exact entry under the caller's GOAL_LOCK; keep links explicit."""
        options = parse_identity_arguments("EDIT_HORIZON_ENTRY", [entry_id, expected_version, text])
        evidence = validate_write_evidence(evidence, operations={"edit"}) if evidence is not None else None
        for field, entries in self.rows.items():
            for index, row in enumerate(entries):
                if row["entry_id"] != options["entry_id"]:
                    continue
                if self.version(row) != expected_version or [item["text"] for item in entries] != stores[field]:
                    raise ValueError("Horizon entry changed or was reloaded; inspect again before editing.")
                before = dict(copy.deepcopy(row), version=self.version(row))
                changed = row["text"] != text
                replacement = dict(row, text=text, revision=row["revision"] + int(changed))
                if changed and (evidence is not None or "provenance" in row):
                    replacement["provenance"] = updated_provenance(row.get("provenance"), evidence, content_changed=True)
                after = dict(copy.deepcopy(replacement), version=self.version(replacement))
                # Prepare every result before committing the two plain list writes.
                result = {"changed": changed, "field": field, "index": index,
                          "before": before, "after": after, "goal_link_preserved": True}
                if changed:
                    stores[field][index] = text
                    entries[index] = replacement
                    if "provenance" in replacement:
                        self.schema = PROVENANCE_IDENTITY_SCHEMA
                return result
        raise ValueError("Horizon entry changed or was reloaded; inspect again before editing.")

    def project(self, field, goals):
        horizon = next(key for key, value in HORIZON_FIELDS.items() if value == field)
        rows = self.inspect(goals, horizon, limit=len(self.rows[field]))["entries"]
        result = []
        for row in rows:
            target = row["goal"]
            label = ("unlinked" if row["link_state"] == "unlinked" else "linked goal missing; review retained plan" if target is None else
                     f"goal ID {target['id']}: {target['status']}; declared status, not outcome verification")
            result.append(f"{row['text']} [entry {row['entry_id']}; {label}]")
        return result
