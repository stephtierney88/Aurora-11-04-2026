import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import aurora_transcript_references as module
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_store import TranscriptStore
from aurora_transcript_explorer import browse,TranscriptJob
from aurora_recording_gate import RecordingGate

ROOT=Path(__file__).resolve().parents[1]


class RangeReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-reference-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(self.store.root)
        for n in range(1,8):self.store.append('fixture','test',{'text':'DISTINCT_EVENT_'+str(n)})
        sealed=self.archive.seal('fixture');self.sid=sealed['segment']['handle']['segment_id']
        self.archive.compress_segment('fixture',self.sid,publish=True,minimum_savings_percent=0)
        self.version=self.archive.catalog('fixture')['version'];self.refs=module.RangeReferences(self.archive)
        self.args=('fixture',self.sid,self.version,3,5)

    def preview(self,**kwargs):return self.refs.preview(*self.args,**kwargs)
    def publish(self,p=None,**kwargs):return self.refs.publish(*self.args,preview_hash=(p or self.preview())['preview_hash'],**kwargs)

    def test_preview_exact_range_without_mutation_or_neighbor_contents(self):
        before={p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()}
        p=self.preview();self.assertEqual([r['seq'] for r in p['payload']['events']],[3,4,5]);self.assertEqual(p['event_count'],3)
        self.assertNotIn('DISTINCT_EVENT_2',json.dumps(p));self.assertNotIn('DISTINCT_EVENT_6',json.dumps(p))
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()})
        self.assertEqual(p['payload']['source']['time_basis'],'recorded_at')

    def test_publish_inspect_preserves_every_existing_file_and_journal(self):
        before={p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()};journal=self.store.verify('fixture')
        p=self.preview(metadata={'title':'Decision','keywords':['movement']});result=self.publish(p,metadata={'title':'Decision','keywords':['movement']})
        self.assertEqual(result['status'],'published');self.assertTrue(result['source_revalidated'])
        saved=self.refs.inspect(result['reference_id']);self.assertEqual(saved['record']['payload'],p['payload'])
        self.assertFalse(saved['source_revalidated']);self.assertTrue(saved['created_at'])
        for name,raw in before.items():self.assertEqual((self.archive.root/name).read_bytes(),raw)
        self.assertEqual(self.store.verify('fixture'),journal);self.assertFalse((self.root/'aurora_context_workspace').exists())

    def test_exact_repeat_is_idempotent_and_conflicting_selection_refuses(self):
        p=self.preview();r=self.publish(p);path=Path(r['reference_file']);raw=path.read_bytes()
        repeated=self.publish(p);self.assertEqual(repeated['status'],'already_published');self.assertEqual(path.read_bytes(),raw)
        with self.assertRaisesRegex(ValueError,'conflicts'):self.publish(p,metadata={'title':'different'})
        self.assertEqual(len(list(self.archive.root.glob('transcript-reference-*'))),1)

    def test_gzip_and_plain_match_events_but_keep_explicit_provenance(self):
        plain=self.preview();packed=self.preview(representation='gzip');self.assertEqual(plain['payload']['events'],packed['payload']['events'])
        self.assertNotEqual(plain['reference_id'],packed['reference_id']);self.assertEqual(packed['payload']['source']['file_name'],self.sid+'.jsonl.gz')
        r=self.publish(packed,representation='gzip');self.assertEqual(r['selection']['representation'],'gzip')
        (self.archive.root/(self.sid+'.jsonl.gz')).unlink()
        with self.assertRaises(FileNotFoundError):self.preview(representation='gzip')

    def test_read_saved_reference_and_duplicate_without_source_replay(self):
        p=self.preview();r=self.publish(p)
        self.archive.catalog_path('fixture').unlink();(self.archive.root/(self.sid+'.jsonl')).unlink()
        self.assertEqual(self.refs.inspect(r['reference_id'])['status'],'verified')
        self.assertFalse(self.publish(p)['source_revalidated']);self.assertEqual(self.publish(p)['status'],'already_published')

    def test_stale_catalogue_and_wrong_preview_reject(self):
        p=self.preview()
        with self.assertRaisesRegex(ValueError,'Preview differs'):self.refs.publish(*self.args,preview_hash='0'*64)
        c=self.archive.catalog('fixture')['catalog'];c['title']='Changed';self.archive.catalog_path('fixture').write_text(json.dumps(c),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Catalogue changed'):self.publish(p)
        self.assertFalse(list(self.archive.root.glob('transcript-reference-*')))

    def test_corruption_outside_selected_range_still_refuses(self):
        path=self.archive.root/(self.sid+'.jsonl');raw=path.read_bytes().replace(b'DISTINCT_EVENT_7',b'CORRUPT_EVENT__7');path.write_bytes(raw)
        with self.assertRaises(ValueError):self.preview()

    def test_range_type_bounds_labels_and_representation_errors(self):
        for start,end in ((0,2),(True,2),(5,3),(1,101),(1,8),(1.0,3)):
            with self.subTest(start=start,end=end),self.assertRaises(ValueError):self.refs.preview('fixture',self.sid,self.version,start,end)
        for kwargs in ({'representation':'auto'},{'metadata':{'unknown':1}},{'metadata':{'title':''}},
            {'metadata':{'keywords':['x']*13}},{'metadata':{'description':'x'*501}}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):self.preview(**kwargs)
        with self.assertRaises(ValueError):self.refs.inspect('../outside')
        with self.assertRaises(ValueError):self.refs.preview('fixture',self.sid,'',3,5)

    def test_byte_bound_refuses_partial_selection(self):
        events=self.preview()['payload']['events'];bound=len(json.dumps(events[0],sort_keys=True,separators=(',',':')).encode())+8
        with patch.object(module,'MAX_EVENT_BYTES',bound):
            with self.assertRaisesRegex(ValueError,'incomplete|byte bound'):self.preview()
        self.assertFalse(list(self.archive.root.glob('transcript-reference-*')))

    def test_corrupt_reference_never_overwritten(self):
        p=self.preview();r=self.publish(p);path=Path(r['reference_file']);record=json.loads(path.read_text());record['payload']['events'][0]['payload']['text']='tampered';path.write_text(json.dumps(record),encoding='utf-8');raw=path.read_bytes()
        with self.assertRaisesRegex(ValueError,'digest'):self.refs.inspect(r['reference_id'])
        with self.assertRaisesRegex(ValueError,'digest'):self.publish(p)
        self.assertEqual(path.read_bytes(),raw)

    def test_failure_before_and_after_atomic_publish_is_inspectable(self):
        p=self.preview();original=module.publish_file
        with patch.object(module,'publish_file',side_effect=OSError('before write')):
            self.assertEqual(self.publish(p)['status'],'uncertain')
        self.assertFalse(self.refs.path(p['reference_id']).exists())
        def fail_after(*args,**kwargs):original(*args,**kwargs);raise OSError('lost reply')
        with patch.object(module,'publish_file',fail_after):self.assertEqual(self.publish(p)['status'],'uncertain')
        self.assertEqual(self.refs.inspect(p['reference_id'])['status'],'verified');self.assertEqual(self.publish(p)['status'],'already_published')

    def test_cancellation_and_lock_contention_preserve_existing_files(self):
        p=self.preview()
        def cancel():raise TimeoutError('cancelled')
        with self.assertRaises(TimeoutError):self.publish(p,check=cancel)
        with RecordingGate(self.archive.root,exclusive=True):
            with self.assertRaises((ValueError,OSError,TimeoutError)):self.publish(p)
        self.assertFalse(list(self.archive.root.glob('transcript-reference-*')))

    def test_real_process_loss_after_publication_and_exact_retry(self):
        p=self.preview();script="""
import json,os,sys
from pathlib import Path
import aurora_transcript_references as m
from aurora_transcript_archive import TranscriptArchive
archive=TranscriptArchive(Path(sys.argv[1]).parent,Path(sys.argv[1]));original=m.publish_file
def publish(*a,**kw):original(*a,**kw);os._exit(83)
m.publish_file=publish
m.RangeReferences(archive).publish(*json.loads(sys.argv[2]),preview_hash=sys.argv[3])
"""
        r=subprocess.run([sys.executable,'-B','-c',script,str(self.archive.root),json.dumps(self.args),p['preview_hash']],cwd=ROOT,capture_output=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(r.returncode,83,r.stderr);self.assertEqual(self.publish(p)['status'],'already_published')
        self.assertEqual(len(list(self.archive.root.glob('transcript-reference-*'))),1)

    def test_version_changed_during_verification_and_later_append(self):
        original=module.inspect_file
        def changed(*args,**kwargs):
            r=original(*args,**kwargs);c=self.archive.catalog('fixture')['catalog'];c['description']='external write';self.archive.catalog_path('fixture').write_text(json.dumps(c));return r
        # Simulate an external writer ignoring the cooperative gate.
        with patch.object(module,'inspect_file',changed):
            with self.assertRaisesRegex(ValueError,'changed during'):self.preview()
        self.version=self.archive.catalog('fixture')['version'];self.args=('fixture',self.sid,self.version,3,5)
        p=self.preview();self.store.append('fixture','test',{'later':True});self.assertEqual(self.preview()['reference_id'],p['reference_id'])

    def test_worker_and_cli_routes(self):
        req=dict(operation='reference_preview',catalog_file='catalog-fixture.json',expected_version=self.version,segment_id=self.sid,start_seq=3,end_seq=5)
        def wait(job):
            try:
                end=time.monotonic()+12;r=job.poll()
                while r is None and time.monotonic()<end:time.sleep(.01);r=job.poll()
                self.assertIsNotNone(r);self.assertTrue(r['owned_resources_closed']);return r
            finally:job.cancel()
        p=wait(TranscriptJob(self.archive.root,req));self.assertEqual(p['status'],'preview')
        req.update(operation='reference_publish',preview_hash=p['preview_hash']);r=wait(TranscriptJob(self.archive.root,req));self.assertEqual(r['status'],'published')
        with self.assertRaisesRegex(ValueError,'another catalogue'):browse(self.archive.root,dict(operation='reference_inspect',catalog_file='catalog-other.json',reference_id=r['reference_id']))
        with self.assertRaisesRegex(ValueError,'does not revalidate'):browse(self.archive.root,dict(operation='reference_inspect',catalog_file='catalog-fixture.json',reference_id=r['reference_id'],expected_version=self.version))
        base=[sys.executable,'-B',str(ROOT/'tools/reference_transcript_archive.py'),str(self.archive.catalog_path('fixture'))]
        out=subprocess.run(base+['--inspect-reference',r['reference_id']],capture_output=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(out.returncode,0,out.stderr);self.assertEqual(json.loads(out.stdout)['status'],'verified')
        job=TranscriptJob(self.archive.root,req);cancel=job.cancel();self.assertEqual(cancel['status'],'uncertain');self.assertEqual(cancel['reference_id'],p['reference_id']);self.assertTrue(cancel['owned_resources_closed'])


if __name__=='__main__':unittest.main()
