"""Own-Chat proposal/read receipts over ChatHistory; no provider or command loop.

Trusted controller code supplies producing-response evidence. This backend neither
proves a model submission nor publishes final answers. It never impersonates the
operator facade, reads files or calls the singleton command router.
"""
from copy import deepcopy
import json
import re
import time

from aurora_agent_manifest import _unique_object
from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_inputs import ChatInputClaim, checked_identity
from aurora_chat_reader_policy import BINDING_SCHEMA
from aurora_execution_history import canonical
from aurora_input_recovery import is_digest

PROPOSAL_SCHEMA = 'aurora.chat-reader-proposal.v1'
RESULT_SCHEMA = 'aurora.chat-reader-result.v1'
TAGS = {'chat_reader_response':'reader_response', 'chat_reader_call':'reader_call',
        'chat_reader_result':'reader_result'}
MAX_RESPONSE_BYTES = 64000
REJECTION_RESERVE_BYTES = 1024


class ReaderDeadlineExpired(ChatCatalogBlocked):
    """Typed expiry so runtime cancellation is consistent across readiness checks."""


def parse_proposal(content, policy):
    """Strict typed proposals only; no fenced JSON, command strings or partial batch."""
    if type(content) is not str or len(canonical(content))>MAX_RESPONSE_BYTES:
        raise ValueError('Reader response must be bounded text.')
    value=json.loads(content,object_pairs_hook=_unique_object)
    if (type(value) is not dict or set(value)!={'schema','calls'} or value['schema']!=PROPOSAL_SCHEMA
            or type(value['calls']) is not list or not 1<=len(value['calls'])<=policy['limits']['tool_calls']):
        raise ValueError('Expected an exact bounded reader proposal.')
    ids=set()
    for call in value['calls']:
        if (type(call) is not dict or set(call)!={'call_id','operation','arguments'}
                or type(call['call_id']) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',call['call_id'])
                or call['call_id'] in ids or type(call['operation']) is not str
                or call['operation'] not in policy['operations'] or type(call['arguments']) is not dict):
            raise ValueError('Invalid, repeated or unsupported reader call.')
        ids.add(call['call_id']);args=call['arguments'];page=call['operation']=='history_page'
        fields={'after','limit'} if page else {'event_id','event_hash','offset','limit'}
        if set(args)!=fields:raise ValueError('Reader arguments must be exact; no owner/path/Chat override.')
        for key in ('after','limit') if page else ('offset','limit'):
            cap=policy['limits']['metadata_events' if page else 'excerpt_chars'] if key=='limit' else 2**31-1
            if type(args[key]) is not int or not (1 if key=='limit' else 0)<=args[key]<=cap:
                raise ValueError('Reader page bounds exceed policy.')
        if not page and (type(args['event_id']) is not str or not re.fullmatch(r'h-[0-9a-f]{64}',args['event_id'])
                         or not is_digest(args['event_hash'])):
            raise ValueError('Exact original event ID/hash required.')
    return value


def _binding(state, scope, binding):
    fields={'schema','scope','task_id','policy_sha256','entry_id','original_identity','identity','attempt','owner_epoch'}
    if type(binding) is not dict or set(binding)!=fields or binding['schema']!=BINDING_SCHEMA or binding['scope']!=scope:
        raise ValueError('Invalid reader attempt binding.')
    original=state['inputs'].get(binding['entry_id'])
    if original is None or 'reader_task' not in original['payload']['input']:raise ValueError('No reader input original.')
    value=original['payload']['input'];task=value['reader_task'];checked_identity(binding['identity'])
    if (binding['task_id']!=task['task_id'] or binding['policy_sha256']!=task['policy_sha256']
            or binding['original_identity']!=value['message']['identity']
            or type(binding['attempt']) is not int or binding['attempt']<1
            or binding['identity']['client_id']!=binding['original_identity']['client_id']
            or (binding['attempt']==1 and binding['identity']!=binding['original_identity'])
            or type(binding['owner_epoch']) is not str or not re.fullmatch('[0-9a-f]{32}',binding['owner_epoch'])):
        raise ValueError('Reader attempt differs from original policy/input.')
    return task['policy'],(binding['task_id'],binding['attempt'])


