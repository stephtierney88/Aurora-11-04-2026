"""Sealed export/read/catalogue checks on guarded production-worker recordings."""
import json
import offline_transcript_smoke as transcript

SCENARIOS=r'''
    from aurora_transcript_archive import TranscriptArchive
    from aurora_transcript_catalog import search_segments
    import hashlib
    archive=TranscriptArchive(recorder.store.root)
    cid=recorder.conversation_id
    source_before=recorder.store.verify(cid)
    history_before=copy.deepcopy(list(runtime.get_chat_history_store()))
    journal=runtime.get_mutation_admission_journal()
    admission_args=dict(client_id='archive-fixture',request_id='reserved-before-export',command_name='PIN')
    journal.reserve('PIN(admission remains uncertain)',**admission_args)
    admission_path=Path(runtime.mutation_admission_log_path)
    admission_before=admission_path.read_bytes()
    preview=archive.preview(cid)
    check('export preview is source-only and bounded',preview['status']=='preview' and not archive.root.exists())
    sealed=archive.seal(cid,1,preview['header']['end_seq'],metadata={'title':'Guarded runtime transcript',
        'description':'Synthetic command worker coverage','keywords':['fixture','handoff'],'segment_title':'Commands and compaction'})
    check('verified sealed export published',sealed['status']=='published')
    sid=sealed['segment']['handle']['segment_id']
    catalog=archive.catalog(cid)['catalog']
    found=search_segments(catalog,'handoff compaction')
    check('catalogue search exposes exact export locator',found['total']==1 and found['hits'][0]['transcript_export']['file_name']==sid+'.jsonl')
    rows=[];after=0
    while True:
        page=archive.read_segment(cid,sid,after=after,limit=13)
        rows.extend(page['events'])
        if page['next_after'] is None:break
        after=page['next_after']
    original=recorder.store.read(cid,limit=1000)['events']
    check('paged sealed history exactly matches journal',rows==original)
    check('export retains original edits and omits image pixels','DURABLE_ORIGINAL_SENTINEL' in json.dumps(rows) and 'DURABLE_EDITED_SENTINEL' in json.dumps(rows) and 'PRIVATE_IMAGE_BYTES' not in json.dumps(rows))
    check('existing publication is idempotent',archive.seal(cid,1,preview['header']['end_seq'])['status']=='already_published')
    plain_path=archive.root/(sid+'.jsonl');plain_before=plain_path.read_bytes()
    packed_preview=archive.compress_segment(cid,sid,minimum_savings_percent=0)
    check('compression preview verifies without publishing',packed_preview['status']=='preview' and not (archive.root/(sid+'.jsonl.gz')).exists())
    packed=archive.compress_segment(cid,sid,publish=True,minimum_savings_percent=0)
    check('verified gzip sibling published',packed['status']=='published' and packed['original_preserved'])
    check('compression preserves original sealed bytes',plain_path.read_bytes()==plain_before)
    packed_rows=[];after=0
    while True:
        packed_page=archive.read_segment(cid,sid,after=after,limit=13,representation='gzip')
        packed_rows.extend(packed_page['events'])
        if packed_page['next_after'] is None:break
        after=packed_page['next_after']
    check('gzip pages reconstruct identical original events',packed_rows==original)
    compressed_index=archive.catalog_path(cid).read_bytes()
    check('compression repeat is idempotent',archive.compress_segment(cid,sid,publish=True,minimum_savings_percent=0)['status']=='already_published' and archive.catalog_path(cid).read_bytes()==compressed_index)
    check('plain reader and reexport remain compatible',archive.read_segment(cid,sid)['representation']=='plain' and archive.seal(cid,1,preview['header']['end_seq'])['status']=='already_published')
    check('catalogue search exposes gzip alongside original',search_segments(archive.catalog(cid)['catalog'],'handoff')['hits'][0]['transcript_export']['gzip_copy']['file_name']==sid+'.jsonl.gz')
    check('export never changed active history',list(runtime.get_chat_history_store())==history_before)
    check('export never changed source journal',recorder.store.verify(cid)==source_before)
    check('export never changed mutation admission evidence',admission_path.read_bytes()==admission_before)
    reopened=runtime.MutationAdmissionJournal(runtime.script_directory,session_id='archive-fixture-reopened')
    check('uncertain duplicates remain suppressed after archive',reopened.reserve('PIN(admission remains uncertain)',**admission_args)['decision']=='duplicate_uncertain')
    check('changed duplicate payload remains a conflict',reopened.reserve('PIN(changed payload)',**admission_args)['decision']=='request_conflict')
    check('legacy setting remains available after export',runtime.TRANSCRIPT_MODE=='legacy' and operator('PIN(legacy after sealed export)')['success'])
    check('legacy activity does not alter sealed bytes',archive.read_segment(cid,sid)['sha256']==sealed['sha256'])
'''


def run_smoke():
    original=transcript.SCENARIOS
    try:
        transcript.SCENARIOS=original+'\n'+SCENARIOS
        return transcript.run_smoke()
    finally:transcript.SCENARIOS=original


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
