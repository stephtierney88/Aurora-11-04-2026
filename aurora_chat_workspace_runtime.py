"""WB2b sequential selected-file reader; existing claim/model/direct owners only."""
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import time
import uuid

from aurora_chat_catalog import ChatCatalog,ChatCatalogBlocked
from aurora_chat_workspace_policy import workspace_selection,checked_workspace_selection
from aurora_chat_workspace_lifecycle import ChatWorkspaceTurn,final_answer,MAX_REQUEST_BYTES
from aurora_chat_workspace_results import WorkspaceDeadlineExpired
from aurora_direct_files import retain_direct_directory, ScopedChecks
from aurora_direct_runtime import RuntimeDirectTools
from aurora_execution_history import canonical
from aurora_message_routes import message_route_intent
from aurora_runtime_work import WorkCancelled
from aurora_settings_registry import build_setting_readback,resolve_setting_definition


def _ref(value):return {key:value[key] for key in ('event_id','event_hash')}


def _selected_service(runtime):
    service=getattr(runtime,'DIRECT_TOOLS',None)
    if not isinstance(service,RuntimeDirectTools):raise ChatCatalogBlocked('Select the existing direct file-read service first.')
    return service


def _disjoint_catalog(catalog,service):
    for path in (Path(service.binding['workspace_root']),service.directory):
        if path==catalog.root or path in catalog.root.parents or catalog.root in path.parents:
            raise ChatCatalogBlocked('Chat storage must be separate from workspace and direct receipts.')


def check_workspace_association(runtime,catalog,service,selection):
    """Metadata/owner check only; never acquire a Chat lock from a service lock."""
    if (getattr(runtime,'DIRECT_TOOLS',None) is not service or
            runtime.COMMAND_LOG_SESSION_ID!=selection['controller_session']):
        raise ChatCatalogBlocked('Selected controller or direct service changed.')
    _disjoint_catalog(catalog,service)
    with service.lock:
        if (service.closed or os.getpid()!=service.pid or service.service_id!=selection['direct_service_id']
                or canonical(service.binding)!=canonical(selection['direct_binding'])
                or hashlib.sha256(service.raw).hexdigest()!=selection['direct_binding_sha256']
                or str(service.directory)!=selection['receipt_root']):
            raise ChatCatalogBlocked('Selected direct policy/service/receipt root changed.')
        if service.owner is not None and (not service.owner.summary()['accepting'] or
                service.commands.routes.binding(service.binding['agent_id'])!=selection['direct_binding']):
            raise ChatCatalogBlocked('Direct owner or route is closing, faulted or changed.')


def prepare_workspace_selection(runtime,catalog,chat_id,*,sources,policy,revision,check=lambda:None):
    """Freeze operator declarations/current root identities; no source-content reads."""
    if not isinstance(catalog,ChatCatalog):raise TypeError('Use the existing ChatCatalog owner.')
    catalog.require_ordinary(chat_id)
    check()
    with catalog._lock:
        catalog.open_inputs(chat_id);scope=dict(catalog_id=catalog._marker['catalog_id'],chat_id=chat_id)
    service=_selected_service(runtime);_disjoint_catalog(catalog,service)
    with service.lock:
        service._available();binding=deepcopy(service.binding);service_id=service.service_id;directory=str(service.directory)
    session=runtime.COMMAND_LOG_SESSION_ID
    def current():
        check()
        if runtime.DIRECT_TOOLS is not service or runtime.COMMAND_LOG_SESSION_ID!=session:raise ChatCatalogBlocked('Selection owner changed.')
        with service.lock:
            service._available()
            if canonical(service.binding)!=canonical(binding) or service.service_id!=service_id or str(service.directory)!=directory:
                raise ChatCatalogBlocked('Selection policy changed.')
    with retain_direct_directory(directory,check=current) as receipts:
        with retain_direct_directory(binding['workspace_root'],check=current) as workspace:
            selection=workspace_selection(scope,revision=revision,controller_session=session,direct_service_id=service_id,
                direct_binding=binding,workspace_identity=workspace.identity(),receipt_root=directory,receipt_identity=receipts.identity(),
                sources=sources,policy=policy)
    with catalog._lock:
        catalog.open_inputs(chat_id);current();check_workspace_association(runtime,catalog,service,selection)
    return dict(selection=selection,root_identity_verified=True,file_contents_read=False,
                source_revisions='checked_when_read',runtime_activation=False)


