"""Explicit result handoff from a linked temporary reviewer to its own parent.

The child never gains a parent write capability. An operator previews a bounded
excerpt, then separately saves it as reference data in the existing Chat ledger.
"""
from copy import deepcopy
import re

from aurora_chat_catalog import ID
from aurora_chat_context import MAX_CONFIG_BYTES, context_view, normalize_context
from aurora_chat_context_sharing import _label, _snapshot
from aurora_chat_settings import digest
from aurora_chat_worker_material import WORKER_ID, child_request, input_identity
from aurora_chat_reader_policy import TASK_SCHEMA
from aurora_execution_history import canonical
from aurora_input_recovery import is_digest, identity_key


SCHEMA = 'aurora.reviewer-handoff.v1'
READS = ('preview_reviewer_handoff','inspect_reviewer_handoff')
ACTIONS = (*READS,'save_reviewer_handoff')


def _event(value):
    return (type(value) is dict and set(value)=={'event_id','event_hash'}
            and type(value['event_id']) is str and re.fullmatch('h-[0-9a-f]{64}',value['event_id'])
            and is_digest(value['event_hash']))


def checked_handoff(value):
    """The caller identifies an exact excerpt. Never accept supplied replacement text."""
    if (type(value) is not dict or set(value)!={'worker_id','final','offset','length','excerpt_sha256'}
            or type(value['worker_id']) is not str or not WORKER_ID.fullmatch(value['worker_id'])
            or not _event(value['final']) or not is_digest(value['excerpt_sha256'])
            or type(value['offset']) is not int or not 0<=value['offset']<=2**31-1
            or type(value['length']) is not int or not 1<=value['length']<=2048):
        raise ValueError('Use a reviewer, the exact final answer and 1–2,048 selected characters.')
    return deepcopy(value)


def handoff_selection(excerpt, start=0, length=None):
    """Build an intent from all or part of one read_reviewer_result observation."""
    text=excerpt['text']
    if type(start) is not int:raise ValueError('Use an integer character offset.')
    if length is None:length=len(text)-start
    if (type(start) is not int or type(length) is not int or start<0 or not 1<=length<=2048
            or start+length>len(text) or not text[start:start+length].strip()):
        raise ValueError('Select nonempty text within this answer page.')
    return checked_handoff(dict(worker_id=excerpt['worker_id'],final=excerpt['result_reference']['final'],
        offset=excerpt['offset']+start,length=length,excerpt_sha256=digest(text[start:start+length])))


def handoff_id(scope, selection):
    """One historical receipt per parent, answer and exact range, across reopens."""
    return 'handoff-'+digest([SCHEMA,scope,selection])


def handoff_label(selection):
    first=selection['offset']+1
    last=first+selection['length']-1
    return f"Review {selection['worker_id'][-12:]} · characters {first}–{last}"


def _source(catalog, scope, selection, ref):
    from aurora_chat_history import event_identity
    if (type(ref) is not dict or set(ref)!={'catalog_id','child_id','task_id','entry_id','attempt',
                                          'final','terminal','answer_sha256','answer_chars'}
            or ref['catalog_id']!=scope['catalog_id'] or ref['child_id']==scope['chat_id']
            or ref['child_id']!=catalog._chat_id(child_request(selection['worker_id']))
            or type(ref['task_id']) is not str or not re.fullmatch('reader-[0-9a-f]{64}',ref['task_id'])
            or not is_digest(ref['entry_id']) or type(ref['attempt']) is not int or ref['attempt']<1
            or ref['final']!=selection['final'] or not _event(ref['terminal'])
            or not is_digest(ref['answer_sha256']) or type(ref['answer_chars']) is not int
            or ref['answer_chars']<selection['offset']+selection['length']):
        raise ValueError('The selected excerpt does not identify the exact linked reviewer result.')
    child=dict(catalog_id=ref['catalog_id'],chat_id=ref['child_id'])
    if (ref['entry_id']!=identity_key(input_identity(selection['worker_id']))
            or ref['task_id']!='reader-'+digest([TASK_SCHEMA,child,ref['entry_id']])
            or ref['terminal']['event_id']!=event_identity(child,'reader_terminal',[ref['task_id'],ref['attempt']])
            or (selection['length']==ref['answer_chars'] and selection['excerpt_sha256']!=ref['answer_sha256'])):
        raise ValueError('The result does not match its terminal or complete answer.')


def validate_record(catalog,scope,before,payload):
    """Prove a single reference append using only this immutable parent revision."""
    record=payload['reference_copy']
    if (type(record) is not dict or set(record)!={'schema','handoff','result_reference','version',
                                                 'review_sha256','target_index'}
            or record['schema']!=SCHEMA or not is_digest(record['review_sha256'])
            or not is_digest(record['version']) or type(record['target_index']) is not int
            or record['target_index']!=len(before['references'])):
        raise ValueError('Invalid reviewer handoff metadata.')
    selection=checked_handoff(record['handoff'])
    _source(catalog,scope,selection,record['result_reference'])
    after=payload['config']
    if (payload['request_id']!=handoff_id(scope,selection) or before['instructions']!=after['instructions']
            or len(after['references'])!=len(before['references'])+1
            or after['references'][:-1]!=before['references']):
        raise ValueError('A handoff can only add a reference to its parent.')
    ref=after['references'][-1]
    if (ref['label']!=handoff_label(selection) or len(ref['text'])!=selection['length']
            or digest(ref['text'])!=selection['excerpt_sha256']
            or any(_label(ref)==_label(v) for v in before['references'])):
        raise ValueError('The saved reference is not the selected reviewer excerpt.')


