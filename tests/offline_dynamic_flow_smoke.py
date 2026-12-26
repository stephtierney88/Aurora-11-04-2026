"""Production scheduler/model worker with guarded fake provider; no native calls."""
import json
import offline_continuation_smoke as continuation


SCENARIOS = r'''
    from aurora_dynamic_flow import dynamic_preset_changes
    from aurora_settings_transactions import build_settings_transaction_request, build_settings_transaction_command
    from aurora_settings_registry import build_settings_version
    operator('SET_LIVE_MODE(off)')
    operator('CANCEL_ACTIVE_WORK()')
    state = runtime.build_control_panel_state_snapshot()
    request = build_settings_transaction_request('apply', expected_version=build_settings_version(state), changes=dynamic_preset_changes())
    check('dynamic preset through shared transaction', operator(build_settings_transaction_command(request))['success'])
    check('preset never enables inference', not runtime.SEND_TO_MODEL)
    # Use controller monotonic time, without real sleeps or native captures.
    runtime.TASK_CONTINUATION = TaskContinuation(clock=lambda: clock[0])
    runtime.TURN_SCHEDULER_MIN_GAP_SECONDS = 0
    runtime.runtime_state.update(last_screenshot_path='', last_screenshot_timestamp='', last_capture_frame={},
        turn_scheduler_pending_command_result=False)
    runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = True
    provider_mode[0] = 'normal'
    reply[0] = 'I am considering the objective; no executable commands.'
    captured_packets = []
    saved_provider = runtime.perform_model_http_request
    def watch_provider(packet, token):
        captured_packets.append(packet['payload'])
        return saved_provider(packet, token)
    runtime.perform_model_http_request = watch_provider
    check('dynamic initial operator turn', input_turn('DYNAMIC_OBJECTIVE_85: Inspect the fixture then report done.'))
    first = runtime.TASK_CONTINUATION.snapshot()
    check('preset limits latch together', first['max_turns']==120 and first['max_seconds']==900 and first['max_commands']==256)
    check('operator retention and recovery latch', first['objective_mode']=='operator' and first['quiet_recovery']=='once')
    count = len(calls)
    check('no immediate recovery spin', not runtime.maybe_run_due_inference_turn())
    clock[0] += 5
    ticket = runtime.evaluate_turn_scheduler()['quiet_ticket']
    check('inspection does not spend recovery', not runtime.TASK_CONTINUATION.snapshot()['quiet_recovery_status']['used'])
    check('quiet wake dispatches', runtime.maybe_run_due_inference_turn())
    check('exactly one extra request with same task', len(calls)==count+1 and runtime.TASK_CONTINUATION.snapshot()['task_id']==first['task_id'])
    check('text-only controller wake', calls[-1]['wake']=='quiet_recovery' and not calls[-1]['image_attached'])
    messages = captured_packets[-1]['messages']
    check('original objective retained', 'DYNAMIC_OBJECTIVE_85' in json.dumps(messages))
    check('recovery is controller context not operator permission', any(m.get('role')=='system' and 'single quiet recheck' in str(m.get('content')) for m in messages))
    check('spent recovery exposes operator attention', runtime.evaluate_turn_scheduler()['state']=='quiet_needs_operator')
    clock[0] += 30
    check('no second automatic recovery', not runtime.maybe_run_due_inference_turn() and len(calls)==count+1)
    check('stale ticket wrapper performs no request', runtime.send_prompt_to_chatgpt('stale', quiet_ticket=ticket, wake_reason='quiet_recovery') is None and len(calls)==count+1)
    check('stale rejection did not stop task', runtime.TASK_CONTINUATION.snapshot()['status']=='running')

    for outcome in ('done', 'wait', 'approval', 'error'):
        operator('CANCEL_ACTIVE_WORK()')
        input_turn('Outcome boundary fixture '+outcome)
        identity = runtime.TASK_CONTINUATION.snapshot()['task_id']
        check('declare '+outcome, operator('REPORT_TASK_OUTCOME('+identity+','+outcome+',fixture)')['success'])
        clock[0] += 6
        check('outcome blocks quiet recovery '+outcome, not runtime.maybe_run_due_inference_turn())

    input_turn('Pause and replacement race fixture')
    clock[0] += 5
    ticket = runtime.evaluate_turn_scheduler()['quiet_ticket']
    count = len(calls)
    runtime.SEND_TO_MODEL = False
    check('paused ticket rejected inside model wrapper', runtime.send_prompt_to_chatgpt('paused', quiet_ticket=ticket) is None and len(calls)==count)
    runtime.SEND_TO_MODEL = True
    waiting = threading.Event()
    saved_service = runtime.service_runtime_control_during_model_wait
    runtime.service_runtime_control_during_model_wait = lambda: waiting.set()
    quiet_waiter = threading.Thread(target=lambda: runtime.send_prompt_to_chatgpt('waiting quiet', quiet_ticket=ticket), name='quiet-lock-race-fixture')
    try:
        with runtime.MODEL_TURN_LOCK:
            quiet_waiter.start()
            check('quiet request waits for model lock', waiting.wait(2))
            operator('SET_TASK_QUIET_RECOVERY(off)')
    finally:
        quiet_waiter.join(timeout=3)
        runtime.service_runtime_control_during_model_wait = saved_service
    check('disabled while waiting cannot dispatch and owned waiter stops', not quiet_waiter.is_alive() and len(calls)==count)
    check('off also gates atomic task admission', not runtime.reserve_task_continuation_for_turn(quiet_ticket=ticket))
    check('off gates already latched recovery', 'quiet_recovery' not in runtime.evaluate_turn_scheduler()['reasons'])
    operator('SET_TASK_QUIET_RECOVERY(once)')
    operator('CANCEL_ACTIVE_WORK()')
    input_turn('Replacement task')
    replacement = runtime.TASK_CONTINUATION.snapshot()['task_id']
    clock[0] += 5
    count = len(calls)
    check('replacement rejects old ticket', runtime.send_prompt_to_chatgpt('old', quiet_ticket=ticket) is None and len(calls)==count)
    check('replacement unchanged by rejection', runtime.TASK_CONTINUATION.snapshot()['task_id']==replacement and runtime.TASK_CONTINUATION.snapshot()['status']=='running')
    reply[0] = 'Executed Commands:\nSHOW_TASK_STATUS()'
    check('quiet recovery may use reviewed readback', runtime.maybe_run_due_inference_turn())
    drain()
    reply[0] = 'Readback understood.'
    check('normal readback continuation still works after recovery', runtime.maybe_run_due_inference_turn())
    drain()
    check('last wake is reviewed readback', calls[-1]['wake']=='command_readback')
    operator('CANCEL_ACTIVE_WORK()')
    input_turn('Failure boundary fixture')
    clock[0] += 5
    provider_mode[0] = 'error'
    runtime.maybe_run_due_inference_turn()
    count = len(calls)
    clock[0] += 10
    check('failed quiet request stops without automatic resend', not runtime.maybe_run_due_inference_turn() and len(calls)==count
        and runtime.TASK_CONTINUATION.snapshot()['status']=='stopped')
    provider_mode[0] = 'normal'
    check('old heartbeat remains selectable', operator('SET_TURN_HEARTBEAT_SECONDS(10); SET_CAPTURE_MODE(heartbeat)')['success'])
    operator('SET_LIVE_MODE(off)')
'''


def run_smoke():
    marker = '    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    assert continuation.SCENARIOS.count(marker) == 1
    fixture = continuation.SCENARIOS.replace(marker, SCENARIOS + '\n' + marker)
    continuation.harness.FIXTURE = (continuation.CONTRACT_IMPORT_GUARD +
        continuation.CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + fixture)
    return continuation.harness.run_smoke()


if __name__ == '__main__':
    print(json.dumps(run_smoke(), indent=2))