def _payload(runtime,effective,messages):
    body=dict(model=effective['model.text'],messages=deepcopy(messages))
    for key,field,support in (
        ('inference.temperature','temperature',runtime.supports_temperature_override),
        ('inference.reasoning_effort','reasoning_effort',runtime.supports_reasoning_effort),
        ('inference.verbosity','verbosity',runtime.supports_model_verbosity)):
        value=effective.get(key)
        if value is not None and value!='' and support(body['model']):body[field]=value
    if effective.get('inference.service_tier','regular')!='regular':body['service_tier']=effective['inference.service_tier']
    body['max_completion_tokens' if runtime.uses_max_completion_tokens(body['model']) else 'max_tokens']=1937
    if len(canonical(body))>MAX_REQUEST_BYTES:raise ValueError('Complete workspace request exceeds512 KiB; no truncation.')
    return body


def run_workspace_input(runtime,catalog,chat_id,entry_id,version,*,timeout=60):
    """One exact read-only queued task; old result/claim semantics are unchanged."""
    return _run_workspace_input(runtime,catalog,chat_id,entry_id,version,timeout=timeout,edit=False)


def run_workspace_edit_input(runtime,catalog,chat_id,entry_id,version,*,timeout=60):
    """Generate one saved proposal using selected reads; no write or Apply authority."""
    return _run_workspace_input(runtime,catalog,chat_id,entry_id,version,timeout=timeout,edit=True)


