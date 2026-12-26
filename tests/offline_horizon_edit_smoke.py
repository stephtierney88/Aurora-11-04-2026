"""Run existing everyday-command coverage plus exact horizon edits, fully offline."""
import json
import offline_basic_commands_smoke as base
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE


EDIT_SCENARIOS = r'''
# New optional text edits leave compatibility stores and receipt authority intact.
run('UPDATE_MID_TERM_CONTEXT("First exact plan;Neighbor plan;Third plan")')
row=entries()[0];target=entries('goals')[0]
run('LINK_HORIZON_GOAL('+row['entry_id']+','+row['version']+','+target['goal_uid']+')')
before=entries();row=before[0]
def edit_command(item,text):
    return 'EDIT_HORIZON_ENTRY('+item['entry_id']+','+item['version']+','+json.dumps(text)+')'
text='Check east, then west; move_up(4) is a note, not an action'
command=edit_command(row,text)
check('new edit classified as assistant memory and external mutation',
      runtime.classify_assistant_command(command)=='memory' and runtime.is_external_mutation_command(command))
result=run(command,ingest=True)['memory_command_results'][0];after=entries()
check('exact runtime edit preserves neighbors identity and goal link',after[1:]==before[1:] and
      after[0]['entry_id']==row['entry_id'] and after[0]['goal_uid']==row['goal_uid'] and after[0]['text']==text)
check('receipt records before after revision and literal punctuation',result['before']['text']==row['text'] and
      result['after']['revision']==row['revision']+1 and result['after']['text']==text and result['goal_link_preserved'])
notes_before=list(runtime.notes)
stale=run(command+'; UPDATE_NOTES("stale tail must not run")',False)
check('stale edit blocks tail with no further mutation',stale['blocked_commands'] and
      stale['memory_command_results'][0]['effect_status']=='not_started' and runtime.notes==notes_before and entries()==after)
noop=run(edit_command(after[0],text))['memory_command_results'][0]
check('no-op edit preserves current revision',not noop['changed'] and entries()==after)
run('SET_TIME_LOGGING(off)')
invalid=run('SET_TIME_LOGGING(on); '+edit_command(after[0],''),False)
check('invalid edit rejects batch before earlier setting takes effect',not invalid['executed_commands'] and not runtime.TIME_LOGGING_ENABLED)
model(edit_command(after[1],'Assistant edits one neighbor'))
updated=entries()
check('assistant command edits only exact neighbor',updated[0]==after[0] and updated[1]['text']=='Assistant edits one neighbor'
      and updated[1]['entry_id']==after[1]['entry_id'] and updated[2]==after[2])
run('SET_GOAL_SAVE_FORMAT(versioned); SAVE_TASKS(edited-identity.json)')
run('LOAD_TASKS(edited-identity.json)')
restored=entries()
check('edited runtime v2 roundtrip retains identity link text and revision',all(
      all(a[key]==b[key] for key in ('entry_id','goal_uid','text','revision')) for a,b in zip(updated,restored)))
run(edit_command(updated[0],'Pre-load token must fail'),False)
check('pre-load edit does not apply after reload',entries()==restored)
row=restored[0];original_work=runtime.COMMAND_WORK
runtime.COMMAND_WORK=SimpleNamespace(current=lambda:SimpleNamespace(check=cancelled_check))
try:
    result=runtime.execute_horizon_identity_command('EDIT_HORIZON_ENTRY',[row['entry_id'],row['version'],'Cancelled edit'])
finally:
    runtime.COMMAND_WORK=original_work
check('cancelled edit leaves text link and neighbors intact',result['cancelled'] and not result['changed'] and entries()==restored)
barrier,outcomes=threading.Barrier(3),[]
def competing_edit(text):
    barrier.wait(timeout=2)
    outcomes.append(runtime.execute_horizon_identity_command('EDIT_HORIZON_ENTRY',[row['entry_id'],row['version'],text]))
workers=[threading.Thread(target=competing_edit,args=(text,),daemon=True) for text in ('Concurrent A','Concurrent B')]
for worker in workers:worker.start()
barrier.wait(timeout=2)
for worker in workers:worker.join(2)
check('concurrent same-version edits apply exactly once',len(outcomes)==2 and sum(r['success'] for r in outcomes)==1
      and all(not worker.is_alive() for worker in workers))
check('competing edit does not touch neighbors or link',entries()[1:]==restored[1:] and entries()[0]['goal_uid']==row['goal_uid'])
from aurora_control_plane import append_bridge_request
row=entries()[0];raw=edit_command(row,'Durable inbox edit')
append_bridge_request(Path.cwd(),raw,raw=True,client_id='edit182',request_id='one-edit')
runtime.poll_external_inbox_messages()
delivered=entries()
check('external inbox edit uses normal mutation admission',delivered[0]['text']=='Durable inbox edit')
append_bridge_request(Path.cwd(),raw,raw=True,client_id='edit182',request_id='one-edit')
runtime.poll_external_inbox_messages()
decision=runtime.get_mutation_admission_journal().reserve(raw,client_id='edit182',request_id='one-edit')
check('duplicate inbox edit retains original terminal evidence without re-execution',decision['decision']=='duplicate_terminal' and entries()==delivered)
conflict=edit_command(delivered[0],'Changed payload must not run')
append_bridge_request(Path.cwd(),conflict,raw=True,client_id='edit182',request_id='one-edit')
runtime.poll_external_inbox_messages()
decision=runtime.get_mutation_admission_journal().reserve(conflict,client_id='edit182',request_id='one-edit')
check('same request with changed payload conflicts without edits',decision['decision']=='request_conflict' and entries()==delivered)
run('SET_GOAL_SAVE_FORMAT(legacy); SAVE_TASKS(edited-legacy.json)')
legacy=json.loads(Path('edited-legacy.json').read_text(encoding='utf-8'))
check('legacy file keeps edited text without sidecar',legacy['mid_term_context']==runtime.mid_term_context and 'horizon_identity' not in legacy)
'''


if __name__=='__main__':
    marker="check('no native or network guard was touched'"
    assert base.SCENARIOS.count(marker)==1
    scenarios=base.SCENARIOS.replace(marker,EDIT_SCENARIOS+'\n'+marker)
    harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    print(json.dumps(harness.run_smoke(),indent=2))
