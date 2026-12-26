import copy
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import aurora_transcript_archive as module
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_catalog import normalize_catalog, compression_preview, search_segments
from aurora_transcript_store import TranscriptStore

ROOT=Path(__file__).resolve().parents[1]

class TranscriptCompressionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='.aurora-compression-unit-',dir=ROOT);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=TranscriptStore(self.root/'journal');self.archive=TranscriptArchive(self.store.root)
        self.store.append('chat','baseline',{'entries':[],'reason':'recording_started'})
        for number in range(20):self.store.append('chat','test',{'text':('Unicode café 日本語\n' * 300),'number':number})
        self.receipt=self.archive.seal('chat',metadata={'title':'Fixture','segment_keywords':['compression']})
        self.sid=self.receipt['segment']['handle']['segment_id']
        self.plain_path=self.archive.root/(self.sid+'.jsonl');self.packed_path=self.archive.root/(self.sid+'.jsonl.gz')
        self.original=self.plain_path.read_bytes();self.index=self.archive.catalog_path('chat').read_bytes();self.source=self.store.verify('chat')

    def compress(self,**kwargs):return self.archive.compress_segment('chat',self.sid,**kwargs)
    def read(self,**kwargs):return self.archive.read_segment('chat',self.sid,**kwargs)

    def test_preview_without_publication(self):
        result=self.compress()
        self.assertEqual(result['status'],'preview');self.assertGreater(result['savings_percent'],50)
        self.assertEqual(result['original_bytes'],len(self.original));self.assertFalse(self.packed_path.exists())
        self.assertEqual(self.archive.catalog_path('chat').read_bytes(),self.index)
        self.assertEqual(self.plain_path.read_bytes(),self.original);self.assertEqual(self.store.verify('chat'),self.source)

    def test_publish_exact_bytes_search_and_old_reader(self):
        result=self.compress(publish=True);self.assertEqual(result['status'],'published')
        self.assertEqual(gzip.decompress(self.packed_path.read_bytes()),self.original)
        self.assertEqual(self.plain_path.read_bytes(),self.original);self.assertEqual(self.store.verify('chat'),self.source)
        plain=self.read();packed=self.read(representation='gzip')
        self.assertEqual(plain['events'],packed['events']);self.assertEqual(plain['sha256'],packed['sha256'])
        self.assertEqual(plain['representation'],'plain');self.assertFalse(packed['journal_opened'])
        catalog=self.archive.catalog('chat')['catalog'];hit=search_segments(catalog,'compression')['hits'][0]
        self.assertEqual(hit['codec'],'none');self.assertEqual(hit['transcript_export']['file_name'],self.sid+'.jsonl')
        self.assertEqual(hit['transcript_export']['gzip_copy']['file_name'],self.packed_path.name)
        planned=compression_preview(catalog,dict(mode='on_seal',min_bytes=0),now=result['gzip_copy']['verified_at'])
        self.assertEqual(planned['candidate_count'],0);self.assertFalse(planned['execution_ready'])

    def test_duplicate_and_plain_reexport_leave_bytes_unchanged(self):
        self.compress(publish=True);index=self.archive.catalog_path('chat').read_bytes();packed=self.packed_path.read_bytes()
        self.store.append('chat','test',{'later':True})
        self.assertEqual(self.compress(publish=True)['status'],'already_published')
        self.assertEqual(self.archive.seal('chat',1,21)['status'],'already_published')
        self.assertEqual(self.archive.catalog_path('chat').read_bytes(),index);self.assertEqual(self.packed_path.read_bytes(),packed)
        with self.assertRaisesRegex(ValueError,'level differs'):self.compress(publish=True,level=9)

    def test_threshold_skips_without_writes(self):
        self.assertEqual(self.compress(publish=True,minimum_savings_percent=99)['status'],'skipped_insufficient_savings')
        self.assertFalse(self.packed_path.exists());self.assertEqual(self.archive.catalog_path('chat').read_bytes(),self.index)

    def test_gzip_read_independent_no_silent_fallback(self):
        self.compress(publish=True);self.plain_path.rename(self.plain_path.with_suffix('.unavailable'));self.store.path.rename(self.store.path.with_suffix('.unavailable'))
        self.assertEqual(len(self.read(representation='gzip')['events']),21)
        with self.assertRaises(FileNotFoundError):self.read()
        with self.assertRaises(FileNotFoundError):self.compress(publish=True)

    def test_corrupt_gzip_preserves_plain_reader(self):
        self.compress(publish=True);self.packed_path.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'integrity'):self.read(representation='gzip')
        with self.assertRaisesRegex(ValueError,'integrity'):self.compress(publish=True)
        self.assertEqual(len(self.read()['events']),21);self.assertEqual(self.packed_path.read_bytes(),b'corrupt')

    def test_corrupt_original_refuses_compression(self):
        self.compress(publish=True);self.plain_path.write_bytes(b'corrupt')
        with self.assertRaises(ValueError):self.compress(publish=True)
        self.assertEqual(len(self.read(representation='gzip')['events']),21)

    def test_decode_truncation_crc_members_trailing_and_bombs(self):
        raw=gzip.compress(self.original,mtime=0);crc=bytearray(raw);crc[-8]^=1
        for bad in (raw[:-1],bytes(crc),raw+b'junk',raw+raw,b'',gzip.compress(b'x'*(len(self.original)+1))):
            with self.subTest(size=len(bad)),self.assertRaises(ValueError):module.decode_gzip(bad,len(self.original),lambda:None)
        def cancel():raise RuntimeError('cancel')
        with self.assertRaisesRegex(RuntimeError,'cancel'):module.decode_gzip(raw,len(self.original),cancel)

    def test_forged_digest_does_not_hide_wrong_decoded_contents(self):
        self.compress(publish=True);raw=gzip.compress(b'x'*len(self.original));self.packed_path.write_bytes(raw)
        catalog=self.archive.catalog('chat')['catalog'];link=catalog['segments'][0]['transcript_export']['gzip_copy']
        link.update(sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        self.archive.catalog_path('chat').write_text(json.dumps(catalog),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'differs from original'):self.read(representation='gzip')

    def test_invalid_metadata_options_and_locators(self):
        for opts in ({'level':True},{'level':0},{'level':10},{'publish':1},{'minimum_savings_percent':-1}):
            with self.subTest(opts=opts),self.assertRaises(ValueError):self.compress(**opts)
        with self.assertRaises(ValueError):self.read(representation='auto')
        with self.assertRaises(ValueError):self.read(representation='gzip')
        self.compress(publish=True);catalog=self.archive.catalog('chat')['catalog']
        for field,value in [('file_name','../elsewhere.gz'),('bytes',True),('level',0),('uncompressed_sha256','0'*64),('original_preserved_at_publication',False),('verified_at','2000-01-01T00:00:00Z')]:
            bad=copy.deepcopy(catalog);bad['segments'][0]['transcript_export']['gzip_copy'][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):normalize_catalog(bad)

    def test_cancel_storage_failure_and_orphan_adoption(self):
        def cancel():raise RuntimeError('cancel')
        with self.assertRaises(RuntimeError):self.compress(publish=True,check=cancel)
        self.assertFalse(self.packed_path.exists())
        with patch.object(module.os,'replace',side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):self.compress(publish=True)
        self.assertEqual(self.archive.catalog_path('chat').read_bytes(),self.index)
        self.assertEqual(self.plain_path.read_bytes(),self.original);self.assertFalse(list(self.archive.root.glob('*.pending')))
        self.assertEqual(self.compress(publish=True)['status'],'linked_existing_object')

    def test_failed_object_write_cleans_only_owned_staging(self):
        unrelated=self.archive.root/'.unrelated.pending';unrelated.write_bytes(b'other owner')
        with patch.object(module.os,'link',side_effect=OSError('cannot publish')):
            with self.assertRaises(OSError):self.compress(publish=True)
        self.assertEqual(list(self.archive.root.glob('*.pending')),[unrelated]);self.assertEqual(self.archive.catalog_path('chat').read_bytes(),self.index)

    def test_external_catalogue_edit_not_overwritten(self):
        publish=module.publish_file
        def change(path,*args,**kwargs):
            publish(path,*args,**kwargs)
            if path.suffix=='.gz':
                catalog=self.archive._catalog('chat')[0];catalog['title']='External edit'
                self.archive.catalog_path('chat').write_text(json.dumps(catalog),encoding='utf-8')
        with patch.object(module,'publish_file',side_effect=change):
            with self.assertRaisesRegex(ValueError,'Catalogue changed'):self.compress(publish=True)
        self.assertEqual(self.archive.catalog('chat')['catalog']['title'],'External edit')
        self.assertEqual(self.compress(publish=True)['status'],'linked_existing_object')

    def test_original_change_before_index_refuses_publication(self):
        publish=module.publish_file
        def change(path,*args,**kwargs):
            publish(path,*args,**kwargs)
            if path.suffix=='.gz':self.plain_path.write_bytes(b'external change')
        with patch.object(module,'publish_file',side_effect=change):
            with self.assertRaises(ValueError):self.compress(publish=True)
        self.assertEqual(self.archive.catalog_path('chat').read_bytes(),self.index)
        self.assertEqual(self.plain_path.read_bytes(),b'external change')

    def test_cancel_before_index_and_levels_remain_explicit(self):
        for level in (1,9):self.assertTrue(self.compress(level=level)['eligible'])
        publish=module.publish_file
        def cancel(path,*args,**kwargs):
            if path.name.startswith('catalog-'):raise RuntimeError('cancel before index')
            return publish(path,*args,**kwargs)
        with patch.object(module,'publish_file',side_effect=cancel):
            with self.assertRaisesRegex(RuntimeError,'cancel'):self.compress(publish=True)
        self.assertEqual(self.archive.catalog_path('chat').read_bytes(),self.index)
        self.assertEqual(self.compress(publish=True)['status'],'linked_existing_object')

    def test_unlinked_conflict_never_overwritten(self):
        self.packed_path.write_bytes(b'conflicting')
        with self.assertRaises(ValueError):self.compress(publish=True)
        self.assertEqual(self.packed_path.read_bytes(),b'conflicting');self.assertEqual(self.archive.catalog_path('chat').read_bytes(),self.index)

    def test_reader_writer_gate(self):
        with RecordingGate(self.archive.root,exclusive=True):
            with self.assertRaises(OSError):self.compress()
        with RecordingGate(self.archive.root):
            with self.assertRaises(OSError):self.compress(publish=True)

    def test_pagination(self):
        self.compress(publish=True);rows=[];after=0
        while True:
            page=self.read(representation='gzip',after=after,limit=4);rows.extend(page['events'])
            if page['next_after'] is None:break
            after=page['next_after']
        self.assertEqual(rows,self.read()['events'])
        with self.assertRaisesRegex(ValueError,'page byte bound'):self.read(representation='gzip',max_bytes=1)

    def test_real_process_exit_after_object_or_index(self):
        for phase,expected in [('object','linked_existing_object'),('index','already_published')]:
            with self.subTest(phase=phase):
                archive=TranscriptArchive(self.store.root,self.root/phase);sid=archive.seal('chat')['segment']['handle']['segment_id']
                before=(archive.root/(sid+'.jsonl')).read_bytes()
                script="""import os,sys
import aurora_transcript_archive as m
a=m.TranscriptArchive(sys.argv[1],sys.argv[2]);original=m.publish_file
def crash(path,*args,**kwargs):
 original(path,*args,**kwargs)
 if (sys.argv[4]=='object' and path.suffix=='.gz') or (sys.argv[4]=='index' and path.name.startswith('catalog-')):os._exit(73)
m.publish_file=crash
a.compress_segment('chat',sys.argv[3],publish=True)
"""
                result=subprocess.run([sys.executable,'-c',script,str(self.store.root),str(archive.root),sid,phase],cwd=ROOT,capture_output=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                self.assertEqual(result.returncode,73,result.stderr.decode(errors='replace'))
                self.assertEqual(archive.compress_segment('chat',sid,publish=True)['status'],expected)
                self.assertEqual((archive.root/(sid+'.jsonl')).read_bytes(),before)

    def test_cli_preview_publish_and_gzip_read(self):
        command=[sys.executable,'-X','utf8',str(ROOT/'tools/compress_transcript_archive.py'),str(self.store.root),'chat',self.sid]
        def run(args):
            result=subprocess.run(args,cwd=ROOT,capture_output=True,text=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,0,result.stderr);return json.loads(result.stdout)
        self.assertEqual(run(command)['status'],'preview');self.assertFalse(self.packed_path.exists())
        self.assertEqual(run(command+['--publish'])['status'],'published')
        page=run([sys.executable,str(ROOT/'tools/export_transcript_archive.py'),str(self.store.root),'chat','--read-segment',self.sid,'--representation','gzip','--limit','2'])
        self.assertEqual(page['representation'],'gzip');self.assertEqual(len(page['events']),2)

if __name__=='__main__':unittest.main()
