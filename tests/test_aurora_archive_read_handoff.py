import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import aurora_transcript_references as references
from aurora_archive_adoption import ArchiveAdoption
from aurora_attachment_views import preview as attachment_preview, source_lineage
from aurora_context_accounting import inspect_payload
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import browse
from aurora_transcript_store import TranscriptStore, digest
from aurora_selective_read import read_archive_portion

ROOT=Path(__file__).resolve().parents[1]


class ArchiveReadHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-156-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.journal=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(self.journal.root)
        for n in range(1,6):self.journal.append('fixture','test',dict(text=f'EVENT_{n}_地図'))
        self.sid=self.archive.seal('fixture')['segment']['handle']['segment_id']
        self.archive.compress_segment('fixture',self.sid,publish=True,minimum_savings_percent=0)
        self.version=self.archive.catalog('fixture')['version'];self.refs=references.RangeReferences(self.archive)
        self.read=read_archive_portion(self.archive,'fixture',self.sid,expected_version=self.version,start_seq=2,end_seq=3)
        self.options=references.options_from_read(self.read);self.store=SummaryWorkspace(self.root/'context')

    def request(self,operation,options=None,**extra):
        return browse(self.archive.root,dict({k:v for k,v in (options or self.options).items() if k!='location'},operation=operation,**extra))

    def publish(self,options=None):
        p=self.request('reference_preview',options)
        return self.request('reference_publish',options,preview_hash=p['preview_hash'])

    def test_read_draft_preview_and_publication_preserve_exact_events(self):
        before={p:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()}
        p=self.request('reference_preview')
        self.assertEqual(p['payload']['events'],self.read['content']['events'])
        self.assertEqual(p['payload']['read_evidence'],self.options['read_evidence'])
        self.assertNotIn('EVENT_1_',json.dumps(p));self.assertNotIn('EVENT_4_',json.dumps(p))
        for path,raw in before.items():self.assertEqual(path.read_bytes(),raw)
        self.assertFalse(list(self.archive.root.glob('transcript-reference-*')))
        r=self.publish();self.assertEqual(r['status'],'published')
        self.assertEqual(self.refs.inspect(r['reference_id'])['record']['payload'],p['payload'])
        self.assertEqual(self.publish()['status'],'already_published')
        for path,raw in before.items():self.assertEqual(path.read_bytes(),raw)

    def test_model_receipt_and_detached_draft(self):
        receipt=dict(schema_version='aurora_history_command_result_v1',success=True,readback=self.read)
        draft=references.options_from_read(receipt)
        self.assertEqual(draft,self.options)
        draft['read_evidence']['version']='0'*64
        self.assertEqual(self.read['source']['version'],self.version)
        for change in (dict(content_redacted=True),dict(coverage={'complete_selection':False}),dict(content={'events':[]})):
            with self.assertRaises(ValueError):references.options_from_read(dict(self.read,**change))
        with self.assertRaises(ValueError):references.options_from_read(dict(receipt,success=False))
        with self.assertRaises(ValueError):references.options_from_read(None)

    def test_foreign_stale_forged_and_changed_selection_reject(self):
        for key in ('source_digest','content_sha256','version','location'):
            bad=copy.deepcopy(self.options);bad['read_evidence'][key]=str(self.root/'elsewhere'/'catalog-fixture.json') if key=='location' else '0'*64
            with self.assertRaises(ValueError):self.request('reference_preview',bad)
        bad=copy.deepcopy(self.options);bad['end_seq']=4
        with self.assertRaisesRegex(ValueError,'verified read'):self.request('reference_preview',bad)
        bad=copy.deepcopy(self.options);bad['representation']='gzip'
        with self.assertRaisesRegex(ValueError,'verified read'):self.request('reference_preview',bad)
        catalog=self.archive.catalog('fixture')['catalog'];catalog['title']='changed'
        self.archive.catalog_path('fixture').write_text(json.dumps(catalog),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'Catalogue changed'):self.request('reference_preview')
        self.assertFalse(list(self.archive.root.glob('transcript-reference-*')))

    def test_preview_publish_rechecks_and_existing_legacy_selection_stays_distinct(self):
        p=self.request('reference_preview')
        bad=copy.deepcopy(self.options);bad['read_evidence']['content_sha256']='0'*64
        with self.assertRaises(ValueError):self.request('reference_publish',bad,preview_hash=p['preview_hash'])
        self.publish()
        legacy={k:v for k,v in self.options.items() if k!='read_evidence'}
        with self.assertRaisesRegex(ValueError,'read evidence'):self.request('reference_publish',legacy,preview_hash=p['preview_hash'])
        old=self.publish(legacy);self.assertNotEqual(old['reference_id'],p['reference_id'])
        self.assertNotIn('read_evidence',self.refs.inspect(old['reference_id'])['record']['payload'])

    def test_gzip_same_events_explicit_representation(self):
        r=read_archive_portion(self.archive,'fixture',self.sid,expected_version=self.version,start_seq=2,end_seq=3,representation='gzip')
        opts=references.options_from_read(r);p=self.request('reference_preview',opts)
        self.assertEqual(p['payload']['events'],self.read['content']['events'])
        self.assertEqual(p['payload']['source']['file_name'],self.sid+'.jsonl.gz')
        self.assertEqual(self.publish(opts)['status'],'published')

    def test_cancellation_and_lost_publication_acknowledgement_no_rewrite(self):
        p=self.request('reference_preview');args=('fixture',self.sid,self.version,2,3)
        def cancel():raise TimeoutError('cancelled')
        with self.assertRaises(TimeoutError):self.refs.publish(*args,preview_hash=p['preview_hash'],read_evidence=self.options['read_evidence'],check=cancel)
        self.assertFalse(self.refs.path(p['reference_id']).exists())
        original=references.publish_file
        def lost(*a,**kw):original(*a,**kw);raise OSError('acknowledgement lost')
        with patch.object(references,'publish_file',lost):r=self.publish()
        self.assertEqual(r['status'],'uncertain');raw=self.refs.path(p['reference_id']).read_bytes()
        with patch.object(references,'publish_file',side_effect=AssertionError('No replay')):
            self.assertEqual(self.publish()['status'],'already_published')
        self.assertEqual(self.refs.path(p['reference_id']).read_bytes(),raw)

    def test_durable_adoption_projection_restart_and_accounting_lineage(self):
        r=self.publish();service=ArchiveAdoption(self.store);p=service.preview(r['reference_file'])
        applied=service.apply(p['path'],p['expected_version'],p['reference_digest'],p['preview_hash'])
        self.assertEqual(applied['status'],'registered');self.assertEqual(self.store.attachments(),[])
        sid=applied['source_id'];original=self.store.read(sid)
        options=dict(source_id=sid,destination='pinned',mode='full')
        preview,text=attachment_preview(self.store,options,'gpt-5')
        self.assertIn(self.read['content_sha256'],text);self.assertNotIn('EVENT_1_',text)
        self.store.mutate(dict(options,op='apply_attachment',**{k:preview[k] for k in ('expected_version','source_digest','preview_hash')}),attachment_model='gpt-5')
        reopened=SummaryWorkspace(self.store.root);record=reopened.attachments()[0][1]
        labels=source_lineage(record)
        self.assertEqual(labels['archive_reference_id'],r['reference_id']);self.assertEqual(labels['archive_event_range'],'2-3')
        self.assertEqual(labels['archive_read_content_sha256'],self.read['content_sha256'])
        from aurora_attachment_views import message
        from aurora_context_accounting import content_key
        msg=message('pinned',record)
        wire=inspect_payload(dict(model='gpt-5',messages=[msg]),sources=[dict(content_digest=content_key(msg),source_id=sid,**labels)])
        self.assertEqual(wire['rows'][0]['archive_read_source_version'],self.version)
        self.assertEqual(wire['rows'][0]['archive_event_range'],'2-3')
        self.assertEqual(reopened.read(sid),original)
        # Saved evidence remains usable after the external catalogue disappears, with no freshness claim.
        self.archive.catalog_path('fixture').unlink();(self.archive.root/(self.sid+'.jsonl')).unlink()
        self.assertEqual(reopened.attachments()[0][1]['text'],record['text'])
        self.assertFalse(self.refs.inspect(r['reference_id'])['source_revalidated'])
        self.assertTrue(service.apply(p['path'],p['expected_version'],p['reference_digest'],p['preview_hash'])['duplicate'])

    def test_saved_evidence_internal_tamper_rejected_even_with_outer_hashes(self):
        r=self.publish();path=self.refs.path(r['reference_id']);record=json.loads(path.read_text(encoding='utf-8'))
        record['payload']['read_evidence']['content_sha256']='0'*64
        record['reference_id']=digest(record['payload']);record['digest']=digest({k:v for k,v in record.items() if k!='digest'})
        target=self.refs.path(record['reference_id']);target.write_text(json.dumps(record),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'verified read'):self.refs.inspect(record['reference_id'])


if __name__=='__main__':unittest.main()
