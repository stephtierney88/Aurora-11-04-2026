"""Bounded, stateless observations over existing scoped Chat owners.

No queue admission, Responses preparation, file-source resolution or provider I/O.
Observation versions are evidence only; they cannot authorize Send or restoration.
"""
from copy import deepcopy
import hashlib
import re

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_context import context_reference,context_view,selected_context
from aurora_chat_context_sharing import reference_lineage
from aurora_chat_context_projection import project_context,metadata_row,reference
from aurora_chat_inputs import checked_identity,checked_plan,decode_input,INPUT_SCHEMA,CONTEXT_INPUT_SCHEMA
from aurora_chat_runtime import _request,RequestPreparationBlocked
from aurora_execution_history import canonical
from aurora_input_recovery import identity_key,is_digest

ACTIONS={'context_shelf','preview_context','read_context_preview','context_request_evidence'}
MAX_RESULT_BYTES=32768


def sha(value):return hashlib.sha256(canonical(value)).hexdigest()


def validate_selection(value,scope=None):
    """Closed draft/input selector; validation neither admits nor reserves identity."""
    if type(value) is not dict:raise ValueError('Use an exact draft or input selection.')
    if value.get('kind')=='input':
        if set(value)!={'kind','entry_id','version'} or not all(is_digest(value[k]) for k in ('entry_id','version')):
            raise ValueError('Exact input identity/version required.')
    elif value.get('kind')=='draft':
        if set(value)!={'kind','identity','text','plan','context_reference'}:raise ValueError('Invalid draft fields.')
        checked_identity(value['identity'])
        if type(value['text']) is not str or not value['text'].strip() or len(value['text'])>8192:
            raise ValueError('Draft text must contain1..8192 characters.')
        if type(value['plan']) is not dict:raise ValueError('Exact frozen plan required.')
        checked_plan(value['plan'],scope or {k:value['plan'].get(k) for k in ('catalog_id','chat_id')})
        if value['context_reference'] is not None:context_reference(value['context_reference'])
    else:raise ValueError('Choose draft or input; no profile downgrade.')
    return deepcopy(value)


def _resolve(channel,selection):
    selection=validate_selection(selection,channel.scope)
    if selection['kind']=='input':
        value=channel.read(selection['entry_id'],selection['version']);row=channel._row(selection['entry_id'],selection['version'])
        reason='unsupported_profile' if value['schema'] not in (INPUT_SCHEMA,CONTEXT_INPUT_SCHEMA) else 'input_not_queued' if row['phase']!='queued' else None
        return value,reason,dict(kind='input',entry_id=selection['entry_id'],input_version=selection['version'],phase=row['phase'])
    key=identity_key(selection['identity']);recovery=channel._recovery
    if key in recovery.rows or key in recovery.tombstones or key in recovery._verified_archive_index():
        raise ValueError('Draft identity already belongs to saved input; inspect its exact input version.')
    value=dict(schema=INPUT_SCHEMA,scope=deepcopy(channel.scope),message=dict(identity=selection['identity'],text=selection['text']),
        plan=selection['plan'],plan_sha256=sha(selection['plan']))
    if selection['context_reference'] is not None:value.update(schema=CONTEXT_INPUT_SCHEMA,context_reference=selection['context_reference'])
    decode_input(canonical(value).decode(),channel.scope)
    return value,None,dict(kind='draft',entry_id=key,identity_reserved=False)


def _observation(channel,history,head):
    """Snapshot only an existing Responses owner; never construct one to inspect."""
    channel._ensure();recovery=channel._recovery
    with recovery.lock:
        recovery_state=dict(epoch=recovery.epoch,rows={k:recovery.version(k,v) for k,v in recovery.rows.items()},
            tombstones=sha(recovery.tombstones),archives=deepcopy(recovery.archives),pending=list(channel._pending))
    owner=history._responses
    response=owner.snapshot() if owner is not None else None
    return dict(history_head=head,recovery=recovery_state,responses_version=response['version'] if response else None),response


