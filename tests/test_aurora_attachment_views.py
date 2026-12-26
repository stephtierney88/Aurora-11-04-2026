import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_attachment_views as views
from aurora_summary_context import SummaryWorkspace,encode_command,parse_command,digest
from aurora_compaction_targets import prepare_target
from aurora_context_coordination import require_sources_current

ROOT=Path(__file__).resolve().parents[1]
MODEL='fixture-model'


class AttachmentViewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-attachment-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.store=SummaryWorkspace(Path(self.temp.name)/'context')
        self.record=self.store.create('SECRET_BODY_ALPHA 😀 beta\nlast line','Fixture',description='Navigation material',keywords=['route'])

    def options(self,mode='pointer',destination='pinned',**kwargs):
        return dict(op='preview_attachment',source_id=self.record['id'],destination=destination,mode=mode,**kwargs)

    def preview(self,**kwargs):return views.preview(self.store,self.options(**kwargs),MODEL)

    def apply(self,p=None,callback=None):
        p=p or self.preview()[0]
        options=dict(op='apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
        return self.store.mutate(options,before_publish=callback,attachment_model=MODEL)

    def test_preview_preserves_index_and_sources_and_excludes_body_in_pointer(self):
        before={p:p.read_bytes() for p in self.store.root.iterdir() if p.is_file()};p,text=self.preview()
        self.assertNotIn('SECRET_BODY_ALPHA',text);self.assertIn('aurora-context://'+self.record['id'],text)
        self.assertEqual(p['attached_characters_before'],0);self.assertEqual(p['accounting_before']['text_estimate'],0)
        self.assertGreater(p['accounting_after']['text_estimate'],0);self.assertEqual(p['selected_utf8_bytes'],len(text.encode('utf-8')))
        self.assertEqual(self.store.attachments(),[])
        for path,raw in before.items():self.assertEqual(path.read_bytes(),raw)

    def test_pointer_apply_persists_without_creating_sources(self):
        p,text=self.preview();self.apply(p);store=SummaryWorkspace(self.store.root)
        material=store.attachments()[0][1];self.assertEqual(material['text'],text)
        self.assertEqual(store.read(self.record['id']),self.record);self.assertEqual(len(store.snapshot()['records']),1)
        self.assertEqual(material['digest'],self.record['digest']);self.assertEqual(material['attachment_text_digest'],digest(text))
        self.assertEqual(store.snapshot()['records'][0]['attachment_view']['mode'],'pointer')

    def test_excerpt_counts_unicode_characters_and_exact_bounds(self):
        offset=self.record['text'].index('😀');p,text=self.preview(mode='excerpt',offset=offset,length=6)
        self.assertTrue(text.endswith('😀 beta'));self.assertNotIn('SECRET_BODY_ALPHA',text)
        self.apply(p);self.assertEqual(self.store.attachments()[0][1]['text'],text)
        with self.assertRaisesRegex(ValueError,'no silent clipping'):self.preview(mode='excerpt',offset=0,length=160000)

    def test_full_mode_preserves_exact_legacy_message_and_legacy_controls_reset_view(self):
        self.apply();self.store.mutate(dict(op='attach',source_id=self.record['id'],destination='pinned',expected_version=self.store.snapshot()['version']))
        legacy=self.store.attachments()[0][1];self.assertEqual(legacy['text'],self.record['text']);self.assertNotIn('attachment_view',legacy)
        p,_=self.preview(mode='full');self.apply(p)
        self.assertEqual(views.message('pinned',self.store.attachments()[0][1]),views.message('pinned',self.record))
        self.apply(self.preview()[0]);self.store.mutate(dict(op='set_slot',source_ids=[self.record['id']],destination='system',expected_version=self.store.snapshot()['version']))
        self.assertNotIn('attachment_view',self.store.attachments()[0][1])

    def test_reference_destination_detaches_but_keeps_original_and_selection(self):
        self.apply();p,_=self.preview(destination='reference');self.apply(p)
        self.assertEqual(self.store.attachments(),[]);self.assertEqual(p['attached_characters_after'],0)
        self.assertEqual(self.store.read(self.record['id']),self.record)

    def test_mixed_legacy_and_projected_sources_share_same_size_limit(self):
        self.record=self.store.create('x'*64001,'Large')
        p,_=self.preview(mode='full');self.assertFalse(p['can_apply'])
        with self.assertRaisesRegex(ValueError,'64,000'):self.apply(p)
        p,_=self.preview();self.apply(p);self.assertLess(len(self.store.attachments()[0][1]['text']),1000)
        other=self.store.create('y'*63000,'Other');self.store.mutate(dict(op='attach',source_id=other['id'],destination='system',expected_version=self.store.snapshot()['version']))
        before=self.store.snapshot()
        with self.assertRaises(ValueError):self.store.mutate(dict(op='attach',source_id=self.record['id'],destination='pinned',expected_version=before['version']))
        self.assertEqual(self.store.snapshot(),before)

    def test_stale_workspace_model_or_source_or_selector_refuses_before_callback(self):
        p,_=self.preview();self.store.create('unrelated','Unrelated')
        with self.assertRaises(ValueError):self.apply(p,lambda:self.fail('must not invalidate'))
        p,_=self.preview();options=dict(op='apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
        with self.assertRaises(ValueError):self.store.mutate(options,attachment_model='different-model')
        with self.assertRaises(ValueError):self.apply(dict(p,source_digest='0'*64))
        with self.assertRaises(ValueError):self.apply(dict(p,selector=dict(p['selector'],destination='system')))
        self.assertEqual(self.store.attachments(),[])

    def test_corrupt_source_cannot_expand_or_fall_back_to_full(self):
        self.apply();path=self.store.root/(self.record['id']+'.json');data=json.loads(path.read_text());data['text']='changed';path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError,'digest'):self.store.attachments()
        with self.assertRaises(ValueError):self.preview()

    def test_corrupt_saved_view_rejects_instead_of_silently_loading_full(self):
        self.apply();state=copy.deepcopy(self.store._load());state['attachment_views'][self.record['id']]['mode']='unknown';self.store._publish(state)
        with self.assertRaises(ValueError):self.store.attachments()
        # Existing explicit legacy attachment can deliberately restore full material.
        self.store.mutate(dict(op='attach',source_id=self.record['id'],destination='pinned',expected_version=self.store.snapshot()['version']))
        self.assertEqual(self.store.attachments()[0][1]['text'],self.record['text'])

    def test_publication_failure_and_cancel_leave_authoritative_disk_state(self):
        p,_=self.preview();before=self.store.snapshot()
        def cancel():raise TimeoutError('cancelled')
        with self.assertRaises(TimeoutError):self.apply(p,cancel)
        self.assertEqual(self.store.snapshot(),before)
        with patch.object(self.store,'_publish',side_effect=OSError('before replace')):
            with self.assertRaises(OSError):self.apply(p)
        self.assertEqual(self.store.snapshot(),before)
        original=self.store._publish
        def lost(state):original(state);raise OSError('reply lost')
        with patch.object(self.store,'_publish',lost):
            with self.assertRaises(OSError):self.apply(p)
        self.assertEqual(SummaryWorkspace(self.store.root).snapshot()['version'],p['after_version'])
        with self.assertRaises(ValueError):self.apply(p)

    def test_compaction_attached_selection_uses_projection_explicit_source_uses_original(self):
        self.apply();runtime=SimpleNamespace(init_prompt='Init')
        text,selection=prepare_target(runtime,self.store,[],dict(include_history=False,include_attached_sources=True))
        self.assertNotIn('SECRET_BODY_ALPHA',text);self.assertEqual(selection['extra_sources'][0]['attachment_view']['mode'],'pointer')
        require_sources_current(runtime,self.store,selection)
        text,_=prepare_target(runtime,self.store,[],dict(include_history=False,include_attached_sources=True,source_ids=[self.record['id']]))
        self.assertIn('SECRET_BODY_ALPHA',text)
        self.apply(self.preview(mode='full')[0])
        with self.assertRaisesRegex(ValueError,'view changed'):require_sources_current(runtime,self.store,selection)

    def test_accounting_matches_actual_rendered_messages_not_original_size(self):
        p,_=self.preview();self.apply(p)
        self.assertEqual(p['accounting_after'],views.estimate(MODEL,self.store.attachments()))
        audit={};self.store.attachments(audit);self.assertEqual(audit['rows'][0]['attachment_view']['mode'],'pointer')
        self.assertEqual(audit['rows'][0]['source_digest'],self.record['digest'])

    def test_truncated_display_is_explicit_but_selection_is_complete(self):
        self.record=self.store.create('x'*10000,'Long');p,text=self.preview(mode='full')
        self.assertEqual(len(text),8000);self.assertEqual(p['preview_text_omitted'],2000)
        self.apply(p);self.assertEqual(len(self.store.attachments()[0][1]['text']),10000)

    def test_strict_options_reject_ambiguous_selectors(self):
        cases=[dict(mode='excerpt'),dict(mode='pointer',offset=0),dict(mode='excerpt',offset=True,length=1),dict(mode='excerpt',offset=0,length=0),dict(destination='init'),dict(source_id=123),dict(unknown=True)]
        for change in cases:
            options=dict(self.options(),**change);cmd=encode_command('CONTEXT_SOURCE',**options)
            with self.subTest(change=change),self.assertRaises(ValueError):parse_command('CONTEXT_SOURCE',[cmd.split('(',1)[1][:-1]])
        cmd=encode_command('CONTEXT_SOURCE',**self.options());self.assertEqual(parse_command('CONTEXT_SOURCE',[cmd.split('(',1)[1][:-1]]),self.options())

    def test_new_process_renders_same_projection_after_restart(self):
        self.apply();script="from aurora_summary_context import SummaryWorkspace;import sys,json;print(json.dumps(SummaryWorkspace(sys.argv[1]).attachments()))"
        r=subprocess.run([sys.executable,'-B','-c',script,str(self.store.root)],capture_output=True,timeout=15,cwd=ROOT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.assertEqual(r.returncode,0,r.stderr);data=json.loads(r.stdout);self.assertNotIn('SECRET_BODY_ALPHA',data[0][1]['text'])
        self.assertEqual(data[0][1]['attachment_view']['mode'],'pointer')


if __name__=='__main__':unittest.main()
