"""Conservative group-review gates; never imply task correspondence or mutation."""
import copy
import unittest
from unittest.mock import patch

from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger
from aurora_horizon_preview import build_horizon_refresh_preview, validate_preservation_review
from aurora_horizon_provenance import make_write_evidence, updated_provenance

FIELD = HORIZON_FIELDS['immediate']
SOURCE = 'sha256:'+'a'*64


class PreservationReviewTests(unittest.TestCase):
    def setUp(self):
        self.stores = {field: [] for field in HORIZON_FIELDS.values()}
        self.stores[FIELD] = ['old derived plan', 'independent manual plan']
        self.ledger = HorizonIdentityLedger(self.stores)
        derived = make_write_evidence('hierarchy', 'hierarchy_sync', source_id='hierarchical_tasks', source_version=SOURCE)
        explicit = make_write_evidence('explicit', 'replace')
        for row, event in zip(self.ledger.rows[FIELD], [derived, explicit]):
            row['provenance'] = updated_provenance(None, event, content_changed=True, created=True)
        self.ledger.schema = 'aurora_horizon_identity_v2'
        self.projection = {'candidates': {field: [] for field in self.stores},
                           'caps': {field: 10 for field in self.stores},
                           'omitted_by_cap': {field: 0 for field in self.stores}}
        self.projection['candidates'][FIELD] = ['new derived plan']

    def preview(self, **kw):
        return build_horizon_refresh_preview(self.stores, self.ledger, self.projection, SOURCE,
            effective_sync=kw.pop('effective_sync', 'legacy'), recording=kw.pop('recording', 'record'), **kw)

    def reasons(self):
        return self.preview()['preservation_review']['horizons']['immediate']['reasons']

    def test_clean_structure_never_claims_readiness_or_apply(self):
        result = self.preview(); review = result['preservation_review']
        self.assertFalse(review['apply_supported']); self.assertFalse(result['apply_supported'])
        self.assertEqual(review['horizons']['immediate'], dict(status='no_detected_structural_conflict', reasons=[], review_required=True))
        self.assertEqual(validate_preservation_review(review, HORIZON_FIELDS), review)
        self.assertNotIn('merged_entries', result)

    def test_unknown_writer_with_aligned_identity_is_retained_without_invention(self):
        row = self.ledger.rows[FIELD][1]; row.pop('provenance')
        result = self.preview(); current = result['entries'][1]
        self.assertEqual(current['classification'], 'unknown')
        self.assertEqual(current['entry_id'], row['entry_id'])
        self.assertEqual(current['proposal'], 'keep_candidate')
        self.assertNotIn('retained_identity_unavailable', self.reasons())

    def test_unaligned_or_missing_identity_requires_resolution_without_sync(self):
        self.stores[FIELD][1] = 'unobserved edit'; before = self.ledger.export()
        self.assertIn('retained_identity_unavailable', self.reasons())
        self.assertEqual(before, self.ledger.export())
        self.ledger = None
        self.assertIn('retained_identity_unavailable', self.reasons())

    def test_empty_store_needs_no_fabricated_identity(self):
        self.stores = {field: [] for field in HORIZON_FIELDS.values()}; self.ledger = None
        self.assertNotIn('retained_identity_unavailable', self.reasons())

    def test_unknown_source_or_version_is_not_a_confirmed_different_snapshot(self):
        row = self.ledger.rows[FIELD][0]
        for source, version in [(None, None), ('other_hierarchy', SOURCE), ('hierarchical_tasks', None)]:
            event = make_write_evidence('hierarchy', 'hierarchy_sync', source_id=source, source_version=version)
            row['provenance'] = updated_provenance(None, event, content_changed=True, created=True)
            with self.subTest(source=source, version=version):
                self.assertIn('derived_source_unconfirmed', self.reasons())
                self.assertEqual(self.preview()['entries'][0]['source_relation'], 'unknown')

    def test_known_new_source_version_does_not_infer_per_task_mapping(self):
        event = make_write_evidence('hierarchy', 'hierarchy_sync', source_id='hierarchical_tasks', source_version='sha256:'+'b'*64)
        self.ledger.rows[FIELD][0]['provenance'] = updated_provenance(None, event, content_changed=True, created=True)
        result = self.preview()
        self.assertEqual(result['entries'][0]['source_relation'], 'different_snapshot')
        self.assertNotIn('derived_source_unconfirmed', self.reasons())
        self.assertIsNone(result['entries'][-1]['entry_id'])

    def test_correction_requires_mapping_even_when_no_text_matches(self):
        row = self.ledger.rows[FIELD][0]
        row['provenance'] = updated_provenance(row['provenance'], make_write_evidence('explicit', 'edit'), content_changed=True)
        self.assertIn('explicit_correction_unmapped', self.reasons())
        self.assertNotIn('equal_text_overlap', self.reasons())

    def test_explicit_link_is_not_content_authorship_but_cannot_be_silently_lost(self):
        row = self.ledger.rows[FIELD][0]; row['goal_uid'] = 'f'*32
        row['provenance'] = updated_provenance(row['provenance'], make_write_evidence('explicit', 'link'), content_changed=False)
        self.assertEqual(self.preview()['entries'][0]['classification'], 'derived')
        self.assertIn('linked_derived_entries', self.reasons())

    def test_overlap_and_overflow_are_independent_no_silent_deduplication(self):
        self.projection['candidates'][FIELD] = [self.stores[FIELD][1]]
        self.projection['caps'][FIELD] = 1
        reasons = self.reasons()
        self.assertIn('equal_text_overlap', reasons); self.assertIn('cap_overflow', reasons)
        summary = self.preview()['summaries']['immediate']
        self.assertEqual(summary['combined_before_overlap_resolution'], 2)
        self.assertEqual(summary['equal_text_overlap_pairs'], 1)

    def test_truncated_equal_prefix_is_not_full_text_overlap(self):
        text = 'x'*1000
        self.stores[FIELD][1] = text+'a'; self.ledger.rows[FIELD][1]['text'] = text+'a'
        self.projection['candidates'][FIELD] = [text+'b']
        self.assertNotIn('equal_text_overlap', self.reasons())

    def test_capped_and_empty_incoming_are_distinct_coverage_decisions(self):
        self.projection['candidates'][FIELD] = []
        self.projection['omitted_by_cap'][FIELD] = 3
        reasons = self.reasons()
        self.assertIn('incoming_cap_omissions', reasons); self.assertIn('empty_incoming_group', reasons)
        self.assertNotIn('completed', self.preview()['preservation_review'])

    def test_review_covers_full_selected_horizon_not_only_visible_page(self):
        self.projection['caps'][FIELD] = 1
        all_rows = self.preview()
        paged = self.preview(offset=99, limit=1)
        self.assertEqual(paged['entries'], [])
        self.assertEqual(all_rows['preservation_review'], paged['preservation_review'])
        one = self.preview(view='immediate')
        self.assertEqual(set(one['preservation_review']['horizons']), {'immediate'})

    def test_policy_does_not_write_or_allocate_and_old_modes_keep_results(self):
        before = copy.deepcopy(self.stores), self.ledger.export(), copy.deepcopy(self.projection)
        with patch('aurora_horizon_identity.uuid.uuid4', side_effect=AssertionError('no new IDs')):
            legacy = self.preview(recording='off')
            preserve = self.preview(effective_sync='preserve')
        self.assertEqual((self.stores, self.ledger.export(), self.projection), before)
        self.assertEqual(legacy['preservation_review'], preserve['preservation_review'])
        self.assertEqual(legacy['summaries']['immediate']['effective_result_count'], 1)
        self.assertEqual(preserve['summaries']['immediate']['effective_result_count'], 2)


if __name__ == '__main__': unittest.main()
