"""Known-write service evidence, unknown legacy origins and task-file compatibility."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_horizon_identity import HorizonIdentityLedger, HORIZON_FIELDS, IDENTITY_SCHEMA, PROVENANCE_IDENTITY_SCHEMA
from aurora_horizon_provenance import make_write_evidence, validate_provenance, validate_write_evidence
import aurora_goal_store as codec


class HorizonProvenanceCodecTests(unittest.TestCase):
    def setUp(self):
        self.stores = {field: [] for field in HORIZON_FIELDS.values()}
        self.field = HORIZON_FIELDS['immediate']
        self.other = HORIZON_FIELDS['short']
        self.ledger = HorizonIdentityLedger(self.stores)

    def event(self, operation='replace', **kw):
        return make_write_evidence('hierarchy' if operation == 'hierarchy_sync' else 'explicit', operation,
                                   actor='fixture-operator', recorded_at='2026-11-11T12:00:00+00:00', **kw)

    def first(self):
        return self.ledger.inspect([])['entries'][0]

    def seed(self, operation='replace'):
        self.stores[self.field][:] = ['Reach town', 'Find map']
        self.ledger.sync(self.stores, evidence_by_field={self.field: self.event(operation)})
        return self.first()

    def state(self):
        return dict(self.stores, goals_list=[], horizon_identity=self.ledger.export())

    def test_default_calls_keep_old_row_and_schema_shape(self):
        self.stores[self.field][:] = ['old']
        self.ledger.sync(self.stores)
        row = self.first()
        self.ledger.edit(self.stores, row['entry_id'], row['version'], 'revised')
        self.assertNotIn('provenance', self.first())
        self.assertEqual(self.ledger.export()['schema_version'], IDENTITY_SCHEMA)

    def test_known_list_write_is_scoped_and_does_not_guess_other_origins(self):
        self.stores[self.other][:] = ['Unattributed']
        row = self.seed('hierarchy_sync')
        self.assertEqual(row['provenance']['origin']['kind'], 'hierarchy')
        self.assertEqual(row['provenance']['last_content_write'], row['provenance']['origin'])
        self.assertNotIn('provenance', self.ledger.inspect([], 'short')['entries'][0])
        self.assertEqual(self.ledger.export()['schema_version'], PROVENANCE_IDENTITY_SCHEMA)

    def test_edit_retains_creation_separate_from_last_content_writer(self):
        row = self.seed('hierarchy_sync'); neighbor = self.ledger.inspect([])['entries'][1]
        self.ledger.edit(self.stores, row['entry_id'], row['version'], 'Explicit correction', evidence=self.event('edit'))
        after = self.first()
        self.assertEqual(after['provenance']['origin'], row['provenance']['origin'])
        self.assertEqual(after['provenance']['last_content_write']['kind'], 'explicit')
        self.assertEqual(after['entry_id'], row['entry_id'])
        self.assertEqual(self.ledger.inspect([])['entries'][1], neighbor)
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.ledger.edit(self.stores, row['entry_id'], row['version'], 'stale', evidence=self.event('edit'))

    def test_edit_of_old_entry_does_not_backfill_its_creation(self):
        self.stores[self.field][:] = ['Unknown past']; self.ledger.sync(self.stores)
        row = self.first()
        self.ledger.edit(self.stores, row['entry_id'], row['version'], 'Known correction', evidence=self.event('edit'))
        self.assertIsNone(self.first()['provenance']['origin'])
        self.assertEqual(self.first()['provenance']['last_mutation']['operation'], 'edit')

    def test_unrecorded_edit_retains_origin_but_clears_current_writer_claim(self):
        row = self.seed()
        self.ledger.edit(self.stores, row['entry_id'], row['version'], 'Unattributed correction')
        result = self.first()['provenance']
        self.assertEqual(result['origin'], row['provenance']['origin'])
        self.assertIsNone(result['last_content_write']); self.assertIsNone(result['last_mutation'])

    def test_link_change_is_separate_from_content_provenance(self):
        row = self.seed('hierarchy_sync'); target = {'uid': 'a'*32}
        self.ledger.link(row['entry_id'], row['version'], target['uid'], [target], evidence=self.event('link'))
        linked = self.first()
        self.assertEqual(linked['provenance']['last_mutation']['operation'], 'link')
        self.assertEqual(linked['provenance']['last_content_write'], row['provenance']['last_content_write'])
        self.ledger.link(linked['entry_id'], linked['version'], None, [])
        self.assertIsNone(self.first()['provenance']['last_mutation'])
        self.assertEqual(self.first()['provenance']['last_content_write'], row['provenance']['last_content_write'])

    def test_equal_text_and_noop_edit_do_not_create_or_rewrite_evidence(self):
        self.stores[self.field][:] = ['Unattributed']; self.ledger.sync(self.stores)
        before = self.ledger.export(); row = self.first()
        self.ledger.sync(self.stores, evidence_by_field={self.field: self.event('hierarchy_sync')})
        self.ledger.edit(self.stores, row['entry_id'], row['version'], row['text'], evidence=self.event('edit'))
        self.assertEqual(self.ledger.export(), before)
        row = self.seed(); before = self.ledger.export()
        self.ledger.edit(self.stores, row['entry_id'], row['version'], row['text'], evidence=self.event('edit'))
        self.assertEqual(self.ledger.export(), before)

    def test_duplicate_text_has_distinct_independent_evidence(self):
        self.stores[self.field][:] = ['Same', 'Same']
        event = self.event(); self.ledger.sync(self.stores, evidence_by_field={self.field: event})
        first, second = self.ledger.rows[self.field]
        self.assertNotEqual(first['entry_id'], second['entry_id'])
        event['actor'] = 'mutated external input'
        first['provenance']['origin']['actor'] = 'changed first only'
        self.assertEqual(second['provenance']['origin']['actor'], 'fixture-operator')

    def test_bad_or_wrong_scope_evidence_rejects_before_ledger_mutation(self):
        self.seed(); before = self.ledger.export()
        self.stores[self.field][:] = ['Would change']
        for events in ({self.field: self.event(), self.other: self.event('edit')}, {'bad': self.event()}, []):
            with self.subTest(events=events), self.assertRaises(ValueError):
                self.ledger.sync(self.stores, evidence_by_field=events)
            self.assertEqual(self.ledger.export(), before)

    def test_bad_edit_evidence_preserves_text_version_and_metadata(self):
        row = self.seed(); before = self.ledger.export(); text = copy.deepcopy(self.stores)
        with self.assertRaises(ValueError):
            self.ledger.edit(self.stores, row['entry_id'], row['version'], 'bad', evidence=self.event('replace'))
        self.assertEqual(self.stores, text); self.assertEqual(self.ledger.export(), before)

    def test_evidence_validation_rejects_unknown_unbounded_or_ambiguous_values(self):
        good = self.event(); bad = []
        for field, value in [('actor', ''), ('source_id', 'x'*513), ('actor', 'nul\x00'), ('operation', 'guess'),
                             ('kind', 'hierarchy'), ('recorded_at', '2026-11-11'),
                             ('recorded_at', '2026-11-11T12:00:00'), ('recorded_at', '2026-11-11T12:00:00-08:00'),
                             ('source_version', 'orphan')]:
            bad.append(dict(good, **{field: value}))
        bad.extend([dict(good, extra=True), {}, None])
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError): validate_write_evidence(value)
        value = self.event(source_id='hierarchy:fixture', source_version='revision:2')
        self.assertEqual(validate_write_evidence(value), value)

    def test_origin_and_content_cannot_claim_a_link_event(self):
        for field in ['origin', 'last_content_write']:
            value = dict.fromkeys(['origin', 'last_content_write', 'last_mutation'])
            value[field] = self.event('link')
            with self.subTest(field=field), self.assertRaises(ValueError): validate_provenance(value)

    def test_v3_roundtrip_preserves_partial_unknowns_and_rotates_epoch(self):
        self.stores[self.other][:] = ['Unknown']
        before = self.seed('hierarchy_sync')
        with tempfile.TemporaryDirectory(prefix='aurora-provenance-unit-') as directory:
            path = Path(directory)/'tasks.json'; receipt = codec.write_document(path, self.state())
            state, _, _ = codec.read_document(path)
            loaded = HorizonIdentityLedger(state, state['horizon_identity'])
        self.assertEqual(receipt['document_schema'], codec.PROVENANCE_TASK_SCHEMA)
        self.assertEqual(loaded.export(), self.ledger.export())
        self.assertNotEqual(loaded.inspect([])['entries'][0]['version'], before['version'])
        self.assertNotIn('provenance', loaded.inspect([], 'short')['entries'][0])

    def test_old_v2_output_and_explicit_legacy_omission(self):
        self.stores[self.field][:] = ['old']; self.ledger.sync(self.stores)
        with tempfile.TemporaryDirectory(prefix='aurora-provenance-unit-') as directory:
            path = Path(directory)/'tasks.json'; old = codec.write_document(path, self.state())
            self.assertEqual(old['document_schema'], codec.IDENTITY_TASK_SCHEMA)
            self.seed(); result = codec.write_document(path, self.state(), format='legacy')
            self.assertTrue(result['identity_omitted']); self.assertTrue(result['provenance_omitted'])
            state, _, _ = codec.read_document(path)
            self.assertNotIn('horizon_identity', state); self.assertEqual(state[self.field], self.stores[self.field])

    def test_schema_mismatch_or_unknown_metadata_is_rejected(self):
        self.seed(); state = self.state()
        cases = [{'schema_version': codec.IDENTITY_TASK_SCHEMA, 'state': state}]
        bad = copy.deepcopy(state); bad['horizon_identity']['schema_version'] = IDENTITY_SCHEMA; cases.append(bad)
        bad = copy.deepcopy(state); bad['horizon_identity']['rows'][self.field][0]['provenance']['extra'] = True; cases.append(bad)
        old = copy.deepcopy(state)
        for entries in old['horizon_identity']['rows'].values():
            for row in entries: row.pop('provenance', None)
        old['horizon_identity']['schema_version'] = IDENTITY_SCHEMA
        cases.append({'schema_version': codec.PROVENANCE_TASK_SCHEMA, 'state': old})
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError): codec.validate_document(value)

    def test_v3_failure_or_cancellation_preserves_original_and_removes_temporary(self):
        self.seed()
        with tempfile.TemporaryDirectory(prefix='aurora-provenance-unit-') as directory:
            path = Path(directory)/'tasks.json'; codec.write_document(path, self.state()); before = path.read_bytes()
            row = self.first(); self.ledger.edit(self.stores, row['entry_id'], row['version'], 'new', evidence=self.event('edit'))
            with patch.object(codec.os, 'replace', side_effect=OSError('locked')), self.assertRaises(OSError):
                codec.write_document(path, self.state())
            count = []
            def cancel():
                count.append(1)
                if len(count) == 2: raise RuntimeError('cancelled')
            with self.assertRaises(RuntimeError): codec.write_document(path, self.state(), check_cancel=cancel)
            self.assertEqual(path.read_bytes(), before); self.assertEqual(list(Path(directory).glob('*.tmp')), [])

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / 'tools/build_public_snapshot.py').is_file(),
                         'Private release tooling is required for this packaging check')
    def test_future_export_and_fixture_include_new_service(self):
        from tools.build_public_snapshot import selected
        from offline_panel_smoke import COPY_FILES
        self.assertTrue(selected('aurora_horizon_provenance.py'))
        self.assertIn('aurora_horizon_provenance.py', COPY_FILES)


if __name__ == '__main__': unittest.main()
