"""Bounded draft wire/receipt views; source and metadata remain runtime-owned."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import re

from aurora_horizon_draft import MAX_SELECTION_BYTES, validate_preservation_selection

COMMAND = 'DRAFT_HORIZON_REFRESH'
SIGNATURE = COMMAND + '(selection_json_base64url[, offset=0, limit=5])'
VIEW_SCHEMA = 'aurora_horizon_preservation_draft_view_v1'
MAX_TOKEN_CHARS = 59_872
MAX_VIEW_BYTES = 32 * 1024
TEXT_CHARS = 500
SUMMARY = ('Build a read-only preservation draft from complete explicit retain/remove and include/omit choices. '
           'Use fresh PREVIEW_HORIZON_REFRESH identities and snapshot; acknowledge its conflict reasons. '
           'No memory writes, new IDs, draft cache or Apply. The runtime owns source/metadata; text equality is not task identity.')


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('Duplicate preservation-selection JSON key.')
        value[key] = item
    return value


def _reject_constant(value):
    raise ValueError('Non-finite preservation-selection JSON value.')


def _page(offset, limit):
    if type(offset) is not int or type(limit) is not int or not 0 <= offset <= 200 or not 1 <= limit <= 20:
        raise ValueError('Draft page requires offset 0..200 and limit 1..20.')


def parse_draft_arguments(args):
    """Validate bounded strict JSON before batch effects; freshness is checked later."""
    if (not isinstance(args, (tuple, list)) or not 1 <= len(args) <= 3
            or any(not isinstance(arg, str) for arg in args)):
        raise ValueError(SIGNATURE)
    token = args[0]
    if len(token) > MAX_TOKEN_CHARS or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', token):
        raise ValueError('Use one bounded base64url selection; no source bodies or file paths.')
    try:
        raw = base64.b64decode((token + '=' * (-len(token) % 4)).encode('ascii'), altchars=b'-_', validate=True)
        if len(raw) > MAX_SELECTION_BYTES:
            raise ValueError('Selection exceeds 64 KiB; narrow the horizon scope.')
        selection = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        selection = validate_preservation_selection(selection)
    except (ValueError, TypeError, UnicodeError, RecursionError) as error:
        raise ValueError('Invalid preservation-selection JSON: ' + str(error)) from error
    if any(not re.fullmatch(r'[0-9]{1,3}', value) for value in args[1:]):
        raise ValueError('Draft page bounds must be unsigned decimal integers.')
    offset, limit = int(args[1]) if len(args) > 1 else 0, int(args[2]) if len(args) > 2 else 5
    _page(offset, limit)
    return dict(selection=selection, offset=offset, limit=limit)


def encode_preservation_draft_command(selection, *, offset=0, limit=5):
    """Frame selection data without interpolating plan text into executable commands."""
    _page(offset, limit)
    selection = validate_preservation_selection(selection)
    raw = json.dumps(selection, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    token = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
    if len(token) > MAX_TOKEN_CHARS:
        raise ValueError('Selection exceeds command wire capacity; narrow the horizon scope.')
    return f'{COMMAND}({token},{offset},{limit})'


def draft_contract():
    return dict(parameter_validation='pre_dispatch', argument_style='positional', min_arguments=1, max_arguments=3,
        parameters=[dict(name='selection_json_base64url', type='string', required=True),
                    dict(name='offset', type='integer', required=False, default=0, minimum=0, maximum=200),
                    dict(name='limit', type='integer', required=False, default=5, minimum=1, maximum=20)],
        effects=SUMMARY, semantics=SUMMARY + ' Selection helper: aurora_horizon_draft_commands.encode_preservation_draft_command. '
            'Selection schema aurora_horizon_preservation_selection_v1; complete scope <=200 rows. '
            'Result pages contain shortened text with exact lengths/hashes and omissions, plus the full draft digest. '
            'Normal receipt delivery limits still apply; a displayed page is not an apply token.',
        result=dict(protocol='aurora_memory_command_result_v1', receipt_field='memory_command_results',
                    failure_policy='Malformed/stale/oversized/cancelled drafts fail without memory changes and stop the batch tail; no automatic retry.'))


def preservation_draft_view(draft, *, offset=0, limit=5):
    """Render a bounded page from the trusted full draft; never reconstruct from it."""
    _page(offset, limit)
    rows, summaries = [], {}
    for horizon, group in draft['horizons'].items():
        summaries[horizon] = dict(copy.deepcopy(group['counts']),
                                  acknowledged_reasons=list(draft['selection']['horizons'][horizon]['acknowledge']))
        for position, item in enumerate(group['entries']):
            entry = item['entry']
            text = entry['text'] if entry is not None else item['text']
            row = dict(horizon=horizon, position=position, kind=item['kind'], text=text[:TEXT_CHARS],
                text_chars=len(text), text_truncated=len(text) > TEXT_CHARS,
                text_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),
                entry_id=entry['entry_id'] if entry else None, entry_version=item.get('entry_version'),
                candidate_index=item.get('candidate_index'))
            if entry is not None:
                row.update(revision=entry['revision'], goal_uid=entry['goal_uid'],
                           provenance=copy.deepcopy(entry.get('provenance')))
            rows.append(row)
    page = rows[offset:offset+limit]
    result = {key: copy.deepcopy(draft[key]) for key in ('policy_schema', 'snapshot_version', 'source_version',
        'effective_sync', 'recording', 'draft_digest', 'limitations')}
    result.update(schema_version=VIEW_SCHEMA, draft_schema=draft['schema_version'], source_id='hierarchical_tasks',
        read_only=True, apply_supported=False, draft_persisted=False,
        total=len(rows), offset=offset, limit=limit, omitted_before=min(offset, len(rows)),
        omitted_after=max(0, len(rows)-offset-limit), shortened_entries=sum(row['text_truncated'] for row in page),
        summaries=summaries, entries=page)
    result['limitations'].append('Display page only; full draft is not cached. Repeat exact selection to page; changed snapshots reject.')
    result['limitations'].append('Existing model receipt delivery limits can shorten this page further; inspect delivery coverage, never infer omitted content.')
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode('utf-8')) > MAX_VIEW_BYTES:
        raise ValueError('Draft display exceeds 32 KiB; lower the page limit. No page returned.')
    return result
