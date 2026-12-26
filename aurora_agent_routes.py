"""Optional per-agent routes and explicit subscription-registration bindings.

Callers inject the shared admission journal and a cooperative transport adapter.
The built-in text subscription path is qualified with synthetic transports only.
Binding borrows the existing auth authority;
no bearer/refresh token is copied into route metadata or admission evidence.
"""
from copy import deepcopy
from contextlib import contextmanager, nullcontext
import hashlib
import math
import threading
import time
import uuid

from aurora_agent_manifest import ALIAS, parse_agent_manifest
from aurora_control_plane import MutationAdmissionJournal, build_mutation_decision_receipt
from aurora_environment_lab import utc_now
from aurora_execution_history import canonical
from aurora_worker_admission import identifier

CLIENT_ID = 'aurora-agent-provider-v1'
MAX_INPUT_BYTES = 65536
MAX_OUTPUT_BYTES = 131072


class RouteRejected(ValueError):
    """This call did not enter the adapter; earlier remote outcomes are unknown."""


def _alias(value, field):
    if not isinstance(value,str) or not ALIAS.fullmatch(value) or value.startswith(('sk-','eyj','bearer')):
        raise ValueError(field+' requires an opaque local alias, never a credential.')
    return value


def _text(value, limit, field):
    if not isinstance(value,str):raise ValueError(field+' must be text.')
    try:wire=value.encode('utf-8')
    except UnicodeError:raise ValueError(field+' requires valid Unicode.') from None
    if len(wire)>limit:raise ValueError(field+' exceeds the byte bound.')
    return wire


def provider_route_plan(raw_manifest, *, model, registration_alias, session_alias=None):
    """Freeze declared routing only; no paths/credentials/model access are read."""
    manifest=parse_agent_manifest(raw_manifest);billing=manifest['billing']
    if billing['provider']!='openai':raise RouteRejected('Select an explicit provider route; offline workers remain separate.')
    identifier(model,'model');_alias(registration_alias,'registration_alias')
    if billing['route']=='chatgpt_subscription':_alias(session_alias,'session_alias')
    elif session_alias is not None:raise ValueError('API-key routes do not declare a renewable session.')
    return dict(schema='aurora.agent-provider-route.v1',agent_id=manifest['agent_id'],project_id=manifest['project_id'],
                manifest_sha256=hashlib.sha256(raw_manifest).hexdigest(),**billing,model=model,
                registration_alias=registration_alias,session_alias=session_alias,
                provider_access='not_checked',credential_resolution='not_performed')


class _CallSignal:
    """Cooperative cancellation/deadline; cannot forcibly stop an adapter call."""
    def __init__(self, external, timeout):
        self.local=threading.Event();self.external=external;self.deadline=time.monotonic()+timeout

    def set(self):self.local.set()

    def check(self):
        from aurora_runtime_work import WorkCancelled
        if self.is_set():raise WorkCancelled('Agent request cancelled or expired.')

    def is_set(self):
        return self.local.is_set() or (self.external is not None and self.external.is_set()) or time.monotonic()>=self.deadline

    def wait(self, timeout=None):
        end=self.deadline if timeout is None else min(self.deadline,time.monotonic()+max(0,timeout))
        while not self.is_set() and time.monotonic()<end:self.local.wait(min(.02,max(0,end-time.monotonic())))
        return self.is_set()

    @contextmanager
    def guard(self, lock):
        """Do not pin a prepared source while waiting uninterruptibly for admission."""
        while not lock.acquire(timeout=.02):self.check()
        try:
            self.check()
            yield
        finally:
            lock.release()


