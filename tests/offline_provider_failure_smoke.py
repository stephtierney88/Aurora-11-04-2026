"""Structured failure -> worker-facing runtime -> task/inspector, with no retry."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=continuation.SCENARIOS.split('proof = {}',1)[0]+r'''
from aurora_chatgpt_auth import ChatGPTAuthError
from aurora_provider_failures import provider_failure
from aurora_execution_projection import inspection_snapshot
mode=['overload']
payload_models=[]
def failing_provider(packet,token):
    token.check()
    payload_models.append(packet['payload']['model'])
    if mode[0]=='unclassified':
        raise ChatGPTAuthError('Text says server_is_overloaded but carries no structured evidence.')
    if mode[0] in {'api_overload','api_spoof'}:
        code='server_is_overloaded' if mode[0]=='api_overload' else None
        return SimpleNamespace(status_code=503,text='PRIVATE_PROVIDER_BODY',json=lambda:dict(error=dict(code=code,message='server_is_overloaded PRIVATE_PROVIDER_BODY'))),'api_key','guarded fixture'
    if mode[0]=='success':return provider(packet,token)
    code='invalid_api_key' if mode[0]=='auth' else 'rate_limit_exceeded' if mode[0]=='quota' else 'server_is_overloaded'
    failure=provider_failure(code=code,transport='chatgpt_subscription',stage='inference',boundary='response.failed',
                             http_status=200,partial_output_observed=mode[0]=='partial')
    raise ChatGPTAuthError('Fixture classified failure; no body.',failure=failure)

runtime.perform_model_http_request=failing_provider
try:
    runtime.init_prompt=unique_init
    runtime.initiate_and_handoff()
    operator('SET_INIT_DELIVERY(system_once); SET_TASK_CONTINUATION(bounded); SET_TASK_MAX_MODEL_TURNS(8); SET_TASK_MAX_SECONDS(120)')
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    previous_request=''
    snapshots=[]
    for selected in ('overload','partial','auth','quota','unclassified','api_overload','api_spoof'):
        mode[0]=selected
        before=len(payload_models)
        input_turn('Synthetic failure scenario '+selected)
        state=runtime.TASK_CONTINUATION.snapshot(include_progress=True)
        last=state['accounting']['last_request']
        failure=last.get('provider_failure',{})
        check('one attempt, stopped task, no automatic retry: '+selected,len(payload_models)==before+1 and state['status']=='stopped' and not runtime.maybe_run_due_inference_turn())
        check('failed usage stays charged and unknown: '+selected,state['accounting']['requests_started']==1 and
              state['accounting']['request_failures']==1 and state['accounting']['usage']['total_tokens']['unknown_requests']==1)
        expected=selected in {'overload','api_overload'}
        check('only exact complete overload has candidate evidence: '+selected,bool(failure.get('overload_candidate'))==expected and not failure.get('automatic_retry'))
        check('failure belongs to this exact request: '+selected,last['inference_request_id']!=previous_request and
              state['progress']['requests'][-1]['inference_request_id']==last['inference_request_id'])
        previous_request=last['inference_request_id']
        view=inspection_snapshot(dict(continuation=dict(mode='bounded',active_task=state)))
        check('inspector preserves bounded classification: '+selected,view['collections']['requests'][-1].get('provider_failure',{})==failure)
        check('failed output admits no command batches: '+selected,not state['progress']['commands'])
        check('provider body does not enter diagnostic ledger: '+selected,'PRIVATE_PROVIDER_BODY' not in json.dumps(state))
        snapshots.append(dict(mode=selected,failure=failure,request_id=last['inference_request_id']))
    # Preserve existing one-turn semantics, without silently installing a retry plan.
    mode[0]='overload'
    runtime.RUNTIME_SETTING_LOCKS['models']=False
    runtime.RUNTIME_SETTING_LOCKS['reasoning']=False
    plan=operator('SET_NEXT_INFERENCE(model=gpt-6-astra; reasoning=medium)')
    check('one-turn fixture plan admitted',plan['success'])
    input_turn('Fail the one-turn selection once.')
    check('failure records the selected one-turn model',payload_models[-1]=='gpt-6-astra')
    mode[0]='success'
    input_turn('Explicit new operator request uses normal defaults.')
    check('existing restoration survives without hidden retry',payload_models[-1]=='gpt-6.1-sol')
    check('all native/network guards remained closed',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',checks=checks,failures=snapshots,fake_provider_requests=len(payload_models),
               real_api_calls=0,native_input_calls=0,real_capture_calls=0,
               limits='Default-off classified failure regression; opt-in recovery is qualified separately.')
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
    runtime.set_agent_running(False)
    worker.join(2)
    assert not worker.is_alive(),'Owned command worker did not stop'
    assert not runtime.MODEL_IO.busy,'Owned model I/O worker did not stop'
Path('proof.json').write_text(json.dumps(dict(proof,owned_threads_stopped=True),indent=2),encoding='utf-8')
'''


def run_smoke():
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+SCENARIOS
    return continuation.harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
