"""Storage inspection through production admission and receipts, in a guarded fixture."""
import json
import offline_recovery_archive_commands_smoke as commands

SCENARIOS=r'''
    command='INSPECT_INPUT_RECOVERY_STORAGE(32)'
    inspect_name='INSPECT_INPUT_RECOVERY_STORAGE'
    store=runtime.INPUT_RECOVERY
    def inspection(user=True):return run(command,user=user)['memory_command_results'][0]
    before=store.path.read_bytes();verification=dict(store.archive_verification)
    result=inspection()
    check('storage report is observed and nonmutating',result['success'] and not result['changed'] and result['effect_status']=='observed'
          and result['readback']['complete'] and result['readback']['source_consistency']=='unchanged')
    check('storage inspection preserves active bytes and verification evidence',store.path.read_bytes()==before and store.archive_verification==verification)
    check('storage report has no private message body','ARCHIVE_PRIVATE_FIXTURE' not in json.dumps(result))
    check('storage command is read-only in mutation admission',not runtime.is_external_mutation_command(command))
    run('LOCK_SETTING(execution)')
    check('model can inspect storage with execution locked',inspection(False)['readback']['active']['source_sha256']==result['readback']['active']['source_sha256'])
    run('UNLOCK_SETTING(execution)')
    run('INSPECT_INPUT_RECOVERY_STORAGE(65)',False)
    run('SET_INPUT_RECOVERY(legacy);INSPECT_INPUT_RECOVERY_STORAGE(0)',False)
    check('invalid inspection rejects before earlier mutation',runtime.INPUT_RECOVERY_MODE=='durable')
    saved=runtime.INPUT_RECOVERY;runtime.INPUT_RECOVERY=None
    try:
        run(command,False)
        check('inspection never opens an absent owner',runtime.INPUT_RECOVERY is None and store.path.read_bytes()==before)
    finally:runtime.INPUT_RECOVERY=saved
    directory=store.path.with_name(store.path.name+'.archives');(directory/'synthetic-leftover.pending').write_bytes(b'retained')
    report=inspection()['readback']
    check('unreferenced leftover is labelled without activation',any(item['filename']=='synthetic-leftover.pending'
          and item['relation']=='not_listed_in_initial_snapshot' for item in report['archives']['objects']) and store.path.read_bytes()==before)
    partial=run('INSPECT_INPUT_RECOVERY_STORAGE(1)')['memory_command_results'][0]['readback']
    check('bounded inspection reports incomplete lower bound',not partial['complete'] and partial['archives']['stop_reason']=='entry_limit')
    with runtime.COMMAND_WORK.scope():
        runtime.COMMAND_WORK.cancel('storage inspection cancellation')
        cancelled=runtime.execute_input_recovery_command(inspect_name,[],True)
    check('cancelled inspection stops without candidate or write',cancelled['cancelled'] and 'readback' not in cancelled and store.path.read_bytes()==before)
    check('inspected identity still suppresses original envelope',not runtime.queue_recoverable_input(row['text'],row['original_identity']))
    store.close();run(command,False)
    check('inspection never reopens a closed owner',runtime.INPUT_RECOVERY is store and store.lease is None)
'''


def run_smoke():
    original=commands.SCENARIOS
    try:
        commands.SCENARIOS=original+SCENARIOS
        return commands.run_smoke()
    finally:commands.SCENARIOS=original


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