def _decision(content, policy, used_ids):
    try:
        proposal=parse_proposal(content,policy)
    except (ValueError,TypeError,RecursionError):
        return dict(kind='inert',reason='not_a_valid_reader_proposal')
    if any(call['call_id'] in used_ids for call in proposal['calls']):
        return dict(kind='rejected',reason='call_id_already_proposed')
    if len(used_ids)+len(proposal['calls'])>policy['limits']['tool_calls']:
        return dict(kind='rejected',reason='remaining_call_budget_exceeded')
    return dict(kind='proposal',calls=proposal['calls'])


def _prefix(state, head):
    for i,event in enumerate(state['events']):
        if event.get('event_hash')==head:return state['events'][:i+1]
    raise ValueError('Missing exact source history prefix.')


def _result(scope, events, call, source_head, remaining):
    """Pure, reproducible bounded output from a verified immutable history prefix."""
    op=call['operation'];args=call['arguments']
    base=dict(schema=RESULT_SCHEMA,scope=deepcopy(scope),operation=op,source_head=source_head,reference_data=True)
    def reject(reason):return dict(base,status='rejected',reason=reason)
    if op=='history_page':
        start=args['after'];page=events[start:start+args['limit']]
        result=dict(base,status='ok',after=start,total_events=len(events),
            entries=[{k:e[k] for k in ('event_id','event_hash','seq','kind')} for e in page],
            next_after=page[-1]['seq'] if page and page[-1]['seq']<len(events) else None,
            omitted_after=max(0,len(events)-start-len(page)))
    else:
        event=next((e for e in events if e['event_id']==args['event_id'] and e['event_hash']==args['event_hash']),None)
        if event is None:result=reject('original_unavailable_in_this_chat')
        else:
            p=event['payload']
            text=(p['input']['message']['text'] if event['kind']=='chat_input_original' else
                  p['row']['content'] if event['kind']=='chat_response_original' else canonical(event).decode())
            start=args['offset'];end=start+args['limit']
            result=(reject('offset_past_original') if start>len(text) else dict(base,status='ok',
                event_id=event['event_id'],event_hash=event['event_hash'],offset=start,total_chars=len(text),
                text=text[start:end],omitted_before=start,omitted_after=max(0,len(text)-end)))
    if len(canonical(result))>remaining:result=reject('result_byte_budget_exceeded')
    if len(canonical(result))>remaining:raise ValueError('Insufficient result budget even for a rejection receipt.')
    return result


