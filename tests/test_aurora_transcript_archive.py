import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import aurora_transcript_archive as module
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_catalog import normalize_catalog, search_segments, compression_preview
from aurora_transcript_store import TranscriptStore

ROOT=Path(__file__).resolve().parents[1]


class TranscriptArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-export-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(self.store.root)
        self.store.append('chat','baseline',{'entries':[],'reason':'recording_started'})
        self.store.append('chat','mutation_intent',{'text':'ORIGINAL'},operation_id='operation-one')
        self.store.append('chat','mutation_applied',{'applied':True},operation_id='operation-one')
        self.store.append('chat','mutation_intent',{'text':'still pending'},operation_id='pending-two')

    def publish(self,start=1,end=3,**kwargs):return self.archive.seal('chat',start,end,**kwargs)

    def test_preview_has_no_archive_write_and_explicit_bounds(self):
        before=self.store.verify('chat');preview=self.archive.preview('chat',1,3)
        self.assertEqual(preview['status'],'preview');self.assertFalse(preview['creates_archive_files'])
        self.assertFalse(self.archive.root.exists());self.assertEqual(self.store.verify('chat'),before)
        for start,end in ((0,2),(True,2),(4,2),(1,5),(1,False)):
            with self.subTest(start=start,end=end),self.assertRaises(ValueError):self.archive.preview('chat',start,end)
        with patch.object(module,'MAX_BYTES',100):
            with self.assertRaisesRegex(ValueError,'32 MiB'):self.archive.preview('chat')

    def test_publish_search_and_read_verify_originals_and_links(self):
        before=self.store.verify('chat')
        receipt=self.publish(metadata={'title':'Example chat','description':'Synthetic transcript','keywords':['fixture'],
            'segment_title':'Goal correction','segment_keywords':['goals']})
        sid=receipt['segment']['handle']['segment_id']
        catalog=self.archive.catalog('chat')['catalog']
        self.assertEqual(normalize_catalog(catalog),catalog)
        hit=search_segments(catalog,'goals fixture')['hits'][0]
        self.assertEqual(hit['transcript_export']['file_name'],sid+'.jsonl')
        page=self.archive.read_segment('chat',sid,limit=1)
        self.assertEqual(page['next_after'],1);self.assertEqual(page['events'][0]['seq'],1)
        page=self.archive.read_segment('chat',sid,after=1,limit=10)
        self.assertEqual([e['seq'] for e in page['events']],[2,3]);self.assertIsNone(page['next_after'])
        self.assertEqual(page['events'][0]['payload']['text'],'ORIGINAL');self.assertFalse(page['journal_opened'])
        self.assertEqual(self.store.verify('chat'),before)
        planned=compression_preview(catalog,dict(mode='on_seal',min_bytes=0),now=catalog['segments'][0]['sealed_at'])
        self.assertFalse(planned['execution_ready']);self.assertEqual(planned['candidate_count'],1)

    def test_exact_repeat_is_byte_identical_even_after_source_appends(self):
        first=self.publish();sid=first['segment']['handle']['segment_id'];path=self.archive.root/(sid+'.jsonl')
        before=path.read_bytes();index=self.archive.catalog_path('chat').read_bytes()
        self.store.append('chat','test',{'later':True})
        repeated=self.publish()
        self.assertEqual(repeated['status'],'already_published');self.assertEqual(repeated['sha256'],first['sha256'])
        self.assertEqual(path.read_bytes(),before);self.assertEqual(self.archive.catalog_path('chat').read_bytes(),index)

    def test_pending_and_cross_range_outcomes_are_explicit(self):
        first=self.publish(1,2);a=first['segment']['transcript_export']
        self.assertEqual(a['unresolved_intents_at_end'],1)
        second=self.publish(3,4);b=second['segment']['transcript_export']
        self.assertEqual(b['external_outcomes'],1);self.assertEqual(b['unresolved_intents_at_end'],1)
        self.assertEqual(first['segment']['coverage'],'partial')
        self.assertEqual(self.store.verify('chat')['unresolved_intents'],1)

    def test_overlap_refuses_and_nonoverlapping_earlier_insert_keeps_identity(self):
        later=self.publish(3,4);sid=later['segment']['handle']['segment_id']
        with self.assertRaisesRegex(ValueError,'overlaps'):self.publish(2,3)
        self.publish(1,2)
        catalog=self.archive.catalog('chat')['catalog']
        self.assertEqual(catalog['segments'][1]['segment_id'],sid)
        self.assertEqual([r['ordinal'] for r in catalog['segments']],[1,2])

    def test_invalid_metadata_refuses_before_publishing(self):
        for metadata in ({'unknown':True},{'title':'x'*161},{'keywords':['x']*13}):
            with self.subTest(metadata=metadata),self.assertRaises(ValueError):self.publish(metadata=metadata)
        self.assertFalse(list(self.archive.root.glob('*.jsonl')))
        first=self.publish(metadata={'title':'First','segment_title':'Original'})
        with self.assertRaisesRegex(ValueError,'metadata differs'):self.publish(metadata={'title':'Other'})
        with self.assertRaisesRegex(ValueError,'metadata differs'):self.publish(metadata={'segment_title':'Other'})
        self.assertEqual(self.publish()['sha256'],first['sha256'])

    def test_metadata_rename_keeps_handle_and_reverification(self):
        first=self.publish();sid=first['segment']['handle']['segment_id']
        catalog=self.archive.catalog('chat')['catalog'];catalog['title']='Renamed';catalog['segments'][0]['keywords']=['revised']
        self.archive.catalog_path('chat').write_text(json.dumps(catalog),encoding='utf-8')
        self.assertEqual(self.archive.read_segment('chat',sid)['segment']['handle'],first['segment']['handle'])

    def test_catalogue_or_body_tamper_and_missing_body_refuse(self):
        first=self.publish();sid=first['segment']['handle']['segment_id'];path=self.archive.root/(sid+'.jsonl')
        original=path.read_bytes();path.write_bytes(original.replace(b'ORIGINAL',b'CHANGED!'))
        with self.assertRaises(ValueError):self.archive.read_segment('chat',sid)
        with self.assertRaises(ValueError):self.publish()
        self.assertIn(b'CHANGED!',path.read_bytes())  # No automatic repair/overwrite.
        path.write_bytes(original)
        catalog=self.archive.catalog('chat')['catalog'];catalog['segments'][0]['sha256']='0'*64
        self.archive.catalog_path('chat').write_text(json.dumps(catalog),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'integrity mismatch'):self.archive.read_segment('chat',sid)
        path.unlink()
        with self.assertRaises(FileNotFoundError):self.archive.read_segment('chat',sid)

    def test_archive_reader_does_not_need_source_database(self):
        first=self.publish();sid=first['segment']['handle']['segment_id']
        self.store.path.rename(self.store.path.with_suffix('.unavailable'))
        self.assertEqual(self.archive.read_segment('chat',sid)['status'],'verified')

    def test_corrupt_source_prefix_prevents_publication(self):
        with self.store.connection(write=True) as db:
            db.execute('DROP TRIGGER immutable_update');db.execute("UPDATE events SET payload='{}' WHERE seq=1")
        with self.assertRaisesRegex(ValueError,'chain mismatch'):self.publish(3,4)
        self.assertFalse(self.archive.root.exists())

    def test_frozen_export_does_not_absorb_concurrent_appends(self):
        verify=module.verify_event;added=[]
        def append_during_read(event,*args):
            if not added:
                added.append(True);self.store.append('chat','test',{'concurrent':True})
            return verify(event,*args)
        with patch.object(module,'verify_event',side_effect=append_during_read):result=self.archive.preview('chat')
        self.assertEqual(result['header']['end_seq'],4);self.assertEqual(result['header']['source_head_seq'],4)
        self.assertEqual(self.store.verify('chat')['verified_events'],5)

    def test_cancellation_before_work_and_before_catalogue_leaves_no_false_link(self):
        def cancel():raise RuntimeError('cancelled')
        with self.assertRaisesRegex(RuntimeError,'cancelled'):self.publish(check=cancel)
        self.assertFalse(self.archive.root.exists())
        publish=module.publish_file
        def cancel_index(path,*a,**k):
            if path.name.startswith('catalog-'):raise RuntimeError('cancelled before catalogue')
            return publish(path,*a,**k)
        with patch.object(module,'publish_file',side_effect=cancel_index):
            with self.assertRaisesRegex(RuntimeError,'cancelled'):self.publish()
        self.assertFalse(self.archive.catalog_path('chat').exists())
        self.assertEqual(self.publish()['status'],'linked_existing_object')

    def test_failed_catalogue_replace_keeps_previous_catalogue_and_retry_adopts(self):
        self.publish(1,2);before=self.archive.catalog_path('chat').read_bytes()
        with patch.object(module.os,'replace',side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):self.publish(3,4)
        self.assertEqual(self.archive.catalog_path('chat').read_bytes(),before)
        self.assertFalse(list(self.archive.root.glob('*.pending')))
        self.assertEqual(self.publish(3,4)['status'],'linked_existing_object')

    def test_unlinked_object_cannot_forge_coverage_or_observed_head(self):
        publish=module.publish_file
        def stop_index(path,*a,**k):
            if path.name.startswith('catalog-'):raise OSError('interrupted catalogue')
            return publish(path,*a,**k)
        with patch.object(module,'publish_file',side_effect=stop_index):
            with self.assertRaises(OSError):self.publish(1,2)
        path=next(self.archive.root.glob('*.jsonl'));original=path.read_bytes()
        for field,value in [('unresolved_intents_at_end',0),('source_head_hash','0'*64),('history_gaps_in_prefix',5)]:
            lines=original.splitlines(keepends=True);header=json.loads(lines[0]);header[field]=value
            path.write_bytes((module.canonical(header)+'\n').encode()+b''.join(lines[1:]))
            with self.subTest(field=field),self.assertRaises(ValueError):self.publish(1,2)
            self.assertFalse(self.archive.catalog_path('chat').exists())
        path.write_bytes(original);self.assertEqual(self.publish(1,2)['status'],'linked_existing_object')

    def test_catalogue_change_during_object_write_is_not_overwritten(self):
        self.publish(1,2);publish=module.publish_file
        def change_index(path,*a,**k):
            publish(path,*a,**k)
            if path.suffix=='.jsonl':
                catalog=self.archive._catalog('chat')[0];catalog['title']='Concurrent metadata edit'
                self.archive.catalog_path('chat').write_text(json.dumps(catalog),encoding='utf-8')
        with patch.object(module,'publish_file',side_effect=change_index):
            with self.assertRaisesRegex(ValueError,'changed during export'):self.publish(3,4)
        self.assertEqual(self.archive.catalog('chat')['catalog']['title'],'Concurrent metadata edit')
        self.assertEqual(len(self.archive.catalog('chat')['catalog']['segments']),1)

    def test_exclusive_publication_and_shared_reader_gate(self):
        first=self.publish();sid=first['segment']['handle']['segment_id']
        with RecordingGate(self.archive.root,exclusive=True):
            with self.assertRaises(OSError):self.publish()
            with self.assertRaises(OSError):self.archive.read_segment('chat',sid)
        self.assertEqual(self.publish()['status'],'already_published')

    def test_unsafe_locator_and_pagination_rejected(self):
        first=self.publish();sid=first['segment']['handle']['segment_id']
        with self.assertRaises(ValueError):self.archive.read_segment('chat','../escape')
        for options in ({'limit':0},{'limit':True},{'max_bytes':1},{'after':-1}):
            with self.subTest(options=options),self.assertRaises(ValueError):self.archive.read_segment('chat',sid,**options)
        catalog=self.archive.catalog('chat')['catalog'];catalog['segments'][0]['transcript_export']['file_name']='../../outside.jsonl'
        with self.assertRaises(ValueError):normalize_catalog(catalog)

    def test_crash_after_object_or_index_publication_has_explicit_safe_retry(self):
        script="""import os,sys
import aurora_transcript_archive as m
original=m.publish_file
def crash(path,*a,**k):
    original(path,*a,**k)
    if (sys.argv[2]=='object' and path.suffix=='.jsonl') or (sys.argv[2]=='catalogue' and path.name.startswith('catalog-')):os._exit(73)
m.publish_file=crash
m.TranscriptArchive(sys.argv[1],sys.argv[3]).seal('chat',1,3)
"""
        for phase in ('object','catalogue'):
            archive=TranscriptArchive(self.store.root,self.root/phase)
            result=subprocess.run([sys.executable,'-c',script,str(self.store.root),phase,str(archive.root)],cwd=ROOT,
                capture_output=True,timeout=10,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,73,result.stderr)
            self.assertEqual(archive.catalog_path('chat').exists(),phase=='catalogue')
            receipt=archive.seal('chat',1,3)
            self.assertEqual(receipt['status'],'linked_existing_object' if phase=='object' else 'already_published')
            self.assertEqual(archive.read_segment('chat',receipt['segment']['handle']['segment_id'])['status'],'verified')
            self.assertFalse(list(archive.root.glob('*.pending')))

    def test_cli_defaults_to_preview_and_publishes_only_explicitly(self):
        cmd=[sys.executable,str(ROOT/'tools/export_transcript_archive.py'),str(self.store.root),'chat','--end','3']
        options=dict(capture_output=True,text=True,timeout=10,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        preview=subprocess.run(cmd,**options)
        self.assertEqual(preview.returncode,0,preview.stderr);self.assertEqual(json.loads(preview.stdout)['status'],'preview')
        self.assertFalse(self.archive.root.exists())
        published=subprocess.run(cmd+['--publish','--title','CLI fixture'],**options)
        self.assertEqual(published.returncode,0,published.stderr);self.assertEqual(json.loads(published.stdout)['status'],'published')
        catalog=self.archive.catalog_path('chat')
        search=subprocess.run([sys.executable,'-X','utf8',str(ROOT/'tools/preview_transcript_archive.py'),str(catalog),'--query','CLI'],**options)
        self.assertEqual(search.returncode,0,search.stderr);self.assertEqual(json.loads(search.stdout)['total'],1)

    def test_maximum_event_segment_and_cross_boundary_continuation(self):
        store=TranscriptStore(self.root/'larger');archive=TranscriptArchive(store.root)
        store.append('long','baseline',{'entries':[]})
        for n in range(2050):
            store.append('long','mutation_intent',{'text':'synthetic event '*24,'n':n},operation_id='op-'+str(n))
            store.append('long','mutation_applied',{'applied':True},operation_id='op-'+str(n))
        with self.assertRaisesRegex(ValueError,'event bound'):archive.preview('long')
        before=store.verify('long');first=archive.seal('long',1,4000);second=archive.seal('long',4001,4101)
        self.assertEqual(first['segment']['transcript_export']['unresolved_intents_at_end'],1)
        self.assertEqual(second['segment']['transcript_export']['external_outcomes'],1)
        self.assertEqual(second['segment']['transcript_export']['unresolved_intents_at_end'],0)
        sid=first['segment']['handle']['segment_id'];after=0;count=0
        while True:
            page=archive.read_segment('long',sid,after=after,limit=1000)
            count+=len(page['events'])
            if page['next_after'] is None:break
            after=page['next_after']
        self.assertEqual(count,4000);self.assertEqual(store.verify('long'),before)


if __name__=='__main__':unittest.main()
