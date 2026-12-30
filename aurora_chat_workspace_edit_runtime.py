"""WE2a operator preparation/inspection for proposal generation, never file application."""
from copy import deepcopy

from aurora_chat_workspace_runtime import (prepare_workspace_selection,check_workspace_association,
    _selected_service)
from aurora_chat_workspace_edit_policy import edit_selection,checked_edit_selection
from aurora_chat_workspace_discovery import ANCHOR_SCHEMA,execute_observation


def prepare_workspace_edit_selection(runtime,catalog,chat_id,*,sources,policy,revision,target_id,
                                     editor_policy='unknown',max_target_bytes=8192,max_replacement_bytes=None,check=lambda:None):
    """Observe one selected target's digest/identity with existing bounded direct discovery."""
    prepared=prepare_workspace_selection(runtime,catalog,chat_id,sources=sources,policy=policy,revision=revision,check=check)
    workspace=prepared['selection'];service=_selected_service(runtime)
    # Validate all declared bounds/capabilities before source verification or owner acquisition.
    options=dict(target_id=target_id,editor_policy=editor_policy,max_target_bytes=max_target_bytes,max_replacement_bytes=max_replacement_bytes)
    edit_selection(workspace,target_identity=dict(volume_serial=0,file_id=1),**options)
    target=next(s for s in workspace['manifest']['entries'] if s['source_id']==target_id)
    anchor=dict(schema=ANCHOR_SCHEMA,scope=workspace['scope'],session_id=workspace['controller_session'],
        service_id=workspace['direct_service_id'],binding_sha256=workspace['direct_binding_sha256'],
        workspace_root=workspace['direct_binding']['workspace_root'],workspace_identity=workspace['workspace_identity'],
        receipt_identity=workspace['receipt_identity'])
    observed=execute_observation(runtime,catalog,chat_id,'discover_workspace',dict(anchor=anchor,paths=[target['path']]),check=check)
    file=observed['observations'][0]
    if file['expected_sha256']!=target['expected_sha256'] or file['source_bytes']!=target['source_bytes']:
        raise ValueError('Selected target revision/size changed; review explicit declarations again.')
    check();check_workspace_association(runtime,catalog,service,workspace)
    selected=edit_selection(workspace,target_identity={k:file[k] for k in ('volume_serial','file_id')},**options)
    return dict(selection=workspace,edit_selection=selected,target_revision_observed=True,target_identity_observed=True,
        root_identity_verified=True,source_revisions='target_observed_others_checked_when_read',
        file_contents_read=True,file_contents_returned=False,verified_bytes=observed['verified_bytes'],
        observation_byte_bound=observed['byte_budget'],runtime_activation=False,application_available=False,
        write_dispatched=False,replay_attempted=False)


def enqueue_workspace_edit(runtime,catalog,chat_id,value,*,check,work_token=None):
    from aurora_chat_workspace_policy import checked_workspace_selection
    from aurora_chat_settings import ChatSettingsPlan
    from aurora_execution_history import canonical
    channel=catalog.open_inputs(chat_id);workspace=checked_workspace_selection(value['workspace_selection'],channel.scope)
    selected=checked_edit_selection(value['edit_selection'],workspace)
    check_workspace_association(runtime,catalog,_selected_service(runtime),workspace)
    return channel.enqueue(value['text'],identity=value['identity'],plan=ChatSettingsPlan(canonical(value['plan'])),
        context=value['context_reference'],workspace_selection=workspace,workspace_edit_selection=selected,check=check,work_token=work_token)


def inspect_workspace_edit(catalog,chat_id,entry_id,version):
    """Metadata and original references only; never expose a write-ready body in status."""
    from aurora_chat_workspace_edit import inspect_edit_candidate
    with catalog._lock:
        channel=catalog.open_inputs(chat_id);source=channel.read(entry_id,version);row=channel._row(entry_id,version)
        if 'workspace_edit_task' not in source:raise ValueError('Select an explicit edit-generation input.')
        history=catalog.open_history(chat_id);state=history._load();key=(source['workspace_task']['task_id'],row['attempt'])
        life=state.get('workspace_lifecycle',{}).get(key)
        view=inspect_edit_candidate(history,life['binding']) if life else dict(status='not_recorded',candidate=None,
            candidate_reference=None,terminal_reference=None,proposal_complete=False,application_available=False,
            write_dispatched=False,replay_attempted=False,runtime_activation=False)
        full=view.pop('candidate')
        view['candidate']={k:deepcopy(full[k]) for k in ('schema','application_id','before_sha256','before_bytes',
            'after_sha256','after_bytes','status','response_reference','source_references','identity_verification')} if full else None
        calls=[e for (attempt,_),e in state.get('workspace_calls',{}).items() if attempt==key]
        results=state.get('workspace_results',{});ref=lambda e:{k:e[k] for k in ('event_id','event_hash')}
        evidence=[dict(call_id=e['payload']['call']['call_id'],operation=e['payload']['call']['operation'],
            response_reference=deepcopy(e['payload']['response_reference']),call_reference=ref(e),
            result_reference=ref(results[e['event_id']]) if e['event_id'] in results else None,
            status='saved' if e['event_id'] in results else 'publication_gap') for e in calls]
        return dict(view,scope=deepcopy(channel.scope),entry_id=entry_id,input_version=version,input_phase=row['phase'],
            selection=deepcopy(source['workspace_task']['selection']),edit_selection=deepcopy(source['workspace_edit_task']['selection']),
            request_count=len(life['requests']) if life else 0,submission_count=len(life['submitted']) if life else 0,
            tool_call_count=len(calls),recorded_results=sum(e['event_id'] in results for e in calls),
            pending_calls=sum(e['event_id'] not in results for e in calls),call_evidence=evidence)
