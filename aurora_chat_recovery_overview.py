"""Read-only restart evidence and separate, explicit navigation to an owner.

One catalog lease protects cooperating owners. The view is an observation, never
an admission, retry token, repair, provider session or direct filesystem verdict.
"""
from collections import Counter
import hashlib
import os
from pathlib import Path

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_context import context_view
from aurora_chat_context_projection import reference
from aurora_chat_history import existing_history_state, MAX_BYTES as HISTORY_BYTES, MAX_EVENTS
from aurora_chat_inputs import delivery_disagreement, recorded_attempts, validate_stored_input
from aurora_chat_settings import digest
from aurora_chat_worker_records import STAGES, receipt
from aurora_execution_history import canonical, ordinary
from aurora_input_recovery import (ACTIVE, MAX_BYTES, InputRecovery, decode_recovery_document,
                                   identity_key, is_digest, phase_after_reopen)

SCHEMA = 'aurora.chat-recovery-overview.v1'
TARGET_SCHEMA = 'aurora.chat-recovery-target.v1'
PAGE_LIMIT = 25
RESULT_LIMIT = 32768


def _queue_bytes(path):
    """Check the exact bounded file before opening and again after the read."""
    try:before=ordinary(path)
    except FileNotFoundError:return None
    if before.st_nlink!=1 or not 0<before.st_size<=MAX_BYTES:
        raise ChatCatalogBlocked('Unsafe or oversized Chat recovery document.')
    with path.open('rb') as source:
        opened=os.fstat(source.fileno())
        if not os.path.samestat(before,opened) or opened.st_nlink!=1:
            raise ChatCatalogBlocked('Recovery file identity changed while opening it.')
        raw=source.read(MAX_BYTES+1)
    after=ordinary(path)
    if (not os.path.samestat(opened,after) or after.st_nlink!=1 or
            len(raw)!=before.st_size or after.st_size!=len(raw) or
            after.st_mtime_ns!=before.st_mtime_ns):
        raise ChatCatalogBlocked('Recovery file changed during inspection.')
    return raw


def _queue(catalog, scope, token):
    """Validate the existing document and its binding without acquiring a lease."""
    chat=scope['chat_id']
    slot=catalog._rows[chat]['metadata']['slots']['queue']
    path=Path(slot['path'])/'chat-input-recovery.json'
    channel=catalog._inputs.get(chat)
    if channel and channel.closed:channel=None
    if channel:
        if channel.faulted or channel.scope!=scope or channel.path!=path:
            raise ChatCatalogBlocked('Chat input owner unavailable or changed.')
        channel._check_lease()
    lock=path.with_suffix('.lock')
    if os.path.lexists(lock):ordinary(lock)
    raw=_queue_bytes(path)
    info={}
    if raw is None:
        rows={};tombstones={}
    else:
        if not os.path.lexists(lock):
            raise ChatCatalogBlocked('Recovery lease file missing. No automatic recreation.')
        saved=decode_recovery_document(raw)
        def validate(row):
            token.check()
            value=validate_stored_input(row,scope)
            profile=('edit' if 'workspace_edit_task' in value else 'workspace' if 'workspace_task' in value
                     else 'reader' if 'reader_task' in value else 'ordinary')
            task=value.get('workspace_task') or value.get('reader_task') or {}
            info[identity_key(row['original_identity'])]=(profile,task.get('task_id'))
        rows=InputRecovery.validate_snapshot(saved,binding_id=digest(scope),entry_validator=validate)
        tombstones=saved.get('tombstones',{})
    pending={}
    active=None
    if channel:
        recovery=channel._recovery
        with recovery.lock:
            recovery.require_open()
            if rows!=recovery.rows or tombstones!=recovery.tombstones:
                raise ChatCatalogBlocked('Saved queue differs from the live owner.')
            pending={entry:n for n,entry in enumerate(channel._pending,1)}
            claim=channel._active_claim
            if claim is not None and not claim.closed:active=(claim.entry_id,claim.attempt)
    return rows,info,pending,active,set(tombstones),dict(input_owner_open=bool(channel),document_present=raw is not None,
        document_bytes=len(raw) if raw else 0,retained_inputs=len(rows),tombstones=len(tombstones),
        queued_here=len(pending)),(hashlib.sha256(raw).hexdigest() if raw else None)


