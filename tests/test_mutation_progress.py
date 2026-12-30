"""Nonterminal evidence in the existing mutation journal, preserving old paths."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_control_plane import MutationAdmissionJournal, control_plane_paths, validate_mutation_progress
from aurora_direct_routes import CLIENT_ID
from aurora_worker_admission_owner import validate_worker_journal


class MutationProgressTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-mutation-progress-270-')
        self.root=Path(self.temp.name);self.addCleanup(self.temp.cleanup)
        self.journal=MutationAdmissionJournal(self.root)
        self.admitted=self.journal.reserve('fixture',client_id=CLIENT_ID,request_id='request-a')
        self.value=dict(client_id=CLIENT_ID,request_id='request-a',mutation_admission_id=self.admitted['admission_id'],
            command_digest=self.admitted['command_digest'],progress_id='stage-a',payload=dict(observed='fixture'))

    def terminal(self):
        return {**{k:v for k,v in self.value.items() if k not in ('progress_id','payload')},'terminal':True,'status':'fixture'}

    def test_roundtrip_detached_progress_is_not_completion(self):
        self.assertTrue(self.journal.record_progress(self.value));self.value['payload']['observed']='changed'
        restored=MutationAdmissionJournal(self.root)
        row=restored.inspect_entry(client_id=CLIENT_ID,request_id='request-a')
        self.assertEqual(row['progress'][0]['payload']['observed'],'fixture')
        row['progress'].clear()
        self.assertEqual(len(restored.inspect_entry(client_id=CLIENT_ID,request_id='request-a')['progress']),1)
        self.assertEqual(restored.reserve('fixture',client_id=CLIENT_ID,request_id='request-a')['decision'],'duplicate_uncertain')
        validate_worker_journal(self.root,allow_direct=True)

    def test_duplicate_conflicting_and_unadmitted_stages_do_not_append(self):
        self.assertTrue(self.journal.record_progress(self.value))
        before=control_plane_paths(self.root)['mutation_log'].read_bytes()
        self.assertFalse(self.journal.record_progress(self.value))
        for field,value in [('command_digest','b'*64),('mutation_admission_id','wrong'),('request_id','different')]:
            changed={**self.value,field:value};self.assertFalse(self.journal.record_progress(changed))
        self.assertEqual(before,control_plane_paths(self.root)['mutation_log'].read_bytes())

    def test_terminal_prevents_more_progress(self):
        self.journal.record_progress(self.value);self.assertTrue(self.journal.record_terminal(self.terminal()))
        self.assertFalse(self.journal.record_progress(dict(self.value,progress_id='later')))
        validate_worker_journal(self.root,allow_direct=True)
        self.assertEqual(MutationAdmissionJournal(self.root).reserve('fixture',client_id=CLIENT_ID,request_id='request-a')['decision'],'duplicate_terminal')

    def test_progress_count_and_byte_limits(self):
        for n in range(16):self.assertTrue(self.journal.record_progress(dict(self.value,progress_id='stage-'+str(n))))
        self.assertFalse(self.journal.record_progress(dict(self.value,progress_id='overflow')))
        with self.assertRaises(ValueError):validate_mutation_progress(dict(self.value,payload=dict(text='x'*32768)))
        with self.assertRaises(ValueError):validate_mutation_progress(dict(self.value,payload=dict(value=float('nan'))))
        with self.assertRaises(ValueError):validate_mutation_progress(dict(self.value,extra=True))

    def test_ack_loss_keeps_disk_evidence_without_false_terminal(self):
        import aurora_control_plane as module
        original=module.append_durable_jsonl_record
        def lost(*a,**kw):original(*a,**kw);raise OSError('lost acknowledgement')
        with patch.object(module,'append_durable_jsonl_record',side_effect=lost):
            with self.assertRaises(OSError):self.journal.record_progress(self.value)
        self.assertNotIn('progress',self.journal.inspect_entry(client_id=CLIENT_ID,request_id='request-a'))
        restored=MutationAdmissionJournal(self.root)
        self.assertEqual(len(restored.inspect_entry(client_id=CLIENT_ID,request_id='request-a')['progress']),1)
        self.assertEqual(restored.summary()['uncertain_count'],1)

    def test_corrupt_and_orphan_progress_fail_owner_reopen_without_repair(self):
        self.journal.record_progress(self.value)
        path=control_plane_paths(self.root)['mutation_log'];original=path.read_text()
        rows=[json.loads(s) for s in original.splitlines()]
        for corruption in ('digest','duplicate','orphan','after_terminal'):
            with self.subTest(corruption=corruption):
                current=deepcopy(rows)
                if corruption=='digest':current[-1]['progress']['command_digest']='f'*64
                elif corruption=='duplicate':current.append(deepcopy(current[-1]))
                elif corruption=='orphan':current=current[1:]
                else:
                    path.write_text(original);restored=MutationAdmissionJournal(self.root)
                    restored.record_terminal(self.terminal())
                    current=[json.loads(s) for s in path.read_text().splitlines()]
                    current.append(deepcopy(rows[-1]))
                raw=''.join(json.dumps(r)+'\n' for r in current);path.write_text(raw)
                with self.assertRaises(ValueError):validate_worker_journal(self.root,allow_direct=True)
                self.assertEqual(path.read_text(),raw)
        path.write_text(original)


if __name__=='__main__':unittest.main()