def _available_rows(history,state,ref):
    latest=state.get('context_latest');view=context_view(history.scope,latest)
    if ref is not None:selected_context(state,ref)
    if latest is not None and ref is not None and ref['event_id']==latest['event_id']:return []
    rows=[metadata_row(history.scope,'available_context',view['version'],state='available',
        reason='saved_not_selected' if latest else 'no_saved_context',references=[reference(latest)] if latest else [],
        revision=view['revision'],label='Current saved context',context_reference=view['reference'],
        instructions_characters=len(view['config']['instructions']),reference_count=len(view['config']['references']))]
    if latest is not None:
        cfg=view['config'];refs=[reference(latest)]
        if cfg['instructions']:
            rows.append(metadata_row(history.scope,'available_instructions',view['version'],state='available',reason='saved_not_selected',
                references=refs,label='Saved instructions',messages=[dict(role='system',content=cfg['instructions'])]))
        for index,item in enumerate(cfg['references']):
            rows.append(metadata_row(history.scope,'available_reference',[view['version'],index],state='available',reason='saved_not_selected',
                references=refs,label=item['label'],reference_index=index,messages=[dict(role='user',content=item['text'])],
                **reference_lineage(latest,index)))
    return rows


def _page(header,rows,offset,limit):
    selected=[];total=len(rows)
    def result():return dict(header,rows=selected,total_rows=total,offset=offset,
        next_offset=offset+len(selected) if offset+len(selected)<total else None,
        omitted_before=min(offset,total),omitted_after=max(0,total-offset-len(selected)))
    for row in rows[offset:offset+limit]:
        selected.append(row)
        if len(canonical(result()))>MAX_RESULT_BYTES:
            selected.pop()
            if not selected:raise ValueError('One metadata row exceeds32 KiB; nothing truncated.')
            break
    return result()


def _recorded(history,state,turn_id):
    turn=state['turns'].get(turn_id)
    if turn is None:return dict(status='unavailable',reason='ordinary_turn_not_recorded',turn_id=turn_id,request_body_recorded=False)
    entry=turn['anchor']['entry_id'];original=state['inputs'][entry];value=original['payload']['input']
    terminal=next(e for e in reversed(state['events']) if e['kind']=='chat_turn_delivery' and e['payload']['evidence']['inference_request_id']==turn_id)
    response=state['responses'].get(turn_id)
    return dict(status='partial',reason='request_body_not_recorded',turn_id=turn_id,coverage='selected_input_and_local_delivery_only',
        input_reference=reference(original),delivery_reference=reference(terminal),response_reference=reference(response) if response else None,
        selected_context_reference=deepcopy(value.get('context_reference')),attempt=turn['anchor']['attempt'],
        phase=turn['last']['phase'],request_started=turn['last']['request_started'],requested_model=turn['last']['requested_model'],
        route=deepcopy(turn['last']['route_intent']),request_body_recorded=False,request_body=None,source_manifest=None,
        provider_wire_bytes=None,provider_usage=None,remote_receipt_established=False,reconstructed=False)


