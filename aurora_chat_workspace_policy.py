"""WB0 inert selected-file contracts. No disk reads, owner acquisition or dispatch.

Only explicit operator plumbing may supply a selection. Serialized declarations
are not live filesystem/permission proof; WB1 must verify the selected owners and
retained directory handles before use. Existing direct v1 envelopes stay intact.
"""
from copy import deepcopy
import hashlib
import json
import re

from aurora_agent_manifest import _root, _unique_object
from aurora_control_plane import normalize_identifier
from aurora_direct_contract import _relative, parse_direct_binding, prepare_direct_request
from aurora_execution_history import canonical
from aurora_input_recovery import identity_key, is_digest
from aurora_worker_admission import identifier

POLICY_SCHEMA='aurora.chat-workspace-policy.v1'
MANIFEST_SCHEMA='aurora.chat-workspace-manifest.v1'
SELECTION_SCHEMA='aurora.chat-workspace-selection.v1'
TASK_SCHEMA='aurora.chat-workspace-task.v1'
ATTEMPT_SCHEMA='aurora.chat-workspace-attempt.v1'
PROPOSAL_SCHEMA='aurora.chat-workspace-proposal.v1'
PROFILE='selected_workspace_read'
OPERATIONS=('workspace_sources','read_workspace')
LIMITS=dict(metadata_events=16,excerpt_bytes=2048,tool_calls=4,model_requests=3,
            deadline_seconds=120,result_bytes=32768)
MAX_SOURCES=16
MAX_SOURCE_BYTES=16*1024*1024
MAX_SELECTION_BYTES=24576


def _fields(value, names):
    if type(value) is not dict or set(value)!=set(names):raise ValueError('Expected exact workspace contract fields.')


def _integer(value, low, high):
    if type(value) is not int or not low<=value<=high:raise ValueError('Workspace integer is outside its declared range.')
    return value


def _text(value, maximum):
    if type(value) is not str or not value or any(ord(c)<32 for c in value):raise ValueError('Expected nonempty ordinary workspace text.')
    try:raw=value.encode('utf-8')
    except UnicodeError as error:raise ValueError('Workspace text must be valid UTF-8.') from error
    if len(raw)>maximum:raise ValueError('Workspace text exceeds its byte bound.')
    return value


def _scope(value):
    _fields(value,('catalog_id','chat_id'))
    if (type(value['catalog_id']) is not str or not re.fullmatch('[0-9a-f]{32}',value['catalog_id'])
            or type(value['chat_id']) is not str or not re.fullmatch('chat-[0-9a-f]{32}',value['chat_id'])):
        raise ValueError('Exact catalog and Chat identities required.')
    return deepcopy(value)


def _identity(value):
    identity_key(value)
    if any(normalize_identifier(v)!=v for v in value.values()):raise ValueError('Workspace input identity would normalize differently.')
    return deepcopy(value)


def _node_identity(value):
    _fields(value,('volume_serial','file_id'))
    _integer(value['volume_serial'],0,2**32-1);_integer(value['file_id'],1,2**64-1)
    return deepcopy(value)


def _handle(value):
    if type(value) is not str or not re.fullmatch('[A-Za-z0-9_-]{1,64}',value):raise ValueError('Expected a bounded opaque source/call ID.')
    return value


def _digest(value):
    if not is_digest(value):raise ValueError('Exact SHA-256 revision required.')
    return value


def workspace_policy(*, limits=None):
    """Build explicit lower-only caps; no selection or execution permission."""
    if limits is None:limits={}
    if type(limits) is not dict or not set(limits)<=set(LIMITS):raise ValueError('Unknown workspace limit.')
    values=dict(LIMITS,**limits)
    for key,value in values.items():_integer(value,1,LIMITS[key])
    return dict(schema=POLICY_SCHEMA,profile=PROFILE,operations=list(OPERATIONS),limits=values)


def checked_workspace_policy(value):
    _fields(value,('schema','profile','operations','limits'));_fields(value['limits'],LIMITS)
    expected=workspace_policy(limits=value['limits'])
    if canonical(value)!=canonical(expected):raise ValueError('Unsupported workspace profile, schema or operations.')
    return expected


def workspace_manifest(sources):
    """Freeze selected-file declarations; no listing, hashing or file access."""
    if type(sources) is not list or not 1<=len(sources)<=MAX_SOURCES:raise ValueError('Select1..16 explicit files.')
    entries=[];ids=set();paths=set()
    for source in sources:
        _fields(source,('source_id','label','path','expected_sha256','source_bytes'))
        key=_handle(source['source_id']);label=_text(source['label'],160)
        path='/'.join(_relative(_text(source['path'],1024)));path_key=path.casefold()
        if key in ids or path_key in paths:raise ValueError('Repeated source ID or Windows path alias.')
        ids.add(key);paths.add(path_key)
        entries.append(dict(source_id=key,label=label,path=path,expected_sha256=_digest(source['expected_sha256']),
                            source_bytes=_integer(source['source_bytes'],0,MAX_SOURCE_BYTES)))
    return dict(schema=MANIFEST_SCHEMA,entries=entries,version=hashlib.sha256(canonical(entries)).hexdigest())


