import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from aurora_navigation_card import preview_workspace_navigation
from aurora_navigation_card_panel import readable_preview
from aurora_summary_context import SummaryWorkspace
from aurora_workspace_navigation import selected_workspace_sources, preview_workspace_request, WorkspaceNavigationJob

ROOT=Path(__file__).resolve().parents[1]


class WorkspaceNavigationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-workspace-nav-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.store=SummaryWorkspace(Path(self.temp.name)/'context')
        self.record=self.store.create('BODY_SECRET_SENTINEL','Project map',description='Find the project',keywords=['map'])
        self.version=self.store.snapshot()['version'];self.identity=self.record['id']
        self.request=dict(operation='workspace_preview',source_ids=[self.identity],expected_version=self.version)

    def files(self):return {str(p):p.read_bytes() for p in Path(self.temp.name).rglob('*') if p.is_file()}

    def job_result(self,request=None):
        job=WorkspaceNavigationJob(self.store.root,request or self.request,timeout=10);self.addCleanup(job.cancel)
        deadline=time.monotonic()+12;result=None
        while result is None and time.monotonic()<deadline:result=job.poll();time.sleep(.01)
        self.assertIsNotNone(result);self.assertTrue(result['owned_resources_closed']);self.assertIsNotNone(job.process.poll())
        return result

    def test_exported_selection_keeps_only_selected_labels_not_bodies(self):
        rows={self.identity:dict(self.record,kind='record'), 'init':dict(id='init',kind='builtin',text='INIT_SECRET')}
        choices=selected_workspace_sources(rows,[self.identity],self.version)
        self.assertEqual(choices,{self.identity:{'title':'Project map'}})
        self.assertNotIn('SECRET',json.dumps(choices))

    def test_no_empty_all_mixed_or_generated_selection(self):
        rows={self.identity:dict(self.record,kind='record'),'init':dict(id='init',kind='builtin')}
        for selected in ([],['init'],[self.identity,'init'],[self.identity]*2,[self.identity]*17,[{}],None):
            with self.subTest(selected=selected),self.assertRaises(ValueError):selected_workspace_sources(rows,selected,self.version)

    def test_unknown_record_identity_version_and_label_reject(self):
        for rows,selected,version in (({},[self.identity],self.version),({self.identity:dict(self.record,kind='message')},[self.identity],self.version),
            ({self.identity:dict(self.record,kind='record',id='f'*32)},[self.identity],self.version),
            ({self.identity:dict(self.record,kind='record',label='a'*513)},[self.identity],self.version),
            ({self.identity:dict(self.record,kind='record')},[self.identity],'')):
            with self.assertRaises(ValueError):selected_workspace_sources(rows,selected,version)

    def test_adapter_uses_same_service_without_body_reads_or_writes(self):
        before=self.files()
        with patch.object(SummaryWorkspace,'read',side_effect=AssertionError('body read')):result=preview_workspace_request(self.store.root,self.request)
        self.assertEqual(result,preview_workspace_navigation(self.store,[self.identity],expected_version=self.version))
        self.assertEqual(before,self.files());self.assertNotIn('BODY_SECRET',json.dumps(result))

    def test_worker_request_rejects_wrong_operation_missing_version_and_extra_paths(self):
        for changes in (dict(operation='apply'),dict(expected_version=None),dict(options={'oops':1}),dict(path='outside'),dict(source_ids=[])):
            with self.subTest(changes=changes),self.assertRaises(ValueError):preview_workspace_request(self.store.root,dict(self.request,**changes))

    def test_readable_workspace_times_and_bindings_are_not_archive_fields(self):
        text=readable_preview(preview_workspace_request(self.store.root,self.request))
        self.assertIn('Record created:',text);self.assertIn('not underlying event time',text);self.assertIn('Declared binding: reference',text)
        self.assertNotIn('Time range:',text);self.assertNotIn('Declared coverage/storage:',text)

    def test_real_worker_and_stale_rejection_preserve_originals(self):
        before=self.files();result=self.job_result();self.assertEqual(result['status'],'preview');self.assertEqual(before,self.files())
        self.store.create('New body','Other');before=self.files()
        result=self.job_result();self.assertEqual(result['status'],'error');self.assertIn('changed',result['error']);self.assertEqual(before,self.files())

    def test_noncreating_worker_and_cancellation(self):
        (self.store.root/'recording.guard').unlink();before=self.files()
        self.assertEqual(self.job_result()['status'],'error');self.assertEqual(before,self.files())
        job=WorkspaceNavigationJob(self.store.root,self.request,timeout=10);self.addCleanup(job.cancel)
        result=job.cancel();self.assertEqual(result['status'],'cancelled');self.assertTrue(result['owned_resources_closed']);self.assertEqual(before,self.files())


if __name__=='__main__':unittest.main()