def observe_context(runtime,catalog,chat_id,action,fields,*,controller_scope,check=lambda:None):
    """Observe current scoped evidence and return one bounded page/excerpt; no cache."""
    if action not in ACTIONS:raise ValueError('Unsupported context observation.')
    with catalog._lock:
        check();history=catalog.open_history(chat_id);channel=catalog.open_inputs(chat_id)
        state=history._load();before,response=_observation(channel,history,state['head_hash'])
        selection=fields.get('selection');value=None;body=None;context={};projection={};reason=None;selected=None
        if action in ('preview_context','read_context_preview'):
            value,reason,selected=_resolve(channel,selection);ref=value.get('context_reference')
            if ref is not None:selected_context(state,ref)
            if reason is None:
                try:body,context=_request(runtime,history,value,state=state,projection=projection)
                except RequestPreparationBlocked as error:reason=error.reason
        else:ref=fields.get('context_reference')
        if action!='context_request_evidence' and not projection:
            projection=project_context(history,state,context_reference=ref,value=value if reason not in ('unsupported_profile','input_not_queued') else None,collect_rows=True)
        # Unsupported task profiles must not masquerade as complete ordinary previews.
        rows=[] if reason in ('unsupported_profile','input_not_queued') else _available_rows(history,state,ref)+projection.get('rows',[])
        if action=='context_shelf' or reason:
            for row in rows:
                if row['state']=='included':row['state']='eligible'
        scope=dict(controller_scope,**history.scope)
        version=sha(dict(scope=scope,observation=before,intent=selection if selection is not None else ref,
            family='shelf' if action=='context_shelf' else 'recorded' if action=='context_request_evidence' else 'preview',
            turn_id=fields.get('turn_id'),assembly_sha256=context.get('request_sha256'),reason=reason))
        expected=fields.get('version')
        if expected is not None and expected!=version:raise ValueError('Context observation is stale; refresh without substituting a new page.')
        if action in ('context_shelf','preview_context') and fields['offset'] and expected is None:
            raise ValueError('Continuation pages require the exact observation version.')
        header=dict(schema='aurora.chat-context-preview.v1',action=action,scope=scope,version=version,
            history_head=state['head_hash'],status='blocked' if reason else 'available',reason=reason,
            observation_only=True,dispatch_authorized=False,input_enqueued=False,provider_called=False)
        if action=='context_request_evidence':result=dict(header,**_recorded(history,state,fields['turn_id']))
        else:
            response_state=response['session'] if response else None
            header.update(stage='scoped_runtime_assembly' if action!='context_shelf' else 'available_and_eligible_metadata',
                selected=selected,selected_context_reference=deepcopy(ref),selection_mode='whole_snapshot' if ref else 'opt_out',
                counts={key:sum(r['state']==key for r in rows) for key in ('available','selected','included','eligible','omitted')},
                provider_access='not_checked',provider_wire_bytes=None,token_estimate=None,provider_usage=None,
                responses=dict(owner_exists=response is not None,owner_id=response['owner_id'] if response else None,
                    status=response_state['status'] if response else 'not_open',completion_uncertain=response_state['completion_uncertain'] if response else False,
                    policy='explicit_reset_on_change',wire_previewed=False,state_changed=False),
                message_count=len(body['messages']) if body is not None else None,
                runtime_payload_bytes=context.get('request_bytes'),runtime_payload_sha256=context.get('request_sha256'),
                message_content_utf8_bytes=sum(len(m['content'].encode('utf-8')) for m in body['messages']) if body is not None else None)
            if value is not None:
                pending=list(channel._pending);key=identity_key(value['message']['identity'])
                header.update(intent_sha256=sha(value),model=value['plan']['effective'].get('model.text',{}).get('value'),
                    transport=value['plan']['effective'].get('model.transport',{}).get('value'),plan_sha256=value['plan_sha256'],
                    fifo_eligible=bool(pending and pending[0]==key) if selected['kind']=='input' else not pending,
                    readiness='current_state_hypothesis_only',preview_required_for_send=False)
            if action=='read_context_preview':
                if expected is None:raise ValueError('Exact preview version required.')
                result=dict(header,content=None)
                if body is not None:
                    index=fields['message_index']
                    if index>=len(body['messages']):raise ValueError('Message index is outside this exact preview.')
                    message=body['messages'][index];text=message['content'];offset=fields['offset'];end=min(len(text),offset+fields['limit'])
                    result.update(message_index=index,role=message['role'],offset=offset,content=text[offset:end],total_characters=len(text),
                        remaining_characters=max(0,len(text)-end),next_offset=end if end<len(text) else None,
                        content_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),representation='runtime_message_text',reread_source=False)
            else:result=_page(header,rows,fields['offset'],fields['limit'])
        check();after,_=_observation(channel,history,history._load()['head_hash'])
        if before!=after:raise ChatCatalogBlocked('Context changed during observation; refresh exact scope.')
        if len(canonical(result))>MAX_RESULT_BYTES:raise ValueError('Context observation exceeds32 KiB; nothing truncated.')
        return result
