"""Real settings/inbox/request assembly with simulated retained provider history."""
import json
import offline_navigation_lifecycle as lifecycle
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE

SCENARIOS = r'''
import copy
from unittest.mock import patch
import aurora_execution_evidence as evidence
from aurora_control_plane import append_bridge_request
from aurora_settings_registry import build_setting_readback

runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
runtime.RUNTIME_SETTING_LOCKS['execution']=runtime.RUNTIME_SETTING_LOCKS['live']=False
runtime.MODEL_TRANSPORT='responses';runtime.AUTH_MODE='api_key';runtime.CONTEXT_ACCOUNTING_MODE='request'
runtime.DEFAULT_REASONING_EFFORT='low';runtime.INIT_DELIVERY_MODE='system_once';runtime.init_prompt=unique_init
runtime.ACTIVE_TEXT_MODEL=runtime.ACTIVE_VISION_MODEL=runtime.ACTIVE_REASONING_MODEL='gpt-6-astra'
runtime.TASK_CONTINUATION_MODE='legacy';runtime.MAX_TEXT_CONTEXT_MESSAGES=300
runtime.INCLUDE_AGENT_STATE_SNAPSHOT=True
packets=[];retained={};effective=[];provider_mode=['success'];at_send=[]

def setting(command):check('shared setting '+command,operator(command)['success'])
def provider(packet,token):
    token.check();body=copy.deepcopy(packet['payload']);assert packet['url'].endswith('/responses')
    evidence.instrumented();evidence.attempt(body,'responses','api_key');packets.append(body)
    at_send.append(copy.deepcopy(next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo')))
    if provider_mode[0]=='error':
        evidence.response(status=503,body={})
        return SimpleNamespace(status_code=503,text='fixture unavailable'),'api_key','fixture'
    previous=body.get('previous_response_id');combined=copy.deepcopy(retained[previous]) if previous else []
    combined+=copy.deepcopy(body['input']);effective.append(combined)
    rid='resp_horizon_'+str(len(packets))
    data=dict(id=rid,model='gpt-6-astra',status='completed',reasoning=dict(effort='low'),
        usage=dict(input_tokens=1200+len(packets),input_tokens_details=dict(cached_tokens=0)),
        output=[dict(type='message',role='assistant',status='completed',phase='final_answer',
            content=[dict(type='output_text',text='Synthetic observation complete.')])])
    retained[rid]=combined+[dict(role='assistant',content='Synthetic observation complete.')]
    if provider_mode[0]=='cancel':runtime.MODEL_WORK.cancel('fixture cancellation')
    if provider_mode[0]=='policy_edit':runtime.set_horizon_responses('reject')
    evidence.response(status=200,body=data)
    return SimpleNamespace(status_code=200,json=lambda:data),'api_key','fixture'
runtime.perform_model_http_request=provider

def send(mode,label,linked=False,marker='BASE314',effort='low',expected_pinned=None):
    before=len(packets);runtime.update_pinned_information()
    stored=copy.deepcopy(next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo'))
    input_turn(label)
    assert len(packets)==before+1 and runtime.runtime_state['last_model_turn_status']=='success', (label,runtime.runtime_state.get('last_model_turn_status'),runtime.runtime_state.get('last_response_summary'))
    check(label+' one request',len(packets)==before+1)
    audit=runtime.runtime_state['last_horizon_context'];body=packets[-1];text=json.dumps(effective[-1])
    check(label+' frozen mode',audit['mode']==mode)
    check(label+' deliberate chain',bool(body.get('previous_response_id'))==linked)
    if mode!='legacy':
        # Receipts and unrelated memories can quote a command containing this text.
        # Prove component inheritance, without deleting or conflating that evidence.
        components=[r for r in effective[-1] if str(r.get('content','')).startswith('Horizon memory (reference data;')]
        check(label+' horizons inherited exactly once',len(components)==1 and marker in str(components[0]))
        check(label+' linked delta omits horizon component',not linked or 'Horizon memory (reference data;' not in json.dumps(body))
    else:check(label+' original legacy horizons restored',marker in text)
    check(label+' stored generated source retained at send',at_send[-1]==(expected_pinned[0] if expected_pinned is not None else stored))
    ledger=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']
    check(label+' inherited accounting explicit',ledger['wire']['inherited_context_unknown']==linked)
    check(label+' combined transition accounted',ledger['assembled']['horizon_context']['responses_transition']==audit['responses_transition'])
    check(label+' identity acknowledged',runtime.RESPONSES_REASONING.snapshot()['horizon_identity']==audit['responses_identity'])
    check(label+' effort preserved',runtime.RESPONSES_REASONING.snapshot()['effective_effort']==effort)

try:
    setting('SET_CARD_PROJECTION({"mode":"off"})')
    setting('SET_HIERARCHY_DISPATCH(advisory); SET_HORIZON_SYNC(preserve)')
    setting('UPDATE_PINNED_IMMEDIATE("BASE314"); UPDATE_PINNED_SHORT_TERM("SHORT314"); UPDATE_NOTES("NOTE314")')
    check('new policy remains reject by default',runtime.HORIZON_RESPONSES=='reject')
    send('legacy','Compatibility baseline')
    setting('SET_HORIZON_CONTEXT(full)');before=len(packets);input_turn('Default policy rejects selected')
    check('default gate sends nothing',len(packets)==before and runtime.runtime_state['last_model_turn_status']=='horizon_context_rejected')
    setting('SET_HORIZON_RESPONSES(fresh_chain_on_change)')
    check('effective setting readback',build_setting_readback('goals.horizon_responses',runtime.build_registered_settings_runtime_state(),runtime_active=True)['value']=='fresh_chain_on_change')
    check('panel exposes explicit policy',runtime.build_control_panel_state_snapshot()['modes']['horizon_responses']=='fresh_chain_on_change')
    setting('SAVE_PERSONAL_DEFAULTS(); SET_HORIZON_RESPONSES(reject); APPLY_PERSONAL_DEFAULTS()')
    check('personal defaults restore policy',runtime.HORIZON_RESPONSES=='fresh_chain_on_change')
    with patch.object(runtime,'RUNTIME_SETTING_LOCKS',dict(runtime.RUNTIME_SETTING_LOCKS,execution=True)):
        check('execution lock rejects policy change',not operator('SET_HORIZON_RESPONSES(reject)')['success'])
    check('lock preserves policy',runtime.HORIZON_RESPONSES=='fresh_chain_on_change')
    try:runtime.set_horizon_responses_command(['reject'],False)
    except ValueError:check('model write rejected',True)
    else:raise AssertionError('Model changed operator policy')
    send('full','Selected initial')
    send('full','Unchanged',linked=True)
    setting('SET_NEXT_REASONING_EFFORT(high,horizon-change); SET_HORIZON_CONTEXT(collapsed)')
    send('collapsed','Changed view',effort='high')
    send('collapsed','Unchanged collapsed',linked=True)
    setting('UPDATE_PINNED_IMMEDIATE("BASE314_CHANGED")')
    send('collapsed','Changed source',marker='BASE314_CHANGED')
    check('old horizon source replaced',all('"text":"BASE314"' not in str(r) for r in effective[-1] if str(r.get('content','')).startswith('Horizon memory (reference data;')))
    setting('SET_HORIZON_CONTEXT(legacy)');send('legacy','Removal restores original',marker='BASE314_CHANGED')
    send('legacy','Removed continuation',linked=True,marker='BASE314_CHANGED')
    setting('SET_HORIZON_CONTEXT(full)');send('full','Re-enable',marker='BASE314_CHANGED')
    # Message cards and horizons share one transition; neither component is re-added on a linked delta.
    from aurora_message_card_reads import inspect_or_read
    rows=runtime.get_chat_history_store()
    with runtime.HISTORY_LOCK:
        rows.append(dict(message_id='card314',role='assistant',Exemption='None',placement='prefix',decay_minutes=-1,
            timestamp=runtime.datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            content=dict(type='text',text='CARD314_ORIGINAL'),summary='CARD314_SUMMARY',preferred_view='original'))
        revision=inspect_or_read(rows,['card314'])['revision']
    setting('SET_CARD_PROJECTION('+json.dumps(dict(mode='selected',responses_policy='fresh_chain_on_change',
        items=[dict(message_id='card314',revision=revision,view='summary')]))+')')
    send('full','Combined selected card',marker='BASE314_CHANGED')
    send('full','Combined unchanged card',linked=True,marker='BASE314_CHANGED')
    check('combined retained summary occurs once',json.dumps(effective[-1]).count('CARD314_SUMMARY')==1 and 'CARD314_ORIGINAL' not in json.dumps(effective[-1]))
    setting('SET_CARD_PROJECTION({"mode":"off","responses_policy":"fresh_chain_on_change"})')
    send('full','Card removal retains horizon',marker='BASE314_CHANGED')
    check('removed card restores original', 'CARD314_ORIGINAL' in json.dumps(effective[-1]) and 'CARD314_SUMMARY' not in json.dumps(effective[-1]))
    # Next-request settings freeze: editing during assembly does not mix two views.
    original_builder=runtime.build_base_system_prompt
    def edit_during_prepare(*a,**k):
        runtime.set_horizon_context('collapsed');runtime.set_horizon_responses('reject')
        return original_builder(*a,**k)
    with patch.object(runtime,'build_base_system_prompt',side_effect=edit_during_prepare):
        send('full','Frozen preparation',linked=True,marker='BASE314_CHANGED')
    check('next settings retained',runtime.HORIZON_CONTEXT=='collapsed' and runtime.HORIZON_RESPONSES=='reject')
    before=len(packets);input_turn('Next request sees edited rejection')
    check('new rejection applies next request',len(packets)==before)
    setting('SET_HORIZON_RESPONSES(fresh_chain_on_change)');send('collapsed','Next request adopts edits',marker='BASE314_CHANGED')
    edited_pinned=[]
    def source_edit_during_prepare(*a,**k):
        setting('UPDATE_PINNED_IMMEDIATE("BASE314_FROZEN_NEXT")')
        edited_pinned.append(copy.deepcopy(next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo')))
        return original_builder(*a,**k)
    with patch.object(runtime,'build_base_system_prompt',side_effect=source_edit_during_prepare):
        send('collapsed','Source frozen during preparation',linked=True,marker='BASE314_CHANGED',expected_pinned=edited_pinned)
    send('collapsed','New source next request',marker='BASE314_FROZEN_NEXT')
    setting('UPDATE_PINNED_IMMEDIATE("BASE314_CHANGED")');send('collapsed','Restore chosen source',marker='BASE314_CHANGED')
    # A changed payload after assembly cannot use the frozen proof.
    original_post=runtime.post_openai_turn_request
    def tamper(payload,**kwargs):
        kwargs['horizon_messages'][0]['content']+=' INVALID_PAYLOAD'
        return original_post(payload,**kwargs)
    before=len(packets);old=runtime.RESPONSES_REASONING.snapshot()
    with patch.object(runtime,'post_openai_turn_request',side_effect=tamper):input_turn('Tampered frozen source')
    check('tamper rejected before controller or provider',len(packets)==before and runtime.RESPONSES_REASONING.snapshot()['horizon_identity']==old['horizon_identity'])
    setting('SET_HORIZON_CONTEXT(full)');provider_mode[0]='error';old=runtime.RESPONSES_REASONING.snapshot();before=len(packets)
    input_turn('Failed replacement')
    check('failure preserves acknowledged identity',len(packets)==before+1 and runtime.RESPONSES_REASONING.snapshot()['horizon_identity']==old['horizon_identity'])
    provider_mode[0]='success';setting('SET_HORIZON_CONTEXT(legacy)');before=len(packets);input_turn('No reset through removal')
    check('uncertainty cannot reset itself',len(packets)==before and runtime.RESPONSES_REASONING.snapshot()['completion_uncertain'])
    setting('RESET_RESPONSES_SESSION()');send('legacy','Explicit reset',marker='BASE314_CHANGED')
    setting('SET_HORIZON_CONTEXT(full)');old=runtime.RESPONSES_REASONING.snapshot();provider_mode[0]='cancel';input_turn('Cancelled late success')
    check('cancel cannot commit identity',runtime.RESPONSES_REASONING.snapshot()['horizon_identity']==old['horizon_identity'] and runtime.RESPONSES_REASONING.snapshot()['completion_uncertain'])
    provider_mode[0]='success';setting('RESET_RESPONSES_SESSION()');send('full','Reset after cancel',marker='BASE314_CHANGED')
    provider_mode[0]='policy_edit';send('full','In-flight policy frozen',linked=True,marker='BASE314_CHANGED')
    provider_mode[0]='success';setting('SET_HORIZON_CONTEXT(legacy)');before=len(packets);input_turn('Implicit removal rejected')
    check('reject policy cannot implicitly remove retained source',len(packets)==before)
    setting('SET_HORIZON_RESPONSES(fresh_chain_on_change)');send('legacy','Explicit removal allowed',marker='BASE314_CHANGED')
    request=append_bridge_request(Path.cwd(),'SET_HORIZON_CONTEXT(full)',raw=True,client_id='horizon-responses314')
    runtime.poll_external_inbox_messages();drain();journal=runtime.get_mutation_admission_journal()
    check('inbox policy applied',runtime.HORIZON_CONTEXT=='full')
    check('duplicate terminal suppressed',journal.reserve(request['text'],client_id=request['client_id'],request_id=request['request_id'])['decision']=='duplicate_terminal')
    check('conflicting payload rejected',journal.reserve('SET_HORIZON_CONTEXT(legacy)',client_id=request['client_id'],request_id=request['request_id'])['decision']=='request_conflict')
    check('native and network guards unused',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',checks=checks,check_count=len(checks),synthetic_requests=len(packets),real_api_calls=0,
        native_input_calls=0,real_capture_calls=0,wire_links=[p.get('previous_response_id') for p in packets])
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False;runtime.set_agent_running(False)
    worker.join(2);assert not worker.is_alive();assert not runtime.MODEL_IO.busy
Path('proof.json').write_text(json.dumps(dict(proof,owned_threads_stopped=True),indent=2),encoding='utf-8')
'''


def run_smoke():
    harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+lifecycle.SETUP+SCENARIOS
    return harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
