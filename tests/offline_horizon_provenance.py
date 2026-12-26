"""Bounded current-behavior matrix for future optional per-entry provenance."""
import json
import offline_basic_commands_smoke as base
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD,CONTRACT_FIXTURE

SCENARIOS=base.SCENARIOS.split('# Explicit retention settings',1)[0]+r'''
run('SET_HIERARCHY_DISPATCH(advisory); SET_HORIZON_SYNC(preserve); SET_GOAL_SAVE_FORMAT(versioned)')
def entries(view='all'):
    return run('SHOW_HORIZON_ENTRIES('+view+')')['memory_command_results'][0]['readback']['entries']
def edit(row,text):return 'EDIT_HORIZON_ENTRY('+row['entry_id']+','+row['version']+','+json.dumps(text)+')'
def hierarchy(prefix):runtime.hierarchical_tasks[:]=[[dict(description=prefix+str(n))] for n in range(4)]
def stored_rows():return copy.deepcopy(runtime.horizon_identity_state(create=True).export())
observations=[]
run('UPDATE_PINNED_IMMEDIATE("Operator plan"); UPDATE_PINNED_SHORT_TERM("Manual short"); UPDATE_MID_TERM_CONTEXT("Manual medium"); UPDATE_LONG_TERM_CONTEXT("Manual long")')
before=entries();hierarchy('Derived ');runtime.sync_action_horizons_from_hierarchical_tasks()
check('global preserve retains all manual rows',entries()==before)
observations.append(dict(case='manual_vs_hierarchy',policy='preserve',result='all explicit lists retained'))
run('SET_HORIZON_SYNC(legacy)');runtime.sync_action_horizons_from_hierarchical_tasks();derived=entries()
check('legacy replaces explicit rows from hierarchy',all(r['text']=='Derived '+str(n) for n,r in enumerate(derived)))
check('changed derived lists invalidate old identities',all(a['entry_id']!=b['entry_id'] for a,b in zip(before,derived)))
run('ADD_GOAL("Linked objective",High,Significant)');goal=entries('goals')[0];row=entries()[0]
run('LINK_HORIZON_GOAL('+row['entry_id']+','+row['version']+','+goal['goal_uid']+')')
row=entries()[0];model(edit(row,'Assistant explicit correction'))
receipt=copy.deepcopy(runtime.runtime_state['last_memory_command_result']);corrected=entries()
check('receipt attributes explicit model edit without rewriting creation origin',receipt['actor']=='model:fixture-assistant'
      and receipt['after']['entry_id']==row['entry_id'] and corrected[0]['goal_uid']==goal['goal_uid'])
check('v2 row lacks creation origin rather than guessing from edit actor',all('origin' not in r and 'provenance' not in r for r in corrected))
runtime.sync_action_horizons_from_hierarchical_tasks();overwritten=entries()
check('legacy derivation overwrites correction and loses its explicit link',overwritten[0]['text']=='Derived 0'
      and overwritten[0]['entry_id']!=corrected[0]['entry_id'] and overwritten[0]['goal_uid'] is None)
check('unchanged other horizons retain identities',overwritten[1:]==corrected[1:])
observations.append(dict(case='derived_then_explicit_edit',policy='legacy',result='next derivation replaces corrected list and invalidates its link'))
run('SET_HORIZON_SYNC(preserve)');hierarchy('New derived ');runtime.sync_action_horizons_from_hierarchical_tasks()
check('preserve also freezes old derived rows',entries()==overwritten)
observations.append(dict(case='derived_only_refresh',policy='preserve',result='old derived entries frozen too; no per-entry merge'))
run('SET_HORIZON_SYNC(legacy)')
for horizon,field in runtime.HORIZON_FIELDS.items():
    index=list(runtime.HORIZON_FIELDS).index(horizon)
    runtime.replace_memory_store(getattr(runtime.agent_state,field),['New derived '+str(index)])
matching=entries();snapshot=stored_rows();runtime.sync_action_horizons_from_hierarchical_tasks()
check('same manual and derived text cannot reveal source from identity metadata',entries()==matching and stored_rows()==snapshot)
observations.append(dict(case='identical_explicit_and_derived_text',policy='legacy',result='same identity/revision; origin unknowable from existing row'))
row=entries()[0];run('LINK_HORIZON_GOAL('+row['entry_id']+','+row['version']+','+goal['goal_uid']+')')
row=entries()[0];run(edit(row,'Linked revised plan'))
runtime.agent_state.tasks_list[:]=[]
missing=entries()[0]
check('missing goal remains distinct from entry origin',missing['link_state']=='missing' and missing['goal_uid']==goal['goal_uid'])
run('SAVE_TASKS(provenance-baseline-v2.json)');saved=json.loads(Path('provenance-baseline-v2.json').read_text())
check('v2 snapshot has hierarchy and links but no authoritative entry origin',saved['schema_version']=='aurora_tasks_v2'
      and saved['state']['hierarchical_tasks'] and all('origin' not in item for items in saved['state']['horizon_identity']['rows'].values() for item in items))
run('LOAD_TASKS(provenance-baseline-v2.json)');loaded=entries()[0]
check('reload keeps missing link and identity without inventing origin',loaded['entry_id']==missing['entry_id'] and
      loaded['link_state']=='missing' and loaded['version']!=missing['version'] and 'origin' not in loaded)
run('SET_GOAL_SAVE_FORMAT(legacy); SAVE_TASKS(provenance-baseline-legacy.json); LOAD_TASKS(provenance-baseline-legacy.json)')
legacy=entries()[0]
check('legacy import retains text but cannot reconstruct lost origin or identity',legacy['text']==loaded['text']
      and legacy['entry_id']!=loaded['entry_id'] and legacy['goal_uid'] is None)
check('no native input capture network or inference',not Path('forbidden-native-input.txt').exists()
      and not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES)
Path('proof.json').write_text(json.dumps(dict(status='passed',checks=checks,check_count=len(checks),observations=observations,
    production_changes=False,provider_calls=0,native_input_calls=0,embedding_calls=0,ui_launched=False,
    scope='guarded actual runtime; source/actor in fixture is test oracle, not newly stored provenance'),indent=2),encoding='utf-8')
'''

if __name__=='__main__':
    harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+SCENARIOS
    print(json.dumps(harness.run_smoke(),indent=2))
