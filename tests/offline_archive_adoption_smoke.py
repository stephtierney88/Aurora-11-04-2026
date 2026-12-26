"""Guarded production command-worker evidence for archive adoption; no native IO."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=r'''
    import copy
    from aurora_summary_context import encode_command,history_version
    from aurora_summary_runtime import workspace,execute as execute_summary,attached_messages
    from aurora_transcript_store import TranscriptStore
    from aurora_transcript_archive import TranscriptArchive
    from aurora_transcript_references import RangeReferences
    from unittest.mock import patch
    runtime.SEND_TO_MODEL=False
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    store=workspace(runtime)
    journal=TranscriptStore(Path('adoption-journal'));archive=TranscriptArchive(journal.root)
    for n in range(4):journal.append('fixture','test',dict(text='PRIVATE_ARCHIVE_SENTINEL_'+str(n)))
    sid=archive.seal('fixture')['segment']['handle']['segment_id'];refs=RangeReferences(archive)
    args=('fixture',sid,archive.catalog('fixture')['version'],2,3)
    p=refs.preview(*args);saved=refs.publish(*args,preview_hash=p['preview_hash']);path=saved['reference_file']
    before=store.snapshot();history=copy.deepcopy(list(runtime.get_chat_history_store()));init=runtime.init_prompt
    generation=runtime.MODEL_WORK.current().generation;calls_before=len(calls)
    def effect(op,**options):return operator(encode_command('CONTEXT_SOURCE',op=op,**options))['history_command_results'][0]
    preview=effect('preview_archive_reference',path=path)
    check('adoption preview via actual command worker succeeds',preview['success'])
    p=preview['archive_adoption'];check('preview leaves workspace version unchanged',store.snapshot()['version']==before['version'])
    check('preview receipt does not leak historical body','PRIVATE_ARCHIVE_SENTINEL' not in json.dumps(preview))
    options={k:p[k] for k in ('path','expected_version','reference_digest','preview_hash')}
    command=encode_command('CONTEXT_SOURCE',op='adopt_archive_reference',**options)
    denied=execute_summary(runtime,'CONTEXT_SOURCE',[command.split('(',1)[1][:-1]],False)
    check('model cannot adopt references',not denied['success'] and 'operator' in denied['reason'].lower())
    runtime.RUNTIME_SETTING_LOCKS['execution']=True
    denied=effect('adopt_archive_reference',**options)
    check('execution lock rejects adoption before publication',not denied['success'] and store.snapshot()['version']==before['version'])
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    adopted=effect('adopt_archive_reference',**options);source_id=adopted['source_id']
    check('operator adoption is reference only',adopted['success'] and adopted['effect_status']=='reference_only' and adopted['archive_adoption']['destination']=='reference')
    retained=[row for row in history if row.get('Exemption')!='PinnedInfo']
    current=list(runtime.get_chat_history_store())
    check('authored history and Init remain; ordinary command receipts may append',all(row in current for row in retained) and runtime.init_prompt==init)
    check('adoption does not attach or invalidate inference',not attached_messages(runtime) and runtime.MODEL_WORK.current().generation==generation)
    check('adoption invokes no provider',len(calls)==calls_before)
    duplicate=effect('adopt_archive_reference',**options)
    check('new command request preserves source deduplication',duplicate['success'] and duplicate['archive_adoption']['duplicate'] and len(store.snapshot()['records'])==len(before['records'])+1)
    tree=effect('reference_tree',source_ids=[source_id],depth=1)
    check('source appears in shared reference tree',tree['success'] and tree['reference_graph']['roots']==[source_id])
    search=effect('search',query='PRIVATE_ARCHIVE_SENTINEL',scope='selected',source_ids=[source_id],fields='text')
    check('explicit bounded source search is available',search['success'])
    read=effect('read',source_id=source_id,offset=0,limit=16000)
    check('explicit source read retains exact selected bodies','PRIVATE_ARCHIVE_SENTINEL_1' in read['text'] and 'PRIVATE_ARCHIVE_SENTINEL_0' not in read['text'])
    inspected=effect('inspect_archive_adoption',source_id=source_id)
    check('inspect reports registered immutable source',inspected['success'] and inspected['archive_adoption']['status']=='registered')
    (store.root/(source_id+'.txt')).write_text('changed',encoding='utf-8')
    inspected=effect('inspect_archive_adoption',source_id=source_id)
    check('inspect exposes corrupted artifact as uncertainty',inspected['success'] and inspected['archive_adoption']['status']=='uncertain')
    duplicate=effect('adopt_archive_reference',**options)
    check('duplicate corruption is not repaired or replayed',not duplicate['success'] and duplicate['effect_status']=='failed_uncertain' and (store.root/(source_id+'.txt')).read_text()=='changed')
'''


def run_smoke():
    marker='    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    fixture=continuation.SCENARIOS.replace(marker,SCENARIOS+'\n'+marker)
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+fixture
    return continuation.harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
