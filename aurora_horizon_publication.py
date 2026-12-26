"""Optional in-memory selective publication; not a runtime command or Apply API.

The caller must hold the existing settings then GOAL locks while obtaining the
source/projection and throughout this call. It must also own shared admission,
duplicate protection, receipts and persistence. This helper supplies none of
those authorities. Historical drafts are never accepted as replacement data.
"""
from __future__ import annotations

import copy
import hashlib
import json
import uuid

from aurora_horizon_draft import build_horizon_preservation_draft
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, PROVENANCE_IDENTITY_SCHEMA, valid_uid
from aurora_horizon_preview import build_horizon_refresh_preview
from aurora_horizon_provenance import make_write_evidence, updated_provenance
import aurora_horizon_bundle as horizon_bundle
import aurora_goal_store as goal_store

PUBLICATION_SCHEMA = 'aurora_horizon_publication_result_v1'
APPEND_SCHEMA = 'aurora_horizon_append_result_v1'
EXTENSION_PUBLICATION_SCHEMA = 'aurora_horizon_extension_publication_v1'


class HorizonPublicationUncertain(RuntimeError):
    """Publication failed and restoration also failed; never automatically retry."""


def _extension_policy(policy):
    """Validate a caller-frozen shared policy; never create a settings authority."""
    fields = {'enabled', 'recording', 'capacities', 'settings_version'}
    if (type(policy) is not dict or set(policy) != fields
            or type(policy['enabled']) is not bool
            or policy['recording'] not in ('off', 'record')
            or not isinstance(policy['settings_version'], str)
            or not 1 <= len(policy['settings_version']) <= 256):
        raise ValueError('Expected exact extension policy and current shared settings version.')
    caps = policy['capacities']
    if (type(caps) is not dict or set(caps) != set(horizon_bundle.EXTENDED_HORIZONS)
            or any(type(n) is not int or not 0 <= n <= horizon_bundle.MAX_EXTENSION_ROWS
                   for n in caps.values())):
        raise ValueError('Extension capacities must explicitly cover near and extra_long.')
    return copy.deepcopy(policy)


def _extension_version(bundle, epoch, revision, policy):
    return horizon_bundle._digest(dict(content=horizon_bundle.bundle_version(bundle),
        epoch=epoch, revision=revision, policy=policy))


def horizon_extension_snapshot(task_document, state, policy):
    """Freeze source, extension epoch and policy together under caller settings/GOAL locks."""
    if (type(state) is not horizon_bundle.HorizonExtensionState or not valid_uid(state.epoch)
            or type(state.revision) is not int or state.revision < 1):
        raise ValueError('Expected an existing extension state with a valid live epoch.')
    policy = _extension_policy(policy)
    bundle = horizon_bundle.from_task_document(task_document, extension=state.export())
    return dict(bundle=bundle, policy=policy, revision=state.revision,
        snapshot_version=_extension_version(bundle, state.epoch, state.revision, policy))


def inspect_horizon_extension(task_document, state, policy, **view_options):
    """Detached page with a live snapshot token; viewing while disabled never clears data."""
    snapshot = horizon_extension_snapshot(task_document, state, policy)
    page = horizon_bundle.project_bundle(snapshot['bundle'], **view_options)
    return dict(page, snapshot_version=snapshot['snapshot_version'],
                extension_revision=snapshot['revision'], policy=snapshot['policy'])


def _write_extension_state(state, value, revision):
    state._value = value
    state.revision = revision


def _publish_extension_prepared(state, value, revision):
    """Publish both fields under caller locks; no cancellation after the commit boundary."""
    old_value, old_revision = state._value, state.revision
    try:
        _write_extension_state(state, value, revision)
    except BaseException:
        try:
            state._value, state.revision = old_value, old_revision
        except BaseException as error:
            raise HorizonPublicationUncertain(
                'Extension restoration failed; inspect state and never automatically replay.'
            ) from error
        raise


