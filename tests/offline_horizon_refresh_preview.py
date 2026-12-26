"""Read-only preview through real raw/assistant command and receipt paths."""
import json
import offline_horizon_hierarchy_publication as hierarchy_fixture

PREVIEW = r'''
run('SET_HORIZON_PROVENANCE(off); SET_HORIZON_SYNC(preserve)')
runtime.agent_state.horizon_identity=None
runtime.agent_state.pinned_immediate_actions[:]=['Unknown retained plan']
runtime.parse_hierarchical_tasks('**Level 1**\n- **Plan 1**: Incoming plan')
def preview_memory_state():
    ledger=runtime.agent_state.horizon_identity
    return copy.deepcopy((runtime.hierarchical_tasks,{f:getattr(runtime.agent_state,f) for f in HORIZON_FIELDS.values()},ledger.export() if ledger else None))
before=preview_memory_state()
result=run('PREVIEW_HORIZON_REFRESH(immediate,0,20)',ingest=True)
readback=result['memory_command_results'][0]['readback']
check('new preview is registered as a read-only operator command','PREVIEW_HORIZON_REFRESH' in runtime.READONLY_OPERATOR_COMMANDS)
check('raw preview never creates a ledger or modifies horizon/source lists',preview_memory_state()==before and runtime.agent_state.horizon_identity is None)
check('preview reports unknown source lineage and hypothetical counts',readback['read_only'] and not readback['apply_supported']
      and readback['summaries']['immediate']['classifications']=={'unknown':1} and readback['summaries']['immediate']['incoming_candidates']==1)
model('PREVIEW_HORIZON_REFRESH(immediate,0,1)')
receipt=copy.deepcopy(runtime.runtime_state['last_memory_command_result'])
check('assistant can inspect bounded preview without applying anything',receipt['command']=='PREVIEW_HORIZON_REFRESH'
      and receipt['success'] and len(receipt['readback']['entries'])==1 and preview_memory_state()==before)
run('SET_HORIZON_PROVENANCE(record); SET_HORIZON_SYNC(legacy)')
runtime.parse_hierarchical_tasks('**Level 1**\n- **Plan 1**: Derived',sync_horizons=True)
row=entries()[0];run(edit(row,'Operator correction'))
runtime.parse_hierarchical_tasks('**Level 1**\n- **Plan 1**: Operator correction\n- **Plan 2**: Extra candidate')
before=preview_memory_state();readback=run('PREVIEW_HORIZON_REFRESH(immediate)')['memory_command_results'][0]['readback']
check('derived-then-explicit correction is retained as a candidate without guessing overlap identity',readback['entries'][0]['classification']=='explicit_correction'
      and readback['summaries']['immediate']['equal_text_overlap_pairs']==1 and not readback['summaries']['immediate']['overlap_is_identity'])
check('preview leaves versions and source evidence untouched',preview_memory_state()==before)
old_version=readback['snapshot_version']
again=run('PREVIEW_HORIZON_REFRESH(immediate)')['memory_command_results'][0]['readback']
check('identical read-only snapshots have stable comparison fingerprints',again['snapshot_version']==old_version)
runtime.hierarchical_tasks[0][0]['notes']='Changed source detail'
changed=run('PREVIEW_HORIZON_REFRESH(immediate)')['memory_command_results'][0]['readback']
check('source-only changes invalidate comparison fingerprint',changed['snapshot_version']!=old_version)
before=preview_memory_state();bad=run('UPDATE_NOTES("must not run"); PREVIEW_HORIZON_REFRESH(goals)',False)
check('invalid preview syntax rejects the batch before preceding effects',not bad['executed_commands'] and preview_memory_state()==before)
runtime.agent_state.pinned_immediate_actions[:]=['Unobserved direct replacement']
before=preview_memory_state();stale=run('PREVIEW_HORIZON_REFRESH(immediate)')['memory_command_results'][0]['readback']
check('out-of-sync identities are disclosed without repairing or reusing them',stale['summaries']['immediate']['metadata_status']=='out_of_sync'
      and stale['entries'][0]['entry_id'] is None and stale['entries'][0]['classification']=='unknown' and preview_memory_state()==before)
with runtime.COMMAND_WORK.scope():
    runtime.COMMAND_WORK.cancel('fixture preview cancel')
    cancelled=runtime.preview_horizon_refresh_command([],True)
check('cancelled preview has no successful readback or memory effects',not cancelled['success'] and cancelled['cancelled']
      and 'readback' not in cancelled and preview_memory_state()==before)
run('SET_HORIZON_PROVENANCE(off); SET_HORIZON_SYNC(preserve)')
'''

if __name__=='__main__':
    bulk=hierarchy_fixture.bulk_fixture;recording=bulk.recording_fixture;fixture=recording.codec_fixture
    marker="check('native and provider paths remain disabled'"
    scenarios=fixture.SCENARIOS.replace(marker,recording.RECORDING+'\n'+bulk.BULK+'\n'+hierarchy_fixture.HIERARCHY+'\n'+PREVIEW+'\n'+marker,1)
    scenarios=scenarios.replace("scope='synthetic service-created provenance; actual runtime command/save/load/admission paths; runtime recording not enabled'",
        "scope='read-only preview via shared raw/assistant/receipt paths, plus prior provenance/publication/duplicate baselines'")
    fixture.harness.FIXTURE=fixture.CONTRACT_IMPORT_GUARD+fixture.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    print(json.dumps(fixture.harness.run_smoke(),indent=2))
