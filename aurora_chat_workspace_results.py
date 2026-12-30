"""WB1b exact workspace results in existing ChatHistory, without dispatch/claims.

Trusted controllers supply producing-response evidence and the existing direct
service's returned bytes. This publisher neither runs a tool nor proves a provider
submission. Missing results remain gaps; inspection never reconstructs source data.
"""
from copy import deepcopy
from contextlib import ExitStack
import hashlib
import json
import re
import time

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_workspace_policy import (checked_workspace_attempt,workspace_attempt,
    parse_workspace_proposal,prepare_workspace_read)
from aurora_execution_history import canonical
from aurora_input_recovery import is_digest

TAGS={'chat_workspace_response':'workspace_response','chat_workspace_call':'workspace_call',
      'chat_workspace_result':'workspace_result'}
RESULT_SCHEMA='aurora.chat-workspace-result.v1'
MIN_RESULT_RESERVE=1024


class WorkspaceDeadlineExpired(ChatCatalogBlocked):
    """Typed expiry for runtime cancellation; remains a blocked publisher outcome."""
MAX_RESPONSE_BYTES=32768


def _sha(value):return hashlib.sha256(value).hexdigest()
def _ref(event):return dict(event_id=event['event_id'],event_hash=event['event_hash'])
def _key(binding):return binding['task_id'],binding['attempt']


def _event(state, reference, kind):
    if type(reference) is not dict or set(reference)!={'event_id','event_hash'}:raise ValueError('Exact event reference required.')
    event=next((e for e in state['events'] if e['event_id']==reference['event_id']),None)
    if event is None or event['event_hash']!=reference['event_hash'] or event['kind']!=kind:
        raise ValueError('Foreign/missing workspace event reference.')
    return event


def _task(state,scope,binding):
    if type(binding) is not dict or binding.get('scope')!=scope:raise ValueError('Foreign workspace scope.')
    original=state['inputs'].get(binding.get('entry_id'))
    if original is None or 'workspace_task' not in original['payload']['input']:raise ValueError('Workspace original required.')
    task=original['payload']['input']['workspace_task'];checked_workspace_attempt(binding,task)
    if binding['original_identity']!=original['payload']['input']['message']['identity']:raise ValueError('Foreign original identity.')
    return task


def _lifecycle_open(state,binding):
    """Supplied-evidence sessions stay valid; lifecycle-bound ones cannot bypass it."""
    life=state.get('workspace_lifecycle',{}).get(_key(binding))
    if life and (canonical(life['binding'])!=canonical(binding) or life['terminal'] is not None or life['final'] is not None):
        raise ValueError('Workspace lifecycle owner changed or turn ended/staged final.')
    return life


def _decision(content,selection,used):
    try:proposal=parse_workspace_proposal(content,selection)
    except (ValueError,TypeError,RecursionError):return dict(kind='inert',reason='not_a_valid_workspace_proposal')
    if any(c['call_id'] in used for c in proposal['calls']):return dict(kind='rejected',reason='call_id_already_proposed')
    if len(used)+len(proposal['calls'])>selection['policy']['limits']['tool_calls']:
        return dict(kind='rejected',reason='remaining_call_budget_exceeded')
    return dict(kind='proposal',calls=proposal['calls'])


def _plan(task,binding,response,call):
    if call['operation']=='workspace_sources':return None
    return prepare_workspace_read(task,binding,response_reference=_ref(response),call_id=call['call_id'],**call['arguments'])


def _context(state,scope,call_event):
    cp=call_event['payload'];response=_event(state,cp['response_reference'],'chat_workspace_response')
    binding=response['payload']['binding'];task=_task(state,scope,binding)
    return task,binding,response,_plan(task,binding,response,cp['call'])


def _remaining(state,task,binding):
    results=state.get('workspace_results',{})
    calls=[e for (attempt,_),e in state.get('workspace_calls',{}).items() if attempt==_key(binding)]
    if any(e['event_id'] not in results for e in calls):raise ValueError('Outstanding workspace call; inspect, never replay.')
    used=sum(len(canonical(results[e['event_id']]['payload']['result'])) for e in calls)
    return task['selection']['policy']['limits']['result_bytes']-used


