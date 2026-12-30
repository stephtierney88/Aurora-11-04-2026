"""G2 migration baseline: real current projection/writers/codecs, no runtime import.

These cases qualify the four-store boundary; they do not implement fuller horizons.
"""
import ast
import copy
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import re
import tempfile
import threading
from types import SimpleNamespace
import unittest

import aurora_goal_store as codec
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, parse_identity_arguments
from aurora_horizon_provenance import make_write_evidence
from aurora_horizon_publication import publish_horizon_append, horizon_append_snapshot_version


SOURCE = Path(__file__).resolve().parents[1] / 'aurora2.py'
TREE = ast.parse(SOURCE.read_text(encoding='utf-8-sig'))
FUNCTIONS = {node.name: node for node in TREE.body if isinstance(node, ast.FunctionDef)}
CONSTANTS = {node.targets[0].id: ast.literal_eval(node.value) for node in TREE.body
             if isinstance(node, ast.Assign) and len(node.targets) == 1
             and isinstance(node.targets[0], ast.Name)
             and node.targets[0].id in {'MAX_ROUTE_ITEMS', 'MAX_MID_TERM_ITEMS',
                                       'MAX_LONG_TERM_ITEMS', 'MAX_STATE_ITEMS_PER_SECTION'}}


class HorizonG2BaselineTests(unittest.TestCase):
    def setUp(self):
        self.stores = {field: [] for field in HORIZON_FIELDS.values()}
        self.state = SimpleNamespace(**self.stores, horizon_identity=None)
        self.hierarchy = [[{'description': f'level {level}', 'associated_goal': 'No goal'}]
                          for level in range(1, 7)]
        self.scope = s = dict(CONSTANTS, agent_state=self.state, HORIZON_FIELDS=HORIZON_FIELDS,
            HorizonIdentityLedger=HorizonIdentityLedger, copy=copy, hashlib=hashlib, json=json,
            re=re, nullcontext=nullcontext, GOAL_LOCK=threading.RLock(),
            SETTINGS_TRANSACTION_LOCK=threading.RLock(), HORIZON_SYNC='legacy',
            HORIZON_APPEND='preserve', HORIZON_PROVENANCE='record',
            hierarchical_tasks=self.hierarchy, make_write_evidence=make_write_evidence,
            current_history_actor=lambda: 'operator:synthetic307',
            COMMAND_WORK=SimpleNamespace(current=lambda: SimpleNamespace(check=lambda: None)),
            update_pinned_information=lambda: None,
            publish_horizon_append=publish_horizon_append,
            horizon_append_snapshot_version=horizon_append_snapshot_version)
        names = ['normalize_text_content', 'normalize_memory_item', 'dedupe_preserve_order',
                 'parse_memory_items', 'horizon_identity_state', 'publish_memory_store',
                 'replace_memory_store', 'publish_memory_append', 'append_memory_store',
                 'update_pinned_immediate_actions', 'update_pinned_short_term_actions',
                 'update_mid_term_context', 'update_long_term_context', '_limit_lines',
                 'summarize_hierarchical_action', 'build_horizon_projection',
                 'sync_action_horizons_from_hierarchical_tasks']
        exec(compile(ast.Module(body=[FUNCTIONS[name] for name in names], type_ignores=[]),
                     str(SOURCE), 'exec'), s)
        self.scope['sync_action_horizons_from_hierarchical_tasks']()
        self.goal = codec.Goal('Finish local task', id=1)
        self.goals = codec.encode_goals([self.goal], include_identity=True)

    def document(self):
        return copy.deepcopy(dict(self.stores, goals_list=self.goals,
            hierarchical_tasks=self.hierarchy, horizon_identity=self.state.horizon_identity.export()))

    def mixed(self):
        self.scope['update_pinned_immediate_actions']('manual action')
        ledger = self.state.horizon_identity
        short = ledger.inspect(self.goals, 'short')['entries'][0]
        ledger.link(short['entry_id'], short['version'], self.goal.uid, self.goals)
        short = ledger.inspect(self.goals, 'short')['entries'][0]
        ledger.edit(self.stores, short['entry_id'], short['version'], 'corrected derived plan',
                    evidence=make_write_evidence('explicit', 'edit', actor='operator:synthetic307'))
        self.scope['HORIZON_PROVENANCE'] = 'off'
        self.scope['update_mid_term_context']('unattributed import')
        self.scope['HORIZON_PROVENANCE'] = 'record'
        return ledger

    def test_deeper_hierarchy_is_saved_even_when_long_projection_deduplicates_and_caps(self):
        self.hierarchy[4] = [{'description': 'level 4'}] + [
            {'description': f'extra {i}'} for i in range(12)]
        before = copy.deepcopy(self.hierarchy)
        projection = self.scope['build_horizon_projection'](self.hierarchy)
        long = HORIZON_FIELDS['long']
        self.assertEqual(projection['candidates'][long][0], 'level 4')
        self.assertEqual(len(projection['candidates'][long]), 10)
        self.assertEqual(projection['omitted_by_cap'][long], 4)
        self.assertEqual(self.hierarchy, before)
        with tempfile.TemporaryDirectory(prefix='aurora-g2-307-') as tmp:
            path = Path(tmp) / 'hierarchy.json'
            codec.write_document(path, self.document())
            loaded, _, _ = codec.read_document(path)
        self.assertEqual(loaded['hierarchical_tasks'], before)
        self.assertNotIn('entry_id', loaded['hierarchical_tasks'][4][0])

    def test_mixed_sources_correction_link_and_unknown_survive_versioned_roundtrip(self):
        ledger = self.mixed()
        rows = ledger.inspect(self.goals)['entries']
        self.assertEqual(rows[0]['provenance']['origin']['kind'], 'explicit')
        self.assertEqual(rows[1]['provenance']['origin']['kind'], 'hierarchy')
        self.assertEqual(rows[1]['provenance']['last_content_write']['kind'], 'explicit')
        self.assertNotIn('provenance', rows[2])
        before = self.document()
        with tempfile.TemporaryDirectory(prefix='aurora-g2-307-') as tmp:
            path = Path(tmp) / 'mixed.json'
            receipt = codec.write_document(path, before)
            loaded, _, _ = codec.read_document(path)
        self.assertEqual(receipt['document_schema'], codec.PROVENANCE_TASK_SCHEMA)
        restored = HorizonIdentityLedger(loaded, loaded['horizon_identity'])
        self.assertEqual(restored.export(), ledger.export())
        self.assertEqual(loaded['hierarchical_tasks'], before['hierarchical_tasks'])
        short = restored.inspect(self.goals, 'short')['entries'][0]
        self.assertEqual(short['goal_uid'], self.goal.uid)
        self.assertEqual(short['entry_id'], rows[1]['entry_id'])
        self.assertNotEqual(short['version'], rows[1]['version'])
        with self.assertRaisesRegex(ValueError, 'reloaded'):
            restored.edit(loaded, rows[1]['entry_id'], rows[1]['version'], 'stale edit')

    def test_replacement_cap_is_not_a_storage_or_append_or_file_cap(self):
        field = HORIZON_FIELDS['immediate']
        items = [f'plan {i}' for i in range(12)]
        self.scope['update_pinned_immediate_actions'](items)
        self.assertEqual(self.stores[field], items[:8])
        self.scope['append_memory_store'](self.stores[field], items[8:])
        ledger = self.state.horizon_identity
        before = ledger.export()
        self.assertEqual(self.stores[field], items)
        self.assertEqual(self.scope['_limit_lines'](self.stores[field]), items[:5])
        self.assertEqual(ledger.export(), before)
        self.assertEqual(ledger.inspect(self.goals, 'immediate', limit=200)['total'], 12)
        with tempfile.TemporaryDirectory(prefix='aurora-g2-307-') as tmp:
            path = Path(tmp) / 'uncapped.json'
            codec.write_document(path, self.document())
            loaded, _, _ = codec.read_document(path)
        self.assertEqual(loaded[field], items)

    def test_preserve_is_global_freeze_not_a_per_entry_derived_refresh(self):
        ledger = self.mixed()
        before = self.document()
        self.scope['HORIZON_SYNC'] = 'preserve'
        self.scope['sync_action_horizons_from_hierarchical_tasks'](source=[[{'description': 'new'}]])
        self.assertEqual(self.document(), before)
        self.assertIs(self.state.horizon_identity, ledger)

    def test_legacy_export_discloses_identity_loss_preserves_deep_source_and_original(self):
        self.mixed()
        before = self.document()
        with tempfile.TemporaryDirectory(prefix='aurora-g2-307-') as tmp:
            path = Path(tmp) / 'legacy.json'
            receipt = codec.write_document(path, before, format='legacy')
            loaded, _, kind = codec.read_document(path)
        self.assertTrue(receipt['identity_omitted'])
        self.assertTrue(receipt['provenance_omitted'])
        self.assertEqual(kind, 'legacy')
        self.assertNotIn('horizon_identity', loaded)
        self.assertEqual(loaded['hierarchical_tasks'], self.hierarchy)
        self.assertEqual(self.document(), before)

    def test_current_codec_rejects_extension_without_overwriting_original(self):
        before = self.document()
        with tempfile.TemporaryDirectory(prefix='aurora-g2-307-') as tmp:
            path = Path(tmp) / 'current.json'
            codec.write_document(path, before)
            raw = path.read_bytes()
            for field in ['near_term_context', 'extra_long_term_context']:
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'Unsupported'):
                    codec.write_document(path, dict(before, **{field: ['future']}))
                self.assertEqual(path.read_bytes(), raw)
        for alias in ['near', 'mid', 'extra-long', 'xlong']:
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                parse_identity_arguments('APPEND_HORIZON', [alias, 'future'])
        # Old files cannot establish whether an absent horizon was deliberately empty.
        missing = codec.validate_document({'goals_list': []})
        explicit_empty = codec.validate_document(dict(goals_list=[], **{f: [] for f in HORIZON_FIELDS.values()}))
        self.assertEqual(missing, explicit_empty)


if __name__ == '__main__':
    unittest.main()
