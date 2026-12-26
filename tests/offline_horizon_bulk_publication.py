"""Real command/admission bulk writes with native/provider paths forbidden."""
import json
import offline_horizon_provenance_recording as recording_fixture

BULK = r'''
run('SET_HORIZON_PROVENANCE(record)')
prior=list(runtime.agent_state.pinned_immediate_actions)
run('UPDATE_PINNED_IMMEDIATE("First plan; Second plan")');rows=entries();origin=rows[0]['provenance']['origin']
check('operator whole replacement records actual actor and pre-write store digest',origin['actor']=='operator'
      and origin['source_version']=='sha256:'+__import__('hashlib').sha256(json.dumps(prior,ensure_ascii=False,separators=(',',':')).encode()).hexdigest())
before=copy.deepcopy(rows)
run('UPDATE_PINNED_IMMEDIATE("First plan; Second plan")')
check('same text replacement keeps IDs and evidence timestamps',entries()==before)
model('UPDATE_PINNED_IMMEDIATE("Assistant whole replacement")');rows=entries()
check('model replacement records model actor through normal command path',rows[0]['provenance']['origin']['actor']=='model:fixture-assistant')
run('SAVE_TASKS(bulk-recorded.json); LOAD_TASKS(bulk-recorded.json)')
check('bulk evidence survives actual v3 save reload',entries()[0]['provenance']==rows[0]['provenance']
      and json.loads(Path('bulk-recorded.json').read_text())['schema_version']=='aurora_tasks_v3')
raw='UPDATE_PINNED_IMMEDIATE("Duplicate-safe replacement")'
append_bridge_request(Path.cwd(),raw,raw=True,client_id='bulk186',request_id='one-replacement')
runtime.poll_external_inbox_messages();delivered=entries()
append_bridge_request(Path.cwd(),raw,raw=True,client_id='bulk186',request_id='one-replacement')
runtime.poll_external_inbox_messages()
check('bulk duplicate reuses first entry identities and evidence',entries()==delivered
      and runtime.get_mutation_admission_journal().reserve(raw,client_id='bulk186',request_id='one-replacement')['decision']=='duplicate_terminal')
conflict='UPDATE_PINNED_IMMEDIATE("conflicting replacement")'
append_bridge_request(Path.cwd(),conflict,raw=True,client_id='bulk186',request_id='one-replacement')
runtime.poll_external_inbox_messages()
check('bulk conflicting request cannot replace recorded rows',entries()==delivered
      and runtime.get_mutation_admission_journal().reserve(conflict,client_id='bulk186',request_id='one-replacement')['decision']=='request_conflict')
runtime.append_memory_store(runtime.agent_state.pinned_immediate_actions,['New append'])
check('append preserves text semantics and avoids claiming retained authorship',runtime.agent_state.pinned_immediate_actions==['Duplicate-safe replacement','New append']
      and all('provenance' not in row for row in entries()))
before=entries();stores=list(runtime.agent_state.pinned_immediate_actions);factory=runtime.make_write_evidence
def fail_evidence(*args,**kwargs):raise ValueError('fixture invalid bulk evidence')
runtime.make_write_evidence=fail_evidence
try:run('UPDATE_PINNED_IMMEDIATE("Must not publish")',False)
finally:runtime.make_write_evidence=factory
check('real handler evidence failure preserves text and ledger',runtime.agent_state.pinned_immediate_actions==stores and entries()==before)
with runtime.COMMAND_WORK.scope():
    runtime.COMMAND_WORK.cancel('fixture cancelled bulk publication')
    try:runtime.replace_memory_store(runtime.agent_state.pinned_immediate_actions,['Cancelled replacement'])
    except runtime.WorkCancelled:pass
    else:raise AssertionError('cancelled bulk write did not reject')
check('cancelled bulk publication preserves both state pieces',runtime.agent_state.pinned_immediate_actions==stores and entries()==before)
run('SET_HORIZON_SYNC(preserve)');runtime.hierarchical_tasks[:]=[[{'description':'must stay frozen'}]]
runtime.sync_action_horizons_from_hierarchical_tasks()
check('recording does not change preserve synchronization',entries()==before)
run('SET_HORIZON_SYNC(legacy)');runtime.sync_action_horizons_from_hierarchical_tasks()
check('hierarchy retains legacy behavior with optional known source recording',runtime.agent_state.pinned_immediate_actions==['must stay frozen']
      and entries()[0]['provenance']['origin']['kind']=='hierarchy')
run('SET_HORIZON_PROVENANCE(off); UPDATE_PINNED_IMMEDIATE("Legacy after recording")')
check('off retains old bulk path without false attribution',all('provenance' not in row for row in entries()))
'''

if __name__=='__main__':
    fixture=recording_fixture.codec_fixture
    marker="check('native and provider paths remain disabled'"
    scenarios=fixture.SCENARIOS.replace(marker,recording_fixture.RECORDING+'\n'+BULK+'\n'+marker,1)
    scenarios=scenarios.replace("scope='synthetic service-created provenance; actual runtime command/save/load/admission paths; runtime recording not enabled'",
        "scope='optional exact/link/bulk/hierarchy recording; atomic list/ledger preparation; append unattributed'")
    fixture.harness.FIXTURE=fixture.CONTRACT_IMPORT_GUARD+fixture.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    print(json.dumps(fixture.harness.run_smoke(),indent=2))