def _confirmed(state,entry,row,profile,task_id):
    """Return only a reference whose terminal and recovery attempt agree."""
    original=state.get('inputs',{}).get(entry)
    if (not original or not row['request_started'] or
            canonical(original['payload']['input']).decode()!=row['text']):return None
    if profile=='ordinary':
        turn=state['turns'].get(row['turn_id'])
        answer=state['responses'].get(row['turn_id'])
        if (turn and answer and turn['anchor']['entry_id']==entry and
                turn['anchor']['attempt']==row['attempt'] and turn['anchor']['identity']==row['identity']
                and turn['last']['sequence']==row['sequence'] and turn['last']['phase']=='responded'):
            return reference(answer)
        return None
    if profile=='reader':
        from aurora_chat_reader_lifecycle import task_turn_id
        lives=state.get('reader_lifecycle',{})
    else:
        from aurora_chat_workspace_lifecycle import task_turn_id
        lives=state.get('workspace_lifecycle',{})
    life=lives.get((task_id,row['attempt']))
    if not life or not life['terminal'] or not life['final']:return None
    binding=life['binding'];terminal=life['terminal']['payload']
    if (binding['entry_id']==entry and binding['identity']==row['identity']
            and task_turn_id(binding)==row['turn_id'] and terminal['sequence']==row['sequence']
            and terminal['outcome']==('proposed' if profile=='edit' else 'accepted')
            and terminal['request_started'] and terminal['final_reference']==reference(life['final'])):
        return reference(life['final'])
    return None


def _inputs(state, rows, info, pending, active, opened):
    attempts=recorded_attempts(state)
    for index,(entry,row) in enumerate(rows.items()):
        profile,task=info[entry]
        phase=row['phase']
        outcome=phase
        original=None
        issue=delivery_disagreement(state,attempts,entry,row)
        if issue=='response_unacknowledged':
            outcome='response_gap'
            event=state['responses'].get(row['turn_id']) or state['inputs'][entry]
            original=reference(event)
        elif issue:
            outcome='submission_gap' if issue=='submission_gap' else 'delivery_conflict'
            original=reference(state['inputs'][entry])
        elif phase=='queued':
            outcome=('queued' if entry in pending else 'queue_gap') if opened else 'held_on_open'
        elif phase in ACTIVE:
            outcome=('active_claim' if active==(entry,row['attempt']) else 'uncertain') if opened else 'uncertain_on_open'
        elif phase=='responded':
            original=_confirmed(state,entry,row,profile,task)
            outcome=('proposal_confirmed' if profile=='edit' else 'response_confirmed') if original else 'response_gap'
        yield dict(kind='input',profile=profile,entry_id=entry,attempt=row['attempt'],recorded_phase=phase,
            on_reopen=phase_after_reopen(phase),status=outcome,request_started=row['request_started'],
            fifo_position=pending.get(entry),queue_index=index,original=original,conflict=issue)


def _edits(state):
    """Chat-side evidence only. Never restart a direct owner to fill a gap."""
    applications=state.get('edit_applications',{})
    for life in state.get('workspace_lifecycle',{}).values():
        event=life['final']
        if not event or event['kind']!='chat_workspace_edit_candidate':continue
        app=event['payload']['candidate']['application_id']
        saved=applications.get(app)
        terminal=life['terminal']
        status='proposal_only' if terminal and terminal['payload']['outcome']=='proposed' else 'proposal_unconfirmed'
        if saved:
            status='application_gap' if not saved['result'] else saved['result']['payload']['outcome']
        yield dict(kind='edit',status=status,entry_id=life['binding']['entry_id'],attempt=life['binding']['attempt'],application_id=app,
            candidate=reference(event),intent=reference(saved['intent']) if saved else None,
            result=reference(saved['result']) if saved and saved['result'] else None)


def _reviewers(catalog,chat):
    """Journal relationships only. Resolving a child would open its own queue."""
    for wid,worker in catalog._workers.items():
        if worker['parent_id']!=chat:continue
        confirmed=[s for s in STAGES if receipt(worker,s)]
        incomplete=[s for s in STAGES if s in worker['steps'] and not receipt(worker,s)]
        status='review_gap' if incomplete else 'review_'+(confirmed[-1] if confirmed else 'gap')
        yield dict(kind='reviewer',worker_id=wid,child_id=worker['child_id'],
                   status=status,confirmed_steps=confirmed,incomplete_steps=incomplete)


