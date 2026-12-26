"""Guarded real-runtime load/edit/save and duplicate handling for synthetic v3 data."""
import json
import offline_basic_commands_smoke as base
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE

SCENARIOS = base.SCENARIOS.split('# Explicit retention settings', 1)[0] + r'''
from aurora_horizon_identity import HorizonIdentityLedger, HORIZON_FIELDS
from aurora_horizon_provenance import make_write_evidence
from aurora_goal_store import write_document
from aurora_control_plane import append_bridge_request
def entries():
    return run('SHOW_HORIZON_ENTRIES(all)')['memory_command_results'][0]['readback']['entries']
def edit(row,text):
    return 'EDIT_HORIZON_ENTRY('+row['entry_id']+','+row['version']+','+json.dumps(text)+')'
run('SET_HIERARCHY_DISPATCH(advisory); SET_HORIZON_SYNC(preserve); SET_GOAL_SAVE_FORMAT(versioned)')
stores={field:[] for field in HORIZON_FIELDS.values()}
ledger=HorizonIdentityLedger(stores)
stores['pinned_immediate_actions']=['Synthetic derived plan']
stores['pinned_short_term_actions']=['Unattributed plan']
event=make_write_evidence('hierarchy','hierarchy_sync',actor='fixture-writer',
    source_id='fixture:hierarchy',source_version='revision:1',recorded_at='2026-11-11T12:00:00Z')
ledger.sync(stores,evidence_by_field={'pinned_immediate_actions':event})
write_document('external-v3.json',dict(stores,goals_list=[],horizon_identity=ledger.export()))
run('LOAD_TASKS(external-v3.json)');before=entries()
check('actual runtime accepts v3 with known and unknown origins',before[0]['provenance']['origin']==event and 'provenance' not in before[1])
run('SAVE_TASKS(runtime-v3.json)')
saved=json.loads(Path('runtime-v3.json').read_text())
check('runtime versioned save retains v3 evidence',saved['schema_version']=='aurora_tasks_v3' and saved['state']['horizon_identity']==ledger.export())
run(edit(before[0],before[0]['text']))
check('runtime no-op edit retains all source evidence',entries()==before)
model(edit(before[0],'Unrecorded assistant correction'))
edit_receipt=copy.deepcopy(runtime.runtime_state['last_memory_command_result']);after=entries()
check('default runtime edit preserves origin without attributing the new text',after[0]['provenance']['origin']==event
      and after[0]['provenance']['last_content_write'] is None and after[0]['provenance']['last_mutation'] is None)
check('unchanged neighbor keeps identity and remains unknown',after[1]==before[1])
check('receipt actor remains separate from creation source',edit_receipt['actor']=='model:fixture-assistant')
run('SAVE_TASKS(corrected-v3.json); LOAD_TASKS(corrected-v3.json)');reloaded=entries()
check('v3 reload retains origin and explicit unknown last writer',reloaded[0]['provenance']==after[0]['provenance'] and reloaded[0]['version']!=after[0]['version'])
run(edit(after[0],'Stale edit'),False)
check('preload version cannot edit v3',entries()==reloaded)
bad=json.loads(Path('corrected-v3.json').read_text());bad['schema_version']='aurora_tasks_v2'
Path('mismatched-v3.json').write_text(json.dumps(bad))
run('LOAD_TASKS(mismatched-v3.json)',False)
check('malformed v3 is rejected before runtime publication',entries()==reloaded)
row=reloaded[0];raw=edit(row,'Durable v3 edit')
append_bridge_request(Path.cwd(),raw,raw=True,client_id='provenance184',request_id='one-edit')
runtime.poll_external_inbox_messages();delivered=entries()
check('v3 edit uses existing inbox admission',delivered[0]['text']=='Durable v3 edit')
append_bridge_request(Path.cwd(),raw,raw=True,client_id='provenance184',request_id='one-edit')
runtime.poll_external_inbox_messages()
decision=runtime.get_mutation_admission_journal().reserve(raw,client_id='provenance184',request_id='one-edit')
check('duplicate v3 edit is not repeated',decision['decision']=='duplicate_terminal' and entries()==delivered)
conflict=edit(delivered[0],'Conflicting v3 edit')
append_bridge_request(Path.cwd(),conflict,raw=True,client_id='provenance184',request_id='one-edit')
runtime.poll_external_inbox_messages()
decision=runtime.get_mutation_admission_journal().reserve(conflict,client_id='provenance184',request_id='one-edit')
check('changed-payload identity conflicts without mutation',decision['decision']=='request_conflict' and entries()==delivered)
result=run('SET_GOAL_SAVE_FORMAT(legacy); SAVE_TASKS(legacy.json)')
check('legacy receipt discloses provenance omission',result['goal_file_results'][0]['provenance_omitted'])
run('LOAD_TASKS(legacy.json)');old=entries()
check('legacy import preserves text but does not invent lost provenance',old[0]['text']==delivered[0]['text'] and 'provenance' not in old[0])
run('SET_GOAL_SAVE_FORMAT(versioned); SAVE_TASKS(old-shape.json)')
check('unattributed versioned state still uses old v2 schema',json.loads(Path('old-shape.json').read_text())['schema_version']=='aurora_tasks_v2')
check('native and provider paths remain disabled',not Path('forbidden-native-input.txt').exists() and not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES)
Path('proof.json').write_text(json.dumps(dict(status='passed',checks=checks,check_count=len(checks),provider_calls=0,
    native_input_calls=0,embedding_calls=0,ui_launched=False,
    scope='synthetic service-created provenance; actual runtime command/save/load/admission paths; runtime recording not enabled'),indent=2),encoding='utf-8')
'''


if __name__ == '__main__':
    harness.FIXTURE = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + SCENARIOS
    print(json.dumps(harness.run_smoke(), indent=2))
