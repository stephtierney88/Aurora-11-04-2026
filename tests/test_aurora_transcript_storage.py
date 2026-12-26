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
from aurora_transcript_navigation_store import NavigationStore
from aurora_transcript_store import TranscriptStore
import aurora_transcript_storage as storage

ROOT = Path(__file__).resolve().parents[1]


class StorageInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='.aurora-storage-unit-', dir=ROOT); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.store = TranscriptStore(self.root/'journal'); self.archive = TranscriptArchive(self.store.root)
        for n in range(4): self.store.append('fixture', 'test', dict(text='PRIVATE_BODY_SENTINEL '+str(n)))
        self.sid = self.archive.seal('fixture')['segment']['handle']['segment_id']
        self.catalog = self.archive.catalog_path('fixture'); self.version = self.archive.catalog('fixture')['version']

    def inventory(self, **kw): return storage.storage_inventory(self.archive, 'fixture', **kw)

    def files(self): return {p.name:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()}

    def rows(self, **kw): return {r['name']:r for r in self.inventory(limit=100, **kw)['hits']}

    def test_no_body_or_evidence_reads_and_byte_preservation(self):
        poison = {'transcript-reference-'+'a'*64+'.json':b'PRIVATE_BODY_SENTINEL invalid JSON',
                  'navigation-revision-'+'b'*64+'.json':b'invalid JSON',
                  'catalog-edit-'+'c'*32+'.intent.json':b'invalid JSON',
                  'catalog-edit-'+'c'*32+'.receipt.json':b'invalid JSON',
                  '.'+'d'*32+'.pending':b'PRIVATE_BODY_SENTINEL abandoned write'}
        for name,raw in poison.items(): (self.archive.root/name).write_bytes(raw)
        before = self.files()
        with patch.object(TranscriptArchive,'read_segment',side_effect=AssertionError('body read')), patch.object(NavigationStore,'_read_revision',side_effect=AssertionError('revision read')):
            result = self.inventory(); again = self.inventory()
        self.assertEqual(before,self.files()); self.assertEqual(result['inventory_version'],again['inventory_version'])
        self.assertNotIn('PRIVATE_BODY_SENTINEL',json.dumps(result)); self.assertTrue(result['metadata_only']); self.assertFalse(result['content_verified'])
        self.assertFalse(result['recovery_allowed']); self.assertTrue(result['directory_enumeration_complete'])
        rows = {r['name']:r for r in result['hits']}
        paired = rows['catalog-edit-'+'c'*32+'.intent.json']
        self.assertEqual(paired['counterpart']['presence'],'file'); self.assertEqual(paired['publication_status'],'not_checked')
        self.assertEqual(rows['.'+'d'*32+'.pending']['conversation_scope'],'unknown_without_content_inspection')

    def test_pair_absence_never_implies_failed_or_completed(self):
        intent = 'navigation-edit-'+'a'*32+'.intent.json'; receipt = 'catalog-edit-'+'b'*32+'.receipt.json'
        for name in (intent,receipt): (self.archive.root/name).write_bytes(b'{}')
        rows = self.rows(attention_only=True)
        self.assertIn('receipt_not_present',rows[intent]['attention']); self.assertIn('intent_not_present',rows[receipt]['attention'])
        for row in rows.values(): self.assertEqual(row['publication_status'],'not_checked')

    def test_real_uncertain_navigation_receipt_remains_uncertain(self):
        service = NavigationStore(self.archive); draft = dict(version=1,conversation_id='fixture',chapters=[],collections=[])
        plan = service.preview('fixture',self.version,None,draft); edit_id = uuid.uuid4().hex
        result = service.publish('fixture',self.version,None,draft,edit_id=edit_id,preview_hash=plan['request_hash'])
        service._edit_path(edit_id,'receipt').unlink()
        before = self.files(); rows = self.rows(family='navigation_edit')
        self.assertIn('receipt_not_present',rows[service._edit_path(edit_id,'intent').name]['attention'])
        status = service.status('fixture',edit_id)
        self.assertEqual(status['status'],'uncertain'); self.assertEqual(status['current_matches'],'after')
        self.assertEqual(before,self.files()); self.assertEqual(service.current('fixture')['navigation_version'],result['after_version'])

    def test_declared_missing_and_nonselected_export_are_distinct(self):
        self.archive.compress_segment('fixture',self.sid,publish=True,minimum_savings_percent=0)
        self.archive.root.joinpath(self.sid+'.jsonl.gz').unlink()
        other = 'segment-'+'a'*48+'.jsonl'; (self.archive.root/other).write_bytes(b'other conversation perhaps')
        rows = self.rows()
        missing = rows[self.sid+'.jsonl.gz']; self.assertEqual(missing['entry_type'],'missing')
        self.assertEqual(missing['catalogue_relation'],'declared_by_selected_catalogue')
        self.assertEqual(rows[other]['catalogue_relation'],'not_in_selected_catalogue')
        self.assertIn('another catalogue',rows[other]['next_step'])
        self.assertEqual(rows[other]['conversation_scope'],'unknown_without_content_inspection')

    def test_known_and_other_conversation_names_do_not_read_other_catalogues(self):
        (self.archive.root/'catalog-other.json').write_bytes(b'not valid JSON')
        rows = self.rows(family='catalogue')
        self.assertEqual(rows['catalog-other.json']['conversation_scope'],'other_named_conversation')
        self.assertEqual(rows[self.catalog.name]['conversation_scope'],'selected')

    def test_pages_are_fenced_and_include_all_names(self):
        for n in range(60): (self.archive.root/f'opaque-{n:03}.txt').write_text('unread')
        first = self.inventory(family='unrecognized',limit=25)
        second = self.inventory(family='unrecognized',limit=25,offset=25,expected_inventory=first['inventory_version'])
        last = self.inventory(family='unrecognized',limit=25,offset=50,expected_inventory=first['inventory_version'])
        self.assertEqual((len(first['hits']),len(second['hits']),len(last['hits'])),(25,25,10))
        self.assertIsNone(last['next_offset']); self.assertEqual(len({r['name'] for p in (first,second,last) for r in p['hits']}),60)
        with self.assertRaisesRegex(ValueError,'require'): self.inventory(offset=25)
        (self.archive.root/'opaque-000.txt').write_text('changed length')
        with self.assertRaisesRegex(ValueError,'changed'): self.inventory(offset=25,expected_inventory=first['inventory_version'])

    def test_source_version_changes_reject_old_pages(self):
        first = self.inventory(); value = json.loads(self.catalog.read_text()); value['title']='Updated'
        self.catalog.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError,'Catalogue changed'): self.inventory(expected_catalog=self.version)
        with self.assertRaisesRegex(ValueError,'changed'): self.inventory(expected_inventory=first['inventory_version'])

    def test_scan_bound_has_no_partial_absence_claim(self):
        with patch.object(storage,'MAX_ENTRIES',1):
            with self.assertRaisesRegex(ValueError,'no partial'): self.inventory()

    def test_directories_never_recurse_and_recognized_names_are_unusable(self):
        directory = self.archive.root/'unrelated'; directory.mkdir(); (directory/'do-not-open.txt').write_text('secret')
        name = 'navigation-edit-'+'c'*32+'.receipt.json'; (self.archive.root/name).mkdir()
        rows = self.rows()
        self.assertEqual(rows['unrelated']['entry_type'],'directory'); self.assertNotIn('do-not-open.txt',rows)
        self.assertIn('directory_instead_of_file',rows[name]['attention'])

    def test_symlink_and_reparse_metadata_not_followed(self):
        class Entry:
            name='catalog-edit-'+'e'*32+'.intent.json'
            def stat(self,**kwargs):
                self.request=kwargs
                class Info:
                    st_mode=0o120777;st_file_attributes=0x400;st_size=12;st_mtime=0;st_mtime_ns=0
                return Info()
        entry=Entry(); result=storage.entry_metadata(entry)
        self.assertEqual(entry.request,dict(follow_symlinks=False));self.assertEqual(result['entry_type'],'unsafe_link')
        class Unavailable:
            name='gone'
            def stat(self,**kwargs): raise PermissionError('private error text')
        result=storage.entry_metadata(Unavailable())
        self.assertEqual(result['entry_type'],'unavailable');self.assertNotIn('private error',json.dumps(result))

    def test_rejects_bad_options_and_missing_gate_without_creating_it(self):
        for kw in (dict(offset=True),dict(limit=False),dict(limit=101),dict(family='delete'),dict(attention_only=1),
                   dict(expected_inventory='x'),dict(expected_catalog=1),dict(offset=-1)):
            with self.subTest(kw=kw), self.assertRaises(ValueError): self.inventory(**kw)
        gate=self.archive.root/'recording.guard';gate.unlink()
        with self.assertRaises(FileNotFoundError):self.inventory()
        self.assertFalse(gate.exists())
        absent=TranscriptArchive(self.root/'nonexistent')
        with self.assertRaises(FileNotFoundError):storage.storage_inventory(absent,'fixture')
        self.assertFalse(absent.root.exists())

    def test_gate_contention_and_cancellation_preserve_files(self):
        before=self.files()
        with RecordingGate(self.archive.root,exclusive=True):
            with self.assertRaises(OSError):self.inventory()
        calls=[]
        def cancel():
            calls.append(1)
            if len(calls)>=4:raise TimeoutError('cancelled')
        with self.assertRaises(TimeoutError):self.inventory(check=cancel)
        self.assertEqual(before,self.files());self.assertEqual(self.inventory()['status'],'inventory')

    def test_abrupt_staging_exit_inventory_does_not_adopt_or_remove(self):
        script="""import os,sys
from pathlib import Path
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import publish_file
root=Path(sys.argv[1]);calls=0
def check():
 global calls
 calls+=1
 if calls==3:os._exit(73)
with RecordingGate(root,exclusive=True):
 publish_file(root/('segment-'+'b'*48+'.jsonl'),[b'owned staged bytes'],check=check)
"""
        result=subprocess.run([sys.executable,'-X','utf8','-c',script,str(self.archive.root)],cwd=ROOT,capture_output=True,timeout=15,
                              creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(result.returncode,73,result.stderr)
        before=self.files();result=self.inventory(family='staging')
        self.assertEqual(result['total'],1);self.assertIn('staging_candidate',result['hits'][0]['attention'])
        self.assertEqual(before,self.files());self.assertFalse(result['recovery_allowed'])

    def test_worker_cli_and_cancel(self):
        request=dict(operation='storage_inventory',catalog_file=self.catalog.name,limit=2)
        direct=browse(self.archive.root,request);self.assertEqual(direct['status'],'inventory')
        job=TranscriptJob(self.archive.root,request,timeout=10);self.addCleanup(job.cancel)
        deadline=time.monotonic()+12;result=None
        while result is None and time.monotonic()<deadline:result=job.poll();time.sleep(.01)
        self.assertIsNotNone(result);self.assertTrue(result['owned_resources_closed']);self.assertEqual(result['inventory_version'],direct['inventory_version'])
        cancelled=TranscriptJob(self.archive.root,request,timeout=10);self.addCleanup(cancelled.cancel)
        self.assertTrue(cancelled.cancel()['owned_resources_closed']);self.assertIsNotNone(cancelled.process.poll())
        output=subprocess.run([sys.executable,'tools/inspect_transcript_storage.py',str(self.catalog),'--limit','2'],cwd=ROOT,
                              capture_output=True,text=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(output.returncode,0,output.stderr);self.assertEqual(json.loads(output.stdout)['inventory_version'],direct['inventory_version'])
        with self.assertRaises(ValueError):browse(self.archive.root,dict(request,delete=True))


if __name__=='__main__':unittest.main()
