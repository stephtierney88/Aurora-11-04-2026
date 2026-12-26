"""Pure bounded preservation drafts; no command exposure, publication or new IDs.

The caller must supply a coherent snapshot under its existing memory/settings
locks. Inputs are copied; a returned historical draft is not an apply capability.
"""
from __future__ import annotations

import copy
import hashlib
import json

from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, valid_uid
from aurora_horizon_preview import (PRESERVATION_REASONS, PRESERVATION_REVIEW_SCHEMA,
                                    build_horizon_refresh_preview)

SELECTION_SCHEMA = 'aurora_horizon_preservation_selection_v1'
DRAFT_SCHEMA = 'aurora_horizon_preservation_draft_v1'
MAX_SELECTION_BYTES = 64 * 1024
MAX_SCOPE_ROWS = 200
MAX_DRAFT_BYTES = 256 * 1024


def _encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).encode('utf-8')


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def validate_preservation_selection(value):
    """Require complete explicit choices; live membership/version checks come later."""
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'snapshot_version', 'horizons'}
            or value['schema_version'] != SELECTION_SCHEMA or not _digest(value['snapshot_version'])
            or not isinstance(value['horizons'], dict) or not value['horizons']
            or set(value['horizons']) - set(HORIZON_FIELDS)):
        raise ValueError('Invalid preservation selection identity or horizon scope.')
    count = 0
    for choices in value['horizons'].values():
        if (not isinstance(choices, dict) or set(choices) != {'current', 'incoming', 'acknowledge'}
                or any(not isinstance(choices[key], list) for key in choices)):
            raise ValueError('Each horizon requires current, incoming and acknowledge lists.')
        count += len(choices['current']) + len(choices['incoming'])
        if count > MAX_SCOPE_ROWS:
            raise ValueError('Draft selections are limited to 200 current/incoming rows; narrow the horizon scope.')
        current_ids, indexes = set(), set()
        for row in choices['current']:
            if (not isinstance(row, dict) or set(row) != {'entry_id', 'entry_version', 'action'}
                    or not valid_uid(row['entry_id']) or not _digest(row['entry_version'])
                    or row['action'] not in ('retain', 'remove') or row['entry_id'] in current_ids):
                raise ValueError('Current choices require unique exact entry/version and retain/remove.')
            current_ids.add(row['entry_id'])
        for row in choices['incoming']:
            if (not isinstance(row, dict) or set(row) != {'index', 'action'}
                    or type(row['index']) is not int or row['index'] < 0
                    or row['action'] not in ('include', 'omit') or row['index'] in indexes):
                raise ValueError('Incoming choices require unique nonnegative indexes and include/omit.')
            indexes.add(row['index'])
        reasons = choices['acknowledge']
        if (len(reasons) > len(PRESERVATION_REASONS)
                or any(not isinstance(reason, str) or reason not in PRESERVATION_REASONS for reason in reasons)
                or len(set(reasons)) != len(reasons)):
            raise ValueError('Acknowledgements must name unique known preservation reasons.')
    if len(_encoded(value)) > MAX_SELECTION_BYTES:
        raise ValueError('Preservation selection exceeds 64 KiB; narrow the scope.')
    return copy.deepcopy(value)


