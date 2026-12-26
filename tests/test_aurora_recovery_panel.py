import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from aurora_delivery_receipts import TurnDelivery

from aurora_input_recovery import InputRecovery, RESULT_SCHEMA
from aurora_recovery_panel import (RecoveryReceiptClient, recovery_actions, recovery_command,
                                   recovery_page, reconciliation_preview, reconciliation_text, delivery_state_text)


class RecoveryPanelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = InputRecovery(self.root/'state.json')
        self.identity = dict(client_id='client', request_id='input', message_id='message')
        self.store.admit('Exact message ; "text"', self.identity)
        self.row = self.store.snapshot()['entries'][0]
        self.record = dict(client_id='panel', request_id='command', message_id='command-message')
        self.calls = []
        self.now = 0
        self.client = RecoveryReceiptClient(self.root, self.send, clock=lambda:self.now)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def send(self, command):
        self.calls.append(command)
        return self.record

    def receipt(self):
        return dict(self.record, event='command_result', terminal=True, memory_command_results=[
            dict(schema_version=RESULT_SCHEMA, command='SHOW_INPUT_RECOVERY',success=True,readback=self.store.snapshot(0,10))])

    def append(self, record, *, newline=True, file='command_log'):
        with self.client.paths[file].open('a',encoding='utf-8') as target:
            target.write(json.dumps(record)+('\n' if newline else ''))

    def test_exact_page_preserves_text_and_correlation(self):
        page = recovery_page(self.receipt())
        self.assertEqual(page['entries'][0]['text'], self.row['text'])
        page['entries'][0]['text'] = 'changed'
        self.assertNotEqual(self.store.snapshot()['entries'][0]['text'],'changed')

    def test_rejects_failed_malformed_or_unbounded_readback(self):
        for mutate in (lambda r:r['memory_command_results'][0].update(success=False),
                       lambda r:r['memory_command_results'][0]['readback'].update(omitted=100),
                       lambda r:r['memory_command_results'][0]['readback']['entries'][0].update(version='bad'),
                       lambda r:r['memory_command_results'][0]['readback'].update(entries=[self.row]*11)):
            receipt=self.receipt(); mutate(receipt)
            with self.assertRaises(ValueError): recovery_page(receipt)

    def test_actions_distinguish_queued_active_uncertain_and_responded(self):
        self.assertEqual(recovery_actions(self.row),dict(cancel=True,retry=False,acknowledgement=False))
        self.assertFalse(recovery_actions(dict(self.row,phase='submitted'))['cancel'])
        self.assertFalse(recovery_actions(dict(self.row,phase='responded'))['retry'])
        self.assertTrue(recovery_actions(dict(self.row,phase='held'))['retry'])
        self.assertTrue(recovery_actions(dict(self.row,phase='uncertain'))['acknowledgement'])
        self.assertTrue(recovery_actions(dict(self.row,phase='cancelled',request_started=True))['acknowledgement'])
        self.assertFalse(recovery_actions(None)['retry'])

    def test_received_response_does_not_claim_completed_commands_or_enable_retry(self):
        row = dict(self.row, phase='responded', request_started=True)
        self.assertIn('command completion is not established', delivery_state_text(row))
        self.assertIn('cannot be retried', delivery_state_text(row))
        self.assertFalse(recovery_actions(row)['retry'])
        preview = reconciliation_preview(self.repair_receipt(), self.row)
        self.assertIn('command completion is not established', reconciliation_text(preview))

    def test_cancel_and_uncertain_explanations_do_not_invent_remote_outcome(self):
        self.assertIn('remote cancellation and effects are unconfirmed',
                      delivery_state_text(dict(phase='cancelled', request_started=True)))
        self.assertIn('before a request started', delivery_state_text(dict(phase='cancelled', request_started=False)))
        for phase in ('held', 'uncertain'):
            self.assertIn('nothing replays automatically', delivery_state_text(dict(phase=phase)))

    def test_commands_use_version_and_explicit_acknowledgement(self):
        self.assertTrue(recovery_command('RETRY_INPUT',self.row,True).endswith(',allow_uncertain)'))
        self.assertNotIn('allow_uncertain',recovery_command('CANCEL_QUEUED_INPUT',self.row))
        with self.assertRaises(ValueError): recovery_command('RETRY_INPUT',dict(self.row,version='not-a-version'))

    def test_cursor_ignores_unrelated_receipts_and_waits_for_newline(self):
        self.append(self.receipt())  # Old receipt precedes this submission.
        self.client.start('SHOW_INPUT_RECOVERY(0,10)')
        self.assertIsNone(self.client.poll())
        for field in ('message_id','request_id','client_id'):
            self.append(dict(self.receipt(),**{field:'unrelated'}))
        self.assertIsNone(self.client.poll())
        self.append(self.receipt(),newline=False)
        self.assertIsNone(self.client.poll())
        with self.client.paths['command_log'].open('a') as target: target.write('\n')
        self.assertEqual(self.client.poll()['request_id'],self.record['request_id'])
        self.assertIsNone(self.client.pending)

    def test_timeout_does_not_retry_or_accept_ingestion_as_completion(self):
        self.client.start('RETRY_INPUT(fixture)')
        self.append(dict(self.record,event='message_ingested'),file='bridge_log')
        self.assertIsNone(self.client.poll())
        with self.assertRaises(ValueError): self.client.start('duplicate')
        self.now = 21
        self.assertFalse(self.client.poll()['terminal'])
        self.assertEqual(len(self.calls),1)
        self.assertIsNone(self.client.poll())

    def test_correlated_rejection_and_rotated_journal(self):
        self.client.start('SHOW_INPUT_RECOVERY(0,10)')
        self.append(dict(self.record,event='message_rejected',reason='locked'),file='bridge_log')
        self.assertEqual(self.client.poll()['reason'],'locked')
        self.append(self.receipt())
        self.client.start('SHOW_INPUT_RECOVERY(0,10)')
        self.client.paths['command_log'].rename(self.root/'old.jsonl')
        self.append(self.receipt())
        self.assertTrue(self.client.poll()['terminal'])

    def test_full_page_of_maximum_unicode_text_is_readable(self):
        self.store.close()
        self.store = InputRecovery(self.root/'large.json')
        for index in range(10):
            self.store.admit('\u2603'*64000,dict(client_id='fixture',request_id=str(index),message_id=str(index)))
        self.client.start('SHOW_INPUT_RECOVERY(0,10)')
        self.append(self.receipt())
        page = recovery_page(self.client.poll())
        self.assertEqual(len(page['entries']),10)
        self.assertEqual(page['entries'][-1]['text'],'\u2603'*64000)

    def repair_receipt(self, owner=False):
        self.store.claim([self.identity])
        if owner:
            with patch.object(self.store, '_publish', side_effect=OSError('synthetic')):
                with self.assertRaises(OSError): self.store.abandon_claims([self.identity], undispatched=True)
        else:
            def emit(event, **fields): self.append(dict(event=event, **fields), file='bridge_log')
            def guard(delivery, phase):
                self.store.delivery(delivery.references, phase, delivery.inference_request_id, delivery.sequence+1,
                                    delivery.request_started or phase=='submitted')
            delivery=TurnDelivery(emit,[self.identity],guard=guard)
            for phase in ('preparing','prepared','submitted'): delivery.emit(phase)
            delivery.guard=None; delivery.emit('responded')
        self.row=self.store.snapshot()['entries'][0]
        preview=self.store.preview_reconciliation(self.row['entry_id'],self.row['version'],self.client.paths['bridge_log'])
        return dict(terminal=True,memory_command_results=[dict(schema_version=RESULT_SCHEMA,
                    command='PREVIEW_INPUT_RECONCILIATION',success=True,readback=preview)])

    def test_both_repair_sources_are_exact_and_readable_without_mutation(self):
        receipt=self.repair_receipt()
        raw=(self.root/'state.json').read_bytes()
        preview=reconciliation_preview(receipt,self.row)
        self.assertIn('Local delivery receipt chain',reconciliation_text(preview))
        self.assertIn('submitted → responded',reconciliation_text(preview))
        preview['after']['phase']='cancelled'
        self.assertEqual(receipt['memory_command_results'][0]['readback']['after']['phase'],'responded')
        self.assertEqual(raw,(self.root/'state.json').read_bytes())

    def test_owner_release_preview_labels_session_only_coverage(self):
        preview=reconciliation_preview(self.repair_receipt(owner=True),self.row)
        self.assertIn('lost on restart',reconciliation_text(preview))
        self.assertEqual(preview['after']['phase'],'not_sent')
        self.assertIn('Retry remains separate',reconciliation_text(preview))

    def test_repair_rejects_mismatched_selection_and_frontier(self):
        receipt=self.repair_receipt()
        for field,value in [('entry_id','0'*64),('version','0'*64),('identity',{}),('turn_id','other'),
                            ('phase','queued'),('sequence',0),('attempt',2),('request_started',False)]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                reconciliation_preview(receipt,dict(self.row,**{field:value}))

    def test_repair_rejects_missing_unknown_failed_and_unbounded_evidence(self):
        import copy
        original=self.repair_receipt()
        for mutation in (lambda r:r.update(terminal=False),
                         lambda r:r['memory_command_results'][0].update(success=False),
                         lambda r:r['memory_command_results'].append(r['memory_command_results'][0]),
                         lambda r:r['memory_command_results'][0]['readback'].update(evidence_version='bad'),
                         lambda r:r['memory_command_results'][0]['readback'].update(coverage={}),
                         lambda r:r['memory_command_results'][0]['readback']['evidence'].update(kind='unknown'),
                         lambda r:r['memory_command_results'][0]['readback']['after'].update(sequence=True),
                         lambda r:r['memory_command_results'][0]['readback']['after'].update(request_started=False),
                         lambda r:r['memory_command_results'][0]['readback'].update(extra='x'*32769)):
            receipt=copy.deepcopy(original);mutation(receipt)
            with self.assertRaises(ValueError): reconciliation_preview(receipt,self.row)

    def test_repair_rejects_invalid_owner_release_claim(self):
        receipt=self.repair_receipt(owner=True)
        receipt['memory_command_results'][0]['readback']['coverage']['survives_restart']=True
        with self.assertRaises(ValueError): reconciliation_preview(receipt,self.row)


if __name__ == '__main__': unittest.main()
