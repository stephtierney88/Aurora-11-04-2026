"""Closed reviewer records in the existing catalog mutation journal.

Each admission reserves a step even if its acknowledgement is lost. Only an
exact metadata link may be completed later. This module never creates a Chat,
enqueues an input, reads the parent's conversation or dispatches a model.
"""
import math
import os
import re
import time

from aurora_agent_storage import AgentStorageBlocked, _entries, _file_id, _publish_new, _read
from aurora_chat_catalog import CLIENT_ID, ID, DIGEST, MAX_CHATS, ChatCatalogBlocked
from aurora_chat_context import context_reference, normalize_context
from aurora_chat_settings import digest
from aurora_chat_worker_material import (SCHEMA, PROFILE, checked_spec, child_request,
                                         input_identity, worker_key)
from aurora_execution_history import canonical, ordinary
from aurora_input_recovery import identity_key

PREFIX = 'CHAT_REVIEWER_'
STAGES = ('declare', 'ready', 'dispatch', 'result', 'close')
ACTIVE_LIMIT = 4
RECEIPT = 'aurora.temporary-worker-receipt.v1'
COMMON = {'schema_version', 'event', 'timestamp', 'created_at_epoch', 'session_id',
          'admission_id', 'client_id', 'request_id', 'message_id', 'command_digest', 'replay_attempted'}
EVIDENCE = {
    'declare': {'spec_sha256', 'review_sha256'},
    'ready': {'creation_sha256', 'context_reference', 'input_sha256', 'entry_id', 'task_id', 'plan_sha256'},
    'dispatch': {'binding', 'queued_version'},
    'result': {'binding_sha256', 'final', 'terminal', 'answer_sha256', 'answer_chars'},
    'close': {'state', 'input_sha256', 'attempt'},
}


def _require(ok, message='Uncorrelated temporary reviewer record.'):
    if not ok:
        raise ChatCatalogBlocked(message)


def _hash(v):
    return type(v) is str and DIGEST.fullmatch(v) is not None


def request_id(worker_id, stage):
    return 'tw-' + stage + '-' + worker_id[7:]


def _artifact_path(owner, parent_id, worker_id):
    return owner.root / parent_id / 'artifacts' / (worker_id + '.json')


def validate_admission(owner, event):
    _require(owner.allow_workers, 'This catalog contains temporary reviewers. Enable worker support to reopen it.')
    stage = event['command_name'][len(PREFIX):].lower()
    stamp = event['created_at_epoch']
    _require(stage in STAGES and event['command_name'] == PREFIX + stage.upper()
             and set(event) == COMMON | {'command_name','disposition','reason'}
             and event['replay_attempted'] is False and event['session_id'] == '' and event['reason'] == ''
             and type(stamp) in (float,int) and math.isfinite(stamp) and stamp > 0
             and type(event['timestamp']) is str and type(event['message_id']) is str
             and ID.fullmatch(event['message_id'])
             and re.fullmatch('tw-' + stage + '-[0-9a-f]{64}', event['request_id']),
             'Unsupported temporary reviewer admission or version.')


def _command(owner, parent_id, worker_id, stage, previous, evidence):
    return dict(schema=SCHEMA, catalog_id=owner._marker['catalog_id'], parent_id=parent_id,
                worker_id=worker_id, stage=stage, predecessor=previous, evidence=evidence)


def validate_terminal(owner, event, row):
    admission = row['admission']
    stage = admission['command_name'][len(PREFIX):].lower()
    worker_id = 'worker-' + admission['request_id'][-64:]
    receipt = event.get('receipt')
    _require(set(event) == COMMON | {'status','receipt'} and not row['receipt']
             and event['replay_attempted'] is False and event['status'] == stage
             and all(event[k] == admission[k] for k in ('session_id','message_id','command_digest','admission_id'))
             and type(receipt) is dict and type(receipt.get('evidence')) is dict)
    evidence = receipt['evidence']
    _require(set(evidence) == EVIDENCE[stage])
    command = _command(owner, admission['message_id'], worker_id, stage, receipt.get('predecessor'), evidence)
    expected = dict(command, schema=RECEIPT, terminal=True, status=stage, client_id=CLIENT_ID,
                    request_id=admission['request_id'], message_id=admission['message_id'],
                    mutation_admission_id=admission['admission_id'], command_digest=digest(command),
                    replay_attempted=False)
    if stage == 'declare':
        seal = receipt.get('artifact')
        _require(type(seal) is dict and set(seal) == {'sha256','file_id'} and _hash(seal['sha256'])
                 and all(_hash(v) for v in evidence.values()))
        expected['artifact'] = seal
    elif stage == 'ready':
        context_reference(evidence['context_reference'])
        _require(all(_hash(evidence[k]) for k in ('creation_sha256','input_sha256','entry_id','plan_sha256')))
    elif stage == 'dispatch':
        _require(_hash(evidence['queued_version']) and type(evidence['binding']) is dict)
    elif stage == 'result':
        for ref in (evidence['final'], evidence['terminal']):
            _require(type(ref) is dict and set(ref) == {'event_id','event_hash'}
                     and _hash(ref['event_hash']) and type(ref['event_id']) is str
                     and re.fullmatch(r'h-[a-f0-9]{64}', ref['event_id']))
        _require(_hash(evidence['answer_sha256']) and _hash(evidence['binding_sha256'])
                 and type(evidence['answer_chars']) is int and evidence['answer_chars'] > 0)
    elif stage == 'close':
        _require(evidence['state'] in ('cancelled','expired','failed','uncertain','accepted_result','preparation_unconfirmed','clock_held')
                 and type(evidence['attempt']) is int and evidence['attempt'] >= 0
                 and (evidence['input_sha256'] is None or _hash(evidence['input_sha256'])))
    _require(digest(command) == admission['command_digest'] and canonical(expected) == canonical(receipt))


