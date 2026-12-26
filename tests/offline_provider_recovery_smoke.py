"""Production model/command/scheduler recovery with fake HTTP and synthetic frames."""
import json
import offline_continuation_smoke as continuation

SCENARIOS = continuation.SCENARIOS.split('proof = {}', 1)[0] + r'''
from PIL import Image
from aurora_capture_provenance import CaptureService
from aurora_execution_projection import inspection_snapshot, inspection_detail

runtime.AUTH_MODE='api_key'
runtime.READBACK_SCOPE='reviewed'
runtime.CAPTURE_PROVENANCE_POLICY=runtime.CAPTURE_GEOMETRY_POLICY='verified'
runtime.DEMAND_CAPTURE_ENABLED=True
runtime.runtime_state['demand_capture_enabled']=True
runtime.CAPTURE_SERVICE=CaptureService(epoch=lambda:1000+clock[0],monotonic=lambda:clock[0])
mode=['overload']; packets=[]

def recovery_provider(packet,token):
    token.check()
    packets.append(packet['payload'])
    if mode[0]=='overload':
        if packet['auth']['mode']=='openai_chatgpt':
            from aurora_chatgpt_auth import ChatGPTAuthError
            from aurora_provider_failures import provider_failure
            raise ChatGPTAuthError('Synthetic subscription overload',failure=provider_failure(code='server_is_overloaded',
                transport='chatgpt_subscription',stage='inference',boundary='response.failed',http_status=200,partial_output_observed=False))
        return SimpleNamespace(status_code=503,json=lambda:dict(error=dict(code='server_is_overloaded'))),'api_key','fixture'
    return provider(packet,token)
runtime.perform_model_http_request=recovery_provider

def frame(pid=8, publish=True):
    stamp=runtime.CAPTURE_SERVICE.begin('synthetic_fixture')
    assert stamp is not None
    stamp=runtime.CAPTURE_SERVICE.finish(stamp)
    path=str(Path('synthetic-'+stamp.frame_id+'.png').resolve())
    Image.new('RGB',(32,24),'navy').save(path)
    geo=SimpleNamespace(to_dict=lambda:dict(status='bracketed',target=dict(kind='foreground_client',hwnd=4,pid=pid),
        image_to_desktop=dict(scale_x=1,scale_y=1,offset_x=0,offset_y=0),image_size=[32,24],acquired_size=[32,24]))
    assert runtime.CAPTURE_SERVICE.publish(stamp,path=path,timestamp='2026-11-09 00:00:00',capture_hash='fixture',counter=stamp.sequence,geometry=geo)
    value=runtime.CAPTURE_SERVICE.snapshot()['latest']
    if publish:
        runtime.register_turn_scheduler_capture(path,value['timestamp'],capture_hash='fixture',capture_frame=value)
    return value

def new_visual(label, **limits):
    operator('CANCEL_ACTIVE_WORK()')
    runtime.TASK_CONTINUATION=TaskContinuation(clock=lambda:clock[0])
    runtime.TASK_PROVIDER_RECOVERY='overload_once'
    runtime.TASK_MAX_MODEL_TURNS=limits.get('turns',8)
    runtime.TASK_MAX_SECONDS=120
    runtime.TASK_MAX_REPORTED_TOKENS=limits.get('tokens',0)
    runtime.TASK_UNKNOWN_USAGE_POLICY=limits.get('usage','continue')
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    mode[0]='overload'
    old=frame()
    input_turn(label)
    return old,runtime.TASK_CONTINUATION.provider_recovery_status()

def ready_visual():
    clock[0]+=5
    check('recovery requests a new frame only after backoff',runtime.evaluate_turn_scheduler()['state']=='provider_recovery_waiting_capture')
    pending=runtime.CAPTURE_SERVICE.snapshot()['pending']
    check('capture has one attempt and ten-second timeout',pending['max_attempts']==1 and pending['timeout_seconds']==10)
    value=frame()
    check('new owned observation makes recovery ready',runtime.evaluate_turn_scheduler().get('provider_ticket') is not None)
    return value

proof={}
try:
    runtime.init_prompt=unique_init; runtime.initiate_and_handoff()
    check('registered opt-in command',operator('SET_TASK_CONTINUATION(bounded); SET_TASK_PROVIDER_RECOVERY(overload_once); SET_TASK_OBJECTIVE_MODE(operator)')['success'])
    denied=runtime.execute_registered_setting_command('SET_TASK_PROVIDER_RECOVERY',['overload_once'],is_user=False)
    check('model cannot grant itself recovery',not denied['success'])
    old,status=new_visual('RECOVERY_OBJECTIVE: inspect synthetic fixture')
    check('failed request arms bounded waiting',status['state']=='waiting' and runtime.TASK_CONTINUATION.snapshot()['status']=='running')
    check('failed attempt charged unknown',runtime.TASK_CONTINUATION.budget_snapshot()['unknown_usage_requests']==1)
    count=len(packets)
    runtime.TURN_SCHEDULER_HEARTBEAT_SECONDS=1
    check('heartbeat cannot bypass overload wait',not runtime.maybe_run_due_inference_turn() and len(packets)==count)
    runtime.TURN_SCHEDULER_HEARTBEAT_SECONDS=0
    fresh=ready_visual(); mode[0]='success'
    check('recovery uses normal worker and new request',runtime.maybe_run_due_inference_turn() and len(packets)==count+1)
    task=runtime.TASK_CONTINUATION.snapshot(include_progress=True)
    check('same task and charged second turn',task['task_id']==status['ticket']['task_id'] and task['turns']==2)
    check('new frame not old one',task['accounting']['last_request']['frame_id']==fresh['provenance']['frame_id']!=old['provenance']['frame_id'])
    check('objective preserved', 'RECOVERY_OBJECTIVE' in json.dumps(packets[-1]))
    view=inspection_snapshot(dict(continuation=dict(mode='bounded',active_task=task)))
    row=view['collections']['requests'][-1]
    check('inspector links failure to recovered request',row['recovery_from_request_id']==status['ticket']['failed_request_id'] and
        inspection_detail(view,'requests',row['inference_request_id'])['linked_records']['recovery_from_request']['phase']=='failed')
    check('single recovery completed',task['provider_recovery_status']['state']=='completed')
    check('no commands invented or replayed',not task['progress']['commands'])

    runtime.AUTH_MODE='openai_chatgpt'
    old,status=new_visual('Subscription recovery')
    check('subscription structured error arms same controller',status['state']=='waiting')
    ready_visual(); mode[0]='success'; count=len(packets)
    check('subscription recovery stays on configured route',runtime.maybe_run_due_inference_turn() and len(packets)==count+1 and runtime.AUTH_MODE=='openai_chatgpt')
    runtime.AUTH_MODE='api_key'

    # Preserve the failed one-turn selection; a queued subsequent override is not consumed.
    operator('CANCEL_ACTIVE_WORK()')
    runtime.RUNTIME_SETTING_LOCKS['models']=runtime.RUNTIME_SETTING_LOCKS['reasoning']=False
    check('Astra one-turn plan accepted',operator('SET_NEXT_INFERENCE(model=gpt-6-astra; reasoning=medium)')['success'])
    old,status=new_visual('One-turn model recovery')
    check('failed turn chose Astra',packets[-1]['model']=='gpt-6-astra' and packets[-1]['reasoning_effort']=='medium')
    fresh=ready_visual(); mode[0]='success'
    runtime.maybe_run_due_inference_turn()
    check('recovery preserves Astra and effort',packets[-1]['model']=='gpt-6-astra' and packets[-1]['reasoning_effort']=='medium')
    input_turn('Explicit subsequent normal turn')
    check('normal next turn restores primary',packets[-1]['model']=='gpt-6.1-sol')

    old,status=new_visual('Preserve later queued plan'); ready_visual(); mode[0]='success'
    check('new operator override queues separately',operator('SET_NEXT_INFERENCE(model=gpt-6-astra; reasoning=high)')['success'])
    runtime.maybe_run_due_inference_turn()
    check('queued new override does not replace frozen failed selection',packets[-1]['model']=='gpt-6.1-sol')
    input_turn('Use queued override on next normal turn')
    check('recovery did not consume later override',packets[-1]['model']=='gpt-6-astra' and packets[-1]['reasoning_effort']=='high')

    old,status=new_visual('Model lock race'); ready_visual(); count=len(packets)
    waiting=threading.Event(); saved_service=runtime.service_runtime_control_during_model_wait
    runtime.service_runtime_control_during_model_wait=lambda:waiting.set()
    waiter=threading.Thread(target=lambda:runtime.send_prompt_to_chatgpt('stale wake',provider_ticket=status['ticket']),name='owned-recovery-lock-race')
    try:
        with runtime.MODEL_TURN_LOCK:
            waiter.start(); check('recovery waits for model lock',waiting.wait(2))
            operator('SET_TASK_PROVIDER_RECOVERY(off)')
    finally:
        waiter.join(3); runtime.service_runtime_control_during_model_wait=saved_service
    check('off wins lock race without provider call',not waiter.is_alive() and len(packets)==count)

    old,status=new_visual('Final preparation race'); ready_visual(); count=len(packets)
    original_encoder=runtime.encode_image_to_base64
    def invalidate_during_encode(*args,**kwargs):
        value=original_encoder(*args,**kwargs)
        runtime.MODEL_WORK.cancel('fixture cancellation during preparation')
        return value
    runtime.encode_image_to_base64=invalidate_during_encode
    try:runtime.maybe_run_due_inference_turn()
    finally:runtime.encode_image_to_base64=original_encoder
    check('cancel during preparation blocks provider dispatch',len(packets)==count and runtime.TASK_CONTINUATION.snapshot()['status']=='stopped')

    old,status=new_visual('Capture generation race'); count=len(packets); clock[0]+=5
    runtime.evaluate_turn_scheduler()
    runtime.CAPTURE_SERVICE.request('unrelated newer request',0,timeout_seconds=2,max_attempts=1)
    newer=runtime.CAPTURE_SERVICE.snapshot()['pending']['generation']
    check('new capture owner stops recovery without cancelling new owner',not runtime.maybe_run_due_inference_turn() and len(packets)==count
        and runtime.CAPTURE_SERVICE.snapshot()['pending']['generation']==newer)

    for action in ('cancel','pause','off','model_generation','command_generation','auth','steer','input'):
        old,status=new_visual('Gate '+action); count=len(packets)
        if action=='cancel':operator('CANCEL_ACTIVE_WORK()')
        elif action=='pause':operator('SET_LIVE_MODE(off)')
        elif action=='off':operator('SET_TASK_PROVIDER_RECOVERY(off)')
        elif action=='model_generation':runtime.MODEL_WORK.cancel('fixture generation')
        elif action=='command_generation':runtime.COMMAND_WORK.cancel('fixture generation')
        elif action=='auth':runtime.AUTH_MODE='auto'
        elif action=='steer':
            ctx=runtime.TASK_CONTINUATION.inspect_context(status['ticket']['task_id'])
            runtime.TASK_CONTINUATION.steer(status['ticket']['task_id'],ctx['context']['context_version'],'Changed objective')
        else:runtime.get_input_queue_store().put('Operator supersedes recovery')
        clock[0]+=5
        if action=='input':
            mode[0]='success'; runtime.maybe_run_due_inference_turn()
            check('new input creates replacement without hidden retry',len(packets)==count+1 and runtime.TASK_CONTINUATION.snapshot()['task_id']!=status['ticket']['task_id'])
        else:
            runtime.maybe_run_due_inference_turn()
            check('gate stops recovery '+action,len(packets)==count)
        runtime.AUTH_MODE='api_key'

    for limits in (dict(turns=1),dict(tokens=50,usage='stop')):
        old,status=new_visual('Budget gate',**limits)
        check('budget prevents recovery ticket',not status['used'] and runtime.TASK_CONTINUATION.snapshot()['status']=='stopped')

    for gate in ('demand_off','legacy_capture','timeout'):
        old,status=new_visual('Gate '+gate); count=len(packets)
        if gate=='demand_off':runtime.runtime_state['demand_capture_enabled']=False
        elif gate=='legacy_capture':runtime.CAPTURE_PROVENANCE_POLICY='legacy'
        else:clock[0]+=121
        clock[0]+=5
        check('observation gate stops '+gate,not runtime.maybe_run_due_inference_turn() and len(packets)==count)
        runtime.runtime_state['demand_capture_enabled']=True; runtime.CAPTURE_PROVENANCE_POLICY='verified'

    old,status=new_visual('Capture timeout'); count=len(packets); clock[0]+=5
    runtime.evaluate_turn_scheduler(); clock[0]+=11
    check('capture timeout never submits old pixels',not runtime.maybe_run_due_inference_turn() and len(packets)==count and runtime.TASK_CONTINUATION.snapshot()['status']=='stopped')
    old,status=new_visual('Wrong window'); count=len(packets); clock[0]+=5
    runtime.evaluate_turn_scheduler(); frame(pid=99)
    check('wrong target is not accepted',not runtime.maybe_run_due_inference_turn() and len(packets)==count)
    clock[0]+=16
    check('wrong target wait is bounded',not runtime.maybe_run_due_inference_turn() and runtime.TASK_CONTINUATION.snapshot()['status']=='stopped')

    old,status=new_visual('Second overload'); ready_visual(); count=len(packets)
    runtime.maybe_run_due_inference_turn(); clock[0]+=30
    check('second overload stops with no third request',len(packets)==count+1 and not runtime.maybe_run_due_inference_turn() and runtime.TASK_CONTINUATION.snapshot()['status']=='stopped')

    old,status=new_visual('Late response race'); ready_visual(); mode[0]='success'; provider_mode[0]='late'
    reply[0]='Executed Commands:\nUPDATE_CONTEXT(MUST_NOT_APPLY_RECOVERY_LATE)'
    runtime.maybe_run_due_inference_turn(); drain()
    check('late recovered response cannot admit commands',not any('MUST_NOT_APPLY_RECOVERY_LATE' in str(row.get('action','')) for row in recent)
        and runtime.TASK_CONTINUATION.snapshot()['stop_reason']=='time_limit')
    provider_mode[0]='normal'; reply[0]='Ready.'

    # Text-only recovery is explicit: reviewed command readbacks, never arbitrary empty wakes.
    operator('CANCEL_ACTIVE_WORK()')
    runtime.runtime_state.update(last_capture_frame={},last_screenshot_path='',last_screenshot_timestamp='',turn_scheduler_pending_command_result=False)
    runtime.READBACK_SCOPE='reviewed'; runtime.READBACK_WAKE_ENABLED=True
    mode[0]='success'; reply[0]='Executed Commands:\nSHOW_TASK_STATUS()'
    input_turn('Read back status once')
    mode[0]='overload'; runtime.maybe_run_due_inference_turn()
    status=runtime.TASK_CONTINUATION.provider_recovery_status()
    check('reviewed readback has explicit recovery lane',status['observation']=='readback' and status['state']=='waiting')
    clock[0]+=5; mode[0]='success'; reply[0]='Readback understood.'
    check('readback recovery dispatches without capture',runtime.maybe_run_due_inference_turn())
    check('readback evidence retained in recovery context','Command execution readbacks' in json.dumps(packets[-1]) and not runtime.TASK_CONTINUATION.snapshot()['accounting']['last_request']['frame_id'])

    check('native and network guards never fired',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',checks=checks,fake_requests=len(packets),real_api_calls=0,native_input_calls=0,real_capture_calls=0,
               limits='Guarded production scheduling with synthetic frames/provider; no live overload or native target/DPI qualification.')
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
    runtime.set_agent_running(False); worker.join(2)
    assert not worker.is_alive() and not runtime.MODEL_IO.busy
Path('proof.json').write_text(json.dumps(dict(proof,owned_threads_stopped=True),indent=2),encoding='utf-8')
'''


def run_smoke():
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+SCENARIOS
    return continuation.harness.run_smoke()


if __name__=='__main__':
    print(json.dumps(run_smoke(),indent=2))
