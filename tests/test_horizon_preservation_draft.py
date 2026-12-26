"""Explicit frozen draft selections, retained identities, coverage and no writes."""
import copy
import unittest
from unittest.mock import patch

from aurora_horizon_draft import (SELECTION_SCHEMA, MAX_DRAFT_BYTES,
    build_horizon_preservation_draft, validate_preservation_selection)
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger
from aurora_horizon_provenance import make_write_evidence, updated_provenance
import test_horizon_preservation_review as review_fixture

FIELD, SOURCE = review_fixture.FIELD, review_fixture.SOURCE


class PreservationDraftTests(unittest.TestCase):
    def setUp(self):
        self.base = review_fixture.PreservationReviewTests(); self.base.setUp()

    def selection(self, horizons=('immediate',)):
        b = self.base; preview = b.preview()
        return {'schema_version': SELECTION_SCHEMA, 'snapshot_version': preview['snapshot_version'],
            'horizons': {h: {'current': [{'entry_id': row['entry_id'], 'entry_version': b.ledger.version(row),
                'action': 'retain' if i else 'remove'} for i, row in enumerate(b.ledger.rows[HORIZON_FIELDS[h]])],
                'incoming': [{'index': i, 'action': 'include'} for i in range(len(b.projection['candidates'][HORIZON_FIELDS[h]]))],
                'acknowledge': preview['preservation_review']['horizons'][h]['reasons']} for h in horizons}}

    def draft(self, selection=None, **kwargs):
        b = self.base
        return build_horizon_preservation_draft(b.stores, b.ledger, b.projection, kwargs.pop('source_version', SOURCE),
            selection if selection is not None else self.selection(), effective_sync=kwargs.pop('effective_sync', 'legacy'),
            recording=kwargs.pop('recording', 'record'), **kwargs)

    def snapshot(self):
        b = self.base
        return copy.deepcopy(b.stores), b.ledger.export() if b.ledger else None, copy.deepcopy(b.projection)

    def test_retained_metadata_survives_and_incoming_does_not_reuse_identity(self):
        b = self.base; before = self.snapshot(); draft = self.draft()
        rows = draft['horizons']['immediate']['entries']
        self.assertEqual(rows[0]['entry'], b.ledger.rows[FIELD][1])
        self.assertEqual(rows[0]['entry_version'], b.ledger.version(b.ledger.rows[FIELD][1]))
        self.assertIsNone(rows[1]['entry']); self.assertEqual(rows[1]['candidate_index'], 0)
        self.assertTrue(draft['read_only']); self.assertFalse(draft['apply_supported'])
        self.assertEqual(self.snapshot(), before)

    def test_all_omissions_and_caps_are_explicit(self):
        self.base.projection['omitted_by_cap'][FIELD] = 4
        selection = self.selection(); selection['horizons']['immediate']['incoming'][0]['action'] = 'omit'
        draft = self.draft(selection)
        self.assertEqual(draft['horizons']['immediate']['counts'], dict(current=2, retained=1, removed=1,
            incoming=1, included=0, omitted=1, projection_omitted_by_cap=4, cap=10))
        self.assertEqual(draft['selection']['horizons']['immediate']['incoming'], [{'index': 0, 'action': 'omit'}])

    def test_full_text_is_used_instead_of_truncated_preview(self):
        text = 'full text '*180
        self.base.stores[FIELD][1] = text; self.base.ledger.rows[FIELD][1]['text'] = text
        self.base.projection['candidates'][FIELD] = [text+' extra']
        draft = self.draft(); rows = draft['horizons']['immediate']['entries']
        self.assertEqual(rows[0]['entry']['text'], text); self.assertEqual(rows[1]['text'], text+' extra')

    def test_unknown_writer_keeps_unknown_metadata(self):
        self.base.ledger.rows[FIELD][1].pop('provenance')
        self.assertNotIn('provenance', self.draft()['horizons']['immediate']['entries'][0]['entry'])

    def test_missing_or_out_of_sync_identity_is_not_repaired(self):
        b = self.base; selection = self.selection(); b.stores[FIELD][1] = 'direct write'
        before = b.ledger.export()
        with self.assertRaises(ValueError): self.draft(selection)
        self.assertEqual(b.ledger.export(), before)
        b.ledger = None
        with self.assertRaises(ValueError): self.draft(selection)

    def test_empty_current_store_can_draft_without_creating_a_ledger(self):
        b = self.base; b.stores = {f: [] for f in HORIZON_FIELDS.values()}; b.ledger = None
        selection = {'schema_version': SELECTION_SCHEMA, 'snapshot_version': b.preview()['snapshot_version'],
            'horizons': {'immediate': {'current': [], 'incoming': [{'index': 0, 'action': 'include'}], 'acknowledge': []}}}
        with patch('aurora_horizon_identity.uuid.uuid4', side_effect=AssertionError('no IDs')):
            rows = self.draft(selection)['horizons']['immediate']['entries']
        self.assertIsNone(rows[0]['entry']); self.assertIsNone(b.ledger)

    def test_snapshot_changes_in_source_memory_epoch_caps_and_policy_reject(self):
        for change in ('source', 'memory', 'epoch', 'caps', 'sync', 'recording'):
            self.setUp(); b = self.base; selection = self.selection(); kwargs = {}
            if change == 'source': kwargs['source_version'] = 'sha256:'+'b'*64
            if change == 'memory': b.ledger.rows[FIELD][1]['revision'] += 1
            if change == 'epoch': b.ledger.epoch = 'f'*32
            if change == 'caps': b.projection['caps'][FIELD] += 1
            if change == 'sync': kwargs['effective_sync'] = 'preserve'
            if change == 'recording': kwargs['recording'] = 'off'
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'snapshot changed'):
                self.draft(selection, **kwargs)

    def test_stale_entry_version_rejects_even_with_correct_snapshot(self):
        selection = self.selection(); selection['horizons']['immediate']['current'][0]['entry_version'] = 'f'*64
        with self.assertRaisesRegex(ValueError, 'entry changed'): self.draft(selection)

    def test_complete_coverage_is_required_no_implicit_omissions(self):
        for group in ('current', 'incoming'):
            selection = self.selection(); selection['horizons']['immediate'][group].pop()
            with self.subTest(group=group), self.assertRaisesRegex(ValueError, 'Every current entry'):
                self.draft(selection)

    def test_foreign_entry_and_out_of_range_incoming_reject(self):
        selection = self.selection(); selection['horizons']['immediate']['current'][0]['entry_id'] = 'f'*32
        with self.assertRaises(ValueError): self.draft(selection)
        selection = self.selection(); selection['horizons']['immediate']['incoming'][0]['index'] = 12
        with self.assertRaises(ValueError): self.draft(selection)

    def test_explicit_correction_requires_ack_and_preserves_exact_metadata(self):
        b = self.base; row = b.ledger.rows[FIELD][0]
        row['provenance'] = updated_provenance(row['provenance'], make_write_evidence('explicit', 'edit'), content_changed=True)
        selection = self.selection(); choices = selection['horizons']['immediate']
        reasons = choices['acknowledge']; choices['acknowledge'] = []
        with self.assertRaisesRegex(ValueError, 'Acknowledge exactly'): self.draft(selection)
        choices['acknowledge'] = reasons; choices['current'][0]['action'] = 'retain'; choices['incoming'][0]['action'] = 'omit'
        self.assertEqual(self.draft(selection)['horizons']['immediate']['entries'][0]['entry'], row)

    def test_goal_link_is_retained_when_explicitly_selected(self):
        row = self.base.ledger.rows[FIELD][0]; row['goal_uid'] = 'f'*32
        selection = self.selection(); selection['horizons']['immediate']['current'][0]['action'] = 'retain'
        self.assertIn('linked_derived_entries', selection['horizons']['immediate']['acknowledge'])
        self.assertEqual(self.draft(selection)['horizons']['immediate']['entries'][0]['entry']['goal_uid'], 'f'*32)

    def test_ack_does_not_override_capacity(self):
        self.base.projection['caps'][FIELD] = 1
        selection = self.selection(); self.assertIn('cap_overflow', selection['horizons']['immediate']['acknowledge'])
        with self.assertRaisesRegex(ValueError, 'exceeds the cap'): self.draft(selection)
        selection['horizons']['immediate']['incoming'][0]['action'] = 'omit'
        self.assertEqual(len(self.draft(selection)['horizons']['immediate']['entries']), 1)

    def test_ack_does_not_authorize_silent_deduplication(self):
        self.base.projection['candidates'][FIELD] = [self.base.stores[FIELD][1]]
        selection = self.selection(); self.assertIn('equal_text_overlap', selection['horizons']['immediate']['acknowledge'])
        with self.assertRaisesRegex(ValueError, 'overlaps'): self.draft(selection)
        selection['horizons']['immediate']['current'][1]['action'] = 'remove'
        row = self.draft(selection)['horizons']['immediate']['entries'][0]
        self.assertEqual(row['kind'], 'incoming'); self.assertIsNone(row['entry'])

    def test_retained_existing_duplicates_are_not_silently_removed(self):
        b = self.base; b.stores[FIELD][1] = b.stores[FIELD][0]; b.ledger.rows[FIELD][1]['text'] = b.stores[FIELD][0]
        selection = self.selection(); selection['horizons']['immediate']['current'][0]['action'] = 'retain'
        draft = self.draft(selection)
        self.assertEqual(draft['horizons']['immediate']['counts']['retained'], 2)
        self.assertNotEqual(*[r['entry']['entry_id'] for r in draft['horizons']['immediate']['entries'][:2]])

    def test_incoming_duplicate_selection_rejects_without_truncation(self):
        self.base.projection['candidates'][FIELD] *= 2
        with self.assertRaisesRegex(ValueError, 'overlaps'): self.draft()

    def test_order_and_digest_are_canonical_not_manifest_order(self):
        selection = self.selection(); first = self.draft(selection)
        selection['horizons']['immediate']['current'].reverse()
        self.assertEqual(self.draft(selection), first)
        selection['horizons']['immediate']['current'][0]['action'] = 'remove'
        self.assertNotEqual(self.draft(selection)['draft_digest'], first['draft_digest'])

    def test_invalid_selection_shapes_and_duplicate_choices_reject(self):
        for key, value in [('schema_version', 'other'), ('snapshot_version', 'bad'), ('horizons', {}), ('horizons', {'bogus': {}})]:
            s = self.selection(); s[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError): validate_preservation_selection(s)
        for group in ('current', 'incoming'):
            s = self.selection(); s['horizons']['immediate'][group] *= 2
            with self.assertRaises(ValueError): validate_preservation_selection(s)
        s = self.selection(); s['horizons']['immediate']['incoming'][0]['index'] = True
        with self.assertRaises(ValueError): validate_preservation_selection(s)
        s = self.selection(); s['horizons']['immediate']['acknowledge'] = ['fabricated']
        with self.assertRaises(ValueError): validate_preservation_selection(s)
        for group in ('current', 'incoming'):
            s = self.selection(); s['horizons']['immediate'][group][0]['action'] = 'guess'
            with self.assertRaises(ValueError): validate_preservation_selection(s)
        s = self.selection(); s['horizons']['immediate']['acknowledge'] = ['cap_overflow']
        with self.assertRaisesRegex(ValueError, 'Acknowledge exactly'): self.draft(s)

    def test_missing_source_version_rejects_without_mutation(self):
        before = self.snapshot()
        with self.assertRaises(ValueError): self.draft(source_version=None)
        self.assertEqual(self.snapshot(), before)

    def test_large_scope_rejects_partial_selection_but_narrow_scope_works(self):
        b = self.base; b.stores[FIELD] = ['row '+str(i) for i in range(201)]
        short = HORIZON_FIELDS['short']; b.stores[short] = ['short']
        b.ledger = HorizonIdentityLedger(b.stores)
        selection = self.selection(); selection['horizons']['immediate']['current'] = selection['horizons']['immediate']['current'][:1]
        with self.assertRaisesRegex(ValueError, '200 rows'): self.draft(selection)
        short_selection = self.selection(('short',)); short_selection['horizons']['short']['current'][0]['action'] = 'retain'
        self.assertEqual(self.draft(short_selection)['horizons']['short']['counts']['retained'], 1)

    def test_full_text_budget_rejects_instead_of_truncating(self):
        self.base.projection['candidates'][FIELD] = ['x'*MAX_DRAFT_BYTES]
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, '256 KiB'): self.draft()
        self.assertEqual(self.snapshot(), before)

    def test_cancellation_at_each_boundary_has_no_side_effects(self):
        selection = self.selection(); before = self.snapshot()
        with self.assertRaises(ValueError): self.draft(selection, check_cancel=False)
        for fail_at in (1, 2, 3):
            calls = []
            def cancel():
                calls.append(True)
                if len(calls) == fail_at: raise InterruptedError('cancel draft')
            with self.subTest(fail_at=fail_at), self.assertRaises(InterruptedError): self.draft(selection, check_cancel=cancel)
            self.assertEqual(self.snapshot(), before)

    def test_no_allocation_and_returned_mutations_do_not_change_inputs(self):
        selection = self.selection(); saved = copy.deepcopy(selection); before = self.snapshot()
        with patch('aurora_horizon_identity.uuid.uuid4', side_effect=AssertionError('no IDs')):
            draft = self.draft(selection)
        draft['horizons']['immediate']['entries'][0]['entry']['text'] = 'local edit'
        draft['selection']['horizons']['immediate']['current'][0]['action'] = 'retain'
        self.assertEqual(self.snapshot(), before); self.assertEqual(selection, saved)


if __name__ == '__main__': unittest.main()