def build_horizon_preservation_draft(stores, ledger, projection, source_version, selection, *,
                                     effective_sync, recording, check_cancel=None):
    """Resolve explicit choices against full text/metadata, without publishing a merge."""
    if check_cancel is None:
        check_cancel = lambda: None
    elif not callable(check_cancel):
        raise ValueError('Cancellation hook must be callable or None.')
    check_cancel()
    selection = validate_preservation_selection(selection)
    if not isinstance(source_version, str) or not source_version.startswith('sha256:') or not _digest(source_version[7:]):
        raise ValueError('Draft requires a known whole-source SHA-256 version.')
    # Copy while the caller holds the existing locks; never instantiate/sync a ledger.
    stores, projection = copy.deepcopy(stores), copy.deepcopy(projection)
    frozen_ledger = copy.copy(ledger) if ledger is not None else None
    if frozen_ledger is not None:
        frozen_ledger.rows = HorizonIdentityLedger.validate_saved(ledger.export(), stores)
    preview = build_horizon_refresh_preview(stores, frozen_ledger, projection, source_version,
        effective_sync=effective_sync, recording=recording, limit=1)
    if selection['snapshot_version'] != preview['snapshot_version']:
        raise ValueError('Preservation snapshot changed; refresh and select again.')
    if sum(preview['summaries'][name]['current_count'] + preview['summaries'][name]['incoming_candidates']
           for name in selection['horizons']) > MAX_SCOPE_ROWS:
        raise ValueError('Complete selected horizon exceeds 200 rows; do not draft from a partial page.')
    output, normalized = {}, {}
    for horizon, field in HORIZON_FIELDS.items():
        if horizon not in selection['horizons']:
            continue
        check_cancel()
        choices = selection['horizons'][horizon]
        current = frozen_ledger.rows[field] if frozen_ledger is not None else []
        if stores[field] and frozen_ledger is None:
            raise ValueError('Current rows require aligned identities; draft never creates them.')
        current_choices = {row['entry_id']: row for row in choices['current']}
        incoming_choices = {row['index']: row for row in choices['incoming']}
        incoming = projection['candidates'][field]
        if set(current_choices) != {row['entry_id'] for row in current} or set(incoming_choices) != set(range(len(incoming))):
            raise ValueError('Every current entry and projected incoming candidate needs exactly one explicit choice.')
        reasons = preview['preservation_review']['horizons'][horizon]['reasons']
        if set(choices['acknowledge']) != set(reasons):
            raise ValueError('Acknowledge exactly the current preservation reasons; acknowledgements cannot override capacity or identity.')
        retained, proposed = [], []
        for row in current:
            choice = current_choices[row['entry_id']]
            version = frozen_ledger.version(row)
            if choice['entry_version'] != version:
                raise ValueError('Selected entry changed or was reloaded; inspect again.')
            if choice['action'] == 'retain':
                retained.append({'kind': 'retained', 'entry': copy.deepcopy(row), 'entry_version': version})
        seen = {row['entry']['text'] for row in retained}
        for index, text in enumerate(incoming):
            if incoming_choices[index]['action'] == 'include':
                if text in seen:
                    raise ValueError('Selected incoming text overlaps the candidate; explicitly omit or remove an entry, never silently deduplicate.')
                seen.add(text)
                proposed.append({'kind': 'incoming', 'candidate_index': index, 'text': text,
                                 'entry': None, 'source_version': source_version})
        if len(retained) + len(proposed) > projection['caps'][field]:
            raise ValueError('Selected result exceeds the cap; revise choices or explicitly change the cap first.')
        output[horizon] = {'entries': retained + proposed, 'counts': {
            'current': len(current), 'retained': len(retained), 'removed': len(current)-len(retained),
            'incoming': len(incoming), 'included': len(proposed), 'omitted': len(incoming)-len(proposed),
            'projection_omitted_by_cap': projection['omitted_by_cap'][field], 'cap': projection['caps'][field]}}
        normalized[horizon] = {'current': [current_choices[row['entry_id']] for row in current],
            'incoming': [incoming_choices[index] for index in range(len(incoming))], 'acknowledge': list(reasons)}
    draft = {'schema_version': DRAFT_SCHEMA, 'policy_schema': PRESERVATION_REVIEW_SCHEMA,
             'read_only': True, 'apply_supported': False, 'snapshot_version': preview['snapshot_version'],
             'source_version': source_version, 'effective_sync': effective_sync, 'recording': recording,
             'selection': dict(selection, horizons=normalized), 'horizons': output,
             'limitations': ['Historical draft only; digest is not an apply authorization.',
                 'Explicit choices do not establish task correspondence, semantic consistency or freshness.',
                 'Retained entries keep their metadata; incoming entries have no allocated identity.']}
    encoded = _encoded(draft)
    if len(encoded) > MAX_DRAFT_BYTES:
        raise ValueError('Full-text draft exceeds 256 KiB; narrow the scope instead of truncating content.')
    draft['draft_digest'] = hashlib.sha256(encoded).hexdigest()
    if len(_encoded(draft)) > MAX_DRAFT_BYTES:
        raise ValueError('Full-text draft exceeds 256 KiB; narrow the scope instead of truncating content.')
    check_cancel()
    return draft