def lineage(record,index):
    if record['target_index']!=index:return {}
    selection=record['handoff']
    return dict(reviewer_result=dict(worker_id=selection['worker_id'],offset=selection['offset'],
                length=selection['length'],excerpt_sha256=selection['excerpt_sha256'],
                result_reference=deepcopy(record['result_reference'])))


def _review(scope, target, usage, selection, excerpt, controller):
    from aurora_chat_history import MAX_BYTES, MAX_EVENTS, context_revision_payload
    text=excerpt['text']
    if (len(text)!=selection['length'] or not text.strip() or digest(text)!=selection['excerpt_sha256']
            or excerpt['offset']!=selection['offset'] or excerpt['parent_id']!=scope['chat_id']
            or excerpt['worker_id']!=selection['worker_id'] or excerpt['event_id']!=selection['final']['event_id']
            or excerpt['event_hash']!=selection['final']['event_hash']):
        raise ValueError('Read the exact accepted excerpt again. No substitution is allowed.')
    config=deepcopy(target['config'])
    member=dict(label=handoff_label(selection),text=text)
    index=len(config['references'])
    issues=[]
    if any(_label(v)==_label(member) for v in config['references']):issues.append('label_conflict')
    if index>=8:issues.append('reference_limit')
    config['references'].append(member)
    size=len(canonical(config))
    if size>MAX_CONFIG_BYTES:issues.append('byte_limit')
    request=handoff_id(scope,selection)
    record=dict(schema=SCHEMA,handoff=selection,result_reference=excerpt['result_reference'],
                version=excerpt['version'],target_index=index,review_sha256='0'*64)
    required=len(canonical(context_revision_payload(scope,target,config,request,record)))
    if usage[0]>=MAX_EVENTS or required>MAX_BYTES-usage[1]:issues.append('history_capacity')
    view=dict(schema=SCHEMA,scope=scope,request_id=request,handoff=selection,version=record['version'],
              result_reference=record['result_reference'],target_version=target['version'],
              target_revision=target['revision'],target_reference=target['reference'],
              reference_label=member['label'],target_index=index,reference_count_after=index+1,
              saved_bytes_before=len(canonical(target['config'])),saved_bytes_after=size,
              history_bytes_required=required,history_events_available=MAX_EVENTS-usage[0],
              history_bytes_available=MAX_BYTES-usage[1],issues=issues,save_available=not issues,
              save_status='not_recorded',parent_injection=False,runtime_activation=False,
              queue_changed=False,instructions_changed=False,replay_attempted=False)
    view['review_sha256']=record['review_sha256']=digest([SCHEMA,controller,view,digest(config)])
    return view,config,record


def reviewer_handoff(workers,parent_id,action,fields,*,controller,check,work_token):
    """Inspect existing evidence first. Only a fresh approval may append to the parent."""
    if action not in ACTIONS or type(parent_id) is not str or not ID.fullmatch(parent_id):
        raise ValueError('Select the original parent and a handoff operation.')
    selection=checked_handoff(fields['handoff'])
    version=fields.get('version')
    commit=action=='save_reviewer_handoff'
    inspect=action=='inspect_reviewer_handoff'
    if (not inspect and not is_digest(version)) or (commit and not is_digest(fields.get('review_sha256'))):
        raise ValueError('An exact reviewer version and approval are required.')
    check();work_token.check()
    catalog=workers.owner
    with catalog._lock:
        workers._authorized(writing=commit)
        scope=dict(catalog_id=catalog._marker['catalog_id'],chat_id=parent_id)
        request=handoff_id(scope,selection)
        target,prior,usage=_snapshot(catalog,parent_id,request=request)
        work_token.check()
        common=dict(schema=SCHEMA,scope=scope,request_id=request,handoff=selection,
                    instructions_changed=False,queue_changed=False,parent_injection=False,
                    runtime_activation=False,replay_attempted=False,save_available=False)
        if prior:
            old=prior['payload'].get('reference_copy') or {}
            if (old.get('schema')!=SCHEMA or old.get('handoff')!=selection
                    or (commit and (old.get('version')!=version or old.get('review_sha256')!=fields['review_sha256']))):
                raise ValueError('An earlier context request has a different intent. No new work was submitted.')
            receipt=catalog.open_history(parent_id)._receipt(prior,duplicate=True)
            return dict(common,save_status='confirmed',receipt=receipt,version=old['version'],
                        review_sha256=old['review_sha256'],result_reference=old['result_reference'],
                        reference=context_view(scope,prior)['reference'],target_index=old['target_index'])
        if inspect:
            return dict(common,save_status='not_recorded',receipt=None,reference=None)
        if commit:workers._idle()
        answer=workers.read_result(parent_id,selection['worker_id'],version,
                                   offset=selection['offset'],limit=selection['length'])
        work_token.check()
        _source(catalog,scope,selection,answer['result_reference'])
        preview,config,record=_review(scope,target,usage,selection,answer,controller)
        if not commit:return preview
        if fields['review_sha256']!=preview['review_sha256'] or not preview['save_available']:
            raise ValueError('The parent or review changed. Read and preview the excerpt again.')
        workers._idle()
        work_token.check()
        history=catalog.open_history(parent_id)
        state=history._load()
        catalog._authorize_chat(parent_id,'context')
        work_token.check()
        result=history._save_context_revision(state,normalize_context(config),expected_version=target['version'],
                                              request_id=request,reference_copy=record)
        return dict(common,save_status='confirmed',receipt=result['receipt'],version=version,
                    review_sha256=record['review_sha256'],result_reference=record['result_reference'],
                    reference=result['context']['reference'],target_index=record['target_index'])