def validate_extension_operation(operation):
    """Shared wire/preparation validation; current identities and goals are checked later."""
    fields = {
        'append': ({'kind', 'horizon', 'text'}, {'goal_uid'}),
        'edit': ({'kind', 'entry_id', 'text'}, set()),
        'link': ({'kind', 'entry_id', 'goal_uid'}, set()),
        'delete': ({'kind', 'entry_id'}, set()),
        'clear': ({'kind', 'horizon'}, set()),
    }
    if type(operation) is not dict or not isinstance(operation.get('kind'), str) or operation['kind'] not in fields:
        raise ValueError('Unknown extension operation.')
    required, optional = fields[operation['kind']]
    if not required <= set(operation) or set(operation) - required - optional:
        raise ValueError('Invalid extension operation fields.')
    result = copy.deepcopy(operation)
    if 'horizon' in result:
        result['horizon'] = horizon_bundle.normalize_horizon(result['horizon'])
        if result['horizon'] not in horizon_bundle.EXTENDED_HORIZONS:
            raise ValueError('Use existing four-store commands for this horizon.')
    if 'entry_id' in result and not valid_uid(result['entry_id']):
        raise ValueError('Invalid extension entry ID.')
    if 'text' in result and (not isinstance(result['text'], str) or not result['text'].strip()):
        raise ValueError('Extension entry requires nonempty text.')
    if result.get('goal_uid') is not None and not valid_uid(result['goal_uid']):
        raise ValueError('Invalid extension goal UID.')
    return result


