import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aurora_context_search import normalize_search, search_workspace, model_search_page
from aurora_summary_context import SummaryWorkspace, encode_command, parse_command


class ContextSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-context-search-')
        self.addCleanup(self.temp.cleanup)
        self.store = SummaryWorkspace(Path(self.temp.name) / 'context')

    def create(self, label, text='ordinary text', **kwargs):
        return self.store.create(text, label, **kwargs)

    def search(self, query, **kwargs):
        return search_workspace(self.store, dict(query=query, **kwargs))

    def test_empty_search_does_not_create_workspace(self):
        self.assertEqual(self.search('absent')['total_matches'], 0)
        self.assertFalse(self.store.root.exists())

    def test_metadata_finds_book_without_reading_body_or_mutating(self):
        item = self.create('Route notebook', 'BODY_ONLY_MARKER', description='Cerulean navigation', keywords=['pokemon'])
        before = self.store.snapshot()
        with patch.object(self.store, 'read', side_effect=AssertionError('unexpected body read')):
            result = self.search('POKEMON cerulean')
            self.assertEqual(result['hits'][0]['source_id'], item['id'])
            self.assertEqual(result['hits'][0]['matched_fields'], ['description', 'keywords'])
            self.assertEqual(result['coverage']['records_read'], 0)
            self.assertEqual(self.search('BODY_ONLY_MARKER')['total_matches'], 0)
        self.assertEqual(before, self.store.snapshot())
        self.assertEqual(self.store.attachments(), [])

    def test_selected_scope_does_not_escape_and_text_is_explicit(self):
        chosen = self.create('Selected', 'The hidden orchard is north.')
        self.create('Other', 'The hidden orchard is south.')
        result = self.search('hidden orchard', scope='selected', source_ids=[chosen['id']], fields='text', match='phrase')
        self.assertEqual(result['total_matches'], 1)
        self.assertIn('hidden orchard', result['hits'][0]['excerpt'])
        self.assertEqual(result['coverage']['records_read'], 1)

    def test_all_any_phrase_and_literal_punctuation(self):
        self.create('alpha beta', description='gamma')
        self.create('beta alpha', description='delta')
        self.assertEqual(self.search('alpha gamma')['total_matches'], 1)
        self.assertEqual(self.search('gamma delta', match='any')['total_matches'], 2)
        self.assertEqual(self.search('alpha beta', match='phrase')['total_matches'], 1)
        self.assertEqual(self.search('*')['total_matches'], 0)

    def test_project_excludes_inactive_history_but_workspace_includes(self):
        archived = self.create('needle archive', kind='history')
        self.assertEqual(self.search('needle')['total_matches'], 0)
        self.assertEqual(self.search('needle', scope='workspace')['total_matches'], 1)
        self.store.mutate(dict(op='attach', source_id=archived['id'], destination='pinned', expected_version=self.store.snapshot()['version']))
        self.assertEqual(self.search('needle')['total_matches'], 1)

    def test_tree_returns_breadcrumbs_and_unopened_external_pointer(self):
        leaf = self.create('Orchard guide')
        middle = self.create('Middle shelf', f"[Orchard book](aurora-context://{leaf['id']})")
        root = self.create('Library', f"[Middle](aurora-context://{middle['id']})\n![Orchard map](https://invalid.local/private.png)")
        result = self.search('orchard', scope='references', source_ids=[root['id']], depth=2)
        guide = next(hit for hit in result['hits'] if hit['source_id'] == leaf['id'])
        self.assertEqual(guide['breadcrumb'], [root['id'], middle['id'], leaf['id']])
        pointer = next(hit for hit in result['hits'] if hit.get('target', '').startswith('https:'))
        self.assertFalse(pointer['verified'])
        self.assertEqual(result['coverage']['records_read'], 3)
        shallow = self.search('orchard', scope='references', source_ids=[root['id']], depth=0)
        self.assertFalse(any(hit['source_id'] == leaf['id'] for hit in shallow['hits']))
        self.assertEqual(shallow['coverage']['depth_boundaries'], 1)

    def test_cycles_and_shared_children_are_read_once(self):
        first = self.create('One'); second = self.create('Two')
        original_read = self.store.read
        def cyclic(identity):
            record = original_read(identity)
            child = second['id'] if identity == first['id'] else first['id']
            record['references'] = dict(items=[dict(source_id=child, target='aurora-context://' + child, label='needle')], omitted=0)
            return record
        with patch.object(self.store, 'read', side_effect=cyclic) as reader:
            result = self.search('needle', scope='references', source_ids=[first['id'], second['id']], depth=3)
        self.assertEqual(reader.call_count, 2)
        self.assertEqual(result['coverage']['sources_considered'], 2)

    def test_missing_corrupt_and_truncated_references_report_partial(self):
        root = self.create('Library', '[missing](aurora-context://' + 'f' * 32 + ')\n' + '\n'.join(f'[link{i}](file{i})' for i in range(130)))
        result = self.search('missing', scope='references', source_ids=[root['id']])
        self.assertFalse(result['coverage']['complete'])
        self.assertEqual({issue['reason'] for issue in result['coverage']['issues']}, {'missing_reference', 'reference_inventory_truncated'})
        (self.store.root / (root['id'] + '.json')).write_text('{}')
        result = self.search('Library', fields='both')
        self.assertEqual(result['total_matches'], 1)  # Indexed metadata remains usable, body explicitly failed.
        self.assertFalse(result['coverage']['complete'])

    def test_budget_exhaustion_and_partial_pagination_are_explicit(self):
        self.create('First needle'); self.create('Second needle')
        with patch('aurora_context_search.MAX_READS', 1):
            result = self.search('needle', fields='both', limit=1)
            self.assertFalse(result['coverage']['complete'])
            self.assertIsNone(result['next_offset'])
            with self.assertRaisesRegex(ValueError, 'partial'):
                self.search('needle', fields='both', offset=1, expected_version=result['version'])
        with patch('aurora_context_search.MAX_BYTES', 1), patch.object(self.store, 'read', side_effect=AssertionError('budget failed')):
            self.assertEqual(self.search('needle', fields='text')['coverage']['records_read'], 0)

    def test_pages_are_stable_and_stale_version_refuses(self):
        for label in ('C needle', 'A needle', 'B needle'): self.create(label)
        page = self.search('needle', limit=1)
        next_page = self.search('needle', limit=1, offset=page['next_offset'], expected_version=page['version'])
        self.assertEqual(page['hits'][0]['label'], 'A needle')
        self.assertEqual(next_page['hits'][0]['label'], 'B needle')
        self.create('D needle')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.search('needle', offset=1, expected_version=page['version'])

    def test_cancellation_propagates_without_partial_success(self):
        self.create('needle')
        before = self.store.snapshot()
        calls = []
        def cancel():
            calls.append(1)
            if len(calls) == 3: raise RuntimeError('cancelled')
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            search_workspace(self.store, dict(query='needle', fields='text'), check=cancel)
        self.assertEqual(self.store.snapshot(), before)

    def test_strict_search_options_and_command_contract(self):
        invalid = [dict(query=''), dict(query='x', mystery=True), dict(query='x', scope='selected'),
                   dict(query='x', scope='project', source_ids=['a'*32]), dict(query='x', depth=1),
                   dict(query='x', fields='semantic'), dict(query='x', limit=True),
                   dict(query='x', offset=1), dict(query='x', scope='references', source_ids=['../bad']),
                   dict(query='x', scope='references', source_ids=['a'*32], depth=4)]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError): normalize_search(value)
        token = encode_command('CONTEXT_SOURCE', op='search', query='a "quoted" path\\note')
        self.assertEqual(parse_command('CONTEXT_SOURCE', [token.split('(',1)[1][:-1]])['query'], 'a "quoted" path\\note')

    def test_model_page_preserves_handles_and_continuation_under_unicode_load(self):
        for n in range(3):
            self.create(str(n)+'魚'*150, '魚'*1000, description='魚'*500, keywords=['魚'*40]*12)
        result=self.search('魚'*128, fields='both', limit=2)
        page=model_search_page(result)
        self.assertLess(len(json.dumps(page,ensure_ascii=True)), 4000)
        self.assertTrue(page['hits'])
        self.assertEqual(page['hits'][0]['source_id'],result['hits'][0]['source_id'])
        self.assertEqual(page['next_offset'],len(page['hits']))
        self.assertEqual(page['query_omitted_chars'],64)


if __name__ == '__main__': unittest.main()
