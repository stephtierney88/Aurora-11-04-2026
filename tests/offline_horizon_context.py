"""G2 preview through actual model/operator/inbox commands in a guarded source copy."""
import json
import offline_horizon_extension as previous
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE


EXTRA = r'''
import aurora_horizon_context as context_preview

def preview_context(args=''):
    return run('PREVIEW_HORIZON_CONTEXT('+args+')')['memory_command_results'][0]['readback']

run('SET_HORIZON_EXTENSION(enabled); UPDATE_PINNED_SHORT_TERM("short source"); UPDATE_LONG_TERM_CONTEXT("long source")')
update(dict(kind='clear',horizon='near'))
update(dict(kind='clear',horizon='extra_long'))
update(dict(kind='append',horizon='near',text='UNIQUE_NEAR_PREVIEW_311',goal_uid=runtime.tasks_list[0].uid))
update(dict(kind='append',horizon='extra_long',text='UNIQUE_EXTRA_PREVIEW_311'))
runtime.update_pinned_information()
old_task=runtime.build_horizon_extension_source();old_extension=extension()
old_aliases={key:id(getattr(runtime.agent_state,key)) for key in runtime.HORIZON_FIELDS.values()}
old_pinned=next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo')['content']['text']
old_epoch=runtime.agent_state.horizon_extension.epoch
p=preview_context()
check('candidate has frozen source token and explicit nonactivation',p['snapshot_version']==view()['snapshot_version'] and p['preview_only'] and not p['prompt_inclusion'])
check('preview uses independent row and text bounds',p['options']==dict(view='full',rows_per_bucket=5,max_chars=8000) and len(p['text'])<=8000)
check('extension data actually present only in candidate', 'UNIQUE_NEAR_PREVIEW_311' in p['text'] and 'UNIQUE_EXTRA_PREVIEW_311' in p['text'])
check('real snapshot still uses legacy four horizons','UNIQUE_NEAR_PREVIEW_311' not in runtime.build_agent_state_snapshot())
check('PinnedInfo byte content unchanged',old_pinned==next(r for r in runtime.get_chat_history_store() if r.get('Exemption')=='PinnedInfo')['content']['text'])
check('preview preserves source stores aliases and epoch',old_task==runtime.build_horizon_extension_source() and old_extension==extension() and old_epoch==runtime.agent_state.horizon_extension.epoch and old_aliases=={key:id(getattr(runtime.agent_state,key)) for key in runtime.HORIZON_FIELDS.values()})
check('candidate accounting includes actual text',p['candidate_accounting']['estimated_input_tokens']>0)
check('preview is readonly shared-admission command',not runtime.is_external_mutation_command('PREVIEW_HORIZON_CONTEXT()'))
collapsed=preview_context('collapsed,1,8000')
check('collapsed overlap preserves native choice and discloses cap',collapsed['shown_by_native']['near']==1 and collapsed['omitted_by_cap']['short']==1)
run('SET_HORIZON_EXTENSION(off)')
disabled=preview_context('collapsed,1,8000')
check('disabled extension does not steal short quota',disabled['shown_by_native']['short']==1 and disabled['omitted_by_disabled']['near']==1)
check('disable leaves retained extension untouched',extension()==old_extension)
run('SET_HORIZON_EXTENSION(enabled)')
small=preview_context('full,5,512')
check('small budget does not partially show large source rows',small['shown_count']==0 and small['omitted_count']==sum(small['native_counts'].values()))
model('PREVIEW_HORIZON_CONTEXT(collapsed,2,4096)')
model_result=runtime.runtime_state['last_memory_command_result']
check('model can invoke readonly preview',model_result['success'] and model_result['command']=='PREVIEW_HORIZON_CONTEXT' and model_result['readback']['options']['view']=='collapsed')
before=extension();run('PREVIEW_HORIZON_CONTEXT(full,33,8000); UPDATE_NOTES("must not run311")',False)
check('bad preview stops dependent batch tail',extension()==before and 'must not run311' not in runtime.agent_state.notes)
append_bridge_request(Path.cwd(),'PREVIEW_HORIZON_CONTEXT(full,5,8000)',raw=True,client_id='preview311',request_id='preview-once')
runtime.poll_external_inbox_messages()
check('actual external inbox produces preview receipt',runtime.runtime_state['last_memory_command_result']['command']=='PREVIEW_HORIZON_CONTEXT' and runtime.runtime_state['last_memory_command_result']['success'])
actual=context_preview.preview_horizon_context
def changed_source(*a,**k):
    result=actual(*a,**k)
    runtime.agent_state.notes.append('reentrant synthetic semantic change311')
    return result
with patch.object(context_preview,'preview_horizon_context',side_effect=changed_source):
    rejected=run('PREVIEW_HORIZON_CONTEXT()',False)['memory_command_results'][0]
check('changed source cannot publish stale preview',rejected['effect_status']=='not_started' and 'readback' not in rejected)
runtime.agent_state.notes.remove('reentrant synthetic semantic change311')
def cancel_during(*a,**k):raise WorkCancelled('synthetic preview cancellation311')
with patch.object(context_preview,'preview_horizon_context',side_effect=cancel_during):
    cancelled=run('PREVIEW_HORIZON_CONTEXT()',False)['memory_command_results'][0]
check('cancelled preparation has no candidate',cancelled['cancelled'] and 'readback' not in cancelled and extension()==before)
def failed_accounting(*a,**k):raise RuntimeError('synthetic candidate accounting failure311')
with patch.object(context_preview,'inspect_payload',side_effect=failed_accounting):
    failed=run('PREVIEW_HORIZON_CONTEXT()',False)['memory_command_results'][0]
check('accounting failure is a readonly rejection not an uncertain write',failed['effect_status']=='not_started' and failed['changed'] is False and 'readback' not in failed)
check('no provider input or capture unpaused',not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES and not Path('forbidden-native-input.txt').exists())
'''


def run_smoke():
    scenarios=previous.SCENARIOS.replace("Path('proof.json').write_text",EXTRA+"\nPath('proof.json').write_text")
    scenarios=scenarios.replace('guarded imported runtime, actual command/model/settings/profile/inbox/save/load paths; no real-main restart or GUI',
        'guarded imported runtime; previous103 checks plus context-preview model/operator/inbox, budgets, frozen source, legacy parity and failures; no real-main restart or GUI')
    harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+scenarios
    return harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
