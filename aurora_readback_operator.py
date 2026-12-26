"""Operator-only controller bridge to the existing recovery owner and queue."""
import base64
import json
from pathlib import Path
import uuid

from aurora_readback_store import ReadbackRecoveryOwner, SCOPE_FIELDS

COMMAND = 'READBACK_RECOVERY'
SIGNATURE = 'READBACK_RECOVERY(request_json_base64url)'
SUMMARY = 'Operator-only saved command-result inspection, storage and explicit current-task adoption; no inference wake or replay.'
SCHEMA = 'aurora_readback_operator_v1'
FIELDS = {
    'status': (), 'open': ('session_id','root','scope'), 'close': ('session_id','owner_id'),
    'list': ('session_id','owner_id','offset'),
    'save_preview': ('session_id','owner_id','task_id','record_id'),
    'save': ('session_id','owner_id','task_id','record_id','expected_version'),
    'inspect': ('session_id','owner_id','artifact_id','artifact_sha256'),
    'preview': ('session_id','owner_id','artifact_id','artifact_sha256','task_id'),
    'adopt': ('session_id','owner_id','ticket','operation_id','acknowledge_delivery_unknown'),
}


def parse_arguments(args):
    if len(args)!=1 or not isinstance(args[0],str) or len(args[0])>24000:
        raise ValueError('One bounded base64url JSON request required.')
    try:
        raw=base64.b64decode(args[0]+'='*((-len(args[0]))%4),altchars=b'-_',validate=True)
        value=json.loads(raw)
    except (ValueError,UnicodeError) as error:
        raise ValueError('Invalid recovery request encoding.') from error
    if type(value) is not dict or value.get('action') not in FIELDS or len(raw)>16000:
        raise ValueError('Unknown recovery action or oversized request.')
    action=value['action']
    if set(value)!={'action',*FIELDS[action]}:raise ValueError('Recovery request fields must match the selected action.')
    for key in FIELDS[action]:
        item=value[key]
        if key=='scope':
            if type(item) is not dict or set(item)!=set(SCOPE_FIELDS) or any(type(v) is not str or not 1<=len(v)<=160 for v in item.values()):
                raise ValueError('Select all four scope identities.')
        elif key=='offset':
            if type(item) is not int or not 0<=item<=128:raise ValueError('Invalid catalogue offset.')
        elif key=='acknowledge_delivery_unknown':
            if item is not True:raise ValueError('Explicit unknown-delivery acknowledgement required.')
        elif type(item) is not str or not 1<=len(item)<= (4096 if key=='root' else 200):
            raise ValueError('Invalid recovery identity or path.')
    if action=='open' and not Path(value['root']).is_absolute():raise ValueError('Select an absolute dedicated folder.')
    return value


def encode_request(action, **fields):
    raw=json.dumps(dict(action=action,**fields),ensure_ascii=True).encode()
    token=base64.urlsafe_b64encode(raw).decode().rstrip('=')
    parse_arguments([token])
    return f'{COMMAND}({token})'


def contract():
    return dict(parameter_validation='pre_dispatch',min_arguments=1,max_arguments=1,
        parameters=[dict(name='request_json_base64url',type='string',required=True)],
        effects=SUMMARY,argument_style='positional',failure_stops_batch=True,
        result=dict(protocol='aurora_memory_command_result_v1',receipt_field='memory_command_results',
            failure_policy='Reject stale/operator/owner mismatches. No automatic retry or replay.'))


