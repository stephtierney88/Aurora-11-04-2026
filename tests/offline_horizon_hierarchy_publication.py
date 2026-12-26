"""Guarded real response, hierarchy snapshot/publication and v3 round-trip."""
import json
import offline_horizon_bulk_publication as bulk_fixture

HIERARCHY = r'''
run('SET_HORIZON_PROVENANCE(record); SET_HORIZON_SYNC(legacy); SET_HIERARCHY_DISPATCH(advisory)')
def hierarchy_text(prefix):
    return '\n'.join('**Level '+str(n)+'**\n- **Plan 1**: '+prefix+' '+str(n) for n in range(1,6))
def hierarchy_snapshot():
    return (copy.deepcopy(runtime.hierarchical_tasks), {f:list(getattr(runtime.agent_state,f)) for f in HORIZON_FIELDS.values()},
            runtime.horizon_identity_state().export())
with runtime.history_actor_scope('model:hierarchy-fixture'):
    runtime.process_assistant_response('Hierarchical Tasks:\n'+hierarchy_text('Derived'))
rows=entries();source=copy.deepcopy(runtime.hierarchical_tasks)
version='sha256:'+__import__('hashlib').sha256(json.dumps(source,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
check('normal assistant response publishes five levels into four horizons',runtime.agent_state.pinned_immediate_actions==['Derived 1']
      and runtime.agent_state.long_term_context==['Derived 4','Derived 5'] and len(source)==5)
check('each derived entry records the same frozen source version and actual caller',all(row['provenance']['origin']['source_version']==version
      and row['provenance']['origin']['source_id']=='hierarchical_tasks' and row['provenance']['origin']['actor']=='model:hierarchy-fixture' for row in rows))
check('advisory response never dispatches descriptive hierarchy',not runtime.get_pending_command_store())
runtime.process_assistant_response('Hierarchical Tasks:\n'+hierarchy_text('Derived'))
check('repeat identical response keeps all IDs and evidence times',entries()==rows)
runtime.parse_hierarchical_tasks(runtime.construct_hierarchical_tasks_text(),sync_horizons=True)
check('rendered descriptive hierarchy round-trips its original Plan type and source',runtime.hierarchical_tasks==source and entries()==rows)
runtime.parse_hierarchical_tasks(hierarchy_text('Derived')+'\n- **Notes**: source metadata changed',sync_horizons=True)
check('metadata-only source update keeps last materialization evidence',entries()==rows and runtime.hierarchical_tasks[-1][0]['notes']=='source metadata changed')
run('SAVE_TASKS(hierarchy-recorded.json); LOAD_TASKS(hierarchy-recorded.json)')
loaded=entries()
check('real hierarchy and provenance v3 round-trip preserves evidence but rotates edit versions',
      [r['provenance'] for r in loaded]==[r['provenance'] for r in rows] and loaded[0]['version']!=rows[0]['version']
      and runtime.hierarchical_tasks[-1][0]['notes']=='source metadata changed')
before=hierarchy_snapshot();factory=runtime.make_write_evidence
def bad_source(*a,**k):return dict(factory(*a,**k),source_version=3)
runtime.make_write_evidence=bad_source
try:
    try:runtime.process_assistant_response('Hierarchical Tasks:\n'+hierarchy_text('Reject'))
    except ValueError:pass
    else:raise AssertionError('invalid evidence accepted')
finally:runtime.make_write_evidence=factory
check('failed real response publication preserves hierarchy plus all horizons and metadata',hierarchy_snapshot()==before)
with runtime.COMMAND_WORK.scope():
    runtime.COMMAND_WORK.cancel('fixture hierarchy cancel')
    try:runtime.parse_hierarchical_tasks(hierarchy_text('Cancelled'),sync_horizons=True)
    except runtime.WorkCancelled:pass
    else:raise AssertionError('cancelled hierarchy accepted')
check('cancelled hierarchy retains complete prior source and projection',hierarchy_snapshot()==before)
run('SET_HORIZON_SYNC(preserve)');runtime.parse_hierarchical_tasks(hierarchy_text('Frozen projection'),sync_horizons=True)
check('preserve updates hierarchy source without changing any horizon metadata',hierarchy_snapshot()[1:]==before[1:]
      and runtime.hierarchical_tasks[0][0]['description']=='Frozen projection 1')
run('SET_HORIZON_SYNC(legacy); SET_HORIZON_PROVENANCE(off)');runtime.sync_action_horizons_from_hierarchical_tasks()
check('off refresh preserves legacy text but does not invent provenance',runtime.agent_state.pinned_immediate_actions==['Frozen projection 1']
      and all('provenance' not in row for row in entries()))
run('SET_HORIZON_PROVENANCE(record)');old=entries()
runtime.sync_action_horizons_from_hierarchical_tasks()
check('enabling recording cannot retroactively attribute identical derived text',entries()==old)
runtime.parse_hierarchical_tasks('',sync_horizons=True)
check('empty hierarchy clears four legacy projections without orphan metadata',runtime.hierarchical_tasks==[] and entries()==[])
run('SET_HORIZON_PROVENANCE(off); SET_HORIZON_SYNC(preserve)')
'''

if __name__=='__main__':
    recording=bulk_fixture.recording_fixture;fixture=recording.codec_fixture
    marker="check('native and provider paths remain disabled'"
    scenarios=fixture.SCENARIOS.replace(marker,recording.RECORDING+'\n'+bulk_fixture.BULK+'\n'+HIERARCHY+'\n'+marker,1)
    scenarios=scenarios.replace("scope='synthetic service-created provenance; actual runtime command/save/load/admission paths; runtime recording not enabled'",
        "scope='known hierarchy snapshot/publication and response path; source plus four horizons; legacy/preserve and duplicate authority retained'")
    fixture.harness.FIXTURE=fixture.CONTRACT_IMPORT_GUARD+fixture.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    print(json.dumps(fixture.harness.run_smoke(),indent=2))
