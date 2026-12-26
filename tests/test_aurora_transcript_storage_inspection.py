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

from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import browse, TranscriptJob
from aurora_transcript_metadata import MetadataEditor
from aurora_transcript_navigation_store import NavigationStore
from aurora_transcript_references import RangeReferences
from aurora_transcript_store import TranscriptStore
from aurora_transcript_storage import storage_inventory
import aurora_transcript_storage_inspection as inspection

ROOT=Path(__file__).resolve().parents[1]


class SelectedStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-storage-inspect-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(self.store.root)
        for n in range(4):self.store.append('fixture','test',dict(text='EVENT_BODY_SENTINEL '+str(n)))
        self.sid=self.archive.seal('fixture')['segment']['handle']['segment_id'];self.catalog=self.archive.catalog_path('fixture')

    def inventory(self):return storage_inventory(self.archive,'fixture',limit=100)

    def inspect(self,name,snapshot=None,**kw):
        snapshot=snapshot or self.inventory()
        return inspection.inspect_storage_entry(self.archive,'fixture',name,expected_catalog=snapshot['catalog_version'],
            expected_inventory=snapshot['inventory_version'],**kw)

    def files(self):return {p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()}

    def navigation(self):
        service=NavigationStore(self.archive);version=self.archive.catalog('fixture')['version']
        draft=dict(version=1,conversation_id='fixture',chapters=[dict(chapter_id='one',title='DRAFT_TITLE_SENTINEL',
            ranges=[dict(segment_id=self.sid,start_seq=1,end_seq=2)])],collections=[])
        plan=service.preview('fixture',version,None,draft);edit_id=uuid.uuid4().hex
        return service,service.publish('fixture',version,None,draft,edit_id=edit_id,preview_hash=plan['request_hash'])

    def reference(self,cid='fixture',sid=None):
        service=RangeReferences(self.archive);version=self.archive.catalog(cid)['version']
        preview=service.preview(cid,sid or self.sid,version,1,2)
        return service,service.publish(cid,sid or self.sid,version,1,2,preview_hash=preview['reference_id'])

    def test_plain_gzip_integrity_without_returned_event_bodies(self):
        self.archive.compress_segment('fixture',self.sid,publish=True,minimum_savings_percent=0)
        before=self.files()
        for suffix in ('.jsonl','.jsonl.gz'):
            with self.subTest(suffix=suffix):
                result=self.inspect(self.sid+suffix)
                self.assertEqual(result['status'],'inspected');self.assertEqual(result['authority'],'TranscriptArchive.read_segment')
                self.assertTrue(result['event_bodies_read']);self.assertFalse(result['event_bodies_returned'])
                self.assertEqual(result['evidence']['status'],'verified');self.assertFalse(result['evidence']['journal_opened'])
                self.assertEqual(result['evidence']['source_snapshot']['event_count'],4)
                self.assertNotIn('EVENT_BODY_SENTINEL',json.dumps(result));self.assertNotIn('events',result['evidence'])
        self.assertEqual(before,self.files())

    def test_selected_catalogue_summary_preserves_version_without_link_verification(self):
        result=self.inspect(self.catalog.name)
        self.assertEqual(result['evidence']['segment_count'],1);self.assertIn('segments',result['omitted_fields'])
        self.assertFalse(result['event_bodies_read']);self.assertEqual(result['publication_status'],'not_checked')
        self.assertIn('not checked',result['verification_scope'])

    def test_metadata_intent_or_receipt_same_exact_authority(self):
        service=MetadataEditor(self.archive);version=self.archive.catalog('fixture')['version'];edit_id=uuid.uuid4().hex
        p=service.preview('fixture',version,dict(title='New title'))
        service.apply('fixture',version,dict(title='New title'),edit_id=edit_id,preview_hash=p['request_hash'])
        before=self.files()
        for kind in ('intent','receipt'):
            result=self.inspect(service._path(edit_id,kind).name)
            self.assertEqual(result['authority'],'MetadataEditor.status');self.assertEqual(result['publication_status'],'applied')
            self.assertEqual(result['evidence']['edit_id'],edit_id);self.assertEqual(result['evidence']['after']['title'],'New title')
        self.assertEqual(before,self.files())
        service._path(edit_id,'receipt').unlink()
        result=self.inspect(service._path(edit_id,'intent').name)
        self.assertEqual(result['publication_status'],'uncertain');self.assertEqual(result['evidence']['current_catalogue_matches'],'after')
        self.assertFalse(result['recovery_allowed'])

    def test_navigation_status_current_revision_and_missing_receipt(self):
        service,published=self.navigation();edit_id=published['edit_id'];before=self.files()
        for kind in ('intent','receipt'):
            result=self.inspect(service._edit_path(edit_id,kind).name)
            self.assertEqual(result['publication_status'],'applied');self.assertEqual(result['evidence']['edit_id'],edit_id)
        head=self.inspect(service._head_path('fixture').name)
        self.assertEqual(head['evidence']['draft_counts'],dict(chapters=1,collections=0,ranges=1))
        self.assertNotIn('DRAFT_TITLE_SENTINEL',json.dumps(head));self.assertIn('draft',head['omitted_fields'])
        revision=self.inspect(service._revision_path(published['after_revision_id']).name)
        self.assertEqual(revision['evidence']['revision_id'],published['after_revision_id']);self.assertEqual(revision['publication_status'],'not_checked')
        self.assertIn('request.draft',revision['omitted_fields']);self.assertEqual(before,self.files())
        service._edit_path(edit_id,'receipt').unlink()
        for filename in (service._head_path('fixture').name,service._edit_path(edit_id,'intent').name):
            result=self.inspect(filename);self.assertEqual(result['publication_status'],'uncertain');self.assertFalse(result['recovery_allowed'])

    def test_saved_reference_integrity_without_body_or_source_recheck(self):
        service,ref=self.reference();(self.archive.root/(self.sid+'.jsonl')).unlink()
        before=self.files();result=self.inspect(service.path(ref['reference_id']).name)
        self.assertEqual(result['authority'],'RangeReferences.inspect');self.assertTrue(result['evidence']['reference_verified'])
        self.assertFalse(result['evidence']['source_revalidated']);self.assertEqual(result['evidence']['event_count'],2)
        self.assertIn('Not rechecked',result['evidence']['source_freshness']);self.assertNotIn('EVENT_BODY_SENTINEL',json.dumps(result))
        self.assertEqual(before,self.files())

    def test_foreign_named_files_are_not_read_and_foreign_reference_rejects(self):
        other=self.archive.root/'catalog-other.json';other.write_text('poisoned JSON')
        result=self.inspect(other.name);self.assertEqual(result['status'],'foreign_selection');self.assertIsNone(result['authority'])
        other.unlink()
        for n in range(2):self.store.append('other','test',dict(text='FOREIGN_BODY'))
        sid=self.archive.seal('other')['segment']['handle']['segment_id'];service,ref=self.reference('other',sid)
        with self.assertRaisesRegex(ValueError,'another conversation'):self.inspect(service.path(ref['reference_id']).name)

    def test_staging_unlinked_and_unknown_files_preserved_without_content_read(self):
        files=['.'+'a'*32+'.pending','segment-'+'b'*48+'.jsonl','unrelated.txt','recording.guard']
        for name in files[:-1]:(self.archive.root/name).write_text('DO_NOT_READ')
        before=self.files();original=Path.open;reads=[]
        def guarded(path,*a,**kw):
            reads.append(path.name)
            if path.name in files:raise AssertionError('unsupported content read')
            return original(path,*a,**kw)
        with patch.object(Path,'open',guarded):
            for name in files:
                result=self.inspect(name);self.assertEqual(result['status'],'unsupported_inspection');self.assertFalse(result['event_bodies_read'])
        self.assertEqual(before,self.files());self.assertEqual(set(reads),{self.catalog.name})

    def test_declared_missing_and_directory_selection_are_unavailable(self):
        (self.archive.root/(self.sid+'.jsonl')).unlink()
        result=self.inspect(self.sid+'.jsonl');self.assertEqual(result['status'],'unavailable');self.assertIsNone(result['authority'])
        directory=self.archive.root/('navigation-edit-'+'a'*32+'.intent.json');directory.mkdir()
        result=self.inspect(directory.name);self.assertEqual(result['status'],'unavailable')

    def test_corrupt_bodies_and_receipts_do_not_return_verified_evidence(self):
        source=self.archive.root/(self.sid+'.jsonl');source.write_bytes(source.read_bytes()+b'corruption')
        with self.assertRaises(ValueError):self.inspect(source.name)
        intent=self.archive.root/('catalog-edit-'+'a'*32+'.intent.json');intent.write_text('not JSON')
        receipt=self.archive.root/('catalog-edit-'+'a'*32+'.receipt.json');receipt.write_text('{}')
        with self.assertRaises(ValueError):self.inspect(receipt.name)

    def test_stale_selection_prevents_authority_call(self):
        snapshot=self.inventory();(self.archive.root/'new-file').write_text('x')
        with patch.object(TranscriptArchive,'read_segment',side_effect=AssertionError('stale read')):
            with self.assertRaisesRegex(ValueError,'changed'):self.inspect(self.sid+'.jsonl',snapshot)

    def test_change_during_verified_read_discards_result(self):
        original=TranscriptArchive.read_segment
        def raced(archive,*a,**kw):
            result=original(archive,*a,**kw);(archive.root/'external-change').write_text('uncooperative writer');return result
        with patch.object(TranscriptArchive,'read_segment',raced):
            with self.assertRaisesRegex(ValueError,'changed'):self.inspect(self.sid+'.jsonl')

    def test_output_bound_rejects_instead_of_truncating(self):
        with patch.object(inspection,'MAX_INSPECTION_BYTES',10):
            with self.assertRaisesRegex(ValueError,'output bound'):self.inspect(self.catalog.name)

    def test_paths_versions_and_unknown_selection_reject(self):
        snapshot=self.inventory()
        for name in ('../outside','C:outside','a/b','a\\b','.',None,'x'*256,'a\0b','not-here'):
            with self.subTest(name=name),self.assertRaises(ValueError):self.inspect(name,snapshot)
        for cv,iv in ((None,snapshot['inventory_version']),(snapshot['catalog_version'],None),('bad','bad')):
            with self.assertRaises(ValueError):inspection.inspect_storage_entry(self.archive,'fixture',self.catalog.name,expected_catalog=cv,expected_inventory=iv)

    def test_cancellation_and_gate_contention_cleanly_release(self):
        snapshot=self.inventory();before=self.files()
        with RecordingGate(self.archive.root,exclusive=True):
            with self.assertRaises(OSError):self.inspect(self.catalog.name,snapshot)
        calls=[]
        def cancel():
            calls.append(1)
            if len(calls)==6:raise TimeoutError('cancelled')
        with self.assertRaises(TimeoutError):self.inspect(self.catalog.name,snapshot,check=cancel)
        self.assertEqual(before,self.files());self.assertEqual(self.inspect(self.catalog.name)['status'],'inspected')

    def test_cli_worker_parity_and_cancel(self):
        snapshot=self.inventory();request=dict(operation='storage_inspect',catalog_file=self.catalog.name,entry_name=self.sid+'.jsonl',
            expected_version=snapshot['catalog_version'],expected_inventory_version=snapshot['inventory_version'])
        direct=browse(self.archive.root,request);job=TranscriptJob(self.archive.root,request,timeout=10);self.addCleanup(job.cancel)
        deadline=time.monotonic()+12;result=None
        while result is None and time.monotonic()<deadline:result=job.poll();time.sleep(.01)
        self.assertIsNotNone(result);self.assertEqual(result['evidence'],direct['evidence']);self.assertTrue(result['owned_resources_closed'])
        cancelled=TranscriptJob(self.archive.root,request,timeout=10);self.addCleanup(cancelled.cancel)
        self.assertTrue(cancelled.cancel()['owned_resources_closed']);self.assertIsNotNone(cancelled.process.poll())
        output=subprocess.run([sys.executable,'tools/inspect_transcript_storage.py',str(self.catalog),'--inspect',self.sid+'.jsonl',
            '--expected-version',snapshot['catalog_version'],'--inventory-version',snapshot['inventory_version']],cwd=ROOT,capture_output=True,text=True,
            timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(output.returncode,0,output.stderr);self.assertEqual(json.loads(output.stdout)['evidence'],direct['evidence'])
        with self.assertRaises(ValueError):browse(self.archive.root,dict(request,publish=True))

    def test_cli_uncertainty_and_ambiguous_options_return_nonzero(self):
        service,published=self.navigation();service._edit_path(published['edit_id'],'receipt').unlink()
        snapshot=self.inventory();before=self.files()
        command=[sys.executable,'tools/inspect_transcript_storage.py',str(self.catalog),'--inspect',
            service._edit_path(published['edit_id'],'intent').name,'--expected-version',snapshot['catalog_version'],
            '--inventory-version',snapshot['inventory_version']]
        result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(result.returncode,2);self.assertEqual(json.loads(result.stdout)['publication_status'],'uncertain')
        result=subprocess.run(command+['--attention-only'],cwd=ROOT,capture_output=True,text=True,timeout=15,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(result.returncode,2);self.assertIn('cannot be combined',json.loads(result.stderr)['error'])
        self.assertEqual(before,self.files())


if __name__=='__main__':unittest.main()
