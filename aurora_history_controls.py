"""Local history command contracts, pure selection and collision-safe text export.

Provider continuation and runtime locks remain runtime-owned. Exports are readable
text with image previews, preserving the existing SAVECH format, not restorable
conversation checkpoints.
"""
from __future__ import annotations

import copy
import datetime
import hashlib
import json
import locale
import math
import os
import random
import re
from decimal import Decimal
from pathlib import Path
from contextlib import contextmanager
from contextvars import ContextVar

_HISTORY_ACTOR = ContextVar("aurora_history_actor", default="unknown")


def history_entry_age_seconds(entry, now=None):
    """Use timezone-bearing timestamps when available; unknown is not expired."""
    def parse(value):
        if isinstance(value, datetime.datetime):
            return value
        try:
            return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    timestamp = parse(entry.get("timestamp_iso")) or parse(entry.get("timestamp"))
    current = parse(now) if now is not None else datetime.datetime.now().astimezone()
    if timestamp is None or current is None:
        return None
    # Legacy naive timestamps used the machine's local clock. Normalize both
    # sides so an ISO offset cannot silently disable retention checks.
    try:
        return max(0.0, (current.astimezone(datetime.timezone.utc) - timestamp.astimezone(datetime.timezone.utc)).total_seconds())
    except (ValueError, OSError, OverflowError):
        return None


def current_history_actor():
    return _HISTORY_ACTOR.get()


@contextmanager
def history_actor_scope(actor):
    marker = _HISTORY_ACTOR.set(str(actor or "unknown"))
    try:
        yield
    finally:
        _HISTORY_ACTOR.reset(marker)


HISTORY_RESULT_SCHEMA = "aurora_history_command_result_v1"
HISTORY_COMMANDS = {
    "INIT": "replace_init", "PIN": "pin", "CLEAR%": "clear_percentage",
    "CLEAR_NOPIN%": "clear_unprotected_percentage", "CLEAR": "clear_unprotected",
    "CLEAR_NONPIN": "clear_unprotected", "CLEAR_INIT": "clear_init", "CLEAR_PIN": "clear_pin",
    "CLEAR_HANDOFF": "clear_handoff", "EDIT_MSGS": "edit", "DELETE_MSG": "delete",
    "SAVECH": "save", "DHISTORY": "show", "UPDATE_MESSAGE": "update_message",
    "RETRIEVE_HANDOFF": "load_handoff", "CHECK_PREVIOUS_HANDOFF": "load_handoff",
    "SET_MESSAGE_POLICY": "message_policy", "SHOW_MESSAGE_POLICY": "show_policy",
}
PROTECTED_EXEMPTIONS = {"Pinned", "Init", "Handoff"}
_LEGACY_PREFIXES = (("Pinned Init summary", "Init"), ("Pinned Handoff context", "Handoff"), ("Exemption", "Pinned"))


def history_text(entry):
    content = entry.get("content", {})
    return str(content.get("text", "")) if isinstance(content, dict) else str(content or "")


def history_exemption(entry):
    explicit = entry.get("Exemption", "None")
    if entry.get("pin_state_explicit"):
        return explicit or "None"
    if explicit not in {None, "", "None"}:
        return explicit
    text = re.sub(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]\s*", "", history_text(entry))
    return next((kind for prefix, kind in _LEGACY_PREFIXES if text.startswith(prefix)), "None")


def prompt_history_entry(entry):
    """Project legacy text without rewriting retained records or inventing dates."""
    if isinstance(entry.get("content"), str):
        return dict(entry, content={"type": "text", "text": entry["content"]},
                    Exemption=history_exemption(entry))
    return entry


def read_handoff_source(path):
    """Read exact source bytes; new UTF-8 files and host-encoded legacy files work."""
    path = Path(path).resolve()
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        raw = source.read()
        after = os.fstat(source.fileno())
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or len(raw) != after.st_size:
        raise ValueError("Handoff file changed while reading; retry explicitly.")
    encoding = "utf-8-sig"
    try:
        decoded = raw.decode(encoding)
    except UnicodeDecodeError:
        encoding = locale.getpreferredencoding(False)
        decoded = raw.decode(encoding)  # Strict: never silently replace source text.
    # Match text-mode universal newlines and boundary trimming from the old loader.
    text = decoded.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise ValueError("Handoff file is empty; no context was loaded.")
    return text, {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
                  "size_bytes": len(raw), "mtime_ns": after.st_mtime_ns, "encoding": encoding}


