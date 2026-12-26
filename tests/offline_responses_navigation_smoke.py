"""Real guarded request assembly with a simulated retained Responses history."""
import json
import offline_navigation_lifecycle as lifecycle
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE

SCENARIOS=r'''
import copy
from unittest.mock import patch
import aurora_execution_evidence as evidence
from aurora_navigation_card import preview_workspace_navigation,preview_archive_navigation
from aurora_navigation_context import configuration_from_preview,DEFAULT_CONFIG
from aurora_summary_runtime import workspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_control_plane import append_bridge_request

runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
runtime.RUNTIME_SETTING_LOCKS['execution']=runtime.RUNTIME_SETTING_LOCKS['live']=False
runtime.MODEL_TRANSPORT='responses';runtime.AUTH_MODE='api_key';runtime.CONTEXT_ACCOUNTING_MODE='request'
runtime.DEFAULT_REASONING_EFFORT='low';runtime.INIT_DELIVERY_MODE='system_once';runtime.init_prompt=unique_init
runtime.ACTIVE_TEXT_MODEL=runtime.ACTIVE_VISION_MODEL=runtime.ACTIVE_REASONING_MODEL='gpt-6-astra'
runtime.TASK_CONTINUATION_MODE='legacy'
packets=[];retained={};effective=[];provider_mode=['success']

def provider(packet,token):
    token.check();body=copy.deepcopy(packet['payload'])
    assert packet['url'].endswith('/responses')
    evidence.instrumented();evidence.attempt(body,'responses','api_key');packets.append(body)
    if provider_mode[0]=='error':
        evidence.response(status=503,body={})
        return SimpleNamespace(status_code=503,text='fixture unavailable'),'api_key','fixture'
    previous=body.get('previous_response_id')
    inherited=copy.deepcopy(retained[previous]) if previous else []
    combined=inherited+copy.deepcopy(body['input'])
    cards=[m['content'] for m in combined if isinstance(m,dict) and 'aurora_navigation_card_v1' in str(m.get('content',''))]
    effective.append(cards)
    number=len(packets);response_id='resp_navigation_'+str(number)
    data=dict(id=response_id,model='gpt-6-astra',status='completed',reasoning=dict(effort='low'),
        usage=dict(input_tokens=1200+number,input_tokens_details=dict(cached_tokens=0)),
        output=[dict(type='message',role='assistant',status='completed',phase='final_answer',
            content=[dict(type='output_text',text='Fixture complete without commands.')])])
    retained[response_id]=combined+[dict(role='assistant',content='Fixture complete without commands.')]
    if provider_mode[0]=='cancel':runtime.MODEL_WORK.cancel('fixture request cancellation')
    evidence.response(status=200,body=data)
    return SimpleNamespace(status_code=200,json=lambda:data),'api_key','fixture'
runtime.perform_model_http_request=provider

def setting(value):check('shared navigation setting accepted',operator('SET_NAVIGATION_CONTEXT('+value+')')['success'])
def configured(preview):return configuration_from_preview(preview,responses_policy='fresh_chain_on_change')
def send(expected,label,*,linked=False,effort='low'):
    before=len(packets);input_turn(label)
    check(label+' one accepted response',len(packets)==before+1 and runtime.runtime_state['last_model_turn_status']=='success')
    body=packets[-1];audit=runtime.runtime_state['last_navigation_context'];ledger=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']
    check(label+' exact effective card set',effective[-1]==([expected['text']] if expected else []))
    check(label+' deliberate chain identity',bool(body.get('previous_response_id'))==linked)
    check(label+' no repeated card on linked wire',not linked or not any('aurora_navigation_card_v1' in str(m.get('content','')) for m in body['input']))
    check(label+' inherited accounting is explicit',ledger['wire']['inherited_context_unknown']==linked and audit['responses_transition']['inherits_previous_response']==linked)
    check(label+' preparation and accounted transition agree',ledger['assembled']['navigation_context']['responses_transition']==audit['responses_transition'])
    check(label+' effective effort',runtime.RESPONSES_REASONING.snapshot()['effective_effort']==effort)
    check(label+' cards stay out of active history',not any('aurora_navigation_card_v1' in str(m.get('content','')) for m in runtime.get_chat_history_store()))
    check(label+' source bodies stay external','PRIVATE_NAVIGATION_BODY' not in json.dumps(body))

proof={}
try:
    store=workspace(runtime)
    a=store.create('PRIVATE_NAVIGATION_BODY A','First navigation card')
    b=store.create('PRIVATE_NAVIGATION_BODY B','Replacement navigation card')
    pa=preview_workspace_navigation(store,[a['id']]);pb=preview_workspace_navigation(store,[b['id']])
    journal=TranscriptStore(Path.cwd()/'navigation-transcript');journal.append('fixture','test',dict(text='PRIVATE_NAVIGATION_BODY archive'))
    archive=TranscriptArchive(journal.root);sid=archive.seal('fixture')['segment']['handle']['segment_id']
    pc=preview_archive_navigation(archive,'fixture',[sid])
    def files():return {str(p):p.read_bytes() for root in (store.root,journal.root) for p in root.rglob('*') if p.is_file()}
    originals=files()
    setting(configuration_from_preview(pa));operator('SET_NEXT_REASONING_EFFORT(high,first-navigation)')
    input_turn('Legacy gate stays available')
    check('legacy gate blocks without spending next-turn choice',not packets and runtime.get_next_inference_plan_snapshot()['reasoning_effort']=='high')
    setting(configured(pa));send(pa,'Initial selected chain',effort='high')
    send(pa,'Continue without duplicate',linked=True)
    operator('SET_NEXT_REASONING_EFFORT(high,replace-navigation)')
    setting(configured(pb));send(pb,'Replace selected workspace',effort='high')
    send(pb,'Restore low on same selection',linked=True)
    setting(configured(pc));send(pc,'Replace with selected archive')
    off=json.loads(configured(pc));off['mode']='off';setting(json.dumps(off))
    send(None,'Remove while retaining choice')
    setting('{"mode":"off","responses_policy":"fresh_chain_on_change"}')
    send(None,'Clear unused selection',linked=True)
    setting(DEFAULT_CONFIG);send(None,'Return to legacy off',linked=True)
    check('source bytes survive replacement and removal',files()==originals)
    setting(configured(pa));send(pa,'Re-enable selected navigation')
    before=len(packets);setting(DEFAULT_CONFIG);operator('SET_NEXT_REASONING_EFFORT(high,removal-guard)')
    input_turn('Default off must not leave inherited card silently active')
    check('unacknowledged removal blocks before plan consumption',len(packets)==before and runtime.get_next_inference_plan_snapshot()['reasoning_effort']=='high')
    setting('{"mode":"off","responses_policy":"fresh_chain_on_change"}');send(None,'Explicit removal retry',effort='high')
    setting(configured(pa));store.create('PRIVATE_NAVIGATION_BODY changed','Source revision changes')
    originals=files();before=len(packets);input_turn('Stale source stops before changing chain')
    check('stale source never starts or broadens a chain',len(packets)==before and runtime.runtime_state['last_navigation_context']['reason']=='source_unavailable_or_changed')
    pa=preview_workspace_navigation(store,[a['id']]);pb=preview_workspace_navigation(store,[b['id']])
    setting(configured(pa));send(pa,'Explicit refreshed source')
    # Setting changes during assembly cannot replace the frozen current selection.
    original=runtime.build_base_system_prompt
    def change_setting(*args,**kwargs):
        runtime.CONTEXT_NAVIGATION=configured(pb)
        return original(*args,**kwargs)
    with patch.object(runtime,'build_base_system_prompt',side_effect=change_setting):send(pa,'Frozen selection during assembly',linked=True)
    send(pb,'Next turn observes new choice')
    old=runtime.RESPONSES_REASONING.snapshot();setting(configured(pc));provider_mode[0]='error';before=len(packets)
    input_turn('Failed replacement is uncertain')
    check('failed replacement retains old committed identity',len(packets)==before+1 and runtime.RESPONSES_REASONING.snapshot()['navigation_identity']==old['navigation_identity'] and runtime.RESPONSES_REASONING.snapshot()['completion_uncertain'])
    provider_mode[0]='success';setting('{"mode":"off","responses_policy":"fresh_chain_on_change"}');before=len(packets)
    input_turn('Changing selection cannot clear uncertainty')
    check('uncertain chain is never automatically reset or retried',len(packets)==before and runtime.RESPONSES_REASONING.snapshot()['status']=='blocked')
    operator('RESET_RESPONSES_SESSION()');send(None,'Explicit reset after failure')
    setting(configured(pc));provider_mode[0]='cancel';input_turn('Cancelled replacement')
    check('cancellation blocks late commit',runtime.RESPONSES_REASONING.snapshot()['completion_uncertain'] and runtime.RESPONSES_REASONING.snapshot()['navigation_identity']=='')
    provider_mode[0]='success';operator('RESET_RESPONSES_SESSION()');send(pc,'Explicit reset after cancellation')
    # Same control-plane authority still owns duplicate/conflicting operator input.
    request=append_bridge_request(Path.cwd(),'SET_NAVIGATION_CONTEXT('+configured(pa)+')',raw=True,client_id='responses-navigation')
    runtime.poll_external_inbox_messages();drain();journal_identity=runtime.get_mutation_admission_journal()
    record=journal_identity.reserve(request['text'],client_id=request['client_id'],request_id=request['request_id'])
    check('setting retains terminal duplicate protection',record['decision']=='duplicate_terminal')
    conflict=journal_identity.reserve('SET_NAVIGATION_CONTEXT('+DEFAULT_CONFIG+')',client_id=request['client_id'],request_id=request['request_id'])
    check('changed payload retains conflict protection',conflict['decision']=='request_conflict')
    check('original source bytes survive failure/cancel/retry',files()==originals)
    check('native guards never fired',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',check_count=len(checks),checks=checks,fake_requests=len(packets),
        wire_chain_links=[p.get('previous_response_id') for p in packets],real_api_calls=0,native_calls=0,
        scope='Guarded imported/CLI-configured runtime, real scheduler/command/request/accounting paths, simulated retained provider histories; no remote acceptance or main-loop endurance.')
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False;runtime.set_agent_running(False)
    worker.join(2);assert not worker.is_alive();assert not runtime.MODEL_IO.busy
Path('proof.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
'''


def run_smoke():
    harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+lifecycle.SETUP+SCENARIOS
    return harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
