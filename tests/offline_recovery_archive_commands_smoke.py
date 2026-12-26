"""Operator archive preview/apply through guarded real runtime admission/receipts."""
import json
import offline_recovery_archive_smoke as archive

SCENARIOS=r'''
    import os
    from aurora_input_recovery import ARCHIVE_SCHEMA,read_recovery_original
    from aurora_control_plane import append_bridge_request,read_jsonl_from
    store=runtime.INPUT_RECOVERY
    preview_name='PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION(1)'
    apply_name='ACTIVATE_INPUT_RECOVERY_ARCHIVE'
    def preview():return run(preview_name)['memory_command_results'][0]['readback']
    def receipt(command,success=True,user=True):return run(command,success,user)['memory_command_results'][0]
    run(preview_name,False)
    run('SET_INPUT_RECOVERY_ARCHIVES(verified)')
    before=store.path.read_bytes();p=preview();command=p['apply_command']
    check('exact preview contains acknowledgement restart guidance and no private content',
          p['required_acknowledgement']=='activate_v3' and p['actual_slots_freed']==0
          and 'AURORA_INPUT_RECOVERY_ARCHIVES=verified' in p['restart_support']
          and 'ARCHIVE_PRIVATE_FIXTURE' not in json.dumps(p) and store.path.read_bytes()==before)
    check('preview readonly while apply uses mutation protection',
          not runtime.is_external_mutation_command(preview_name) and runtime.is_external_mutation_command(command))
    check('readiness exposes separate activation commands',runtime.get_input_recovery_readiness()['archive_support']['activation_available'])
    run(command,False,user=False)
    run('LOCK_SETTING(execution)')
    run(preview_name,user=False);run(command,False)
    run('UNLOCK_SETTING(execution)')
    runtime.SEND_TO_MODEL=True
    try:run(command,False)
    finally:runtime.SEND_TO_MODEL=False
    with runtime.MODEL_WORK.scope():run(command,False)
    runtime.get_input_queue_store().put('synthetic queued input')
    try:run(command,False)
    finally:runtime.get_input_queue_store().get_nowait()
    check('authority and quiescence failures preserve active document',store.path.read_bytes()==before)
    identity=dict(client_id='archive172',request_id='active-delivery',message_id='active-delivery')
    store.admit('synthetic active delivery',identity);store.claim([identity])
    p=preview();claimed_bytes=store.path.read_bytes()
    blocked=receipt(p['apply_command'],False)
    check('claimed delivery blocks activation despite an empty volatile queue',
          'active delivery evidence' in blocked['reason'] and store.path.read_bytes()==claimed_bytes)
    store.abandon_claims([identity]);before=store.path.read_bytes();p=preview();command=p['apply_command']
    # Whole-batch validation rejects a malformed acknowledgement before an earlier setter runs.
    run('SET_INPUT_RECOVERY_ARCHIVES(off);'+command.replace('activate_v3','wrong_ack'),False)
    check('prevalidation prevents earlier setting mutation',runtime.INPUT_RECOVERY_ARCHIVES=='verified')
    store=restart_evidence();run(command,False);p=preview();command=p['apply_command']
    check('restart invalidates preview while preserving duplicate identity',not runtime.queue_recoverable_input(row['text'],row['original_identity']))
    with runtime.COMMAND_WORK.scope():
        runtime.COMMAND_WORK.cancel('before activation')
        cancelled=runtime.execute_input_recovery_command(apply_name,['1',p['version'],'activate_v3'],True)
    check('pre-cancel preserves active document',cancelled['cancelled'] and store.path.read_bytes()==before)
    stage=store.stage_archive_segment
    def cancel_staged(*args,**kwargs):
        result=stage(*args,**kwargs);runtime.COMMAND_WORK.cancel('after staging');return result
    with patch.object(store,'stage_archive_segment',side_effect=cancel_staged):
        cancelled=receipt(command+';SET_INPUT_RECOVERY_ARCHIVES(off)',False)
    check('cancel after staging stops tail with unchanged active index',cancelled['cancelled']
          and cancelled['effect_status']=='not_started' and 'artifact_note' in cancelled
          and store.path.read_bytes()==before and runtime.INPUT_RECOVERY_ARCHIVES=='verified' and store.lease is not None)
    # The exact same preview remains valid: only unreferenced immutable artifacts were staged.
    original_command=command
    append_bridge_request(Path.cwd(),command,raw=True,client_id='archive172',request_id='apply172')
    runtime.poll_external_inbox_messages()
    def drain():
        while runtime.active_command_queue is not None:
            try:entry=runtime.active_command_queue.get_nowait()
            except queue.Empty:break
            runtime.ingest_command_result(runtime.execute_command_entry(entry))
    drain()
    logged=read_jsonl_from(runtime.command_execution_log_path)[0]
    applied=next(item for item in reversed(logged) if item.get('request_id')=='apply172')
    effect=applied['memory_command_results'][0]
    committed=store.path.read_bytes()
    check('correlated committed receipt preserves exact original',effect['success'] and effect['changed']
          and effect['activation_state']=='committed' and effect['effect_status']=='applied'
          and effect['after']['actual_slots_freed']==1
          and read_recovery_original(store.path.with_name(store.path.name+'.originals'),effect['after']['original'])==before
          and json.loads(committed)['schema_version']==ARCHIVE_SCHEMA)
    append_bridge_request(Path.cwd(),original_command,raw=True,client_id='archive172',request_id='apply172')
    runtime.poll_external_inbox_messages();drain()
    decision=runtime.get_mutation_admission_journal().reserve(original_command,client_id='archive172',request_id='apply172')
    check('same request suppressed after activation',decision['decision']=='duplicate_terminal' and store.path.read_bytes()==committed)
    conflict=runtime.get_mutation_admission_journal().reserve(original_command.replace('(1,','(2,'),client_id='archive172',request_id='apply172')
    check('changed payload conflicts with original mutation identity',conflict['decision']=='request_conflict')
    run(original_command,False)
    check('new-envelope stale apply cannot alter committed archive',store.path.read_bytes()==committed)
    store=restart_evidence()
    check('verified reopen retains archived duplicates',not runtime.queue_recoverable_input(row['text'],row['original_identity']))
    # Make two more terminal identities for late cancellation and unknown-commit probes.
    for suffix in ('late','unknown'):
        send('archive '+suffix);item=rows()[-1];run(act('CANCEL_QUEUED_INPUT',item))
    compact=run('PREVIEW_INPUT_RECOVERY_COMPACTION(0,100)')['memory_command_results'][0]['readback'];run(compact['apply_command'])
    p=preview();activate=store.activate_archive
    def cancel_committed(*args,**kwargs):
        result=activate(*args,**kwargs);runtime.COMMAND_WORK.cancel('after successful commit');return result
    with patch.object(store,'activate_archive',side_effect=cancel_committed):
        result=run(p['apply_command']+';SET_INPUT_RECOVERY_ARCHIVES(off)',False)
    check('postcommit cancellation preserves applied receipt and stops tail',
          result['memory_command_results'][0]['activation_state']=='committed'
          and result['memory_command_results'][0]['effect_status']=='applied'
          and runtime.INPUT_RECOVERY_ARCHIVES=='verified' and store.lease is not None)
    p=preview();before_unknown=store.path.read_bytes();replace=os.replace
    def lost_ack(source,target):
        replace(source,target);raise OSError('synthetic lost commit acknowledgement')
    with patch('aurora_input_recovery.os.replace',side_effect=lost_ack):
        failed=receipt(p['apply_command']+';SET_INPUT_RECOVERY_ARCHIVES(off)',False)
    check('unknown commit has explicit receipt and closed owner',failed['effect_status']=='failed_uncertain'
          and failed['activation_state']=='unknown' and not failed['cancelled'] and 'recovery_required' in failed
          and store.lease is None and runtime.INPUT_RECOVERY_ARCHIVES=='verified')
    check('status inspection cannot reopen unknown owner',
          not run('SHOW_INPUT_RECOVERY_STATUS()')['memory_command_results'][0]['readback']['archive_support']['activation_available']
          and runtime.INPUT_RECOVERY is store and store.lease is None)
    run(preview_name,False)
    store=restart_evidence()
    check('deliberate verified restart resolves committed snapshot without replay',store.schema==ARCHIVE_SCHEMA
          and store.path.read_bytes()!=before_unknown and not runtime.queue_recoverable_input(row['text'],row['original_identity'])
          and runtime.get_input_queue_store().empty() and not calls)
'''


def run_smoke():
    prefix="import os\nos.environ['AURORA_INPUT_RECOVERY']='legacy'\nos.environ['AURORA_INPUT_RECOVERY_ARCHIVES']='off'\n"
    scenarios=archive.SCENARIOS.replace("    proof=dict(status='passed'",SCENARIOS+"\n    proof=dict(status='passed'",1)
    archive.harness.FIXTURE=(prefix+archive.delivery.FIXTURE.split('proof = {}',1)[0]
        +archive.recovery.SCENARIOS.split('try:\n    run',1)[0]+scenarios)
    return archive.harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