def handoff_duplicate(entries, text):
    """Keep legacy prefix suppression, including timestamped canonical imports."""
    prefix = "Pinned Handoff context: " + text
    for index, entry in enumerate(entries):
        candidate = re.sub(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]\s*", "", history_text(entry))
        if candidate.startswith(prefix):
            return index
    return None


def parse_history_arguments(name, args):
    name = name.upper()
    operation = HISTORY_COMMANDS[name]
    args = list(args)
    if any(not isinstance(arg, str) for arg in args):
        raise ValueError(f"{name} arguments must be strings.")
    if operation in {'message_policy','show_policy'}:
        expected=3 if operation=='message_policy' else 1
        if len(args)!=expected or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}',args[0]):
            raise ValueError(name+' requires a message ID'+(', revision and policy JSON (plain object or base64url).' if expected==3 else '.'))
        result=dict(operation=operation,message_id=args[0])
        if expected==3:
            from aurora_message_policy import decode_policy
            if not re.fullmatch('[0-9a-f]{64}',args[1]):raise ValueError('Use the current message revision.')
            result.update(revision=args[1],policy=decode_policy(args[2]))
        return result
    if operation == "load_handoff":
        maximum = 0 if name == "CHECK_PREVIOUS_HANDOFF" else 1
        if len(args) > maximum or (args and (not args[0].strip() or "\x00" in args[0])):
            raise ValueError(f"{name} takes " + ("no arguments." if not maximum else "one optional non-empty filename."))
        return {"operation": operation, "file_name": args[0].strip() if args else None}
    if operation in {"replace_init", "pin"}:
        text = " ".join(args).strip()
        if not text:
            raise ValueError(f"{name} requires non-empty text.")
        return {"operation": operation, "text": text}
    if operation in {"clear_percentage", "clear_unprotected_percentage"}:
        maximum = 2 if operation == "clear_unprotected_percentage" else 1
        if not 1 <= len(args) <= maximum:
            raise ValueError(f"{name} requires a percentage" + (" and optional random|oldest|newest selection." if maximum == 2 else "."))
        try:
            percentage = float(args[0])
        except ValueError:
            raise ValueError(f"{name} percentage must be finite and between 0 and 100.") from None
        if not math.isfinite(percentage) or not 0 <= percentage <= 100:
            raise ValueError(f"{name} percentage must be finite and between 0 and 100.")
        selection = args[1].strip().lower() if len(args) > 1 else "random"
        if selection not in {"random", "oldest", "newest"}:
            raise ValueError("Selection must be random, oldest or newest.")
        return {"operation": operation, "percentage": percentage, "selection": selection}
    if operation == "edit":
        if not args or len(args) % 2 or any(not value.strip() for value in args[::2]):
            raise ValueError("EDIT_MSGS requires complete timestamp, text pairs; text may be empty.")
        return {"operation": operation, "edits": list(zip(args[::2], args[1::2]))}
    if operation == "update_message":
        if len(args) != 4 or not args[0].strip() or not re.fullmatch(r"[0-9a-f]{64}", args[1]) or args[3].lower() not in {"on", "off", "keep"}:
            raise ValueError("UPDATE_MESSAGE requires message_id, revision, JSON-encoded text as base64url, on|off|keep. Read the ID/revision from the current conversation snapshot.")
        import base64
        try:
            text = json.loads(base64.b64decode(args[2].encode("ascii"), altchars=b"-_", validate=True).decode("utf-8"))
        except (ValueError, UnicodeError):
            raise ValueError("UPDATE_MESSAGE text must be a base64url-encoded JSON string.") from None
        if not isinstance(text, str) or len(text) > 100_000:
            raise ValueError("UPDATE_MESSAGE text must be a string of at most 100,000 characters.")
        return {"operation": operation, "message_id": args[0], "revision": args[1], "text": text, "pin": args[3].lower()}
    if operation == "delete":
        if len(args) != 1 or not args[0].strip():
            raise ValueError("DELETE_MSG requires exactly one timestamp.")
        return {"operation": operation, "timestamp": args[0]}
    if operation == "save":
        if len(args) > 1 or (args and (not args[0].strip() or "\x00" in args[0])):
            raise ValueError("SAVECH takes one optional non-empty filename prefix.")
        return {"operation": operation, "path_prefix": args[0] if args else "chat_history"}
    if args:
        raise ValueError(f"{name} takes no arguments.")
    return {"operation": operation}


