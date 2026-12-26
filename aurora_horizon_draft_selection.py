"""Explicit local choices over complete preview rows; no runtime or text authority."""
import copy
import json
import re

from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_horizon_identity import HORIZON_FIELDS, valid_uid
from aurora_horizon_draft import SELECTION_SCHEMA, DRAFT_SCHEMA, validate_preservation_selection
from aurora_horizon_draft_commands import COMMAND, VIEW_SCHEMA, MAX_VIEW_BYTES, TEXT_CHARS
from aurora_horizon_preview import PRESERVATION_REVIEW_SCHEMA, validate_preservation_review
from aurora_horizon_provenance import validate_provenance
from aurora_horizon_publication import PUBLICATION_SCHEMA
from aurora_horizon_publication_commands import encode_preservation_publication_command
from aurora_control_plane import extract_request_identity, mutation_admission_id, mutation_command_digest


def _digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


class HorizonDraftChoices:
    """Accept a validated preview_receipt page; manifests contain only choices/IDs."""
    def __init__(self, preview):
        if (preview['offset'] != 0 or preview['omitted_before'] or preview['omitted_after']
                or preview['total'] != len(preview['entries']) or preview['total'] > 200):
            raise ValueError('Complete choices need at most 200 current/incoming rows. Choose a narrower horizon; partial pages cannot imply removals.')
        validate_preservation_review(preview.get('preservation_review'), set(preview['summaries']))
        self.preview = copy.deepcopy(preview)
        self.rows = self.preview['entries']
        self.actions = [None] * len(self.rows)
        seen = set()
        for horizon, summary in self.preview['summaries'].items():
            current = [r for r in self.rows if r['horizon'] == horizon and r['kind'] == 'current']
            incoming = [r for r in self.rows if r['horizon'] == horizon and r['kind'] == 'incoming']
            if len(current) != summary['current_count'] or len(incoming) != summary['incoming_candidates']:
                raise ValueError('Incomplete horizon rows; reload choices.')
            for row in current:
                if (not valid_uid(row.get('entry_id')) or not _digest(row.get('entry_version'))
                        or row['entry_id'] in seen or row.get('metadata_status') != 'aligned'):
                    raise ValueError('Aligned identities are required. Use SHOW_HORIZON_ENTRIES in Commands explicitly, then reload choices. No IDs were created here.')
                seen.add(row['entry_id'])
            if [r.get('candidate_index') for r in incoming] != list(range(len(incoming))):
                raise ValueError('Incoming candidate indexes are incomplete or reordered; reload choices.')

    def choose(self, indices, include):
        if type(include) is not bool or any(type(i) is not int or not 0 <= i < len(self.rows) for i in indices):
            raise ValueError('Select existing rows and an explicit keep/include or remove/omit action.')
        for i in indices:
            self.actions[i] = ('retain' if include else 'remove') if self.rows[i]['kind'] == 'current' else ('include' if include else 'omit')

    def manifest(self, acknowledged):
        if any(action is None for action in self.actions):
            raise ValueError('Choose keep/remove or include/omit for every row; no unseen or unchosen row is discarded.')
        horizons = {}
        if set(acknowledged) - set(self.preview['summaries']):
            raise ValueError('Unknown acknowledgement scope.')
        for horizon in self.preview['summaries']:
            reasons = self.preview['preservation_review']['horizons'][horizon]['reasons']
            if reasons and horizon not in acknowledged:
                raise ValueError('Review and acknowledge the listed reasons for ' + horizon + '.')
            values = dict(current=[], incoming=[], acknowledge=list(reasons))
            for row, action in zip(self.rows, self.actions):
                if row['horizon'] != horizon:
                    continue
                if row['kind'] == 'current':
                    values['current'].append(dict(entry_id=row['entry_id'], entry_version=row['entry_version'], action=action))
                else:
                    values['incoming'].append(dict(index=row['candidate_index'], action=action))
            horizons[horizon] = values
        return validate_preservation_selection(dict(schema_version=SELECTION_SCHEMA,
            snapshot_version=self.preview['snapshot_version'], horizons=horizons))

    def selected_rows(self):
        return [row for horizon in HORIZON_FIELDS for kind, action in [('current','retain'), ('incoming','include')]
                for row, choice in zip(self.rows, self.actions)
                if row['horizon'] == horizon and row['kind'] == kind and choice == action]