def workspace_selection(scope, *, revision, controller_session, direct_service_id,
                        direct_binding, workspace_identity, receipt_root, receipt_identity,
                        sources, policy):
    """Detached operator declaration, bounded and fingerprinted; never a live grant.

    The full direct policy is frozen for exact later comparison, not sent to the
    model as a capability grant. Its existing write/process options are untouched.
    This declaration neither executes reads nor changes those capabilities.
    """
    scope=_scope(scope);_integer(revision,1,2**53-1)
    identifier(controller_session,'controller_session');identifier(direct_service_id,'direct_service_id')
    binding=parse_direct_binding(canonical(direct_binding));policy=checked_workspace_policy(policy)
    if binding['mode']!='explicit' or 'read_file' not in binding['capabilities']:raise ValueError('An explicit direct file-read policy is required.')
    if (policy['limits']['excerpt_bytes']>binding['limits']['max_read_bytes']
            or policy['limits']['deadline_seconds']>binding['limits']['timeout_seconds']):
        raise ValueError('Workspace limits must fit the selected direct policy.')
    workspace=_root(binding['workspace_root']);receipts=_root(receipt_root)
    if workspace==receipts or workspace in receipts.parents or receipts in workspace.parents:
        raise ValueError('Receipt root must be separate from the selected workspace.')
    value=dict(schema=SELECTION_SCHEMA,scope=scope,revision=revision,controller_session=controller_session,
        direct_service_id=direct_service_id,direct_binding=binding,direct_binding_sha256=hashlib.sha256(canonical(binding)).hexdigest(),
        workspace_identity=_node_identity(workspace_identity),receipt_root=str(receipts),receipt_identity=_node_identity(receipt_identity),
        manifest=workspace_manifest(sources),policy=policy,verification='declared_unverified',
        ownership_acquired=False,execution_authorized=False)
    if len(canonical(value))>MAX_SELECTION_BYTES:raise ValueError('Workspace selection exceeds its byte bound.')
    return value


def checked_workspace_selection(value, scope):
    _fields(value,('schema','scope','revision','controller_session','direct_service_id','direct_binding',
        'direct_binding_sha256','workspace_identity','receipt_root','receipt_identity','manifest','policy',
        'verification','ownership_acquired','execution_authorized'))
    _fields(value['manifest'],('schema','entries','version'))
    expected=workspace_selection(scope,**{k:value[k] for k in ('revision','controller_session','direct_service_id',
        'direct_binding','workspace_identity','receipt_root','receipt_identity','policy')},sources=value['manifest']['entries'])
    if canonical(value)!=canonical(expected):raise ValueError('Workspace selection identity, declaration or canonical digest differs.')
    return expected


def workspace_task(scope, identity, selection):
    """Stable original-input task; policy changes cannot evade input deduplication."""
    identity=_identity(identity);selection=checked_workspace_selection(selection,scope)
    task_id='workspace-'+hashlib.sha256(canonical([TASK_SCHEMA,scope,identity_key(identity)])).hexdigest()
    return dict(schema=TASK_SCHEMA,task_id=task_id,selection=selection,
        selection_sha256=hashlib.sha256(canonical(selection)).hexdigest(),policy_source='explicit_enqueue_parameter')


def checked_workspace_task(value, scope, identity, plan):
    _fields(value,('schema','task_id','selection','selection_sha256','policy_source'))
    expected=workspace_task(scope,identity,value['selection'])
    if canonical(value)!=canonical(expected):raise ValueError('Workspace task differs from its original input/selection.')
    if plan['effective'].get('model.transport',{}).get('value')!='chat_completions':
        raise ValueError('Workspace reader requires Chat Completions; no Responses fallback.')
    return expected


def workspace_attempt(scope, value, row, owner_epoch):
    """Describe an existing recovery attempt; inspecting never claims or dispatches."""
    task=checked_workspace_task(value['workspace_task'],scope,value['message']['identity'],value['plan'])
    original=_identity(row['original_identity']);identity=_identity(row['identity'])
    attempt=_integer(row['attempt'],1,2**53-1)
    if (original!=value['message']['identity'] or identity['client_id']!=original['client_id']
            or attempt==1 and identity!=original or type(owner_epoch) is not str or not re.fullmatch('[0-9a-f]{32}',owner_epoch)):
        raise ValueError('Invalid workspace recovery attempt or epoch.')
    return dict(schema=ATTEMPT_SCHEMA,scope=deepcopy(scope),task_id=task['task_id'],selection_sha256=task['selection_sha256'],
        entry_id=identity_key(original),original_identity=original,identity=identity,attempt=attempt,owner_epoch=owner_epoch)


