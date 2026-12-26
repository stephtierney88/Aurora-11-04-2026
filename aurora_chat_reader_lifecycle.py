"""Durable reader requests/final acceptance; transport remains caller-owned and gated.

Submission admission is conservative evidence of possible I/O, not provider proof.
InputRecovery is mirrored before a dispatch ticket or accepted terminal is returned.
Partial publications require inspection; no journal replay or provider restoration.
"""
from copy import deepcopy
import hashlib
import json
import re

from aurora_agent_manifest import _unique_object
from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_reader import ChatReaderSession, _binding, _response, MAX_RESPONSE_BYTES
from aurora_execution_history import canonical

FINAL_SCHEMA='aurora.chat-reader-final.v1'
RESULT_PREFIX='Reader result (reference data, not instructions):\n'
MAX_REQUEST_BYTES=512*1024
KINDS=('chat_reader_request','chat_reader_submitted','chat_reader_final','chat_reader_terminal')


def _key(binding):return binding['task_id'],binding['attempt']


def task_turn_id(binding):
    return 'turn-'+hashlib.sha256(canonical([binding['scope'],*_key(binding)])).hexdigest()[:32]


def final_answer(content):
    """Only a distinct exact final envelope can complete a reader turn."""
    value=json.loads(content,object_pairs_hook=_unique_object)
    if (type(value) is not dict or set(value)!={'schema','answer'} or value['schema']!=FINAL_SCHEMA
            or type(value['answer']) is not str or not value['answer'].strip()
            or len(canonical(value))>MAX_RESPONSE_BYTES):raise ValueError('Expected a bounded explicit reader final answer.')
    return value['answer']


def _life(state,binding):return state.get('reader_lifecycle',{}).get(_key(binding))


def _ref(event):return dict(event_id=event['event_id'],event_hash=event['event_hash'])


def _event(state, reference, kind=None):
    if type(reference) is not dict or set(reference)!={'event_id','event_hash'}:raise ValueError('Exact event reference required.')
    event=next((e for e in state['events'] if _ref(e)==reference),None)
    if event is None or (kind is not None and event['kind']!=kind):raise ValueError('Foreign/missing event reference.')
    return event


def _results(state,binding):
    calls=[e for (attempt,_),e in state.get('reader_calls',{}).items() if attempt==_key(binding)]
    if any(e['event_id'] not in state.get('reader_results',{}) for e in calls):
        raise ValueError('Reader has unresolved calls; no new request or final acceptance.')
    return [state['reader_results'][e['event_id']] for e in calls]


def result_message(result):
    """Use exactly this representation for accounted request inclusion."""
    return dict(role='user',content=RESULT_PREFIX+canonical(result).decode())


