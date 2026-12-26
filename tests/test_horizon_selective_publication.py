"""Selective in-memory publication; no live provider, input or runtime import."""
import copy
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_goal_store as codec
import aurora_horizon_publication as service
from aurora_horizon_draft import build_horizon_preservation_draft
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, IDENTITY_SCHEMA
from aurora_horizon_preview import build_horizon_refresh_preview
import test_horizon_preservation_draft as fixtures

FIELD, SOURCE = fixtures.FIELD, fixtures.SOURCE


class SelectivePublicationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PreservationDraftTests(); self.fixture.setUp()
        self.base = self.fixture.base
        self.recording = 'record'
        self.sync = 'legacy'

    def choices(self, horizons=('immediate',), noop=False):
        b = self.base
        selection = self.fixture.selection(horizons)
        preview = build_horizon_refresh_preview(b.stores, b.ledger, b.projection, SOURCE,
            effective_sync=self.sync, recording=self.recording)
        selection['snapshot_version'] = preview['snapshot_version']
        for horizon, part in selection['horizons'].items():
            part['acknowledge'] = preview['preservation_review']['horizons'][horizon]['reasons']
            if noop:
                for row in part['current']: row['action'] = 'retain'
                for row in part['incoming']: row['action'] = 'omit'
        return selection

    def draft(self, selection):
        b = self.base
        return build_horizon_preservation_draft(b.stores, b.ledger, b.projection, SOURCE, selection,
            effective_sync=self.sync, recording=self.recording)

    def publish(self, selection=None, digest=None, **kwargs):
        b = self.base
        selection = selection if selection is not None else self.choices()
        digest = digest if digest is not None else self.draft(selection)['draft_digest']
        return service.publish_horizon_selection(b.stores, b.ledger, b.projection,
            kwargs.pop('source_version', SOURCE), selection, expected_draft_digest=digest,
            effective_sync=kwargs.pop('effective_sync', self.sync), recording=kwargs.pop('recording', self.recording),
            actor='fixture-operator', **kwargs)

    def state(self):
        return copy.deepcopy(self.base.stores), self.base.ledger.export(), self.base.ledger.epoch

    def test_retains_full_metadata_links_versions_and_list_aliases(self):
        b = self.base
        row = b.ledger.rows[FIELD][1]; row['goal_uid'] = 'f'*32; row['revision'] = 7
        retained, version = copy.deepcopy(row), b.ledger.version(row)
        aliases = dict(b.stores); old_rows = dict(b.ledger.rows); source = copy.deepcopy(b.projection)
        result = self.publish()
        self.assertTrue(result['changed']); self.assertFalse(result['durable'])
        self.assertEqual(b.stores[FIELD], ['independent manual plan', 'new derived plan'])
        self.assertEqual(b.ledger.rows[FIELD][0], retained)
        self.assertEqual(b.ledger.version(b.ledger.rows[FIELD][0]), version)
        for field in HORIZON_FIELDS.values():
            self.assertIs(b.stores[field], aliases[field])
            if field != FIELD: self.assertIs(b.ledger.rows[field], old_rows[field])
        incoming = b.ledger.rows[FIELD][1]
        self.assertEqual(incoming['revision'], 1); self.assertIsNone(incoming['goal_uid'])
        event = incoming['provenance']['origin']
        self.assertEqual(event['actor'], 'fixture-operator'); self.assertEqual(event['source_version'], SOURCE)
        self.assertEqual(event['source_id'], 'hierarchical_tasks')
        self.assertEqual(event['operation'], 'hierarchy_sync')
        self.assertEqual(b.projection, source)
        preview = b.preview()
        self.assertEqual(result['after_snapshot_version'], preview['snapshot_version'])
        self.assertNotEqual(result['before_snapshot_version'], result['after_snapshot_version'])

    def test_noop_preserves_objects_and_never_allocates_identity_or_evidence(self):
        b = self.base; selection = self.choices(noop=True); digest = self.draft(selection)['draft_digest']
        before = self.state(); rows = b.ledger.rows
        with patch.object(service.uuid, 'uuid4', side_effect=AssertionError('no IDs')), \
             patch.object(service, 'make_write_evidence', side_effect=AssertionError('no timestamp')):
            result = self.publish(selection, digest)
        self.assertFalse(result['changed']); self.assertEqual(result['horizons'], {})
        self.assertEqual(result['before_snapshot_version'], result['after_snapshot_version'])
        self.assertIs(b.ledger.rows, rows); self.assertEqual(self.state(), before)

    def test_equal_text_replacement_is_identity_change_not_noop(self):
        b = self.base
        # Keep none and include the same texts in the original order.
        b.projection['candidates'][FIELD] = list(b.stores[FIELD])
        selection = self.choices()
        for row in selection['horizons']['immediate']['current']: row['action'] = 'remove'
        previous = copy.deepcopy(b.ledger.rows[FIELD]); texts = list(b.stores[FIELD])
        result = self.publish(selection)
        self.assertEqual(b.stores[FIELD], texts)
        self.assertTrue(result['changed']); self.assertFalse(result['horizons']['immediate']['text_changed'])
        self.assertTrue(set(r['entry_id'] for r in previous).isdisjoint(r['entry_id'] for r in b.ledger.rows[FIELD]))

    def test_recording_off_retains_existing_evidence_without_new_claims(self):
        self.recording = 'off'; retained = copy.deepcopy(self.base.ledger.rows[FIELD][1])
        with patch.object(service, 'make_write_evidence', side_effect=AssertionError('no evidence')):
            self.publish()
        self.assertEqual(self.base.ledger.rows[FIELD][0], retained)
        self.assertNotIn('provenance', self.base.ledger.rows[FIELD][1])
        self.assertEqual(self.base.ledger.schema, 'aurora_horizon_identity_v2')

    def test_unknown_origins_stay_unknown_and_v1_only_upgrades_on_recorded_addition(self):
        for recording in ('off', 'record'):
            self.setUp(); b = self.base; self.recording = recording
            for row in b.ledger.rows[FIELD]: row.pop('provenance')
            b.ledger.schema = IDENTITY_SCHEMA
            self.publish()
            self.assertNotIn('provenance', b.ledger.rows[FIELD][0])
            self.assertEqual(b.ledger.schema, IDENTITY_SCHEMA if recording == 'off' else 'aurora_horizon_identity_v2')

    def test_removal_only_does_not_allocate_ids_or_evidence(self):
        selection = self.choices(); selection['horizons']['immediate']['incoming'][0]['action'] = 'omit'
        with patch.object(service.uuid, 'uuid4', side_effect=AssertionError('no IDs')), \
             patch.object(service, 'make_write_evidence', side_effect=AssertionError('no timestamp')):
            result = self.publish(selection)
        self.assertEqual(self.base.stores[FIELD], ['independent manual plan'])
        self.assertEqual(result['horizons']['immediate']['new_ids'], [])

    def test_replay_of_successful_selection_is_stale(self):
        selection = self.choices(); digest = self.draft(selection)['draft_digest']
        self.publish(selection, digest); before = self.state()
        with self.assertRaisesRegex(ValueError, 'snapshot changed'): self.publish(selection, digest)
        self.assertEqual(self.state(), before)

    def test_stale_whole_state_and_policy_reject_before_identity_allocation(self):
        for change in ('source', 'metadata', 'epoch', 'cap', 'projection', 'omission', 'sync', 'recording', 'schema'):
            with self.subTest(change=change):
                self.setUp(); b = self.base; selection = self.choices(); digest = self.draft(selection)['draft_digest']; kw = {}
                if change == 'source': kw['source_version'] = 'sha256:'+'b'*64
                if change == 'metadata': b.ledger.rows[FIELD][1]['goal_uid'] = 'b'*32
                if change == 'epoch': b.ledger.epoch = 'c'*32
                if change == 'cap': b.projection['caps'][FIELD] += 1
                if change == 'projection': b.projection['candidates'][FIELD][0] += ' revised'
                if change == 'omission': b.projection['omitted_by_cap'][FIELD] = 3
                if change == 'sync': kw['effective_sync'] = 'preserve'
                if change == 'recording': kw['recording'] = 'off'
                if change == 'schema': b.ledger.schema = IDENTITY_SCHEMA
                before = self.state()
                with patch.object(service.uuid, 'uuid4', side_effect=AssertionError('must validate first')), self.assertRaises(ValueError):
                    self.publish(selection, digest, **kw)
                self.assertEqual(self.state(), before)

    def test_wrong_draft_or_tampered_choices_cannot_use_historical_digest(self):
        selection = self.choices(); digest = self.draft(selection)['draft_digest']; before = self.state()
        for supplied in ('', 'x'*64, True, '0'*64):
            with self.subTest(digest=supplied), self.assertRaises(ValueError): self.publish(selection, supplied)
        selection['horizons']['immediate']['incoming'][0]['action'] = 'omit'
        with self.assertRaisesRegex(ValueError, 'Full draft changed'): self.publish(selection, digest)
        self.assertEqual(self.state(), before)

    def test_unaligned_missing_or_aliased_stores_reject_without_repair(self):
        for change in ('unaligned', 'missing_ledger', 'alias', 'non_list'):
            self.setUp(); b = self.base; selection = self.choices(); digest = self.draft(selection)['draft_digest']
            if change == 'unaligned': b.stores[FIELD][0] += ' unobserved'
            if change == 'missing_ledger': b.ledger = None
            if change == 'alias': b.stores[HORIZON_FIELDS['long']] = b.stores[HORIZON_FIELDS['short']]
            if change == 'non_list': b.stores[FIELD] = tuple(b.stores[FIELD])
            before = copy.deepcopy(b.stores), b.ledger.export() if b.ledger else None
            with self.subTest(change=change), self.assertRaises(ValueError): self.publish(selection, digest)
            self.assertEqual((b.stores, b.ledger.export() if b.ledger else None), before)

    def test_empty_existing_ledger_can_publish(self):
        b = self.base; b.stores = {f: [] for f in HORIZON_FIELDS.values()}; b.ledger = HorizonIdentityLedger(b.stores)
        self.publish()
        self.assertEqual(b.stores[FIELD], ['new derived plan'])
        self.assertEqual(len(b.ledger.rows[FIELD]), 1)

    def test_collisions_include_removed_ids_and_have_bounded_failure(self):
        selection = self.choices(); digest = self.draft(selection)['draft_digest']; before = self.state()
        old_id = self.base.ledger.rows[FIELD][0]['entry_id']
        with patch.object(service.uuid, 'uuid4', return_value=SimpleNamespace(hex=old_id)) as generator:
            with self.assertRaisesRegex(ValueError, 'unique'): self.publish(selection, digest)
        self.assertEqual(generator.call_count, 16); self.assertEqual(self.state(), before)
        with patch.object(service.uuid, 'uuid4', side_effect=[SimpleNamespace(hex=old_id), SimpleNamespace(hex='d'*32)]):
            self.publish(selection, digest)
        self.assertEqual(self.base.ledger.rows[FIELD][-1]['entry_id'], 'd'*32)

    def test_new_ids_are_unique_across_selected_horizons(self):
        self.base.projection['candidates'][HORIZON_FIELDS['short']] = ['another']
        ids = [SimpleNamespace(hex=c*32) for c in ('d', 'd', 'e')]
        with patch.object(service.uuid, 'uuid4', side_effect=ids): self.publish(self.choices(('immediate', 'short')))
        self.assertEqual(self.base.ledger.rows[FIELD][-1]['entry_id'], 'd'*32)
        self.assertEqual(self.base.ledger.rows[HORIZON_FIELDS['short']][-1]['entry_id'], 'e'*32)

    def test_preparation_failures_have_no_effects(self):
        for target in ('make_write_evidence', '_fresh_id', 'updated_provenance'):
            self.setUp(); selection = self.choices(); digest = self.draft(selection)['draft_digest']; before = self.state()
            with patch.object(service, target, side_effect=RuntimeError('injected')), self.assertRaises(RuntimeError):
                self.publish(selection, digest)
            self.assertEqual(self.state(), before)

    def test_capacity_and_overlap_cannot_be_overridden_by_acknowledgement(self):
        for change in ('capacity', 'overlap'):
            self.setUp(); b = self.base
            if change == 'capacity': b.projection['caps'][FIELD] = 1
            else: b.projection['candidates'][FIELD] = [b.stores[FIELD][1]]
            selection = self.choices(); before = self.state()
            with patch.object(service.uuid, 'uuid4', side_effect=AssertionError('must validate first')), self.assertRaises(ValueError):
                self.publish(selection, '0'*64)
            self.assertEqual(self.state(), before)

    def test_invalid_prepared_evidence_rejects_before_commit(self):
        before = self.state()
        with patch.object(service, 'updated_provenance', return_value={'invented': 'unknown'}), self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.state(), before)

    def test_two_callers_with_same_snapshot_have_one_winner_under_shared_locks(self):
        selection = self.choices(); digest = self.draft(selection)['draft_digest']
        settings_lock, goal_lock = threading.RLock(), threading.RLock()
        start = threading.Barrier(3); outcomes = []
        def contender():
            start.wait(timeout=3)
            with settings_lock, goal_lock:
                try: outcomes.append(('published', self.publish(selection, digest)['changed']))
                except ValueError as exc: outcomes.append(('rejected', str(exc)))
        threads = [threading.Thread(target=contender) for _ in range(2)]
        for thread in threads: thread.start()
        start.wait(timeout=3)
        for thread in threads: thread.join(timeout=3)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sorted(result[0] for result in outcomes), ['published', 'rejected'])
        self.assertIn('snapshot changed', next(result[1] for result in outcomes if result[0] == 'rejected'))
        self.assertEqual(self.base.stores[FIELD], ['independent manual plan', 'new derived plan'])

    def test_each_cancellation_checkpoint_publishes_nothing(self):
        calls = []
        self.publish(check_cancel=lambda: calls.append(True))
        for stop_at in range(1, len(calls)+1):
            self.setUp(); before = self.state(); seen = []
            def cancel():
                seen.append(True)
                if len(seen) == stop_at: raise InterruptedError('cancel')
            with self.subTest(checkpoint=stop_at), self.assertRaises(InterruptedError): self.publish(check_cancel=cancel)
            self.assertEqual(self.state(), before)

    def test_late_metadata_change_is_not_overwritten(self):
        b = self.base; seen = []
        def cancel_check():
            seen.append(True)
            if len(seen) == 6: b.ledger.rows[FIELD][1]['revision'] += 1
        old_text = copy.deepcopy(b.stores)
        with self.assertRaisesRegex(ValueError, 'during preparation'): self.publish(check_cancel=cancel_check)
        self.assertEqual(b.stores, old_text); self.assertEqual(b.ledger.rows[FIELD][1]['revision'], 2)

    def test_multilist_commit_failure_restores_originals_and_aliases(self):
        b = self.base; b.projection['candidates'][HORIZON_FIELDS['short']] = ['second horizon']
        selection = self.choices(('immediate', 'short')); before = self.state(); aliases = dict(b.stores); rows = b.ledger.rows
        calls = []
        def fail_second(target, values):
            target[:] = values; calls.append(True)
            if len(calls) == 2: raise RuntimeError('injected commit failure after second write')
        with patch.object(service, '_write_list', side_effect=fail_second), self.assertRaises(RuntimeError):
            self.publish(selection)
        self.assertEqual(self.state(), before); self.assertIs(b.ledger.rows, rows)
        for field in aliases: self.assertIs(aliases[field], b.stores[field])

    def test_rollback_failure_reports_uncertain_not_retryable_success(self):
        b = self.base
        def break_storage(target, values):
            target[:] = values
            b.stores[FIELD] = ()  # Simulate catastrophic inability to restore storage.
            raise RuntimeError('storage failure')
        with patch.object(service, '_write_list', side_effect=break_storage):
            with self.assertRaisesRegex(service.HorizonPublicationUncertain, 'do not retry'): self.publish()

    def test_save_load_roundtrip_preserves_rows_but_invalidates_old_selection(self):
        b = self.base; self.publish(); selection = self.choices(noop=True); digest = self.draft(selection)['draft_digest']
        exported = b.ledger.export(); old_epoch = b.ledger.epoch
        with tempfile.TemporaryDirectory(prefix='aurora-horizon-publication-') as directory:
            path = Path(directory)/'tasks.json'
            receipt = codec.write_document(path, dict(b.stores, goals_list=[], horizon_identity=exported))
            state, _, _ = codec.read_document(path)
            b.stores = {f: state[f] for f in HORIZON_FIELDS.values()}
            b.ledger = HorizonIdentityLedger(b.stores, state['horizon_identity'])
        self.assertEqual(receipt['document_schema'], codec.PROVENANCE_TASK_SCHEMA)
        self.assertEqual(b.ledger.export(), exported); self.assertNotEqual(b.ledger.epoch, old_epoch)
        before = self.state()
        with self.assertRaisesRegex(ValueError, 'snapshot changed'): self.publish(selection, digest)
        self.assertEqual(self.state(), before)


if __name__ == '__main__':
    unittest.main()
