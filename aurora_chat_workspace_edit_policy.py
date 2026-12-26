"""WE1 inert selected-edit contracts; no I/O, permission, dispatch or preview ticket."""
from copy import deepcopy
import hashlib
import json

from aurora_agent_manifest import _unique_object
from aurora_chat_workspace_policy import (_fields, _integer, _handle, _node_identity,
    checked_workspace_selection, checked_workspace_attempt)
from aurora_execution_history import canonical

SELECTION_SCHEMA='aurora.chat-workspace-edit-selection.v1'
TASK_SCHEMA='aurora.chat-workspace-edit-task.v1'
PROPOSAL_SCHEMA='aurora.chat-workspace-edit-proposal.v1'
CANDIDATE_SCHEMA='aurora.chat-workspace-edit-candidate.v1'
PROFILE='selected_workspace_edit'
MAX_TEXT_BYTES=8192
MAX_PROPOSAL_BYTES=32768


def _sha(value):return hashlib.sha256(value).hexdigest()


def edit_selection(workspace, *, target_id, target_identity, editor_policy='unknown',
                   max_target_bytes=8192, max_replacement_bytes=None):
    """Freeze one declared target beside an existing read selection, without opening it."""
    workspace=checked_workspace_selection(workspace,workspace['scope']);_handle(target_id)
    binding=workspace['direct_binding'];limits=workspace['policy']['limits']
    if 'write_file' not in binding['capabilities'] or binding.get('file_write_mode')!='in_place_with_backup':
        raise ValueError('Select explicit replacement capability; this declaration never enables it.')
    if editor_policy not in ('unknown','disk_only_authorized'):
        raise ValueError('No trusted clean-editor observer is connected; select unknown or explicit disk-only.')
    _integer(max_target_bytes,1,MAX_TEXT_BYTES)
    if max_replacement_bytes is None:max_replacement_bytes=min(MAX_TEXT_BYTES,binding['limits']['max_write_bytes'])
    _integer(max_replacement_bytes,1,min(MAX_TEXT_BYTES,binding['limits']['max_write_bytes']))
    target=next((s for s in workspace['manifest']['entries'] if s['source_id']==target_id),None)
    if target is None or target['source_bytes']>max_target_bytes:raise ValueError('Select one existing bounded target.')
    if max(1,target['source_bytes'])>limits['excerpt_bytes']*limits['tool_calls'] or limits['model_requests']<2:
        raise ValueError('Read/model limits cannot cover the complete target then propose.')
    return dict(schema=SELECTION_SCHEMA,profile=PROFILE,workspace_selection_sha256=_sha(canonical(workspace)),
        target_id=target_id,target_identity=_node_identity(target_identity),editor_policy=editor_policy,
        max_target_bytes=max_target_bytes,max_replacement_bytes=max_replacement_bytes,
        execution_authorized=False,verification='declared_unverified')


def checked_edit_selection(value,workspace):
    _fields(value,('schema','profile','workspace_selection_sha256','target_id','target_identity','editor_policy',
                   'max_target_bytes','max_replacement_bytes','execution_authorized','verification'))
    expected=edit_selection(workspace,**{k:value[k] for k in ('target_id','target_identity','editor_policy','max_target_bytes','max_replacement_bytes')})
    if canonical(value)!=canonical(expected):raise ValueError('Edit selection differs from exact declaration.')
    return expected


def edit_task(workspace_task,selection):
    selection=checked_edit_selection(selection,workspace_task['selection'])
    digest=_sha(canonical(selection))
    return dict(schema=TASK_SCHEMA,workspace_task_id=workspace_task['task_id'],selection=selection,selection_sha256=digest,
        task_id='edit-'+_sha(canonical([TASK_SCHEMA,workspace_task['task_id'],digest])))


def checked_edit_task(value,workspace_task):
    _fields(value,('schema','workspace_task_id','selection','selection_sha256','task_id'))
    expected=edit_task(workspace_task,value['selection'])
    if canonical(expected)!=canonical(value):raise ValueError('Edit task identity differs.')
    return expected


def _text(value,limit):
    if type(value) is not str or '\x00' in value:raise ValueError('Complete UTF-8 text without NUL required.')
    raw=value.encode('utf-8')
    if len(raw)>limit:raise ValueError('Edit text exceeds its byte bound.')
    return raw


def parse_edit_proposal(content,selection):
    if type(content) is not str or len(content.encode('utf-8'))>MAX_PROPOSAL_BYTES:
        raise ValueError('Bounded exact edit JSON required.')
    value=json.loads(content,object_pairs_hook=_unique_object)
    _fields(value,('schema','proposal_id','target_id','replacement_text','rationale'))
    _handle(value['proposal_id'])
    if value['schema']!=PROPOSAL_SCHEMA or value['target_id']!=selection['target_id']:
        raise ValueError('Wrong edit schema or target; no mixed operations.')
    _text(value['replacement_text'],selection['max_replacement_bytes']);_text(value['rationale'],1024)
    if len(canonical(value))>MAX_PROPOSAL_BYTES:raise ValueError('Encoded candidate exceeds its byte bound.')
    return value


