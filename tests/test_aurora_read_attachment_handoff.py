import copy
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from aurora_attachment_views import options_from_read,preview,project,normalize
from aurora_summary_context import SummaryWorkspace,encode_command,parse_command
from aurora_selective_read import read_workspace_portion
from aurora_runtime_work import WorkCancelled


class ReadAttachmentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-read-handoff-');self.addCleanup(self.temp.cleanup)
        self.store=SummaryWorkspace(Path(self.temp.name)/'context')
        self.original=self.store.create('OMITTED_BEFORE|地図 😀 e\u0301 selected|OMITTED_AFTER','Read fixture')
        self.start=self.original['text'].index('地');self.end=self.original['text'].index('|OMITTED_AFTER')
        self.read=read_workspace_portion(self.store,self.original['id'],expected_version=self.store.snapshot()['version'],start=self.start,end=self.end)
        self.options=options_from_read(self.read)

    def prepare(self):return preview(self.store,dict(self.options,op='preview_attachment'),'fixture-model')

    def apply(self,p,**kw):
        return self.store.mutate(dict(op='apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')}),attachment_model='fixture-model',**kw)

    def test_preview_and_apply_exact_saved_portion_with_frozen_lineage(self):
        original_bytes=(self.store.root/(self.original['id']+'.json')).read_bytes();version=self.store.snapshot()['version']
        p,text=self.prepare()
        self.assertEqual(self.store.snapshot()['version'],version);self.assertFalse(self.store.attachments())
        self.assertTrue(text.endswith(self.read['content']['text']))
        self.assertNotIn('OMITTED_BEFORE',text);self.assertNotIn('OMITTED_AFTER',text)
        self.assertIn(self.read['source']['version'],text);self.assertIn(self.read['content_sha256'],text)
        self.apply(p);reopened=SummaryWorkspace(self.store.root)
        attached=reopened.attachments()[0][1]
        self.assertEqual(attached['text'],text);self.assertEqual(attached['attachment_view']['read_evidence'],self.options['read_evidence'])
        self.assertEqual(original_bytes,(self.store.root/(self.original['id']+'.json')).read_bytes())
        self.assertEqual(len(reopened.snapshot()['records']),1)

    def test_command_receipt_adapter_keeps_only_bounded_identity_not_body(self):
        effect=dict(schema_version='aurora_history_command_result_v1',success=True,readback=self.read)
        self.assertEqual(options_from_read(effect),self.options)
        self.assertNotIn('content',self.options['read_evidence'])
        command=encode_command('CONTEXT_SOURCE',op='preview_attachment',**self.options)
        self.assertEqual(parse_command('CONTEXT_SOURCE',[command.split('(',1)[1][:-1]])['read_evidence'],self.options['read_evidence'])

    def test_changed_missing_redacted_or_archive_reads_do_not_become_attachments(self):
        cases=[]
        for mutate in (lambda r:r['content'].update(text='forged'),lambda r:r.update(content_redacted=True),
                       lambda r:r['source'].update(kind='transcript_catalogue'),lambda r:r['coverage'].update(complete_selection=False),
                       lambda r:r['selection'].update(end_exclusive=False),lambda r:r.pop('handle')):
            value=copy.deepcopy(self.read);mutate(value);cases.append(value)
        for value in cases:
            with self.subTest(value=value),self.assertRaises(ValueError):options_from_read(value)
        self.assertFalse(self.store.attachments())

    def test_foreign_workspace_or_changed_index_reject_without_refresh(self):
        original=copy.deepcopy(self.options)
        self.options['read_evidence']['location']=str(Path(self.temp.name)/'foreign'/'index.json')
        with self.assertRaisesRegex(ValueError,'workspace changed'):self.prepare()
        self.options=original;self.store.create('unrelated','Version change')
        with self.assertRaisesRegex(ValueError,'workspace changed'):self.prepare()
        self.assertFalse(self.store.attachments())

    def test_forged_content_or_source_digest_is_rechecked_at_preview(self):
        for key in ('source_digest','content_sha256'):
            self.options=options_from_read(self.read);self.options['read_evidence'][key]='f'*64
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'differs'):self.prepare()

    def test_selector_cannot_drift_outside_verified_range(self):
        for changes in ({'offset':0},{'length':1},{'mode':'full'},{'read_evidence':{}}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):normalize(dict(self.options,**changes))

    def test_stale_apply_and_changed_model_leave_source_and_binding_intact(self):
        p,_=self.prepare();self.store.create('new','Changed workspace');before=self.store.snapshot()
        with self.assertRaises(ValueError):self.apply(p,before_publish=lambda:self.fail('must not reach publication'))
        self.assertEqual(before,self.store.snapshot());self.assertFalse(self.store.attachments())

    def test_cancel_and_publication_failures_preserve_no_replay_boundary(self):
        p,_=self.prepare();before=self.store.snapshot()
        def cancel():raise WorkCancelled('fixture cancel')
        with self.assertRaises(WorkCancelled):preview(self.store,dict(self.options,op='preview_attachment'),'fixture-model',check=cancel)
        with self.assertRaises(WorkCancelled):self.apply(p,before_publish=cancel)
        self.assertEqual(before,self.store.snapshot())
        publish=self.store._publish
        def lost(state):publish(state);raise OSError('reply lost after replace')
        with patch.object(self.store,'_publish',side_effect=lost),self.assertRaises(OSError):self.apply(p)
        self.assertEqual(SummaryWorkspace(self.store.root).snapshot()['version'],p['after_version'])
        with self.assertRaises(ValueError):self.apply(p)

    def test_saved_projection_rechecks_body_and_legacy_attach_restores_full_source(self):
        p,_=self.prepare();self.apply(p);view=self.store.attachments()[0][1]['attachment_view']
        changed=dict(self.original,text=self.original['text'].replace('地図','changed'))
        with self.assertRaises(ValueError):project(changed,view)
        self.store.mutate(dict(op='attach',source_id=self.original['id'],destination='pinned',expected_version=self.store.snapshot()['version']))
        record=self.store.attachments()[0][1];self.assertEqual(record['text'],self.original['text']);self.assertNotIn('attachment_view',record)


if __name__=='__main__':unittest.main()
