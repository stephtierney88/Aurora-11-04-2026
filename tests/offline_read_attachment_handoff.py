"""Verified model read -> explicit attachment -> accounted request; guarded fake provider."""
import json
import offline_selected_source_reads as reads
from offline_runtime_smoke import CONTRACT_FIXTURE,CONTRACT_IMPORT_GUARD

SCENARIOS=r'''
from aurora_attachment_views import options_from_read
from aurora_summary_context import encode_command
from aurora_summary_runtime import execute as summary_execute
from aurora_navigation_context import prepare_navigation

def context_effect(op,**options):
    receipt=operator(encode_command('CONTEXT_SOURCE',op=op,**options))
    return receipt['history_command_results'][0]

proof={}
try:
    store=workspace(runtime)
    original=store.create('UNREAD_PREFIX_155|VERIFIED_地図_155|UNREAD_SUFFIX_155','Excerpt handoff fixture')
    sid=original['id'];start=original['text'].index('VERIFIED');end=original['text'].index('|UNREAD_SUFFIX')
    nav=preview_workspace_navigation(store,[sid])
    operator('SET_SELECTED_SOURCE_READS(selected)');operator('SET_NAVIGATION_CONTEXT('+configuration_from_preview(nav)+')')
    receipt=model_read(command(nav,sid,start,end),'VERIFIED_地図_155')
    options=options_from_read(receipt['history_command_results'][0]);before=store.snapshot()['version'];original_bytes=(store.root/(sid+'.json')).read_bytes()
    p=context_effect('preview_attachment',**options)
    check('read handoff preview is exact and nonmutating',p['success'] and store.snapshot()['version']==before and not store.attachments() and p['text'].endswith(original['text'][start:end]))
    check('preview omits unselected body and includes read identity','UNREAD_PREFIX_155' not in p['text'] and 'UNREAD_SUFFIX_155' not in p['text'] and nav['source']['version'] in p['text'])
    raw=encode_command('CONTEXT_SOURCE',op='preview_attachment',**options)
    denied=summary_execute(runtime,'CONTEXT_SOURCE',[raw.split('(',1)[1][:-1]],False)
    check('model read permission does not grant attachment authority',not denied['success'])
    selected=p['attachment_preview'];apply=dict(**selected['selector'],**{k:selected[k] for k in ('expected_version','source_digest','preview_hash')})
    runtime.RUNTIME_SETTING_LOCKS['execution']=True
    blocked=context_effect('apply_attachment',**apply)
    check('execution lock preserves unapplied state',not blocked['success'] and store.snapshot()['version']==before)
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    raw=encode_command('CONTEXT_SOURCE',op='apply_attachment',**apply);generation=runtime.MODEL_WORK.current().generation
    append_bridge_request(Path.cwd(),raw,raw=True,client_id='handoff155',request_id='apply155')
    runtime.poll_external_inbox_messages();drain()
    check('real bridge apply has terminal receipt',recent[-1]['success'] and recent[-1]['history_command_results'][0]['effect_status']=='applied')
    check('apply invalidates pending inference generation',runtime.MODEL_WORK.current().generation>generation)
    version=store.snapshot()['version'];check('saved projection exactly matches preview',store.attachments()[0][1]['text']==p['text'] and version==selected['after_version'])
    append_bridge_request(Path.cwd(),raw,raw=True,client_id='handoff155',request_id='apply155');runtime.poll_external_inbox_messages();drain()
    decision=runtime.get_mutation_admission_journal().reserve(raw,client_id='handoff155',request_id='apply155')
    check('duplicate apply suppressed by original authority',decision['decision']=='duplicate_terminal' and store.snapshot()['version']==version)
    try:prepare_navigation(runtime.CONTEXT_NAVIGATION)
    except ValueError:pass
    else:raise AssertionError('Applying attachment must not silently refresh navigation selection')
    check('stale read handoff cannot preview itself again',not context_effect('preview_attachment',**options)['success'])
    operator('SET_NAVIGATION_CONTEXT({"mode":"off"})')
    reply[0]='Inspected the explicitly attached excerpt.'
    check('accounted excerpt turn dispatched',input_turn('Use the selected excerpt only.'))
    payload=packets[-1]
    rows=[m for m in payload['messages'] if str(m.get('content','')).startswith('Explicit pinned source:')]
    check('one exact excerpt attached without omitted body',len(rows)==1 and rows[0]['content'].endswith(original['text'][start:end]) and 'UNREAD_PREFIX_155' not in json.dumps(payload) and 'UNREAD_SUFFIX_155' not in json.dumps(payload))
    audit=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['wire'];entry=next(r for r in audit['rows'] if r.get('source_id')==sid)
    check('wire accounting identifies original and verified read',entry['attachment_mode']=='excerpt' and entry['source_digest']==original['digest'] and entry['read_source_version']==options['read_evidence']['version'] and entry['read_content_sha256']==options['read_evidence']['content_sha256'])
    check('source bytes and record count unchanged',original_bytes==(store.root/(sid+'.json')).read_bytes() and len(store.snapshot()['records'])==1)
    context_effect('attach',source_id=sid,destination='pinned',expected_version=store.snapshot()['version'])
    check('legacy attach still restores full original',store.attachments()[0][1]['text']==original['text'] and 'attachment_view' not in store.attachments()[0][1])
    p=context_effect('preview_attachment',source_id=sid,destination='reference',mode='pointer')['attachment_preview']
    context_effect('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    check('existing reference destination removes inclusion',not store.attachments())
    proof=dict(status='passed',checks=checks,check_count=len(checks),fake_requests=len(packets),real_api_calls=0,native_calls=0)
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False;runtime.set_agent_running(False)
    worker.join(2);assert not worker.is_alive();assert not runtime.MODEL_IO.busy
Path('proof.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
'''


def run_smoke():
    old=reads.harness.FIXTURE
    try:
        reads.harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+reads.baseline.SETUP+reads.SCENARIOS.split('proof={}',1)[0]+SCENARIOS
        return reads.harness.run_smoke()
    finally:reads.harness.FIXTURE=old


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