def publish_horizon_extension(task_document, state, policy, operation, *,
                              expected_snapshot_version, actor=None, check_cancel=None):
    """Prepare one exact extension mutation, preserving all four legacy stores.

    The caller owns settings/GOAL locks, admission, duplicate receipts and save.
    Policies are explicit caller inputs, not defaults.
    Cap reductions never evict existing entries; only growth is capacity-gated.
    """
    if check_cancel is None:
        check_cancel = lambda: None
    if not callable(check_cancel):
        raise ValueError('Cancellation hook must be callable.')
    check_cancel()
    source_policy = policy
    snapshot = horizon_extension_snapshot(task_document, state, source_policy)
    before_version = snapshot['snapshot_version']
    if (not isinstance(expected_snapshot_version, str)
            or expected_snapshot_version != before_version):
        raise ValueError('Extension source, epoch or settings changed; inspect again.')
    policy = snapshot['policy']
    if not policy['enabled']:
        raise ValueError('Extension writes are disabled; retained data is unchanged.')
    operation = validate_extension_operation(operation)
    kind = operation['kind']
    bundle = snapshot['bundle']
    extension = copy.deepcopy(bundle['extension'])
    before = copy.deepcopy(extension)
    rows = extension['rows']
    row = None
    if kind in ('append', 'clear'):
        native = horizon_bundle.normalize_horizon(operation['horizon'])
        if native not in rows:
            raise ValueError('Use existing four-store commands for this horizon.')
    else:
        if not valid_uid(operation['entry_id']):
            raise ValueError('Invalid extension entry ID.')
        matches = [(h, i, r) for h in rows for i, r in enumerate(rows[h])
                   if r['entry_id'] == operation['entry_id']]
        if len(matches) != 1:
            raise ValueError('Extension entry is missing; inspect its native source.')
        native, index, row = matches[0]
    if kind in ('append', 'edit') and (not isinstance(operation['text'], str) or not operation['text'].strip()):
        raise ValueError('Extension entry requires nonempty text.')
    if kind in ('append', 'link'):
        target = operation.get('goal_uid')
        if target is not None:
            goals = list(goal_store.validate_document(bundle['task'])['goals_list'])
            known = set()
            while goals:
                goal = goals.pop()
                if goal.get('uid'): known.add(goal['uid'])
                goals.extend(goal['sub_goals'])
            if not valid_uid(target) or target not in known:
                raise ValueError('Linked goal UID is absent from the current source.')
    changed_ids = []
    removed_ids = []
    if kind == 'clear':
        removed_ids = [r['entry_id'] for r in rows[native]]
        rows[native] = []
        extension['coverage'][native] = 'recorded'
    elif kind == 'delete':
        removed_ids = [row['entry_id']]
        del rows[native][index]
    elif kind == 'append':
        base = goal_store.validate_document(bundle['task'])
        used = {r['entry_id'] for entries in base.get('horizon_identity', {}).get('rows', {}).values() for r in entries}
        used.update(r['entry_id'] for entries in rows.values() for r in entries)
        evidence = (make_write_evidence('explicit', 'append', actor=actor,
            source_id='extension:' + native, source_version=before_version) if policy['recording'] == 'record' else None)
        row = dict(entry_id=_fresh_id(used), text=operation['text'], revision=1, goal_uid=target)
        if evidence is not None:
            row['provenance'] = updated_provenance(None, evidence, content_changed=True, created=True)
        rows[native].append(row)
        extension['coverage'][native] = 'recorded'
        changed_ids = [row['entry_id']]
    elif (kind == 'edit' and row['text'] != operation['text']) or (kind == 'link' and row['goal_uid'] != target):
        row['text' if kind == 'edit' else 'goal_uid'] = operation['text'] if kind == 'edit' else target
        row['revision'] += 1
        evidence = (make_write_evidence('explicit', kind, actor=actor, source_id='entry:' + row['entry_id'],
            source_version=before_version) if policy['recording'] == 'record' else None)
        if evidence is not None or 'provenance' in row:
            row['provenance'] = updated_provenance(row.get('provenance'), evidence, content_changed=kind == 'edit')
        changed_ids = [row['entry_id']]
    for horizon in rows:
        if len(rows[horizon]) > len(before['rows'][horizon]) and len(rows[horizon]) > policy['capacities'][horizon]:
            raise ValueError('Extension capacity exceeded; nothing evicted or published.')
    candidate = horizon_bundle.from_task_document(bundle['task'], extension=extension)
    changed = candidate['extension'] != before
    revision = snapshot['revision'] + int(changed)
    after_version = _extension_version(candidate, state.epoch, revision, policy)
    result = dict(schema_version=EXTENSION_PUBLICATION_SCHEMA, operation=kind, native_horizon=native,
        changed=changed, before_snapshot_version=before_version, after_snapshot_version=after_version,
        extension_revision=revision, policy=policy, changed_entry_ids=changed_ids[:50],
        removed_entry_ids=removed_ids[:50], changed_count=len(changed_ids), removed_count=len(removed_ids),
        omitted_changed_ids=max(0,len(changed_ids)-50), omitted_removed_ids=max(0,len(removed_ids)-50),
        before_counts={h:len(before['rows'][h]) for h in rows}, after_counts={h:len(rows[h]) for h in rows},
        coverage_before=before['coverage'], coverage_after=copy.deepcopy(candidate['extension']['coverage']),
        persistence='not_saved', execution=False)
    check_cancel()
    # Defend against a reentrant cancellation hook changing the source. Cooperative
    # runtime writers additionally serialize through the caller's shared locks.
    if horizon_extension_snapshot(task_document, state, source_policy)['snapshot_version'] != before_version:
        raise ValueError('Extension source changed during preparation; inspect again.')
    if changed:
        _publish_extension_prepared(state, candidate['extension'], revision)
    return result


def _fresh_id(used):
    """Bound collisions, including identities removed by this operation."""
    for _ in range(16):
        value = uuid.uuid4().hex
        if valid_uid(value) and value not in used:
            used.add(value)
            return value
    raise ValueError('Could not allocate a unique horizon identity; nothing published.')


def _write_list(target, values):
    target[:] = values


