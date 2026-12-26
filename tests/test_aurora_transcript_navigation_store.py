import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import browse, TranscriptJob
from aurora_transcript_references import RangeReferences
from aurora_transcript_store import TranscriptStore, digest
import aurora_transcript_navigation_store as navigation

ROOT=Path(__file__).resolve().parents[1]


class NavigationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-nav-store-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(self.store.root)
        for n in range(4):self.store.append('fixture','test',dict(text='immutable body '+str(n)))
        self.sid=self.archive.seal('fixture')['segment']['handle']['segment_id']
        self.editor=navigation.NavigationStore(self.archive);self.version=self.archive.catalog('fixture')['version']
        self.draft=dict(version=1,conversation_id='fixture',chapters=[dict(chapter_id='c1',title='Chapter one',
            ranges=[dict(segment_id=self.sid,start_seq=1,end_seq=3)])],collections=[])
        self.id=uuid.uuid4().hex

    def preview(self,draft=None,expected=None):
        return self.editor.preview('fixture',self.version,expected,self.draft if draft is None else draft)

    def publish(self,p=None,**kwargs):
        p=p or self.preview();request=p['request']
        return self.editor.publish('fixture',request['catalog_version'],request['parent_version'],request['draft'],
            edit_id=self.id,preview_hash=p['request_hash'],**kwargs)

    def files(self):
        return {p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()}

    def test_first_preview_publish_and_originals_unchanged(self):
        before=self.files();journal=self.store.read('fixture')
        self.assertEqual(self.editor.current('fixture')['status'],'empty')
        p=self.preview();self.assertEqual(before,self.files());self.assertTrue(p['changed'])
        result=self.publish(p);self.assertEqual(result['status'],'applied');self.assertFalse(result['duplicate'])
        current=self.editor.current('fixture');self.assertEqual(current['navigation_version'],result['after_version'])
        self.assertEqual(current['publication_status'],'applied');self.assertEqual(current['draft']['chapters'][0]['title'],'Chapter one')
        for name,raw in before.items():self.assertEqual((self.archive.root/name).read_bytes(),raw)
        self.assertEqual(self.store.read('fixture'),journal);self.assertEqual(self.archive.catalog('fixture')['version'],self.version)
        self.assertEqual(self.archive.seal('fixture')['status'],'already_published')

    def test_compressed_and_reference_duplicate_guards_survive(self):
        self.archive.compress_segment('fixture',self.sid,publish=True,minimum_savings_percent=0)
        self.version=self.archive.catalog('fixture')['version'];refs=RangeReferences(self.archive)
        p=refs.preview('fixture',self.sid,self.version,1,2)
        ref=refs.publish('fixture',self.sid,self.version,1,2,preview_hash=p['reference_id'])
        before=self.files();self.publish()
        for name,raw in before.items():self.assertEqual((self.archive.root/name).read_bytes(),raw)
        self.assertEqual(self.archive.compress_segment('fixture',self.sid,publish=True)['status'],'already_published')
        self.assertEqual(refs.publish('fixture',self.sid,self.version,1,2,preview_hash=p['reference_id'])['status'],'already_published')

    def test_reopen_duplicate_conflict_and_historical_versions(self):
        p=self.preview();first=self.publish(p);first_id=self.id;first_files=self.files()
        self.editor=navigation.NavigationStore(TranscriptArchive(self.store.root))
        with patch.object(navigation,'publish_file',side_effect=AssertionError('duplicate wrote')):
            self.assertTrue(self.publish(p)['duplicate'])
        changed=copy.deepcopy(p);changed['request']['draft']['chapters'][0]['title']='Conflicting'
        with self.assertRaisesRegex(ValueError,'conflicts'):self.publish(changed)
        self.id=uuid.uuid4().hex;draft=copy.deepcopy(self.draft);draft['chapters'][0]['title']='Renamed'
        second=self.publish(self.preview(draft,expected=first['after_version']))
        revision=self.editor.revision('fixture',second['after_revision_id'])
        self.assertEqual(revision['request']['parent_revision_id'],first['after_revision_id'])
        self.assertEqual(revision['request']['parent_version'],first['after_version'])
        self.assertEqual(self.editor.revision('fixture',first['after_revision_id'])['request']['draft']['chapters'][0]['title'],'Chapter one')
        self.assertEqual(self.editor.status('fixture',first_id)['current_matches'],'different_or_missing')
        self.id=first_id
        with patch.object(navigation,'publish_file',side_effect=AssertionError('historical duplicate wrote')):
            duplicate=self.publish(p);self.assertTrue(duplicate['duplicate']);self.assertEqual(duplicate['current_matches'],'different_or_missing')
        for name,raw in first_files.items():
            if not name.startswith('navigation-head-'):self.assertEqual((self.archive.root/name).read_bytes(),raw)

    def test_noop_keeps_pointer_and_revision_bytes(self):
        first=self.publish();head=self.editor._head_path('fixture').read_bytes();revision=self.editor._revision_path(first['after_revision_id']).read_bytes()
        self.id=uuid.uuid4().hex;p=self.preview(expected=first['after_version']);self.assertFalse(p['changed'])
        result=self.publish(p);self.assertEqual(result['status'],'unchanged')
        self.assertEqual(self.editor._head_path('fixture').read_bytes(),head)
        self.assertEqual(self.editor._revision_path(first['after_revision_id']).read_bytes(),revision)

    def test_stale_source_and_pointer_and_wrong_preview_reject_before_intent(self):
        p=self.preview()
        with self.assertRaisesRegex(ValueError,'preview'):
            self.editor.publish('fixture',self.version,None,self.draft,edit_id=self.id,preview_hash='0'*64)
        self.assertFalse(list(self.archive.root.glob('navigation-edit-*')))
        first=self.publish(p);self.id=uuid.uuid4().hex
        with self.assertRaisesRegex(ValueError,'Navigation changed'):self.publish(p)
        p=self.preview(expected=first['after_version']);catalog=self.archive.catalog('fixture')['catalog']
        catalog['title']='Other operator';self.archive.catalog_path('fixture').write_text(json.dumps(catalog))
        with self.assertRaisesRegex(ValueError,'Catalogue changed'):self.publish(p)
        self.assertFalse(self.editor._edit_path(self.id,'intent').exists())

    def test_source_rebase_is_explicit_and_old_revision_stays(self):
        first=self.publish();catalog=self.archive.catalog('fixture')['catalog'];catalog['title']='Renamed'
        self.archive.catalog_path('fixture').write_text(json.dumps(catalog));self.version=self.archive.catalog('fixture')['version']
        self.assertFalse(self.editor.current('fixture')['source_catalogue_matches'])
        self.id=uuid.uuid4().hex;p=self.preview(expected=first['after_version']);self.assertTrue(p['changed'])
        second=self.publish(p);self.assertNotEqual(first['after_revision_id'],second['after_revision_id'])
        self.assertTrue(self.editor.current('fixture')['source_catalogue_matches'])

    def test_failure_at_each_publication_boundary_never_replays(self):
        original=navigation.publish_file
        for prefix,expected in (('navigation-revision-','before'),('navigation-head-','before'),('receipt','after')):
            self.id=uuid.uuid4().hex;current=self.editor.current('fixture')['navigation_version']
            draft=copy.deepcopy(self.draft);draft['chapters'][0]['title']=prefix;p=self.preview(draft,expected=current)
            def fail(path,*args,**kwargs):
                if path.name.startswith(prefix) or (prefix=='receipt' and path.name.endswith('.receipt.json')):raise OSError('injected failure')
                return original(path,*args,**kwargs)
            with patch.object(navigation,'publish_file',fail):result=self.publish(p)
            self.assertEqual(result['status'],'uncertain');status=self.editor.status('fixture',self.id)
            self.assertEqual(status['current_matches'],expected);self.assertFalse(status['replay_allowed'])
            with patch.object(navigation,'publish_file',side_effect=AssertionError('must not replay')):
                self.assertEqual(self.publish(p)['status'],'uncertain')
        self.assertEqual(self.editor.current('fixture')['publication_status'],'uncertain')

    def test_gate_contention_and_cancellation(self):
        p=self.preview()
        with RecordingGate(self.archive.root,exclusive=True):
            with self.assertRaises((OSError,ValueError,TimeoutError)):self.publish(p)
        def cancel_before():raise TimeoutError('cancelled before reservation')
        with self.assertRaises(TimeoutError):self.publish(p,check=cancel_before)
        self.assertFalse(list(self.archive.root.glob('navigation-*')))
        def cancel_after():
            if self.editor._edit_path(self.id,'intent').exists():raise TimeoutError('cancelled after reservation')
        self.assertEqual(self.publish(p,check=cancel_after)['status'],'uncertain')
        self.assertEqual(self.editor.status('fixture',self.id)['current_matches'],'before')

    def test_competing_writers_cannot_both_publish_from_one_version(self):
        p=self.preview();barrier=threading.Barrier(2);results=[]
        def writer():
            barrier.wait(timeout=5)
            try:
                results.append(self.editor.publish('fixture',self.version,None,self.draft,
                    edit_id=uuid.uuid4().hex,preview_hash=p['request_hash']))
            except (OSError,ValueError,TimeoutError) as error:results.append(dict(status='rejected',error=str(error)))
        threads=[threading.Thread(target=writer) for _ in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(10)
        self.assertFalse(any(thread.is_alive() for thread in threads));self.assertEqual(len(results),2)
        self.assertEqual(sorted(r['status'] for r in results),['applied','rejected'])
        self.assertEqual(len(list(self.archive.root.glob('navigation-edit-*.intent.json'))),1)

    def test_external_change_after_reservation_is_not_overwritten(self):
        p=self.preview();original=navigation.publish_file;changed=[]
        def change_source(path,*args,**kwargs):
            value=original(path,*args,**kwargs)
            if path.name.endswith('.intent.json'):
                catalog=self.archive.catalog_path('fixture');data=json.loads(catalog.read_bytes());data['title']='Uncooperative writer'
                catalog.write_text(json.dumps(data));changed.append(catalog.read_bytes())
            return value
        with patch.object(navigation,'publish_file',change_source):result=self.publish(p)
        self.assertEqual(result['status'],'uncertain');self.assertEqual(self.archive.catalog_path('fixture').read_bytes(),changed[0])
        self.assertFalse(self.editor._head_path('fixture').exists())

    def test_corrupt_revision_receipt_intent_and_orphan_receipt_reject(self):
        result=self.publish()
        paths=[self.editor._revision_path(result['after_revision_id']),self.editor._edit_path(self.id,'receipt'),self.editor._edit_path(self.id,'intent')]
        for path in paths:
            original=path.read_bytes();path.write_text('{}')
            with self.assertRaises(ValueError):self.editor.status('fixture',self.id)
            path.write_bytes(original)
        receipt=paths[1];data=json.loads(receipt.read_bytes());data['status']='unchanged';data['receipt_hash']=digest({k:v for k,v in data.items() if k!='receipt_hash'})
        receipt.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,'status'):self.editor.status('fixture',self.id)
        self.id=uuid.uuid4().hex;self.editor._edit_path(self.id,'receipt').write_text('{}')
        with self.assertRaisesRegex(ValueError,'without its intent'):self.publish(self.preview(expected=result['after_version']))

    def test_missing_and_cross_conversation_revision_reject(self):
        result=self.publish()
        with self.assertRaises(ValueError):self.editor.revision('another',result['after_revision_id'])
        with self.assertRaises(ValueError):self.editor.revision('fixture','../escape')
        self.editor._revision_path(result['after_revision_id']).unlink()
        with self.assertRaises(FileNotFoundError):self.editor.current('fixture')

    def test_real_process_loss_intent_revision_head_and_restart(self):
        script='''
import json,os,sys
from pathlib import Path
import aurora_transcript_navigation_store as n
from aurora_transcript_archive import TranscriptArchive
root=Path(sys.argv[1]);p=json.loads(sys.argv[2]);original=n.publish_file
def publish(path,*a,**kw):
 result=original(path,*a,**kw)
 if (p['point']=='intent' and path.name.endswith('.intent.json')) or (p['point']=='revision' and path.name.startswith('navigation-revision-')) or (p['point']=='head' and path.name.startswith('navigation-head-')) or (p['point']=='receipt' and path.name.endswith('.receipt.json')):os._exit(84)
 return result
n.publish_file=publish
r=p['request'];n.NavigationStore(TranscriptArchive(root.parent,root)).publish('fixture',r['catalog_version'],r['parent_version'],r['draft'],edit_id=p['edit_id'],preview_hash=p['request_hash'])
'''
        for point in ('intent','revision','head','receipt'):
            self.id=uuid.uuid4().hex;draft=copy.deepcopy(self.draft);draft['chapters'][0]['title']=point
            p=self.preview(draft,expected=self.editor.current('fixture')['navigation_version'])
            child=subprocess.run([sys.executable,'-B','-c',script,str(self.archive.root),json.dumps(dict(p,point=point,edit_id=self.id))],
                cwd=ROOT,capture_output=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(child.returncode,84,child.stderr)
            self.editor=navigation.NavigationStore(TranscriptArchive(self.store.root))
            state=self.editor.status('fixture',self.id);self.assertEqual(state['status'],'applied' if point=='receipt' else 'uncertain')
            self.assertEqual(state['current_matches'],'after' if point in ('head','receipt') else 'before')
            with patch.object(navigation,'publish_file',side_effect=AssertionError('replay')):
                self.assertTrue(self.publish(p)['duplicate'])
        self.assertFalse(list(self.archive.root.glob('*.pending')))

    def test_worker_parity_explicit_versions_and_cancel(self):
        req=dict(operation='navigation_publish_preview',catalog_file='catalog-fixture.json',expected_version=self.version,draft=self.draft)
        with self.assertRaises(ValueError):browse(self.archive.root,req)
        req['expected_navigation_version']=None;p=browse(self.archive.root,req)
        req.update(operation='navigation_publish',edit_id=self.id,preview_hash=p['request_hash'])
        job=TranscriptJob(self.archive.root,req,timeout=10)
        try:
            deadline=time.monotonic()+12;result=job.poll()
            while result is None and time.monotonic()<deadline:time.sleep(.01);result=job.poll()
            self.assertIsNotNone(result);self.assertEqual(result['status'],'applied');self.assertTrue(result['owned_resources_closed'])
        finally:job.cancel()
        self.assertIsNotNone(job.process.poll());self.assertFalse(any(t.is_alive() for t in job.threads))
        req['edit_id']=uuid.uuid4().hex;job=TranscriptJob(self.archive.root,req);cancel=job.cancel()
        self.assertEqual(cancel['status'],'uncertain');self.assertFalse(cancel['replay_allowed']);self.assertTrue(cancel['owned_resources_closed'])
        with self.assertRaises(ValueError):browse(self.archive.root,dict(operation='navigation_current',catalog_file='catalog-fixture.json',expected_version=self.version))

    def test_cli_preview_publish_inspect_and_historical_read(self):
        draft=self.root/'draft.json';draft.write_text(json.dumps(self.draft))
        base=[sys.executable,'-B',str(ROOT/'tools/edit_transcript_navigation.py'),str(self.archive.catalog_path('fixture'))]
        def run(args):return subprocess.run(base+args,cwd=ROOT,capture_output=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(json.loads(run(['--current']).stdout)['status'],'empty')
        args=['--draft',str(draft),'--expected-version',self.version,'--expected-navigation','none']
        preview=run(args);self.assertEqual(preview.returncode,0,preview.stderr);p=json.loads(preview.stdout)
        result=run(args+['--publish','--edit-id',self.id,'--preview-hash',p['request_hash']]);self.assertEqual(result.returncode,0,result.stderr)
        result=json.loads(result.stdout)
        self.assertEqual(json.loads(run(['--inspect-edit',self.id]).stdout)['status'],'applied')
        self.assertEqual(json.loads(run(['--revision',result['after_revision_id']]).stdout)['status'],'verified_revision')
        self.assertEqual(run(['--current','--draft',str(draft)]).returncode,2)
        self.assertEqual(run(['--draft',str(draft),'--expected-version',self.version]).returncode,2)

    def test_browse_freezes_revision_and_keeps_publication_uncertainty(self):
        self.assertEqual(self.editor.browse('fixture')['status'],'empty')
        first=self.publish();page=self.editor.browse('fixture')
        self.assertEqual(page['publication_status'],'applied');self.assertEqual(page['source_mode'],'current_at_load')
        self.assertEqual(page['hits'][0]['handle']['chapter_id'],'c1')
        old_revision=page['revision_id'];self.id=uuid.uuid4().hex;draft=copy.deepcopy(self.draft);draft['chapters'][0]['title']='New'
        p=self.preview(draft,expected=first['after_version']);original=navigation.publish_file
        def fail_receipt(path,*a,**kw):
            if path.name.endswith('.receipt.json'):raise OSError('receipt failed')
            return original(path,*a,**kw)
        with patch.object(navigation,'publish_file',fail_receipt):self.publish(p)
        self.assertEqual(self.editor.browse('fixture')['publication_status'],'uncertain')
        with patch.object(TranscriptArchive,'read_segment',side_effect=AssertionError('body read')):
            frozen=self.editor.browse('fixture',revision_id=old_revision,expected_catalog=self.version)
        self.assertEqual(frozen['hits'][0]['title'],'Chapter one');self.assertEqual(frozen['publication_status'],'not_checked')
        self.assertEqual(frozen['source_mode'],'selected_revision')
        with self.assertRaisesRegex(ValueError,'changed'):self.editor.browse('fixture',revision_id=old_revision,expected_catalog='0'*64)
        self.assertEqual(browse(self.archive.root,dict(operation='navigation_browse',catalog_file='catalog-fixture.json',revision_id=old_revision))['revision_id'],old_revision)


if __name__=='__main__':unittest.main()
