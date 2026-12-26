"""Opt-in exact-edit/link recording via real settings, profiles and receipts."""
import json
import offline_horizon_provenance_codec as codec_fixture

RECORDING = r'''
from aurora_settings_registry import resolve_setting_definition, build_setting_readback, build_settings_version
from aurora_settings_transactions import build_settings_transaction_request, build_settings_transaction_command
definition=resolve_setting_definition('goals.horizon_provenance')
check('shared definition remains default-off and operator-only',definition.compatibility_default=='off' and definition.operator_only)
run('SET_HORIZON_PROVENANCE(record)');before=entries()
check('recording toggle does not backfill old origins',all('provenance' not in r for r in before))
row=before[0];model(edit(row,'Recorded assistant correction'))
receipt=copy.deepcopy(runtime.runtime_state['last_memory_command_result']);after=entries();p=after[0]['provenance']
check('model exact edit records known actor and source version but not unknown origin',p['origin'] is None and p['last_content_write']['actor']=='model:fixture-assistant'
      and p['last_content_write']['source_version']==row['version'] and p['last_content_write']['source_id']=='entry:'+row['entry_id'])
check('receipt advertises precise recording coverage',receipt['provenance_recording']['mode']=='record' and 'bulk_replace' in receipt['provenance_recording']['coverage'] and 'hierarchy_sync' in receipt['provenance_recording']['coverage'])
run('ADD_GOAL("Explicit association",High,Significant)')
goals=run('SHOW_HORIZON_ENTRIES(goals)')['memory_command_results'][0]['readback']['entries'];row=entries()[0]
run('LINK_HORIZON_GOAL('+row['entry_id']+','+row['version']+','+goals[0]['goal_uid']+')');linked=entries()[0]
check('recorded link preserves earlier content author',linked['provenance']['last_mutation']['operation']=='link' and linked['provenance']['last_content_write']==p['last_content_write'])
run('SAVE_TASKS(recorded.json); LOAD_TASKS(recorded.json)')
check('normal recording selects v3 and survives save/load',json.loads(Path('recorded.json').read_text())['schema_version']=='aurora_tasks_v3' and entries()[0]['provenance']==linked['provenance'])
denied=runtime.execute_command_entry(dict(command='SET_HORIZON_PROVENANCE(off)',is_user=False,source='assistant_response'))
check('assistant cannot disable operator-only recording',not denied['success'] and runtime.HORIZON_PROVENANCE=='record')
run('LOCK_SETTING(execution)');run('SET_HORIZON_PROVENANCE(off)',False)
check('execution lock protects recording control',runtime.HORIZON_PROVENANCE=='record');run('UNLOCK_SETTING(execution)')
runtime.personal_defaults_path=str(Path('provenance-personal.json').resolve())
run('SAVE_PERSONAL_DEFAULTS(); SET_HORIZON_PROVENANCE(off); APPLY_PERSONAL_DEFAULTS()')
check('personal defaults restore recording through shared profile authority',runtime.HORIZON_PROVENANCE=='record' and runtime.build_runtime_preferences_snapshot()['horizon_provenance']=='record')
state=runtime.build_registered_settings_runtime_state();version=build_settings_version(state)
check('registered effective readback matches runtime',build_setting_readback('goals.horizon_provenance',state,runtime_active=True)['value']=='record')
for operation in ['preview','apply']:
    request=build_settings_transaction_request(operation,changes={'goals.horizon_provenance':'off'},expected_version=version)
    response=run(build_settings_transaction_command(request))
    transaction=response['settings_transaction_receipts'][0]
    check('recording transaction '+operation,transaction['status']==('previewed' if operation=='preview' else 'applied'))
rollback=build_settings_transaction_request('rollback',expected_version=transaction['after_version'],rollback_handle=transaction['rollback_handle']['handle_id'])
result=run(build_settings_transaction_command(rollback))
check('recording rollback restores prior effective mode',result['settings_transaction_receipts'][0]['status']=='rolled_back' and runtime.HORIZON_PROVENANCE=='record')
row=entries()[0];raw=edit(row,'Recorded duplicate-safe edit')
append_bridge_request(Path.cwd(),raw,raw=True,client_id='record185',request_id='one-recorded-edit')
runtime.poll_external_inbox_messages();delivered=entries()
append_bridge_request(Path.cwd(),raw,raw=True,client_id='record185',request_id='one-recorded-edit')
runtime.poll_external_inbox_messages();decision=runtime.get_mutation_admission_journal().reserve(raw,client_id='record185',request_id='one-recorded-edit')
check('duplicate does not refresh timestamp or version of evidence',decision['decision']=='duplicate_terminal' and entries()==delivered)
conflict=edit(delivered[0],'Conflict')
append_bridge_request(Path.cwd(),conflict,raw=True,client_id='record185',request_id='one-recorded-edit')
runtime.poll_external_inbox_messages();decision=runtime.get_mutation_admission_journal().reserve(conflict,client_id='record185',request_id='one-recorded-edit')
check('recorded mutation retains payload-conflict protection',decision['decision']=='request_conflict' and entries()==delivered)
run('SET_HORIZON_PROVENANCE(off)');row=entries()[0];run(edit(row,'No longer attributed'))
check('turning off does not leave a stale content author claim',entries()[0]['provenance']['last_content_write'] is None)
run('SET_HORIZON_PROVENANCE(record); UPDATE_PINNED_IMMEDIATE("Recorded bulk replacement")')
check('whole replacement records newly materialized entries',entries()[0]['provenance']['origin']['operation']=='replace')
run('SET_HORIZON_PROVENANCE(off)')
'''

if __name__ == '__main__':
    marker="check('native and provider paths remain disabled'"
    scenarios=codec_fixture.SCENARIOS.replace(marker,RECORDING+'\n'+marker,1)
    scenarios=scenarios.replace("scope='synthetic service-created provenance; actual runtime command/save/load/admission paths; runtime recording not enabled'",
                                "scope='recording via shared control; exact edit/link, whole replacement and hierarchy; append remains unattributed'")
    codec_fixture.harness.FIXTURE=codec_fixture.CONTRACT_IMPORT_GUARD+codec_fixture.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    print(json.dumps(codec_fixture.harness.run_smoke(),indent=2))
