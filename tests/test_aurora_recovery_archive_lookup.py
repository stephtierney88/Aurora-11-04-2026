"""Opt-in v3 reader fixtures; deliberately no production migration/activation."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_input_recovery import (InputRecovery, ARCHIVE_SCHEMA, ARCHIVE_SEGMENT_SCHEMA,
    identity_key, text_digest, read_archive_index, validate_archive_manifest)


class ArchiveLookupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-archive-lookup-')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'recovery.json'
        self.directory = self.path.with_name(self.path.name + '.archives')
        self.directory.mkdir()
        self.ids = [dict(client_id='fixture', request_id=str(n), message_id=str(n)) for n in range(10)]
        self.texts = [f'PRIVATE archived payload {n}' for n in range(10)]
        self.keys = [identity_key(identity) for identity in self.ids]
        self.records = [dict(text_sha256=text_digest(text), text_chars=len(text), phase='cancelled', attempt=1)
                        for text in self.texts]
        self.descriptors = [self.segment({self.keys[n]: self.records[n]}) for n in range(2)]
        row = dict(original_identity=self.ids[2], identity=self.ids[2], text=self.texts[2],
                   phase='cancelled', revision=2, attempt=1, request_started=False, turn_id='', sequence=0)
        self.document = dict(schema_version=ARCHIVE_SCHEMA, rows={self.keys[2]: row},
                             tombstones={self.keys[3]: self.records[3]}, archives=self.descriptors)
        self.save(self.document)

    def segment(self, records):
        raw = json.dumps(dict(schema_version=ARCHIVE_SEGMENT_SCHEMA, records=records),
                         sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()
        digest = hashlib.sha256(raw).hexdigest()
        descriptor = dict(schema_version=ARCHIVE_SEGMENT_SCHEMA, filename=digest + '.json',
                          sha256=digest, bytes=len(raw), record_count=len(records))
        (self.directory / descriptor['filename']).write_bytes(raw)
        return descriptor

    def save(self, document):
        self.path.write_text(json.dumps(document), encoding='utf-8')

    def open(self, **kwargs):
        store = InputRecovery(self.path, max_rows=4, max_tombstones=3, allow_archives=True, **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_duplicates(self, store):
        for n in range(4):
            self.assertFalse(store.admit(self.texts[n], self.ids[n]))
            with self.assertRaises(ValueError): store.admit('changed payload', self.ids[n])

    def test_default_rejects_v3_without_modifying_or_retaining_lease(self):
        before = self.path.read_bytes()
        with self.assertRaises(ValueError): InputRecovery(self.path)
        self.assertEqual(self.path.read_bytes(), before)
        self.assert_duplicates(self.open())

    def test_option_requires_explicit_boolean(self):
        for value in (1, 'true', None):
            with self.assertRaises(ValueError): InputRecovery(self.path, allow_archives=value)

    def test_open_verifies_all_references_without_mutating_valid_store(self):
        before = self.path.read_bytes()
        with patch('aurora_input_recovery.tempfile.NamedTemporaryFile', side_effect=AssertionError('write')):
            store = self.open()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(store.schema, ARCHIVE_SCHEMA)
        self.assert_duplicates(store)
        self.assertEqual(store.summary()['archive']['last_verification']['identity_count'], 2)

    def test_missing_reference_rejects_open_and_releases_lease(self):
        path = self.directory / self.descriptors[1]['filename']; raw = path.read_bytes(); path.unlink()
        before = self.path.read_bytes()
        with self.assertRaises(FileNotFoundError): self.open()
        self.assertEqual(self.path.read_bytes(), before)
        path.write_bytes(raw)
        self.assert_duplicates(self.open())

    def test_corrupt_reference_rejects_open_without_overwriting(self):
        path = self.directory / self.descriptors[0]['filename']; path.write_bytes(b'bad')
        before = self.path.read_bytes()
        with self.assertRaises(ValueError): self.open()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(path.read_bytes(), b'bad')

    def test_unreadable_reference_rejects_open(self):
        with patch('aurora_input_recovery.read_archive_segment', side_effect=PermissionError('fixture private path')):
            with self.assertRaises(PermissionError): self.open()
        self.assert_duplicates(self.open())

    def test_corrupt_orphan_is_not_discovered_or_adopted(self):
        (self.directory / 'orphan.json').write_bytes(b'not a segment')
        store = self.open()
        self.assertEqual(store.archives, self.descriptors)
        self.assert_duplicates(store)

    def test_manifest_rejects_unknown_fields_empty_duplicate_and_oversized_list(self):
        cases = [[], [self.descriptors[0]] * 2, self.descriptors * 5,
                 [dict(self.descriptors[0], extra=True)], [dict(self.descriptors[0], filename='../outside')]]
        for refs in cases:
            with self.subTest(refs=refs), self.assertRaises(ValueError):
                validate_archive_manifest(refs)
        with patch('aurora_input_recovery.ARCHIVE_MANIFEST_MAX_BYTES', 1):
            with self.assertRaises(ValueError): self.open()

    def test_top_level_unknown_fields_or_archive_refs_on_v2_reject(self):
        for change in (dict(extra=True), dict(schema_version='aurora_input_recovery_v2')):
            self.save(dict(self.document, **change))
            with self.assertRaises(ValueError): self.open()

    def test_identical_identity_overlap_across_distinct_segments_rejects(self):
        other = self.segment({self.keys[0]: self.records[0], self.keys[4]: self.records[4]})
        self.save(dict(self.document, archives=[self.descriptors[0], other]))
        with self.assertRaises(ValueError): self.open()

    def test_conflicting_identity_overlap_across_segments_rejects(self):
        other = self.segment({self.keys[0]: dict(self.records[0], attempt=2)})
        self.save(dict(self.document, archives=[self.descriptors[0], other]))
        with self.assertRaises(ValueError): self.open()

    def test_archive_overlap_with_retained_row_rejects(self):
        other = self.segment({self.keys[2]: self.records[2]})
        self.save(dict(self.document, archives=[other]))
        with self.assertRaises(ValueError): self.open()

    def test_archive_overlap_with_active_tombstone_rejects(self):
        other = self.segment({self.keys[3]: self.records[3]})
        self.save(dict(self.document, archives=[other]))
        with self.assertRaises(ValueError): self.open()

    def test_open_startup_recovery_preserves_references_and_requires_retry(self):
        for phase in ('queued', 'claimed', 'submitted'):
            doc = copy.deepcopy(self.document); doc['rows'][self.keys[2]]['phase'] = phase
            self.save(doc); store = self.open()
            expected = 'held' if phase == 'queued' else 'uncertain'
            self.assertEqual(store.rows[self.keys[2]]['phase'], expected)
            saved = json.loads(self.path.read_bytes())
            self.assertEqual(saved['schema_version'], ARCHIVE_SCHEMA)
            self.assertEqual(saved['archives'], self.descriptors)
            self.assert_duplicates(store); store.close()

    def test_startup_write_failure_preserves_original_and_releases_lease(self):
        doc = copy.deepcopy(self.document); doc['rows'][self.keys[2]]['phase'] = 'queued'; self.save(doc)
        before = self.path.read_bytes()
        with patch('aurora_input_recovery.os.replace', side_effect=OSError('full')):
            with self.assertRaises(OSError): self.open()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(list(self.path.parent.glob('*.tmp')))
        self.assertEqual(self.open().rows[self.keys[2]]['phase'], 'held')

    def test_new_input_delivery_retry_and_compaction_keep_archives(self):
        store = self.open()
        self.assertTrue(store.admit(self.texts[4], self.ids[4]))
        store.claim([self.ids[4]])
        store.delivery([self.ids[4]], 'failed', 'turn-a', 1, False)
        row = next(row for row in store.snapshot()['entries'] if row['entry_id'] == self.keys[4])
        retry = store.act(row['entry_id'], row['version'], retry=True)
        store.claim([retry['identity']])
        store.delivery([retry['identity']], 'responded', 'turn-b', 2, True)
        preview = store.compaction_preview(0, 100); store.compact(0, 100, preview['version'])
        saved = json.loads(self.path.read_bytes())
        self.assertEqual(saved['schema_version'], ARCHIVE_SCHEMA)
        self.assertEqual(saved['archives'], self.descriptors)
        self.assertEqual(saved['rows'], {})
        store.close(); reopened = self.open(); self.assert_duplicates(reopened)
        self.assertFalse(reopened.admit(self.texts[4], self.ids[4]))

    def test_missing_later_reference_blocks_even_matching_first_duplicate(self):
        store = self.open(); before = self.path.read_bytes()
        (self.directory / self.descriptors[1]['filename']).unlink()
        for n in (0, 2, 3, 4):  # Archived, retained, compacted, new: all must block.
            with self.subTest(n=n), self.assertRaises(FileNotFoundError): store.admit(self.texts[n], self.ids[n])
        self.assertEqual(self.path.read_bytes(), before)
        evidence = store.summary()['archive']['last_verification']
        self.assertEqual(evidence['state'], 'failed'); self.assertIsNone(evidence['identity_count'])

    def test_changed_segment_after_open_cannot_use_cached_success(self):
        store = self.open(); path = self.directory / self.descriptors[0]['filename']; raw = path.read_bytes()
        path.write_bytes(raw.replace(b'cancelled', b'responded'))  # Same length, changed bytes.
        with self.assertRaises(ValueError): store.admit(self.texts[4], self.ids[4])
        path.write_bytes(raw)
        self.assertTrue(store.admit(self.texts[4], self.ids[4]))
        self.assertEqual(store.archive_summary()['last_verification']['state'], 'passed')

    def test_last_verification_is_cached_readback_and_does_not_probe_disk(self):
        store = self.open()
        with patch('aurora_input_recovery.read_archive_index', side_effect=AssertionError('probe')):
            summary = store.summary(); snapshot = store.snapshot(); capacity = store.capacity_summary()
        self.assertEqual(snapshot['archive'], summary['archive'])
        self.assertFalse(summary['archive']['activation_available'])
        self.assertFalse(capacity['archive_rollover_available'])
        summary['archive']['last_verification']['state'] = 'mutated'
        self.assertEqual(store.archive_summary()['last_verification']['state'], 'passed')

    def test_segment_lost_during_write_blocks_atomic_publication(self):
        store = self.open(); before = self.path.read_bytes(); rows = copy.deepcopy(store.rows)
        fsync = os.fsync
        def interrupt(fd):
            fsync(fd)
            (self.directory / self.descriptors[1]['filename']).unlink()
        with patch('aurora_input_recovery.os.fsync', side_effect=interrupt):
            with self.assertRaises(FileNotFoundError): store.admit(self.texts[4], self.ids[4])
        self.assertEqual(self.path.read_bytes(), before); self.assertEqual(store.rows, rows)
        self.assertFalse(list(self.path.parent.glob('*.tmp')))

    def test_claim_and_cancel_publication_fail_closed_on_missing_reference(self):
        store = self.open(); store.admit(self.texts[4], self.ids[4])
        before = self.path.read_bytes(); rows = copy.deepcopy(store.rows)
        (self.directory / self.descriptors[0]['filename']).unlink()
        with self.assertRaises(FileNotFoundError): store.claim([self.ids[4]])
        row = store.snapshot()['entries'][0]
        with self.assertRaises(FileNotFoundError): store.act(row['entry_id'], row['version'])
        self.assertEqual(self.path.read_bytes(), before); self.assertEqual(store.rows, rows)

    def test_replace_failure_preserves_v3_memory_and_disk(self):
        store = self.open(); before = self.path.read_bytes(); rows = copy.deepcopy(store.rows)
        with patch('aurora_input_recovery.os.replace', side_effect=OSError('fixture full')):
            with self.assertRaises(OSError): store.admit(self.texts[4], self.ids[4])
        self.assertEqual(self.path.read_bytes(), before); self.assertEqual(store.rows, rows)
        self.assertEqual(store.archives, self.descriptors)
        self.assertFalse(list(self.path.parent.glob('*.tmp')))

    def test_compaction_preview_version_binds_archive_manifest(self):
        store = self.open(); preview = store.compaction_preview(0, 100)
        store.archives = list(reversed(store.archives))
        with self.assertRaises(ValueError): store.compact(0, 100, preview['version'])

    def test_v3_archive_preview_remains_readonly_and_binds_references(self):
        store = self.open()
        with patch.object(Path, 'open', side_effect=AssertionError('filesystem open')):
            data, before = store.archive_candidate()
        store.archives = list(reversed(store.archives))
        other, after = store.archive_candidate()
        self.assertEqual(data, other)
        self.assertNotEqual(before['source_version'], after['source_version'])

    def test_staging_more_active_hashes_does_not_activate_or_drop_references(self):
        store = self.open(); before = self.path.read_bytes()
        staged = store.stage_archive_segment(1, store.archive_preview(1)['source_version'])
        self.assertEqual(staged['actual_slots_freed'], 0)
        self.assertEqual(store.archives, self.descriptors)
        self.assertEqual(self.path.read_bytes(), before)
        self.assert_duplicates(store)

    def test_eight_segments_and_detached_index(self):
        refs = [self.segment({self.keys[n]: self.records[n]}) for n in range(8)]
        index = read_archive_index(self.directory, refs)
        self.assertEqual(len(index), 8); index.clear()
        self.assertEqual(len(read_archive_index(self.directory, refs)), 8)
        with self.assertRaises(ValueError): read_archive_index(self.directory, refs + refs[:1])

    def test_closed_v3_store_cannot_admit_even_duplicate(self):
        store = self.open(); store.close()
        with self.assertRaises(RuntimeError): store.admit(self.texts[0], self.ids[0])

    def test_allow_flag_alone_does_not_migrate_v1_or_v2(self):
        for schema in ('aurora_input_recovery_v1', 'aurora_input_recovery_v2'):
            doc = dict(schema_version=schema, rows={})
            if schema.endswith('v2'): doc['tombstones'] = {}
            self.save(doc); before = self.path.read_bytes(); store = self.open()
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(store.schema, schema)
            self.assertNotIn('archive', store.summary())
            self.assertEqual(store.archives, []); store.close()


if __name__ == '__main__': unittest.main()