def _metadata(task,call):
    entries=task['selection']['manifest']['entries'];args=call['arguments'];start=args['after'];end=start+args['limit']
    return dict(schema=RESULT_SCHEMA,operation='workspace_sources',reference_data=True,status='ok',
        manifest_version=task['selection']['manifest']['version'],entries=deepcopy(entries[start:end]),
        after=start,total_sources=len(entries),omitted_after=max(0,len(entries)-end))


def _proof(plan,terminal):
    """Bound exact successful terminal metadata to the frozen direct v1 intent."""
    from aurora_direct_evidence import direct_evidence_identity,evaluate_direct_evidence
    from aurora_direct_routes import CLIENT_ID
    value=json.loads(plan.wire);request=value['request'];identity=direct_evidence_identity(plan)
    if (type(terminal) is not dict or terminal.get('client_id')!=CLIENT_ID
            or terminal.get('request_id')!=request['request_id'] or terminal.get('message_id')!=request['job_id']
            or terminal.get('direct_intent')!=plan.review() or terminal.get('status')!='file_read'
            or terminal.get('terminal') is not True or terminal.get('durable_completion') is not True
            or terminal.get('delivery_status')!='completed'):
        raise ValueError('Exact durable successful direct terminal required; preserve the publication gap.')
    review=terminal.get('direct_evidence',{})
    evidence=dict(**identity,kind='file_read',details=review.get('observed_details'),output=None)
    expected=evaluate_direct_evidence(plan,canonical(evidence),current_binding_raw=canonical(value['binding']),dispatch_state='sent')
    if review!=expected:raise ValueError('Direct terminal evidence differs from prepared intent.')
    details=review['observed_details']
    if terminal.get('output_metadata')!=dict(bytes=details['read_bytes'],sha256=details['content_sha256'],storage='delivery_only'):
        raise ValueError('Terminal output metadata differs.')
    return dict(client_id=CLIENT_ID,request_id=request['request_id'],job_id=request['job_id'],
        intent_sha256=identity['intent_sha256'],terminal_sha256=_sha(canonical(terminal)),
        source_sha256=details['source_sha256'],source_bytes=details['source_bytes'],
        offset=details['offset'],read_bytes=details['read_bytes'],content_sha256=details['content_sha256'])


def _read_base(task,call,proof):
    args=call['arguments'];source=next(s for s in task['selection']['manifest']['entries'] if s['source_id']==args['source_id'])
    return dict(schema=RESULT_SCHEMA,operation='read_workspace',reference_data=True,
        source_id=source['source_id'],source_sha256=source['expected_sha256'],source_bytes=source['source_bytes'],
        offset=args['offset'],requested_bytes=args['limit'],read_bytes=proof['read_bytes'],raw_sha256=proof['content_sha256'],
        omitted_before=args['offset'],omitted_after=source['source_bytes']-args['offset']-proof['read_bytes'])


