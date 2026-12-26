"""Strict command framing and the real runtime handler in an offline AST fixture."""
import ast
import copy
import threading
import unittest
from unittest.mock import patch

import aurora_horizon_publication as service
from aurora_horizon_publication_commands import (COMMAND, parse_publication_arguments,
    encode_preservation_publication_command)
from aurora_command_contracts import (validate_command_arguments, describe_command_contract,
    command_failure_stops_batch, reviewed_command_description)
import test_horizon_draft_commands as fixture


def args(selection, digest):
    return encode_preservation_publication_command(selection, digest).split('(', 1)[1][:-1].split(',')


class PublicationWireTests(unittest.TestCase):
    def setUp(self):
        self.base = fixture.DraftWireTests(); self.base.setUp()
        self.selection = self.base.selection
        self.digest = self.base.base.draft()['draft_digest']

    def test_roundtrip_and_shared_contract(self):
        values = args(self.selection, self.digest)
        self.assertEqual(parse_publication_arguments(values), dict(selection=self.selection, expected_draft_digest=self.digest))
        validate_command_arguments(COMMAND, values)
        self.assertTrue(command_failure_stops_batch(COMMAND))
        self.assertEqual(describe_command_contract(COMMAND)['parameter_validation'], 'pre_dispatch')
        self.assertEqual(describe_command_contract(COMMAND)['result']['receipt_field'], 'memory_command_results')
        self.assertIn('APPLY_HORIZON_REFRESH', reviewed_command_description(COMMAND)['signature'])

    def test_bad_digest_arity_and_raw_json_reject_before_dispatch(self):
        token, digest = args(self.selection, self.digest)
        for values in ([], [token], [token, digest, 'extra'], [token, True], [token, 'A'*64],
                       [token, '0'*63], [token, 'bad'], ['{}', digest], ['=', digest], [True, digest]):
            with self.subTest(values=str(values)[-60:]), self.assertRaises(ValueError):
                validate_command_arguments(COMMAND, values)

    def test_source_body_cannot_be_added_to_selection(self):
        self.selection['source'] = {'replacement':'untrusted'}
        with self.assertRaises(ValueError): encode_preservation_publication_command(self.selection, self.digest)


class RuntimePublicationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.RuntimeDraftTests(); self.fixture.setUp()
        self.base = self.fixture.base; self.s = self.fixture.s; self.refreshes = []
        self.s.update(publish_horizon_selection=service.publish_horizon_selection,
            HorizonPublicationUncertain=service.HorizonPublicationUncertain,
            parse_publication_arguments=parse_publication_arguments,
            update_pinned_information=lambda:self.refreshes.append(True))
        node = fixture.runtime_fixture.FUNCTIONS['apply_horizon_refresh_command']
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'aurora2.py', 'exec'), self.s)

    def prepared(self):
        selection = self.fixture.selection()
        digest = self.fixture.run_draft(selection)['readback']['draft_digest']
        return args(selection, digest)

    def apply(self, values=None):
        return self.s['apply_horizon_refresh_command'](values if values is not None else self.prepared(), False)

    def test_real_handler_holds_locks_keeps_aliases_and_records_actor(self):
        aliases = dict(self.base.stores); before = copy.deepcopy(self.base.state.horizon_identity.rows)
        seen = []
        def wrapped(*a, **kw):
            seen.append((self.s['SETTINGS_TRANSACTION_LOCK']._is_owned(), self.s['GOAL_LOCK']._is_owned()))
            return service.publish_horizon_selection(*a, **kw)
        self.s['publish_horizon_selection'] = wrapped
        result = self.apply()
        self.assertTrue(result['success'], result); self.assertEqual(result['effect_status'], 'applied')
        self.assertEqual(seen, [(True,True)]); self.assertFalse(result['persistence']['saved'])
        self.assertNotEqual(result['before'], result['after']); self.assertEqual(self.refreshes, [True])
        field = fixture.draft_fixture.FIELD
        self.assertEqual(self.base.state.horizon_identity.rows[field][0], before[field][0])
        event = self.base.state.horizon_identity.rows[field][-1]['provenance']['origin']
        self.assertEqual(event['actor'], 'model:fixture')
        for field in aliases: self.assertIs(aliases[field], self.base.stores[field])

    def test_explicit_apply_preserves_global_modes(self):
        self.s['HORIZON_SYNC'] = 'preserve'; self.s['HORIZON_PROVENANCE'] = 'off'
        result = self.apply()
        self.assertTrue(result['success'], result)
        self.assertEqual(self.s['HORIZON_SYNC'], 'preserve'); self.assertEqual(self.s['HORIZON_PROVENANCE'], 'off')
        self.assertNotIn('provenance', self.base.state.horizon_identity.rows[fixture.draft_fixture.FIELD][-1])

    def test_noop_does_not_refresh_or_allocate_identity(self):
        selection = self.fixture.selection()
        for part in selection['horizons'].values():
            for row in part['incoming']: row['action'] = 'omit'
        digest = self.fixture.run_draft(selection)['readback']['draft_digest']; before = self.base.snapshot()
        with patch.object(service.uuid, 'uuid4', side_effect=AssertionError('no identity')):
            result = self.apply(args(selection, digest))
        self.assertTrue(result['success']); self.assertFalse(result['changed'])
        self.assertEqual(result['effect_status'], 'unchanged'); self.assertEqual(self.refreshes, [])
        self.assertEqual(self.base.snapshot(), before)

    def test_stale_source_and_hidden_metadata_fail_without_mutation(self):
        for change in ('source','metadata','policy'):
            self.setUp(); values = self.prepared()
            if change == 'source': self.base.hierarchy[0][0]['notes'] = 'new source'
            if change == 'metadata': self.base.state.horizon_identity.rows[fixture.draft_fixture.FIELD][0]['revision'] += 1
            if change == 'policy': self.s['HORIZON_SYNC'] = 'preserve'
            before = self.base.snapshot(); result = self.apply(values)
            self.assertFalse(result['success']); self.assertEqual(result['effect_status'], 'not_started')
            self.assertNotIn('readback', result); self.assertEqual(self.base.snapshot(), before)

    def test_missing_ledger_never_initializes_identity(self):
        values = self.prepared(); del self.base.state.horizon_identity; before = self.base.snapshot()
        result = self.apply(values)
        self.assertFalse(result['success']); self.assertEqual(result['effect_status'], 'not_started')
        self.assertFalse(hasattr(self.base.state, 'horizon_identity')); self.assertEqual(self.base.snapshot(), before)

    def test_cancel_before_commit_is_not_started(self):
        values = self.prepared(); before = self.base.snapshot()
        with self.base.work.scope():
            self.base.work.cancel('before publish'); result = self.apply(values)
        self.assertFalse(result['success']); self.assertTrue(result['cancelled'])
        self.assertEqual(result['effect_status'], 'not_started'); self.assertEqual(self.base.snapshot(), before)

    def test_cancellation_arriving_after_commit_does_not_hide_success(self):
        values = self.prepared()
        def wrapped(*a, **kw):
            result = service.publish_horizon_selection(*a, **kw)
            self.base.work.cancel('after committed'); return result
        self.s['publish_horizon_selection'] = wrapped
        with self.base.work.scope(): result = self.apply(values)
        self.assertTrue(result['success']); self.assertEqual(result['effect_status'], 'applied')
        self.assertFalse(result.get('cancelled',False)); self.assertEqual(self.refreshes, [True])

    def test_unexpected_and_restoration_failure_are_uncertain(self):
        for error in (RuntimeError('unexpected'), service.HorizonPublicationUncertain('restoration failed')):
            self.setUp(); values = self.prepared()
            self.s['publish_horizon_selection'] = lambda *a, **kw: (_ for _ in ()).throw(error)
            result = self.apply(values)
            self.assertFalse(result['success']); self.assertIsNone(result['changed'])
            self.assertEqual(result['effect_status'], 'failed_uncertain'); self.assertTrue(result['no_automatic_replay'])
            self.assertFalse(result['cancelled']); self.assertNotIn('readback',result)

    def test_pinned_refresh_failure_warns_without_replaying_publication(self):
        self.s['update_pinned_information'] = lambda: (_ for _ in ()).throw(ValueError('refresh failed'))
        values = self.prepared(); result = self.apply(values)
        self.assertTrue(result['success']); self.assertEqual(result['refresh_warning'], 'refresh failed')
        self.assertTrue(result['changed']); before = self.base.snapshot()
        self.assertFalse(self.apply(values)['success']); self.assertEqual(self.base.snapshot(), before)

    def test_waiting_writer_rebuilds_after_lock_and_rejects_stale_selection(self):
        values = self.prepared(); started = threading.Event(); results = []
        def contender():
            started.set(); results.append(self.apply(values))
        with self.s['GOAL_LOCK']:
            thread = threading.Thread(target=contender); thread.start(); self.assertTrue(started.wait(2))
            self.base.hierarchy[0][0]['notes'] = 'changed before acquisition'
        thread.join(3); self.assertFalse(thread.is_alive())
        self.assertFalse(results[0]['success']); self.assertEqual(results[0]['effect_status'],'not_started')


if __name__ == '__main__': unittest.main()
