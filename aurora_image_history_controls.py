"""Exact contracts for existing image-pool and latest-image policy commands.

No configuration store lives here. Runtime commands and saved profiles continue
to use the existing setters; policy receipts share the history-result channel.
"""
from __future__ import annotations

import copy
import hashlib
import json

from aurora_history_controls import HISTORY_RESULT_SCHEMA

IMAGE_HISTORY_COMMANDS = {
    "SET_MAX_IMAGES_IN_HISTORY": "max_images_in_history",
    "SET_HIGH_DETAIL": "high_detail",
    "SET_LATEST_IMAGE_DETAIL": "latest_image_detail",
    "TOGGLE_LATEST_IMAGE_DETAIL": "latest_image_detail",
}
SIGNATURES = {
    "SET_MAX_IMAGES_IN_HISTORY": "SET_MAX_IMAGES_IN_HISTORY(nonnegative_integer)",
    "SET_HIGH_DETAIL": "SET_HIGH_DETAIL(signed_integer|true|all|t|a)",
    "SET_LATEST_IMAGE_DETAIL": "SET_LATEST_IMAGE_DETAIL(low|high|auto|original)",
    "TOGGLE_LATEST_IMAGE_DETAIL": "TOGGLE_LATEST_IMAGE_DETAIL()",
}
SEMANTICS = {
    "SET_MAX_IMAGES_IN_HISTORY": "Set retained image-pool capacity. Zero retains no evictable images at the next history update; this command does not immediately evict. Explicit eviction protection remains.",
    "SET_HIGH_DETAIL": "Set retained-pool high detail: positive selects recent images, negative selects oldest, zero none; true/all/t/a selects all. Sticky and recent-image overrides remain.",
    "SET_LATEST_IMAGE_DETAIL": "Set detail for the latest attached image, independently of global detail and the retained pool. Preserve low/high/auto/original and existing model-specific fallback.",
    "TOGGLE_LATEST_IMAGE_DETAIL": "Toggle latest detail: low becomes high; high/auto/original become low. No arguments or implicit query.",
}


def parse_image_history_arguments(name, args):
    """Validate every argument without changing permissive legacy batch framing."""
    name = name.upper()
    if name not in IMAGE_HISTORY_COMMANDS:
        raise ValueError("Unknown image-history policy command.")
    toggle = name == "TOGGLE_LATEST_IMAGE_DETAIL"
    if len(args) != (0 if toggle else 1):
        raise ValueError("Usage: " + SIGNATURES[name])
    if toggle:
        return {"field": IMAGE_HISTORY_COMMANDS[name], "operation": "toggle", "value": None}
    if not isinstance(args[0], str):
        raise ValueError(name + " requires a text argument from the command parser.")
    value = args[0].strip().lower()
    if name == "SET_LATEST_IMAGE_DETAIL":
        if value not in {"low", "high", "auto", "original"}:
            raise ValueError("Usage: " + SIGNATURES[name])
    elif name == "SET_HIGH_DETAIL" and value in {"true", "all", "t", "a"}:
        pass
    else:
        try:
            value = int(value)
        except ValueError as error:
            raise ValueError("Usage: " + SIGNATURES[name]) from error
        if name == "SET_MAX_IMAGES_IN_HISTORY" and value < 0:
            raise ValueError("Image capacity must be nonnegative; zero retains no evictable pool images.")
    return {"field": IMAGE_HISTORY_COMMANDS[name], "operation": "set", "value": value}


def image_history_policy_snapshot(max_images, high_detail, latest_detail):
    """Detached policy-only evidence; its digest is not a chat-history version."""
    values = copy.deepcopy(dict(max_images_in_history=max_images,
                                high_detail=high_detail, latest_image_detail=latest_detail))
    digest = hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False,
                                      separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return dict(values=values, version=digest, source="runtime_session", version_scope="image_history_policy")


def describe_image_history_contract(name):
    name = name.upper()
    toggle = name == "TOGGLE_LATEST_IMAGE_DETAIL"
    parameter = {"name": "value", "required": True, "type": "integer"}
    if name == "SET_MAX_IMAGES_IN_HISTORY":
        parameter["minimum"] = 0
    elif name == "SET_HIGH_DETAIL":
        parameter.update(type=["integer", "string"], string_values=["true", "all", "t", "a"])
    else:
        parameter.update(type="string", enum=["low", "high", "auto", "original"])
    return dict(parameter_validation="pre_dispatch", argument_style="positional",
        min_arguments=0 if toggle else 1, max_arguments=0 if toggle else 1,
        parameters=[] if toggle else [parameter], effects="image_history_policy",
        scope="runtime_session", semantics=SEMANTICS[name],
        result=dict(protocol=HISTORY_RESULT_SCHEMA, receipt_field="history_command_results",
            result_kind="image_history_policy",
            failure_policy="Invalid batches reject before effects. Runtime failure stops the tail. Post-mutation faults retain observed values and uncertainty; no automatic rollback or replay.",
            verification="Before/after policy values and policy-only digests; not evidence of eviction, image delivery, model consumption or a whole-history snapshot."))
