"""Frozen activation previews and receipt boundaries without launching Tk."""
import copy
from pathlib import Path
import tempfile
import unittest

from aurora_input_recovery import InputRecovery,RESULT_SCHEMA
from aurora_recovery_panel import (ARCHIVE_PREVIEW,ARCHIVE_APPLY,archive_receipt_result,
    archive_activation_candidate,archive_activation_text)


class ArchivePanelContractTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='aurora-archive-panel-');self.addCleanup(tmp.cleanup)
        self.store=InputRecovery(Path(tmp.name)/'recovery.json',allow_archives=True);self.addCleanup(self.store.close)
        self.store.admit('private fixture text',dict(client_id='c',request_id='r',message_id='m'))
        row=self.store.snapshot()['entries'][0];self.store.act(row['entry_id'],row['version'])
        p=self.store.compaction_preview(0,100);self.store.compact(0,100,p['version'])
        self.preview=self.store.archive_activation_preview(1)
        self.preview.update(required_acknowledgement='activate_v3',apply_command='UNTRUSTED_RETURNED_COMMAND()')

    def receipt(self):
        return dict(terminal=True,memory_command_results=[dict(command=ARCHIVE_PREVIEW,
            schema_version=RESULT_SCHEMA,success=True,readback=copy.deepcopy(self.preview))])

    def test_exact_preview_is_detached_and_readable(self):
        receipt=self.receipt();p=archive_activation_candidate(receipt,1);text=archive_activation_text(p)
        self.assertIn('1 → 0',text);self.assertIn('private message text',text)
        self.assertIn('AURORA_INPUT_RECOVERY_ARCHIVES=verified',text)
        self.assertNotIn('private fixture text',text)
        p['segment']['bytes']=0;self.assertNotEqual(receipt['memory_command_results'][0]['readback']['segment']['bytes'],0)

    def test_missing_duplicate_nonterminal_or_wrong_schema_rejects(self):
        for mutate in (lambda r:r.pop('terminal'),lambda r:r.update(terminal=False),
                       lambda r:r.update(memory_command_results=[]),lambda r:r.update(memory_command_results=None),
                       lambda r:r['memory_command_results'].append(r['memory_command_results'][0]),
                       lambda r:r['memory_command_results'][0].update(schema_version='unknown')):
            r=self.receipt();mutate(r)
            with self.assertRaises(ValueError):archive_activation_candidate(r,1)

    def test_failed_and_wrong_operation_receipts_reject(self):
        r=self.receipt();r['memory_command_results'][0].update(success=False,reason='stale')
        with self.assertRaisesRegex(ValueError,'stale'):archive_activation_candidate(r,1)
        with self.assertRaises(ValueError):archive_receipt_result(self.receipt(),ARCHIVE_APPLY)

    def test_changed_limit_identity_and_inconsistent_counts_reject(self):
        for field,value in [('limit',2),('version','bad'),('source_version','bad'),('target_sha256','bad'),
                            ('target_schema','unknown'),('source_schema','unknown'),('selected_count',0),
                            ('selected_count',2),('before_active',2),('after_active',True),('target_bytes',0),
                            ('actual_slots_freed',1),('hypothetical_slots_freed',0),('required_acknowledgement','yes')]:
            r=self.receipt();r['memory_command_results'][0]['readback'][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):archive_activation_candidate(r,1)

    def test_malformed_original_segment_and_oversized_body_reject(self):
        for mutate in (lambda p:p['original'].update(filename='../escape'),
                       lambda p:p['segment'].update(record_count=2),lambda p:p.update(note='x'*33000)):
            r=self.receipt();mutate(r['memory_command_results'][0]['readback'])
            with self.assertRaises(ValueError):archive_activation_candidate(r,1)

    def test_reading_candidate_never_publishes(self):
        before=self.store.path.read_bytes();archive_activation_candidate(self.receipt(),1)
        self.assertEqual(self.store.path.read_bytes(),before)
        self.assertFalse(self.store.path.with_name('recovery.json.archives').exists())


if __name__=='__main__':unittest.main()