def _check_result(task,binding,response,call,result,proof,remaining):
    if type(result) is not dict or len(canonical(result))>remaining:raise ValueError('Workspace result exceeds reserved bytes.')
    if call['operation']=='workspace_sources':
        if proof is not None or canonical(result)!=canonical(_metadata(task,call)):raise ValueError('Metadata result differs from frozen selection.')
        return
    plan=_plan(task,binding,response,call);request=json.loads(plan.wire)['request'];source=next(
        s for s in task['selection']['manifest']['entries'] if s['source_id']==call['arguments']['source_id'])
    fields={'client_id','request_id','job_id','intent_sha256','terminal_sha256','source_sha256','source_bytes','offset','read_bytes','content_sha256'}
    if type(proof) is not dict or set(proof)!=fields:raise ValueError('Closed direct reference required.')
    from aurora_direct_routes import CLIENT_ID
    if (proof['client_id']!=CLIENT_ID or proof['request_id']!=request['request_id'] or proof['job_id']!=request['job_id']
            or proof['intent_sha256']!=_sha(plan.wire) or not is_digest(proof['terminal_sha256'])
            or proof['source_sha256']!=source['expected_sha256'] or type(proof['source_bytes']) is not int
            or proof['source_bytes']!=source['source_bytes'] or type(proof['offset']) is not int
            or proof['offset']!=call['arguments']['offset'] or type(proof['read_bytes']) is not int
            or proof['read_bytes']!=min(call['arguments']['limit'],source['source_bytes']-proof['offset'])
            or not is_digest(proof['content_sha256'])):raise ValueError('Direct reference differs from source/range/intent.')
    base=_read_base(task,call,proof)
    if set(result)!=set(base)|{'status','reason','text','emitted_text_sha256','redacted'} or canonical({k:result[k] for k in base})!=canonical(base):
        raise ValueError('Read result identity/coverage differs.')
    if result['status']=='ok':
        if (result['reason']!='' or type(result['text']) is not str or type(result['redacted']) is not bool
                or result['emitted_text_sha256']!=_sha(result['text'].encode('utf-8'))):raise ValueError('Invalid emitted text evidence.')
        if not result['redacted'] and (len(result['text'].encode('utf-8'))!=proof['read_bytes'] or result['emitted_text_sha256']!=proof['content_sha256']):
            raise ValueError('Unredacted text differs from exact returned slice.')
        if result['redacted'] and result['emitted_text_sha256']==proof['content_sha256']:raise ValueError('Redaction flag disagrees with emitted digest.')
    elif (result['status']!='unavailable' or result['reason'] not in {'invalid_utf8','result_byte_budget_exceeded'}
            or result['text'] is not None or result['emitted_text_sha256'] is not None or result['redacted'] is not None):
        raise ValueError('Invalid unavailable result; no fabricated text.')


def apply_workspace_event(state,event,scope):
    """Closed typed reducer; validates saved bytes without disk rereads/sanitization."""
    p=event['payload'];kind=event['kind'];common={'schema','scope'}
    responses=state.setdefault('workspace_responses',{});calls=state.setdefault('workspace_calls',{});results=state.setdefault('workspace_results',{})
    if kind=='chat_workspace_response':
        if set(p)!=common|{'binding','request_id','request_sha256','content','decision','source_head'}:raise ValueError('Invalid workspace response fields.')
        task=_task(state,scope,p['binding']);selection=task['selection'];used=set();prior=[]
        life=_lifecycle_open(state,p['binding'])
        if life:
            if not life['requests'] or life['requests'][-1] not in life['submitted']:raise ValueError('Workspace response requires submission admission.')
            request=state['workspace_requests'][life['requests'][-1]]['payload']
            if (p['request_id'],p['request_sha256'])!=(request['request_id'],request['request_sha256']):
                raise ValueError('Workspace response differs from current submitted request.')
        if (type(p['request_id']) is not str or not re.fullmatch('turn-[0-9a-f]{32}',p['request_id'])
                or not is_digest(p['request_sha256']) or type(p['content']) is not str or not p['content'].strip()
                or len(p['content'].encode('utf-8'))>MAX_RESPONSE_BYTES or p['source_head']!=state['events'][-1]['event_hash']):
            raise ValueError('Invalid response origin/content/head.')
        for e in responses.values():
            ep=e['payload']
            if ep['request_id']==p['request_id']:raise ValueError('Repeated producing request ID.')
            if _key(ep['binding'])!=_key(p['binding']):continue
            prior.append(e)
            if ep['binding']!=p['binding'] or ep['decision']['kind']!='proposal':raise ValueError('Attempt owner changed or response ended.')
            for c in ep['decision']['calls']:
                used.add(c['call_id']);saved=calls.get((_key(p['binding']),c['call_id']))
                if not saved or saved['event_id'] not in results:raise ValueError('Previous proposal has outstanding calls.')
        if len(prior)>=selection['policy']['limits']['model_requests']:raise ValueError('Response budget exceeded.')
        if canonical(p['decision'])!=canonical(_decision(p['content'],selection,used)):raise ValueError('Decision differs from exact proposal.')
        responses[event['event_id']]=event;return p['request_id'],p['request_id']
    if kind=='chat_workspace_call':
        if set(p)!=common|{'response_reference','call','source_head','direct_request','intent_sha256','reserved_bytes','verification_bytes'}:
            raise ValueError('Invalid workspace call fields.')
        response=_event(state,p['response_reference'],'chat_workspace_response');rp=response['payload'];binding=rp['binding'];task=_task(state,scope,binding)
        _lifecycle_open(state,binding)
        if rp['decision']['kind']!='proposal' or not any(canonical(p['call'])==canonical(c) for c in rp['decision']['calls']):raise ValueError('Call absent from exact proposal.')
        key=(_key(binding),p['call']['call_id'])
        if key in calls or p['source_head']!=state['events'][-1]['event_hash']:raise ValueError('Repeated call or changed head.')
        remaining=_remaining(state,task,binding);plan=_plan(task,binding,response,p['call'])
        if plan is None and len(canonical(_metadata(task,p['call'])))>remaining:
            raise ValueError('Metadata cannot fit the remaining result budget.')
        source=next((s for s in task['selection']['manifest']['entries'] if s['source_id']==p['call']['arguments'].get('source_id')),None)
        if (remaining<MIN_RESULT_RESERVE or type(p['reserved_bytes']) is not int or p['reserved_bytes']!=remaining
                or p['direct_request']!=(json.loads(plan.wire)['request'] if plan else None)
                or p['intent_sha256']!=(_sha(plan.wire) if plan else None)
                or type(p['verification_bytes']) is not int or p['verification_bytes']!=(source['source_bytes'] if source else 0)):
            raise ValueError('Call reservation/intent differs.')
        calls[key]=event;return [*key[0],key[1]],rp['request_id']
    if kind=='chat_workspace_result':
        if set(p)!=common|{'call_reference','result','direct_reference'}:raise ValueError('Invalid workspace result fields.')
        call=_event(state,p['call_reference'],'chat_workspace_call');task,binding,response,_=_context(state,scope,call)
        _lifecycle_open(state,binding)
        if call['event_id'] in results or state['events'][-1]['event_id']!=call['event_id']:raise ValueError('Result repeated or history changed during I/O.')
        _check_result(task,binding,response,call['payload']['call'],p['result'],p['direct_reference'],call['payload']['reserved_bytes'])
        results[call['event_id']]=event;return call['event_id'],response['payload']['request_id']
    raise ValueError('Unknown workspace event.')


