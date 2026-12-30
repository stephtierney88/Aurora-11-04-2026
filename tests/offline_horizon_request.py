"""Real request assembly with fake full-history transports; no native/provider I/O."""
import json
import offline_horizon_extension as previous
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE


EXTRA = r'''
from types import SimpleNamespace
import aurora_horizon_context as context_service
import aurora_execution_evidence as transport_evidence
from aurora_context_accounting import format_accounting_details

check('request context compatibility defaults',runtime.HORIZON_CONTEXT=='legacy' and runtime.HORIZON_CONTEXT_ROWS==5 and runtime.HORIZON_CONTEXT_CHARS==8000)
run('SET_HORIZON_CONTEXT(full)')
state=runtime.build_registered_settings_runtime_state()
check('registered request setting readback',build_setting_readback('goals.horizon_context',state,runtime_active=True)['value']=='full')
run('SET_HORIZON_CONTEXT_ROWS(2); SET_HORIZON_CONTEXT_CHARS(4096)')
check('panel exposes request fields',runtime.build_control_panel_state_snapshot()['modes']['horizon_context']=='full')
run('SAVE_PERSONAL_DEFAULTS(); SET_HORIZON_CONTEXT(legacy); APPLY_PERSONAL_DEFAULTS()')
check('profiles restore independently selected request fields',runtime.HORIZON_CONTEXT=='full' and runtime.HORIZON_CONTEXT_ROWS==2 and runtime.HORIZON_CONTEXT_CHARS==4096)
with patch.object(runtime,'RUNTIME_SETTING_LOCKS',dict(runtime.RUNTIME_SETTING_LOCKS,execution=True)):
    run('SET_HORIZON_CONTEXT(legacy)',False)
check('execution lock keeps setting',runtime.HORIZON_CONTEXT=='full')
check('models cannot select request policy',__import__('unittest').TestCase().assertRaises(ValueError,lambda:runtime.set_horizon_context_command(['legacy'],False)) is None)
request=build_settings_transaction_request('apply',expected_version=build_settings_version(runtime.build_registered_settings_runtime_state()),changes=[{'key':'goals.horizon_context_rows','value':3},{'key':'goals.horizon_context_chars','value':8000}])
receipt=run(build_settings_transaction_command(request))['settings_transaction_receipts'][0]
check('transaction changes both projection limits',runtime.HORIZON_CONTEXT_ROWS==3 and runtime.HORIZON_CONTEXT_CHARS==8000)
rollback=build_settings_transaction_request('rollback',expected_version=receipt['after_version'],rollback_handle=receipt['rollback_handle']['handle_id'])
run(build_settings_transaction_command(rollback))
check('rollback restores prior limits',runtime.HORIZON_CONTEXT_ROWS==2 and runtime.HORIZON_CONTEXT_CHARS==4096)

run('SET_HIERARCHY_DISPATCH(advisory); SET_HORIZON_SYNC(preserve); SET_HORIZON_EXTENSION(enabled); SET_HORIZON_CONTEXT_ROWS(5); SET_HORIZON_CONTEXT_CHARS(8000); SET_CONTEXT_ACCOUNTING(request); SET_CARD_PROJECTION({"mode":"off"})')
run('UPDATE_PINNED_IMMEDIATE("BASE_SENTINEL312"); UPDATE_NOTES("UNRELATED_NOTE312"); UPDATE_PINNED_SHORT_TERM("SHORT_SENTINEL312")')
update(dict(kind='clear',horizon='near'));update(dict(kind='clear',horizon='extra_long'))
update(dict(kind='append',horizon='near',text='NEAR_SENTINEL312'))
update(dict(kind='append',horizon='extra_long',text='EXTRA_SENTINEL312'))
runtime.update_pinned_information()
original=copy.deepcopy(next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo'))
stored=extension();aliases={key:id(getattr(runtime.agent_state,key)) for key in runtime.HORIZON_FIELDS.values()}
packets=[];pinned_at_send=[]
def fake_full(packet,token):
    token.check()
    payload=packet['payload']
    assert packet['url']=='https://api.openai.com/v1/chat/completions'
    transport_evidence.instrumented()
    transport_evidence.attempt(payload,'chat_completions',runtime.AUTH_MODE)
    packets.append(copy.deepcopy(payload))
    pinned_at_send.append(copy.deepcopy(next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo')))
    body=dict(model='fixture312',usage={'prompt_tokens':1234,'completion_tokens':7,'total_tokens':1241},choices=[{'message':{'content':'Synthetic312 observation complete.'}}])
    transport_evidence.response(status=200,body=body)
    return SimpleNamespace(status_code=200,json=lambda:body),runtime.AUTH_MODE,'guarded fake transport'
runtime.perform_model_http_request=fake_full
runtime.maybe_build_episodic_planning_context=lambda *a,**k:dict(used=False,reason='guarded fixture')
runtime.set_agent_running(True)
runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
runtime.INCLUDE_AGENT_STATE_SNAPSHOT=True
runtime.AUTO_DYNAMIC_INFERENCE_ENABLED=False
runtime.REVIEW_TURN_INTERVAL=runtime.CRITIQUE_TURN_INTERVAL=0
runtime.DEFAULT_SERVICE_TIER='regular'
runtime.MODEL_TRANSPORT='chat_completions';runtime.AUTH_MODE='api_key'
def turn():
    result=runtime.send_prompt_to_chatgpt('Inspect the synthetic horizon fixture. Do not execute actions.')
    check('actual request returns fake full-history response',bool(result),dict(status=runtime.runtime_state.get('last_model_turn_status'),horizon=runtime.runtime_state.get('last_horizon_context'),feedback=runtime.runtime_state.get('feedback'),response=runtime.runtime_state.get('last_response_summary')))
    return packets[-1]
def text(packet):return '\n'.join(str(row.get('content','')) for row in packet['messages'])
def fresh_pinned():runtime.update_pinned_information()
packet=turn();audit=copy.deepcopy(runtime.runtime_state['last_horizon_context'])
check('native base and extension appear once in request',all(text(packet).count(word)==1 for word in ('BASE_SENTINEL312','NEAR_SENTINEL312','EXTRA_SENTINEL312')))
check('unrelated generated memory remains present','UNRELATED_NOTE312' in text(packet))
check('request audit shows proven removal',audit['assembled'] and audit['pinned_projections'][0]['removed_chars']>0)
check('request projection leaves original PinnedInfo complete at submission',pinned_at_send[-1]['content']==original['content'])
check('normal post-response refresh retains stored horizons','BASE_SENTINEL312' in next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo')['content']['text'])
check('context source stays separate from stored metadata',extension()==stored and aliases=={key:id(getattr(runtime.agent_state,key)) for key in runtime.HORIZON_FIELDS.values()})
accounting=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']
check('whole assembled and wire include one horizon component',accounting['assembled']['components']['horizon_context']['messages']==1 and accounting['wire']['components']['horizon_context']['messages']==1)
check('whole accounting keeps exact source',accounting['assembled']['horizon_context']['source_version']==audit['source_version'])
check('accounting inspector explains omission and source','HORIZON CONTEXT' in format_accounting_details({'latest':accounting}))
check('prompt material viewer retains selected horizon text','NEAR_SENTINEL312' in runtime.runtime_state['last_prompt_materials']['sections']['memory']['text'])

runtime.INCLUDE_AGENT_STATE_SNAPSHOT=False
fresh_pinned();packet=turn()
check('snapshot off does not disable explicitly selected horizon component',text(packet).count('BASE_SENTINEL312')==1)
runtime.INCLUDE_AGENT_STATE_SNAPSHOT=True
run('SET_HORIZON_CONTEXT(collapsed); SET_HORIZON_CONTEXT_ROWS(1)');fresh_pinned();packet=turn()
check('collapsed request reports exact shared bucket omissions','SHORT_SENTINEL312' not in text(packet) and runtime.runtime_state['last_horizon_context']['omitted_by_cap']['short']==1)
run('SET_HORIZON_EXTENSION(off)');fresh_pinned();packet=turn()
check('disabled extension leaves base quota intact','NEAR_SENTINEL312' not in text(packet) and text(packet).count('SHORT_SENTINEL312')==1)
run('SET_HORIZON_CONTEXT_CHARS(512)');fresh_pinned();packet=turn()
check('tiny request budget explicitly omits without legacy leak','BASE_SENTINEL312' not in text(packet) and runtime.runtime_state['last_horizon_context']['omitted_count']>0)
check('budgeting never evicts stored plans',runtime.agent_state.pinned_immediate_actions==['BASE_SENTINEL312'])
run('SET_HORIZON_CONTEXT(legacy)');fresh_pinned();packet=turn()
check('legacy restores both original horizon sources',text(packet).count('BASE_SENTINEL312')==2 and 'Horizon memory (reference data' not in text(packet))

run('SET_HORIZON_CONTEXT(full); SET_HORIZON_CONTEXT_ROWS(5); SET_HORIZON_CONTEXT_CHARS(8000); SET_HORIZON_EXTENSION(enabled)')
fresh_pinned();pinned=next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo');pinned.pop('horizon_span');before=len(packets)
check('unproven old PinnedInfo rejects without sending',runtime.send_prompt_to_chatgpt('Unproven fixture') is None and len(packets)==before and runtime.runtime_state['last_horizon_context']['status']=='rejected')
fresh_pinned();pinned=next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo');pinned['content']['text']+='EDITED312'
check('edited generated text rejects without heuristic removal',runtime.send_prompt_to_chatgpt('Edited fixture') is None and len(packets)==before)
fresh_pinned();runtime.MODEL_TRANSPORT='responses';runtime.AUTH_MODE='api_key'
check('retained Responses gate rejects before submission',runtime.send_prompt_to_chatgpt('Retained route fixture') is None and len(packets)==before)
check('late route change cannot submit selected context',__import__('unittest').TestCase().assertRaises(runtime.ResponsesReasoningError,lambda:runtime.post_openai_turn_request({},current_messages=[],horizon_context_enabled=True)) is None)
runtime.AUTH_MODE='openai_chatgpt';fresh_pinned();packet=turn()
check('subscription full-history route retains selected component',text(packet).count('BASE_SENTINEL312')==1)
runtime.AUTH_MODE='api_key';runtime.MODEL_TRANSPORT='chat_completions'
calls=[]
def cancelled(*a,**k):raise WorkCancelled('synthetic request cancelled312')
with patch.object(context_service,'prepare_horizon_request',side_effect=cancelled):
    result=runtime.send_prompt_to_chatgpt('Cancelled fixture')
check('cancelled preparation never submits',len(packets)==before+1)
runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
runtime.set_agent_running(False)
check('guards stay unused and owned model channel idle',not runtime.MODEL_IO.busy and not Path('forbidden-native-input.txt').exists())
'''


def run_smoke():
    scenarios=previous.SCENARIOS.replace("Path('proof.json').write_text",EXTRA+"\nPath('proof.json').write_text")
    scenarios=scenarios.replace('guarded imported runtime, actual command/model/settings/profile/inbox/save/load paths; no real-main restart or GUI',
        'guarded imported runtime and actual request assembly/accounting with fake full-history transports; no real provider, native input, GUI or main restart')
    harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    return harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