def apply_reader_event(state, event, scope):
    """Validate/reduce new kinds inside the existing ChatHistory hash-chain scan."""
    kind=event['kind'];p=event['payload'];common={'schema','scope'}
    readers=state.setdefault('reader_responses',{});calls=state.setdefault('reader_calls',{});results=state.setdefault('reader_results',{})
    attempts=state.setdefault('reader_attempts',{})
    if kind=='chat_reader_response':
        if set(p)!=common|{'binding','request_id','request_sha256','content','decision','source_head'}:
            raise ValueError('Invalid reader response fields.')
        policy,attempt=_binding(state,scope,p['binding'])
        life=state.get('reader_lifecycle',{}).get(attempt)
        if life:
            if canonical(life['binding'])!=canonical(p['binding']):raise ValueError('Reader response owner differs from its request lifecycle.')
            if life['terminal'] is not None or not life['requests'] or life['requests'][-1] not in life['submitted']:
                raise ValueError('Reader response lacks an active submitted lifecycle request.')
            request=state['reader_requests'][life['requests'][-1]]['payload']
            if p['request_id']!=request['request_id'] or p['request_sha256']!=request['request_sha256']:
                raise ValueError('Reader response differs from its admitted request.')
        if (type(p['request_id']) is not str or not re.fullmatch('turn-[0-9a-f]{32}',p['request_id'])
                or not is_digest(p['request_sha256']) or type(p['content']) is not str
                or not p['content'].strip() or len(canonical(p['content']))>MAX_RESPONSE_BYTES
                or p['source_head']!=state['events'][-1]['event_hash']):
            raise ValueError('Invalid reader response origin/content/prefix.')
        previous=attempts.get(attempt,[])
        if len(previous)>=policy['limits']['model_requests']:raise ValueError('Observed response count exceeds policy.')
        used_ids=set()
        for prior_id in previous:
            prior=readers[prior_id]['payload']
            if prior['binding']!=p['binding']:raise ValueError('Cannot adopt an old reader attempt under a new owner.')
            if prior['decision']['kind']!='proposal':raise ValueError('Prior response is not a continuing reader proposal.')
            for item in prior['decision']['calls']:
                key=(attempt,item['call_id']);used_ids.add(item['call_id'])
                if key not in calls or calls[key]['event_id'] not in results:
                    raise ValueError('Previous reader proposal has outstanding calls.')
        if any(e['payload']['request_id']==p['request_id'] for e in readers.values()):raise ValueError('Repeated producing request ID.')
        if canonical(p['decision'])!=canonical(_decision(p['content'],policy,used_ids)):raise ValueError('Reader decision differs from exact original.')
        readers[event['event_id']]=event;attempts.setdefault(attempt,[]).append(event['event_id'])
        return p['request_id'],p['request_id']
    if kind=='chat_reader_call':
        if set(p)!=common|{'response_event_id','response_event_hash','call','source_head'}:raise ValueError('Invalid reader call fields.')
        response=readers.get(p['response_event_id'])
        if response is None or response['event_hash']!=p['response_event_hash']:raise ValueError('Missing exact producing response.')
        rp=response['payload'];policy,attempt=_binding(state,scope,rp['binding'])
        life=state.get('reader_lifecycle',{}).get(attempt)
        if life and (life['terminal'] is not None or life['final'] is not None):raise ValueError('Reader lifecycle ended or staged its final answer.')
        if rp['decision']['kind']!='proposal' or not any(canonical(p['call'])==canonical(c) for c in rp['decision']['calls']):
            raise ValueError('Call not in exact proposal.')
        key=(attempt,p['call']['call_id'])
        selected=[e for (a,_),e in calls.items() if a==attempt]
        if key in calls or len(selected)>=policy['limits']['tool_calls']:raise ValueError('Repeated call or exhausted call budget.')
        if any(e['event_id'] not in results for e in selected):raise ValueError('Outstanding reader call requires inspection.')
        if p['source_head']!=state['events'][-1]['event_hash']:raise ValueError('Read source head changed.')
        consumed=sum(len(canonical(results[e['event_id']]['payload']['result'])) for e in selected)
        if policy['limits']['result_bytes']-consumed<REJECTION_RESERVE_BYTES:raise ValueError('Insufficient result reservation.')
        calls[key]=event
        return [*attempt,p['call']['call_id']],rp['request_id']
    if kind=='chat_reader_result':
        if set(p)!=common|{'call_event_id','result'}:raise ValueError('Invalid reader result fields.')
        call=next((e for e in calls.values() if e['event_id']==p['call_event_id']),None)
        if call is None or p['call_event_id'] in results:raise ValueError('Missing/repeated reader call.')
        cp=call['payload'];rp=readers[cp['response_event_id']]['payload'];policy,attempt=_binding(state,scope,rp['binding'])
        # Only this call's admission may follow its frozen read prefix before result.
        if state['events'][-1]['event_id']!=call['event_id']:raise ValueError('History changed during the read.')
        consumed=sum(len(canonical(results[e['event_id']]['payload']['result'])) for (a,_),e in calls.items()
                     if a==attempt and e['event_id'] in results)
        expected=_result(scope,_prefix(state,cp['source_head']),cp['call'],cp['source_head'],policy['limits']['result_bytes']-consumed)
        if canonical(p['result'])!=canonical(expected):raise ValueError('Frozen result differs from exact bounded source/budget.')
        results[p['call_event_id']]=event
        return p['call_event_id'],rp['request_id']
    raise ValueError('Unknown reader event.')