def _run_workspace_input(runtime,catalog,chat_id,entry_id,version,*,timeout,edit):
    """Shared sequential consumer; profile chosen by the trusted explicit entry."""
    if not isinstance(catalog,ChatCatalog):raise TypeError('Use the existing ChatCatalog owner.')
    catalog.require_ordinary(chat_id)
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not .05<=timeout<=120:raise ValueError('Use timeout .05..120 seconds.')
    if not runtime.MODEL_TURN_LOCK.acquire(blocking=False):raise ChatCatalogBlocked('A model turn already owns the runtime.')
    token=runtime.MODEL_WORK.current();claim=None;turn=None;io_owned=False
    def cancel_owned(reason):runtime.MODEL_WORK.cancel_if_current(token,reason)
    try:
        if runtime.MODEL_WORK.snapshot()['active_scopes'] or runtime.MODEL_IO.busy:
            raise ChatCatalogBlocked('Model work is active or draining; workspace input stays queued.')
        with runtime.MODEL_WORK.scope(token.generation):
            channel=catalog.open_inputs(chat_id);history=catalog.open_history(chat_id);value=channel.read(entry_id,version)
            if 'workspace_task' not in value or edit!=('workspace_edit_task' in value):
                raise ValueError('Select a matching edit-generation input.' if edit else 'Select a read-only workspace input; edit generation uses its separate entry.')
            selection=checked_workspace_selection(value['workspace_task']['selection'],history.scope)
            policy=selection['policy'];effective={k:v['value'] for k,v in value['plan']['effective'].items()}
            if effective.get('model.transport')!='chat_completions':raise ValueError('Workspace reader requires Chat Completions; no downgrade.')
            service=_selected_service(runtime);api_key=runtime.API_KEY
            sanitizer=runtime.sanitize_sensitive_payload
            if not callable(sanitizer):raise TypeError('Current trusted text sanitizer required.')
            deadline=time.monotonic()+policy['limits']['deadline_seconds']
            def ready():
                token.check()
                if time.monotonic()>=deadline:
                    cancel_owned('Workspace reader deadline expired.');token.check()
                if not runtime.is_agent_running() or not runtime.SEND_TO_MODEL or not runtime.ENABLE_MODEL_RESPONSES:
                    raise WorkCancelled('Runtime inference paused/stopped; no automatic resend.')
                if not runtime.is_operator_authorized():raise ChatCatalogBlocked('Operator authorization required for workspace reading.')
                if effective['auth.mode']=='api_key' and runtime.API_KEY!=api_key:raise ChatCatalogBlocked('API credential binding changed.')
                runtime.require_runtime_setting_unlocked('execution','Scoped workspace reader')
                runtime.validate_message_route_permission(message_route_intent(value['plan']['route']['mode']))
                state=runtime.build_registered_settings_runtime_state()
                for key,item in value['plan']['effective'].items():
                    observed=build_setting_readback(key,state,runtime_active=True,state_age_seconds=0)
                    if observed['value_status']!='effective':raise ChatCatalogBlocked('Current setting unavailable: '+key)
                    lock=resolve_setting_definition(key).lock_key
                    if lock and observed['value']!=item['value']:runtime.require_runtime_setting_unlocked(lock,'Scoped Chat preference')
                check_workspace_association(runtime,catalog,service,selection)
            def current():
                ready()
                if turn is not None:turn.check_current()
            def control():
                runtime.service_runtime_control_during_model_wait();current()
            ready()
            with service.lock:service._available()
            # Root leases persist through this task; direct workers hold their own
            # leases while draining after local cancellation. No catalog lock here.
            with ExitStack() as leases:
                receipts=leases.enter_context(retain_direct_directory(selection['receipt_root'],expected_identity=selection['receipt_identity'],check=ready))
                workspace=leases.enter_context(retain_direct_directory(selection['direct_binding']['workspace_root'],expected_identity=selection['workspace_identity'],check=ready))
                with catalog._lock:
                    ready();channel.read(entry_id,version)
                    pending=channel.pending(limit=1)['entries']
                    if not pending or pending[0]['entry_id']!=entry_id:raise ChatCatalogBlocked('Select the exact queued FIFO head.')
                    if edit:
                        from aurora_chat_workspace_edit import ChatWorkspaceEditTurn
                        binding=channel.workspace_edit_binding(entry_id,version)
                        claim=channel.claim(entry_id,version,workspace_edit_binding=binding,work_token=token)
                        turn=ChatWorkspaceEditTurn(history,claim,check=ready,work_token=token)
                    else:
                        binding=channel.workspace_binding(entry_id,version)
                        claim=channel.claim(entry_id,version,workspace_binding=binding,work_token=token)
                        turn=ChatWorkspaceTurn(history,claim,check=ready,work_token=token)
                    turn.deadline=min(turn.deadline,deadline)
                requests=[];results=[];verification_bytes=0
                for number in range(1,policy['limits']['model_requests']+1):
                    current();context=turn.request_context();body=_payload(runtime,effective,context['messages'])
                    prepared=turn.prepare_request('turn-'+uuid.uuid4().hex,body,sources=context['sources'],result_references=context['result_references'])
                    ticket=turn.submit_request(_ref(prepared['receipt']))
                    if ticket.get('dispatch_allowed') is not True:raise ChatCatalogBlocked('No fresh workspace dispatch ticket; inspect without resend.')
                    current();remaining=deadline-time.monotonic()
                    if remaining<=0:raise WorkCancelled('Workspace deadline expired before transport.')
                    packet=dict(payload=deepcopy(ticket['payload']),timeout=min(timeout,remaining),url='https://api.openai.com/v1/chat/completions',
                        auth=dict(mode=ticket['route_mode'],api_key=api_key,subscription_policy=effective['auth.subscription_policy']))
                    def transport(frozen):
                        token.check()
                        if time.monotonic()>=deadline:raise WorkCancelled('Workspace deadline expired before I/O.')
                        return runtime.perform_model_http_request(frozen,token)
                    io_owned=True
                    response,resolved,_=runtime.MODEL_IO.call(transport,packet,token,service_control=control)
                    io_owned=False;current()
                    if resolved!=ticket['route_mode']:raise ChatCatalogBlocked('Resolved workspace route differs; no fallback.')
                    if response.status_code!=200:raise ChatCatalogBlocked('Provider returned HTTP '+str(response.status_code)+'; no automatic retry.')
                    data=response.json();message=data['choices'][0]['message']
                    if message.get('tool_calls') or message.get('function_call'):raise ValueError('Native provider tools are not enabled for this workspace profile.')
                    if edit:
                        recorded=turn.record_response(ticket['request_id'],ticket['request_sha256'],message['content'],sanitize=lambda text:sanitizer(text,visible=False))
                    else:recorded=turn.record_response(ticket['request_id'],ticket['request_sha256'],message['content'])
                    response_ref=_ref(recorded['receipt'])
                    requests.append(dict(request=prepared['receipt'],submission=ticket['receipt'],response=recorded['receipt'],request_bytes=len(canonical(body)),
                        included_result_bytes=context['included_result_bytes'],result_references=deepcopy(context['result_references']),resolved_route=resolved))
                    if recorded['decision']['kind']!='proposal':
                        if not edit:final_answer(message['content'])
                        workspace.verify();receipts.verify();current()
                        final=turn.finish(response_ref)
                        if edit:
                            ready();workspace.verify();receipts.verify()
                            candidate=final['candidate']
                            with catalog._lock:input_receipt=channel._receipt(entry_id,channel._row(entry_id,turn.version),'workspace_edit_generation')
                            return dict(schema='aurora.chat-workspace-edit-runtime-result.v1',scope=deepcopy(channel.scope),binding=deepcopy(binding),
                                input=input_receipt,status='proposed',proposal_status=candidate['status'],
                                response=final['candidate_reference'],terminal=final['terminal_reference'],output_text=None,
                                application_id=candidate['application_id'],before_sha256=candidate['before_sha256'],after_sha256=candidate['after_sha256'],
                                before_bytes=candidate['before_bytes'],after_bytes=candidate['after_bytes'],
                                application_available=False,write_dispatched=False,request_count=len(requests),tool_call_count=len(results),
                                emitted_result_bytes=sum(r['emitted_bytes'] for r in results),verification_bytes=verification_bytes,requests=requests,
                                result_references=[_ref(r['receipt']) for r in results],command_execution='selected_workspace_reads_only',
                                legacy_command_execution='not_enabled',remote_cancellation_confirmed=False)
                        return dict(schema='aurora.chat-workspace-runtime-result.v1',scope=deepcopy(channel.scope),binding=deepcopy(binding),
                            input=channel._receipt(entry_id,claim.check(),'workspace_dispatch'),response=final['final'],terminal=final['terminal'],output_text=final['output_text'],
                            request_count=final['request_count'],tool_call_count=len(results),emitted_result_bytes=sum(r['emitted_bytes'] for r in results),
                            verification_bytes=verification_bytes,requests=requests,result_references=[_ref(r['receipt']) for r in results],
                            command_execution='selected_workspace_reads_only',legacy_command_execution='not_enabled',remote_cancellation_confirmed=False)
                    if number==policy['limits']['model_requests']:raise ValueError('No model request remains to consume new reads; proposal stays unexecuted.')
                    for call in recorded['decision']['calls']:
                        current();admitted=turn.reserve_call(response_ref,call['call_id']);reference=_ref(admitted['receipt'])
                        if admitted['direct_request'] is None:result=turn.publish_result(reference)
                        else:
                            delivery=service.run_scoped_read(canonical(admitted['direct_request']),token,
                                expected_service_id=selection['direct_service_id'],expected_binding_sha256=selection['direct_binding_sha256'],
                                workspace_identity=selection['workspace_identity'],receipt_identity=selection['receipt_identity'],
                                check_association=ScopedChecks(current,turn._check_ancestor),service_control=control)
                            result=turn.publish_result(reference,delivery=delivery,direct_service=service,sanitize=lambda text:sanitizer(text,visible=False))
                            verification_bytes+=next(s['source_bytes'] for s in selection['manifest']['entries'] if s['source_id']==call['arguments']['source_id'])
                        results.append(result)
                raise ChatCatalogBlocked('Workspace request budget ended without an accepted answer.')
    except BaseException as error:
        cancelled=isinstance(error,(WorkCancelled,WorkspaceDeadlineExpired))
        if io_owned or cancelled:cancel_owned('Workspace reader stopped; discard late model output.')
        if turn is not None:
            try:turn.stop(cancelled=cancelled,reason=type(error).__name__+'; no automatic resend.')
            except Exception:pass  # Keep incomplete evidence; no repair/replay here.
        if isinstance(error,WorkspaceDeadlineExpired):raise WorkCancelled('Workspace reader deadline expired.') from error
        raise
    finally:
        try:
            if turn is not None:turn.close()
            if claim is not None:claim.close()
        finally:runtime.MODEL_TURN_LOCK.release()