def draft_receipt(receipt, choices, manifest, offset, limit, expected_digest=None):
    """Validate a correlated display against requested choices, source and coverage."""
    raw = receipt.get('memory_command_results', [])
    matches = [r for r in raw if isinstance(r,dict) and r.get('command') == COMMAND] if isinstance(raw,list) else []
    if receipt.get('terminal') is not True or len(matches) != 1:
        raise ValueError(receipt.get('reason') or 'Exact draft receipt unavailable; no automatic retry.')
    result = matches[0]
    if (result.get('schema_version') != MEMORY_RESULT_SCHEMA or result.get('success') is not True
            or result.get('changed') is not False or result.get('effect_status') != 'unchanged'):
        raise ValueError(result.get('reason') or 'Draft did not confirm an unchanged read.')
    p = result.get('readback'); source = choices.preview
    if not isinstance(p,dict) or len(json.dumps(p,ensure_ascii=False,allow_nan=False).encode()) > MAX_VIEW_BYTES:
        raise ValueError('Missing or oversized draft view.')
    if manifest != choices.manifest(set(source['summaries'])):
        raise ValueError('Choices changed while waiting; build again explicitly.')
    if (p.get('schema_version') != VIEW_SCHEMA or p.get('draft_schema') != DRAFT_SCHEMA
            or p.get('policy_schema') != PRESERVATION_REVIEW_SCHEMA or p.get('source_id') != 'hierarchical_tasks'
            or p.get('snapshot_version') != source['snapshot_version'] or p.get('source_version') != source['source_version']
            or p.get('effective_sync') != source['effective_sync'] or p.get('recording') != source['provenance_recording']
            or not _digest(p.get('draft_digest')) or expected_digest is not None and p['draft_digest'] != expected_digest
            or p.get('read_only') is not True or p.get('apply_supported') is not False or p.get('draft_persisted') is not False):
        raise ValueError('Draft source, policy, identity or read-only status does not match.')
    selected = choices.selected_rows()
    expected = selected[offset:offset+limit]
    if (any(type(p.get(k)) is not int or p[k] < 0 for k in ['total','offset','limit','omitted_before','omitted_after','shortened_entries'])
            or (p['offset'],p['limit'],p['total'],p['omitted_before'],p['omitted_after']) !=
                (offset,limit,len(selected),min(offset,len(selected)),max(0,len(selected)-offset-limit))
            or not isinstance(p.get('entries'),list) or len(p['entries']) != len(expected)
            or not isinstance(p.get('summaries'),dict) or set(p['summaries']) != set(source['summaries'])):
        raise ValueError('Draft page or horizon coverage is incomplete.')
    for horizon, old in source['summaries'].items():
        choice = manifest['horizons'][horizon]; kept = sum(r['action']=='retain' for r in choice['current'])
        added = sum(r['action']=='include' for r in choice['incoming'])
        counts = dict(current=old['current_count'],retained=kept,removed=old['current_count']-kept,
            incoming=old['incoming_candidates'],included=added,omitted=old['incoming_candidates']-added,
            projection_omitted_by_cap=old['incoming_omitted_by_cap'],cap=old['cap'],acknowledged_reasons=choice['acknowledge'])
        summary = p['summaries'][horizon]
        if (not isinstance(summary, dict) or summary != counts
                or any(type(summary.get(key)) is not int for key in counts if key != 'acknowledged_reasons')):
            raise ValueError('Draft omission/count/reason evidence does not match the selections.')
    for row, old in zip(p['entries'],expected):
        kind = 'retained' if old['kind']=='current' else 'incoming'
        position = [r for r in selected if r['horizon']==old['horizon']].index(old)
        if (not isinstance(row,dict) or row.get('kind') != kind or row.get('horizon') != old['horizon']
                or row.get('position') != position or type(row.get('position')) is not int
                or row.get('text') != old['text'][:TEXT_CHARS] or row.get('text_chars') != old['text_chars']
                or type(row.get('text_chars')) is not int
                or row.get('text_sha256') != old['text_sha256']
                or row.get('text_truncated') is not (old['text_chars'] > TEXT_CHARS)
                or row.get('entry_id') != old.get('entry_id') or row.get('entry_version') != old.get('entry_version')
                or row.get('candidate_index') != old.get('candidate_index')):
            raise ValueError('Draft row text, order or identity does not match the frozen choices.')
        if kind == 'retained':
            if type(row.get('revision')) is not int or row['revision'] < 1 or row.get('goal_uid') != old.get('goal_uid'):
                raise ValueError('Invalid retained metadata.')
            if row.get('provenance') is not None:
                validate_provenance(row['provenance'])
        elif type(row.get('candidate_index')) is not int:
            raise ValueError('Invalid incoming candidate index.')
    if p['shortened_entries'] != sum(r['text_truncated'] for r in p['entries']):
        raise ValueError('Draft shortening count does not match its rows.')
    return copy.deepcopy(p)


