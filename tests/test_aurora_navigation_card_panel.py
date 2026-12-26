import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import browse, TranscriptJob
from aurora_navigation_card import preview_archive_navigation
from aurora_navigation_card_panel import readable_preview, preview_recovery

ROOT=Path(__file__).resolve().parents[1]


class NavigationPreviewAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-nav-adapter-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        store=TranscriptStore(Path(self.temp.name)/'journal')
        for i in range(3):store.append('fixture','test',dict(text='BODY_SECRET_SENTINEL '+str(i)))
        self.archive=TranscriptArchive(store.root);self.sid=self.archive.seal('fixture')['segment']['handle']['segment_id']
        self.version=self.archive.catalog('fixture')['version']
        self.request=dict(operation='discovery_preview',catalog_file='catalog-fixture.json',segment_ids=[self.sid],expected_version=self.version)

    def files(self):return {str(p):p.read_bytes() for p in Path(self.temp.name).rglob('*') if p.is_file()}

    def test_adapter_reuses_service_with_no_body_read_or_mutation(self):
        before=self.files()
        with patch.object(TranscriptArchive,'read_segment',side_effect=AssertionError('body read')):
            result=browse(self.archive.root,self.request)
        self.assertEqual(result,dict(preview_archive_navigation(self.archive,'fixture',[self.sid],expected_version=self.version),operation='discovery_preview'))
        self.assertEqual(before,self.files());self.assertNotIn('BODY_SECRET_SENTINEL',json.dumps(result))

    def test_required_version_selection_and_option_errors(self):
        for changes in (dict(expected_version=None),dict(expected_version='0'*64),dict(segment_ids=[]),dict(segment_ids=[self.sid]*2),dict(options={'max_cards':True}),dict(extra=True)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):browse(self.archive.root,dict(self.request,**changes))

    def test_readable_details_keep_limits_handles_and_unknowns(self):
        result=browse(self.archive.root,self.request);text=readable_preview(result)
        for fragment in (self.sid,self.version,'not included','heuristic','not verified','Bodies read: 0','Raw JSON'):
            self.assertIn(fragment,text)
        self.assertNotIn('BODY_SECRET_SENTINEL',text)

    def test_budget_failure_and_shortening_have_readable_explanation(self):
        result=browse(self.archive.root,dict(self.request,options={'max_tokens':1}))
        self.assertIn('Budget too small',readable_preview(result));self.assertEqual(result['text'],'')
        result=browse(self.archive.root,dict(self.request,options={'label_chars':1}))
        self.assertIn('Shortened title:',readable_preview(result))

    def test_recovery_is_pure_and_header_floor_does_not_promise_cards(self):
        result=browse(self.archive.root,dict(self.request,options={'max_tokens':1,'max_chars':128}))
        frozen=json.dumps(result,sort_keys=True);before=self.files()
        plan=preview_recovery(result,'header')
        self.assertEqual(plan['options']['max_chars'],result['usage']['minimum_header_characters'])
        self.assertEqual(plan['options']['max_tokens'],result['usage']['minimum_header_estimated_tokens'])
        self.assertEqual(plan['selection'],result['selection']);self.assertIn('does not provide room',plan['note'])
        self.assertEqual(json.dumps(result,sort_keys=True),frozen);self.assertEqual(before,self.files())
        again=browse(self.archive.root,dict(self.request,options=plan['options']))
        self.assertEqual(again['status'],'preview');self.assertEqual(again['coverage']['included'],0)
        self.assertEqual(again['coverage']['omissions'][0]['reason'],'text_budget')

    def test_recovery_ceilings_noops_and_unknown_actions(self):
        result=browse(self.archive.root,dict(self.request,options={'max_tokens':5000,'max_chars':20000}))
        plan=preview_recovery(result,'double')
        self.assertEqual((plan['options']['max_chars'],plan['options']['max_tokens']),(32768,8192))
        maximum=browse(self.archive.root,dict(self.request,options=plan['options']))
        for action in ('double','omitted','header','cards','fields','unknown'):
            with self.subTest(action=action),self.assertRaises(ValueError):preview_recovery(maximum,action)
        with self.assertRaises(ValueError):preview_recovery({'status':'error'},'double')

    def test_metadata_recovery_only_expands_measured_shortened_fields(self):
        result=browse(self.archive.root,dict(self.request,options={'label_chars':1}))
        plan=preview_recovery(result,'fields')
        self.assertEqual(plan['options']['label_chars'],result['cards'][0]['display_shortening']['title']['original'])
        self.assertEqual(plan['options']['description_chars'],result['options']['description_chars'])
        self.assertEqual(plan['options']['max_chars'],result['options']['max_chars'])
        self.assertIn('may cause budget omissions',plan['note'])

    def test_real_worker_returns_preview_and_closes(self):
        before=self.files();job=TranscriptJob(self.archive.root,self.request,timeout=10);self.addCleanup(job.cancel)
        deadline=time.monotonic()+12;result=None
        while result is None and time.monotonic()<deadline:result=job.poll();time.sleep(.01)
        self.assertIsNotNone(result);self.assertEqual(result['status'],'preview');self.assertTrue(result['owned_resources_closed'])
        self.assertEqual(before,self.files());self.assertIsNotNone(job.process.poll())

    def test_worker_error_stays_read_only_and_noncreating(self):
        (self.archive.root/'recording.guard').unlink();before=self.files()
        job=TranscriptJob(self.archive.root,self.request,timeout=10);self.addCleanup(job.cancel)
        deadline=time.monotonic()+12;result=None
        while result is None and time.monotonic()<deadline:result=job.poll();time.sleep(.01)
        self.assertEqual(result['status'],'error');self.assertTrue(result['owned_resources_closed']);self.assertEqual(before,self.files())


if __name__=='__main__':unittest.main()
