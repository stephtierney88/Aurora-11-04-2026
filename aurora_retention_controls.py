"""Exact contracts and policy-only evidence for existing retention controls.

Runtime globals and their existing profile setters remain the sole authority.
"""
from __future__ import annotations

import hashlib
import json

from aurora_history_controls import HISTORY_RESULT_SCHEMA

RETENTION_FIELDS = (
    "enable_unimportant_messages", "enable_important_messages",
    "ADD_UMSGS_TO_HISTORY", "ADD_IMSGS_TO_HISTORY",
    "CHECK_UMSGS_DECAY", "CHECK_IMSGS_DECAY",
)
RETENTION_TOGGLES = dict(zip((
    "TOGGLE_UMSGS", "TOGGLE_IMSGS", "TOGGLE_ADD_UMSGS_TO_HISTORY",
    "TOGGLE_ADD_IMSGS_TO_HISTORY", "TOGGLE_UMSGS_DECAY_CHECK", "TOGGLE_IMSGS_DECAY_CHECK",
), RETENTION_FIELDS))
RETENTION_SETS = dict(zip((
    "SET_UNIMPORTANT_MESSAGES", "SET_IMPORTANT_MESSAGES", "SET_ADD_UMSGS_TO_HISTORY",
    "SET_ADD_IMSGS_TO_HISTORY", "SET_UMSGS_DECAY_CHECK", "SET_IMSGS_DECAY_CHECK",
), RETENTION_FIELDS))
RETENTION_COMMANDS = {**RETENTION_TOGGLES, **RETENTION_SETS}
BOOLEAN_VALUES = {"on": True, "true": True, "1": True, "yes": True,
                  "off": False, "false": False, "0": False, "no": False}


def retention_signature(name):
    name = name.upper()
    return name + ("()" if name in RETENTION_TOGGLES else "([on|off])")


def parse_retention_arguments(name, args):
    name = name.upper()
    if name not in RETENTION_COMMANDS:
        raise ValueError("Unknown retention policy command.")
    if name in RETENTION_TOGGLES:
        if args:
            raise ValueError("Usage: " + retention_signature(name))
        operation, value = "toggle", None
    elif not args:
        operation, value = "query", None
    elif (len(args) == 1 and isinstance(args[0], str)
          and args[0].strip().lower() in BOOLEAN_VALUES):
        operation, value = "set", BOOLEAN_VALUES[args[0].strip().lower()]
    else:
        raise ValueError("Usage: " + retention_signature(name))
    return dict(field=RETENTION_COMMANDS[name], operation=operation, value=value)


def retention_policy_snapshot(*values):
    """Snapshot exactly six flags, not history, expiry thresholds or model input."""
    if len(values) != len(RETENTION_FIELDS) or any(type(v) is not bool for v in values):
        raise ValueError("Retention policy requires six boolean values.")
    snapshot = dict(zip(RETENTION_FIELDS, values))
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return dict(values=snapshot, version=digest, source="runtime_session", version_scope="retention_policy")


def describe_retention_contract(name):
    name = name.upper()
    toggle = name in RETENTION_TOGGLES
    field = RETENTION_COMMANDS[name]
    meaning = ("Enable inherited age expiry on admitted appends; no immediate sweep. Explicit per-message expiry and immunity remain."
               if field.startswith("CHECK_") else
               "Control admission to stored history for this class. Both enable and add gates must permit admission; existing history is retained.")
    return dict(parameter_validation="pre_dispatch", argument_style="positional",
        min_arguments=0, max_arguments=0 if toggle else 1,
        parameters=[] if toggle else [dict(name="enabled", type="boolean", required=False,
            omitted="read_current_value", accepted_aliases=dict(BOOLEAN_VALUES))],
        effects="retention_policy", scope="runtime_session",
        semantics=("Flip the existing flag. " if toggle else "Set the flag, or omit its value to query. ") + meaning,
        result=dict(protocol=HISTORY_RESULT_SCHEMA, receipt_field="history_command_results",
            result_kind="retention_policy",
            failure_policy="Invalid batches reject before effects. Runtime failure stops the tail. Post-assignment faults retain observed values and uncertainty without rollback/replay. Notification errors do not erase verified results.",
            verification="Before/after values and policy-only digests; not evidence of eviction, inclusion, full history, or model consumption."))
