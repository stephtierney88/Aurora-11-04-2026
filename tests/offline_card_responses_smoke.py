"""Guarded production card selection with simulated provider-retained histories."""
import json
import offline_navigation_lifecycle as lifecycle
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE

SCENARIOS=r'''
import copy
from unittest.mock import patch
import aurora_execution_evidence as evidence
from aurora_message_card_reads import inspect_or_read
from aurora_control_plane import append_bridge_request

runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
runtime.RUNTIME_SETTING_LOCKS['execution']=runtime.RUNTIME_SETTING_LOCKS['live']=False
runtime.MODEL_TRANSPORT='responses';runtime.AUTH_MODE='api_key';runtime.CONTEXT_ACCOUNTING_MODE='request'
runtime.DEFAULT_REASONING_EFFORT='low';runtime.INIT_DELIVERY_MODE='system_once';runtime.init_prompt=unique_init
runtime.ACTIVE_TEXT_MODEL=runtime.ACTIVE_VISION_MODEL=runtime.ACTIVE_REASONING_MODEL='gpt-6-astra'
runtime.TASK_CONTINUATION_MODE='legacy';runtime.MESSAGE_POLICY_MODE='explicit';runtime.MAX_TEXT_CONTEXT_MESSAGES=300
packets=[];retained={};effective=[];provider_mode=['success']
original='ORIGINAL_CARD_EVIDENCE '+('retained detail '*100)
row=dict(message_id='retained-card',role='assistant',Exemption='None',placement='prefix',decay_minutes=-1,
    timestamp=runtime.datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),content=dict(type='text',text=original),
    description='DESCRIPTION_CARD_A',summary='SUMMARY_CARD_A',preferred_view='original')
with runtime.HISTORY_LOCK:
    rows=runtime.get_chat_history_store();rows.clear();rows.append(row)
stored_before=copy.deepcopy(row)

def provider(packet,token):
    token.check();body=copy.deepcopy(packet['payload']);assert packet['url'].endswith('/responses')
    evidence.instrumented();evidence.attempt(body,'responses','api_key');packets.append(body)
    if provider_mode[0]=='error':
        evidence.response(status=503,body={})
        return SimpleNamespace(status_code=503,text='fixture unavailable'),'api_key','fixture'
    previous=body.get('previous_response_id');combined=copy.deepcopy(retained[previous]) if previous else []
    combined+=copy.deepcopy(body['input']);effective.append(combined)
    number=len(packets);rid='resp_card_'+str(number)
    data=dict(id=rid,model='gpt-6-astra',status='completed',reasoning=dict(effort='low'),
        usage=dict(input_tokens=1200+number,input_tokens_details=dict(cached_tokens=0)),
        output=[dict(type='message',role='assistant',status='completed',phase='final_answer',
            content=[dict(type='output_text',text='Fixture completed without commands.')])])
    retained[rid]=combined+[dict(role='assistant',content='Fixture completed without commands.')]
    if provider_mode[0]=='cancel':runtime.MODEL_WORK.cancel('fixture cancellation')
    if provider_mode[0]=='setting_change':
        runtime.set_card_projection_command([off()],True)
    evidence.response(status=200,body=data)
    return SimpleNamespace(status_code=200,json=lambda:data),'api_key','fixture'
runtime.perform_model_http_request=provider

def off(policy='fresh_chain_on_change'):return json.dumps(dict(mode='off',responses_policy=policy))
def config(view='summary',policy='fresh_chain_on_change'):
    return json.dumps(dict(mode='selected',responses_policy=policy,items=[dict(message_id='retained-card',
        revision=inspect_or_read(rows,['retained-card'])['revision'],view=view)]))
def setting(value):check('shared card setting accepted',operator('SET_CARD_PROJECTION('+value+')')['success'])
def send(view,label,linked=False,effort='low'):
    count=len(packets);input_turn(label)
    check(label+' one successful request',len(packets)==count+1 and runtime.runtime_state['last_model_turn_status']=='success')
    text=json.dumps(effective[-1]);body=packets[-1];audit=runtime.runtime_state['last_card_projection']
    markers={'original':'ORIGINAL_CARD_EVIDENCE','summary':'SUMMARY_CARD_A','description':'DESCRIPTION_CARD_A'}
    for name,marker in markers.items():check(label+' exact '+name+' visibility',text.count(marker)==(1 if view==name else 0))
    check(label+' deliberate chain',bool(body.get('previous_response_id'))==linked)
    check(label+' no original or card repeats on linked wire',not linked or all(m not in json.dumps(body) for m in markers.values()))
    ledger=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']
    check(label+' inherited accounting explicit',ledger['wire']['inherited_context_unknown']==linked)
    check(label+' card transition is accounted',ledger['assembled']['card_projection']['responses_transition']==audit['responses_transition'])
    check(label+' effort preserved',runtime.RESPONSES_REASONING.snapshot()['effective_effort']==effort)
    check(label+' original and metadata unchanged',next(r for r in rows if r.get('message_id')=='retained-card')==stored_before)

try:
    send('original','Legacy full baseline')
    setting(config(policy='reject'));before=len(packets);input_turn('Default projection gate')
    check('default selected policy rejects before provider',len(packets)==before)
    operator('RESET_RESPONSES_SESSION()')
    setting(config());send('summary','Initial projection')
    send('summary','Unchanged projection',linked=True)
    operator('SET_NEXT_REASONING_EFFORT(high,card-replace)')
    setting(config('description'));send('description','Replace with description',effort='high')
    send('description','Return to low',linked=True)
    setting(off());send('original','Explicit off restores original')
    send('original','Off context inherited once',linked=True)
    setting(config());send('summary','Re-enable summary')
    # A stale selection must leave the last acknowledged chain untouched.
    row['summary']='STALE_CHANGED_SUMMARY';before=len(packets);old=runtime.RESPONSES_REASONING.snapshot()
    input_turn('Stale source must reject')
    check('stale selection sends nothing and leaves committed chain',len(packets)==before and runtime.RESPONSES_REASONING.snapshot()['card_identity']==old['card_identity'])
    row['summary']=stored_before['summary']
    # A setting edit during assembly cancels that preparation; it cannot send either draft.
    original_builder=runtime.build_base_system_prompt
    def change_setting(*args,**kwargs):
        runtime.set_card_projection_command([config('description')],True)
        return original_builder(*args,**kwargs)
    before=len(packets)
    with patch.object(runtime,'build_base_system_prompt',side_effect=change_setting):input_turn('Edit setting during preparation')
    check('setting race cancels before provider',len(packets)==before)
    send('description','Explicit next turn after preparation edit')
    old=runtime.RESPONSES_REASONING.snapshot();setting(config());provider_mode[0]='error';before=len(packets)
    input_turn('Failed replacement')
    check('failed replacement preserves prior acknowledged card',len(packets)==before+1 and runtime.RESPONSES_REASONING.snapshot()['card_identity']==old['card_identity'])
    provider_mode[0]='success';setting(off());before=len(packets);input_turn('Off cannot clear uncertainty')
    check('uncertainty cannot trigger reset or replay',len(packets)==before and runtime.RESPONSES_REASONING.snapshot()['completion_uncertain'])
    operator('RESET_RESPONSES_SESSION()');send('original','Explicit reset after uncertainty')
    for kind in ('cancel','setting_change'):
        setting(config());old=runtime.RESPONSES_REASONING.snapshot();provider_mode[0]=kind;input_turn('Interrupt '+kind)
        check(kind+' late success cannot commit',runtime.RESPONSES_REASONING.snapshot()['card_identity']==old['card_identity'] and runtime.RESPONSES_REASONING.snapshot()['completion_uncertain'])
        provider_mode[0]='success';setting(off());operator('RESET_RESPONSES_SESSION()');send('original','Reset after '+kind)
    # Legacy off uses the old invalidation/reset contract even after an opted-in card chain.
    setting(config());send('summary','Before legacy off')
    setting('{"mode":"off"}');before=len(packets);input_turn('Legacy off requires reset')
    check('legacy invalidation remains blocked',len(packets)==before and runtime.RESPONSES_REASONING.snapshot()['status']=='blocked')
    operator('RESET_RESPONSES_SESSION()');send('original','Legacy reset restores original')
    request=append_bridge_request(Path.cwd(),'SET_CARD_PROJECTION('+config()+')',raw=True,client_id='card-responses')
    runtime.poll_external_inbox_messages();drain();journal=runtime.get_mutation_admission_journal()
    duplicate=journal.reserve(request['text'],client_id=request['client_id'],request_id=request['request_id'])
    conflict=journal.reserve('SET_CARD_PROJECTION('+off()+')',client_id=request['client_id'],request_id=request['request_id'])
    check('terminal duplicate remains suppressed',duplicate['decision']=='duplicate_terminal')
    check('changed payload remains a conflict',conflict['decision']=='request_conflict')
    check('native and network guards unused',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',checks=checks,check_count=len(checks),synthetic_requests=len(packets),
        real_api_calls=0,native_input_calls=0,real_capture_calls=0,wire_links=[p.get('previous_response_id') for p in packets],
        limits='Simulated retained provider history, real guarded request/settings/accounting paths; no live provider or endurance acceptance.')
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False;runtime.set_agent_running(False)
    worker.join(2);assert not worker.is_alive();assert not runtime.MODEL_IO.busy
Path('proof.json').write_text(json.dumps(dict(proof,owned_threads_stopped=True),indent=2),encoding='utf-8')
'''


def run_smoke():
    harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+lifecycle.SETUP+SCENARIOS
    return harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
