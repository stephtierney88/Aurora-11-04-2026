"""Real raw/model publication and shared mutation admission in a guarded runtime."""
import json
import offline_horizon_draft_commands as draft_fixture

PUBLICATION = r'''
from aurora_horizon_publication_commands import encode_preservation_publication_command
from aurora_horizon_publication import HorizonPublicationUncertain
from aurora_control_plane import MutationAdmissionJournal

def publication_seed(label='New incoming'):
    run('SET_HORIZON_SYNC(preserve); SET_HORIZON_PROVENANCE(record)')
    run('UPDATE_PINNED_IMMEDIATE("Operator retained; Explicitly removed")')
    runtime.parse_hierarchical_tasks('**Level 1**\n- **Plan 1**: '+label)
    run('SHOW_HORIZON_ENTRIES(immediate)')
    choice=draft_selection()
    choice['horizons']['immediate']['current'][1]['action']='remove'
    digest=run(encode_preservation_draft_command(choice))['memory_command_results'][0]['readback']['draft_digest']
    return encode_preservation_publication_command(choice,digest),choice,digest

raw,choice,digest=publication_seed()
check('selective apply is admitted as a mutation and available to assistant command discovery',
      'APPLY_HORIZON_REFRESH' not in runtime.READONLY_OPERATOR_COMMANDS and runtime.is_external_mutation_command(raw)
      and 'APPLY_HORIZON_REFRESH' in runtime.ASSISTANT_MEMORY_COMMANDS)
field='pinned_immediate_actions';alias=runtime.agent_state.pinned_immediate_actions
retained=copy.deepcopy(runtime.agent_state.horizon_identity.rows[field][0])
result=run(raw,ingest=True)['memory_command_results'][0]
check('raw selective apply preserves retained metadata and list aliases',result['success'] and result['changed']
      and runtime.agent_state.horizon_identity.rows[field][0]==retained and runtime.agent_state.pinned_immediate_actions is alias
      and alias==['Operator retained','New incoming'])
check('publication receipt distinguishes current memory from explicit save',result['before']['version']!=result['after']['version']
      and not result['persistence']['saved'] and not result['readback']['durable'] and runtime.HORIZON_SYNC=='preserve')
before=preview_memory_state();bad=run(raw+'; SET_TIME_LOGGING(on)',False)
check('old apply snapshot rejects and stops tail',bad['blocked_commands'] and preview_memory_state()==before)
run('SET_TIME_LOGGING(off)')
bad=run('SET_TIME_LOGGING(on); APPLY_HORIZON_REFRESH(not-json,not-a-digest)',False)
check('malformed apply rejects before preceding batch effects',not bad['executed_commands'] and not runtime.TIME_LOGGING_ENABLED)

raw,choice,digest=publication_seed('Assistant incoming')
model(raw);result=runtime.runtime_state['last_memory_command_result']
check('model uses same handler and exact actor evidence',result['command']=='APPLY_HORIZON_REFRESH' and result['success']
      and result['actor']=='model:fixture-assistant'
      and runtime.agent_state.horizon_identity.rows[field][-1]['provenance']['origin']['actor']=='model:fixture-assistant')
run('SAVE_TASKS(selective-v3.json)');saved=copy.deepcopy(runtime.agent_state.horizon_identity.export());epoch=runtime.agent_state.horizon_identity.epoch
run('LOAD_TASKS(selective-v3.json)')
check('real v3 save reload retains selective identity/evidence and rotates epoch',runtime.agent_state.horizon_identity.export()==saved
      and runtime.agent_state.horizon_identity.epoch!=epoch and json.loads(Path('selective-v3.json').read_text())['schema_version']=='aurora_tasks_v3')

choice=draft_selection()
for row in choice['horizons']['immediate']['incoming']:row['action']='omit'
digest=run(encode_preservation_draft_command(choice))['memory_command_results'][0]['readback']['draft_digest']
raw=encode_preservation_publication_command(choice,digest);before=preview_memory_state()
unchanged=run(raw)['memory_command_results'][0]
check('actual no-op preserves identities and provenance',unchanged['success'] and not unchanged['changed']
      and unchanged['effect_status']=='unchanged' and preview_memory_state()==before)

raw,choice,digest=publication_seed('Duplicate incoming')
append_bridge_request(Path.cwd(),raw,raw=True,client_id='selective196',request_id='one-publication')
runtime.poll_external_inbox_messages();after=preview_memory_state()
first=runtime.get_mutation_admission_journal().reserve(raw,client_id='selective196',request_id='one-publication')
append_bridge_request(Path.cwd(),raw,raw=True,client_id='selective196',request_id='one-publication')
runtime.poll_external_inbox_messages()
check('exact duplicate reuses terminal publication without allocating new identities',preview_memory_state()==after
      and first['decision']=='duplicate_terminal' and first['terminal_receipt']['memory_command_results'][0]['success'])
conflict='UPDATE_PINNED_IMMEDIATE("Conflicting payload")'
append_bridge_request(Path.cwd(),conflict,raw=True,client_id='selective196',request_id='one-publication')
runtime.poll_external_inbox_messages()
check('conflicting identity cannot mutate the published horizon',preview_memory_state()==after
      and runtime.get_mutation_admission_journal().reserve(conflict,client_id='selective196',request_id='one-publication')['decision']=='request_conflict')
reopened=MutationAdmissionJournal(Path.cwd(),session_id='selective-fixture-reopen')
recovered=reopened.reserve(raw,client_id='selective196',request_id='one-publication')
check('journal reopen preserves exact terminal publication readback',recovered['decision']=='duplicate_terminal'
      and recovered['terminal_receipt']['memory_command_results']==first['terminal_receipt']['memory_command_results'])

raw,choice,digest=publication_seed('Uncertain incoming')
original_publish=runtime.publish_horizon_selection
def uncertain_publish(*a,**kw):raise HorizonPublicationUncertain('fixture restoration uncertainty')
runtime.publish_horizon_selection=uncertain_publish
try:
    append_bridge_request(Path.cwd(),raw,raw=True,client_id='selective196',request_id='uncertain-publication')
    runtime.poll_external_inbox_messages()
finally:runtime.publish_horizon_selection=original_publish
after=preview_memory_state()
failed=runtime.get_mutation_admission_journal().reserve(raw,client_id='selective196',request_id='uncertain-publication')
memory=failed['terminal_receipt']['memory_command_results'][0]
append_bridge_request(Path.cwd(),raw,raw=True,client_id='selective196',request_id='uncertain-publication')
runtime.poll_external_inbox_messages()
check('uncertain service result is preserved and duplicate never retries',not memory['success'] and memory['effect_status']=='failed_uncertain'
      and memory['changed'] is None and memory['no_automatic_replay'] and preview_memory_state()==after)

raw,choice,digest=publication_seed('Saved before acknowledgement')
terminal_writer=runtime.record_mutation_terminal_result
runtime.record_mutation_terminal_result=lambda receipt:False
try:
    append_bridge_request(Path.cwd(),raw,raw=True,client_id='selective196',request_id='lost-terminal')
    runtime.poll_external_inbox_messages()
finally:runtime.record_mutation_terminal_result=terminal_writer
run('SAVE_TASKS(selective-uncertain-v3.json)');saved=copy.deepcopy(runtime.agent_state.horizon_identity.export())
run('LOAD_TASKS(selective-uncertain-v3.json)');after=preview_memory_state()
reopened=MutationAdmissionJournal(Path.cwd(),session_id='selective-lost-terminal-reopen')
check('matching command receipt recovers a missing journal terminal after reopen and v3 load',
      reopened.reserve(raw,client_id='selective196',request_id='lost-terminal')['decision']=='duplicate_terminal'
      and runtime.agent_state.horizon_identity.export()==saved)

raw,choice,digest=publication_seed('Commit without any receipt')
admission=runtime.get_mutation_admission_journal().reserve(raw,client_id='selective196',request_id='no-receipt')
unacknowledged=runtime.execute_command_entry(dict(command=raw,is_user=True,source='external_operator',
    client_id='selective196',request_id='no-receipt',mutation_admission_id=admission['admission_id'],
    command_digest=admission['command_digest']))
check('cut-point fixture commits after admission but deliberately omits receipt ingestion',
      unacknowledged['memory_command_results'][0]['success'])
run('SAVE_TASKS(selective-no-receipt-v3.json)');saved=copy.deepcopy(runtime.agent_state.horizon_identity.export())
run('LOAD_TASKS(selective-no-receipt-v3.json)');after=preview_memory_state()
reopened=MutationAdmissionJournal(Path.cwd(),session_id='selective-no-receipt-reopen')
check('publication with neither terminal record remains uncertain after reopen and v3 load',
      reopened.reserve(raw,client_id='selective196',request_id='no-receipt')['decision']=='duplicate_uncertain'
      and runtime.agent_state.horizon_identity.export()==saved)
append_bridge_request(Path.cwd(),raw,raw=True,client_id='selective196',request_id='no-receipt')
runtime.poll_external_inbox_messages()
check('uncertain admitted request cannot replay after memory load',preview_memory_state()==after)

raw,choice,digest=publication_seed('Cancelled incoming');before=preview_memory_state()
with runtime.COMMAND_WORK.scope():
    runtime.COMMAND_WORK.cancel('before selective commit')
    cancelled=runtime.apply_horizon_refresh_command(raw.split('(',1)[1][:-1].split(','),True)
check('real cancellation before commit preserves memory',not cancelled['success'] and cancelled['cancelled']
      and cancelled['effect_status']=='not_started' and preview_memory_state()==before)
original_publish=runtime.publish_horizon_selection
def cancel_after_publish(*a,**kw):
    result=original_publish(*a,**kw);runtime.COMMAND_WORK.cancel('arrived after commit');return result
runtime.publish_horizon_selection=cancel_after_publish
try:
    with runtime.COMMAND_WORK.scope():
        result=runtime.execute_command_entry(dict(command=raw+'; SET_TIME_LOGGING(on)',is_user=True,source='user'))
finally:runtime.publish_horizon_selection=original_publish
check('post-commit cancellation retains applied memory receipt and stops remaining batch',
      result['memory_command_results'][0]['success'] and result['memory_command_results'][0]['changed']
      and result['memory_command_results'][0]['effect_status']=='applied' and not runtime.TIME_LOGGING_ENABLED
      and runtime.agent_state.pinned_immediate_actions==['Operator retained','Cancelled incoming'])
'''


if __name__ == '__main__':
    preview=draft_fixture.preview_fixture;hierarchy=preview.hierarchy_fixture
    bulk=hierarchy.bulk_fixture;recording=bulk.recording_fixture;fixture=recording.codec_fixture
    marker="check('native and provider paths remain disabled'"
    additions='\n'.join([recording.RECORDING,bulk.BULK,hierarchy.HIERARCHY,preview.PREVIEW,draft_fixture.DRAFT,PUBLICATION])
    scenarios=fixture.SCENARIOS.replace(marker,additions+'\n'+marker,1)
    scenarios=scenarios.replace("scope='synthetic service-created provenance; actual runtime command/save/load/admission paths; runtime recording not enabled'",
        "scope='selective publication raw/model/persisted receipts; duplicate/conflict/uncertainty; journal reopen and v3 load are not a full process restart'")
    fixture.harness.FIXTURE=fixture.CONTRACT_IMPORT_GUARD+fixture.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    print(json.dumps(fixture.harness.run_smoke(),indent=2))
