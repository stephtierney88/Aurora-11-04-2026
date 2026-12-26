import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aurora_input_recovery import (InputRecovery, ARCHIVE_SEGMENT_SCHEMA,
    read_archive_segment, validate_archive_segment)


class ArchiveStagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-archive-staging-')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'recovery.json'
        self.directory = self.path.with_name(self.path.name + '.archives')
        self.store = InputRecovery(self.path)
        self.addCleanup(self.store.close)
        self.identity = dict(client_id='fixture', request_id='original', message_id='message')
        self.store.admit('PRIVATE_STAGING_TEXT', self.identity)
        row = self.store.snapshot()['entries'][0]
        self.store.act(row['entry_id'], row['version'])
        preview = self.store.compaction_preview(0, 100)
        self.store.compact(0, 100, preview['version'])
        self.original = self.path.read_bytes()
        self.index = copy.deepcopy(self.store.tombstones)

    def stage(self, **kwargs):
        return self.store.stage_archive_segment(1000, self.store.archive_preview()['source_version'], **kwargs)

    def unchanged(self):
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.store.tombstones, self.index)
        self.assertFalse(self.store.admit('PRIVATE_STAGING_TEXT', self.identity))
        with self.assertRaises(ValueError): self.store.admit('conflicting', self.identity)
        self.assertEqual(list(self.directory.glob('*.pending')), [])

    def test_verified_staging_preserves_active_store_and_private_text(self):
        result = self.stage()
        descriptor = result['descriptor']
        self.assertEqual(read_archive_segment(self.directory, descriptor), self.index)
        self.assertTrue(result['created'])
        self.assertEqual(result['archive_state'], 'verified_unreferenced')
        self.assertEqual(result['actual_slots_freed'], 0)
        self.assertFalse(result['archive_activation_available'])
        self.assertFalse(result['migration_performed'])
        self.assertNotIn(b'PRIVATE', (self.directory / descriptor['filename']).read_bytes())
        self.unchanged()

    def test_repeat_verifies_existing_object_without_writes(self):
        result = self.stage()
        with patch('aurora_input_recovery.os.link', side_effect=AssertionError('new link')), \
             patch('aurora_input_recovery.tempfile.NamedTemporaryFile', side_effect=AssertionError('new file')):
            again = self.stage()
        self.assertEqual(result['descriptor'], again['descriptor'])
        self.assertFalse(again['created'])
        self.unchanged()

    def test_restart_rejects_old_version_and_can_verify_same_object(self):
        result = self.stage()
        self.store.close()
        self.store = InputRecovery(self.path); self.addCleanup(self.store.close)
        with self.assertRaises(ValueError):
            self.store.stage_archive_segment(1000, result['source_version'])
        self.assertEqual(self.stage()['descriptor'], result['descriptor'])
        self.unchanged()

    def test_corrupt_existing_object_is_preserved_and_rejected(self):
        result = self.stage(); path = self.directory / result['descriptor']['filename']
        path.write_bytes(b'corrupt')
        with self.assertRaises(ValueError): self.stage()
        self.assertEqual(path.read_bytes(), b'corrupt')
        self.unchanged()

    def test_missing_object_is_not_rediscovered(self):
        result = self.stage(); path = self.directory / result['descriptor']['filename']
        path.rename(self.directory / 'unregistered.json')
        with self.assertRaises(FileNotFoundError): read_archive_segment(self.directory, result['descriptor'])
        self.unchanged()

    def test_unreferenced_objects_are_not_loaded_on_restart(self):
        result = self.stage()
        (self.directory / result['descriptor']['filename']).write_bytes(b'invalid orphan')
        self.store.close(); self.store = InputRecovery(self.path); self.addCleanup(self.store.close)
        self.unchanged()

    def test_stale_or_invalid_preview_cannot_create_directory(self):
        for version in ('bad', 'a' * 64, None):
            with self.assertRaises(ValueError): self.store.stage_archive_segment(1000, version)
        self.assertFalse(self.directory.exists())

    def test_empty_or_oversize_candidates_cannot_stage(self):
        with patch('aurora_input_recovery.ARCHIVE_SEGMENT_MAX_BYTES', 1):
            with self.assertRaises(ValueError): self.stage()
        other = InputRecovery(self.path.with_name('empty.json')); self.addCleanup(other.close)
        with self.assertRaises(ValueError):
            other.stage_archive_segment(1000, other.archive_preview()['source_version'])
        self.assertFalse(self.directory.exists())

    def test_closed_store_rejects_staging(self):
        version = self.store.archive_preview()['source_version']; self.store.close()
        with self.assertRaises(RuntimeError): self.store.stage_archive_segment(1000, version)
        self.assertFalse(self.directory.exists())

    def test_cancellation_at_each_boundary_preserves_duplicates(self):
        for cancel_at in (1, 2, 3, 4):
            count = 0
            def cancel():
                nonlocal count
                count += 1
                if count == cancel_at: raise InterruptedError('fixture cancellation')
            with self.assertRaises(InterruptedError): self.stage(check=cancel)
            self.unchanged()
            self.assertEqual(len(list(self.directory.glob('*.json'))), int(cancel_at == 4))
        self.assertFalse(self.stage()['created'])  # Verify the post-publication orphan.

    def test_changed_source_before_publish_rejects_candidate(self):
        count = 0
        def mutate():
            nonlocal count
            count += 1
            if count == 3:
                self.store.admit('new input', dict(client_id='new', request_id='n', message_id='n'))
        with self.assertRaises(ValueError): self.stage(check=mutate)
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(self.store.tombstones, self.index)
        self.assertFalse(self.store.admit('PRIVATE_STAGING_TEXT', self.identity))

    def test_fsync_failure_cleans_owned_temporary(self):
        with patch('aurora_input_recovery.os.fsync', side_effect=OSError('fixture disk failure')):
            with self.assertRaises(OSError): self.stage()
        self.assertEqual(list(self.directory.iterdir()), [])
        self.unchanged()

    def test_link_failure_does_not_fall_back_to_overwrite(self):
        with patch('aurora_input_recovery.os.link', side_effect=OSError('unsupported')), \
             patch('aurora_input_recovery.os.replace', side_effect=AssertionError('overwrite')):
            with self.assertRaises(OSError): self.stage()
        self.assertEqual(list(self.directory.iterdir()), [])
        self.unchanged()

    def test_contending_object_is_verified(self):
        link = os.link
        def publish_then_contend(source, target):
            link(source, target)
            raise FileExistsError('fixture contender')
        with patch('aurora_input_recovery.os.link', side_effect=publish_then_contend): result = self.stage()
        self.assertFalse(result['created'])
        self.unchanged()

    def test_corruption_after_publish_is_rejected_without_index_shrink(self):
        link = os.link
        def corrupt(source, target):
            link(source, target); Path(target).write_bytes(b'bad')
        with patch('aurora_input_recovery.os.link', side_effect=corrupt):
            with self.assertRaises(ValueError): self.stage()
        self.assertEqual(len(list(self.directory.glob('*.json'))), 1)
        self.unchanged()

    def test_staging_limits_include_unknown_and_pending_objects(self):
        self.directory.mkdir()
        for n in range(8): (self.directory / f'leftover-{n}.pending').write_bytes(b'x')
        with self.assertRaises(ValueError): self.stage()
        self.assertEqual(len(list(self.directory.iterdir())), 8)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_staging_byte_limit_preserves_existing_objects(self):
        self.directory.mkdir(); (self.directory / 'other').write_bytes(b'other')
        with patch('aurora_input_recovery.ARCHIVE_STAGING_MAX_BYTES', 5):
            with self.assertRaises(ValueError): self.stage()
        self.assertEqual((self.directory / 'other').read_bytes(), b'other')
        self.unchanged()

    def test_directory_in_place_of_segment_is_rejected(self):
        preview = self.store.archive_preview(); self.directory.mkdir()
        (self.directory / (preview['segment_sha256'] + '.json')).mkdir()
        with self.assertRaises(ValueError): self.stage()
        self.unchanged()

    def test_descriptor_bounds_paths_counts_and_extra_fields_reject(self):
        descriptor = self.stage()['descriptor']
        for change in (dict(filename='../escape'), dict(bytes=True), dict(bytes=4194305),
                       dict(record_count=0), dict(record_count=True), dict(extra='no'),
                       dict(schema_version='future'), dict(sha256='a' * 64)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                read_archive_segment(self.directory, dict(descriptor, **change))
        self.unchanged()

    def test_invalid_record_and_noncanonical_encoding_reject(self):
        data, preview = self.store.archive_candidate()
        payload = json.loads(data)
        cases = [data + b' ', data.replace(b'"records":', b'"records":{},"records":', 1)]
        for field, value in (('text_chars', True), ('attempt', 0), ('phase', 'submitted'),
                             ('text_sha256', 'bad')):
            candidate = copy.deepcopy(payload)
            next(iter(candidate['records'].values()))[field] = value
            cases.append(json.dumps(candidate, sort_keys=True, separators=(',', ':')).encode())
        cases.append(b'{"schema_version":"aurora_input_recovery_segment_v1","records":{}}')
        for raw in cases:
            digest = hashlib.sha256(raw).hexdigest()
            descriptor = dict(schema_version=ARCHIVE_SEGMENT_SCHEMA, filename=digest + '.json',
                              sha256=digest, bytes=len(raw), record_count=1)
            with self.subTest(raw=raw[:40]), self.assertRaises(ValueError): validate_archive_segment(raw, descriptor)

    def test_readback_is_detached_from_store(self):
        result = self.stage(); readback = read_archive_segment(self.directory, result['descriptor'])
        readback.clear()
        self.assertEqual(read_archive_segment(self.directory, result['descriptor']), self.index)
        self.unchanged()

    def crash_at_link(self, after):
        self.store.close()
        script = '''import os, sys
from aurora_input_recovery import InputRecovery
store = InputRecovery(sys.argv[1])
link = os.link
def interrupted(source, target):
    if sys.argv[2] == 'after': link(source, target)
    os._exit(17)
os.link = interrupted
store.stage_archive_segment(1000, store.archive_preview()['source_version'])
'''
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', script, str(self.path), after],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=20,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 17, result.stderr.decode(errors='replace'))
        self.assertEqual(len(list(self.directory.glob('*.pending'))), 1)
        self.assertEqual(len(list(self.directory.glob('*.json'))), int(after == 'after'))
        self.store = InputRecovery(self.path); self.addCleanup(self.store.close)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(self.store.admit('PRIVATE_STAGING_TEXT', self.identity))
        with self.assertRaises(ValueError): self.store.admit('changed', self.identity)
        self.assertEqual(self.stage()['created'], after != 'after')
        self.assertEqual(self.store.tombstones, self.index)
        # Crash leftover is deliberately preserved; the owned fixture root removes it.
        self.assertEqual(len(list(self.directory.glob('*.pending'))), 1)

    def test_process_crash_before_publish_keeps_active_protection(self): self.crash_at_link('before')

    def test_process_crash_after_publish_keeps_active_protection(self): self.crash_at_link('after')


if __name__ == '__main__': unittest.main()