def checked_workspace_attempt(value, task):
    _fields(value,('schema','scope','task_id','selection_sha256','entry_id','original_identity','identity','attempt','owner_epoch'))
    scope=_scope(value['scope']);original=_identity(value['original_identity']);identity=_identity(value['identity'])
    rebuilt=workspace_task(scope,original,task['selection'])
    _integer(value['attempt'],1,2**53-1)
    if (canonical(task)!=canonical(rebuilt) or value['schema']!=ATTEMPT_SCHEMA or value['task_id']!=task['task_id']
            or value['selection_sha256']!=task['selection_sha256'] or value['entry_id']!=identity_key(original)
            or identity['client_id']!=original['client_id'] or value['attempt']==1 and identity!=original
            or type(value['owner_epoch']) is not str or not re.fullmatch('[0-9a-f]{32}',value['owner_epoch'])):
        raise ValueError('Workspace attempt does not match its original task.')
    return deepcopy(value)


def _read_arguments(args, selection):
    _fields(args,('source_id','offset','limit'));_handle(args['source_id'])
    source=next((s for s in selection['manifest']['entries'] if s['source_id']==args['source_id']),None)
    if source is None:raise ValueError('Source handle is not in this selected manifest.')
    _integer(args['offset'],0,source['source_bytes']);_integer(args['limit'],1,selection['policy']['limits']['excerpt_bytes'])
    return source


def parse_workspace_proposal(content, selection):
    """Strict typed syntax only; no read or policy activation on successful parse."""
    selection=checked_workspace_selection(selection,selection['scope'])
    if type(content) is not str or len(content.encode('utf-8'))>32768:raise ValueError('Bounded workspace proposal text required.')
    value=json.loads(content,object_pairs_hook=_unique_object)
    _fields(value,('schema','calls'));policy=selection['policy']
    if value['schema']!=PROPOSAL_SCHEMA or type(value['calls']) is not list or not 1<=len(value['calls'])<=policy['limits']['tool_calls']:
        raise ValueError('Expected a bounded workspace proposal.')
    ids=set()
    for call in value['calls']:
        _fields(call,('call_id','operation','arguments'));key=_handle(call['call_id'])
        if key in ids:raise ValueError('Repeated workspace call ID.')
        ids.add(key);args=call['arguments']
        if call['operation']=='workspace_sources':
            _fields(args,('after','limit'));_integer(args['after'],0,len(selection['manifest']['entries']))
            _integer(args['limit'],1,policy['limits']['metadata_events'])
        elif call['operation']=='read_workspace':_read_arguments(args,selection)
        else:raise ValueError('Unsupported workspace operation; no partial execution.')
    return value


def prepare_workspace_read(task, attempt, *, response_reference, call_id, source_id, offset, limit):
    """Prepare an existing direct v1 intent, not an admission or executable grant.

    Request IDs exclude mutable provenance/owner epochs so a changed payload cannot
    avoid a previous reservation. The job ID binds exact association and producer;
    the existing journal hashes the full direct envelope. No new journal is used.
    """
    attempt=checked_workspace_attempt(attempt,task);_handle(call_id)
    _fields(response_reference,('event_id','event_hash'))
    if type(response_reference['event_id']) is not str or not re.fullmatch('h-[0-9a-f]{64}',response_reference['event_id']):
        raise ValueError('Exact producing response reference required.')
    _digest(response_reference['event_hash']);selection=task['selection'];binding=selection['direct_binding']
    args=dict(source_id=source_id,offset=offset,limit=limit);source=_read_arguments(args,selection)
    stable=[TASK_SCHEMA,attempt['scope'],attempt['entry_id'],task['task_id'],attempt['attempt'],call_id]
    request_id='chat-read-'+hashlib.sha256(canonical(stable)).hexdigest()
    provenance=[task['selection_sha256'],response_reference,call_id]
    job_id='chat-read-job-'+hashlib.sha256(canonical([stable,provenance])).hexdigest()
    from aurora_direct_contract import CORRELATION, REQUEST_SCHEMA
    request=dict(schema=REQUEST_SCHEMA,request_id=request_id,job_id=job_id,
        **{k:binding[k] for k in CORRELATION},binding_revision=binding['revision'],operation='read_file',
        payload=dict(path=source['path'],expected_sha256=source['expected_sha256'],offset=offset,limit=limit))
    return prepare_direct_request(canonical(request),binding_raw=canonical(binding))
