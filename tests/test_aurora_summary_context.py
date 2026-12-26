import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_summary_context import (SummaryWorkspace, protected, compacted_history, history_input,
                                   encode_command, parse_command, digest, MAX_TEXT, summary_input, reference_inventory)
from aurora_recording_gate import RecordingGate


class SummaryContextTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-summary-unit-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'context'
        self.store=SummaryWorkspace(self.root)

    def test_observation_does_not_create_files(self):
        self.assertEqual(self.store.snapshot()['records'],[])
        self.assertFalse(self.root.exists())

    def test_explicit_protection_and_ratings_are_distinct(self):
        for kind in ('Init','Pinned','PinnedInfo','Special','Handoff','Important'):
            self.assertTrue(protected({'Exemption':kind}))
        self.assertTrue(protected({'important':True}))
        self.assertFalse(protected({'rating':100,'priority':100,'importance':100}))
        self.assertFalse(protected({'important':'yes'}))

    def test_compaction_retains_protected_exactly_and_links_original(self):
        rows=[dict(content={'type':'text','text':'ordinary'},rating=100),dict(Exemption='Pinned',content={'text':'keep'})]
        result=compacted_history(rows,'summary','a'*32,'b'*32,'gpt-6-astra')
        self.assertEqual(result[0],rows[1]); self.assertEqual(len(result),2)
        self.assertEqual(result[1]['Exemption'],'Handoff')
        self.assertIn('aurora-context://'+'b'*32,result[1]['content']['text'])
        self.assertEqual(rows[0]['content']['text'],'ordinary')

    def test_immutable_versions_links_and_restart(self):
        first=self.store.create('original','first')
        second=self.store.create('short summary','summary',original_id=first['id'],kind='summary')
        reopened=SummaryWorkspace(self.root)
        self.assertEqual(reopened.read(second['id'])['original_id'],first['id'])
        self.assertEqual(reopened.read(first['id'])['text'],'original')
        self.assertEqual(reopened.snapshot()['records'][1]['destination'],'reference')
        self.assertEqual((self.root/(first['id']+'.txt')).read_text(),'original')

    def test_attachments_require_current_version_and_are_explicit(self):
        row=self.store.create('content','context')
        version=self.store.snapshot()['version']
        self.assertEqual(self.store.attachments(),[])
        self.store.mutate(dict(op='attach',source_id=row['id'],destination='pinned',expected_version=version))
        self.assertEqual(self.store.attachments()[0][0],'pinned')
        with self.assertRaises(ValueError):
            self.store.mutate(dict(op='attach',source_id=row['id'],destination='system',expected_version=version))
        self.store.mutate(dict(op='attach',source_id=row['id'],destination='command:PIN',expected_version=self.store.snapshot()['version']))
        self.assertEqual(self.store.attachments(),[])

    def test_candidate_slot_selection_is_atomic_ordered_and_durable(self):
        first=self.store.create('one','one'); second=self.store.create('two','two')
        selected=[second['id'],first['id']]
        self.store.mutate(dict(op='set_slot',source_ids=selected,destination='system',expected_version=self.store.snapshot()['version']))
        self.assertEqual([r['id'] for _,r in SummaryWorkspace(self.root).attachments()],selected)
        before=self.store.snapshot()
        with self.assertRaises(OSError):self.store.mutate(dict(op='set_slot',source_ids=['f'*32],destination='system',expected_version=before['version']))
        self.assertEqual(self.store.snapshot(),before)
        self.store.mutate(dict(op='set_slot',source_ids=[first['id']],destination='handoff',expected_version=before['version']))
        self.assertEqual([dest for dest,_ in self.store.attachments()],['system','handoff'])
        self.store.mutate(dict(op='set_slot',source_ids=[],destination='system',expected_version=self.store.snapshot()['version']))
        self.assertEqual([r['id'] for _,r in self.store.attachments()],[first['id']])
        self.assertEqual(len(self.store.snapshot()['records']),2)
        self.assertEqual(self.store.snapshot()['records'][0]['text_bytes'],3)

    def test_invalid_slot_list_rejected_before_lookup(self):
        for value in ([{}],['a'*32,'a'*32],'a'*32):
            with self.assertRaises(ValueError):parse_command('CONTEXT_SOURCE',[encode_command('CONTEXT_SOURCE',op='init_set',source_ids=value,expected_version='x').split('(',1)[1][:-1]])

    def test_corruption_and_traversal_refuse(self):
        row=self.store.create('original','first')
        path=self.root/(row['id']+'.json')
        record=json.loads(path.read_text()); record['text']='tampered'; path.write_text(json.dumps(record))
        with self.assertRaises(ValueError):self.store.read(row['id'])
        with self.assertRaises(ValueError):self.store.read('../private')

    def test_writer_contention_no_lost_index_update(self):
        first=self.store.create('one','one')
        with RecordingGate(self.root,exclusive=True):
            with self.assertRaises(OSError):self.store.create('two','two')
        other=SummaryWorkspace(self.root); other.create('three','three')
        self.store.create('four','four')
        self.assertEqual(len(SummaryWorkspace(self.root).snapshot()['records']),3)

    def test_failed_publication_does_not_change_index_or_bindings(self):
        row=self.store.create('one','one'); before=self.store.snapshot()
        with patch('aurora_summary_context.os.replace',side_effect=OSError('fixture contention')):
            with self.assertRaises(OSError):self.store.mutate(dict(op='attach',source_id=row['id'],destination='system',expected_version=before['version']))
        self.assertEqual(SummaryWorkspace(self.root).snapshot(),before)

    def test_oversized_input_is_not_silently_truncated(self):
        with self.assertRaises(ValueError):history_input([{'content':{'text':'x'*(MAX_TEXT+1)}}])
        with self.assertRaises(ValueError):self.store.create('x'*(MAX_TEXT+1),'large')
        self.assertFalse(self.root.exists())

    def test_literal_quoting_and_unsupported_options(self):
        text='quoted "); CLEAR();\n\\ and snow 雪'
        command=encode_command('CONTEXT_SOURCE',op='create',text=text)
        self.assertEqual(parse_command('CONTEXT_SOURCE',[command.split('(',1)[1][:-1]])['text'],text)
        for options in ({'candidate_only':'true'},{'discard_pinned':True}):
            token=encode_command('COMPACT_CONTEXT',**options).split('(',1)[1][:-1]
            with self.assertRaises(ValueError):parse_command('COMPACT_CONTEXT',[token])

    def test_attachment_capacity_and_stale_config_preserve_state(self):
        row=self.store.create('x'*64001,'large')
        before=self.store.snapshot()
        with self.assertRaises(ValueError):self.store.mutate(dict(op='attach',source_id=row['id'],destination='system',expected_version=before['version']))
        with self.assertRaises(ValueError):self.store.mutate(dict(op='configure',model='bad;name',expected_version=before['version']))
        self.assertEqual(self.store.snapshot(),before)

    def test_aurora_name_and_legacy_alias_share_contract(self):
        for name in ('Aurora_Compaction','AURORA_COMPACTION','COMPACT_CONTEXT'):
            self.assertEqual(parse_command(name,[]),{})
            self.assertEqual(parse_command(name,[encode_command(name,candidate_only=True).split('(',1)[1][:-1]]),{'candidate_only':True})

    def test_explicit_sibling_swap_preserves_original_as_reference(self):
        first=self.store.create('long original','original')
        second=self.store.create('short version','sibling',original_id=first['id'])
        self.store.mutate(dict(op='attach',source_id=first['id'],destination='pinned',expected_version=self.store.snapshot()['version']))
        self.store.mutate(dict(op='attach',source_id=second['id'],destination='pinned',replace_source_id=first['id'],expected_version=self.store.snapshot()['version']))
        self.assertEqual([r['id'] for _,r in self.store.attachments()],[second['id']])
        self.assertEqual(self.store.read(first['id'])['text'],'long original')
        self.assertEqual(self.store.snapshot()['records'][0]['destination'],'reference')

    def test_operation_options_are_not_silently_ignored(self):
        for options in (dict(op='read',source_id='a'*32,text='unused'),dict(op='read',source_id='a'*32,limit=0)):
            with self.assertRaises(ValueError):parse_command('CONTEXT_SOURCE',[encode_command('CONTEXT_SOURCE',**options).split('(',1)[1][:-1]])

    def test_reference_inventory_keeps_locations_without_loading_images(self):
        text='Current plan. ![Failure screenshot](evidence/failure.png) [Old roadmap](archive.md)'
        row=self.store.create(text,'Plan',original_path='C:/fixture/plan.md')
        self.assertEqual(row['references']['total'],2)
        self.assertEqual(row['references']['items'][0]['target'],'evidence/failure.png')
        self.assertFalse(row['references']['items'][0]['verified'])
        self.assertEqual(self.store.attachments(),[])

    def test_summary_does_not_send_embedded_pixels_or_multimodal_bytes(self):
        row=self.store.create('![image](data:image/png;base64,'+'A'*512+')','Embedded')
        self.assertNotIn('A'*512,summary_input(row))
        self.assertIn('data:image/png',self.store.read(row['id'])['text'])
        entries=[dict(message_id='a'*32,content=[{'type':'input_text','text':'Inspect if needed'},
                 {'type':'image_url','image_url':{'url':'data:image/png;base64,'+'B'*512}}])]
        self.assertNotIn('B'*512,history_input(entries))
        self.assertEqual(reference_inventory('',entries)['items'][0]['json_pointer'],'/entries/0/content/1')

    def test_description_keywords_and_creation_time_survive_restart(self):
        row=self.store.create('roadmap','Current work',description='Use to find unfinished tasks.',keywords=['roadmap','Portal','roadmap'])
        saved=SummaryWorkspace(self.root).read(row['id'])
        self.assertEqual(saved['description'],'Use to find unfinished tasks.')
        self.assertEqual(saved['keywords'],['roadmap','Portal'])
        self.assertRegex(saved['created_at'],r'^\d{4}-\d{2}-\d{2}T')
        self.assertEqual(self.store.snapshot()['records'][0]['keywords'],saved['keywords'])
        self.assertNotIn('last_verified_at',saved)

    def test_invalid_metadata_does_not_create_a_partial_record(self):
        for metadata in (dict(description='x'*501),dict(keywords=['x']*13),dict(keywords=[''])):
            with self.assertRaises(ValueError):self.store.create('text','label',**metadata)
        self.assertEqual(self.store.snapshot()['records'],[])


if __name__=='__main__':unittest.main()