def receipt(worker, stage):
    return worker['steps'].get(stage, {}).get('receipt')


def _previous(worker, stage):
    if stage == 'declare':
        return None
    if stage == 'close':
        for key in ('result','dispatch','ready','declare'):
            if receipt(worker, key):
                return digest(receipt(worker, key))
        return digest(worker['steps']['declare']['admission'])
    prior = receipt(worker, STAGES[STAGES.index(stage) - 1])
    _require(prior is not None, 'Reviewer stage lacks its required predecessor.')
    return digest(prior)


def _sealed(path):
    """Read only the exact artifact produced by exclusive publication."""
    try:
        return _read(path, exact=True)
    except (AgentStorageBlocked, ValueError, OSError) as exc:
        raise ChatCatalogBlocked('Reviewer artifact unavailable or changed. Retain the original evidence.') from exc


def _read_material(owner, worker):
    parent, wid = worker['parent_id'], worker['worker_id']
    path = _artifact_path(owner, parent, wid)
    proof = receipt(worker, 'declare')
    if proof is None:
        # An interrupted exclusive write is evidence only. Never regenerate it.
        if os.path.lexists(path):
            ordinary(path)
        return None
    value = _sealed(path)
    adm = worker['steps']['declare']['admission']
    _require(set(value) == {'schema','material','created_at','expires_at','monotonic_at'}
             and value['schema'] == SCHEMA and value['created_at'] == adm['created_at_epoch']
             and type(value['monotonic_at']) in (float, int) and math.isfinite(value['monotonic_at'])
             and value['monotonic_at'] >= 0
             and canonical(proof['artifact']) == canonical(dict(sha256=digest(value), file_id=_file_id(path, directory=False))),
             'Reviewer artifact changed or no longer matches its physical identity.')
    data = value['material']
    _require(type(data) is dict and set(data) == {'schema','profile','depth','parent_id','child_id','catalog_id',
        'worker_id','spec','sources','config','config_sha256','parent_plan_sha256','parent_effective',
        'parent_settings_version','child_plan_sha256','entry_id','reader_task'})
    spec = checked_spec(data['spec'])
    _require(data['schema'] == SCHEMA and data['profile'] == PROFILE and data['depth'] == 1
             and data['catalog_id'] == owner._marker['catalog_id'] and data['parent_id'] == parent
             and wid == data['worker_id'] == worker_key(data['catalog_id'], parent, spec)
             and data['child_id'] == worker['child_id'] and data['entry_id'] == identity_key(input_identity(wid))
             and value['expires_at'] == value['created_at'] + spec['lifetime_seconds']
             and digest(normalize_context(data['config'])) == data['config_sha256']
             and proof['evidence'] == dict(spec_sha256=digest(spec), review_sha256=digest(data)),
             'Reviewer scope, lifetime or approved content differs from the declaration.')
    return value


