"""Archive model read -> durable reference/adoption -> explicit accounted attachment."""
import json
import offline_selected_source_reads as reads
from offline_runtime_smoke import CONTRACT_FIXTURE,CONTRACT_IMPORT_GUARD

SCENARIOS=r'''
from aurora_transcript_references import options_from_read
from aurora_transcript_explorer import browse
from aurora_summary_context import encode_command,SummaryWorkspace
from aurora_summary_runtime import execute as summary_execute

def effect(op,**options):return operator(encode_command('CONTEXT_SOURCE',op=op,**options))['history_command_results'][0]

proof={}
try:
    store=workspace(runtime);journal=TranscriptStore(Path.cwd()/'archive-handoff156');archive=TranscriptArchive(journal.root)
    for n in range(1,5):journal.append('fixture','test',dict(text='ARCHIVE_EVENT_156_'+str(n)))
    sid=archive.seal('fixture')['segment']['handle']['segment_id']
    nav=preview_archive_navigation(archive,'fixture',[sid]);originals={p:p.read_bytes() for p in archive.root.iterdir() if p.is_file()}
    operator('SET_SELECTED_SOURCE_READS(selected)');operator('SET_NAVIGATION_CONTEXT('+configuration_from_preview(nav)+')')
    receipt=model_read(command(nav,sid,2,3),'ARCHIVE_EVENT_156_2')
    options=options_from_read(receipt['history_command_results'][0]);request={k:v for k,v in options.items() if k!='location'}
    preview=browse(archive.root,dict(request,operation='reference_preview'))
    check('reference preview neither publishes nor attaches',not list(archive.root.glob('transcript-reference-*')) and not store.attachments())
    saved=browse(archive.root,dict(request,operation='reference_publish',preview_hash=preview['preview_hash']))
    check('publication retains exact read provenance',saved['status']=='published' and preview['payload']['read_evidence']==options['read_evidence'])
    adopted_preview=effect('preview_archive_reference',path=saved['reference_file']);p=adopted_preview['archive_adoption']
    args={k:p[k] for k in ('path','expected_version','reference_digest','preview_hash')}
    raw=encode_command('CONTEXT_SOURCE',op='adopt_archive_reference',**args)
    denied=summary_execute(runtime,'CONTEXT_SOURCE',[raw.split('(',1)[1][:-1]],False)
    check('model read does not grant adoption authority',not denied['success'])
    generation=runtime.MODEL_WORK.current().generation
    adopted=effect('adopt_archive_reference',**args);source_id=adopted['source_id']
    check('adoption is reference only and leaves inference generation',adopted['success'] and not store.attachments() and runtime.MODEL_WORK.current().generation==generation)
    check('duplicate adoption does not add a record',effect('adopt_archive_reference',**args)['archive_adoption']['duplicate'] and len(store.snapshot()['records'])==1)
    p=effect('preview_attachment',source_id=source_id,destination='pinned',mode='full')['attachment_preview']
    apply=dict(p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    runtime.RUNTIME_SETTING_LOCKS['execution']=True
    check('execution lock rejects attachment',not effect('apply_attachment',**apply)['success'] and not store.attachments())
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    raw=encode_command('CONTEXT_SOURCE',op='apply_attachment',**apply)
    append_bridge_request(Path.cwd(),raw,raw=True,client_id='handoff156',request_id='apply156');runtime.poll_external_inbox_messages();drain()
    check('explicit attachment has terminal receipt',recent[-1]['success'])
    version=store.snapshot()['version']
    append_bridge_request(Path.cwd(),raw,raw=True,client_id='handoff156',request_id='apply156');runtime.poll_external_inbox_messages();drain()
    decision=runtime.get_mutation_admission_journal().reserve(raw,client_id='handoff156',request_id='apply156')
    check('original request duplicate suppression preserved',decision['decision']=='duplicate_terminal' and store.snapshot()['version']==version)
    operator('SET_NAVIGATION_CONTEXT({"mode":"off"})');reply[0]='Inspected the selected historical events.'
    check('accounted attachment request dispatches',input_turn('Use the historical event reference.'))
    payload=packets[-1];rows=[m for m in payload['messages'] if str(m.get('content','')).startswith('Explicit pinned source:')]
    check('only exact events in attached body',len(rows)==1 and 'ARCHIVE_EVENT_156_2' in rows[0]['content'] and 'ARCHIVE_EVENT_156_3' in rows[0]['content'] and 'ARCHIVE_EVENT_156_1' not in json.dumps(payload) and 'ARCHIVE_EVENT_156_4' not in json.dumps(payload))
    entry=next(r for r in runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['wire']['rows'] if r.get('source_id')==source_id)
    check('actual request rows retain archive and read lineage',entry['archive_reference_id']==saved['reference_id'] and entry['archive_event_range']=='2-3' and entry['archive_read_content_sha256']==options['read_evidence']['content_sha256'] and entry['archive_read_source_version']==nav['source']['version'])
    check('restart reproduces same attached source',SummaryWorkspace(store.root).attachments()==store.attachments())
    check('all original sealed and catalogue bytes unchanged',all(path.read_bytes()==raw for path,raw in originals.items()))
    p=effect('preview_attachment',source_id=source_id,destination='reference',mode='pointer')['attachment_preview']
    effect('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    check('reference detach preserves stored evidence',not store.attachments() and store.read(source_id)['provenance']['archive_reference']['payload']['read_evidence']==options['read_evidence'])
    check('native guards unused',not Path('forbidden-native-input.txt').exists())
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
