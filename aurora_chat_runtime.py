"""Explicit sequential text-Chat consumer over existing owners and model I/O.

No singleton context swapping, background scheduler, tool execution or replay.
Chat Completions text plans accept API or subscription routes; retained Responses
has a separate per-Chat API owner. Legacy sessions and commands keep their path.
"""
from copy import deepcopy
import hashlib
import math

from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_settings import KEYS
from aurora_chat_history import MAX_EVENTS
from aurora_chat_context_projection import project_context
from aurora_delivery_receipts import TurnDelivery, TERMINAL_PHASES
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from aurora_message_routes import message_route_intent
from aurora_settings_registry import build_setting_readback, build_settings_version, resolve_setting_definition

MAX_REQUEST_BYTES=512*1024


class RequestPreparationBlocked(ValueError):
    """An observable preparation limit; malformed/foreign evidence still raises separately."""
    def __init__(self,reason,message):
        super().__init__(message);self.reason=reason


def prepare_plan(runtime, catalog, chat_id, *, request_overrides=None):
    """Freeze actual current defaults; no settings mutation, claim or provider I/O."""
    with runtime.SETTINGS_TRANSACTION_LOCK:
        state=runtime.build_registered_settings_runtime_state()
        values={}
        for key in KEYS:
            row=build_setting_readback(key,state,runtime_active=True,state_age_seconds=0)
            if row['value_status']!='effective':raise ValueError('Runtime preference unavailable: '+key)
            values[key]=row['value']
        version=build_settings_version(state)
    return catalog.settings.plan(chat_id,inherited_values=values,inherited_version=version,
                                 request_overrides=request_overrides)


def _request(runtime, history, value, *, state=None, projection=None):
    """Read verified accepted text pairs, with exact source links and omissions."""
    plan=value['plan'];effective={k:v['value'] for k,v in plan['effective'].items()}
    required={'model.text','model.transport','auth.subscription_policy'}
    if not required<=effective.keys():raise RequestPreparationBlocked('preferences_incomplete','Freeze model, transport and subscription policy before enqueueing.')
    if effective['model.transport'] not in ('chat_completions','responses'):
        raise RequestPreparationBlocked('unsupported_transport','Unknown scoped model transport; input stays queued. No fallback.')
    state=history._load() if state is None else state
    from aurora_input_recovery import identity_key
    current=identity_key(value['message']['identity'])
    if len(state['events'])+5+int(current not in state['inputs'])>MAX_EVENTS:
        raise RequestPreparationBlocked('history_capacity','Scoped history lacks room for a complete turn; input stays queued.')
    selected=project_context(history,state,context_reference=value.get('context_reference'),value=value,collect_rows=projection is not None)
    messages=selected['messages'];sources=selected['sources'];omitted=selected['omitted_input_ids'];attachment=selected['attachment']
    if projection is not None:projection.update(selected)
    payload=dict(model=effective['model.text'],messages=messages)
    for key,field,support in (
        ('inference.temperature','temperature',runtime.supports_temperature_override),
        ('inference.reasoning_effort','reasoning_effort',runtime.supports_reasoning_effort),
        ('inference.verbosity','verbosity',runtime.supports_model_verbosity)):
        setting=effective.get(key)
        if setting is not None and setting!='' and support(payload['model']):payload[field]=setting
    if effective.get('inference.service_tier','regular')!='regular':payload['service_tier']=effective['inference.service_tier']
    payload['max_completion_tokens' if runtime.uses_max_completion_tokens(payload['model']) else 'max_tokens']=1937
    wire=canonical(payload)
    if len(wire)>MAX_REQUEST_BYTES:raise RequestPreparationBlocked('request_bytes_limit','Scoped request exceeds512 KiB; no truncation or dispatch.')
    return payload,dict(scope=deepcopy(history.scope),history_head=state['head_hash'],sources=sources,
        omitted_input_ids=omitted,coverage='accepted_text_pairs_and_selected_original',
        request_sha256=hashlib.sha256(wire).hexdigest(),request_bytes=len(wire),
        plan_sha256=value['plan_sha256'],command_execution='not_enabled',singleton_context_included=False,
        **({'attached_context':attachment} if attachment is not None else {}))