def _publish_prepared(stores, ledger, texts, rows, schema):
    """Commit without cancellation callbacks; restore on ordinary in-process failure.

    Locks keep cooperative readers from seeing a partial commit. Rollback cannot
    guarantee recovery after process death or catastrophic allocation failure.
    """
    originals = {field: list(stores[field]) for field in texts}
    old_rows, old_schema = ledger.rows, ledger.schema
    try:
        for field, values in texts.items():
            _write_list(stores[field], values)
        ledger.rows, ledger.schema = rows, schema
    except BaseException:
        try:
            for field, values in originals.items():
                stores[field][:] = values
            ledger.rows, ledger.schema = old_rows, old_schema
        except BaseException as rollback_error:
            raise HorizonPublicationUncertain(
                'Horizon publication restoration failed; inspect state and do not retry automatically.'
            ) from rollback_error
        raise


def publish_horizon_selection(stores, ledger, projection, source_version, selection, *,
                              effective_sync, recording, expected_draft_digest,
                              actor=None, check_cancel=None):
    """Rebuild full choices, preserve retained metadata, then publish under caller locks.

    Requires an already aligned ledger, even for empty stores. No implicit sync,
    identity initialization, settings change, persistence or automatic selection.
    The expected digest is a freshness precondition, not authorization. A no-op
    preserves object/row identities and emits no new IDs, timestamps or evidence.
    """
    if check_cancel is None:
        check_cancel = lambda: None
    elif not callable(check_cancel):
        raise ValueError('Cancellation hook must be callable or None.')
    check_cancel()
    if type(ledger) is not HorizonIdentityLedger:
        raise ValueError('Publication requires an existing aligned horizon ledger; inspect entries first.')
    fields = tuple(HORIZON_FIELDS.values())
    if (type(stores) is not dict or any(type(stores.get(field)) is not list for field in fields)
            or len({id(stores[field]) for field in fields}) != len(fields)):
        raise ValueError('Publication requires distinct built-in horizon lists; cross-horizon aliases are unsafe.')
    if (not isinstance(expected_draft_digest, str) or len(expected_draft_digest) != 64
            or any(c not in '0123456789abcdef' for c in expected_draft_digest)):
        raise ValueError('Publication requires the exact full draft digest.')
    draft = build_horizon_preservation_draft(stores, ledger, projection, source_version, selection,
        effective_sync=effective_sync, recording=recording, check_cancel=check_cancel)
    if draft['draft_digest'] != expected_draft_digest:
        raise ValueError('Full draft changed; inspect and select again before publication.')

    used = {row['entry_id'] for entries in ledger.rows.values() for row in entries}
    rows, texts, changes = dict(ledger.rows), {}, {}
    schema = ledger.schema
    has_incoming = any(part['counts']['included'] for part in draft['horizons'].values())
    event = (make_write_evidence('hierarchy', 'hierarchy_sync', actor=actor,
                 source_id='hierarchical_tasks', source_version=source_version)
             if has_incoming and recording == 'record' else None)
    for horizon, part in draft['horizons'].items():
        check_cancel()
        field = HORIZON_FIELDS[horizon]
        prepared, new_ids = [], []
        for item in part['entries']:
            if item['kind'] == 'retained':
                prepared.append(copy.deepcopy(item['entry']))
            else:
                row = {'entry_id': _fresh_id(used), 'text': item['text'], 'revision': 1, 'goal_uid': None}
                new_ids.append(row['entry_id'])
                if event is not None:
                    row['provenance'] = updated_provenance(None, event, content_changed=True, created=True)
                    schema = PROVENANCE_IDENTITY_SCHEMA
                prepared.append(row)
        if prepared == ledger.rows[field]:
            continue
        rows[field] = prepared
        values = [row['text'] for row in prepared]
        text_changed = values != stores[field]
        if text_changed:
            texts[field] = values
        retained = [item['entry']['entry_id'] for item in part['entries'] if item['kind'] == 'retained']
        changes[horizon] = {'text_changed': text_changed, 'identity_changed': True,
            'counts': copy.deepcopy(part['counts']), 'retained_ids': retained, 'new_ids': new_ids,
            'removed_ids': [row['entry_id'] for row in ledger.rows[field] if row['entry_id'] not in retained]}

    candidate_stores = dict(stores, **texts)
    # Validate the full future state, including untouched horizons, before effects.
    HorizonIdentityLedger.validate_saved({'schema_version': schema, 'rows': rows}, candidate_stores)
    candidate_ledger = copy.copy(ledger)
    candidate_ledger.rows, candidate_ledger.schema = rows, schema
    after = build_horizon_refresh_preview(candidate_stores, candidate_ledger, projection, source_version,
        effective_sync=effective_sync, recording=recording, limit=1)
    result = {'schema_version': PUBLICATION_SCHEMA, 'changed': bool(changes),
        'source_version': source_version, 'draft_digest': draft['draft_digest'],
        'before_snapshot_version': draft['snapshot_version'], 'after_snapshot_version': after['snapshot_version'],
        'effective_sync': effective_sync, 'recording': recording, 'horizons': changes,
        'durable': False, 'scope': 'in_memory_under_caller_locks'}
    check_cancel()
    # Recheck after the last cooperative cancellation point; callbacks grant no
    # permission to publish over intervening metadata/list/schema changes.
    current = build_horizon_refresh_preview(stores, ledger, projection, source_version,
        effective_sync=effective_sync, recording=recording, limit=1)
    if current['snapshot_version'] != draft['snapshot_version']:
        raise ValueError('Horizon snapshot changed during preparation; nothing published.')
    if changes:
        _publish_prepared(stores, ledger, texts, rows, schema)
    return result


