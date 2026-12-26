"""Archive support via real registered controls; two guarded startup modes."""
import json
import offline_recovery_archive_smoke as archive


SCENARIOS=r'''
    from aurora_settings_transactions import build_settings_transaction_request, build_settings_transaction_command
    store=runtime.INPUT_RECOVERY
    status=runtime.get_input_recovery_readiness()['archive_support']
    check('startup support follows explicit fixture environment',
          status['startup_mode']==EXPECTED_SUPPORT and status['effective_mode']==EXPECTED_SUPPORT
          and status['startup_source']=='AURORA_INPUT_RECOVERY_ARCHIVES'
          and store.allow_archives==(EXPECTED_SUPPORT=='verified'))
    run('SET_INPUT_RECOVERY_ARCHIVES()',user=False)
    run('SET_INPUT_RECOVERY_ARCHIVES(unknown)',False)
    target='verified' if runtime.INPUT_RECOVERY_ARCHIVES=='off' else 'off'
    command='SET_INPUT_RECOVERY_ARCHIVES('+target+')'
    run(command,False,user=False)
    run('LOCK_SETTING(execution)');run(command,False);run('UNLOCK_SETTING(execution)')
    runtime.SEND_TO_MODEL=True
    try:run(command,False)
    finally:runtime.SEND_TO_MODEL=False
    with runtime.MODEL_WORK.scope():run(command,False)
    send('queued blocks support changes')
    run(command,False)
    queued=rows()[-1];run(act('CANCEL_QUEUED_INPUT',queued))
    before=store.path.read_bytes();epoch=store.epoch;lease=store.lease
    changed=run(command)['setting_results'][0]
    check('shared setting receipt reports values and versions',
          changed['before_value']==EXPECTED_SUPPORT and changed['value']==target
          and changed['before_version']!=changed['after_version'])
    check('support toggle preserves original state and ownership',
          store.path.read_bytes()==before and store.epoch==epoch and store.lease is lease)
    state=runtime.build_control_panel_state_snapshot()
    check('panel and registry expose same effective support',
          state['modes']['input_recovery_archives']==target
          and runtime.build_registered_settings_runtime_state()['modes']['input_recovery_archives']==target)
    run('SET_INPUT_RECOVERY_ARCHIVES(off)')
    version=run('SET_INPUT_RECOVERY_ARCHIVES()')['setting_results'][0]['after_version']
    for operation in ('preview','apply'):
        request=build_settings_transaction_request(operation,changes={'conversation.input_recovery_archives':'verified'},expected_version=version)
        transaction=run(build_settings_transaction_command(request))['settings_transaction_receipts'][0]
        check('versioned '+operation+' uses shared archive setter',transaction['status']==('previewed' if operation=='preview' else 'applied'))
    rollback=build_settings_transaction_request('rollback',expected_version=transaction['after_version'],
        rollback_handle=transaction['rollback_handle']['handle_id'])
    check('shared rollback restores support without format mutation',
          run(build_settings_transaction_command(rollback))['settings_transaction_receipts'][0]['status']=='rolled_back'
          and runtime.INPUT_RECOVERY_ARCHIVES=='off' and not store.allow_archives and store.path.read_bytes()==before)
    run('SET_INPUT_RECOVERY_ARCHIVES(verified)')
    preview=store.archive_activation_preview(1)
    store.activate_archive(1,preview['version'])  # Internal service; operator activation remains a later slice.
    committed=store.path.read_bytes()
    run('SET_INPUT_RECOVERY_ARCHIVES(off)',False)
    check('cannot disable support on v3 or erase duplicate protection',
          runtime.INPUT_RECOVERY_ARCHIVES=='verified' and store.allow_archives
          and store.path.read_bytes()==committed and not runtime.queue_recoverable_input(row['text'],row['original_identity']))
    store.close()
    status=run('SHOW_INPUT_RECOVERY_STATUS()')['memory_command_results'][0]['readback']
    check('closed owner remains inspectable without reopen',status['store_state']=='closed' and not status['records_available'])
    for command in ('SHOW_INPUT_RECOVERY()','SET_INPUT_RECOVERY(legacy)','SET_INPUT_RECOVERY_ARCHIVES(off)'):
        run(command,False)
    for text,identity in ((row['text'],row['original_identity']),('new',dict(client_id='fixture',request_id='closed',message_id='closed'))):
        try:runtime.queue_recoverable_input(text,identity)
        except RuntimeError:pass
        else:raise AssertionError('closed owner must block even cached duplicate admission')
    check('closed owner never reopens or queues input implicitly',runtime.INPUT_RECOVERY is store and store.lease is None
          and runtime.get_input_queue_store().empty() and store.path.read_bytes()==committed and not calls)
    # Deliberate restart simulation: clear volatile owner, preserving configured support.
    runtime.INPUT_RECOVERY=None
    reopened=runtime.get_input_recovery()
    check('configured runtime constructor reopens v3 without injected store',reopened is not store and reopened.allow_archives
          and not runtime.queue_recoverable_input(row['text'],row['original_identity']) and not calls)
    segment=reopened.path.with_name(reopened.path.name+'.archives')/reopened.archives[0]['filename']
    segment_bytes=segment.read_bytes();reopened.close();runtime.INPUT_RECOVERY=None;segment.unlink()
    try:runtime.get_input_recovery()
    except FileNotFoundError:pass
    else:raise AssertionError('configured support must verify all references on reopen')
    check('missing segment fails closed with original active snapshot intact',runtime.INPUT_RECOVERY is None
          and store.path.read_bytes()==committed and not calls)
    segment.write_bytes(segment_bytes)
    runtime.get_input_recovery()
'''


def run_smoke():
    results=[]
    for mode in ('off','verified'):
        prefix="import os\nos.environ['AURORA_INPUT_RECOVERY']='legacy'\nos.environ['AURORA_INPUT_RECOVERY_ARCHIVES']="+repr(mode)+"\nEXPECTED_SUPPORT="+repr(mode)+"\n"
        scenarios=archive.SCENARIOS.replace("    proof=dict(status='passed'",SCENARIOS+"\n    proof=dict(status='passed'",1)
        archive.harness.FIXTURE=(prefix+archive.delivery.FIXTURE.split('proof = {}',1)[0]
            +archive.recovery.SCENARIOS.split('try:\n    run',1)[0]+scenarios)
        proof=archive.harness.run_smoke();proof['startup_archive_support']=mode;results.append(proof)
    return dict(status='passed',runs=results,check_count=sum(r['check_count'] for r in results),real_api_calls=0,native_calls=0)


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