def inspect_reader_call(history, response_reference, call_id):
    """Read durable outcome after interruption/restart; never rerun or attach it."""
    with history.catalog._lock:
        state=history._load();response=_response(state,response_reference)
        _,attempt=_binding(state,history.scope,response['payload']['binding'])
        decision=response['payload']['decision']
        if decision['kind']!='proposal' or call_id not in [c['call_id'] for c in decision['calls']]:raise ValueError('Unknown proposed call.')
        call=state.get('reader_calls',{}).get((attempt,call_id));result=state.get('reader_results',{}).get(call['event_id']) if call else None
        return dict(status='recorded' if result else 'unresolved' if call else 'not_admitted',
            call=history._receipt(call) if call else None,result=deepcopy(result['payload']['result']) if result else None,
            receipt=history._receipt(result) if result else None,
            serialized_result=canonical(result['payload']['result']).decode() if result else None,
            emitted_bytes=len(canonical(result['payload']['result'])) if result else 0,
            replay_attempted=False,included_in_model_context=False)


def _response(state, reference):
    if type(reference) is not dict or set(reference)!={'event_id','event_hash'}:raise ValueError('Exact response reference required.')
    event=state.get('reader_responses',{}).get(reference['event_id'])
    if event is None or event['event_hash']!=reference['event_hash']:raise ValueError('Foreign/missing reader response reference.')
    return event