def _context(scope,state):
    latest=state.get('context_latest')
    if not latest:return
    view=context_view(scope,latest)
    yield dict(kind='context',status='saved_context',revision=view['revision'],
               original=reference(latest),reference_count=len(view['config']['references']),
               config_bytes=len(canonical(view['config'])))
    for event in reversed(state['events']):
        if event['kind']!='chat_context_revision':continue
        record=event['payload'].get('reference_copy')
        if not record:continue
        yield dict(kind='context',status='handoff_saved' if 'handoff' in record else 'copy_saved',
                   revision=event['payload']['revision'],original=reference(event),latest=event is latest)


def _priority(row):
    status=row['status']
    if status in ('uncertain','uncertain_on_open','queue_gap','response_gap','application_gap','delivery_conflict','submission_gap',
                  'proposal_unconfirmed','review_gap','review_dispatch'):return 0
    if status in ('held','held_on_open','active_claim','queued','failed','not_sent','cancelled'):return 1
    if status in ('proposal_only','review_ready','review_result'):return 2
    return 3


def _history_links(state,items):
    """Locate the strongest local event for a row. Never follow a child or a file."""
    by_id={e['event_id']:e for e in state.get('events',())}
    for row in items:
        target=row.get('result') or row.get('intent') or row.get('candidate') or row.get('original')
        if target:
            event=by_id.get(target['event_id'])
            if not event or reference(event)!=target:
                raise ChatCatalogBlocked('Recovery reference no longer matches this history.')
        else:
            event=state.get('inputs',{}).get(row.get('entry_id'))
        if event:
            row['history_link']=dict(reference(event),sequence=event['seq'],kind=event['kind'])


def owner_target(row):
    """Exact visible identity plus the whole observed row. No execution permission."""
    field={'input':'entry_id','edit':'application_id','reviewer':'worker_id'}.get(row.get('kind'))
    if not field or row.get('owner_available') is not True:return None
    return dict(kind=row['kind'],record_id=row[field],row_sha256=digest(row))


def checked_owner_target(value):
    from aurora_chat_worker_material import WORKER_ID
    if (type(value) is not dict or set(value)!={'kind','record_id','row_sha256'}
            or not is_digest(value['row_sha256']) or type(value['record_id']) is not str):
        raise ValueError('Select the exact observed recovery row.')
    kind,key=value['kind'],value['record_id']
    if not ((kind=='input' and is_digest(key)) or (kind=='reviewer' and WORKER_ID.fullmatch(key))
            or (kind=='edit' and key.startswith('chat-edit-') and is_digest(key[10:]))):
        raise ValueError('Invalid recovery target kind or identity.')
    return value


def _inventory(catalog,chat,controller,token):
    """One verified snapshot while holding the catalog lock. No queue acquisition."""
    scope,state=existing_history_state(catalog,chat)
    state=state or {}
    token.check()
    rows,info,pending,active,tombstones,queue,file_hash=_queue(catalog,scope,token)
    inputs=list(_inputs(state,rows,info,pending,active,queue['input_owner_open']))
    by_entry={r['entry_id']:r for r in inputs}
    items=[*inputs,*_edits(state),*_reviewers(catalog,chat),*_context(scope,state)]
    for entry,event in state.get('inputs',{}).items():
        if entry not in rows and entry not in tombstones:
            items.append(dict(kind='input',entry_id=entry,status='queue_gap',original=reference(event)))
    _history_links(state,items)
    for item in items:
        source=by_entry.get(item.get('entry_id'))
        item['owner_available']=bool(item['kind']=='reviewer' or
            (source and (item['kind']=='input' or (item['kind']=='edit' and source['profile']=='edit'
                and source['attempt']==item['attempt'] and not source.get('conflict')))))
    items.sort(key=_priority)
    counts=dict(Counter(row['status'] for row in items))
    history=dict(initialized=bool(state),events=len(state.get('events',[])),limit=MAX_EVENTS,
                 payload_bytes=state.get('bytes',0),byte_limit=HISTORY_BYTES,head=state.get('head_hash'))
    epoch=catalog._inputs[chat]._recovery.epoch if queue['input_owner_open'] else None
    current=digest([SCHEMA,controller,scope,queue,epoch,file_hash,history,items])
    header=dict(schema=SCHEMA,scope=scope,queue=queue,history=history,counts=counts,
                version=current,total_rows=len(items),read_only=True,
                queue_opened=False,model_request=False,replay_attempted=False,
                execution_authorized=False,direct_service_checked=False,child_queues_opened=False)
    return header,items,rows


