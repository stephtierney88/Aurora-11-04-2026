"""Offline MC4a identity, ownership, duplicate, process and failure contracts."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aurora_environment_lab import EnvironmentSession
from aurora_environment_worker import EnvironmentWorkerClient


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.session = EnvironmentSession('test-environment')

    def req(self, op='act', actor='agent', **updates):
        s = self.session.snapshot()
        request = dict(request_id=uuid.uuid4().hex, environment_id=s['environment_id'], epoch=s['epoch'],
                       lease=s['lease'], frame_id=s['frame_id'], op=op, actor=actor,
                       payload={'action': 'increment'} if op == 'act' else None)
        request.update(updates)
        return request

    def control(self, op):
        return self.session.handle(self.req(op, 'human'))

    def test_watch_is_passive(self):
        before = self.session.snapshot()
        self.assertEqual(self.control('watch')['state'], before)
        self.assertEqual(self.session.snapshot(), before)

    def test_takeover_invalidates_prepared_action(self):
        old = self.req()
        self.assertEqual(self.control('take_control')['state']['owner'], 'human')
        self.assertEqual(self.session.handle(old)['reason'], 'stale_lease')
        self.assertEqual(self.session.counter, 0)

    def test_human_then_release_requires_new_frame(self):
        self.control('take_control')
        self.assertEqual(self.session.handle(self.req())['reason'], 'not_input_owner')
        human = self.req(actor='human', payload={'action': 'set_text', 'text': 'edited'})
        self.assertEqual(self.session.handle(human)['status'], 'applied')
        old_frame = self.session.frame_id
        release = self.control('release')
        self.assertNotEqual(release['state']['frame_id'], old_frame)
        self.assertEqual(self.session.handle(self.req(frame_id=old_frame))['reason'], 'stale_frame')
        self.assertEqual(self.session.handle(self.req())['state']['counter'], 1)
        self.assertEqual(self.session.text, 'edited')

    def test_repeated_stale_frame_does_not_repeat_effect(self):
        request = self.req()
        self.session.handle(request)
        request['request_id'] = uuid.uuid4().hex
        self.assertEqual(self.session.handle(request)['reason'], 'stale_frame')
        self.assertEqual(self.session.counter, 1)

    def test_duplicate_after_transfer_is_historical(self):
        request = self.req()
        first = self.session.handle(request)
        self.control('take_control')
        again = self.session.handle(request)
        self.assertTrue(again['duplicate'])
        self.assertEqual(first['state'], again['state'])
        self.assertEqual(self.session.owner, 'human')
        self.assertEqual(self.session.counter, 1)

    def test_identity_reuse_with_changed_payload_conflicts(self):
        request = self.req()
        self.session.handle(request)
        request['payload'] = {'action': 'set_text', 'text': 'bad'}
        self.assertEqual(self.session.handle(request)['reason'], 'identity_conflict')
        self.assertNotEqual(self.session.text, 'bad')

    def test_other_environment_epoch_and_boolean_lease_reject(self):
        for field, value, reason in [('environment_id', 'other', 'wrong_environment'),
                                     ('epoch', 'old', 'stale_epoch'), ('lease', True, 'stale_lease')]:
            with self.subTest(field=field):
                self.assertEqual(self.session.handle(self.req(**{field: value}))['reason'], reason)
        self.assertEqual(self.session.counter, 0)

    def test_new_epoch_does_not_restore_old_actions(self):
        old = self.req()
        self.session = EnvironmentSession('test-environment')
        self.assertEqual(self.session.handle(old)['reason'], 'stale_epoch')

    def test_control_authority_and_states(self):
        self.assertEqual(self.session.handle(self.req('take_control'))['reason'], 'human_control_required')
        self.assertEqual(self.control('release')['reason'], 'human_ownership_required')
        self.control('take_control')
        self.assertEqual(self.control('take_control')['reason'], 'already_human_owned')

    def test_invalid_or_unknown_actions_have_no_effect(self):
        for payload in [{'action': 'exec', 'code': 'print(1)'}, {'action': 'increment', 'extra': True},
                        {'action': 'set_text', 'text': 'x'*241}, None]:
            with self.subTest(payload=payload):
                self.assertEqual(self.session.handle(self.req(payload=payload))['status'], 'rejected')
        self.assertEqual(self.session.counter, 0)

    def test_stop_prevents_actions(self):
        self.control('stop')
        self.assertEqual(self.session.owner, 'none')
        self.assertEqual(self.session.handle(self.req())['reason'], 'stopped')
        self.assertTrue(self.control('watch')['state']['stopped'])

    def test_bounded_receipts_stop_without_forgetting_duplicates(self):
        self.session.receipt_limit = 1
        request = self.req()
        self.session.handle(request)
        self.assertEqual(self.control('watch')['reason'], 'receipt_capacity_stop')
        self.assertTrue(self.session.handle(request)['duplicate'])
        self.assertEqual(self.session.counter, 1)

    def test_receipts_are_not_mutable_authority(self):
        request = self.req()
        result = self.session.handle(request)
        result['state']['counter'] = 999
        self.assertEqual(self.session.handle(request)['state']['counter'], 1)
        self.assertEqual(self.session.counter, 1)

    def test_malformed_and_large_requests(self):
        for request in [None, [], {}, self.req(op={}), self.req(actor=[]),
                        self.req(unexpected=1), self.req(payload={'action': 'x'*5000})]:
            with self.subTest(request=str(request)[:30]):
                self.assertEqual(self.session.handle(request)['status'], 'rejected')
        self.assertEqual(self.session.counter, 0)


class ProcessTests(unittest.TestCase):
    def test_process_round_trip_duplicate_and_takeover(self):
        with EnvironmentWorkerClient() as worker:
            request = worker.envelope('act', actor='agent', payload={'action': 'increment'})
            self.assertEqual(worker.submit(request)['state']['counter'], 1)
            worker.request('take_control')
            lease = worker.state['lease']
            self.assertTrue(worker.submit(request)['duplicate'])
            self.assertEqual(worker.state['lease'], lease)
            self.assertEqual(worker.state['owner'], 'human')
            worker.request('release')
            self.assertEqual(worker.request('act', actor='agent', payload={'action': 'increment'})['state']['counter'], 2)
            worker.request('stop')
        self.assertEqual(worker.process.returncode, 0)
        self.assertFalse(worker.reader.is_alive())

    def test_two_processes_have_no_state_crossover(self):
        with EnvironmentWorkerClient() as a, EnvironmentWorkerClient() as b:
            self.assertNotEqual(a.pid, b.pid)
            self.assertNotEqual(a.state['epoch'], b.state['epoch'])
            a.request('act', actor='agent', payload={'action': 'increment'})
            a.request('take_control')
            b.request('act', actor='agent', payload={'action': 'increment'})
            self.assertEqual(b.request('watch')['state']['owner'], 'agent')
            wrong = a.envelope('act', actor='human', payload={'action': 'increment'})
            self.assertEqual(b.submit(wrong)['reason'], 'wrong_environment')
            self.assertEqual(a.state['counter'], 1)
            self.assertEqual(b.state['counter'], 1)
        self.assertIsNotNone(a.process.returncode)
        self.assertIsNotNone(b.process.returncode)

    def test_idle_and_absolute_deadlines(self):
        for kwargs in [dict(idle_seconds=.15), dict(lifetime_seconds=.15)]:
            with self.subTest(kwargs=kwargs):
                worker = EnvironmentWorkerClient(**kwargs)
                try:
                    worker.process.wait(timeout=3)
                    with self.assertRaisesRegex(RuntimeError, 'disconnected|closed'):
                        worker.request('watch')
                finally:
                    worker.close()
                self.assertFalse(worker.reader.is_alive())

    def test_eof_closes_child(self):
        worker = EnvironmentWorkerClient()
        try:
            worker.process.stdin.close()
            self.assertEqual(worker.process.wait(timeout=3), 0)
        finally:
            worker.close()

    def test_crash_is_not_retried(self):
        worker = EnvironmentWorkerClient()
        try:
            pid = worker.pid
            worker.process.terminate()
            worker.process.wait(timeout=3)
            with self.assertRaises((RuntimeError, OSError)):
                worker.request('act', actor='agent', payload={'action': 'increment'})
            self.assertTrue(worker.closed)
            self.assertEqual(worker.pid, pid)
        finally:
            worker.close()

    def test_missing_acknowledgement_closes_without_retry(self):
        worker = EnvironmentWorkerClient()
        try:
            with patch.object(worker, '_receive', side_effect=RuntimeError('timeout; outcome unknown')) as receive:
                with self.assertRaisesRegex(RuntimeError, 'outcome unknown'):
                    worker.request('act', actor='agent', payload={'action': 'increment'})
                self.assertEqual(receive.call_count, 1)
            self.assertTrue(worker.closed)
            self.assertIsNotNone(worker.process.poll())
            self.assertFalse(worker.reader.is_alive())
        finally:
            worker.close()


if __name__ == '__main__':
    unittest.main()