def inspect_workspace_call(history,response_reference,call_id):
    """Saved emitted result or explicit publication gap; no filesystem/dispatch."""
    with history.catalog._lock:
        state=history._load();response=_event(state,response_reference,'chat_workspace_response');rp=response['payload']
        if call_id not in [c['call_id'] for c in rp['decision'].get('calls',[])]:raise ValueError('Unknown proposed call.')
        call=state.get('workspace_calls',{}).get((_key(rp['binding']),call_id));result=state.get('workspace_results',{}).get(call['event_id']) if call else None
        return dict(status='recorded' if result else 'result_publication_gap' if call else 'not_recorded',
            call=history._receipt(call) if call else None,receipt=history._receipt(result) if result else None,
            result=deepcopy(result['payload']['result']) if result else None,
            serialized_result=canonical(result['payload']['result']).decode() if result else None,
            emitted_bytes=len(canonical(result['payload']['result'])) if result else 0,
            direct_reference=deepcopy(result['payload']['direct_reference']) if result else None,
            direct_request=deepcopy(call['payload']['direct_request']) if call else None,
            direct_execution='inspect_existing_direct_journal',replay_attempted=False,included_in_model_context=False)


class ChatWorkspaceResults:
    """One exact input-version publication session, not an execution claim.

    Runtime consumer must supply its own claim/admission. `check` is a trusted
    cancellation/association check, not a model argument. History owns all durable
    counters; this object owns one deadline/head and cannot restore an old attempt.
    """
    def __init__(self,history,entry_id,version,*,check,clock=time.monotonic,edit=False,work_token=None):
        from aurora_chat_history import ChatHistory
        from aurora_runtime_work import WorkToken
        if not isinstance(history,ChatHistory) or not callable(check):raise TypeError('Existing history and trusted check required.')
        if work_token is not None and not isinstance(work_token,WorkToken):raise TypeError('Expected the active work token.')
        self._work_token=work_token
        self.history=history;self.check=check;self.clock=clock;self.closed=False;self.failed=False;self.publishing=False
        self.entry_id=entry_id;self.version=version
        with history.catalog._lock:
            check();channel,value,_=history._capture(entry_id,version);row=channel._row(entry_id,version)
            if type(edit) is not bool or edit!=('workspace_edit_task' in value):raise ValueError('Use the explicit matching workspace publication profile.')
            if 'workspace_task' not in value or row['phase'] not in {'queued','claimed','preparing','prepared','submitted'}:
                raise ValueError('Current unfinished workspace task required.')
            self.channel=channel;self.task=canonical(value['workspace_task'])
            self.binding=canonical(workspace_attempt(history.scope,value,row,channel._recovery.epoch))
            started=getattr(history,'_workspace_publishers',set());key=_key(json.loads(self.binding))
            if key in started:raise ChatCatalogBlocked('Publication session already started; inspect saved evidence.')
            state=history._load()
            if any(_key(e['payload']['binding'])==key for e in state.get('workspace_responses',{}).values()):
                raise ChatCatalogBlocked('Recorded attempt cannot be resumed or republished.')
            history.record_input(entry_id,version);started.add(key);history._workspace_publishers=started
            self.deadline=clock()+value['workspace_task']['selection']['policy']['limits']['deadline_seconds']
            self.head=history._load()['head_hash']

    def _input_after_history(self):
        row=self.channel._row_after_history(self.history,self.entry_id,self.version)
        if row['phase'] not in {'queued','claimed','preparing','prepared','submitted'}:
            raise ChatCatalogBlocked('Workspace input is no longer active.')
        return row

    def _check_ancestor(self):
        """Cancellation, current permissions and deadline during metadata walks."""
        if (self.closed or self.failed or self.history.closed or self.history.faulted
                or self.channel.closed or self.channel.faulted):
            raise ChatCatalogBlocked('Publisher closed/failed; inspect saved evidence.')
        self.check()
        self._check_limit()

    def _check_limit(self):
        """Sample cancellation and time without rerunning an operator callback."""
        if self.closed or self.failed:raise ChatCatalogBlocked('Publisher closed/failed; inspect saved evidence.')
        if self._work_token is not None:self._work_token.check()
        if self.clock()>=self.deadline:raise WorkspaceDeadlineExpired('Workspace publication deadline expired.')

    def _ready(self, *, check_only=False, absent_event_id=None):
        if self.closed or self.failed:raise ChatCatalogBlocked('Publisher closed/failed; inspect saved evidence.')
        self.check()
        self._check_limit()
        with self.history.catalog._lock:
            # Both reads fully refresh the catalog. Check the input lease, version
            # and claim in the same critical section, with no intervening callback.
            state=None
            if check_only:
                matches=self.history._matches_head(self.head, absent_event_id=absent_event_id)
            else:
                state=self.history._load()
                matches=state['head_hash']==self.head
            if not matches:raise ChatCatalogBlocked('History changed outside this publisher.')
            row=self._input_after_history();value=json.loads(row['text'])
            if canonical(workspace_attempt(self.history.scope,value,row,self.channel._recovery.epoch))!=self.binding:
                raise ChatCatalogBlocked('Workspace association changed.')
            self._check_limit()
            return state

    def check_current(self):
        with self.history.catalog._lock:self._ready(check_only=True)

    def _publish(self,kind,fields,key,operation):
        from aurora_chat_history import SCHEMA
        state=self._ready()
        try:
            receipt=self.history._publish_event(state,kind,dict(schema=SCHEMA,scope=self.history.scope,**fields),key,operation)
            # A fresh receipt is the verified tail from _publish_event's full
            # readback. Never adopt an unrelated later append as our own head.
            if not receipt['duplicate']:self.head=receipt['event_hash']
            return receipt
        except BaseException:self.failed=True;raise

    def record_response(self,request_id,request_sha256,content):
        """Trusted supplied origin/text; not evidence of model request admission."""
        from aurora_chat_history import event_identity,MAX_EVENTS,MAX_BYTES
        with self.history.catalog._lock:
            state=self._ready();binding=json.loads(self.binding);task=json.loads(self.task)
            prior=state.get('workspace_responses',{}).get(event_identity(self.history.scope,'workspace_response',request_id))
            if prior:
                p=prior['payload']
                if (p['binding'],p['request_sha256'],p['content'])!=(binding,request_sha256,content):raise ValueError('Producing ID content conflict.')
                return dict(receipt=self.history._receipt(prior,duplicate=True),decision=deepcopy(p['decision']))
            used={c['call_id'] for e in state.get('workspace_responses',{}).values() if _key(e['payload']['binding'])==_key(binding)
                  for c in e['payload']['decision'].get('calls',[])}
            decision=_decision(content,task['selection'],used);count=len(decision.get('calls',[]))
            reserve=len(canonical(content))+len(canonical(binding))+4096+task['selection']['policy']['limits']['result_bytes']+8192*count
            if len(state['events'])+1+2*count>MAX_EVENTS or state['bytes']+reserve>MAX_BYTES:
                raise ValueError('Reserve history capacity before recording proposals.')
            receipt=self._publish('chat_workspace_response',dict(binding=binding,request_id=request_id,request_sha256=request_sha256,
                content=content,decision=decision,source_head=self.head),request_id,request_id)
            return dict(receipt=receipt,decision=deepcopy(decision))

    def reserve_call(self,response_reference,call_id):
        """Reserve publication identity/capacity only; no dispatch or execution grant."""
        from aurora_chat_history import MAX_EVENTS,MAX_BYTES
        with self.history.catalog._lock:
            state=self._ready();response=_event(state,response_reference,'chat_workspace_response');rp=response['payload']
            if canonical(rp['binding'])!=self.binding:raise ValueError('Foreign attempt.')
            prior=inspect_workspace_call(self.history,response_reference,call_id)
            if prior['status']!='not_recorded':raise ChatCatalogBlocked('Call already reserved; inspect without replay.')
            call=next(c for c in rp['decision']['calls'] if c['call_id']==call_id);task=json.loads(self.task);binding=json.loads(self.binding)
            remaining=_remaining(state,task,binding);plan=_plan(task,binding,response,call)
            if len(state['events'])+2>MAX_EVENTS or state['bytes']+remaining+8192>MAX_BYTES:raise ValueError('Reserve result capacity before I/O.')
            source=next((s for s in task['selection']['manifest']['entries'] if s['source_id']==call['arguments'].get('source_id')),None)
            receipt=self._publish('chat_workspace_call',dict(response_reference=deepcopy(response_reference),call=deepcopy(call),source_head=self.head,
                direct_request=json.loads(plan.wire)['request'] if plan else None,intent_sha256=_sha(plan.wire) if plan else None,
                reserved_bytes=remaining,verification_bytes=source['source_bytes'] if source else 0),[*_key(binding),call_id],rp['request_id'])
            return dict(receipt=receipt,direct_request=json.loads(plan.wire)['request'] if plan else None,execution_authorized=False)

    def publish_result(self,call_reference,*,delivery=None,direct_service=None,sanitize=None):
        """Validate outside the catalog lock, then save exact emitted bytes once.

        Sanitization is trusted mandatory for disk text and is never rerun on saved
        results. Missing/uncertain/historical direct output cannot fill a gap.
        """
        with self.history.catalog._lock:
            if self.publishing:raise ChatCatalogBlocked('Result publication already active.')
            self.publishing=True
        try:
            with ExitStack() as leases:
                return self._publish_result(call_reference,delivery=delivery,direct_service=direct_service,sanitize=sanitize,leases=leases)
        finally:
            with self.history.catalog._lock:self.publishing=False

    def _publish_result(self,call_reference,*,delivery,direct_service,sanitize,leases):
        with self.history.catalog._lock:
            state=self._ready();call=_event(state,call_reference,'chat_workspace_call');task,binding,response,plan=_context(state,self.history.scope,call)
            if canonical(binding)!=self.binding:raise ValueError('Foreign attempt result.')
            cp=deepcopy(call['payload']);prior=state.get('workspace_results',{}).get(call['event_id'])
            expected_head=state['head_hash']
        proof=None
        if plan is None:
            if delivery is not None or direct_service is not None or sanitize is not None:raise ValueError('Metadata has no direct output.')
            result=_metadata(task,cp['call'])
        else:
            from aurora_direct_runtime import RuntimeDirectTools
            selection=task['selection']
            if not isinstance(direct_service,RuntimeDirectTools) or not callable(sanitize):raise TypeError('Selected service and trusted sanitizer required.')
            def current_service(probe=self.check_current):
                probe();status=direct_service.status()
                if (direct_service.closed or status['service_id']!=selection['direct_service_id']
                        or _sha(canonical(status['binding']))!=selection['direct_binding_sha256']
                        or str(direct_service.directory)!=selection['receipt_root'] or direct_service.commands is None
                        or not direct_service.owner.summary()['accepting']
                        or direct_service.commands.routes.binding(status['binding']['agent_id'])!=selection['direct_binding']):
                    raise ValueError('Selected direct service changed.')
            from aurora_direct_files import retain_direct_directory,ScopedChecks
            probes=ScopedChecks(current_service,lambda:current_service(self._check_ancestor))
            current_service()
            leases.enter_context(retain_direct_directory(selection['receipt_root'],expected_identity=selection['receipt_identity'],check=probes))
            leases.enter_context(retain_direct_directory(selection['direct_binding']['workspace_root'],expected_identity=selection['workspace_identity'],check=probes))
            if (type(delivery) is not dict or set(delivery)!={'receipt','output','output_destination','durable_chat_publication'}
                    or delivery['output_destination']!='scoped_caller_only' or delivery['durable_chat_publication'] is not False
                    or type(delivery['output']) is not bytes):raise ValueError('Exact scoped output unavailable; preserve gap.')
            request=json.loads(plan.wire)['request'];stored=direct_service.commands.inspect(request['request_id'])['record']
            terminal=stored.get('terminal_receipt') if stored else None;proof=_proof(plan,terminal)
            source=next(s for s in selection['manifest']['entries'] if s['source_id']==cp['call']['arguments']['source_id'])
            if proof['source_bytes']!=source['source_bytes']:raise ValueError('Selected source byte count changed.')
            returned=deepcopy(delivery['receipt'])
            if returned.get('output_deliverable') is not True:raise ValueError('Output is not deliverable.')
            returned['output_deliverable']=False
            if returned!=terminal:raise ValueError('Delivery differs from stored terminal.')
            raw=delivery['output']
            if len(raw)!=proof['read_bytes'] or _sha(raw)!=proof['content_sha256']:raise ValueError('Output bytes differ from direct terminal.')
            if prior:
                if prior['payload']['direct_reference']!=proof:raise ValueError('Repeated result evidence conflict.')
                result=deepcopy(prior['payload']['result'])
            else:
                base=_read_base(task,cp['call'],proof)
                unavailable=lambda reason:dict(base,status='unavailable',reason=reason,text=None,emitted_text_sha256=None,redacted=None)
                try:text=raw.decode('utf-8')
                except UnicodeDecodeError:result=unavailable('invalid_utf8')
                else:
                    clean=sanitize(text)
                    if type(clean) is not str:raise ValueError('Sanitizer must return text; preserve gap.')
                    result=dict(base,status='ok',reason='',text=clean,emitted_text_sha256=_sha(clean.encode('utf-8')),redacted=clean!=text)
                    if len(canonical(result))>cp['reserved_bytes']:result=unavailable('result_byte_budget_exceeded')
        _check_result(task,binding,response,cp['call'],result,proof,cp['reserved_bytes'])
        if plan is not None:current_service()
        with self.history.catalog._lock:
            if self._ready()['head_hash']!=expected_head:raise ChatCatalogBlocked('History changed during result preparation.')
            if not prior:self._publish('chat_workspace_result',dict(call_reference=deepcopy(call_reference),result=result,direct_reference=proof),call['event_id'],response['payload']['request_id'])
            return dict(inspect_workspace_call(self.history,cp['response_reference'],cp['call']['call_id']),duplicate=prior is not None)

    def close(self):self.closed=True
