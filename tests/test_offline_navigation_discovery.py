import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from offline_navigation_discovery import (
    Fixture, cases, compare, explicit_body_fallback, literal_match, score_discovery, stale_probe,
)


class DiscoveryExperimentTests(unittest.TestCase):
    def fixture(self, name, domain='workspace', order='forward'):
        temp = tempfile.TemporaryDirectory(prefix='aurora-discovery-unit-')
        self.addCleanup(temp.cleanup)
        case = next(copy.deepcopy(c) for c in cases() if c['name'] == name)
        return Fixture(Path(temp.name), domain, case, order)

    def test_scoring_does_not_credit_unexposed_or_unverified_evidence(self):
        result = score_discovery(['a', 'b'], ['a', 'b', 'c'], ['a', 'c'], ['a'])
        self.assertTrue(result['exposure_complete'])
        self.assertFalse(result['discovery_complete'])
        self.assertFalse(result['verified_complete'])
        self.assertEqual(result['false_candidates'], 1)
        for args in (([], [], [], []), (['a'], [], ['a'], []), (['a'], ['a'], [], ['a'])):
            with self.assertRaises(ValueError): score_discovery(*args)

    def test_selector_cannot_see_body_gold_or_diagnostic_fields(self):
        row = dict(title='Notes', description='Routine', keywords=[], text='secret',
                   required=['secret'], diagnostics='secret')
        self.assertFalse(literal_match(row, 'secret'))
        self.assertTrue(literal_match(dict(title='WayFinding', keywords=['Route']), 'wayfinding route'))

    def test_card_shortening_can_miss_what_legacy_search_finds(self):
        for domain in ('workspace', 'archive'):
            with self.subTest(domain=domain):
                fixture = self.fixture('description_tail', domain)
                self.assertTrue(compare(fixture, 'legacy_search')['verified_complete'])
                self.assertFalse(compare(fixture, 'cards_default')['discovery_complete'])
                self.assertTrue(compare(fixture, 'cards_full_metadata')['verified_complete'])
                self.assertTrue(compare(fixture, 'search_then_cards')['verified_complete'])

    def test_weak_metadata_requires_explicit_body_fallback(self):
        fixture = self.fixture('weak_metadata')
        for strategy in ('manual_metadata', 'legacy_search', 'cards_default', 'cards_full_metadata', 'search_then_cards'):
            row = compare(fixture, strategy)
            self.assertFalse(row['discovery_complete'])
            self.assertEqual(row['body_read_attempts'], 0)
        fallback = explicit_body_fallback(fixture)
        self.assertEqual(fallback['attempts'], 6)
        self.assertEqual(fallback['verified_required'], 1)

    def test_missing_original_is_discovery_without_verification(self):
        for domain in ('workspace', 'archive'):
            with self.subTest(domain=domain):
                row = compare(self.fixture('missing_body', domain), 'legacy_search')
                self.assertTrue(row['discovery_complete'])
                self.assertFalse(row['verified_complete'])
                self.assertEqual(len(row['verification_errors']), 1)

    def test_scope_omission_is_not_budget_omission(self):
        row = compare(self.fixture('outside_selection'), 'cards_full_metadata')
        self.assertEqual(row['unselected_required'], ['item-3'])
        self.assertEqual(row['omitted_required'], [])
        self.assertFalse(row['discovery_complete'])

    def test_small_header_and_ambiguous_metadata_do_not_look_successful(self):
        row = compare(self.fixture('header_exceeds_budget'), 'search_then_cards')
        self.assertEqual(row['preview_status'], 'budget_too_small')
        self.assertTrue(row['exposure_complete'])  # search receipt already exposed the handle
        self.assertFalse(row['discovery_complete'])  # final card stage deliberately has no fallback
        self.assertEqual(row['costs'][1]['characters'], 0)
        row = compare(self.fixture('similar_titles'), 'legacy_search')
        self.assertEqual(row['false_candidates'], 5)
        self.assertEqual(row['body_read_attempts'], 6)

    def test_stale_rejection_and_comparison_preserve_bytes(self):
        for domain in ('workspace', 'archive'):
            with self.subTest(domain=domain):
                fixture = self.fixture('long_roadmap', domain)
                before = fixture.fingerprint()
                compare(fixture, 'search_then_cards')
                self.assertEqual(fixture.fingerprint(), before)
                self.assertTrue(stale_probe(fixture)['rejected'])

    def test_follow_uses_returned_handle_not_hidden_gold_metadata(self):
        for domain in ('workspace', 'archive'):
            with self.subTest(domain=domain):
                fixture = self.fixture('long_roadmap', domain)
                handle = json.loads(fixture.preview()['text'])['cards'][0]['handle']
                handle['declared_digest'] = '0'*64
                with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                    fixture.follow(handle)
                handle = fixture.metadata()[0]['handle']
                if domain == 'archive':
                    handle['start_seq'] += 1
                    with self.assertRaisesRegex(ValueError, 'range mismatch'): fixture.follow(handle)


if __name__ == '__main__': unittest.main()
