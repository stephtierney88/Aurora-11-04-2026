"""Route identity survives storage, retry, compaction and archived duplicate checks."""
import copy
import json
from pathlib import Path
import pickle
import tempfile
import unittest
from unittest.mock import patch

from aurora_message_routes import message_route_intent, validate_message_route_intent, message_route_digest
from aurora_delivery_receipts import TrackedInput, queued_input_identities
from aurora_input_recovery import InputRecovery, identity_key, validate_recovery_tombstone

IDENTITY = dict(client_id='route-test', request_id='r1', message_id='m1')


class MessageRouteContractTests(unittest.TestCase):
    def test_explicit_modes_sources_and_legacy_absence(self):
        self.assertIsNone(validate_message_route_intent(None))
        self.assertEqual(message_route_digest(None), '')
        for mode in ('api_key', 'openai_chatgpt'):
            for source in ('message_override', 'runtime_default'):
                route = message_route_intent(mode, source=source)
                self.assertEqual(validate_message_route_intent(route), route)
                self.assertEqual(len(message_route_digest(route)), 64)

    def test_unresolved_aliases_do_not_silently_choose_billing(self):
        for mode in ('auto', 'inherit', 'api', 'subscription', 'codex_oauth', '', None, True, [], {}):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                message_route_intent(mode)

    def test_unknown_fields_versions_sources_and_scopes_reject_without_echo(self):
        valid = message_route_intent('api_key')
        sentinel = 'test-only-route-sentinel'
        for route in (dict(valid, api_key=sentinel), dict(valid, schema='future'),
                      dict(valid, source='agent_override'), dict(valid, scope='global'), {}, [],
                      dict(valid, mode=None), dict(valid, source=[])):
            with self.subTest(route=route), self.assertRaises(ValueError) as caught:
                validate_message_route_intent(route)
            self.assertNotIn(sentinel, str(caught.exception))

    def test_validated_route_is_detached_and_digest_binds_provenance(self):
        route = message_route_intent('api_key')
        detached = validate_message_route_intent(route)
        route['mode'] = 'openai_chatgpt'
        self.assertEqual(detached['mode'], 'api_key')
        self.assertEqual(message_route_digest(detached), message_route_digest(dict(reversed(list(detached.items())))))
        self.assertNotEqual(message_route_digest(route), message_route_digest(detached))
        self.assertNotEqual(message_route_digest(detached), message_route_digest(message_route_intent('api_key', source='runtime_default')))

    def test_tracked_queue_copy_preserves_text_identity_route_and_pickling(self):
        route = message_route_intent('openai_chatgpt')
        value = TrackedInput('same text', IDENTITY, route_intent=route)
        value.recovery_managed = True
        route['mode'] = 'api_key'
        for result in (copy.deepcopy(value), pickle.loads(pickle.dumps(value))):
            self.assertEqual(result, 'same text')
            self.assertEqual(result.route_intent, message_route_intent('openai_chatgpt'))
            self.assertEqual(queued_input_identities([result]), (IDENTITY,))
            self.assertTrue(result.recovery_managed)

    def test_legacy_tracked_input_shape_and_pickle_stay_unchanged(self):
        value = TrackedInput('old path', IDENTITY)
        self.assertEqual(vars(value), {'delivery_refs': (IDENTITY,)})
        self.assertEqual(vars(pickle.loads(pickle.dumps(value))), vars(value))


class DurableMessageRouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='aurora-message-route334-')
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'recovery.json'
        self.store = self.open()
        self.route = message_route_intent('api_key')

    def open(self):
        store = InputRecovery(self.path, allow_archives=True)
        self.addCleanup(store.close)
        return store

    def row(self):
        return self.store.snapshot()['entries'][0]

    def admit(self):
        self.assertTrue(self.store.admit('same text', IDENTITY, route_intent=self.route))

    def cancel_and_compact(self):
        self.admit()
        row = self.row()
        self.store.act(row['entry_id'], row['version'])
        preview = self.store.compaction_preview(0, 1)
        self.store.compact(0, 1, preview['version'])

    def test_admission_is_detached_and_routed_duplicates_are_exact(self):
        self.admit()
        self.route['mode'] = 'openai_chatgpt'
        self.assertEqual(self.row()['route_intent']['mode'], 'api_key')
        raw = self.path.read_bytes()
        self.assertFalse(self.store.admit('same text', IDENTITY, route_intent=message_route_intent('api_key')))
        for route in (None, self.route, message_route_intent('api_key', source='runtime_default')):
            with self.assertRaisesRegex(ValueError, 'different text or route'):
                self.store.admit('same text', IDENTITY, route_intent=route)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_legacy_identity_cannot_be_reused_with_explicit_route(self):
        self.store.admit('same text', IDENTITY)
        row = self.row();raw = self.path.read_bytes()
        self.assertNotIn('route_intent', row)
        with self.assertRaises(ValueError):self.store.admit('same text', IDENTITY, route_intent=self.route)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertFalse(self.store.admit('same text', IDENTITY))

    def test_invalid_route_rejects_before_publication(self):
        self.store.admit('legacy', dict(IDENTITY, request_id='old'))
        raw = self.path.read_bytes()
        with self.assertRaises(ValueError):self.store.admit('same text', IDENTITY, route_intent=dict(self.route, secret='bad'))
        self.assertEqual(self.path.read_bytes(), raw)

    def test_restart_holds_route_and_unsupported_retry_preserves_evidence(self):
        self.admit();self.store.close();self.store = self.open()
        row = self.row();raw = self.path.read_bytes()
        self.assertEqual(row['phase'], 'held')
        self.assertEqual(row['route_intent'], self.route)
        for supported in (False, None, 'true', 1):
            with self.assertRaisesRegex(ValueError, 'does not support'):
                self.store.act(row['entry_id'], row['version'], retry=True, route_intent_supported=supported)
            self.assertEqual(self.path.read_bytes(), raw)
        fresh = self.store.act(row['entry_id'], row['version'], retry=True, route_intent_supported=True)
        self.assertNotEqual(fresh['identity'], IDENTITY)
        self.assertEqual(fresh['original_identity'], IDENTITY)
        self.assertEqual(fresh['route_intent'], self.route)
        self.assertFalse(self.store.admit('same text', IDENTITY, route_intent=self.route))

    def test_uncertain_retry_still_requires_existing_explicit_gate(self):
        self.admit();self.store.claim([IDENTITY])
        self.store.delivery([IDENTITY], 'preparing', 'turn-fixture', 1, False)
        self.store.delivery([IDENTITY], 'submitted', 'turn-fixture', 2, True)
        self.store.close();self.store = self.open();row = self.row()
        self.assertEqual(row['phase'], 'uncertain')
        with self.assertRaises(ValueError):self.store.act(row['entry_id'], row['version'], retry=True, route_intent_supported=True)
        changed = self.store.act(row['entry_id'], row['version'], retry=True, allow_uncertain=True, route_intent_supported=True)
        self.assertEqual(changed['route_intent'], self.route)

    def test_compaction_preserves_route_digest_and_rejects_changed_or_missing_route(self):
        self.cancel_and_compact()
        tombstone = self.store.tombstones[identity_key(IDENTITY)]
        self.assertEqual(tombstone['route_sha256'], message_route_digest(self.route))
        self.assertNotIn('same text', self.path.read_text())
        self.store.close();self.store = self.open()
        self.assertFalse(self.store.admit('same text', IDENTITY, route_intent=self.route))
        for route in (None, message_route_intent('openai_chatgpt')):
            with self.assertRaises(ValueError):self.store.admit('same text', IDENTITY, route_intent=route)

    def test_legacy_compaction_keeps_original_tombstone_shape(self):
        self.store.admit('same text', IDENTITY);row = self.row()
        self.store.act(row['entry_id'], row['version'])
        preview = self.store.compaction_preview(0, 1)
        self.store.compact(0, 1, preview['version'])
        self.assertEqual(set(self.store.tombstones[identity_key(IDENTITY)]), {'text_sha256','text_chars','phase','attempt'})
        self.assertFalse(self.store.admit('same text', IDENTITY))
        with self.assertRaises(ValueError):self.store.admit('same text', IDENTITY, route_intent=self.route)

    def test_archived_route_identity_survives_activation_and_reopen(self):
        self.cancel_and_compact();before = self.path.read_bytes()
        preview = self.store.archive_activation_preview(1)
        self.store.activate_archive(1, preview['version'])
        self.assertEqual(self.store.tombstones, {})
        self.store.close();self.store = self.open()
        self.assertFalse(self.store.admit('same text', IDENTITY, route_intent=self.route))
        for route in (None, message_route_intent('openai_chatgpt')):
            with self.assertRaisesRegex(ValueError, 'Archived'):self.store.admit('same text', IDENTITY, route_intent=route)
        originals = self.path.with_name(self.path.name+'.originals')
        self.assertIn(before, [p.read_bytes() for p in originals.glob('*.json')])

    def test_corrupted_route_or_digest_is_rejected(self):
        self.admit();saved = json.loads(self.path.read_text())
        for route in (None, {}, dict(self.route, mode='auto'), dict(self.route, extra=True)):
            malformed = copy.deepcopy(saved);malformed['rows'][identity_key(IDENTITY)]['route_intent'] = route
            with self.assertRaises(ValueError):self.store.validate(malformed)
        self.store.act(self.row()['entry_id'], self.row()['version'])
        preview = self.store.compaction_preview(0, 1);self.store.compact(0, 1, preview['version'])
        tomb = self.store.tombstones[identity_key(IDENTITY)]
        for digest in (None, '', 'not-a-digest', True):
            with self.assertRaises(ValueError):validate_recovery_tombstone(identity_key(IDENTITY), dict(tomb, route_sha256=digest))

    def test_publication_failure_never_admits_route_in_memory(self):
        self.store.admit('legacy', dict(IDENTITY, request_id='old'))
        before = self.path.read_bytes();rows = copy.deepcopy(self.store.rows)
        with patch.object(self.store, '_publish_snapshot', side_effect=OSError('owned storage fault')):
            with self.assertRaises(OSError):self.store.admit('same text', IDENTITY, route_intent=self.route)
        self.assertEqual(self.store.rows, rows)
        self.assertEqual(self.path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