def load_workers(owner, journal, chats):
    """Recover membership before exposing any child, including incomplete creations."""
    workers, managed, expected_files = {}, {}, {}
    allocated = set()
    for row in journal.values():
        adm = row['admission']
        if adm['command_name'] == 'CREATE_CHAT_STORAGE':
            allocated.add(owner._chat_id(adm['request_id']))
            continue
        if not adm['command_name'].startswith(PREFIX):
            continue
        stage = adm['command_name'][len(PREFIX):].lower()
        wid, parent = 'worker-' + adm['request_id'][-64:], adm['message_id']
        if stage == 'declare':
            child = owner._chat_id(child_request(wid))
            _require(wid not in workers and child not in allocated and parent in allocated
                     and chats[parent]['status'] == 'created' and parent not in managed
                     and child not in managed and child != parent, 'Missing or invalid reviewer allocation.')
            managed[child] = wid
            workers[wid] = dict(worker_id=wid, parent_id=parent, child_id=child, steps={})
            expected_files.setdefault(parent, set()).add(wid + '.json')
        w = workers.get(wid)
        _require(w and w['parent_id'] == parent and 'close' not in w['steps'] and stage not in w['steps'])
        prev = _previous(w, stage)
        if row['receipt']:
            _require(row['receipt']['predecessor'] == prev)
        w['steps'][stage] = row
    _require(len(chats.keys() | managed.keys()) <= MAX_CHATS, 'Reviewer storage reservations exceed catalog capacity.')
    _require(owner._managed.items() <= managed.items(), 'Missing managed Chat enrollment.')
    for parent, allowed in expected_files.items():
        _require(_entries(owner.root / parent / 'artifacts', MAX_CHATS) <= allowed,
                 'Unexpected artifact in reviewer parent storage.')
    for chat, row in chats.items():
        metadata = row['metadata'] or {}
        if chat not in managed:
            _require('worker_id' not in metadata, 'Managed child lost its declaration.')
            continue
        wid = managed[chat]
        _require(receipt(workers[wid], 'declare') and row['request_id'] == child_request(wid)
                 and (not metadata or metadata.get('worker_id') == wid), 'Child storage lacks matching enrollment.')
        row['managed_reviewer'] = dict(worker_id=wid, parent_id=workers[wid]['parent_id'])
    for row in journal.values():
        adm = row['admission']
        _require(adm['command_name'] != 'SAVE_CHAT_SETTINGS' or adm['message_id'] not in managed,
                 'Managed child has foreign settings evidence.')
    for w in workers.values():
        artifact = w['artifact'] = _read_material(owner, w)
        child = chats.get(w['child_id'])
        if child and child['metadata']:
            _require(child['metadata']['title'] == artifact['material']['spec']['title'])
        if 'ready' in w['steps']:
            _require(child and child['receipt'], 'Reviewer setup lacks confirmed child storage.')
        if receipt(w, 'ready'):
            evidence = receipt(w, 'ready')['evidence']
            data = artifact['material']
            _require(evidence['creation_sha256'] == digest(child['receipt'])
                     and evidence['entry_id'] == data['entry_id'] and evidence['plan_sha256'] == data['child_plan_sha256']
                     and evidence['task_id'] == data['reader_task']['task_id'])
    return workers, managed


def reserve_step(owner, worker, stage, evidence, *, recover=False):
    """Reserve an exact stage. Retry is for missing metadata receipts only."""
    wid, parent = worker['worker_id'], worker['parent_id']
    command = _command(owner, parent, wid, stage, _previous(worker, stage), evidence)
    key = request_id(wid, stage)
    decision = owner._journal.reserve(canonical(command).decode(), client_id=CLIENT_ID, request_id=key,
                                     command_name=PREFIX + stage.upper(), message_id=parent)
    if decision['decision'] != 'admitted':
        _require(recover and stage in ('ready','result','close') and decision['decision'] == 'duplicate_uncertain',
                 'Reviewer step already reserved. Inspect the existing receipt.')
    return dict(command, schema=RECEIPT, terminal=True, status=stage, client_id=CLIENT_ID, request_id=key,
                message_id=parent, mutation_admission_id=decision['admission_id'],
                command_digest=decision['command_digest'], replay_attempted=False), decision


def complete_step(owner, value):
    _require(owner._journal.record_terminal(value), 'Reviewer receipt is unconfirmed. Inspect before proceeding.')
    owner._refresh()
    _require(receipt(owner._workers[value['worker_id']], value['stage']) == value,
             'Reviewer receipt readback differs.')


def declare(owner, data, check):
    worker = dict(worker_id=data['worker_id'], parent_id=data['parent_id'])
    evidence = dict(spec_sha256=digest(data['spec']), review_sha256=digest(data))
    stamp = time.monotonic()
    value, admission = reserve_step(owner, worker, 'declare', evidence)
    check()
    owner._refresh()
    created = admission['created_at_epoch']
    artifact = dict(schema=SCHEMA, material=data, created_at=created, monotonic_at=stamp,
                    expires_at=created + data['spec']['lifetime_seconds'])
    path = _artifact_path(owner, data['parent_id'], data['worker_id'])
    if not created <= time.time() < artifact['expires_at'] or time.monotonic() - stamp >= data['spec']['lifetime_seconds']:
        raise ChatCatalogBlocked('Reviewer expired during declaration. No child was created.')
    _publish_new(path, artifact)
    check()
    owner._validate_root()
    _require(canonical(_sealed(path)) == canonical(artifact), 'Reviewer artifact publication is unconfirmed.')
    value['artifact'] = dict(sha256=digest(artifact), file_id=_file_id(path, directory=False))
    complete_step(owner, value)
