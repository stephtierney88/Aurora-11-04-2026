import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_store import TranscriptStore
from aurora_transcript_explorer import browse,TranscriptJob,catalog_identity

ROOT=Path(__file__).resolve().parents[1]


class TranscriptExplorerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-explorer-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(self.store.root)
        for n in range(25):self.store.append('fixture','test',{'text':'BODY_ONLY_SENTINEL '+str(n)})
        first=self.archive.seal('fixture',1,20,metadata={'title':'Trip','segment_title':'Opening','segment_keywords':['start']})
        self.sid=first['segment']['handle']['segment_id'];self.second=self.archive.seal('fixture',21,25,metadata={'segment_title':'Finish'})
        self.archive.compress_segment('fixture',self.sid,publish=True,minimum_savings_percent=0)
        self.request=dict(operation='catalog',catalog_file='catalog-fixture.json')
        self.version=self.archive.catalog('fixture')['version']

    def test_metadata_only_search_presence_and_dates(self):
        with patch.object(TranscriptArchive,'read_segment',side_effect=AssertionError('body read')):
            result=browse(self.archive.root,dict(self.request,query='start',limit=1))
            self.assertEqual(result['total'],1);self.assertEqual(result['hits'][0]['presence'],{'plain':'present_unverified','gzip':'present_unverified'})
            self.assertEqual(browse(self.archive.root,dict(self.request,query='BODY_ONLY_SENTINEL'))['total'],0)
            self.assertEqual(browse(self.archive.root,dict(self.request,start='2100-01-01T00:00:00Z'))['total'],0)
            with self.assertRaises(ValueError):browse(self.archive.root,dict(self.request,start='2026-01-01'))
        self.assertNotIn('BODY_ONLY_SENTINEL',json.dumps(result));self.assertFalse(result['body_searched'])

    def test_page_version_and_rename_staleness(self):
        result=browse(self.archive.root,dict(self.request,limit=1));self.assertEqual(result['next_offset'],1)
        index=self.archive.catalog('fixture')['catalog'];index['title']='Renamed'
        self.archive.catalog_path('fixture').write_text(json.dumps(index),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'changed'):browse(self.archive.root,dict(self.request,offset=1,expected_version=self.version))
        self.assertEqual(browse(self.archive.root,self.request)['title'],'Renamed')

    def test_navigation_preview_fences_version_and_preserves_archive_evidence(self):
        draft=dict(version=1,conversation_id='fixture',chapters=[dict(chapter_id='chapter-1',title='Opening',
            ranges=[dict(segment_id=self.sid,start_seq=2,end_seq=5)])],collections=[])
        request=dict(operation='navigation_preview',catalog_file='catalog-fixture.json',
            expected_version=self.version,draft=draft)
        before={p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()}
        with patch.object(TranscriptArchive,'read_segment',side_effect=AssertionError('body read')), \
             patch('aurora_transcript_references.inspect_file',side_effect=AssertionError('reference read')):
            result=browse(self.archive.root,request)
        self.assertEqual(result['catalog_version'],self.version);self.assertEqual(result['total'],1)
        self.assertNotIn('BODY_ONLY_SENTINEL',json.dumps(result));self.assertFalse(result['published'])
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()})
        for change in ({'expected_version':None},{'expected_version':'0'*64},{'write':True}):
            with self.subTest(change=change),self.assertRaises(ValueError):browse(self.archive.root,dict(request,**change))
        job=TranscriptJob(self.archive.root,request,timeout=10)
        try:
            deadline=time.monotonic()+12;result=job.poll()
            while result is None and time.monotonic()<deadline:time.sleep(.01);result=job.poll()
            self.assertIsNotNone(result);self.assertEqual(result['total'],1)
            self.assertTrue(result['owned_resources_closed'])
        finally:job.cancel()
        self.assertIsNotNone(job.process.poll());self.assertFalse(any(t.is_alive() for t in job.threads))

    def read_request(self,**extra):
        return dict(operation='read',catalog_file='catalog-fixture.json',expected_version=self.version,segment_id=self.sid,**extra)

    def test_verified_read_and_gzip_match_without_mutation(self):
        before={p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()}
        plain=browse(self.archive.root,self.read_request(limit=3));gzip=browse(self.archive.root,self.read_request(limit=3,representation='gzip'))
        self.assertEqual(plain['events'],gzip['events']);self.assertEqual(plain['next_after'],3)
        self.assertIn('BODY_ONLY_SENTINEL',json.dumps(plain));self.assertFalse(plain['journal_opened'])
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()})
        self.assertEqual(browse(self.archive.root,self.read_request(after=19))['events'][0]['seq'],20)

    def test_missing_and_corrupt_objects_visible_without_implicit_fallback(self):
        (self.archive.root/(self.sid+'.jsonl')).unlink()
        card=browse(self.archive.root,self.request)['hits'][0];self.assertEqual(card['presence']['plain'],'missing')
        with self.assertRaises(FileNotFoundError):browse(self.archive.root,self.read_request())
        self.assertEqual(browse(self.archive.root,self.read_request(representation='gzip'))['status'],'ok')
        (self.archive.root/(self.sid+'.jsonl.gz')).write_bytes(b'bad')
        self.assertEqual(browse(self.archive.root,self.request)['hits'][0]['presence']['gzip'],'present_unverified')
        with self.assertRaises(ValueError):browse(self.archive.root,self.read_request(representation='gzip'))

    def test_exact_path_and_options_are_required(self):
        for value in ('../catalog-fixture.json','catalog-../fixture.json','other.json',None,'catalog-.json'):
            with self.subTest(value=value),self.assertRaises(ValueError):catalog_identity(value)
        for request in (dict(self.request,operation='delete'),dict(self.request,unexpected=True),
                        dict(self.read_request(),expected_version=None),dict(self.request,limit=101)):
            with self.subTest(request=request),self.assertRaises(ValueError):browse(self.archive.root,request)

    def test_version_change_during_read_refuses_success(self):
        original=TranscriptArchive.read_segment
        def changed(archive,*args,**kwargs):
            result=original(archive,*args,**kwargs);result['catalog_version']='changed';return result
        with patch.object(TranscriptArchive,'read_segment',changed):
            with self.assertRaisesRegex(ValueError,'changed during read'):browse(self.archive.root,self.read_request())

    def test_hidden_worker_result_error_and_cancellation_close_resources(self):
        for request in (self.request,self.read_request(representation='gzip'),dict(self.request,operation='execute')):
            job=TranscriptJob(self.archive.root,request,timeout=10)
            try:
                deadline=time.monotonic()+12;result=job.poll()
                while result is None and time.monotonic()<deadline:time.sleep(.01);result=job.poll()
                self.assertIsNotNone(result);self.assertTrue(result['owned_resources_closed'])
                self.assertEqual(result['status'],'error' if request['operation']=='execute' else 'ok')
            finally:job.cancel()
            self.assertIsNotNone(job.process.poll());self.assertFalse(any(t.is_alive() for t in job.threads))
        job=TranscriptJob(self.archive.root,self.read_request(),timeout=10)
        result=job.cancel();self.assertEqual(result['status'],'cancelled');self.assertTrue(result['owned_resources_closed'])
        self.assertIsNotNone(job.process.poll())


if __name__=='__main__':unittest.main()
