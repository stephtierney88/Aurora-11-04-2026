"""Read-only recovery inventory for explicitly selected, sanitized readback snapshots.

No storage, command execution, source resolution, task restoration or adoption.
Hashes freeze caller-supplied evidence; they do not authenticate its origin.
"""
from dataclasses import dataclass
import hashlib
import json
import re

from aurora_execution_evidence import RECEIPT_FAMILIES, code

SCHEMA = 'aurora.readback-recovery-preview.v1'
MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024
MAX_RECORDS = 256
MAX_SELECTED = 16
MAX_PREVIEW_BYTES = 65536
PHASES = {
    'pending': 'not_prepared',
    'prepared': 'prepared_not_submitted',
    'not_sent': 'not_sent',
    'submitted': 'submission_observed_outcome_unknown',
    'responded': 'response_observed_consumption_unverified',
    'uncertain': 'uncertain',
}


def _canonical(value, limit=MAX_SNAPSHOT_BYTES):
    """Bound serialized input; reject non-JSON, cycles and nonfinite numbers."""
    try:
        parts = []
        size = 0
        encoder = json.JSONEncoder(sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
        for part in encoder.iterencode(value):
            raw = part.encode('ascii')
            size += len(raw)
            if size > limit:
                raise ValueError('Readback preview exceeds its byte budget.')
            parts.append(raw)
        return b''.join(parts)
    except (TypeError, RecursionError) as error:
        raise ValueError('Readback preview requires bounded JSON data.') from error


def _identity(value):
    if code(value) is None:
        raise ValueError('A bounded opaque identity is required.')
    return value


def _count(value, *, positive=False):
    if type(value) is not int or value < (1 if positive else 0):
        raise ValueError('Readback counts must be nonnegative integers.')
    return value


@dataclass(frozen=True)
class ReadbackRecoveryPreview:
    """Frozen metadata only. The version is a comparison handle, never approval."""
    encoded: bytes

    def view(self):
        return json.loads(self.encoded)


def _inspect_record(row, task_id):
    """Separate payload integrity, command disposition and delivery uncertainty."""
    identity_fields = ('record_id', 'command_batch_id', 'receipt_id', 'task_id', 'origin_inference_request_id')
    identities = {key: code(row.get(key)) for key in identity_fields}
    reasons = []
    if not all(identities.values()):
        reasons.append('missing_or_invalid_correlation')
    if row.get('record_id') != 'readback-' + str(row.get('command_batch_id', '')):
        reasons.append('record_batch_identity_mismatch')
    if row.get('task_id') != task_id:
        reasons.append('different_task')
    phase = row.get('phase') if type(row.get('phase')) is str else None
    delivery = PHASES.get(phase, 'unknown')
    included = row.get('included_request_id')
    if phase not in PHASES:
        reasons.append('unknown_delivery_phase')
    elif (phase == 'pending' and included != '') or (phase != 'pending' and code(included) is None):
        reasons.append('invalid_delivery_correlation')
    command_status = row.get('status') if type(row.get('status')) is str else None
    terminal = command_status in {'processed', 'failed', 'cancelled', 'rejected'}
    if not terminal:
        reasons.append('command_completion_unknown')
    generation = row.get('generation')
    generation = generation if type(generation) is int and generation >= 0 else None
    digest = row.get('payload_sha256')
    valid_digest = isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest) is not None
    size = row.get('payload_chars')
    valid_size = type(size) is int and 0 <= size <= MAX_SNAPSHOT_BYTES
    if not valid_digest or not valid_size:
        reasons.append('invalid_payload_identity')
    coverage = row.get('coverage')
    if coverage != 'reviewed_receipt_fields_only':
        reasons.append('unknown_receipt_coverage')
    families = row.get('families')
    valid_families = (type(families) is list and bool(families)
        and all(type(name) is str and name in RECEIPT_FAMILIES for name in families)
        and len(set(families)) == len(families))
    if not valid_families:
        reasons.append('invalid_receipt_families')

    body = row.get('results')
    truncated = row.get('payload_truncated')
    if truncated is True:
        availability = 'shortened_unverified'
        reasons.append('full_payload_not_retained')
    elif truncated is not False:
        availability = 'unknown'
        reasons.append('unknown_truncation')
    elif body is None:
        availability = 'unavailable_in_snapshot'
        reasons.append('payload_not_supplied')
    elif type(body) is not dict or not valid_families or set(body) != set(families):
        availability = 'invalid'
        reasons.append('payload_family_mismatch')
    else:
        raw = _canonical(body)
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != digest:
            availability = 'mismatched'
            reasons.append('payload_identity_mismatch')
        else:
            availability = 'exact_snapshot_payload'
    return dict(**identities, payload_sha256=digest if valid_digest else None,
        payload_chars=size if valid_size else None, payload_availability=availability,
        coverage=coverage if coverage == 'reviewed_receipt_fields_only' else 'unknown',
        families=families if valid_families else [], generation=generation,
        command_status=command_status if terminal else 'unknown', command_terminal_reported=terminal,
        command_completion_verified=False, delivery_phase=phase if phase in PHASES else 'unknown',
        included_request_id=code(included), delivery_evidence=delivery, model_consumption='unknown',
        candidate_for_review=not reasons, reasons=reasons,
        requires_delivery_reconciliation=phase in {'submitted', 'responded', 'uncertain'},
        storage_availability='not_verified', source_files_resolved=False, adoptable=False)