def reviewed_publication(choices, manifest, page):
    """Freeze validated choices and evidence; displayed text never becomes input."""
    checked = draft_receipt(dict(terminal=True, memory_command_results=[dict(command=COMMAND,
        schema_version=MEMORY_RESULT_SCHEMA, success=True, changed=False, effect_status='unchanged',
        readback=page)]), choices, manifest, page['offset'], page['limit'])
    return dict(manifest=copy.deepcopy(manifest), draft=checked,
        command=encode_preservation_publication_command(manifest, checked['draft_digest']))


def publication_receipt(receipt, candidate, identity):
    """Validate exact mutation evidence; missing/malformed evidence stays unknown."""
    if (not identity or not identity.get('client_id') or not identity.get('request_id')
            or extract_request_identity(receipt) != identity or receipt.get('event') != 'command_result'
            or receipt.get('terminal') is not True
            or receipt.get('command_digest') != mutation_command_digest(candidate['command'])
            or receipt.get('mutation_admission_id') != mutation_admission_id(identity['client_id'], identity['request_id'])):
        raise ValueError(receipt.get('reason') or 'Exact publication receipt unavailable; outcome unknown.')
    results = receipt.get('memory_command_results')
    if not isinstance(results, list) or len(results) != 1:
        raise ValueError('Publication result missing or ambiguous; outcome unknown.')
    result = results[0]
    if (not isinstance(result, dict) or result.get('schema_version') != MEMORY_RESULT_SCHEMA
            or result.get('command') != 'APPLY_HORIZON_REFRESH'):
        raise ValueError('Publication result identity does not match.')
    if result.get('success') is False:
        if result.get('effect_status') == 'not_started' and result.get('changed') is False:
            return dict(state='rejected', result=copy.deepcopy(result))
        if result.get('effect_status') == 'failed_uncertain' and result.get('changed') is None:
            return dict(state='uncertain', result=copy.deepcopy(result))
        raise ValueError('Publication failure has incomplete effect evidence.')
    p = result.get('readback'); draft = candidate['draft']
    if (result.get('success') is not True or type(result.get('changed')) is not bool
            or result.get('effect_status') != ('applied' if result['changed'] else 'unchanged')
            or not isinstance(result.get('persistence'), dict) or result['persistence'].get('saved') is not False
            or not isinstance(p, dict) or len(json.dumps(p,allow_nan=False).encode()) > 262144
            or p.get('schema_version') != PUBLICATION_SCHEMA or p.get('changed') is not result['changed']
            or p.get('durable') is not False or p.get('scope') != 'in_memory_under_caller_locks'
            or any(p.get(key) != draft[key] for key in ('source_version','draft_digest','effective_sync','recording'))
            or p.get('before_snapshot_version') != draft['snapshot_version']
            or not _digest(p.get('after_snapshot_version'))
            or result.get('before') != {'version':p['before_snapshot_version']}
            or result.get('after') != {'version':p['after_snapshot_version']}
            or (p['before_snapshot_version'] != p['after_snapshot_version']) is not result['changed']):
        raise ValueError('Publication versions, policy, effects or persistence evidence do not match.')
    expected = {h for h,s in draft['summaries'].items() if s['removed'] or s['included']}
    if not isinstance(p.get('horizons'),dict) or set(p['horizons']) != expected or bool(expected) is not result['changed']:
        raise ValueError('Publication horizon coverage does not match reviewed choices.')
    used = {r['entry_id'] for part in candidate['manifest']['horizons'].values() for r in part['current']}
    for horizon, changes in p['horizons'].items():
        part = candidate['manifest']['horizons'][horizon]; summary = draft['summaries'][horizon]
        counts = {k:v for k,v in summary.items() if k!='acknowledged_reasons'}
        if (not isinstance(changes,dict) or changes.get('counts') != counts
                or any(type(changes['counts'].get(k)) is not int for k in counts)
                or changes.get('identity_changed') is not True or type(changes.get('text_changed')) is not bool
                or changes.get('retained_ids') != [r['entry_id'] for r in part['current'] if r['action']=='retain']
                or changes.get('removed_ids') != [r['entry_id'] for r in part['current'] if r['action']=='remove']
                or not isinstance(changes.get('new_ids'),list) or len(changes['new_ids']) != summary['included']):
            raise ValueError('Publication counts or retained identities do not match reviewed choices.')
        for uid in changes['new_ids']:
            if not valid_uid(uid) or uid in used:
                raise ValueError('Publication incoming identity is invalid or reused.')
            used.add(uid)
    return dict(state=result['effect_status'], result=copy.deepcopy(result))
