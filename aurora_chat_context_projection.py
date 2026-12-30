"""Shared ordinary Chat selection and optional metadata; no provider or queue mutation."""
from copy import deepcopy
import hashlib

from aurora_chat_context import context_messages,selected_context
from aurora_chat_context_sharing import reference_lineage
from aurora_execution_history import canonical
from aurora_input_recovery import identity_key


def reference(event):
    return {key:event[key] for key in ('event_id','event_hash')}


def metadata_row(scope,kind,key,*,state,reason,references=(),messages=(),indexes=(),label='',**fields):
    """Bounded identities/counts only; message text is returned by explicit excerpts."""
    return dict(row_id=hashlib.sha256(canonical([scope,kind,key])).hexdigest(),kind=kind,
        state=state,reason=reason,label=label,references=deepcopy(list(references)),
        message_indexes=list(indexes),roles=[m['role'] for m in messages],
        characters=sum(len(m['content']) for m in messages),
        content_utf8_bytes=sum(len(m['content'].encode('utf-8')) for m in messages),
        representation='original_text' if messages else 'metadata',**fields)


def project_context(history,state,*,context_reference=None,value=None,collect_rows=False):
    """One accepted-pair selector shared by runtime and read-only preview/shelf."""
    messages=[];sources=[];included=set();rows=[];attachment=None;explained=set()
    current=identity_key(value['message']['identity']) if value is not None else None
    def row(kind,key,**kw):
        if collect_rows:rows.append(metadata_row(history.scope,kind,key,**kw))
    if context_reference is not None:
        event=selected_context(state,context_reference)
        messages,attachment=context_messages(history.scope,event)
        cfg=event['payload']['config'];at=0
        row('context_snapshot',event['event_id'],state='selected',reason='exact_selected_version',
            references=[reference(event)],revision=event['payload']['revision'],label='Selected context snapshot')
        if cfg['instructions']:
            row('instructions',event['event_id'],state='included',reason='selected_snapshot_member',
                references=[reference(event)],messages=messages[:1],indexes=[0],label='Instructions');at=1
        for index,ref in enumerate(cfg['references']):
            row('reference',[event['event_id'],index],state='included',reason='selected_snapshot_member',
                references=[reference(event)],messages=messages[at:at+1],indexes=[at],label=ref['label'],reference_index=index,
                **(reference_lineage(event,index) if collect_rows else {}));at+=1
    confirmed=history.catalog.open_inputs(history.chat_id).confirmed_response_turns(state)
    for event in state['events']:
        p=event['payload'];kind=event['kind']
        if kind in ('chat_reader_terminal','chat_workspace_terminal') and p['outcome']=='accepted':
            original=state['inputs'][p['binding']['entry_id']]
            from aurora_chat_reader_lifecycle import _event
            final=_event(state,p['final_reference'],kind.replace('terminal','final'))
            pair=[dict(role='user',content=original['payload']['input']['message']['text']),dict(role='assistant',content=final['payload']['answer'])]
            refs=[reference(e) for e in (original,final,event)];at=len(messages)
            messages.extend(pair);sources.extend(refs);included.add(p['binding']['entry_id'])
            row('history_pair',event['event_id'],state='included',reason=kind.replace('chat_','accepted_').replace('_terminal',''),
                references=refs,messages=pair,indexes=[at,at+1],entry_id=p['binding']['entry_id'],attempt=p['binding']['attempt'])
        elif kind=='chat_response_original':
            turn=p['row']['response_origin']['inference_request_id'];original=state['inputs'][p['entry_id']]
            if turn not in confirmed:
                row('omitted_attempt',turn,state='omitted',reason='ordinary_reply_not_confirmed',
                    references=[reference(original),reference(event)],entry_id=p['entry_id'],attempt=p['attempt'],turn_id=turn)
                explained.add(p['entry_id']);continue
            pair=[dict(role='user',content=original['payload']['input']['message']['text']),dict(role='assistant',content=p['row']['content'])]
            refs=[reference(original),reference(event)];at=len(messages)
            messages.extend(pair);sources.extend(refs);included.add(p['entry_id'])
            row('history_pair',turn,state='included',reason='confirmed_ordinary_reply',references=refs,
                messages=pair,indexes=[at,at+1],entry_id=p['entry_id'],attempt=p['attempt'],turn_id=turn)
    omitted=[key for key in state['inputs'] if key not in included and key!=current]
    if collect_rows:
        task_states={}
        for event in state['events']:
            p=event['payload'];kind=event['kind']
            if kind in ('chat_reader_terminal','chat_workspace_terminal'):
                task_states[p['binding']['entry_id']]='proposal_only_edit' if p['outcome']=='proposed' else 'task_'+p['outcome']
            elif kind in ('chat_reader_final','chat_workspace_final','chat_workspace_edit_candidate'):
                task_states[p['binding']['entry_id']]='staged_task_final'
        for key in omitted:
            if key in explained:continue
            event=state['inputs'][key]
            row('omitted_input',key,state='omitted',reason=task_states.get(key,'no_confirmed_answer'),references=[reference(event)],entry_id=key)
    if value is not None:
        at=len(messages);message=dict(role='user',content=value['message']['text']);messages.append(message)
        row('current_input',current,state='included',reason='selected_original_once',messages=[message],indexes=[at],entry_id=current)
    return dict(messages=messages,sources=sources,omitted_input_ids=omitted,attachment=attachment,rows=rows)
