"""Guarded draft command parsing, raw/model receipts and unchanged mutation authority."""
import json
import offline_horizon_refresh_preview as preview_fixture

DRAFT = r'''
from aurora_horizon_draft_commands import encode_preservation_draft_command
from aurora_horizon_draft import SELECTION_SCHEMA
run('SET_HORIZON_SYNC(preserve); SET_HORIZON_PROVENANCE(off)')
runtime.agent_state.pinned_immediate_actions[:]=['Retain this operator plan']
runtime.parse_hierarchical_tasks('**Level 1**\n- **Plan 1**: Incoming plan')
run('SHOW_HORIZON_ENTRIES(immediate)')

def draft_selection():
    view=run('PREVIEW_HORIZON_REFRESH(immediate)')['memory_command_results'][0]['readback']
    return dict(schema_version=SELECTION_SCHEMA,snapshot_version=view['snapshot_version'],horizons={
        'immediate':dict(current=[dict(entry_id=r['entry_id'],entry_version=r['entry_version'],action='retain')
            for r in view['entries'] if r['kind']=='current'],
            incoming=[dict(index=r['candidate_index'],action='include') for r in view['entries'] if r['kind']=='incoming'],
            acknowledge=view['preservation_review']['horizons']['immediate']['reasons'])})

selection=draft_selection();raw=encode_preservation_draft_command(selection,limit=1)
before=preview_memory_state();epoch=runtime.agent_state.horizon_identity.epoch
receipt=run(raw,ingest=True)['memory_command_results'][0];view=receipt['readback']
check('draft command is explicitly read-only with no mutation admission',
      'DRAFT_HORIZON_REFRESH' in runtime.READONLY_OPERATOR_COMMANDS and not runtime.is_external_mutation_command(raw))
check('raw draft preserves source and all identities',preview_memory_state()==before and runtime.agent_state.horizon_identity.epoch==epoch)
check('draft receipt shows retained ID and paging without cached apply authority',view['entries'][0]['entry_id']==selection['horizons']['immediate']['current'][0]['entry_id']
      and view['omitted_after']==1 and not view['apply_supported'] and not view['draft_persisted'])
next_view=run(encode_preservation_draft_command(selection,offset=1,limit=1))['memory_command_results'][0]['readback']
check('paging rebuilds the same complete draft digest without allocating incoming IDs',next_view['draft_digest']==view['draft_digest']
      and next_view['entries'][0]['entry_id'] is None and next_view['entries'][0]['text']=='Incoming plan')
model(raw)
assistant=runtime.runtime_state['last_memory_command_result']
check('assistant command reaches the same draft and actor receipt',assistant['command']=='DRAFT_HORIZON_REFRESH' and assistant['success']
      and assistant['actor']=='model:fixture-assistant' and assistant['readback']['draft_digest']==view['draft_digest'] and preview_memory_state()==before)
run('SET_TIME_LOGGING(off)')
bad=run('SET_TIME_LOGGING(on); DRAFT_HORIZON_REFRESH(not-json)',False)
check('invalid draft syntax prevents preceding batch mutations',not bad['executed_commands'] and not runtime.TIME_LOGGING_ENABLED)
runtime.hierarchical_tasks[0][0]['notes']='new source evidence'
before=preview_memory_state();stale=run(raw+'; SET_TIME_LOGGING(on)',False)
check('stale draft failure stops following commands without memory changes',not stale['memory_command_results'][0]['success']
      and 'readback' not in stale['memory_command_results'][0] and stale['blocked_commands'] and not runtime.TIME_LOGGING_ENABLED and preview_memory_state()==before)
selection=draft_selection();raw=encode_preservation_draft_command(selection)
run('SET_HORIZON_SYNC(legacy)');before=preview_memory_state()
changed=run(raw,False)
check('changed effective policy invalidates selection',not changed['memory_command_results'][0]['success'] and preview_memory_state()==before)
run('SET_HORIZON_SYNC(preserve)')
selection=draft_selection();raw=encode_preservation_draft_command(selection)
runtime.agent_state.pinned_immediate_actions[:]=['Unobserved edit']
before=preview_memory_state();bad=run(raw,False)
check('draft does not silently reconcile out-of-sync identities',not bad['memory_command_results'][0]['success'] and preview_memory_state()==before)
with runtime.COMMAND_WORK.scope():
    runtime.COMMAND_WORK.cancel('fixture draft cancel')
    cancelled=runtime.draft_horizon_refresh_command(raw.split('(',1)[1][:-1].split(','),True)
check('cancelled draft omits successful readback',not cancelled['success'] and cancelled['cancelled'] and 'readback' not in cancelled and preview_memory_state()==before)
'''

if __name__=='__main__':
    hierarchy=preview_fixture.hierarchy_fixture;bulk=hierarchy.bulk_fixture;recording=bulk.recording_fixture;fixture=recording.codec_fixture
    marker="check('native and provider paths remain disabled'"
    additions='\n'.join([recording.RECORDING,bulk.BULK,hierarchy.HIERARCHY,preview_fixture.PREVIEW,DRAFT])
    scenarios=fixture.SCENARIOS.replace(marker,additions+'\n'+marker,1)
    scenarios=scenarios.replace("scope='synthetic service-created provenance; actual runtime command/save/load/admission paths; runtime recording not enabled'",
        "scope='read-only draft raw/model/persisted receipts, malformed/stale/cancelled failure and preceding provenance/publication/duplicate baseline'")
    fixture.harness.FIXTURE=fixture.CONTRACT_IMPORT_GUARD+fixture.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    print(json.dumps(fixture.harness.run_smoke(),indent=2))
