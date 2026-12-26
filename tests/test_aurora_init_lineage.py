import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from aurora_init_lineage import (read_init_file, loaded_record, composed_record, assembly_evidence,
                                text_digest, format_init_lineage)


class InitLineageTests(unittest.TestCase):
    def test_legacy_decoding_newlines_and_bom_preserved(self):
        with tempfile.TemporaryDirectory(prefix='aurora-init-lineage-') as directory:
            path=Path(directory)/'private-name.txt'
            for raw in (b'  first\r\nsecond\rthird  ',b'\xef\xbb\xbfhello',b'\x80\x93word\x94',b'\x81'):
                path.write_bytes(raw)
                for encoding in ('utf-8','utf-8-sig','cp1252','latin-1'):
                    try:
                        with io.TextIOWrapper(io.BytesIO(raw),encoding=encoding) as stream:expected=stream.read().strip()
                        break
                    except UnicodeDecodeError:continue
                text,record=read_init_file(path)
                self.assertEqual(text,expected)
                self.assertEqual(record['bytes_sha256'],hashlib.sha256(raw).hexdigest())
                self.assertEqual(record['encoding'],encoding)
                self.assertNotIn('private-name',json.dumps(record))
                self.assertTrue(record['loaded_at'].endswith('+00:00'))
                self.assertEqual(record['normalized_text_sha256'],text_digest(text.strip()))

    def test_modified_file_does_not_rewrite_loaded_evidence(self):
        with tempfile.TemporaryDirectory(prefix='aurora-init-lineage-') as directory:
            path=Path(directory)/'init.txt';path.write_text('old',encoding='utf-8')
            text,record=read_init_file(path);path.write_text('new',encoding='utf-8')
            evidence=assembly_evidence(text,text,cap=20,enabled=True,load=record)
            self.assertEqual(evidence['source_status'],'matches_observed_load')
            self.assertIn('not_rechecked',evidence['load']['freshness'])
            self.assertEqual(evidence['load']['bytes_sha256'],text_digest('old'))

    def test_changed_or_unobserved_text_has_no_false_source(self):
        for record in (None,loaded_record('old','builtin')):
            evidence=assembly_evidence('new','new',cap=20,enabled=True,load=record)
            self.assertIsNone(evidence['load'])
            self.assertEqual(evidence['source_status'],'unknown_loaded_text_changed_or_unobserved')

    def test_truncation_counts_actual_marker_and_empty_disabled(self):
        text='abcdef';inserted='abc\n...[truncated]...'
        evidence=assembly_evidence(text,inserted,cap=3,enabled=True,load=loaded_record(text,'builtin'))
        self.assertTrue(evidence['truncated']);self.assertEqual(evidence['inserted_chars'],len(inserted))
        self.assertEqual(evidence['inserted_text_sha256'],text_digest(inserted))
        self.assertEqual(assembly_evidence(text,'',cap=3,enabled=False)['reason'],'disabled_for_this_build')
        self.assertEqual(assembly_evidence('','',cap=3,enabled=True)['reason'],'loaded_init_empty')

    def test_composition_is_bounded_and_includes_predecessor(self):
        records=[dict(id=f'source-{i}',digest=str(i),text='private body') for i in range(140)]
        record=composed_record('prior\n\nadded',records,previous_text='prior')
        self.assertEqual(record['predecessor_text_sha256'],text_digest('prior'))
        self.assertEqual(len(record['sources']),128);self.assertEqual(record['sources_omitted'],12)
        self.assertNotIn('private body',json.dumps(record))
        self.assertIsNone(composed_record('new',records)['predecessor_text_sha256'])

    def test_snapshot_detached_formatting_and_no_body(self):
        record=loaded_record('secret init','builtin');startup=dict(mode='skip',result='retained')
        evidence=assembly_evidence('secret init','secret init',cap=20,enabled=True,load=record,startup=startup)
        frozen=copy.deepcopy(evidence);record['kind']='changed';startup.clear()
        self.assertEqual(evidence,frozen)
        self.assertNotIn('secret init',json.dumps(evidence))
        self.assertIn('matches_observed_load',format_init_lineage(evidence))
        self.assertIn('unavailable',format_init_lineage(dict(error='ValueError')))


if __name__=='__main__':unittest.main()
