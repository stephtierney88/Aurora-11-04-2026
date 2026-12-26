import copy
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from aurora_summary_context import SummaryWorkspace
from aurora_selective_read import read_workspace_portion, read_archive_portion
from aurora_selective_read_panel import read_descriptor, build_read_request, validate_read_result, content_text, readable_read
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_catalog import segment_card


class SelectiveReadPanelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-read-panel-unit-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=SummaryWorkspace(self.root/'context')
        self.record=self.store.create('Hello 地図😀\nSaved source','Fixture');self.sid=self.record['id']
        self.version=self.store.snapshot()['version']
        self.parent=SimpleNamespace(path=self.store.root/'index.json',version=self.version,READ_KIND='context_workspace',
            rows={self.sid:dict(title='Fixture',characters=len(self.record['text']),digest=self.record['digest'])})
        self.d=read_descriptor(self.parent,self.sid)
        self.request=build_read_request(self.d,0,8,131072,'saved text')
        self.value=read_workspace_portion(self.store,self.sid,expected_version=self.version,start=0,end=8)

    def test_metadata_only_descriptor_and_default_range(self):
        self.assertEqual((self.d['initial_start'],self.d['initial_end']),(0,len(self.record['text'])))
        self.assertNotIn('text',self.d)
        self.parent.rows[self.sid].pop('characters');d=read_descriptor(self.parent,self.sid)
        self.assertIsNone(d['last']);self.assertEqual(d['initial_end'],1)

    def test_strict_bounds_and_labels(self):
        for start,end,byte_count,rep in ((-1,2,100,'saved text'),(0,100,100,'saved text'),(0,2,0,'saved text'),(0,2,100,'gzip')):
            with self.assertRaises(ValueError):build_read_request(self.d,start,end,byte_count,rep)
        self.assertEqual(self.request['operation'],'workspace_read')
        with self.assertRaises(ValueError):read_descriptor(self.parent,'missing')

    def test_result_validation_and_exact_content(self):
        validate_read_result(self.value,self.d,self.request)
        self.assertEqual(content_text(self.value),self.record['text'][:8])
        text=readable_read(self.value)
        for word in ('not attached','Version:',self.version,'omitted before','Entire saved record'):self.assertIn(word,text)

    def test_foreign_source_handle_range_content_or_coverage_rejected(self):
        changes=[('source','version','f'*64),('source','location','elsewhere'),('handle','source_id','f'*32),
            ('handle','digest','f'*64),('selection','end',9),('content','text','modified'),('coverage','total',1),
            ('coverage','returned',None),('coverage','complete_selection',False)]
        for section,key,value in changes:
            modified=copy.deepcopy(self.value);modified[section][key]=value
            with self.subTest(section=section,key=key),self.assertRaises(ValueError):validate_read_result(modified,self.d,self.request)

    def test_archive_ranges_and_worker_receipt(self):
        journal=TranscriptStore(self.root/'journal')
        for i in range(4):journal.append('fixture','test',dict(text='Event '+str(i)))
        archive=TranscriptArchive(journal.root);receipt=archive.seal('fixture',2,4)
        catalog=archive.catalog('fixture');row=segment_card(catalog['catalog'],catalog['catalog']['segments'][0]);sid=row['handle']['segment_id']
        parent=SimpleNamespace(path=archive.catalog_path('fixture'),version=catalog['version'],READ_KIND='transcript_catalogue',rows={sid:row})
        d=read_descriptor(parent,sid);self.assertEqual((d['initial_start'],d['initial_end']),(2,4))
        request=build_read_request(d,2,3,131072,'plain')
        value=read_archive_portion(archive,'fixture',sid,expected_version=catalog['version'],start_seq=2,end_seq=3)
        validate_read_result(value,d,request);self.assertIn('Event 1',content_text(value))
        foreign=copy.deepcopy(value);foreign['handle']['conversation_id']='foreign'
        with self.assertRaises(ValueError):validate_read_result(foreign,d,request)
        value['content']['events'][0]['seq']=1
        with self.assertRaises(ValueError):validate_read_result(value,d,request)


if __name__=='__main__':unittest.main()