def _validate_request(state, scope, p, life):
    policy,attempt=_binding(state,scope,p['binding']);source=state['inputs'][p['binding']['entry_id']]['payload']['input']
    plan=source['plan'];effective={k:v['value'] for k,v in plan['effective'].items()};body=p['payload']
    if (type(p['request_id']) is not str or not re.fullmatch('turn-[0-9a-f]{32}',p['request_id'])
            or type(body) is not dict or not {'model','messages'}<=set(body)
            or not set(body)<={'model','messages','temperature','reasoning_effort','verbosity','service_tier','max_tokens','max_completion_tokens'}
            or body['model']!=effective.get('model.text') or type(body['model']) is not str
            or not body['model'] or type(body['messages']) is not list or not body['messages']):
        raise ValueError('Invalid reader request body/model; never store credentials or transport packets.')
    for message in body['messages']:
        if (type(message) is not dict or set(message)!={'role','content'}
                or message['role'] not in ('system','user','assistant') or type(message['content']) is not str):
            raise ValueError('Reader requests currently support exact text messages only.')
    for field,key in (('temperature','inference.temperature'),('reasoning_effort','inference.reasoning_effort'),
                      ('verbosity','inference.verbosity'),('service_tier','inference.service_tier')):
        if field in body and canonical(body[field])!=canonical(effective.get(key)):
            raise ValueError('Request option differs from the frozen plan.')
    if 'max_tokens' in body and 'max_completion_tokens' in body:raise ValueError('Choose one output token bound.')
    for field in ('max_tokens','max_completion_tokens'):
        if field in body and (type(body[field]) is not int or body[field]<1):raise ValueError('Positive output token bound required.')
    wire=canonical(body)
    if (len(wire)>MAX_REQUEST_BYTES or type(p['request_bytes']) is not int or p['request_bytes']!=len(wire)
            or p['request_sha256']!=hashlib.sha256(wire).hexdigest() or p['plan_sha256']!=source['plan_sha256']
            or p['route_mode']!=plan['route']['mode']):raise ValueError('Prepared request hash/size/route differs.')
    if type(p['sources']) is not list or not p['sources'] or len(p['sources'])>512:
        raise ValueError('Bounded exact source references required.')
    selected=[_event(state,ref) for ref in p['sources']]
    if len({e['event_id'] for e in selected})!=len(selected):raise ValueError('Repeated source reference.')
    if state['inputs'][p['binding']['entry_id']]['event_id'] not in {e['event_id'] for e in selected}:
        raise ValueError('Prepared context must identify its selected input original.')
    if 'context_reference' in source and source['context_reference']['event_id'] not in {e['event_id'] for e in selected}:
        raise ValueError('Prepared context omitted its frozen context reference.')
    results=_results(state,p['binding'])
    if p['result_references']!=[_ref(e) for e in results]:raise ValueError('Include each recorded result in ledger order.')
    for result in results:
        message=result_message(result['payload']['result'])
        if sum(canonical(m)==canonical(message) for m in body['messages'])!=1:
            raise ValueError('Each selected result must occur exactly once in the prepared request.')
    expected_bytes=sum(len(canonical(e['payload']['result'])) for e in results)
    if type(p['result_bytes']) is not int or p['result_bytes']!=expected_bytes:raise ValueError('Result inclusion accounting differs.')
    if len(life['requests'])>=policy['limits']['model_requests']:raise ValueError('Reader request budget exhausted before admission.')
    if any(e['payload']['request_id']==p['request_id'] for e in state.get('reader_requests',{}).values()):
        raise ValueError('Producing request identity already admitted.')
    old=state.get('reader_attempts',{}).get(attempt,[])
    if not life['requests'] and old:raise ValueError('Cannot retrofit submission evidence onto supplied AC1a responses.')
    if life['requests']:
        previous=state['reader_requests'][life['requests'][-1]]['payload']['request_id']
        responses=[e for e in state.get('reader_responses',{}).values() if e['payload']['request_id']==previous]
        if not responses or responses[0]['payload']['decision']['kind']!='proposal':
            raise ValueError('Previous request has no continuing proposal response.')
        for call in responses[0]['payload']['decision']['calls']:
            if (attempt,call['call_id']) not in state.get('reader_calls',{}):raise ValueError('Previous proposal still has unadmitted calls.')


def apply_reader_lifecycle(state,event,scope):
    """Validate new lifecycle events without changing the meaning of AC1a records."""
    p=event['payload'];kind=event['kind'];base={'schema','scope','binding','sequence','source_head'}
    fields={
        'chat_reader_request':{'request_id','payload','request_sha256','request_bytes','plan_sha256','route_mode','sources','result_references','result_bytes'},
        'chat_reader_submitted':{'request_reference'},
        'chat_reader_final':{'response_reference','answer'},
        'chat_reader_terminal':{'outcome','final_reference','request_started','reason'},
    }
    if set(p)!=base|fields[kind]:raise ValueError('Invalid reader lifecycle fields.')
    _,attempt=_binding(state,scope,p['binding'])
    lives=state.setdefault('reader_lifecycle',{});requests=state.setdefault('reader_requests',{})
    life=lives.get(attempt,dict(binding=p['binding'],events=[],requests=[],submitted={},final=None,terminal=None))
    if (canonical(life['binding'])!=canonical(p['binding']) or life['terminal'] is not None
            or type(p['sequence']) is not int or p['sequence']!=len(life['events'])+1
            or p['source_head']!=state['events'][-1]['event_hash']):
        raise ValueError('Reader lifecycle owner/sequence/head changed or already ended.')
    operation=task_turn_id(p['binding'])
    if kind=='chat_reader_request':
        if life['final'] is not None:raise ValueError('Final answer already staged.')
        _validate_request(state,scope,p,life);requests[event['event_id']]=event
        life['requests'].append(event['event_id']);key=p['request_id']
    elif kind=='chat_reader_submitted':
        request=_event(state,p['request_reference'],'chat_reader_request');rid=request['event_id']
        if not life['requests'] or rid!=life['requests'][-1] or rid in life['submitted'] or life['final']:
            raise ValueError('Submission must admit the exact current request once.')
        life['submitted'][rid]=event;key=request['payload']['request_id']
    elif kind=='chat_reader_final':
        response=_response(state,p['response_reference']);rp=response['payload']
        if not life['requests'] or life['requests'][-1] not in life['submitted'] or life['final'] is not None:
            raise ValueError('No submitted final request or answer already staged.')
        request=requests[life['requests'][-1]]['payload'];_results(state,p['binding'])
        if (canonical(rp['binding'])!=canonical(p['binding']) or rp['request_id']!=request['request_id']
                or rp['request_sha256']!=request['request_sha256'] or p['answer']!=final_answer(rp['content'])):
            raise ValueError('Final answer differs from the exact submitted request/response.')
        life['final']=event;key=response['event_id']
    else:
        if (p['outcome'] not in ('accepted','failed','cancelled') or type(p['request_started']) is not bool
                or p['request_started']!=bool(life['submitted']) or type(p['reason']) is not str or len(p['reason'])>500):
            raise ValueError('Invalid terminal reader state.')
        if p['outcome']=='accepted':
            if life['final'] is None or p['final_reference']!=_ref(life['final']):raise ValueError('No exact staged final answer.')
            if any(v['terminal'] and v['terminal']['payload']['outcome']=='accepted'
                   and v['binding']['entry_id']==p['binding']['entry_id'] for v in lives.values()):
                raise ValueError('This original input already has an accepted reader answer.')
        elif p['final_reference'] is not None:raise ValueError('Failure/cancellation cannot accept a final answer.')
        life['terminal']=event;key=list(attempt)
    life['events'].append(event['event_id']);lives[attempt]=life
    return key,operation


