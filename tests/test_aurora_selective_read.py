import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import aurora_selective_read as module
from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
from aurora_recording_gate import RecordingGate
from aurora_summary_context import SummaryWorkspace, digest
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import browse, TranscriptJob
from aurora_transcript_store import TranscriptStore
from aurora_workspace_navigation import WorkspaceNavigationJob

ROOT = Path(__file__).resolve().parents[1]


class SelectiveReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='.aurora-selective-read-', dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = SummaryWorkspace(self.root/'context')
        self.text = 'Before\n地図😀 e\u0301\r\nAfter\nhttps://invalid.example/image.png'
        self.record = self.store.create(self.text, 'Fixture', original_path=str(self.root/'do-not-open.png'))
        self.sid = self.record['id']; self.wversion = self.store.snapshot()['version']
        journal = TranscriptStore(self.root/'journal'); self.archive = TranscriptArchive(journal.root)
        for i in range(6): journal.append('fixture', 'synthetic', dict(text=f'Event {i+1} '+ 'x'*500))
        receipt = self.archive.seal('fixture', 2, 5)
        self.aid = receipt['segment']['handle']['segment_id']
        self.aversion = self.archive.catalog('fixture')['version']

    def read(self, domain, **kw):
        if domain == 'workspace':
            options = dict(expected_version=self.wversion, start=7, end=15); options.update(kw)
            return module.read_workspace_portion(self.store, self.sid, **options)
        options = dict(expected_version=self.aversion, start_seq=3, end_seq=4); options.update(kw)
        return module.read_archive_portion(self.archive, 'fixture', self.aid, **options)

    def files(self):
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_exact_unicode_characters_and_coverage(self):
        result = self.read('workspace')
        self.assertEqual(result['content'], dict(text=self.text[7:15]))
        self.assertEqual(result['coverage'], dict(total=len(self.text), returned=8,
            omitted_before=7, omitted_after=len(self.text)-15, complete_source=False,
            complete_selection=True, next_start=15))
        self.assertTrue(result['selection']['end_exclusive'])
        self.assertEqual(result['verification']['digest'], self.record['digest'])
        self.assertFalse(result['actual_inclusion']); self.assertEqual(result['external_targets_opened'], 0)

    def test_archive_exact_events_keep_existing_authority_and_lineage(self):
        result = self.read('archive')
        legacy = self.archive.read_segment('fixture', self.aid, after=2, limit=2)
        self.assertEqual(result['content']['events'], legacy['events'])
        self.assertEqual(result['verification']['source_snapshot'], legacy['source_snapshot'])
        self.assertEqual(result['verification']['digest'], legacy['sha256'])
        self.assertEqual(result['coverage'], dict(total=4, returned=2, omitted_before=1,
            omitted_after=1, complete_source=False, complete_selection=True, next_start_seq=5))
        self.assertFalse(result['verification']['journal_opened'])
        self.assertFalse(result['selection']['end_exclusive'])

    def test_full_selected_source_and_adjacent_portions_reconstruct(self):
        left = self.read('workspace', start=0, end=7)
        right = self.read('workspace', start=7, end=len(self.text))
        self.assertEqual(left['content']['text']+right['content']['text'], self.text)
        self.assertIsNone(right['coverage']['next_start'])
        full = self.read('workspace', start=0, end=len(self.text))
        self.assertTrue(full['coverage']['complete_source'])
        full = self.read('archive', start_seq=2, end_seq=5)
        self.assertTrue(full['coverage']['complete_source'])
        self.assertIsNone(full['coverage']['next_start_seq'])

    def test_preview_handles_lead_to_exact_versions(self):
        workspace = preview_workspace_navigation(self.store, [self.sid], expected_version=self.wversion)
        archive = preview_archive_navigation(self.archive, 'fixture', [self.aid], expected_version=self.aversion)
        for domain, preview in (('workspace', workspace), ('archive', archive)):
            result = self.read(domain, expected_version=preview['source']['version'])
            self.assertEqual(result['source'], preview['source'])
            self.assertEqual(result['handle']['digest'], preview['cards'][0]['handle']['declared_digest'])

    def test_content_digest_is_reproducible_and_not_source_digest(self):
        for domain in ('workspace','archive'):
            result = self.read(domain)
            encoded = json.dumps(result['content'], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
            self.assertEqual(hashlib.sha256(encoded).hexdigest(), result['content_sha256'])
            self.assertNotEqual(result['content_sha256'], result['handle']['digest'])

    def test_bad_ranges_types_and_byte_limits_reject(self):
        changes = [dict(start=-1,end=2),dict(start=2,end=2),dict(start=True,end=3),
                   dict(start=0,end=32769),dict(start=0,end=len(self.text)+1),dict(start='0')]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError): self.read('workspace', **change)
        changes = [dict(start_seq=0,end_seq=2),dict(start_seq=2,end_seq=102),dict(start_seq=1),
                   dict(end_seq=6),dict(start_seq=4,end_seq=3),dict(start_seq=2.0),dict(representation='auto')]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError): self.read('archive', **change)
        for domain in ('workspace','archive'):
            for value in (True, 0, -1, 128*1024+1, '100'):
                with self.subTest(domain=domain,value=value), self.assertRaises(ValueError): self.read(domain,max_bytes=value)

    def test_byte_budget_never_silently_clips(self):
        with self.assertRaisesRegex(ValueError, 'max_bytes'): self.read('workspace',max_bytes=1)
        one = self.archive.read_segment('fixture',self.aid,after=2,limit=1)['events'][0]
        size = len(json.dumps(one,ensure_ascii=False,sort_keys=True,separators=(',', ':')).encode('utf-8'))+1
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            self.read('archive',max_bytes=size+10)
        with self.assertRaisesRegex(ValueError, 'First event'): self.read('archive',max_bytes=1)

    def test_invalid_or_stale_versions_reject_before_bodies(self):
        with patch.object(self.store,'read',side_effect=AssertionError('body')), \
             patch.object(self.archive,'read_segment',side_effect=AssertionError('body')):
            for domain in ('workspace','archive'):
                for version in (None, '', 'f'*64):
                    with self.subTest(domain=domain,version=version), self.assertRaises(ValueError):
                        self.read(domain,expected_version=version)
        self.store.create('new','New')
        with self.assertRaisesRegex(ValueError,'changed'):self.read('workspace')

    def test_self_consistent_replacement_cannot_escape_index_digest(self):
        path = self.store.root/(self.sid+'.json'); record = json.loads(path.read_text(encoding='utf-8'))
        record.pop('digest'); record['text'] = 'substituted'; record['digest'] = digest(record)
        path.write_text(json.dumps(record),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'index/record digest'): self.read('workspace')

    def test_missing_or_corrupt_body_preserves_files_and_no_external_fallback(self):
        for domain,path in (('workspace',self.store.root/(self.sid+'.json')),('archive',self.archive.root/(self.aid+'.jsonl'))):
            original = path.read_bytes()
            for data in (None,b'CORRUPT'):
                if data is None: path.unlink()
                else:path.write_bytes(data)
                before = self.files()
                with self.subTest(domain=domain,data=data), self.assertRaises((OSError,ValueError)):self.read(domain)
                self.assertEqual(self.files(),before)
            path.write_bytes(original)

    def test_unselected_corrupt_sources_are_not_read(self):
        other = self.store.create('other','Other')
        (self.store.root/(other['id']+'.json')).write_bytes(b'corrupt')
        self.wversion = self.store.snapshot()['version']
        self.assertEqual(self.read('workspace')['content']['text'],self.text[7:15])

    def test_corruption_outside_returned_range_still_rejects(self):
        path = self.archive.root/(self.aid+'.jsonl')
        lines = path.read_bytes().splitlines(keepends=True)
        last = json.loads(lines[-1]); self.assertEqual(last['seq'],5)
        last['payload']['text']='CORRUPTED OUTSIDE REQUESTED EVENTS 3 AND 4'
        lines[-1]=(json.dumps(last)+'\n').encode('utf-8'); path.write_bytes(b''.join(lines))
        with self.assertRaises(ValueError):self.read('archive')

    def test_saved_record_not_editable_sibling_or_external_target(self):
        (self.store.root/(self.sid+'.txt')).write_text('EDITABLE SIBLING CHANGED',encoding='utf-8')
        (self.root/'do-not-open.png').write_bytes(b'NOT_AN_IMAGE')
        with patch.object(self.archive.store,'connection',side_effect=AssertionError('journal accessed')):
            self.read('archive')
        result = self.read('workspace')
        self.assertEqual(result['content']['text'],self.text[7:15])
        self.assertEqual(result['external_targets_opened'],0)

    def test_cancellation_after_content_assembly_discards_result(self):
        before = self.files(); original = module._result
        for domain in ('workspace','archive'):
            assembled = False
            def completed(*args,**kwargs):
                nonlocal assembled
                result = original(*args,**kwargs); assembled = True; return result
            def cancel():
                if assembled:raise TimeoutError('cancelled after assembly')
            with patch.object(module,'_result',completed),self.assertRaises(TimeoutError):self.read(domain,check=cancel)
        self.assertEqual(self.files(),before)

    def test_gzip_is_explicit_and_equivalent_without_plain_original(self):
        with self.assertRaisesRegex(ValueError, 'gzip copy'): self.read('archive',representation='gzip')
        self.archive.compress_segment('fixture',self.aid,publish=True,minimum_savings_percent=0)
        self.aversion = self.archive.catalog('fixture')['version']
        plain = self.read('archive')
        (self.archive.root/(self.aid+'.jsonl')).unlink()
        compressed = self.read('archive',representation='gzip')
        self.assertEqual(plain['content'],compressed['content'])
        self.assertEqual(plain['content_sha256'],compressed['content_sha256'])
        with self.assertRaises(OSError):self.read('archive')

    def test_cancellation_and_output_cap_preserve_bytes(self):
        before = self.files()
        for domain in ('workspace','archive'):
            for stop in (1,3,4):
                calls = 0
                def cancel():
                    nonlocal calls
                    calls += 1
                    if calls == stop:raise TimeoutError('cancelled')
                with self.subTest(domain=domain,stop=stop),self.assertRaises(TimeoutError):self.read(domain,check=cancel)
            with patch.object(module,'MAX_RESULT_BYTES',100),self.assertRaisesRegex(ValueError,'output bound'):
                self.read(domain)
        self.assertEqual(self.files(),before)

    def test_catalogue_changes_during_result_construction_discard(self):
        original = module._result
        for domain in ('workspace','archive'):
            path = self.store.root/'index.json' if domain == 'workspace' else self.archive.catalog_path('fixture')
            def changed(*args,**kwargs):
                result = original(*args,**kwargs); data = json.loads(path.read_text(encoding='utf-8'))
                if domain == 'workspace':data['records'][0]['label']='Changed'
                else:data['title']='Changed'
                path.write_text(json.dumps(data),encoding='utf-8'); return result
            with patch.object(module,'_result',changed),self.assertRaisesRegex(ValueError,'changed during'):self.read(domain)

    def test_noncreating_gate_and_contention(self):
        for domain,root in (('workspace',self.store.root),('archive',self.archive.root)):
            with RecordingGate(root,exclusive=True),self.assertRaises(OSError):self.read(domain)
            self.read(domain)
            (root/'recording.guard').unlink(); before=self.files()
            with self.assertRaises(OSError):self.read(domain)
            self.assertEqual(self.files(),before)

    def requests(self):
        return [
            (WorkspaceNavigationJob,self.store.root,dict(operation='workspace_read',source_id=self.sid,
                expected_version=self.wversion,start=7,end=15)),
            (TranscriptJob,self.archive.root,dict(operation='selective_read',segment_id=self.aid,
                catalog_file=self.archive.catalog_path('fixture').name,expected_version=self.aversion,start_seq=3,end_seq=4))]

    def test_strict_worker_adapters_and_legacy_read(self):
        for index,(_,root,request) in enumerate(self.requests()):
            adapter = module.read_workspace_request if index == 0 else browse
            result = adapter(root,request)
            self.assertEqual(result['status'],'verified')
            for change in (dict(unknown=True),dict(expected_version=None)):
                with self.assertRaises(ValueError):adapter(root,dict(request,**change))
            for key in ('start' if index==0 else 'start_seq','expected_version'):
                incomplete = dict(request); incomplete.pop(key)
                with self.assertRaises(ValueError):adapter(root,incomplete)
        legacy = browse(self.archive.root,dict(operation='read',segment_id=self.aid,
            catalog_file=self.archive.catalog_path('fixture').name,expected_version=self.aversion,after=2,limit=2))
        self.assertEqual(legacy['events'],self.read('archive')['content']['events'])

    def test_actual_owned_workers_finish_and_cancel(self):
        before = self.files()
        for job_type,root,request in self.requests():
            job = job_type(root,request,timeout=8)
            try:
                deadline = time.monotonic()+10
                while job.poll() is None and time.monotonic()<deadline:time.sleep(.01)
                self.assertIsNotNone(job.result)
                self.assertEqual(job.result['status'],'verified',job.result)
                self.assertIsNotNone(job.process.poll())
            finally:job.cancel('test_cleanup')
            job = job_type(root,request,timeout=8)
            try:
                self.assertEqual(job.cancel('test_cancel')['status'],'test_cancel')
                self.assertIsNotNone(job.process.poll())
            finally:job.cancel('test_cleanup')
        self.assertEqual(self.files(),before)

    def test_cli_parity_and_wrong_domain_errors(self):
        commands = [('--workspace',str(self.store.root),'--source-id',self.sid,self.wversion,'7','15'),
                    ('--catalog',str(self.archive.catalog_path('fixture')),'--segment-id',self.aid,self.aversion,'3','4')]
        for domain, values in zip(('workspace','archive'),commands):
            flag,path,idflag,identity,version,start,end = values
            base = [sys.executable,'-B',str(ROOT/'tools/read_navigation_source.py'),flag,path,idflag,identity,
                    '--expected-version',version,'--start',start,'--end',end]
            result = subprocess.run(base,capture_output=True,text=True,timeout=10,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['content'],self.read(domain)['content'])
            wrong = ['--representation','plain'] if domain=='workspace' else ['--source-id',self.sid]
            result = subprocess.run(base+wrong,capture_output=True,text=True,timeout=10,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,2);self.assertEqual(json.loads(result.stderr)['status'],'error')


if __name__ == '__main__': unittest.main()