def target_coverage(workspace_task,selection,results):
    """Validate already-verified saved read results; never reopen a source or redact again."""
    selection=checked_edit_selection(selection,workspace_task['selection'])
    source=next(s for s in workspace_task['selection']['manifest']['entries'] if s['source_id']==selection['target_id'])
    selected=[e for e in results if e['payload']['result'].get('operation')=='read_workspace'
              and e['payload']['result'].get('source_id')==selection['target_id']]
    if not selected:raise ValueError('Complete saved target read required, including an empty file read.')
    position=0;parts=[];references=[]
    for event in sorted(selected,key=lambda e:e['payload']['result']['offset']):
        result=event['payload']['result']
        if (result['status']!='ok' or result['redacted'] is not False or result['offset']!=position
                or result['source_sha256']!=source['expected_sha256'] or result['source_bytes']!=source['source_bytes']):
            raise ValueError('Target reads are partial, overlapping, redacted or from another revision.')
        raw=_text(result['text'],selection['max_target_bytes'])
        if len(raw)!=result['read_bytes'] or _sha(raw)!=result['raw_sha256'] or _sha(raw)!=result['emitted_text_sha256']:
            raise ValueError('Target emitted bytes differ from saved read evidence.')
        if not raw and (source['source_bytes'] or len(selected)!=1):raise ValueError('Repeated/empty coverage is not a complete read.')
        position+=len(raw);parts.append(raw);references.append({k:event[k] for k in ('event_id','event_hash')})
    original=b''.join(parts)
    if position!=source['source_bytes'] or _sha(original)!=source['expected_sha256']:
        raise ValueError('Complete target digest/size not established by saved reads.')
    return original,references


def prepare_edit_candidate(workspace_task,task,binding,*,response_reference,content,results):
    """Build immutable evidence/direct intent; caller must verify history/request provenance."""
    task=checked_edit_task(task,workspace_task);checked_workspace_attempt(binding,workspace_task)
    from aurora_input_recovery import is_digest
    _fields(response_reference,('event_id','event_hash'))
    if (type(response_reference['event_id']) is not str or not response_reference['event_id'].startswith('h-')
            or not is_digest(response_reference['event_id'][2:]) or not is_digest(response_reference['event_hash'])):
        raise ValueError('Exact producing response reference required.')
    selection=task['selection'];proposal=parse_edit_proposal(content,selection)
    before,references=target_coverage(workspace_task,selection,results)
    after=_text(proposal['replacement_text'],selection['max_replacement_bytes'])
    # Exclude mutable target/content/selection hashes and session epochs from the duplicate key.
    stable=[TASK_SCHEMA,binding['scope'],binding['entry_id'],binding['original_identity'],binding['attempt'],proposal['proposal_id']]
    application_id='chat-edit-'+_sha(canonical(stable))
    source=next(s for s in workspace_task['selection']['manifest']['entries'] if s['source_id']==selection['target_id'])
    from aurora_direct_contract import CORRELATION,REQUEST_SCHEMA,prepare_direct_request
    policy=workspace_task['selection']['direct_binding']
    request=dict(schema=REQUEST_SCHEMA,request_id=application_id,
        job_id='chat-edit-job-'+_sha(canonical([stable,task['selection_sha256'],response_reference,_sha(canonical(proposal))])),
        **{k:policy[k] for k in CORRELATION},binding_revision=policy['revision'],operation='write_file',
        payload=dict(path=source['path'],expected_sha256=source['expected_sha256'],text=proposal['replacement_text']))
    plan=prepare_direct_request(canonical(request),binding_raw=canonical(policy))
    candidate=dict(schema=CANDIDATE_SCHEMA,edit_task_id=task['task_id'],selection_sha256=task['selection_sha256'],
        proposal=deepcopy(proposal),response_reference=deepcopy(response_reference),source_references=references,
        before_sha256=_sha(before),before_bytes=len(before),after_sha256=_sha(after),after_bytes=len(after),
        target_identity=deepcopy(selection['target_identity']),identity_verification='declared_use_time_check_required',
        application_id=application_id,direct_request=request,intent_sha256=_sha(plan.wire),
        status='no_change' if before==after else 'proposed',execution_authorized=False,write_dispatched=False)

    if len(canonical(candidate))>MAX_PROPOSAL_BYTES:raise ValueError('Encoded candidate exceeds history byte bound.')
    return candidate
