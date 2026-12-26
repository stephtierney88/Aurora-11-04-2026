import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

import aurora_transcript_metadata as metadata
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_store import TranscriptStore,canonical,digest
from aurora_transcript_explorer import browse,TranscriptJob
from aurora_recording_gate import RecordingGate

ROOT=Path(__file__).resolve().parents[1]


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-metadata-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(self.store.root)
        for n in range(4):self.store.append('fixture','test',{'text':'immutable body '+str(n)})
        sealed=self.archive.seal('fixture',metadata={'title':'Original'})
        self.sid=sealed['segment']['handle']['segment_id'];self.archive.compress_segment('fixture',self.sid,publish=True,minimum_savings_percent=0)
        self.editor=metadata.MetadataEditor(self.archive);self.version=self.archive.catalog('fixture')['version']
        self.catalog=self.archive.catalog('fixture')['catalog'];self.id=uuid.uuid4().hex;self.changes={'title':'Renamed','keywords':['new']}

    def preview(self,changes=None,**kwargs):
        return self.editor.preview('fixture',self.version,self.changes if changes is None else changes,**kwargs)

    def apply(self,preview=None,**kwargs):
        p=preview or self.preview()
        return self.editor.apply('fixture',p['expected_version'],p['changes'],segment_id=p['segment_id'],edit_id=self.id,preview_hash=p['request_hash'],**kwargs)

    def test_preview_is_readonly_and_apply_preserves_bodies_and_identity(self):
        before={p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()};journal=self.store.read('fixture')
        preview=self.preview();self.assertEqual(preview['before']['title'],'Original')
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()})
        result=self.apply(preview);self.assertEqual(result['status'],'applied');self.assertEqual(result['current_catalogue_matches'],'after')
        after=self.archive.catalog('fixture')['catalog'];self.assertEqual(after['segments'],self.catalog['segments'])
        self.assertEqual(after['title'],'Renamed');self.assertEqual(journal,self.store.read('fixture'))
        for name,raw in before.items():
            if name!='catalog-fixture.json':self.assertEqual((self.archive.root/name).read_bytes(),raw)
        self.assertEqual(self.archive.read_segment('fixture',self.sid)['events'],self.archive.read_segment('fixture',self.sid,representation='gzip')['events'])
        self.assertEqual(self.archive.seal('fixture')['status'],'already_published')
        self.assertEqual(self.archive.compress_segment('fixture',self.sid,publish=True)['status'],'already_published')

    def test_segment_fields_and_raw_empty_title(self):
        req={'operation':'catalog','catalog_file':'catalog-fixture.json'}
        card=browse(self.archive.root,req)['hits'][0];self.assertEqual(card['editable_metadata']['title'],'');self.assertTrue(card['title'])
        p=self.preview({'title':'Segment label','description':'Context','participants':['model','human']},segment_id=self.sid)
        self.apply(p);after=self.archive.catalog('fixture')['catalog']
        old=self.catalog['segments'][0];new=after['segments'][0]
        self.assertEqual(after['title'],'Original')
        self.assertEqual({k:v for k,v in old.items() if k not in metadata.FIELDS},{k:v for k,v in new.items() if k not in metadata.FIELDS})
        self.assertEqual(new['participants'],['model','human'])

    def test_normalized_duplicate_and_conflicting_id(self):
        changes={'title':'  Renamed  ','keywords':['new','new']};p=self.preview(changes);self.apply(p)
        repeat=self.editor.apply('fixture',self.version,changes,edit_id=self.id,preview_hash=p['request_hash'])
        self.assertTrue(repeat['duplicate']);self.assertEqual(repeat['status'],'applied')
        with self.assertRaisesRegex(ValueError,'conflicts'):
            self.editor.apply('fixture',self.version,{'title':'different'},edit_id=self.id,preview_hash=p['request_hash'])

    def test_noop_preserves_noncanonical_catalogue_bytes(self):
        path=self.archive.catalog_path('fixture');path.write_text(json.dumps(self.catalog,indent=3),encoding='utf-8')
        self.version=self.archive.catalog('fixture')['version'];raw=path.read_bytes()
        p=self.preview({'title':'Original'});self.assertFalse(p['changed']);self.assertEqual(p['after_version'],self.version)
        self.assertEqual(self.apply(p)['status'],'unchanged');self.assertEqual(raw,path.read_bytes())

    def test_maximum_unicode_metadata_and_timestamp_evidence(self):
        char='\U0001f642'
        changes={'title':char*160,'description':char*500,'project_id':char*160,
            'keywords':[str(i)+char*38 for i in range(12)],'participants':[str(i)+char*78 for i in range(32)]}
        p=self.preview(changes);result=self.apply(p)
        self.assertEqual(result['status'],'applied');self.assertTrue(result['created_at']);self.assertTrue(result['completed_at'])
        self.assertEqual(result['after']['description'],changes['description'])

    def test_invalid_fields_bounds_and_identity_reject_before_reservation(self):
        invalid=({'time_start':'new'},{'title':''},{'title':'x'*161},{'keywords':['tag']*13},{'keywords':'tag'},
            {'participants':['x'*81]},{'description':'x'*501},{'segments':[]},{},None)
        for changes in invalid:
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.preview(changes if changes is not None else [])
        with self.assertRaises(ValueError):self.preview({'project_id':'x'},segment_id=self.sid)
        with self.assertRaises(ValueError):self.preview(segment_id='unknown')
        with self.assertRaises(ValueError):self.editor.status('fixture','../evil')
        self.assertFalse(list(self.archive.root.glob('catalog-edit-*')))

    def test_stale_version_and_wrong_preview_do_not_write(self):
        p=self.preview()
        with self.assertRaisesRegex(ValueError,'Preview'):
            self.editor.apply('fixture',self.version,self.changes,edit_id=self.id,preview_hash='0'*64)
        self.catalog['description']='Other operator';self.archive.catalog_path('fixture').write_text(json.dumps(self.catalog),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'changed'):self.apply(p)
        self.assertFalse(list(self.archive.root.glob('catalog-edit-*')))

    def test_publication_failure_is_uncertain_and_never_replayed(self):
        p=self.preview();original=metadata.publish_file
        def fail(path,*args,**kwargs):
            if path==self.archive.catalog_path('fixture'):raise OSError('simulated index failure')
            return original(path,*args,**kwargs)
        with patch.object(metadata,'publish_file',fail):result=self.apply(p)
        self.assertEqual(result['status'],'uncertain');self.assertEqual(self.editor.status('fixture',self.id)['current_catalogue_matches'],'before')
        with patch.object(metadata,'publish_file',side_effect=AssertionError('must not replay')):
            repeat=self.apply(p);self.assertTrue(repeat['duplicate']);self.assertEqual(repeat['status'],'uncertain')
        self.assertEqual(self.archive.catalog('fixture')['version'],self.version)

    def test_receipt_failure_does_not_claim_unchanged_or_retry(self):
        p=self.preview();original=metadata.publish_file
        def fail(path,*args,**kwargs):
            if path.name.endswith('.receipt.json'):raise OSError('simulated receipt failure')
            return original(path,*args,**kwargs)
        with patch.object(metadata,'publish_file',fail):self.assertEqual(self.apply(p)['status'],'uncertain')
        result=self.editor.status('fixture',self.id);self.assertEqual(result['current_catalogue_matches'],'after');self.assertEqual(result['status'],'uncertain')
        self.assertEqual(self.apply(p)['status'],'uncertain')

    def test_cancellation_after_reservation_leaves_inspectable_intent(self):
        p=self.preview()
        def check():
            if self.editor._path(self.id,'intent').exists():raise TimeoutError('cancelled')
        self.assertEqual(self.apply(p,check=check)['status'],'uncertain')
        self.assertEqual(self.editor.status('fixture',self.id)['current_catalogue_matches'],'before')

    def test_corrupt_evidence_and_orphan_receipt_reject(self):
        self.apply();path=self.editor._path(self.id,'receipt');value=json.loads(path.read_text());original=copy.deepcopy(value)
        value['version']=2;value['receipt_hash']=digest({k:v for k,v in value.items() if k!='receipt_hash'});path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError,'receipt'):self.editor.status('fixture',self.id)
        value=original;value['status']='unchanged';path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError,'receipt'):self.editor.status('fixture',self.id)
        path=self.editor._path(self.id,'intent');path.write_text('[]')
        with self.assertRaisesRegex(ValueError,'object'):self.editor.status('fixture',self.id)
        self.id=uuid.uuid4().hex;self.version=self.archive.catalog('fixture')['version'];self.editor._path(self.id,'receipt').write_text('{}')
        with self.assertRaisesRegex(ValueError,'without its intent'):self.apply()

    def test_later_edits_preserve_prior_receipt_and_can_restore_labels_explicitly(self):
        first=self.apply();first_id=self.id;self.version=first['after_version'];self.id=uuid.uuid4().hex
        p=self.preview(first['before']);self.apply(p)
        result=self.editor.status('fixture',first_id);self.assertEqual(result['status'],'applied');self.assertEqual(result['current_catalogue_matches'],'before')
        self.assertEqual(self.archive.catalog('fixture')['catalog'],self.catalog)

    def test_lock_contention_and_preflight_cancellation(self):
        p=self.preview()
        with RecordingGate(self.archive.root,exclusive=True):
            with self.assertRaises((ValueError,TimeoutError,OSError)):self.apply(p)
        def cancel():raise TimeoutError('before start')
        with self.assertRaises(TimeoutError):self.apply(p,check=cancel)
        self.assertFalse(list(self.archive.root.glob('catalog-edit-*')))

    def test_real_process_loss_before_and_after_index_publication(self):
        script="""
import json,os,sys
from pathlib import Path
import aurora_transcript_metadata as m
from aurora_transcript_archive import TranscriptArchive
request=json.loads(sys.argv[2]);archive=TranscriptArchive(Path(sys.argv[1]).parent,Path(sys.argv[1]));original=m.publish_file
def publish(path,*a,**kw):
 result=original(path,*a,**kw)
 if (request['point']=='intent' and path.name.endswith('.intent.json')) or (request['point']=='index' and path==archive.catalog_path('fixture')):os._exit(83)
 return result
m.publish_file=publish
m.MetadataEditor(archive).apply('fixture',request['expected_version'],request['changes'],edit_id=request['edit_id'],preview_hash=request['request_hash'])
"""
        for point in ('intent','index'):
            self.id=uuid.uuid4().hex;p=self.preview();p.update(point=point,edit_id=self.id)
            result=subprocess.run([sys.executable,'-B','-c',script,str(self.archive.root),json.dumps(p)],cwd=ROOT,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,83,result.stderr.decode(errors='replace'))
            status=self.editor.status('fixture',self.id);self.assertEqual(status['status'],'uncertain')
            self.assertEqual(status['current_catalogue_matches'],'before' if point=='intent' else 'after')
            self.assertEqual(self.apply(p)['status'],'uncertain')

    def wait_job(self,job):
        try:
            end=time.monotonic()+15;result=job.poll()
            while result is None and time.monotonic()<end:time.sleep(.01);result=job.poll()
            self.assertIsNotNone(result);self.assertTrue(result['owned_resources_closed']);return result
        finally:job.cancel()

    def test_service_worker_apply_inspect_and_cancel(self):
        req=dict(operation='metadata_preview',catalog_file='catalog-fixture.json',expected_version=self.version,changes=self.changes)
        p=self.wait_job(TranscriptJob(self.archive.root,req));self.assertEqual(p['status'],'preview')
        req.update(operation='metadata_apply',edit_id=self.id,preview_hash=p['request_hash'])
        result=self.wait_job(TranscriptJob(self.archive.root,req));self.assertEqual(result['status'],'applied')
        req=dict(operation='metadata_status',catalog_file='catalog-fixture.json',edit_id=self.id)
        self.assertEqual(self.wait_job(TranscriptJob(self.archive.root,req))['status'],'applied')
        req.update(operation='metadata_apply',expected_version=self.version,changes=self.changes,preview_hash=p['request_hash'],edit_id=uuid.uuid4().hex)
        job=TranscriptJob(self.archive.root,req);result=job.cancel()
        self.assertEqual(result['status'],'uncertain');self.assertFalse(result['replay_allowed']);self.assertTrue(result['owned_resources_closed'])
        self.assertIsNotNone(job.process.poll())

    def test_cli_preview_apply_inspection_and_reject(self):
        changes=self.root/'changes.json';changes.write_text(json.dumps(self.changes),encoding='utf-8')
        base=[sys.executable,'-B',str(ROOT/'tools/edit_transcript_catalog.py'),str(self.archive.catalog_path('fixture'))]
        def run(options):
            return subprocess.run(base+options,cwd=ROOT,capture_output=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        options=['--changes',str(changes),'--expected-version',self.version];p=run(options)
        self.assertEqual(p.returncode,0,p.stderr);p=json.loads(p.stdout)
        result=run(options+['--apply','--edit-id',self.id,'--preview-hash',p['request_hash']]);self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(run(['--inspect-edit',self.id]).stdout)['status'],'applied')
        self.assertEqual(run(['--inspect-edit',self.id,'--changes',str(changes)]).returncode,2)


if __name__=='__main__':unittest.main()