def horizon_append_snapshot_version(stores, ledger):
    """Read an aligned full ledger without sync or inferred identity; caller owns locks."""
    fields = set(HORIZON_FIELDS.values())
    if (type(ledger) is not HorizonIdentityLedger or not valid_uid(ledger.epoch)
            or type(stores) is not dict or set(stores) != fields
            or any(type(values) is not list or any(type(text) is not str for text in values)
                   for values in stores.values())
            or len({id(values) for values in stores.values()}) != len(fields)):
        raise ValueError('Append requires an aligned ledger and distinct built-in horizon lists.')
    saved = ledger.export()
    HorizonIdentityLedger.validate_saved(saved, stores)
    payload = {'stores': stores, 'identity': saved, 'epoch': ledger.epoch}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def publish_horizon_append(stores, ledger, field, incoming, *, normalize_item,
                           expected_snapshot_version, limit=None, recording='off',
                           actor=None, check_cancel=None):
    """Opt-in service for an admitted append; no runtime/default change or new executor.

    Caller holds settings/GOAL locks and supplies the existing pure normalizer and
    already parsed incoming list. First normalized, case-insensitive occurrence
    wins; retain the legacy ``[-limit:]`` slice (including zero/negative values).
    Source ordinals identify survivors, never text-based historical inference.
    Normalization of an existing entry retains identity/origin, increments its
    revision and clears stale content-writer claims. Only new retained entries
    can receive append-origin evidence. Persistence/admission remain caller-owned.
    """
    if (field not in HORIZON_FIELDS.values() or type(incoming) is not list
            or any(type(text) is not str for text in incoming)
            or (limit is not None and type(limit) is not int)
            or recording not in ('off', 'record') or not callable(normalize_item)
            or (check_cancel is not None and not callable(check_cancel))):
        raise ValueError('Invalid horizon append field, parsed items, policy or callbacks.')
    check_cancel = check_cancel if check_cancel is not None else lambda: None
    incoming = list(incoming)
    check_cancel()
    before_version = horizon_append_snapshot_version(stores, ledger)
    if before_version != expected_snapshot_version:
        raise ValueError('Horizon append snapshot changed; inspect again before publication.')
    # Freeze before callbacks, including a supplied normalizer, can intervene.
    before = copy.deepcopy(ledger.rows[field])
    seen, candidates, omissions = {}, [], []
    for source, values in (('retained', [row['text'] for row in before]), ('incoming', incoming)):
        for index, text in enumerate(values):
            check_cancel()
            value = normalize_item(text)
            if type(value) is not str:
                raise ValueError('The existing memory normalizer must return text.')
            key = value.lower()
            item = {'source': source, 'index': index}
            if not key:
                omissions.append(dict(item, reason='empty'))
            elif key in seen:
                omissions.append(dict(item, reason='duplicate', winner=dict(seen[key])))
            else:
                seen[key] = dict(item)
                candidates.append(dict(item, text=value))
    selected = candidates if limit is None else candidates[-limit:]
    kept = {(item['source'], item['index']) for item in selected}
    omissions.extend(dict(source=item['source'], index=item['index'], reason='cap')
                     for item in candidates if (item['source'], item['index']) not in kept)

    used = {row['entry_id'] for entries in ledger.rows.values() for row in entries}
    prepared, retained, new_ids, normalized = [], [], [], []
    event = None
    if recording == 'record' and any(item['source'] == 'incoming' for item in selected):
        event = make_write_evidence('explicit', 'append', actor=actor,
            source_id='horizon_store:' + field, source_version='sha256:' + before_version)
    for item in selected:
        check_cancel()
        if item['source'] == 'retained':
            row = copy.deepcopy(before[item['index']])
            retained.append(row['entry_id'])
            if row['text'] != item['text']:
                normalized.append(row['entry_id'])
                row['text'], row['revision'] = item['text'], row['revision'] + 1
                if 'provenance' in row:
                    row['provenance'] = updated_provenance(row['provenance'], None, content_changed=True)
        else:
            row = {'entry_id': _fresh_id(used), 'text': item['text'], 'revision': 1, 'goal_uid': None}
            new_ids.append(row['entry_id'])
            if event is not None:
                row['provenance'] = updated_provenance(None, event, content_changed=True, created=True)
        prepared.append(row)
    for item in omissions:
        if item['source'] == 'retained':
            item['entry_id'] = before[item['index']]['entry_id']
        winner = item.get('winner')
        if winner:
            winner['retained_after_cap'] = (winner['source'], winner['index']) in kept
            if winner['source'] == 'retained':
                winner['entry_id'] = before[winner['index']]['entry_id']

    rows, schema = dict(ledger.rows), ledger.schema
    changed = prepared != before
    if changed:
        rows[field] = prepared
        if event is not None:
            schema = PROVENANCE_IDENTITY_SCHEMA
    values = [row['text'] for row in prepared]
    candidate_stores = dict(stores, **{field: values})
    candidate = copy.copy(ledger)
    candidate.rows, candidate.schema = rows, schema
    after_version = horizon_append_snapshot_version(candidate_stores, candidate)
    result = {'schema_version': APPEND_SCHEMA, 'changed': changed, 'field': field,
        'policy': 'preserve', 'recording': recording, 'limit': limit,
        'before_snapshot_version': before_version, 'after_snapshot_version': after_version,
        'before': before, 'after': copy.deepcopy(prepared), 'retained_ids': retained,
        'new_ids': new_ids, 'normalized_ids': normalized,
        'removed_ids': [row['entry_id'] for row in before if row['entry_id'] not in retained],
        'omissions': omissions, 'durable': False, 'scope': 'in_memory_under_caller_locks'}
    check_cancel()
    if horizon_append_snapshot_version(stores, ledger) != before_version:
        raise ValueError('Horizon append snapshot changed during preparation; nothing published.')
    if changed:
        _publish_prepared(stores, ledger, {field: values}, rows, schema)
    return result