class ReadbackOperator:
    """Controller lifetime; GUI cannot instantiate or substitute live task authorities."""
    def __init__(self, runtime):
        self.runtime=runtime; self.owner=None; self.owner_id=None; self.draft=None

    def close(self):
        self.draft=None
        if self.owner is not None:self.owner.close()
        self.owner=None; self.owner_id=None

    def status(self):
        rt=self.runtime
        rows=rt.COMMAND_READBACKS.snapshot(include_results=False)['records']
        rows=[dict(record_id=r['record_id'],task_id=r['task_id'],phase=r['phase'],status=r['status'])
              for r in rows if r.get('record_kind')!='recovered_receipt']
        task=rt.TASK_CONTINUATION.snapshot()
        return dict(schema=SCHEMA,session_id=rt.COMMAND_LOG_SESSION_ID,owner_id=self.owner_id,
            root=str(self.owner.root) if self.owner else None,scope=dict(self.owner._scope) if self.owner else None,
            task={k:task.get(k) for k in ('task_id','status','remaining_seconds')},
            bounded=rt.TASK_CONTINUATION_MODE=='bounded',reviewed=rt.READBACK_SCOPE=='reviewed',
            live_rows=rows[-10:],omitted_live_rows=max(0,len(rows)-10),
            notice='Recovery does not start inference. Pending delivery remains session-only.')

    def execute(self, value, check):
        rt=self.runtime; action=value['action']; check()
        if action=='status':return self.status()
        if value['session_id']!=rt.COMMAND_LOG_SESSION_ID:raise ValueError('Runtime changed; refresh status.')
        if action=='open':
            if self.owner is not None:raise ValueError('Close the selected store before changing it.')
            self.owner=ReadbackRecoveryOwner(value['root'],scope=value['scope'],allow_adoption=True)
            self.owner_id=uuid.uuid4().hex
            return self.status()
        if self.owner is None or value['owner_id']!=self.owner_id:raise ValueError('Store owner changed; refresh status.')
        if action=='close':self.close();return self.status()
        if action=='list':return self.owner.catalogue(offset=value['offset'])
        if action in ('save_preview','save'):
            source=self.owner.bind(rt.COMMAND_READBACKS,session_id=rt.COMMAND_LOG_SESSION_ID)
            fields={k:value[k] for k in ('task_id','record_id')}
            if action=='save_preview':return source.preview(**fields)
            return self.owner.persist(source,**fields,expected_version=value['expected_version'],check=check)
        if action=='inspect':return self.owner.read(value['artifact_id'],expected_sha256=value['artifact_sha256'])
        if rt.TASK_CONTINUATION_MODE!='bounded' or rt.READBACK_SCOPE!='reviewed':
            raise ValueError('Adoption needs an existing bounded task and reviewed readbacks; no settings changed.')
        if action=='preview':
            self.draft=None
            target=self.owner.adoptions.bind_target(rt.COMMAND_READBACKS,rt.TASK_CONTINUATION,
                session_id=rt.COMMAND_LOG_SESSION_ID,task_id=value['task_id'],scope=self.owner._scope)
            fields={k:value[k] for k in ('artifact_id','artifact_sha256')}
            preview=self.owner.adoptions.preview(target,**fields,acknowledge_delivery_unknown=True)
            # True binds the anticipated acknowledged operation, not user consent.
            ticket=uuid.uuid4().hex
            self.draft=dict(ticket=ticket,target=target,fields=fields,version=preview['version'])
            return dict(preview,ticket=ticket,acknowledged=False,acknowledgement_required=True)
        draft=self.draft
        if value.get('acknowledge_delivery_unknown') is not True:raise ValueError('Acknowledge unknown delivery explicitly.')
        if not draft or draft['ticket']!=value['ticket']:raise ValueError('Preview missing or replaced; preview again.')
        self.draft=None
        return self.owner.adoptions.adopt(draft['target'],operation_id=value['operation_id'],
            **draft['fields'],expected_version=draft['version'],acknowledge_delivery_unknown=True,check=check)


def close_runtime_recovery(runtime):
    """Best-effort owned release; failure must not abort unrelated shutdown cleanup."""
    service=getattr(runtime,'READBACK_OPERATOR',None)
    try:
        if service is not None:service.close()
        return True
    except Exception:
        return False  # Keep the owner reference/evidence for explicit diagnosis.


def execute(runtime, args, is_user):
    result=dict(schema_version='aurora_memory_command_result_v1',command=COMMAND,
        recovery_schema=SCHEMA,success=False,effect_status='not_applied')
    try:
        if not is_user:raise ValueError('Recovery controls are operator-only.')
        value=parse_arguments(args)
        result['action']=value['action']
        if value['action'] in ('open','save','adopt'):
            runtime.require_runtime_setting_unlocked('execution','Readback recovery')
        service=getattr(runtime,'READBACK_OPERATOR',None)
        if service is None:
            service=ReadbackOperator(runtime);runtime.READBACK_OPERATOR=service
        view=service.execute(value,runtime.COMMAND_WORK.current().check)
        success=view.get('status') not in ('storage_uncertain','adoption_uncertain','target_uncertain','conflict','request_conflict','duplicate_uncertain')
        result.update(success=success,effect_status='observed' if success else 'uncertain',readback=view)
        if view.get('status')=='request_conflict':
            result.update(effect_status='not_applied',reason='Operation ID belongs to different recovery intent. Inspect its retained evidence before choosing a new operation.')
    except runtime.WorkCancelled:
        raise
    except (OSError,ValueError,TypeError,RuntimeError) as error:
        result.update(reason=str(error) if isinstance(error,ValueError) else
            'Recovery unavailable; inspect ownership, locks and original evidence. No automatic retry.',error_type=type(error).__name__)
    # Returned typed receipt is the operator channel; do not append payload to chat.
    return result
