"""Composed source/version failure boundaries, not individual implementation mirrors."""
import json
from pathlib import Path
import tempfile
import unittest

from aurora_summary_context import SummaryWorkspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_navigation_search import search_workspace_candidates,search_archive_candidates
from aurora_navigation_card import preview_workspace_navigation,preview_archive_navigation
from aurora_navigation_context import configuration_from_preview,prepare_navigation,NavigationContextError
from aurora_selective_read import read_workspace_portion,read_archive_portion
from aurora_recording_gate import RecordingGate


class DiscoveryWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-workflow-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=SummaryWorkspace(self.root/'context')
        self.text='Saved Unicode 地図 😀 e\u0301\n'+('Long field note. '*4000)
        self.sid=self.store.create(self.text,'Selected map',keywords=['needle'])['id']
        self.other=self.store.create('Other body','Other map',keywords=['other'])['id']
        journal=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(journal.root)
        for n in range(6):journal.append('fixture','test',dict(text='Saved event '+str(n)))
        self.aid=self.archive.seal('fixture',2,5,metadata=dict(segment_title='Selected map',segment_keywords=['needle']))['segment']['handle']['segment_id']
        self.archive.compress_segment('fixture',self.aid,publish=True,minimum_savings_percent=0)

    def stages(self,domain):
        workspace=domain=='workspace'
        version=self.store.snapshot()['version'] if workspace else self.archive.catalog('fixture')['version']
        found=(search_workspace_candidates(self.store,[self.sid,self.other],expected_version=version,query='needle') if workspace else
               search_archive_candidates(self.archive,'fixture',[self.aid],expected_version=version,query='needle'))
        preview=(preview_workspace_navigation(self.store,found['candidate_ids'],expected_version=version) if workspace else
                 preview_archive_navigation(self.archive,'fixture',found['candidate_ids'],expected_version=version))
        read=lambda **kw: (read_workspace_portion(self.store,self.sid,expected_version=version,start=3,end=50,**kw) if workspace else
                          read_archive_portion(self.archive,'fixture',self.aid,expected_version=version,start_seq=3,end_seq=4,**kw))
        return preview,read

    def files(self):return {str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_adjacent_large_unicode_reads_reconstruct_legacy_text(self):
        preview,_=self.stages('workspace');version=preview['source']['version'];parts=[]
        for start in range(0,len(self.text),16000):
            result=read_workspace_portion(self.store,self.sid,expected_version=version,start=start,end=min(start+16000,len(self.text)))
            parts.append(result['content']['text'])
        self.assertEqual(''.join(parts),self.store.read(self.sid)['text'])
        self.assertFalse(result['actual_inclusion']);self.assertIsNone(result['coverage']['next_start'])

    def test_explicit_gzip_and_plain_reads_lead_to_same_inclusion(self):
        preview,read=self.stages('archive');before=self.files();plain=read();compressed=read(representation='gzip')
        self.assertEqual(plain['content'],compressed['content']);self.assertEqual(plain['content_sha256'],compressed['content_sha256'])
        self.assertEqual(prepare_navigation(configuration_from_preview(preview))['messages'],[dict(role='user',content=preview['text'])])
        self.assertEqual(before,self.files())

    def test_source_change_after_read_blocks_old_inclusion_and_requires_refresh(self):
        for domain in ('workspace','archive'):
            with self.subTest(domain=domain):
                preview,read=self.stages(domain);frozen=read();old=frozen['content_sha256']
                if domain=='workspace':self.store.create('new','New record')
                else:
                    p=self.archive.catalog_path('fixture');data=json.loads(p.read_text());data['title']='Changed metadata';p.write_text(json.dumps(data),encoding='utf-8')
                with self.assertRaises(NavigationContextError):prepare_navigation(configuration_from_preview(preview))
                with self.assertRaises(ValueError):read()
                current,new_read=self.stages(domain)
                self.assertNotEqual(current['source']['version'],preview['source']['version'])
                self.assertEqual(new_read()['content_sha256'],old)
                self.assertEqual(frozen['source'],preview['source'])

    def test_missing_corrupt_body_never_turns_metadata_into_verified_content(self):
        for domain,path in (('workspace',self.store.root/(self.sid+'.json')),('archive',self.archive.root/(self.aid+'.jsonl'))):
            original=path.read_bytes()
            try:
                for data in (None,b'CORRUPT'):
                    if data is None:path.unlink()
                    else:path.write_bytes(data)
                    before=self.files();preview,read=self.stages(domain)
                    with self.assertRaises((OSError,ValueError)):read()
                    prepared=prepare_navigation(configuration_from_preview(preview))
                    self.assertFalse(preview['coverage']['source_bodies_verified'])
                    self.assertEqual(prepared['messages'],[dict(role='user',content=preview['text'])])
                    self.assertEqual(before,self.files())
            finally:path.write_bytes(original)

    def test_contention_blocks_each_stage_without_cached_fallback(self):
        for domain,root in (('workspace',self.store.root),('archive',self.archive.root)):
            preview,read=self.stages(domain);before=self.files()
            with RecordingGate(root,exclusive=True):
                with self.assertRaises((OSError,ValueError)):self.stages(domain)
                with self.assertRaises((OSError,ValueError)):read()
                with self.assertRaises(NavigationContextError):prepare_navigation(configuration_from_preview(preview))
            self.assertEqual(before,self.files());self.assertEqual(read()['status'],'verified')

    def test_cancel_after_read_does_not_mutate_or_activate(self):
        for domain in ('workspace','archive'):
            preview,read=self.stages(domain);verified=read();before=self.files()
            def cancel():raise TimeoutError('cancelled before explicit inclusion')
            with self.assertRaises(TimeoutError):prepare_navigation(configuration_from_preview(preview),check=cancel)
            self.assertFalse(verified['actual_inclusion']);self.assertEqual(before,self.files())

    def test_empty_search_never_selects_all(self):
        found=search_workspace_candidates(self.store,[self.sid,self.other],expected_version=self.store.snapshot()['version'],query='no such metadata')
        self.assertEqual(found['candidate_ids'],[])
        with self.assertRaises(ValueError):preview_workspace_navigation(self.store,found['candidate_ids'])

    def test_partial_cards_require_separate_inclusion_decision_after_read(self):
        version=self.store.snapshot()['version'];read_workspace_portion(self.store,self.sid,expected_version=version,start=0,end=40)
        preview=preview_workspace_navigation(self.store,[self.sid,self.other],options=dict(max_cards=1))
        with self.assertRaises(NavigationContextError):prepare_navigation(configuration_from_preview(preview))
        prepared=prepare_navigation(configuration_from_preview(preview,omission_policy='allow'))
        self.assertEqual(prepared['audit']['coverage']['omitted'],1)


if __name__=='__main__':unittest.main()