def history_version(entries):
    return hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def message_revision(entry):
    """Content/identity revision; unrelated appends do not invalidate an open editor."""
    return history_version([{key: entry.get(key) for key in
        ("message_id", "content", "Exemption", "pin_state_explicit", "edited_by", "edited_at", "context_policy", "policy_modified_at", "policy_modified_by")}])


def build_update_message_command(row, text, pin="keep"):
    import base64
    payload = base64.urlsafe_b64encode(json.dumps(text, ensure_ascii=False).encode("utf-8")).decode("ascii")
    identifier, revision = row.get("message_id", ""), row.get("revision", "")
    if not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise ValueError("Only live messages with runtime IDs can be edited.")
    args = [identifier, revision, payload, pin]
    parse_history_arguments("UPDATE_MESSAGE", args)
    return "UPDATE_MESSAGE(" + ",".join(args) + ")"


def history_summary(entries):
    images = sum(isinstance(row.get("content"), dict) and row["content"].get("type") == "image" for row in entries)
    return {"version": history_version(entries), "count": len(entries), "image_count": images,
            "protected_count": sum(history_exemption(row) in PROTECTED_EXEMPTIONS for row in entries)}


def plan_history_change(entries, options, *, new_entry=None, sample=random.sample, editor=None, edited_at=None, policy_mode="legacy"):
    """Plan against positions, preserving equal-valued duplicates and stable order."""
    result = copy.deepcopy(entries)
    operation = options["operation"]
    remove, edited = set(), []
    from aurora_message_policy import protected_for, validate_population, policy_values
    protected = [index for index, row in enumerate(entries) if protected_for(row,"clear",policy_mode)]
    protected_set = set(protected)
    other = [index for index in range(len(entries)) if index not in protected_set]
    if operation == "clear_unprotected":
        remove.update(other)
    elif operation == "clear_unprotected_percentage":
        count = int(Decimal(len(other)) * Decimal(str(options["percentage"])) / 100)
        selection = options.get("selection", "random")
        selected = sample(other, count) if selection == "random" else other[:count] if selection == "oldest" else (other[-count:] if count else [])
        remove.update(selected)
    elif operation == "clear_percentage":
        keep_count = int(Decimal(len(entries)) * (1 - Decimal(str(options["percentage"])) / 100))
        if keep_count < len(protected):
            keep = set(protected[-keep_count:] if keep_count else [])
        else:
            other_count = keep_count - len(protected)
            keep = protected_set | set(other[-other_count:] if other_count else [])
        remove = set(range(len(entries))) - keep
    elif operation in {"clear_init", "clear_pin", "clear_handoff", "replace_init"}:
        kind = {"clear_init": "Init", "replace_init": "Init", "clear_pin": "Pinned", "clear_handoff": "Handoff"}[operation]
        remove = {index for index, row in enumerate(entries) if history_exemption(row) == kind}
    elif operation == "delete":
        remove = {index for index, row in enumerate(entries) if row.get("timestamp") == options["timestamp"]}
        if not remove:
            raise ValueError("No history message has the requested timestamp.")
    elif operation == 'message_policy':
        matches=[i for i,row in enumerate(result) if row.get('message_id')==options['message_id']]
        if len(matches)!=1:raise ValueError('Message missing or ambiguous; refresh before changing policy.')
        index=matches[0];entry=result[index]
        if message_revision(entry)!=options['revision']:raise ValueError('Message changed; refresh its revision.')
        if history_exemption(entry) in {'Init','PinnedInfo'}:raise ValueError('Managed Init/PinnedInfo use their dedicated controls.')
        if entry.get('context_policy',{})!=options['policy']:
            entry['context_policy']=copy.deepcopy(options['policy'])
            entry.update(policy_modified_by=str(editor or 'unknown'),policy_modified_at=str(edited_at or 'unknown'))
            validate_population(result)
            edited.append(index)
    elif operation == "update_message":
        matches = [i for i, row in enumerate(result) if row.get("message_id") == options["message_id"]]
        if len(matches) != 1:
            raise ValueError("Message is missing or its ID is ambiguous; refresh the conversation.")
        index = matches[0]
        entry = result[index]
        if history_exemption(entry) == "PinnedInfo":
            raise ValueError("Runtime-maintained summaries are read-only here; select the original message.")
        if message_revision(entry) != options["revision"]:
            raise ValueError("Message changed since the editor opened; refresh before applying.")
        if not isinstance(entry.get("content"), dict) or entry["content"].get("type", "text") != "text":
            raise ValueError("Only text messages can be edited here.")
        if options["pin"] != "keep" and history_exemption(entry) not in {"None", "Pinned"}:
            raise ValueError("Managed Init/Handoff/Special entries keep their existing protection.")
        if entry["content"].get("text", "") != options["text"]:
            entry["content"] = {"type": "text", "text": options["text"]}
            entry.update(edited_by=str(editor or "unknown"), edited_at=str(edited_at or "unknown"))
        if options["pin"] != "keep":
            entry.update(Exemption="Pinned" if options["pin"] == "on" else "None", pin_state_explicit=True)
        if entry != entries[index]:
            edited.append(index)
    elif operation == "edit":
        for timestamp, text in options["edits"]:
            index = next((i for i, row in enumerate(result) if row.get("timestamp") == timestamp), None)
            if index is None:
                raise ValueError(f"No history message has timestamp {timestamp!r}; no edits applied.")
            result[index]["content"] = {"type": "text", "text": text}
            if editor is not None:
                result[index]["edited_by"] = str(editor)
                result[index]["edited_at"] = str(edited_at or "unknown")
            edited.append(index)
    if policy_mode == 'explicit' and operation.startswith('clear_'):
        # Explicit immunity covers targeted/percentage clears. Inherited legacy
        # exemptions retain their original operation semantics.
        remove = {index for index in remove if policy_values(entries[index], policy_mode)['protect_clear'] is not True}
    if policy_mode=='explicit' and any(protected_for(entries[index],'delete',policy_mode) for index in remove):
        raise ValueError('Deletion-protected message selected; clear its explicit protect_delete flag first. No changes applied.')
    if operation in {"pin", "replace_init", "load_handoff"}:
        if new_entry is None:
            raise ValueError("A prepared history entry is required.")
        result.append(copy.deepcopy(new_entry))
    if policy_mode=="explicit":validate_population([row for i,row in enumerate(result) if i not in remove])
    return [row for i, row in enumerate(result) if i not in remove], {
        "removed_count": len(remove), "edited_count": len(set(edited)),
        "added_count": int(operation in {"pin", "replace_init", "load_handoff"}), "selection": options.get("selection", ""),
    }