def _response(value, correlation):
    """Validate the adapter boundary before admitting any text or usage."""
    if type(value) is not dict or value.keys()!={'correlation','output_text','usage','reported_model'}:
        raise ValueError('invalid_response')
    if type(value['correlation']) is not dict or canonical(value['correlation'])!=canonical(correlation):
        raise ValueError('uncorrelated_response')
    wire=_text(value['output_text'],MAX_OUTPUT_BYTES,'output_text')
    model=value['reported_model']
    if model is not None:identifier(model,'reported_model')
    usage=value['usage']
    if usage is not None:
        if type(usage) is not dict or usage.keys()!={'input_tokens','output_tokens'}:
            raise ValueError('invalid_usage')
        if any(type(x) is not int or not 0<=x<=10**12 for x in usage.values()):raise ValueError('invalid_usage')
    return dict(output_sha256=hashlib.sha256(wire).hexdigest(),output_bytes=len(wire),
                usage=deepcopy(usage),usage_status='reported' if usage is not None else 'unknown',
                adapter_reported_model=model)


def _subscription_adapter(request, signal, auth):
    """Exact local binding through Aurora's existing budgeted subscription route."""
    from aurora_chatgpt_transport import perform_subscription_request
    route=request['route'];binding=route['registration_binding']
    catalogue_policy=request.get('catalogue_policy','legacy')
    catalogue_options={} if catalogue_policy=='legacy' else dict(catalogue_policy=catalogue_policy)
    signal.check()
    response=perform_subscription_request(
        dict(model=route['model'],messages=[dict(role='user',content=request['input_text'])]),
        signal,auth,policy='bounded',account_id=binding['account_id'],
        expected_session=binding['session_generation'],deadline=signal.deadline,**catalogue_options).json()
    metadata=response['aurora_subscription']
    if (metadata.get('account')!=binding['account_id']
            or metadata.get('session_generation')!=binding['session_generation']
            or metadata.get('request_policy')!='bounded'
            or metadata.get('request_budget')!={'policy':'cooperative_absolute','hard_termination':False}):
        raise ValueError('Subscription transport did not confirm the selected local route.')
    if metadata.get('catalogue_policy','legacy')!=catalogue_policy:
        raise ValueError('Subscription transport did not confirm the selected catalogue policy.')
    if catalogue_policy=='bounded':
        diagnostic=metadata.get('catalogue_diagnostics')
        if (not isinstance(diagnostic,dict) or diagnostic.get('scope')!='catalogue_http_only'
                or diagnostic.get('status')!='completed' or diagnostic.get('active') is not False
                or diagnostic.get('pipe_threads_closed') is not True
                or type(diagnostic.get('worker_exit')) is not int or diagnostic['worker_exit']!=0):
            raise ValueError('Subscription catalogue did not confirm completion and owned cleanup.')
    usage=response.get('usage')
    if not isinstance(usage,dict):raise ValueError('Invalid subscription usage metadata.')
    counts=[usage.get('prompt_tokens'),usage.get('completion_tokens')]
    if any(value is not None and (type(value) is not int or not 0<=value<=10**12) for value in counts):
        raise ValueError('Invalid subscription usage values.')
    usage=None if any(value is None for value in counts) else dict(input_tokens=counts[0],output_tokens=counts[1])
    choices=response['choices']
    if not isinstance(choices,list) or len(choices)!=1 or choices[0]['message'].get('role')!='assistant':
        raise ValueError('Invalid subscription completion shape.')
    return dict(correlation=deepcopy(request['correlation']),output_text=choices[0]['message']['content'],
                usage=usage,reported_model=response.get('model'))


