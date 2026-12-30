"""Optional G2 runtime commands/settings/old-task compatibility in a guarded source copy."""
import json
import offline_basic_commands_smoke as base
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE

SCENARIOS = base.SCENARIOS.split('# Explicit retention settings', 1)[0] + r'''
from aurora_horizon_extension_commands import encode_extension_update
from aurora_control_plane import append_bridge_request
from aurora_settings_registry import build_settings_version, build_setting_readback
from aurora_settings_transactions import build_settings_transaction_request, build_settings_transaction_command
from aurora_runtime_work import WorkCancelled
from unittest.mock import patch
import aurora_horizon_bundle as bundle

def view():
    return run('SHOW_EXTENDED_HORIZONS()')['memory_command_results'][0]['readback']
def command(op, version=None):
    return encode_extension_update(op,version or view()['snapshot_version'])
def update(op, success=True):
    return run(command(op),success)['memory_command_results'][0]
def extension():return runtime.agent_state.horizon_extension.export()

check('compatibility defaults off, independent of four-store append',runtime.HORIZON_EXTENSION=='off' and runtime.NEAR_HORIZON_CAPACITY==8 and runtime.EXTRA_LONG_HORIZON_CAPACITY==10 and runtime.HORIZON_APPEND=='legacy')
run('SET_HIERARCHY_DISPATCH(advisory); SET_HORIZON_SYNC(preserve); SET_GOAL_SAVE_FORMAT(versioned)')
run('ADD_GOAL("Preserve existing objective"); UPDATE_PINNED_IMMEDIATE("Legacy current"); SHOW_HORIZON_ENTRIES()')
base_before=runtime.build_pinned_tasks_snapshot()
first=view()
check('read is discoverable while disabled and is not an external mutation',not runtime.is_external_mutation_command('SHOW_EXTENDED_HORIZONS()') and not first['policy']['enabled'])
update(dict(kind='append',horizon='near',text='blocked'),False)
check('blocked command leaves extension empty',not extension()['rows']['near'])
run('SET_HORIZON_EXTENSION(enabled); SET_HORIZON_PROVENANCE(record)')
result=update(dict(kind='append',horizon='near',text='Model plan; "quoted", café\nline',goal_uid=runtime.tasks_list[0].uid))
uid=result['readback']['changed_entry_ids'][0]
check('real typed publication preserves four stores and goals',result['schema_version']==runtime.MEMORY_RESULT_SCHEMA and runtime.build_pinned_tasks_snapshot()==base_before)
model_command=command(dict(kind='append',horizon='extra_long',text='Distant objective'));model_before=runtime.build_pinned_tasks_snapshot()
model(model_command)
check('working model uses same publisher',bool(extension()['rows']['extra_long']) and extension()['rows']['extra_long'][0]['provenance']['origin']['actor']=='model:fixture-assistant',
      dict(result=runtime.runtime_state.get('last_memory_command_result'),changed_fields=[k for k,v in runtime.build_pinned_tasks_snapshot().items() if model_before[k]!=v]))
before=extension();snapshot=view()['snapshot_version']
noop=update(dict(kind='edit',entry_id=uid,text=before['rows']['near'][0]['text']))
check('no-op preserves source revision and exact metadata',not noop['changed'] and extension()==before and view()['snapshot_version']==snapshot)
run('SET_NEAR_HORIZON_CAPACITY(0)')
check('cap reduction preserves rows',extension()==before)
update(dict(kind='append',horizon='near',text='over cap'),False)
update(dict(kind='edit',entry_id=uid,text='Edited without growth'))
update(dict(kind='link',entry_id=uid,goal_uid=None))
check('edit/unlink work above growth cap',extension()['rows']['near'][0]['goal_uid'] is None)
run(encode_extension_update(dict(kind='clear',horizon='near'),snapshot),False)
check('settings changes invalidate old tokens without clearing',len(extension()['rows']['near'])==1)
for name in ['SET_HORIZON_EXTENSION(off)','SET_NEAR_HORIZON_CAPACITY(3)','SET_EXTRA_LONG_HORIZON_CAPACITY(3)']:
    denied=runtime.execute_command_entry(dict(command=name,is_user=False,source='assistant_response'))
    check('operator policy rejects model: '+name,not denied['success'])
run('LOCK_SETTING(execution)');run('SET_HORIZON_EXTENSION(off)',False);run('UNLOCK_SETTING(execution)')
run('SET_NEAR_HORIZON_CAPACITY(8)')
version=build_settings_version(runtime.build_registered_settings_runtime_state())
for operation in ['preview','apply']:
    request=build_settings_transaction_request(operation,changes={'goals.near_capacity':4,'goals.extra_long_capacity':6},expected_version=version)
    tx=run(build_settings_transaction_command(request))['settings_transaction_receipts'][0]
    check('shared settings '+operation,tx['status']==('previewed' if operation=='preview' else 'applied') and runtime.NEAR_HORIZON_CAPACITY==(8 if operation=='preview' else 4))
rollback=build_settings_transaction_request('rollback',expected_version=tx['after_version'],rollback_handle=tx['rollback_handle']['handle_id'])
run(build_settings_transaction_command(rollback))
check('rollback restores both registered capacities',runtime.NEAR_HORIZON_CAPACITY==8 and runtime.EXTRA_LONG_HORIZON_CAPACITY==10)
runtime.personal_defaults_path=str(Path('extension-profile.json').resolve())
Path(runtime.personal_defaults_path).write_text(json.dumps({'future_unknown':{'keep':True}}))
run('SAVE_PERSONAL_DEFAULTS(); SET_HORIZON_EXTENSION(off); SET_NEAR_HORIZON_CAPACITY(2); APPLY_PERSONAL_DEFAULTS()')
check('saved profiles restore extension controls and unknown fields',runtime.HORIZON_EXTENSION=='enabled' and runtime.NEAR_HORIZON_CAPACITY==8 and json.loads(Path(runtime.personal_defaults_path).read_text())['future_unknown']=={'keep':True})
state=runtime.build_registered_settings_runtime_state()
check('effective settings match current state',build_setting_readback('goals.horizon_extension',state,runtime_active=True)['value']=='enabled')
check('panel preferences expose controls',runtime.build_control_panel_state_snapshot()['modes']['horizon_extension']=='enabled' and runtime.build_runtime_preferences_snapshot()['near_horizon_capacity']==8)

raw=command(dict(kind='append',horizon='near',text='Inbox once'))
append_bridge_request(Path.cwd(),raw,raw=True,client_id='extension310',request_id='once')
runtime.poll_external_inbox_messages();before=extension()
check('inbox actually writes extension',before['rows']['near'][-1]['text']=='Inbox once')
append_bridge_request(Path.cwd(),raw,raw=True,client_id='extension310',request_id='once')
runtime.poll_external_inbox_messages()
decision=runtime.get_mutation_admission_journal().reserve(raw,client_id='extension310',request_id='once')
check('shared duplicate journal prevents second effect',decision['decision']=='duplicate_terminal' and extension()==before)
conflict=command(dict(kind='clear',horizon='near'))
append_bridge_request(Path.cwd(),conflict,raw=True,client_id='extension310',request_id='once')
runtime.poll_external_inbox_messages()
check('conflicting duplicate keeps all retained data',extension()==before)
run('SET_TIME_LOGGING(off)')
run('SET_TIME_LOGGING(on); UPDATE_HORIZON_EXTENSION(bad,bad)',False)
check('malformed tail fails before earlier effects',not runtime.TIME_LOGGING_ENABLED)
stale=encode_extension_update(dict(kind='clear',horizon='near'),'0'*64)
receipt=run(stale+'; UPDATE_NOTES(should-not-run)',False)
check('runtime stale failure blocks tail',bool(receipt['blocked_commands']) and runtime.notes!=['should-not-run'])

run('SET_HORIZON_EXTENSION(off)')
snapshot=view()['snapshot_version']
save=run('SAVE_HORIZON_BUNDLE("rich.json",'+snapshot+')',ingest=True)['memory_command_results'][0]
check('rich save works disabled and records durable result',save['persistence']['saved'] and save['readback']['publication']=='created')
original=Path('rich.json').read_bytes()
run('SAVE_HORIZON_BUNDLE("rich.json",'+snapshot+')',False)
check('create-only save cannot overwrite',Path('rich.json').read_bytes()==original)
loaded,digest=bundle.read_bundle('rich.json')
check('rich export retains execution bookkeeping excluded from edit tokens',bool(loaded['task']['recent_command_proposals']) and bool(loaded['task']['recent_executed_actions']))
before=extension()
run('LOAD_HORIZON_EXTENSION("rich.json",'+digest+','+snapshot+')',False)
check('disabled import retains data',extension()==before)
run('SET_HORIZON_EXTENSION(enabled)')
update(dict(kind='clear',horizon='near'))
base_current=runtime.build_pinned_tasks_snapshot();snapshot=view()['snapshot_version']
run('LOAD_HORIZON_EXTENSION("rich.json",'+'0'*64+','+snapshot+')',False)
receipt=run('LOAD_HORIZON_EXTENSION("rich.json",'+digest+','+snapshot+')')['memory_command_results'][0]
check('explicit import only extension and rotates epoch',receipt['readback']['epoch_rotated'] and extension()==before and runtime.build_pinned_tasks_snapshot()==base_current and view()['snapshot_version']!=snapshot)

task_save=run('SAVE_TASKS("old-tasks.json")',ingest=True)['goal_file_results'][0]
check('legacy save receipt explicitly reports extension loss',task_save['extension_omitted']['counts']['near']==len(extension()['rows']['near']))
old_json=json.loads(Path('old-tasks.json').read_text())
check('old task format stays strict and does not gain extension',old_json['schema_version']=='aurora_tasks_v2' and 'extension' not in old_json['state'])
snapshot=view()['snapshot_version'];before=extension();aliases={key:id(getattr(runtime.agent_state,key)) for key in runtime.HORIZON_FIELDS.values()}
result=run('LOAD_TASKS("old-tasks.json")')
check('old task reload retains extension and list aliases and invalidates tokens',extension()==before and view()['snapshot_version']!=snapshot and aliases=={key:id(getattr(runtime.agent_state,key)) for key in runtime.HORIZON_FIELDS.values()})
update(dict(kind='append',horizon='near',text='x'*1400))
page=view();row=next(r for r in page['entries'] if r['text'].startswith('xxx'))
check('bounded preview exposes exact omission without shortening storage',len(row['text'])==1000 and row['text_omitted_chars']==400 and len(extension()['rows']['near'][-1]['text'])==1400)
before=extension();cmd=command(dict(kind='clear',horizon='near'))
def cancelled():raise WorkCancelled('synthetic before publication')
with patch.object(runtime.COMMAND_WORK,'current',return_value=type('Token',(),{'check':staticmethod(cancelled)})()):
    result=runtime.execute_horizon_extension_command('UPDATE_HORIZON_EXTENSION',cmd.split('(',1)[1][:-1].split(','))
check('pre-publication cancellation preserves state',result['cancelled'] and result['effect_status']=='not_started' and extension()==before)
actual=runtime.publish_horizon_extension
def reentrant(*a,**k):
    runtime.NEAR_HORIZON_CAPACITY=7
    return actual(*a,**k)
with patch.object(runtime,'publish_horizon_extension',side_effect=reentrant):run(cmd,False)
check('reentrant policy change rejected before publication',extension()==before)
update(dict(kind='delete',entry_id=extension()['rows']['near'][-1]['entry_id']))
check('exact deletion retains other rows',len(extension()['rows']['near'])==len(before['rows']['near'])-1)
before=extension();stale=command(dict(kind='clear',horizon='near'))
run('UPDATE_NOTES("Real semantic change")');run(stale,False)
check('semantic task changes still invalidate commands',extension()==before)
cmd=command(dict(kind='clear',horizon='extra_long'))
def uncertain(*a,**k):raise runtime.HorizonPublicationUncertain('synthetic failed restoration')
with patch.object(runtime,'publish_horizon_extension',side_effect=uncertain):
    uncertain_receipt=run(cmd,False)['memory_command_results'][0]
check('unknown effects are explicit and never auto-replayed',uncertain_receipt['effect_status']=='failed_uncertain' and uncertain_receipt['changed'] is None and uncertain_receipt['no_automatic_replay'])
check('native provider guards remain unused',not Path('forbidden-native-input.txt').exists() and not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES)
Path('proof.json').write_text(json.dumps(dict(status='passed',checks=checks,check_count=len(checks),provider_calls=0,native_calls=0,
    scope='guarded imported runtime, actual command/model/settings/profile/inbox/save/load paths; no real-main restart or GUI'),indent=2),encoding='utf-8')
'''


def run_smoke():
    harness.FIXTURE = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0] + SCENARIOS
    return harness.run_smoke()


if __name__ == '__main__':print(json.dumps(run_smoke(),indent=2))