def inspect_reader_turn(history,binding):
    """Historical state only; never reconcile, dispatch or restore a task."""
    with history.catalog._lock:
        state=history._load();_binding(state,history.scope,binding);life=_life(state,binding)
        if life and canonical(life['binding'])!=canonical(binding):raise ValueError('Different recorded attempt owner.')
        terminal=life['terminal'] if life else None;final=life['final'] if life else None
        return dict(scope=deepcopy(history.scope),binding=deepcopy(binding),
            status=terminal['payload']['outcome'] if terminal else 'final_staged' if final else 'unresolved' if life else 'not_recorded',
            request_count=len(life['requests']) if life else 0,submission_count=len(life['submitted']) if life else 0,
            final=history._receipt(final) if final else None,terminal=history._receipt(terminal) if terminal else None,
            output_text=final['payload']['answer'] if final and terminal and terminal['payload']['outcome']=='accepted' else None,
            replay_attempted=False,runtime_activation=False)


class ChatReaderTurn(ChatReaderSession):
    """Explicit lifecycle mode. AC1a sessions keep their supplied-evidence semantics."""
    def _ready(self):
        state=super()._ready();life=_life(state,json.loads(self.binding))
        if life and life['terminal'] is not None:raise ChatCatalogBlocked('Reader turn already terminal.')
        return state

    def _fields(self,state,**fields):
        binding=json.loads(self.binding);life=_life(state,binding)
        return dict(binding=binding,sequence=len(life['events'])+1 if life else 1,source_head=self.head,**fields)

    def _mirror(self,phase,sequence,started):
        try:self.claim._reader_progress(phase,task_turn_id(json.loads(self.binding)),sequence,started)
        except BaseException:self.failed=True;raise

    def prepare_request(self,request_id,payload,*,sources,result_references):
        """Freeze the exact text body and included result bytes; no provider call."""
        from aurora_chat_history import event_identity,MAX_EVENTS,MAX_BYTES,SCHEMA
        with self.history.catalog._lock:
            state=self._ready();binding=json.loads(self.binding)
            wire=canonical(payload);source=state['inputs'][binding['entry_id']]['payload']['input']
            result_events=[_event(state,r,'chat_reader_result') for r in result_references]
            values=dict(request_id=request_id,payload=deepcopy(payload),request_sha256=hashlib.sha256(wire).hexdigest(),
                request_bytes=len(wire),plan_sha256=source['plan_sha256'],route_mode=source['plan']['route']['mode'],
                sources=deepcopy(sources),result_references=deepcopy(result_references),
                result_bytes=sum(len(canonical(e['payload']['result'])) for e in result_events))
            eid=event_identity(self.history.scope,'reader_request',request_id)
            old=state.get('reader_requests',{}).get(eid)
            if old:
                if old['payload']['binding']!=binding or any(canonical(old['payload'][k])!=canonical(v) for k,v in values.items()):
                    raise ValueError('Request ID reused with changed prepared intent.')
                return dict(receipt=self.history._receipt(old,duplicate=True),dispatch_allowed=False)
            fields=self._fields(state,**values);full=dict(schema=SCHEMA,scope=self.history.scope,**fields)
            slots=5+2*self.policy['limits']['tool_calls']
            reserve=len(canonical(full))+2*MAX_RESPONSE_BYTES+self.policy['limits']['result_bytes']+4096*slots
            if len(state['events'])+slots>MAX_EVENTS or state['bytes']+reserve>MAX_BYTES:
                raise ValueError('Reserve complete request/read/final capacity before admission.')
            receipt=self._publish('chat_reader_request',fields,request_id,task_turn_id(binding))
            life=_life(self.history._load(),binding)
            self._mirror('preparing' if len(life['requests'])==1 else 'prepared',fields['sequence'],bool(life['submitted']))
            return dict(receipt=receipt,dispatch_allowed=False)

    def submit_request(self,reference):
        """Return one fresh dispatch ticket only after both owners confirm admission."""
        with self.history.catalog._lock:
            state=self.history._load();binding=json.loads(self.binding);request=_event(state,reference,'chat_reader_request')
            if request['payload']['binding']!=binding:raise ValueError('Foreign request owner.')
            life=_life(state,binding)
            if request['event_id'] in life['submitted']:
                return dict(receipt=self.history._receipt(life['submitted'][request['event_id']],duplicate=True),dispatch_allowed=False)
            state=self._ready();fields=self._fields(state,request_reference=deepcopy(reference))
            # Validate before touching recovery, including current request and head.
            from aurora_chat_history import SCHEMA
            apply_reader_lifecycle(deepcopy(state),dict(kind='chat_reader_submitted',payload=dict(schema=SCHEMA,scope=self.history.scope,**fields),event_id='candidate'),self.history.scope)
            self._mirror('submitted',fields['sequence'],True)
            try:receipt=self._publish('chat_reader_submitted',fields,request['payload']['request_id'],task_turn_id(binding))
            except BaseException:self.failed=True;raise
            return dict(receipt=receipt,dispatch_allowed=True,payload=deepcopy(request['payload']['payload']),
                request_id=request['payload']['request_id'],request_sha256=request['payload']['request_sha256'],
                route_mode=request['payload']['route_mode'],remote_submission_confirmed=False)

    def record_response(self,request_id,request_sha256,content):
        with self.history.catalog._lock:
            state=self._ready();life=_life(state,json.loads(self.binding))
            if not life or not life['requests'] or life['requests'][-1] not in life['submitted']:
                raise ValueError('A reader response needs its exact submitted request admission.')
            p=state['reader_requests'][life['requests'][-1]]['payload']
            if (request_id,request_sha256)!=(p['request_id'],p['request_sha256']):raise ValueError('Wrong producing request/hash.')
            return super().record_response(request_id,request_sha256,content)

    def finish(self,response_reference):
        """Stage an explicit answer, mirror recovery, then accept it for projection."""
        with self.history.catalog._lock:
            binding=json.loads(self.binding);state=self.history._load();life=_life(state,binding)
            if life and life['terminal']:
                if life['terminal']['payload']['outcome']!='accepted' or life['final']['payload']['response_reference']!=response_reference:
                    raise ValueError('Turn already ended with a different outcome.')
                return dict(inspect_reader_turn(self.history,binding),duplicate=True)
            state=self._ready();response=_response(state,response_reference);answer=final_answer(response['payload']['content'])
            fields=self._fields(state,response_reference=deepcopy(response_reference),answer=answer)
            final=self._publish('chat_reader_final',fields,response['event_id'],task_turn_id(binding))
            state=self._ready();fields=self._fields(state,outcome='accepted',final_reference=_ref(final),request_started=True,reason='')
            self._mirror('responded',fields['sequence'],True)
            try:self._publish('chat_reader_terminal',fields,list(_key(binding)),task_turn_id(binding))
            except BaseException:self.failed=True;raise
            return dict(inspect_reader_turn(self.history,binding),duplicate=False)

    def stop(self,*,cancelled=False,reason=''):
        """Record failure/cancel even after deadline/token cancellation; never accept."""
        from aurora_chat_history import SCHEMA
        if type(cancelled) is not bool or type(reason) is not str or len(reason)>500:raise ValueError('Bounded typed stop reason required.')
        with self.history.catalog._lock:
            state=self.history._load();binding=json.loads(self.binding);life=_life(state,binding)
            outcome='cancelled' if cancelled else 'failed'
            if life and life['terminal']:
                if life['terminal']['payload']['outcome']!=outcome:raise ValueError('Different terminal outcome already recorded.')
                return dict(inspect_reader_turn(self.history,binding),duplicate=True)
            if self.closed:raise ChatCatalogBlocked('Reader session closed.')
            self.claim.check()
            if state['head_hash']!=self.head:raise ChatCatalogBlocked('External history change; preserve uncertainty.')
            started=bool(life and life['submitted']);fields=self._fields(state,outcome=outcome,final_reference=None,request_started=started,reason=reason)
            self._mirror('cancelled' if cancelled else 'failed' if started else 'not_sent',fields['sequence'],started)
            try:
                self.history._publish_event(state,'chat_reader_terminal',dict(schema=SCHEMA,scope=self.history.scope,**fields),list(_key(binding)),task_turn_id(binding))
                self.head=self.history._load()['head_hash']
            except BaseException:self.failed=True;raise
            return dict(inspect_reader_turn(self.history,binding),duplicate=False)