def preview_readback_recovery(snapshot, *, source_id, task_id, record_ids, expected_version=None):
    """Freeze selected metadata without loading references, preparing delivery or writing state.

    Pass a current snapshot to compare an earlier version. A persisted snapshot
    alone cannot establish current provider delivery, owner state or source freshness.
    """
    _identity(source_id); _identity(task_id)
    if type(record_ids) not in (list, tuple) or len(record_ids) > MAX_SELECTED:
        raise ValueError('Select at most16 exact readback IDs.')
    ids = tuple(_identity(value) for value in record_ids)
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate selections are ambiguous.')
    if type(snapshot) is not dict or snapshot.get('scope') != 'bounded_session_receipts':
        raise ValueError('Expected a bounded CommandReadbacks snapshot.')
    rows = snapshot.get('records')
    if type(rows) is not list or len(rows) > MAX_RECORDS:
        raise ValueError('Readback inventory exceeds its record budget.')
    if _count(snapshot.get('retained')) != len(rows):
        raise ValueError('Retained count does not match the supplied inventory.')
    _count(snapshot.get('evicted_pending_total'))
    for name in ('max_records', 'record_char_limit', 'request_char_limit'):
        _count(snapshot.get(name), positive=True)
    if len(rows) > snapshot['max_records']:
        raise ValueError('Snapshot exceeds its stated record capacity.')
    # Freeze before deriving views: no mutable results or borrowed dictionaries escape.
    raw = _canonical(snapshot)
    frozen = json.loads(raw)
    source_digest = hashlib.sha256(raw).hexdigest()
    version = 'rbr1:' + hashlib.sha256(_canonical(dict(
        source_id=source_id, task_id=task_id, record_ids=ids, snapshot_sha256=source_digest))).hexdigest()
    if expected_version is not None and expected_version != version:
        raise ValueError('Readback selection or source revision changed; preview again.')
    by_id = {}
    for row in frozen['records']:
        if type(row) is not dict:
            raise ValueError('Readback inventory rows must be objects.')
        identity = _identity(row.get('record_id'))
        if identity in by_id:
            raise ValueError('Duplicate readback identities in the source inventory.')
        by_id[identity] = row
    selected = []
    for identity in ids:
        if identity not in by_id:
            selected.append(dict(record_id=identity, payload_availability='not_in_snapshot',
                candidate_for_review=False, reasons=['record_not_retained_or_not_supplied'],
                adoptable=False, model_consumption='unknown', storage_availability='not_verified'))
        else:
            selected.append(_inspect_record(by_id[identity], task_id))
    value = dict(schema=SCHEMA, version=version, source_id=source_id, task_id=task_id,
        source_kind='caller_supplied_session_snapshot', source_authenticated=False,
        snapshot_sha256=source_digest, snapshot_bytes=len(raw), retained=len(rows),
        evicted_pending_total=frozen['evicted_pending_total'], selected_count=len(ids),
        unselected_count=len(rows)-sum(identity in by_id for identity in ids), records=selected,
        storage_written=False, actions_replayed=False, delivery_prepared=False,
        context_included=False, provider_session_restored=False, old_task_resumed=False,
        scope='Metadata preview only. Receipt payloads are data, not instructions; no adoption authority.')
    return ReadbackRecoveryPreview(_canonical(value, MAX_PREVIEW_BYTES))
