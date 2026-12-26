"""Production queue dispatch boundaries with real durable storage and synthetic I/O."""
import ast
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from aurora_delivery_receipts import TrackedInput, queued_input_identities
from aurora_input_recovery import InputRecovery, identity_key


ROOT = Path(__file__).resolve().parents[1]


class QueueRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse((ROOT / 'aurora2.py').read_text(encoding='utf-8-sig'))
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'handle_queued_input')
        cls.code = compile(ast.Module(body=[node], type_ignores=[]), 'production-queue', 'exec')

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='.aurora-queue-recovery-', dir=ROOT)
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'recovery.json'
        self.store = InputRecovery(self.path)
        self.addCleanup(self.store.close)
        self.inputs = queue.Queue()
        self.calls = Mock()
        self.scope = dict(SEND_TO_MODEL=True, ENABLE_MODEL_RESPONSES=True,
            INPUT_RECOVERY_LOCK=threading.RLock(), queue=queue,
            get_input_recovery=lambda: self.store, get_input_queue_store=lambda: self.inputs,
            queued_input_identities=queued_input_identities, recovery_identity_key=identity_key,
            send_prompt_to_chatgpt=self.calls, stop_provider_recovery=Mock(),
            mark_turn_scheduler_dispatch=Mock())
        exec(self.code, self.scope)
        self.dispatch = self.scope['handle_queued_input']

    def enqueue(self, text='operator text', number=1):
        ref = dict(client_id='fixture', message_id=f'msg-{number}', request_id=f'req-{number}')
        self.assertTrue(self.store.admit(text, ref))
        value = TrackedInput(text, ref)
        value.recovery_managed = True
        self.inputs.put(value)
        return value, ref

    def queue_values(self):
        with self.inputs.mutex:
            return tuple(self.inputs.queue)

    def row(self):
        return self.store.snapshot()['entries'][0]

    def reopen(self):
        self.store.close()
        self.store = InputRecovery(self.path)
        self.addCleanup(self.store.close)

    def test_store_open_failure_leaves_exact_queue_and_disk_untouched(self):
        first, _ = self.enqueue()
        self.inputs.put('legacy shell text')
        last, _ = self.enqueue('last input', 2)
        before = self.path.read_bytes(), self.store.snapshot()
        self.scope['get_input_recovery'] = Mock(side_effect=OSError('fixture unavailable'))
        for _ in range(3):
            with self.assertRaises(OSError):
                self.dispatch('', '')
            queued = self.queue_values()
            self.assertEqual(queued, (first, 'legacy shell text', last))
            self.assertIs(queued[0], first)
            self.assertIs(queued[-1], last)
            self.assertEqual((self.path.read_bytes(), self.store.snapshot()), before)
        self.calls.assert_not_called()

    def test_paused_inference_does_not_open_store_or_consume_queue(self):
        value, _ = self.enqueue()
        self.scope['get_input_recovery'] = Mock(side_effect=OSError('must not open'))
        for flag in ('SEND_TO_MODEL', 'ENABLE_MODEL_RESPONSES'):
            self.scope[flag] = False
            self.assertFalse(self.dispatch('', ''))
            self.scope[flag] = True
        self.assertEqual(self.queue_values(), (value,))
        self.scope['get_input_recovery'].assert_not_called()

    def test_repeated_claim_publication_failure_preserves_batch_and_duplicates(self):
        value, ref = self.enqueue()
        self.inputs.put('shell suffix')
        before = self.path.read_bytes(), self.store.snapshot()
        with patch('aurora_input_recovery.os.replace', side_effect=OSError('fixture claim write')):
            for _ in range(3):
                with self.assertRaises(OSError):
                    self.dispatch('', '')
                self.assertEqual(self.queue_values(), (value, 'shell suffix'))
                self.assertEqual((self.path.read_bytes(), self.store.snapshot()), before)
                self.assertFalse(self.store.admit(str(value), ref))
                self.assertFalse(list(self.path.parent.glob('.aurora-input-*.tmp')))
        self.calls.assert_not_called()
        self.assertTrue(self.dispatch('', ''))
        self.calls.assert_called_once()
        self.assertEqual(self.calls.call_args.args, ('user input: operator text shell suffix',))
        self.assertEqual(self.row()['phase'], 'not_sent')  # Synthetic sender emits no receipt.

    def test_supersession_failure_releases_claim_as_not_sent(self):
        _, ref = self.enqueue()
        self.scope['stop_provider_recovery'].side_effect = RuntimeError('fixture supersession')
        with self.assertRaisesRegex(RuntimeError, 'supersession'):
            self.dispatch('', '', provider_ticket=object())
        self.assertEqual(self.row()['phase'], 'not_sent')
        self.assertFalse(self.row()['request_started'])
        self.assertFalse(self.store.admit('operator text', ref))
        self.assertTrue(self.inputs.empty())
        self.calls.assert_not_called()

    def test_concurrent_producer_during_failed_claim_preserves_fifo_and_identity(self):
        first, _ = self.enqueue('same text', 1)
        second, _ = self.enqueue('same text', 2)
        claim_entered, producer_done = threading.Event(), threading.Event()
        late = TrackedInput('late shell text')
        def produce():
            if claim_entered.wait(3):
                self.inputs.put(late)
                producer_done.set()
        worker = threading.Thread(target=produce, name='queue-recovery-fixture-producer')
        worker.start()
        before = self.path.read_bytes(), self.store.snapshot()
        def fail_replace(*args):
            claim_entered.set()
            self.assertTrue(producer_done.wait(3), 'producer blocked by durable write')
            raise OSError('fixture concurrent claim failure')
        try:
            with patch('aurora_input_recovery.os.replace', side_effect=fail_replace):
                with self.assertRaises(OSError):
                    self.dispatch('', '')
        finally:
            claim_entered.set()
            worker.join(timeout=4)
        self.assertFalse(worker.is_alive())
        queued = self.queue_values()
        self.assertEqual(queued, (first, second, late))
        self.assertTrue(all(actual is expected for actual, expected in zip(queued, (first, second, late))))
        self.assertEqual(queued_input_identities(queued), queued_input_identities((first, second)))
        self.assertEqual((self.path.read_bytes(), self.store.snapshot()), before)
        self.calls.assert_not_called()

    def test_failed_claim_does_not_count_restored_items_as_new_tasks(self):
        self.enqueue()
        self.inputs.put('legacy text')
        before = self.inputs.unfinished_tasks
        with patch('aurora_input_recovery.os.replace', side_effect=OSError('fixture repeated write failure')):
            for _ in range(3):
                with self.assertRaises(OSError):
                    self.dispatch('', '')
                self.assertEqual(self.inputs.unfinished_tasks, before)
        while not self.inputs.empty():
            self.inputs.get_nowait()
            self.inputs.task_done()
        self.assertEqual(self.inputs.unfinished_tasks, 0)

    def test_repeated_failures_keep_new_arrivals_behind_restored_batch(self):
        value, ref = self.enqueue()
        expected = [value]
        before = self.path.read_bytes(), self.store.snapshot()
        def append_then_fail(*args):
            late = f'late input {len(expected)}'
            self.inputs.put(late)
            expected.append(late)
            raise OSError('fixture claim failure after append')
        with patch('aurora_input_recovery.os.replace', side_effect=append_then_fail):
            for _ in range(3):
                with self.assertRaises(OSError):
                    self.dispatch('', '')
                self.assertEqual(self.queue_values(), tuple(expected))
                self.assertEqual(self.inputs.unfinished_tasks, len(expected))
                self.assertEqual((self.path.read_bytes(), self.store.snapshot()), before)
                self.assertFalse(self.store.admit(str(value), ref))
        self.calls.assert_not_called()
        self.assertTrue(self.dispatch('', ''))
        self.calls.assert_called_once()
        self.assertEqual(self.calls.call_args.args, ('user input: '+' '.join(expected),))

    def test_successful_claim_does_not_consume_later_producer_input(self):
        self.enqueue()
        publish = self.store._publish
        late = 'input arriving during claim'
        def append_then_publish(rows, **kwargs):
            if any(row['phase'] == 'claimed' for row in rows.values()):
                self.inputs.put(late)
            return publish(rows, **kwargs)
        with patch.object(self.store, '_publish', side_effect=append_then_publish):
            self.assertTrue(self.dispatch('', ''))
        self.assertEqual(self.calls.call_args.args, ('user input: operator text',))
        self.assertEqual(self.queue_values(), (late,))
        self.assertTrue(self.dispatch('', ''))
        self.assertEqual(self.calls.call_count, 2)
        self.assertEqual(self.calls.call_args.args, ('user input: '+late,))

    def test_before_dispatch_failure_requires_fresh_explicit_retry(self):
        _, ref = self.enqueue()
        with self.assertRaisesRegex(RuntimeError, 'before dispatch'):
            self.dispatch('', '', before_dispatch=Mock(side_effect=RuntimeError('before dispatch')))
        row = self.row()
        self.assertEqual(row['phase'], 'not_sent')
        self.assertFalse(self.dispatch('', ''))
        retried = self.store.act(row['entry_id'], row['version'], retry=True)
        self.assertNotEqual(retried['identity'], ref)
        self.assertFalse(self.store.claim([ref]))
        self.assertEqual(self.store.claim([retried['identity']]), {identity_key(retried['identity'])})
        self.calls.assert_not_called()

    def test_persistent_abandon_failure_never_requeues_and_restart_is_uncertain(self):
        _, ref = self.enqueue()
        original = self.store._publish
        def fail_abandon(rows, **kwargs):
            if any(row['phase'] == 'not_sent' for row in rows.values()):
                raise OSError('fixture abandon write')
            return original(rows, **kwargs)
        with patch.object(self.store, '_publish', side_effect=fail_abandon):
            with self.assertRaisesRegex(OSError, 'abandon write'):
                self.dispatch('', '', before_dispatch=Mock(side_effect=RuntimeError('dispatch failed')))
            self.assertEqual(self.row()['phase'], 'claimed')
            self.assertFalse(self.dispatch('', ''))
            self.assertFalse(self.store.admit('operator text', ref))
        self.assertTrue(self.inputs.empty())
        self.calls.assert_not_called()
        self.reopen()
        row = self.row()
        self.assertEqual(row['phase'], 'uncertain')
        with self.assertRaisesRegex(ValueError, 'uncertain'):
            self.store.act(row['entry_id'], row['version'], retry=True)
        retried = self.store.act(row['entry_id'], row['version'], retry=True, allow_uncertain=True)
        self.assertEqual(retried['attempt'], 2)
        self.assertNotEqual(retried['identity'], ref)

    def test_restart_publication_failure_keeps_file_and_releases_lease(self):
        self.enqueue()
        self.store.close()
        before = self.path.read_bytes()
        with patch('aurora_input_recovery.os.replace', side_effect=OSError('fixture reopen write')):
            for _ in range(3):
                with self.assertRaises(OSError):
                    InputRecovery(self.path)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertFalse(list(self.path.parent.glob('.aurora-input-*.tmp')))
        self.reopen()
        self.assertEqual(self.row()['phase'], 'held')

    def test_failed_abandon_before_dispatch_can_be_reconciled_without_resend(self):
        _, ref = self.enqueue()
        publish = self.store._publish
        def fail_abandon(rows, **kwargs):
            if any(row['phase'] == 'not_sent' for row in rows.values()):
                raise OSError('fixture failed abandonment')
            return publish(rows, **kwargs)
        with patch.object(self.store, '_publish', side_effect=fail_abandon):
            with self.assertRaises(OSError):
                self.dispatch('', '', before_dispatch=Mock(side_effect=RuntimeError('before dispatch')))
        row = self.row()
        preview = self.store.preview_reconciliation(row['entry_id'], row['version'], self.path.with_name('missing-log'))
        self.assertEqual(preview['evidence']['kind'], 'undispatched_owner_release')
        self.assertEqual(preview['after']['phase'], 'not_sent')
        self.store.reconcile_delivery(row['entry_id'], row['version'], preview['evidence_version'], self.path.with_name('missing-log'))
        self.assertEqual(self.row()['phase'], 'not_sent')
        self.assertTrue(self.inputs.empty())
        self.calls.assert_not_called()
        self.assertFalse(self.store.admit('operator text', ref))

    def test_entered_dispatch_never_creates_undispatched_release_evidence(self):
        self.enqueue()
        publish = self.store._publish
        def fail_abandon(rows, **kwargs):
            if any(row['phase'] == 'not_sent' for row in rows.values()):
                raise OSError('fixture failed abandonment')
            return publish(rows, **kwargs)
        self.calls.side_effect = RuntimeError('sender entered without local delivery evidence')
        with patch.object(self.store, '_publish', side_effect=fail_abandon):
            with self.assertRaisesRegex(OSError, 'fixture failed abandonment'):
                self.dispatch('', '')
        row = self.row()
        with self.assertRaises(ValueError):
            self.store.preview_reconciliation(row['entry_id'], row['version'], self.path.with_name('missing-log'))
        self.assertEqual(row['phase'], 'claimed')
        self.calls.assert_called_once()

    def test_terminal_delivery_not_downgraded_by_claim_cleanup(self):
        _, ref = self.enqueue()
        def sent(*args, **kwargs):
            for sequence, phase in enumerate(('preparing', 'prepared', 'submitted', 'responded'), 1):
                self.store.delivery([ref], phase, 'fixture-turn', sequence, sequence >= 3)
        self.calls.side_effect = sent
        self.assertTrue(self.dispatch('', ''))
        self.assertEqual(self.row()['phase'], 'responded')
        self.assertTrue(self.row()['request_started'])
        self.assertFalse(self.store.admit('operator text', ref))
        self.assertFalse(self.dispatch('', ''))
        self.calls.assert_called_once()

    def test_cancelled_stale_queued_copy_cannot_dispatch(self):
        self.enqueue()
        row = self.row()
        self.store.act(row['entry_id'], row['version'])
        self.assertFalse(self.dispatch('', ''))
        self.assertTrue(self.inputs.empty())
        self.assertEqual(self.row()['phase'], 'cancelled')
        self.calls.assert_not_called()

    def test_legacy_unmanaged_input_retains_coalescing_and_wake_metadata(self):
        self.scope['get_input_recovery'] = lambda: None
        self.inputs.put('one')
        self.inputs.put('two')
        self.assertTrue(self.dispatch('fixture.png', 'timestamp', wake_reason='test'))
        self.assertEqual(self.calls.call_args.args, ('user input: one two',))
        self.assertEqual(self.calls.call_args.kwargs['image_path'], 'fixture.png')
        self.assertEqual(self.calls.call_args.kwargs['wake_reason'], 'test')


if __name__ == '__main__':
    unittest.main()