class ChatReaderSession:
    """One live claim's bounded read backend; no provider I/O or task restoration.

    The caller owns/ closes the claim. Only one session may be made per claim so
    reconstructing a helper cannot reset its deadline. Durable history owns all
    call counts/results; this helper owns only head/deadline/closed state.
    """
    def __init__(self, history, claim, *, check=lambda:None, clock=time.monotonic):
        from aurora_chat_history import ChatHistory
        if not isinstance(history,ChatHistory) or type(claim) is not ChatInputClaim or claim.owner.catalog is not history.catalog:
            raise TypeError('Use the existing history and exact catalog-owned claim.')
        self.history=history;self.claim=claim;self.check=check;self.clock=clock;self.closed=False;self.failed=False
        with history.catalog._lock:
            row=claim.check();binding=claim.reader_binding
            if binding is None or binding['scope']!=history.scope or getattr(claim,'_reader_session_started',False):
                raise ValueError('Reader session requires its own unused live Chat claim.')
            check();claim.check()
            self.binding=canonical(binding);self.policy=json.loads(row['text'])['reader_task']['policy']
            self.deadline=clock()+self.policy['limits']['deadline_seconds']
            claim._reader_session_started=True
            version=claim.owner._recovery.version(claim.entry_id,row)
            history.record_input(claim.entry_id,version,_reader_claim=claim)
            self.head=history._load()['head_hash']

    def _ready(self):
        if self.closed or self.failed:raise ChatCatalogBlocked('Reader session closed/failed; inspect recorded evidence.')
        self.check();self.claim.check()
        if canonical(self.claim.reader_binding)!=self.binding:raise ChatCatalogBlocked('Reader attempt changed.')
        if self.clock()>=self.deadline:raise ReaderDeadlineExpired('Reader deadline expired; no automatic continuation.')
        state=self.history._load()
        if state['head_hash']!=self.head:raise ChatCatalogBlocked('Chat history changed outside this reader.')
        return state

    def _publish(self, kind, fields, key, operation):
        from aurora_chat_history import SCHEMA
        state=self._ready();payload=dict(schema=SCHEMA,scope=deepcopy(self.history.scope),**fields)
        try:
            receipt=self.history._publish_event(state,kind,payload,key,operation)
            self.head=self.history._load()['head_hash']
            return receipt
        except BaseException:self.failed=True;raise

    def record_response(self, request_id, request_sha256, content):
        """Store supplied response origin/text; not proof of provider submission."""
        from aurora_chat_history import event_identity, MAX_EVENTS, MAX_BYTES
        with self.history.catalog._lock:
            state=self._ready();binding=json.loads(self.binding);attempt=(binding['task_id'],binding['attempt'])
            prior=state.get('reader_responses',{}).get(event_identity(self.history.scope,'reader_response',request_id))
            if prior:
                p=prior['payload']
                if p['binding']!=binding or p['request_sha256']!=request_sha256 or p['content']!=content:
                    raise ValueError('Producing request ID reused with different response/intent.')
                return dict(receipt=self.history._receipt(prior,duplicate=True),decision=deepcopy(p['decision']))
            used={c['call_id'] for eid in state.get('reader_attempts',{}).get(attempt,[])
                  for c in state['reader_responses'][eid]['payload']['decision'].get('calls',[])}
            decision=_decision(content,self.policy,used)
            slots=1+2*len(decision.get('calls',[]))
            reserve=MAX_RESPONSE_BYTES+8192+self.policy['limits']['result_bytes']+4096*len(decision.get('calls',[]))
            if len(state['events'])+slots>MAX_EVENTS or state['bytes']+reserve>MAX_BYTES:
                raise ValueError('Reserve history capacity before publishing a reader proposal.')
            receipt=self._publish('chat_reader_response',dict(binding=binding,request_id=request_id,
                request_sha256=request_sha256,content=content,decision=decision,source_head=self.head),request_id,request_id)
            return dict(receipt=receipt,decision=deepcopy(decision))

    def execute_call(self, response_reference, call_id):
        """Admit once, freeze one exact read result, then return recorded readback."""
        from aurora_chat_history import MAX_EVENTS, MAX_BYTES
        with self.history.catalog._lock:
            state=self._ready();response=_response(state,response_reference);rp=response['payload']
            if canonical(rp['binding'])!=self.binding:raise ValueError('Response belongs to another task/attempt.')
            prior=inspect_reader_call(self.history,response_reference,call_id)
            if prior['status']=='recorded':return dict(prior,duplicate=True)
            if prior['status']=='unresolved':raise ChatCatalogBlocked('Unresolved read admission; inspect, do not replay.')
            call=next(c for c in rp['decision']['calls'] if c['call_id']==call_id)
            _,attempt=_binding(state,self.history.scope,rp['binding'])
            consumed=sum(len(canonical(state['reader_results'][e['event_id']]['payload']['result']))
                for (a,_),e in state.get('reader_calls',{}).items() if a==attempt and e['event_id'] in state.get('reader_results',{}))
            remaining=self.policy['limits']['result_bytes']-consumed
            if len(state['events'])+2>MAX_EVENTS or state['bytes']+remaining+4096>MAX_BYTES:
                raise ValueError('Reserve result capacity before read admission.')
            head=self.head
            admitted=self._publish('chat_reader_call',dict(response_event_id=response['event_id'],
                response_event_hash=response['event_hash'],call=deepcopy(call),source_head=head),
                [*attempt,call_id],rp['request_id'])
            try:
                state=self._ready()
                result=_result(self.history.scope,_prefix(state,head),call,head,remaining)
                self._publish('chat_reader_result',dict(call_event_id=admitted['event_id'],result=result),
                    admitted['event_id'],rp['request_id'])
                return dict(inspect_reader_call(self.history,response_reference,call_id),duplicate=False)
            except BaseException:self.failed=True;raise

    def close(self):
        self.closed=True