class AgentProviderRoutes:
    """One route owner over injected shared admission; no second journal or retry.

    submit runs on the caller's thread. One draining call per agent; different
    agents may call concurrently. Built-in subscription calls borrow bound auth.
    """
    def __init__(self, journal, *, max_agents=32):
        if not isinstance(journal,MutationAdmissionJournal):raise TypeError('Inject the existing shared admission journal.')
        if type(max_agents) is not int or not 1<=max_agents<=64:raise ValueError('max_agents must be 1..64.')
        self.journal=journal;self.max_agents=max_agents;self.epoch=uuid.uuid4().hex
        self._guard=threading.RLock();self._routes={};self._pending={};self._closed=False;self.faulted=False
        self._binding_auth={}

    def configure(self, raw_manifest, *, model, registration_alias, session_alias=None, expected_revision):
        plan=provider_route_plan(raw_manifest,model=model,registration_alias=registration_alias,session_alias=session_alias)
        if type(expected_revision) is not int or expected_revision<0:raise ValueError('Use an exact nonnegative route revision.')
        with self._guard:
            if self._closed:raise RouteRejected('Route owner is closed.')
            old=self._routes.get(plan['agent_id']);revision=old['revision'] if old else 0
            if revision!=expected_revision:raise RouteRejected('Route changed; inspect and select again.')
            if not old and len(self._routes)>=self.max_agents:raise RouteRejected('Route capacity reached; no existing route was evicted.')
            pending=self._pending.get(plan['agent_id'])
            if pending:pending.set()
            route=dict(plan,revision=revision+1,owner_epoch=self.epoch,enabled=True)
            route['route_sha256']=hashlib.sha256(canonical(route)).hexdigest()
            self._binding_auth.pop(plan['agent_id'],None)
            self._routes[plan['agent_id']]=route
            return deepcopy(route)

    def bind_chatgpt(self, agent_id, *, account_id, auth, expected_revision):
        """Explicitly resolve this route's aliases, reusing its revision authority.

        Local credential migration/checking runs outside the route lock. A stale
        route cannot publish the candidate; no login, refresh or provider call.
        """
        from aurora_chatgpt_auth import ChatGPTAuth, ChatGPTAuthError, validate_registration_id
        identifier(agent_id,'agent_id')
        try:validate_registration_id(account_id)
        except ChatGPTAuthError:raise RouteRejected('Select a valid explicit ChatGPT registration ID.') from None
        if not isinstance(auth,ChatGPTAuth):raise TypeError('Inject Aurora ChatGPTAuth; no implicit credential lookup.')
        if type(expected_revision) is not int or expected_revision<1:raise ValueError('Exact selected route revision required.')
        with self._guard:
            route=self._routes.get(agent_id)
            if self._closed or self.faulted or not route or not route['enabled'] or route['revision']!=expected_revision:
                raise RouteRejected('Selected route is missing, disabled or stale.')
            if route['route']!='chatgpt_subscription':raise RouteRejected('API-key routes cannot bind a subscription registration.')
            frozen=deepcopy(route)
        try:
            generation=auth.registration_session(account_id)
            auth.check_registration(account_id,expected_session=generation)
        except Exception:
            raise RouteRejected('Registration binding unavailable; inspect sign-in and bind explicitly. No fallback.') from None
        with self._guard:
            current=self._routes.get(agent_id)
            if self._closed or self.faulted or not current or current['route_sha256']!=frozen['route_sha256']:
                raise RouteRejected('Route changed during registration inspection; candidate not applied.')
            route={k:deepcopy(v) for k,v in current.items() if k!='route_sha256'}
            route.update(revision=current['revision']+1,credential_resolution='bound_local_session',
                registration_binding=dict(schema='aurora.chatgpt-binding.v1',account_id=account_id,session_generation=generation))
            route['route_sha256']=hashlib.sha256(canonical(route)).hexdigest()
            if agent_id in self._pending:self._pending[agent_id].set()
            self._binding_auth[agent_id]=auth
            self._routes[agent_id]=route
            return deepcopy(route)

    def _check_bound_session(self, route, *, cancellation_token=None, deadline=None):
        """Validate an exact frozen selection without holding the route lock over IO."""
        binding=route.get('registration_binding')
        if binding is None:return
        with self._guard:
            current=self._routes.get(route['agent_id']);auth=self._binding_auth.get(route['agent_id'])
            if (self._closed or self.faulted or not current or not current['enabled'] or auth is None
                    or current['route_sha256']!=route['route_sha256']):
                raise RouteRejected('Registration binding is stale or unavailable.')
        try:
            from aurora_chatgpt_auth import _wait_options
            auth.check_registration(binding['account_id'],expected_session=binding['session_generation'],
                                    **_wait_options(cancellation_token,deadline))
        except Exception:
            raise RouteRejected('Bound registration session is unavailable; rebind explicitly. No fallback.') from None

    def check_chatgpt_binding(self, agent_id, *, expected_revision):
        """Inspect exact aliases and current local binding; never return credentials."""
        identifier(agent_id,'agent_id')
        if type(expected_revision) is not int or expected_revision<1:raise ValueError('Exact selected route revision required.')
        view=self.inspect(agent_id);route=view['route']
        if route['revision']!=expected_revision or 'registration_binding' not in route:
            raise RouteRejected('Select an exact bound subscription route.')
        self._check_bound_session(route)
        with self._guard:
            if self._closed or self.faulted or self._routes[agent_id]['route_sha256']!=route['route_sha256']:
                raise RouteRejected('Route changed during registration inspection.')
            return deepcopy(route)

    def inspect(self, agent_id):
        with self._guard:
            if agent_id not in self._routes:raise RouteRejected('Unknown agent route.')
            return dict(route=deepcopy(self._routes[agent_id]),draining=agent_id in self._pending,
                        owner_closed=self._closed,owner_faulted=self.faulted)

    def revoke_registration(self, route, registration_alias):
        """Local invalidation only, not provider logout; shared aliases revoke together."""
        if route not in ('api_key','chatgpt_subscription'):raise ValueError('Explicit route required.')
        _alias(registration_alias,'registration_alias');revoked=[]
        with self._guard:
            for agent,current in self._routes.items():
                if current['route']==route and current['registration_alias']==registration_alias:
                    if current['enabled']:
                        current.update(enabled=False,revision=current['revision']+1)
                        current['route_sha256']=hashlib.sha256(canonical({k:v for k,v in current.items() if k!='route_sha256'})).hexdigest()
                    if agent in self._pending:self._pending[agent].set()
                    self._binding_auth.pop(agent,None)
                    revoked.append(agent)
        return revoked

    def cancel(self, agent_id):
        with self._guard:
            signal=self._pending.get(agent_id)
            if signal is not None:signal.set()
            return signal is not None

    def close(self):
        with self._guard:
            self._closed=True
            self._binding_auth.clear()
            for signal in self._pending.values():signal.set()
            return dict(closed=True,draining_agents=sorted(self._pending))

    def submit_prepared_chatgpt(self, agent_id, *, expected_revision, task_id, request_id, context_store,
                                prepared_context, cancel=None, timeout=30, catalogue_policy='legacy', model_job=None):
        """Explicit selected-source call; source lease ends at shared admission."""
        from aurora_agent_context import PreparedAgentContext
        if type(prepared_context) is not PreparedAgentContext:
            raise TypeError('Select an explicit PreparedAgentContext.')
        frozen = PreparedAgentContext(prepared_context._encoded)
        return self.submit_chatgpt(agent_id, expected_revision=expected_revision, task_id=task_id,
            request_id=request_id, input_text=frozen.input_text, cancel=cancel, timeout=timeout,
            catalogue_policy=catalogue_policy, prepared_context=frozen, context_store=context_store,
            **({} if model_job is None else dict(model_job=model_job)))

    def submit_chatgpt(self, agent_id, *, expected_revision, task_id, request_id, input_text, cancel=None, timeout=30,
                       catalogue_policy='legacy', prepared_context=None, context_store=None, model_job=None):
        """Opt-in text call using an exact existing binding; no implicit sign-in."""
        identifier(agent_id,'agent_id')
        if catalogue_policy not in ('legacy','bounded'):raise ValueError('Unknown catalogue policy.')
        if type(expected_revision) is not int or expected_revision<1:raise ValueError('Exact selected route revision required.')
        with self._guard:
            route=self._routes.get(agent_id);auth=self._binding_auth.get(agent_id)
            if (self._closed or self.faulted or not route or not route['enabled']
                    or route['revision']!=expected_revision or route['route']!='chatgpt_subscription'
                    or 'registration_binding' not in route or auth is None):
                raise RouteRejected('Select and explicitly bind a current subscription route first.')
            digest=route['route_sha256']
        def adapter(request, signal):
            if request['route']['route_sha256']!=digest:raise RouteRejected('Bound route changed before adapter entry.')
            return _subscription_adapter(request,signal,auth)
        return self.submit(agent_id,expected_revision=expected_revision,task_id=task_id,request_id=request_id,
            input_text=input_text,adapter=adapter,cancel=cancel,timeout=timeout,credential_wait_policy='cooperative',
            **({} if catalogue_policy=='legacy' else dict(catalogue_policy=catalogue_policy)),
            **({} if prepared_context is None and context_store is None else
               dict(prepared_context=prepared_context,context_store=context_store)),
            **({} if model_job is None else dict(model_job=model_job)))

    def submit(self, agent_id, *, expected_revision, task_id, request_id, input_text, adapter, cancel=None, timeout=30,
               credential_wait_policy='legacy', catalogue_policy='legacy', prepared_context=None, context_store=None,
               model_job=None):
        """Reserve once, invoke injected adapter once, verify identity; never fallback.

        A result is deliverable only after current-route validation AND terminal
        publication. Late/malformed/error output leaves admission uncertain.
        """
        identifier(agent_id,'agent_id');identifier(task_id,'task_id');identifier(request_id,'request_id')
        if type(expected_revision) is not int or expected_revision<1:raise ValueError('Exact selected route revision required.')
        wire=_text(input_text,MAX_INPUT_BYTES,'input_text')
        if not callable(adapter):raise TypeError('An explicit transport adapter is required.')
        if credential_wait_policy not in ('legacy','cooperative'):raise ValueError('Unknown credential wait policy.')
        if catalogue_policy not in ('legacy','bounded'):raise ValueError('Unknown catalogue policy.')
        if cancel is not None and not isinstance(cancel,threading.Event):raise TypeError('cancel must be an Event.')
        if type(timeout) not in (int,float) or not math.isfinite(timeout) or not .05<=timeout<=120:
            raise ValueError('timeout must be 0.05..120 seconds.')
        signal=_CallSignal(cancel,timeout)
        waits={} if credential_wait_policy=='legacy' else dict(cancellation_token=signal,deadline=signal.deadline)
        context_guard=nullcontext(None)
        if prepared_context is not None or context_store is not None:
            from aurora_agent_context import PreparedAgentContext, prepared_context_lease
            if type(prepared_context) is not PreparedAgentContext or context_store is None:
                raise TypeError('Prepared context and its explicit workspace must be supplied together.')
            frozen=PreparedAgentContext(prepared_context._encoded)
            context_guard=prepared_context_lease(context_store,frozen,check=signal.check)
        job_evidence=None
        if model_job is not None:
            if prepared_context is None:raise ValueError('Model jobs require explicit prepared context.')
            from aurora_model_job import model_job_evidence
            job_evidence=model_job_evidence(model_job,agent_id=agent_id,task_id=task_id,request_id=request_id,
                expected_revision=expected_revision,prepared_sha256=frozen.sha256,timeout=timeout,
                catalogue_policy=catalogue_policy)
        reserved_here=False
        try:
            with context_guard as context_evidence:
                with (self._guard if context_evidence is None else signal.guard(self._guard)):
                    route=deepcopy(self._routes.get(agent_id))
                    if self._closed or self.faulted:raise RouteRejected('Route owner is closed/faulted; no new dispatch.')
                    if not route or not route['enabled'] or route['revision']!=expected_revision:
                        raise RouteRejected('Selected route is missing, disabled or stale.')
                    if catalogue_policy!='legacy' and route['route']!='chatgpt_subscription':
                        raise RouteRejected('Catalogue policy requires a subscription route.')
                    if context_evidence is not None:
                        if (route['route']!='chatgpt_subscription' or 'registration_binding' not in route
                                or agent_id not in self._binding_auth):
                            raise RouteRejected('Prepared context requires an explicitly bound subscription route.')
                        if context_evidence['model']!=route['model']:
                            raise RouteRejected('Prepared model does not match the selected route.')
                        if context_evidence['input_sha256']!=hashlib.sha256(wire).hexdigest():
                            raise ValueError('Input text does not match the verified preparation.')
                    if agent_id in self._pending:raise RouteRejected('This agent has a call draining; do not start another.')
                    if signal.is_set():raise RouteRejected('Cancelled before reservation; this call did not dispatch.')
                    correlation=dict(agent_id=agent_id,project_id=route['project_id'],task_id=task_id,request_id=request_id,
                                     owner_epoch=self.epoch,route_revision=route['revision'],route_sha256=route['route_sha256'])
                    intent=dict(schema='aurora.agent-provider-request.v1',correlation=correlation,route=route,
                                input_sha256=hashlib.sha256(wire).hexdigest(),input_bytes=len(wire))
                    if waits:intent['credential_wait_policy']=credential_wait_policy
                    if catalogue_policy!='legacy':intent['catalogue_policy']=catalogue_policy
                    if context_evidence is not None:intent['prepared_context']=deepcopy(context_evidence)
                    if job_evidence is not None:intent['model_job']=deepcopy(job_evidence)
                    command=canonical(intent).decode('utf-8')
                    try:
                        decision=self.journal.reserve(command,client_id=CLIENT_ID,request_id=request_id,message_id=task_id,
                                                      command_name='AGENT_PROVIDER_CALL',reason='explicit_agent_route')
                    except Exception:
                        self.faulted=True;raise RouteRejected('Admission publication failed; inspect shared evidence before new work.') from None
                    if decision['decision']!='admitted':
                        receipt=build_mutation_decision_receipt(decision,command='AGENT_PROVIDER_CALL',source='agent_provider_routes',message_id=task_id)
                        receipt.update(correlation=correlation,current_dispatch=False,observation_is_historical=True)
                        if decision['decision']=='duplicate_terminal':receipt['prior_provider_evidence']=deepcopy(decision['terminal_receipt'].get('provider_evidence',{}))
                        return dict(receipt=receipt,output_text=None)
                    reserved_here=True
                    self._pending[agent_id]=signal
        except BaseException:
            if reserved_here:
                # A lease-release failure after reservation cannot leave a false free owner
                # or permit a new attempt. The existing journal reservation remains uncertain.
                with self._guard:
                    self.faulted=True
                    if self._pending.get(agent_id) is signal:del self._pending[agent_id]
            raise
        receipt=dict(receipt_schema_version='aurora_agent_provider_receipt_v1',receipt_id='provider-receipt-'+decision['admission_id'],
                     request_id=request_id,client_id=CLIENT_ID,message_id=task_id,source='agent_provider_routes',
                     mutation_admission_id=decision['admission_id'],command_digest=decision['command_digest'],correlation=correlation,
                     recorded_at=utc_now(),duplicate_suppressed=False,replay_attempted=False,replayed=False,terminal=False,
                     current_dispatch=False,status='uncertain',delivery_status='uncertain',
                     provider_evidence=dict(route=route,dispatch='unknown',usage=None,usage_status='unknown',output_deliverable=False))
        if waits:receipt['provider_evidence']['credential_wait_policy']=credential_wait_policy
        if catalogue_policy!='legacy':receipt['provider_evidence']['catalogue_policy']=catalogue_policy
        if context_evidence is not None:receipt['provider_evidence']['prepared_context']=deepcopy(context_evidence)
        if job_evidence is not None:receipt['provider_evidence']['model_job']=deepcopy(job_evidence)
        output=None
        try:
            binding_invalid=False
            try:self._check_bound_session(route,**waits)
            except RouteRejected:binding_invalid=True
            with self._guard:
                current=self._routes[agent_id]
                if binding_invalid or signal.is_set() or self._closed or self.faulted or current['route_sha256']!=route['route_sha256']:
                    receipt.update(status='not_dispatched',delivery_status='not_dispatched',terminal=True)
                    receipt['provider_evidence'].update(dispatch='not_sent',reason='registration_unavailable_before_adapter' if binding_invalid and not signal.is_set() else 'cancelled_or_route_changed_before_adapter')
                else:
                    # Entered boundary: cancellation from here is conservative.
                    receipt['current_dispatch']=True;receipt['provider_evidence']['dispatch']='adapter_entered'
            if receipt['current_dispatch']:
                try:
                    request=dict(correlation=deepcopy(correlation),route=deepcopy(route),input_text=input_text)
                    if catalogue_policy!='legacy':request['catalogue_policy']=catalogue_policy
                    if context_evidence is not None:request['prepared_context']=deepcopy(context_evidence)
                    if job_evidence is not None:request['model_job']=deepcopy(job_evidence)
                    response=deepcopy(adapter(request,signal))
                    evidence=_response(response,correlation)
                except Exception:
                    receipt['provider_evidence']['reason']='adapter_failed_or_invalid_response'
                    return dict(receipt=deepcopy(receipt),output_text=None)
                receipt['provider_evidence'].update(evidence)
                try:self._check_bound_session(route,**waits)
                except RouteRejected:
                    receipt['provider_evidence']['reason']='late_result_cancelled_or_route_changed' if signal.is_set() else 'registration_unavailable_after_adapter'
                    return dict(receipt=deepcopy(receipt),output_text=None)
                with self._guard:
                    if signal.is_set() or self._closed or self._routes[agent_id]['route_sha256']!=route['route_sha256']:
                        receipt['provider_evidence']['reason']='late_result_cancelled_or_route_changed'
                        return dict(receipt=deepcopy(receipt),output_text=None)
                    receipt.update(status='completed',delivery_status='completed',terminal=True)
                    receipt['provider_evidence'].update(dispatch='adapter_acknowledged')
                    output=response['output_text']
                    result=self._publish(receipt,output,signal)
                return self._gate_bound_delivery(route,result,signal,**waits)
            with self._guard:return self._publish(receipt,output,signal)
        finally:
            with self._guard:
                if self._pending.get(agent_id) is signal:del self._pending[agent_id]

    def _gate_bound_delivery(self, route, result, signal, **waits):
        """Recheck binding after terminal IO; historical acknowledgement is retained."""
        if 'registration_binding' not in route or result['output_text'] is None:return result
        invalid=False
        try:self._check_bound_session(route,**waits)
        except RouteRejected:invalid=True
        with self._guard:
            if (invalid or signal.is_set() or self._closed or self.faulted
                    or self._routes[route['agent_id']]['route_sha256']!=route['route_sha256']):
                result['output_text']=None
                result['receipt']['delivery_status']='suppressed_after_recording'
                result['receipt']['provider_evidence'].update(output_deliverable=False,reason='binding_or_owner_changed_during_publication')
        return result

    def _publish(self, receipt, output, signal):
        """Publish acknowledged evidence; never claim downstream text consumption.

        Owner changes hold the guard; external cancellation/deadlines are checked
        again after I/O. Journal evidence always leaves delivery unestablished.
        """
        try:
            if self.faulted or not self.journal.record_terminal(deepcopy(receipt)):raise RuntimeError()
        except Exception:
            self.faulted=True;receipt.update(status='uncertain',terminal=False,delivery_status='recording_uncertain')
            receipt['provider_evidence']['output_deliverable']=False
            receipt['provider_evidence']['reason']='terminal_publication_not_confirmed';output=None
        else:
            if output is not None and signal.is_set():
                receipt['delivery_status']='suppressed_after_recording'
                receipt['provider_evidence']['reason']='cancelled_or_expired_during_publication';output=None
            receipt['provider_evidence']['output_deliverable']=output is not None
        return dict(receipt=deepcopy(receipt),output_text=output)
