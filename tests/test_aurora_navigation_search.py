import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import aurora_navigation_search as module
from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
from aurora_recording_gate import RecordingGate
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import browse, TranscriptJob
from aurora_transcript_store import TranscriptStore
from aurora_workspace_navigation import search_workspace_request, WorkspaceNavigationJob

ROOT = Path(__file__).resolve().parents[1]


class NavigationSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='.aurora-nav-search-', dir=ROOT)
        self.addCleanup(self.temp.cleanup); self.root = Path(self.temp.name)
        self.store = SummaryWorkspace(self.root/'context')
        descriptions = ['Ordinary catalogue prose. '*8+'wayfinding', 'Different material', 'Wayfinding outside scope']
        self.records = [self.store.create('BODY_ONLY_SECRET_'+str(i), 'Notebook '+str(i),
            description=text, keywords=[f'tag-{n}' for n in range(8)]+(['wayfinding'] if i==0 else []))
            for i,text in enumerate(descriptions)]
        self.wids = [r['id'] for r in self.records]; self.wversion = self.store.snapshot()['version']
        journal = TranscriptStore(self.root/'journal'); self.archive = TranscriptArchive(journal.root); self.sids=[]
        for i,text in enumerate(descriptions, 1):
            journal.append('fixture','synthetic',dict(text='ARCHIVE_BODY_SECRET_'+str(i)))
            receipt = self.archive.seal('fixture',i,i,metadata=dict(title='Fixture team',
                segment_title='Notebook '+str(i-1),segment_description=text,
                segment_keywords=self.records[i-1]['keywords']))
            self.sids.append(receipt['segment']['handle']['segment_id'])
        self.aversion = self.archive.catalog('fixture')['version']

    def files(self):
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def search(self,domain,**kw):
        ids = kw.pop('ids',self.wids[:2] if domain=='workspace' else self.sids[:2])
        options=dict(expected_version=self.wversion if domain=='workspace' else self.aversion, query='wayfinding')
        options.update(kw)
        if domain=='workspace': return module.search_workspace_candidates(self.store,ids,**options)
        return module.search_archive_candidates(self.archive,'fixture',ids,**options)

    def test_full_metadata_matches_beyond_card_shortening_and_keeps_scope(self):
        for domain,ids in (('workspace',self.wids),('archive',self.sids)):
            with self.subTest(domain=domain):
                result=self.search(domain)
                self.assertEqual(result['candidate_ids'],[ids[0]])
                self.assertEqual(result['coverage']['unmatched_ids'],[ids[1]])
                self.assertEqual(result['coverage']['unselected'],1)
                self.assertEqual(result['hits'][0]['matched_fields'],['description','keywords'])
                self.assertFalse(result['actual_inclusion']);self.assertFalse(result['body_fallback'])
                self.assertNotIn('BODY_',json.dumps(result))
                if domain=='workspace':
                    self.assertEqual(result['display_shortening'][0]['field'],'description')
                    self.assertIn('lexical',result['ordering'])
                else:self.assertIn('not relevance',result['ordering'])

    def test_no_matches_is_empty_without_expansion(self):
        for domain in ('workspace','archive'):
            result=self.search(domain,query='no-such-keyword')
            self.assertEqual(result['status'],'searched');self.assertEqual(result['candidate_ids'],[])
            self.assertEqual(result['coverage']['matched'],0)
            self.assertEqual(result['coverage']['selected'],2)
            self.assertIn('No matches never means all',result['next_step'])

    def test_existing_all_any_phrase_and_unicode_rules(self):
        for domain in ('workspace','archive'):
            with self.subTest(domain=domain):
                self.assertEqual(len(self.search(domain,query='wayfinding absent',match='all')['hits']),0)
                self.assertEqual(len(self.search(domain,query='wayfinding absent',match='any')['hits']),1)
                hit=self.search(domain,query='  ORDINARY CATALOGUE  ',match='phrase')
                self.assertEqual(len(hit['hits']),1);self.assertEqual(hit['query'],'ORDINARY CATALOGUE')
        self.assertEqual(module.normalize_navigation_query(' 地図 道順 '),dict(query='地図 道順',match='all'))

    def test_catalogue_wide_matches_explain_their_shared_field(self):
        result=self.search('archive',query='Fixture team',match='phrase')
        self.assertEqual(set(result['candidate_ids']),set(self.sids[:2]))
        self.assertTrue(all('conversation_title' in row['matched_fields'] for row in result['hits']))
        self.assertIn('deliberately excluded',result['search_details']['sequence_gap_scope'])

    def test_readers_are_never_called_and_bytes_stay_unchanged(self):
        (self.store.root/(self.wids[0]+'.json')).unlink()
        (self.archive.root/(self.sids[0]+'.jsonl')).write_text('CORRUPT',encoding='utf-8')
        before=self.files()
        with patch.object(self.store,'read',side_effect=AssertionError('body read')), \
             patch.object(self.archive,'read_segment',side_effect=AssertionError('export read')), \
             patch.object(self.archive.store,'verify',side_effect=AssertionError('journal read')):
            for domain in ('workspace','archive'):
                result=self.search(domain)
                self.assertEqual(result['coverage']['source_bodies_read'],0)
                self.assertFalse(result['coverage']['source_bodies_verified'])
        self.assertEqual(self.files(),before)

    def test_invalid_selection_query_version_and_mode_reject_before_creation(self):
        for domain,ids in (('workspace',self.wids),('archive',self.sids)):
            for changes in (dict(ids=[]),dict(ids=[ids[0]]*2),dict(ids=ids*6),dict(ids=['missing']),
                            dict(query=''),dict(query=None),dict(query='x'*257),dict(query='x '*13),
                            dict(match='regex'),dict(expected_version=None),dict(expected_version='f'*64)):
                with self.subTest(domain=domain,changes=changes),self.assertRaises(ValueError):self.search(domain,**changes)
        missing=self.root/'missing'
        with self.assertRaises(OSError):
            module.search_workspace_candidates(SummaryWorkspace(missing),[self.wids[0]],expected_version=self.wversion,query='map')
        self.assertFalse(missing.exists())

    def test_missing_guard_is_not_created_and_writer_contention_rejects(self):
        for domain,root in (('workspace',self.store.root),('archive',self.archive.root)):
            with RecordingGate(root,exclusive=True),self.assertRaises(OSError):self.search(domain)
            self.assertEqual(len(self.search(domain)['hits']),1)
            (root/'recording.guard').unlink();before=self.files()
            with self.assertRaises(OSError):self.search(domain)
            self.assertEqual(self.files(),before)

    def test_stale_cached_workspace_and_archive_versions_reject(self):
        self.store.create('new','New record')
        with self.assertRaisesRegex(ValueError,'changed'):self.search('workspace')
        path=self.archive.catalog_path('fixture');data=json.loads(path.read_text());data['description']='changed'
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,'changed'):self.search('archive')

    def test_concurrent_uncooperative_changes_discard_results(self):
        original=module._result
        for domain in ('workspace','archive'):
            path=self.store.root/'index.json' if domain=='workspace' else self.archive.catalog_path('fixture')
            def change(*args,**kw):
                result=original(*args,**kw);data=json.loads(path.read_text())
                if domain=='workspace':data['records'][0]['label']='Changed'
                else:data['title']='Changed'
                path.write_text(json.dumps(data));return result
            with patch.object(module,'_result',change),self.assertRaisesRegex(ValueError,'changed during'):
                self.search(domain)

    def test_cooperative_cancellation_and_output_bounds_preserve_bytes(self):
        before=self.files()
        for domain in ('workspace','archive'):
            calls=0
            def cancel():
                nonlocal calls
                calls+=1
                if calls==3:raise TimeoutError('cancelled')
            with self.assertRaises(TimeoutError):self.search(domain,check=cancel)
            with patch.object(module,'MAX_RESULT_BYTES',100),self.assertRaisesRegex(ValueError,'output bound'):
                self.search(domain)
        self.assertEqual(self.files(),before)

    def test_explicit_hit_preview_keeps_small_budget_failure_and_legacy_choices(self):
        for domain in ('workspace','archive'):
            search=self.search(domain)
            options=dict(expected_version=search['source']['version'],options={'max_tokens':1})
            preview=(preview_workspace_navigation(self.store,search['candidate_ids'],**options) if domain=='workspace'
                else preview_archive_navigation(self.archive,'fixture',search['candidate_ids'],**options))
            self.assertEqual(preview['status'],'budget_too_small');self.assertEqual(preview['text'],'')
            self.assertEqual(search['coverage']['matched'],1)

    def request(self,domain):
        return (dict(operation='workspace_search',source_ids=self.wids[:2],expected_version=self.wversion,query='wayfinding')
            if domain=='workspace' else dict(operation='discovery_search',catalog_file='catalog-fixture.json',
                segment_ids=self.sids[:2],expected_version=self.aversion,query='wayfinding'))

    def test_worker_adapters_reuse_service_and_reject_extra_options(self):
        for domain in ('workspace','archive'):
            fn=(lambda request:search_workspace_request(self.store.root,request)) if domain=='workspace' else (lambda request:browse(self.archive.root,request))
            request=self.request(domain);result=fn(request);result.pop('operation',None)
            self.assertEqual(result,self.search(domain))
            for changes in (dict(expected_version=None),dict(options={}),dict(fields='text'),dict(path='outside')):
                with self.subTest(domain=domain,changes=changes),self.assertRaises(ValueError):fn(dict(request,**changes))

    def test_real_workers_close_and_cancel_without_writes(self):
        before=self.files()
        for domain,kind,root in (('workspace',WorkspaceNavigationJob,self.store.root),('archive',TranscriptJob,self.archive.root)):
            job=kind(root,self.request(domain),timeout=10);self.addCleanup(job.cancel)
            deadline=time.monotonic()+12;result=None
            while result is None and time.monotonic()<deadline:result=job.poll();time.sleep(.01)
            self.assertIsNotNone(result);self.assertEqual(result['status'],'searched');self.assertTrue(result['owned_resources_closed'])
            self.assertIsNotNone(job.process.poll())
            job=kind(root,self.request(domain),timeout=10);self.addCleanup(job.cancel)
            self.assertEqual(job.cancel()['status'],'cancelled');self.assertIsNotNone(job.process.poll())
        self.assertEqual(self.files(),before)

    def test_cli_both_sources_reject_mixed_paths_and_keep_no_match_success(self):
        before=self.files()
        for domain in ('workspace','archive'):
            args=(['--workspace',str(self.store.root),'--source-id',self.wids[0],'--expected-version',self.wversion]
                if domain=='workspace' else ['--catalog',str(self.archive.catalog_path('fixture')),'--segment-id',self.sids[0],'--expected-version',self.aversion])
            command=[sys.executable,str(ROOT/'tools/search_navigation_sources.py'),*args,'--query','no-match']
            result=subprocess.run(command,capture_output=True,text=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['candidate_ids'],[])
            extra=['--segment-id',self.sids[0]] if domain=='workspace' else ['--source-id',self.wids[0]]
            bad=subprocess.run(command+extra,capture_output=True,text=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(bad.returncode,2);self.assertEqual(json.loads(bad.stderr)['status'],'error')
        self.assertEqual(self.files(),before)

    def test_matched_140_cases_preserve_existing_discovery_results(self):
        from offline_navigation_discovery import Fixture, cases
        checks=0
        for case in cases():
            for domain in ('workspace','archive'):
                for order in ('forward','reverse','rotate'):
                    with tempfile.TemporaryDirectory(prefix='.aurora-search-parity-',dir=ROOT) as folder:
                        fixture=Fixture(Path(folder),domain,case,order);before=fixture.fingerprint()
                        baseline,expected=fixture.search()
                        kwargs=dict(expected_version=fixture.version,query=case['query'])
                        result=(module.search_workspace_candidates(fixture.store,fixture.selected,**kwargs)
                            if domain=='workspace' else module.search_archive_candidates(fixture.archive,fixture.cid,fixture.selected,**kwargs))
                        with self.subTest(case=case['name'],domain=domain,order=order):
                            self.assertEqual(result['candidate_ids'],expected)
                            self.assertEqual(result['hits'],baseline['hits'])
                            self.assertEqual(fixture.fingerprint(),before)
                        checks+=1
        self.assertEqual(checks,72)


if __name__=='__main__':unittest.main()