def run_input(runtime, catalog, chat_id, entry_id, version, *, timeout=60):
    """Run one explicit queued head through the shared slot; no retry on any failure."""
    if not isinstance(catalog,ChatCatalog):raise TypeError('Use the existing ChatCatalog owner.')
    catalog.require_ordinary(chat_id)
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not .05<=timeout<=120:
        raise ValueError('Use a finite timeout .05..120 seconds.')
    if not runtime.MODEL_TURN_LOCK.acquire(blocking=False):raise ChatCatalogBlocked('A model turn already owns the runtime.')
    claim=None;delivery=None;history=None;responses=None;prepared=None
    token=runtime.MODEL_WORK.current()
    try:
        if runtime.MODEL_WORK.snapshot()['active_scopes']:
            raise ChatCatalogBlocked('An active model scope already owns this runtime; no nested Chat turn.')
        with runtime.MODEL_WORK.scope(token.generation):
            channel=catalog.open_inputs(chat_id);history=catalog.open_history(chat_id)
            def ready(value):
                token.check()
                if not runtime.is_agent_running() or not runtime.SEND_TO_MODEL or not runtime.ENABLE_MODEL_RESPONSES:
                    raise WorkCancelled('Runtime inference is paused or stopped; no automatic resend.')
                if not runtime.is_operator_authorized():raise ChatCatalogBlocked('Operator authorization required for scoped Chat dispatch.')
                runtime.validate_message_route_permission(message_route_intent(value['plan']['route']['mode']))
                # Current locks still govern frozen preferences; no setter is invoked.
                state=runtime.build_registered_settings_runtime_state()
                for key,item in value['plan']['effective'].items():
                    observed=build_setting_readback(key,state,runtime_active=True,state_age_seconds=0)
                    if observed['value_status']!='effective':raise ChatCatalogBlocked('Current setting unavailable: '+key)
                    lock=resolve_setting_definition(key).lock_key
                    if lock and observed['value']!=item['value']:runtime.require_runtime_setting_unlocked(lock,'Scoped Chat preference')
            with catalog._lock:
                value=channel.read(entry_id,version)
                if 'workspace_task' in value:raise ChatCatalogBlocked('Workspace dispatch is not implemented; no plain-text downgrade.')
                if 'reader_task' in value:
                    raise ChatCatalogBlocked('Use the explicit reader entry; input stays queued. No plain-text downgrade.')
                ready(value)
                queued=channel.pending(limit=1)['entries']
                if not queued or queued[0]['entry_id']!=entry_id:raise ChatCatalogBlocked('Select the queued FIFO head.')
                payload,context=_request(runtime,history,value)
                effective={k:v['value'] for k,v in value['plan']['effective'].items()}
                if effective['model.transport']=='responses':
                    responses=history.responses_owner()
                    prepared=responses.prepare(payload,context,value,runtime.API_KEY)
                    payload=deepcopy(prepared.payload)
                    wire=canonical(payload)
                    context.update(request_sha256=hashlib.sha256(wire).hexdigest(),request_bytes=len(wire),
                        responses=dict(continued_from=payload.get('previous_response_id',''),
                            input_items=len(payload['input']),owner_id=responses.owner_id,
                            policy='explicit_reset_on_change',restored=False))
                # Both history publication and claim stay under the existing catalog lock.
                writer=history.delivery_writer(entry_id,version)
                recorded=history._load();head=recorded['head_hash'];original=recorded['inputs'][entry_id]
                prepared_head=context['history_head']
                if head!=prepared_head and (head!=original['event_hash'] or original['previous_hash']!=prepared_head):
                    raise ChatCatalogBlocked('Chat history changed while recording the selected input.')
                claim=channel.claim(entry_id,version,work_token=token)
                active_version=channel._recovery.version(entry_id,claim.check())
                context.update(prepared_history_head=head,selected_input=dict(event_id=original['event_id'],event_hash=original['event_hash']))
            del recorded
            def current():
                # Re-read the entire chain. Only compare against our last
                # verified receipt. No reduced state survives across callbacks.
                with catalog._lock:
                    if not history._matches_head(head):
                        raise ChatCatalogBlocked('Chat history changed during this turn.')
                    row=channel._row_after_history(history,entry_id,active_version)
                    claim._validate_claim(row)
            def write(event,**fields):
                nonlocal head,active_version
                with catalog._lock:
                    claim.check(expected_version=active_version)
                    receipt=writer(event,_expected_head=head,**fields)
                    head=receipt['event_hash']
                    current()
                    claim.delivery([claim.identity],fields['phase'],fields['inference_request_id'],fields['sequence'],fields['request_started'])
                    # delivery already checked this exact row under the same lock.
                    active_version=channel._recovery.version(entry_id,channel._recovery.rows[entry_id])
            delivery=TurnDelivery(write,[claim.identity],route_intent=channel._row(entry_id)['route_intent'])
            def emit(phase,**fields):
                current()
                if phase not in ('cancelled','failed','not_sent'):token.check()
                delivery.emit(phase,**fields)
                if delivery.receipt_errors:raise ChatCatalogBlocked('Scoped delivery evidence failed; inspect before any retry.')
            emit('preparing');ready(value);emit('prepared',model=payload['model'])
            endpoint='responses' if prepared is not None else 'chat/completions'
            packet=dict(payload=deepcopy(payload),timeout=timeout,url='https://api.openai.com/v1/'+endpoint,
                auth=dict(mode=effective['auth.mode'],api_key=runtime.API_KEY,subscription_policy=effective['auth.subscription_policy']))
            # Admission is durable before crossing the transport boundary. It is
            # conservative evidence of a possible request, never provider success.
            ready(value);emit('submitted')
            def transport(frozen):
                ready(value);current();token.check()
                return runtime.perform_model_http_request(frozen,token)
            response,resolved,_=runtime.MODEL_IO.call(transport,packet,token,
                service_control=runtime.service_runtime_control_during_model_wait)
            ready(value);current();token.check()
            if resolved!=effective['auth.mode']:raise ChatCatalogBlocked('Resolved route differs; no fallback or replay.')
            delivery.resolved_auth_mode=resolved
            if response.status_code!=200:raise ChatCatalogBlocked('Provider returned HTTP '+str(response.status_code)+'; no automatic retry.')
            data=response.json()
            with catalog._lock:
                current();ready(value)
                text=(responses.complete(prepared,data) if prepared is not None else data['choices'][0]['message']['content'])
                if type(text) is not str or not text.strip():raise ValueError('Provider did not return usable text.')
                token.check()
                original=history.record_response(text,delivery.response_origin(),_expected_head=head)
                head=original['event_hash']
                emit('responded',provider_model=data.get('model',''))
                receipt=channel._receipt(entry_id,claim.check(),'dispatch')
                if prepared is not None:
                    responses.accepted(context['sources']+[context['selected_input'],
                        dict(event_id=original['event_id'],event_hash=original['event_hash'])])
                    context['responses']['session']=responses.snapshot()
            return dict(schema='aurora.chat-runtime-result.v1',scope=deepcopy(channel.scope),
                input=receipt,context=context,response=original,output_text=text,request_count=1,
                command_execution='not_enabled',remote_cancellation_confirmed=False)
    except BaseException as error:
        if prepared is not None:responses.fail(prepared)
        if delivery is not None and delivery.phase not in TERMINAL_PHASES and not delivery.receipt_errors:
            try:
                emit('cancelled' if isinstance(error,WorkCancelled) else 'failed' if delivery.request_started else 'not_sent',
                     reason=type(error).__name__+'; no automatic resend.')
            except Exception:pass  # Keep incomplete durable evidence unresolved.
        raise
    finally:
        try:
            if claim is not None:claim.close()
        finally:runtime.MODEL_TURN_LOCK.release()
