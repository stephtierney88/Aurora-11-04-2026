import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import aurora_archive_adoption as module
from aurora_summary_context import SummaryWorkspace,encode_command,parse_command
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_store import TranscriptStore
from aurora_transcript_references import RangeReferences
from aurora_recording_gate import RecordingGate

ROOT=Path(__file__).resolve().parents[1]


class ArchiveAdoptionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-adoption-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);journal=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(journal.root)
        for n in range(5):journal.append('fixture','test',dict(text='HISTORICAL_BODY_'+str(n)))
        sid=self.archive.seal('fixture')['segment']['handle']['segment_id'];refs=RangeReferences(self.archive)
        args=('fixture',sid,self.archive.catalog('fixture')['version'],2,4)
        preview=refs.preview(*args,metadata=dict(title='Navigation evidence',keywords=['movement']))
        result=refs.publish(*args,metadata=dict(title='Navigation evidence',keywords=['movement']),preview_hash=preview['preview_hash'])
        self.path=Path(result['reference_file']);self.store=SummaryWorkspace(self.root/'context');self.service=module.ArchiveAdoption(self.store)

    def apply(self,p=None,**kwargs):
        p=p or self.service.preview(str(self.path))
        return self.service.apply(p['path'],p['expected_version'],p['reference_digest'],p['preview_hash'],**kwargs)

    def test_preview_is_bounded_metadata_without_source_publication(self):
        p=self.service.preview(str(self.path))
        self.assertTrue(p['can_apply']);self.assertNotIn('HISTORICAL_BODY',json.dumps(p))
        self.assertEqual(self.store.snapshot()['records'],[]);self.assertFalse((self.store.root/'index.json').exists())
        self.assertFalse(list(self.store.root.glob('*.json')));self.assertFalse(p['source_revalidated'])

    def test_apply_reopen_exact_lineage_no_attachment_or_original_mutation(self):
        before={p:p.read_bytes() for p in self.archive.root.iterdir() if p.is_file()}
        r=self.apply();self.assertEqual(r['status'],'registered');self.assertFalse(r['duplicate'])
        reopened=SummaryWorkspace(self.store.root);record=reopened.read(r['source_id'])
        self.assertEqual(record['provenance']['archive_reference'],json.loads(self.path.read_text()))
        self.assertEqual([e['seq'] for e in record['provenance']['archive_reference']['payload']['events']],[2,3,4])
        self.assertIn('HISTORICAL_BODY_1',record['text']);self.assertNotIn('HISTORICAL_BODY_0',record['text'])
        self.assertEqual(reopened.attachments(),[]);self.assertEqual(reopened.snapshot()['records'][0]['destination'],'reference')
        self.assertEqual(module.ArchiveAdoption(reopened).inspect(r['source_id'])['status'],'registered')
        for p,raw in before.items():self.assertEqual(p.read_bytes(),raw)

    def test_duplicate_different_locator_and_later_binding_are_preserved(self):
        p=self.service.preview(str(self.path));r=self.apply(p)
        self.store.mutate(dict(op='attach',source_id=r['source_id'],destination='pinned',expected_version=self.store.snapshot()['version']))
        again=self.apply(p);self.assertTrue(again['duplicate']);self.assertEqual(again['destination'],'pinned')
        other=self.root/'copy';other.mkdir();copy=other/self.path.name;shutil.copyfile(self.path,copy)
        fresh=self.service.preview(str(copy));self.assertFalse(fresh['can_apply']);self.assertEqual(fresh['prior']['status'],'registered')
        self.assertTrue(self.apply(fresh)['duplicate']);self.assertEqual(len(self.store.snapshot()['records']),1)
        self.assertEqual(self.store.read(r['source_id'])['original_path'],str(self.path))

    def test_stale_version_wrong_digest_and_wrong_preview_do_not_reserve(self):
        p=self.service.preview(str(self.path));self.store.create('later','later')
        with self.assertRaisesRegex(ValueError,'changed'):self.apply(p)
        p=self.service.preview(str(self.path))
        for key in ('reference_digest','preview_hash'):
            bad=dict(p,**{key:'0'*64})
            with self.assertRaises(ValueError):self.apply(bad)
        self.assertFalse(list(self.store.root.glob('archive-adoption-*')))

    def test_corrupt_saved_reference_refuses_without_index(self):
        p=self.service.preview(str(self.path));raw=self.path.read_bytes().replace(b'HISTORICAL_BODY_1',b'CORRUPT_BODY____1');self.path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError,'digest'):self.apply(p)
        self.assertFalse((self.store.root/'index.json').exists())

    def test_archive_not_required_after_verified_reference_creation(self):
        self.archive.catalog_path('fixture').unlink()
        for p in self.archive.root.glob('*.jsonl'):p.unlink()
        self.assertEqual(self.apply()['status'],'registered')

    def test_capacity_and_orphan_refuse_without_eviction(self):
        p=self.service.preview(str(self.path));orphan=self.store.root/(p['source_id']+'.txt');orphan.write_text('existing')
        with self.assertRaisesRegex(ValueError,'without adoption'):self.apply(p)
        self.assertEqual(orphan.read_text(),'existing');orphan.unlink()
        state=self.store._load();state['records']=[{'id':str(n),'label':'fixture'} for n in range(256)];self.store._publish(state)
        p=self.service.preview(str(self.path))
        with self.assertRaisesRegex(ValueError,'capacity'):self.apply(p)
        self.assertEqual(len(self.store.snapshot()['records']),256)

    def test_cancel_before_reservation_and_gate_contention(self):
        p=self.service.preview(str(self.path))
        def cancel():raise TimeoutError('cancelled')
        with self.assertRaises(TimeoutError):self.apply(p,check=cancel)
        with RecordingGate(self.store.root,exclusive=True):
            with self.assertRaises(OSError):self.apply(p)
        self.assertFalse(list(self.store.root.glob('archive-adoption-*')))

    def test_partial_publication_never_replays_or_auto_registers(self):
        p=self.service.preview(str(self.path));original=module.publish_file;count=[0]
        def fail(*a,**kw):
            count[0]+=1
            if count[0]==2:raise OSError('disk failure')
            return original(*a,**kw)
        with patch.object(module,'publish_file',fail):r=self.apply(p)
        self.assertEqual(r['status'],'uncertain');self.assertEqual(self.service.inspect(r['source_id'])['issues'],['record_missing','text_missing','not_registered'])
        with patch.object(module,'publish_file',side_effect=AssertionError('must not replay')):again=self.apply(p)
        self.assertTrue(again['duplicate']);self.assertEqual(again['status'],'uncertain');self.assertEqual(self.store.snapshot()['records'],[])

    def test_index_failure_and_lost_reply_after_index_are_distinguished(self):
        p=self.service.preview(str(self.path))
        with patch.object(self.store,'_publish',side_effect=OSError('index failure')):r=self.apply(p)
        self.assertEqual(self.service.inspect(r['source_id'])['issues'],['not_registered'])
        # Separate workspace to simulate commit succeeding before the caller loses its reply.
        self.store=SummaryWorkspace(self.root/'second');self.service=module.ArchiveAdoption(self.store);original=self.store._publish
        def lost(state):original(state);raise OSError('reply lost')
        with patch.object(self.store,'_publish',lost):r=self.apply()
        self.assertEqual(r['status'],'uncertain');self.assertEqual(self.service.inspect(r['source_id'])['status'],'registered')
        self.assertTrue(self.apply()['duplicate'])

    def test_tampered_record_text_or_index_are_uncertain_and_never_repaired(self):
        r=self.apply();sid=r['source_id'];p=self.store.root/(sid+'.txt');p.write_text('wrong')
        self.assertIn('text_invalid:ValueError',self.service.inspect(sid)['issues']);self.assertEqual(self.apply()['status'],'uncertain')
        self.assertEqual(p.read_text(),'wrong')
        p.write_bytes(self.store.read(sid)['text'].encode('utf-8'));state=self.store._load();state['records'][0]['digest']='0'*64;self.store._publish(state)
        self.assertIn('index_digest_differs',self.service.inspect(sid)['issues'])
        (self.store.root/(sid+'.json')).write_text('{}');self.assertTrue(any(x.startswith('record_invalid') for x in self.service.inspect(sid)['issues']))

    def test_corrupt_intent_is_an_error_not_permission_to_repeat(self):
        r=self.apply();path=self.service._intent_path(r['source_id']);path.write_text('{}')
        with self.assertRaisesRegex(ValueError,'intent'):self.service.inspect(r['source_id'])
        with self.assertRaises(ValueError):self.apply()
        self.assertEqual(len(self.store.snapshot()['records']),1)

    def test_index_metadata_and_cancellation_after_reservation_are_explicit(self):
        r=self.apply();sid=r['source_id'];state=self.store._load();state['records'][0]['label']='tampered';self.store._publish(state)
        self.assertIn('index_metadata_differs',self.service.inspect(sid)['issues'])
        self.store=SummaryWorkspace(self.root/'cancelled');self.service=module.ArchiveAdoption(self.store)
        original=module.publish_file;cancelled=[False]
        def publish(*a,**kw):
            result=original(*a,**kw);cancelled[0]=True;return result
        def check():
            if cancelled[0]:raise TimeoutError('cancelled after intent')
        with patch.object(module,'publish_file',publish):r=self.apply(check=check)
        self.assertEqual(r['status'],'uncertain');self.assertEqual(r['error_type'],'TimeoutError')
        self.assertEqual(self.service.inspect(r['source_id'])['status'],'uncertain');self.assertEqual(self.store.snapshot()['records'],[])

    def test_oversized_or_ambiguous_sources_are_not_silently_shortened(self):
        with patch.object(module,'MAX_TEXT',50):
            with self.assertRaisesRegex(ValueError,'smaller archive'):self.service.preview(str(self.path))
        with self.assertRaisesRegex(ValueError,'Choose transcript-reference'):self.service.preview(str(self.root/'random.json'))
        self.assertFalse(list(self.store.root.glob('archive-adoption-*')))

    def test_process_loss_after_reservation_or_registration_reopens(self):
        script='''
import json,os,sys
import aurora_archive_adoption as m
from aurora_summary_context import SummaryWorkspace
store=SummaryWorkspace(sys.argv[1]);service=m.ArchiveAdoption(store);p=json.loads(sys.argv[2])
if sys.argv[3]=='intent':
 original=m.publish_file
 def publish(*a,**kw):original(*a,**kw);os._exit(83)
 m.publish_file=publish
else:
 original=store._publish
 def publish(*a,**kw):original(*a,**kw);os._exit(83)
 store._publish=publish
service.apply(p['path'],p['expected_version'],p['reference_digest'],p['preview_hash'])
'''
        for phase in ('intent','index'):
            store=SummaryWorkspace(self.root/phase);service=module.ArchiveAdoption(store);p=service.preview(str(self.path))
            r=subprocess.run([sys.executable,'-B','-c',script,str(store.root),json.dumps(p),phase],cwd=ROOT,capture_output=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(r.returncode,83,r.stderr);status=service.inspect(p['source_id'])
            self.assertEqual(status['status'],'uncertain' if phase=='intent' else 'registered')
            self.assertFalse(status['replay_allowed'])

    def test_strict_command_arguments_and_legacy_create_remain(self):
        p=self.service.preview(str(self.path))
        for options in (dict(op='preview_archive_reference',path=str(self.path)),dict(op='inspect_archive_adoption',source_id=p['source_id']),
            dict(op='adopt_archive_reference',**{k:p[k] for k in ('path','expected_version','reference_digest','preview_hash')})):
            cmd=encode_command('CONTEXT_SOURCE',**options);self.assertEqual(parse_command('CONTEXT_SOURCE',[cmd.split('(',1)[1][:-1]]),options)
            with self.assertRaises(ValueError):parse_command('CONTEXT_SOURCE',[encode_command('CONTEXT_SOURCE',**dict(options,unknown=True)).split('(',1)[1][:-1]])
        for options in (dict(op='preview_archive_reference',path=''),dict(op='inspect_archive_adoption',source_id='../wrong'),dict(op='adopt_archive_reference',path=str(self.path))):
            with self.assertRaises(ValueError):parse_command('CONTEXT_SOURCE',[encode_command('CONTEXT_SOURCE',**options).split('(',1)[1][:-1]])
        first=self.store.create('legacy','legacy');second=self.store.create('legacy','legacy');self.assertNotEqual(first['id'],second['id'])


if __name__=='__main__':unittest.main()