def render_history_export(entries):
    lines = []
    for entry in entries:
        content = entry.get("content", {})
        content = content if isinstance(content, dict) else {"type": "text", "text": str(content or "")}
        kind = content.get("type", "No type")
        lines.append(f"Timestamp: {entry.get('timestamp', 'No timestamp')}\nRole: {entry.get('role', 'No role')}\nType: {kind}\n")
        if kind == "text":
            lines.append(f"Message: {content.get('text', 'No text content')}\n\n")
        elif kind == "image":
            lines.append(f"Image Data: {str(content.get('data', 'No image data'))[50:80]}... [truncated]\n\n")
        else:
            lines.append(f"Other Content: {content}\n\n")
    return "".join(lines)


def save_history_export(entries, prefix, *, now=None):
    """Exclusive destination creation; never overwrite an export from the same second.

    A file can be visible while it is written. On write/flush failure only this
    call's new file is removed; incomplete cleanup is reported explicitly.
    """
    stamp = (now or datetime.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")
    body = render_history_export(entries).encode("utf-8")
    for suffix in range(1000):
        path = Path(f"{prefix}_{stamp}" + (f"_{suffix}" if suffix else "") + ".txt").resolve()
        try:
            handle = path.open("xb")
        except FileExistsError:
            continue
        try:
            with handle:
                handle.write(body)
                handle.flush()
                os.fsync(handle.fileno())
            if path.read_bytes() != body:
                return {"success": False, "effect_status": "uncertain", "path": str(path), "reason": "Export readback did not match; inspect the file before retrying."}
            return {"success": True, "effect_status": "observed", "path": str(path), "bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(), "format": "text_with_image_previews"}
        except Exception as error:
            try:
                path.unlink()
                return {"success": False, "effect_status": "not_started", "path": str(path), "reason": str(error), "partial_file_removed": True}
            except OSError as cleanup_error:
                return {"success": False, "effect_status": "uncertain", "path": str(path), "reason": str(error), "cleanup_error": str(cleanup_error)}
    raise FileExistsError("Too many history exports with the same prefix and timestamp.")


def describe_history_contract(name):
    operation = HISTORY_COMMANDS[name.upper()]
    if operation in {'message_policy','show_policy'}:
        parameters=[{'name':'message_id','type':'string','required':True}]
        if operation=='message_policy':parameters += [{'name':'revision','type':'string','required':True},{'name':'policy_json_or_base64url','type':'string','required':True}]
        return dict(parameter_validation='pre_dispatch',parameters=parameters,
            effects='Read or replace explicit per-message policy through the shared history authority.',
            semantics='SHOW_MESSAGE_POLICY gives revision and operation-specific readback. SET_MESSAGE_POLICY uses current ID/revision and JSON or base64url JSON; {} resets overrides. Effects require context.message_policy=explicit. No stored reordering or role change; stale mutations fail atomically.',
            result=dict(protocol=HISTORY_RESULT_SCHEMA,receipt_field='history_command_results',failure_policy='No partial mutation or automatic retry; changed policy cancels stale inference.',verification='Before/after history versions and policy readback.'))
    if operation == "load_handoff":
        return {"parameter_validation": "pre_dispatch", "parameters": [] if name.upper() == "CHECK_PREVIOUS_HANDOFF" else [
            {"name": "filename", "type": "string", "required": False, "omitted": "previous_day_file"}],
            "effects": "Load a typed Handoff through the shared history authority; no inference or command execution from file text.",
            "semantics": "RETRIEVE_HANDOFF([filename]) imports a local continuity brief; omitted filename searches yesterday. CHECK_PREVIOUS_HANDOFF() keeps its no-file no-op. UTF-8 and host-encoded legacy files are supported. Legacy prefix duplicate suppression and explicit-import behavior independent of automatic storage gates remain. Recency and decay policies still apply.",
            "result": {"protocol": HISTORY_RESULT_SCHEMA, "receipt_field": "history_command_results",
                       "failure_policy": "Failed reads/cancellation do not append; failures stop the batch. Changed history cancels stale model work and invalidates active Responses continuation. Duplicates do neither.",
                       "verification": "Before/after versions, added IDs, duplicate identity and exact source byte hash. Import is not guaranteed inclusion in future requests."}}
    if operation == "update_message":
        return {"parameter_validation": "pre_dispatch", "parameters": [
            {"name": "message_id", "type": "string", "required": True},
            {"name": "revision", "type": "string", "required": True},
            {"name": "text_json_base64url", "type": "string", "required": True},
            {"name": "pin", "type": "string", "enum": ["on", "off", "keep"], "required": True}],
            "effects": "Atomically edit/pin one retained text message through the shared history authority.",
            "semantics": "Use the current conversation ID/revision and base64url-encoded JSON text. Stale/missing/ambiguous IDs fail without mutation. Managed protection cannot be changed. Existing timestamp EDIT_MSGS and PIN(text) remain available.",
            "result": {"protocol": HISTORY_RESULT_SCHEMA, "receipt_field": "history_command_results", "failure_policy": "Validate before effects; stale edits stop the raw batch; cancel stale model work on change.", "verification": "Before/after history versions and message readback."}}
    parameters = ([{"name": "text", "type": "string", "variadic": True, "required": True}] if operation in {"pin", "replace_init"}
                  else [{"name": "percentage", "type": "number", "minimum": 0, "maximum": 100, "required": True}]
                  + ([{"name": "selection", "type": "string", "enum": ["random", "oldest", "newest"], "default": "random", "required": False}] if operation == "clear_unprotected_percentage" else []) if "percentage" in operation
                  else [{"name": "timestamp_text_pairs", "type": "string", "variadic": True, "required": True}] if operation == "edit"
                  else [{"name": "timestamp", "type": "string", "required": True}] if operation == "delete"
                  else [{"name": "path_prefix", "type": "string", "default": "chat_history", "required": False}] if operation == "save" else [])
    return {"parameter_validation": "pre_dispatch", "parameters": parameters,
            "effects": "Local history only; preserve protected typed/legacy entries, actual retention gates, and existing command names. SAVECH exports text/image previews without overwriting earlier files.",
            "semantics": "CLEAR/CLEAR_NONPIN retain Init/Pinned/Handoff; CLEAR_NOPIN% removes a percentage of unprotected positions (random default, optional oldest/newest). CLEAR% keeps a total recency budget with protected priority and may remove protected rows. EDIT_MSGS changes first timestamp match per pair; DELETE_MSG removes all matches.",
            "result": {"protocol": HISTORY_RESULT_SCHEMA, "receipt_field": "history_command_results",
                       "failure_policy": "Validate before effects; failed controls stop the remaining raw batch. Explicit changed history cancels stale model work and invalidates any active Responses continuation. No automatic session reset/replay or remote deletion.",
                       "verification": "Before/after versions and counts prove local state; saved path/hash proves the text export. Retention and prompt-inclusion settings remain separately controlled."}}