def recovery_overview(catalog,chat,*,offset,limit,version,controller,token):
    """Bounded current page tied to both controller and exact evidence, with no replay."""
    if (type(offset) is not int or not 0<=offset<=2**31-1 or type(limit) is not int or not 1<=limit<=PAGE_LIMIT
            or (version is None and offset!=0) or (version is not None and not is_digest(version))):
        raise ValueError('Refresh from the first page or use the exact recovery observation version.')
    token.check()
    with catalog._lock:
        header,items,_=_inventory(catalog,chat,controller,token)
        if version is not None and version!=header['version']:
            raise ValueError('Recovery evidence changed. Refresh from page one.')
        if offset>len(items):raise ValueError('Recovery page is out of range.')
        header['offset']=offset
        page=items[offset:offset+limit]
        while True:
            end=offset+len(page)
            result=dict(header,rows=page,next_offset=end if end<len(items) else None)
            if len(canonical(result))<=RESULT_LIMIT:break
            if len(page)<=1:raise ValueError('One recovery row exceeds the observation limit.')
            page.pop()
        token.check()
        return result


def open_recovery_target(runtime,catalog,chat,*,offset,version,target,acknowledge_open,controller,token):
    """Acquire only the selected queue after explicit consent and fresh evidence checks."""
    checked_owner_target(target)
    if acknowledge_open is not True or not is_digest(version) or type(offset) is not int or offset<0:
        raise ValueError('Confirm opening the selected owner using the observed version and row.')
    token.check()
    with catalog._lock:
        header,items,rows=_inventory(catalog,chat,controller,token)
        if (header['version']!=version or offset>=len(items) or owner_target(items[offset])!=target):
            raise ValueError('Recovery evidence changed. Refresh the overview and choose the exact record again.')
        item=items[offset]
        queue_id=item['child_id'] if item['kind']=='reviewer' else chat
        old=catalog._inputs.get(queue_id)
        was_open=old is not None and not old.closed
        token.check()
        result=dict(schema=TARGET_SCHEMA,scope=header['scope'],target=target,version=version,offset=offset,
                    queue_id=queue_id,was_open=was_open,execution_authorized=False,model_request=False,
                    direct_service_checked=False,replay_attempted=False)
        if item['kind']=='reviewer':
            from aurora_chat_workers import TemporaryReviewers
            workers=catalog._worker_control or TemporaryReviewers(runtime,catalog)
            view=workers.inspect(chat,item['worker_id'])
            if view['child_id']!=queue_id or view['worker_id']!=item['worker_id'] or view['parent_id']!=chat:
                raise ChatCatalogBlocked('Reviewer relationship changed during inspection.')
            result['reviewer']=view
        else:
            entry=item['entry_id']
            expected=dict(rows[entry])
            if not was_open:
                phase=phase_after_reopen(expected['phase'])
                if phase!=expected['phase']:expected.update(phase=phase,revision=expected['revision']+1)
            channel=catalog.open_inputs(chat)
            current=channel._row(entry)
            if current!=expected:
                raise ValueError('The queue changed during opening. Inspect the current evidence again.')
            result['input']=channel._receipt(entry,current,'inspect')
            if item['kind']=='edit':
                from aurora_chat_workspace_edit_runtime import inspect_workspace_edit
                view=inspect_workspace_edit(catalog,chat,entry,result['input']['version'])
                if ((view.get('candidate') or {}).get('application_id')!=item['application_id']
                        or view.get('candidate_reference')!=item['candidate']):
                    raise ValueError('The selected historical edit has no matching current proposal.')
                result['edit']=view
        channel=catalog._inputs.get(queue_id)
        result['is_open']=channel is not None and not channel.closed
        token.check()
        return result
