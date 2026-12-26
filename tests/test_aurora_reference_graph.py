import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from aurora_reference_graph import (build_reference_graph, normalize_graph, project_reference_tree,
                                    retained_text_characters, context_status_text)
from aurora_summary_context import SummaryWorkspace, encode_command, parse_command
from aurora_recording_gate import RecordingGate


class ReferenceGraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-reference-graph-')
        self.addCleanup(self.temp.cleanup)
        self.store = SummaryWorkspace(Path(self.temp.name) / 'context')

    def create(self, label, text='private body marker', **kwargs):
        return self.store.create(text, label, **kwargs)

    def graph(self, **options):
        return build_reference_graph(self.store, options)

    def test_empty_view_creates_no_workspace(self):
        self.assertEqual(self.graph()['nodes'], [])
        self.assertFalse(self.store.root.exists())

    def test_nested_links_share_authority_and_never_return_bodies(self):
        leaf = self.create('Guide', keywords=['route'])
        middle = self.create('Index', f"[Guide](aurora-context://{leaf['id']})")
        root = self.create('Library', f"[Index](aurora-context://{middle['id']})\n![map](https://invalid.local/map.png)")
        before = self.store.snapshot()
        graph = self.graph(source_ids=[root['id']], depth=2)
        self.assertTrue(graph['coverage']['complete'])
        self.assertEqual(graph['coverage']['records_read'], 3)
        self.assertEqual(len(graph['edges']), 3)
        self.assertNotIn('private body marker', json.dumps(graph))
        self.assertTrue(any(node['status'] == 'external; not opened' for node in graph['nodes']))
        self.assertEqual(self.store.snapshot(), before)
        self.assertEqual(self.store.attachments(), [])
        self.assertEqual(len(project_reference_tree(graph)['rows']), 4)

    def test_new_references_appear_without_separate_index_writes(self):
        first = self.create('First')
        old = self.graph()
        second = SummaryWorkspace(self.store.root).create(f"aurora-context://{first['id']}", 'Second')
        new = self.graph()
        self.assertNotEqual(old['version'], new['version'])
        self.assertTrue(any(edge['parent'] == second['id'] and edge['child'] == first['id'] for edge in new['edges']))
        with self.assertRaises(ValueError):self.graph(expected_version=old['version'])

    def test_original_links_are_typed_and_optional(self):
        original = self.create('Original')
        child = self.create('Sibling', original_id=original['id'])
        graph = self.graph(source_ids=[child['id']])
        self.assertEqual(graph['edges'][0]['relation'], 'derived_from')
        self.assertEqual(self.graph(source_ids=[child['id']], include_lineage=False)['edges'], [])

    def test_cycles_and_shared_nodes_expand_once(self):
        a, b = self.create('A'), self.create('B')
        real_read = self.store.read
        def read(identity):
            record = real_read(identity)
            other = b['id'] if identity == a['id'] else a['id']
            record['references'] = {'items':[dict(source_id=other, target='aurora-context://'+other, label='Peer')]}
            return record
        with patch.object(self.store, 'read', side_effect=read) as mocked:
            graph = self.graph(source_ids=[a['id'], b['id']], depth=8)
        self.assertEqual(mocked.call_count, 2)
        markers = [row['marker'] for row in project_reference_tree(graph)['rows']]
        self.assertIn('cycle', markers); self.assertIn('shared', markers)

    def test_missing_external_and_corrupt_targets_are_explicit(self):
        bad = self.create('Damaged')
        root = self.create('Root', f"aurora-context://{bad['id']}\naurora-context://{'f'*32}\n[x](C:/missing.txt)")
        path = self.store.root / (bad['id']+'.json')
        path.write_text('{}', encoding='utf-8')
        graph = self.graph(source_ids=[root['id']])
        statuses = {node['status'] for node in graph['nodes']}
        self.assertTrue({'missing','external; not opened','unreadable / unverified'} <= statuses)
        self.assertFalse(graph['coverage']['complete'])

    def test_depth_and_capacity_do_not_claim_whole_tree(self):
        leaf = self.create('Leaf')
        middle = self.create('Middle', f"aurora-context://{leaf['id']}")
        root = self.create('Root', f"aurora-context://{middle['id']}")
        graph = self.graph(source_ids=[root['id']], depth=0)
        self.assertEqual(graph['coverage']['records_read'], 1)
        self.assertEqual(graph['coverage']['depth_boundaries'], 1)
        self.assertFalse(next(n for n in graph['nodes'] if n['id']==middle['id'])['expanded'])
        limited = self.graph(source_ids=[root['id']], max_nodes=1)
        self.assertFalse(limited['coverage']['complete'])
        self.assertEqual(limited['coverage']['dropped_edges'], 1)
        self.assertTrue(project_reference_tree(self.graph(), max_rows=1)['truncated'])

    def test_read_and_edge_budgets_are_reported(self):
        leaf = self.create('Leaf')
        root = self.create('Root', f"[one](aurora-context://{leaf['id']})\n[two](https://invalid.local)")
        with patch('aurora_reference_graph.MAX_READS', 1):
            graph = self.graph(source_ids=[root['id']])
        self.assertFalse(graph['coverage']['complete'])
        self.assertEqual(graph['coverage']['records_read'], 1)
        limited = self.graph(source_ids=[root['id']], max_edges=1)
        self.assertEqual(len(limited['edges']), 1)
        self.assertEqual(limited['coverage']['dropped_edges'], 1)

    def test_bad_options_reject_before_io(self):
        for options in [dict(depth=True),dict(depth=9),dict(max_nodes=0),dict(include_lineage='yes'),
                        dict(source_ids=['oops']),dict(source_ids=[['bad']]),dict(unknown=True)]:
            with self.subTest(options=options), self.assertRaises(ValueError):self.graph(**options)
        self.assertFalse(self.store.root.exists())
        command=encode_command('CONTEXT_SOURCE',op='reference_tree',depth=2)
        self.assertEqual(parse_command('CONTEXT_SOURCE',[command.split('(',1)[1][:-1]])['depth'],2)

    def test_cancellation_and_storage_contention_do_not_mutate(self):
        self.create('Root')
        version = self.store.snapshot()['version']
        def cancel():raise RuntimeError('cancelled')
        with self.assertRaisesRegex(RuntimeError,'cancelled'):
            build_reference_graph(self.store, {}, check=cancel)
        with RecordingGate(self.store.root,exclusive=True), self.assertRaises(OSError):self.graph()
        self.assertEqual(self.store.snapshot()['version'],version)
        self.assertEqual(len(self.graph()['nodes']),1)

    def test_stats_skip_images_and_do_not_invent_compaction_progress(self):
        rows=[dict(content='abc'),dict(content=[dict(type='text',text='hello'),dict(type='image_url',image_url='X'*5000)]),
              dict(content=dict(type='image',text='X'*999)),dict(content='data:image/png;base64,AAAA')]
        self.assertEqual(retained_text_characters(rows),8)
        text=context_status_text(dict(context_workspace=dict(history_size=dict(text_chars=8,messages=4,protected_messages=1))))
        self.assertIn('~2 text tokens',text); self.assertIn('Model fill: unknown',text)
        self.assertIn('Auto-compaction: off',text)
        self.assertNotIn('%',text)
        self.assertIn('text size unknown',context_status_text({}))


if __name__ == '__main__':unittest.main()
