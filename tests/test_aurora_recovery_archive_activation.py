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

from aurora_input_recovery import (InputRecovery, ARCHIVE_SCHEMA, RecoveryArchiveCommitUncertain, read_recovery_original,
    read_archive_index, validate_archive_original)


class ArchiveActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-archive-activation-')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'recovery.json'
        self.originals = self.path.with_name(self.path.name + '.originals')
        self.segments = self.path.with_name(self.path.name + '.archives')
        self.store = self.open()
        self.ids = [dict(client_id='fixture', request_id=str(n), message_id=str(n)) for n in range(3)]
        for n, identity in enumerate(self.ids):
            self.store.admit('private original ' + str(n), identity)
            row = self.store.snapshot()['entries'][-1]
            self.store.act(row['entry_id'], row['version'])
        preview = self.store.compaction_preview(0, 100)
        self.store.compact(0, 100, preview['version'])
        self.before = self.path.read_bytes()
        self.index = copy.deepcopy(self.store.tombstones)

    def open(self):
        store = InputRecovery(self.path, allow_archives=True)
        self.addCleanup(store.close)
        return store

    def apply(self, **kwargs):
        preview = self.store.archive_activation_preview(1)
        return self.store.activate_archive(1, preview['version'], **kwargs)

    def duplicates(self, store=None):
        store = self.store if store is None else store
        for n, identity in enumerate(self.ids):
            self.assertFalse(store.admit('private original ' + str(n), identity))
            with self.assertRaises(ValueError): store.admit('changed', identity)

    def unchanged(self):
        self.assertEqual(self.path.read_bytes(), self.before)
        self.assertEqual(self.store.tombstones, self.index)
        self.assertIsNotNone(self.store.lease)
        self.duplicates()
        self.assertFalse(list(self.path.parent.glob('*.tmp')))
        self.assertFalse(list(self.originals.glob('*.pending')))
        self.assertFalse(list(self.segments.glob('*.pending')))

    def test_preview_is_readonly_and_detached(self):
        with patch('aurora_input_recovery.os.link', side_effect=AssertionError('write')), \
             patch('aurora_input_recovery.os.replace', side_effect=AssertionError('replace')):
            preview = self.store.archive_activation_preview(1)
        self.assertEqual(preview['actual_slots_freed'], 0)
        self.assertEqual(preview['hypothetical_slots_freed'], 1)
        self.assertFalse(self.originals.exists()); self.assertFalse(self.segments.exists())
        preview['segment']['sha256'] = 'bad'
        self.assertNotEqual(self.store.archive_activation_preview(1)['segment']['sha256'], 'bad')
        self.unchanged()

    def test_activation_preserves_exact_original_and_all_duplicate_identities(self):
        result = self.apply()
        self.assertEqual(result['status'], 'activated')
        self.assertEqual(result['actual_slots_freed'], 1)
        self.assertEqual(len(self.store.tombstones), 2)
        self.assertEqual(self.store.schema, ARCHIVE_SCHEMA)
        self.assertEqual(read_recovery_original(self.originals, result['original']), self.before)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), result['target_sha256'])
        archived = read_archive_index(self.segments, self.store.archives)
        self.assertEqual(dict(self.store.tombstones, **archived), self.index)
        self.assertEqual(json.loads(self.path.read_bytes())['archive_origin'], result['original'])
        self.duplicates(); self.store.close(); self.duplicates(self.open())

    def test_all_hashes_can_move_without_discarding_duplicate_protection(self):
        preview = self.store.archive_activation_preview(1000)
        result = self.store.activate_archive(1000, preview['version'])
        self.assertEqual(result['actual_slots_freed'], 3)
        self.assertEqual(self.store.tombstones, {})
        self.duplicates()

    def test_exact_noncanonical_original_and_private_pending_text_preserved(self):
        identity = dict(client_id='pending', request_id='p', message_id='p')
        self.store.admit('PRIVATE pending Pokémon', identity)
        self.path.write_text(json.dumps(json.loads(self.path.read_bytes()), indent=2, ensure_ascii=False), encoding='utf-8')
        original = self.path.read_bytes(); rows = copy.deepcopy(self.store.rows)
        preview = self.store.archive_activation_preview(1)
        self.assertNotIn('PRIVATE', json.dumps(preview))
        result = self.store.activate_archive(1, preview['version'])
        self.assertEqual(read_recovery_original(self.originals, result['original']), original)
        self.assertEqual(self.store.rows, rows)
        self.assertNotIn('PRIVATE', json.dumps(result))

    def test_successive_activation_keeps_original_lineage_and_references(self):
        first = self.apply(); middle = self.path.read_bytes(); second = self.apply()
        self.assertEqual(len(self.store.archives), 2)
        previous = json.loads(read_recovery_original(self.originals, second['original']))
        self.assertEqual(previous['archive_origin'], first['original'])
        self.assertEqual(read_recovery_original(self.originals, second['original']), middle)
        self.assertEqual(read_recovery_original(self.originals, first['original']), self.before)
        self.duplicates()

    def test_original_locator_survives_later_writes_and_restart(self):
        result = self.apply()
        self.store.admit('new', dict(client_id='new', request_id='n', message_id='n'))
        self.assertEqual(json.loads(self.path.read_bytes())['archive_origin'], result['original'])
        self.store.close(); store = self.open()
        self.assertEqual(store.archive_origin, result['original'])
        self.assertEqual(store.summary()['archive']['preserved_original'], result['original'])

    def test_default_option_rejects_activation_without_creating_artifacts(self):
        self.store.close(); self.store = InputRecovery(self.path); self.addCleanup(self.store.close)
        with self.assertRaises(ValueError): self.store.archive_activation_preview()
        with self.assertRaises(ValueError): self.store.activate_archive(1, 'a' * 64)
        self.assertFalse(self.originals.exists()); self.assertFalse(self.segments.exists())
        self.unchanged()

    def test_flag_does_not_enable_default_runtime_to_load_activated_store(self):
        self.apply(); self.store.close(); after = self.path.read_bytes()
        with self.assertRaises(ValueError): InputRecovery(self.path)
        self.assertEqual(self.path.read_bytes(), after)
        self.duplicates(self.open())

    def test_empty_and_invalid_bounds_reject(self):
        for limit in (True, 0, 10001):
            with self.assertRaises(ValueError): self.store.archive_activation_preview(limit)
        preview = self.store.archive_activation_preview(1000)
        self.store.activate_archive(1000, preview['version'])
        with self.assertRaises(ValueError): self.store.archive_activation_preview(1)

    def test_stale_and_malformed_versions_reject_without_artifacts(self):
        for version in (None, 'bad', 'a' * 64):
            with self.assertRaises(ValueError): self.store.activate_archive(1, version)
        self.assertFalse(self.originals.exists()); self.assertFalse(self.segments.exists())
        self.unchanged()

    def test_restart_invalidates_preview_even_when_source_bytes_match(self):
        preview = self.store.archive_activation_preview(1)
        self.store.close(); self.store = self.open()
        with self.assertRaises(ValueError): self.store.activate_archive(1, preview['version'])
        self.unchanged()

    def test_reformatted_source_invalidates_preview(self):
        preview = self.store.archive_activation_preview(1)
        self.path.write_text(json.dumps(json.loads(self.before), indent=2), encoding='utf-8')
        with self.assertRaises(ValueError): self.store.activate_archive(1, preview['version'])
        self.assertFalse(self.originals.exists())

    def test_out_of_band_source_changes_reject(self):
        doc = json.loads(self.before); doc['tombstones'].pop(next(iter(doc['tombstones'])))
        self.path.write_text(json.dumps(doc), encoding='utf-8')
        with self.assertRaises(ValueError): self.store.archive_activation_preview(1)
        self.assertFalse(self.originals.exists())

    def test_corrupt_existing_original_is_not_overwritten(self):
        preview = self.store.archive_activation_preview(1); self.originals.mkdir()
        path = self.originals / preview['original']['filename']; path.write_bytes(b'corrupt')
        with self.assertRaises(ValueError): self.apply()
        self.assertEqual(path.read_bytes(), b'corrupt'); self.unchanged()

    def test_original_capacity_counts_orphans_and_preserves_them(self):
        self.originals.mkdir()
        for n in range(8): (self.originals / f'{n}.pending').write_bytes(b'leftover')
        with self.assertRaises(ValueError): self.apply()
        self.assertEqual(len(list(self.originals.iterdir())), 8)
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_segment_capacity_failure_retains_original_and_active_index(self):
        self.segments.mkdir()
        for n in range(8): (self.segments / f'{n}.json').write_bytes(b'leftover')
        with self.assertRaises(ValueError): self.apply()
        self.assertEqual(len(list(self.originals.glob('*.json'))), 1)
        self.unchanged()

    def test_manifest_capacity_rejects_before_new_artifacts(self):
        self.apply(); before = self.path.read_bytes(); originals = list(self.originals.iterdir())
        with patch('aurora_input_recovery.ARCHIVE_MANIFEST_MAX_SEGMENTS', 1):
            with self.assertRaises(ValueError): self.store.archive_activation_preview(1)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.originals.iterdir()), originals)

    def test_original_fsync_and_link_failure_leave_active_store_open(self):
        for operation in ('fsync', 'link'):
            with patch('aurora_input_recovery.os.' + operation, side_effect=OSError('fixture write failure')):
                with self.assertRaises(OSError): self.apply()
            self.unchanged()

    def test_cancellation_before_original_after_original_and_after_segment(self):
        for boundary in ('start', 'original', 'segment'):
            def cancel():
                reached = boundary == 'start' or (boundary == 'original' and list(self.originals.glob('*.json'))) or (boundary == 'segment' and list(self.segments.glob('*.json')))
                if reached: raise InterruptedError(boundary)
            with self.assertRaises(InterruptedError): self.apply(check=cancel)
            self.unchanged()

    def test_cancellation_at_final_precommit_preserves_active_store(self):
        def cancel():
            if list(self.path.parent.glob('.aurora-input-*.tmp')): raise InterruptedError('precommit')
        with self.assertRaises(InterruptedError): self.apply(check=cancel)
        self.unchanged()

    def test_source_change_at_precommit_rejects_without_losing_new_input(self):
        changed = False
        def mutate():
            nonlocal changed
            if not changed and list(self.path.parent.glob('.aurora-input-*.tmp')):
                changed = True
                self.store.admit('concurrent input', dict(client_id='new', request_id='n', message_id='n'))
        with self.assertRaises(ValueError): self.apply(check=mutate)
        self.assertEqual(self.store.schema, 'aurora_input_recovery_v2')
        self.assertEqual(self.store.tombstones, self.index)
        self.assertEqual(len(self.store.rows), 1); self.duplicates()

    def test_missing_original_or_segment_at_precommit_blocks_replacement(self):
        for directory in (self.originals, self.segments):
            def remove():
                if list(self.path.parent.glob('.aurora-input-*.tmp')):
                    for path in directory.glob('*.json'): path.unlink()
            with self.assertRaises((FileNotFoundError, ValueError)): self.apply(check=remove)
            self.unchanged()

    def test_replace_failure_closes_owner_until_reopen(self):
        with patch('aurora_input_recovery.os.replace', side_effect=OSError('fixture replace failure')):
            with self.assertRaisesRegex(RecoveryArchiveCommitUncertain, 'unconfirmed'): self.apply()
        self.assertIsNone(self.store.lease); self.assertEqual(self.path.read_bytes(), self.before)
        self.duplicates(self.open())

    def test_lost_ack_after_replace_never_uses_stale_owner(self):
        replace = os.replace
        def lost_ack(source, target):
            replace(source, target)
            raise OSError('fixture lost acknowledgement')
        with patch('aurora_input_recovery.os.replace', side_effect=lost_ack):
            with self.assertRaisesRegex(RecoveryArchiveCommitUncertain, 'unconfirmed'): self.apply()
        self.assertIsNone(self.store.lease)
        self.assertEqual(json.loads(self.path.read_bytes())['schema_version'], ARCHIVE_SCHEMA)
        reopened = self.open(); self.duplicates(reopened)
        self.assertEqual(read_recovery_original(self.originals, reopened.archive_origin), self.before)

    def test_failed_postcommit_readback_closes_owner_and_preserves_original(self):
        replace = os.replace
        def corrupt(source, target):
            replace(source, target); Path(target).write_bytes(b'corrupt committed file')
        with patch('aurora_input_recovery.os.replace', side_effect=corrupt):
            with self.assertRaisesRegex(RecoveryArchiveCommitUncertain, 'unconfirmed'): self.apply()
        self.assertIsNone(self.store.lease)
        self.assertEqual(next(self.originals.glob('*.json')).read_bytes(), self.before)
        with self.assertRaises(ValueError): self.open()

    def test_repeated_apply_is_stale_and_does_not_create_extra_objects(self):
        preview = self.store.archive_activation_preview(1)
        self.store.activate_archive(1, preview['version'])
        before = self.path.read_bytes()
        with self.assertRaises(ValueError): self.store.activate_archive(1, preview['version'])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(list(self.originals.glob('*.json'))), 1)
        self.assertEqual(len(list(self.segments.glob('*.json'))), 1)
        self.duplicates()

    def test_original_descriptor_validation_rejects_paths_and_unknown_fields(self):
        original = self.store.archive_activation_preview(1)['original']
        for change in (dict(filename='../escape'), dict(bytes=True), dict(source_schema='unknown'), dict(extra=True)):
            with self.assertRaises(ValueError): validate_archive_original(dict(original, **change))

    def crash_at_commit(self, after):
        self.store.close()
        code = '''import os,sys
from aurora_input_recovery import InputRecovery
store=InputRecovery(sys.argv[1],allow_archives=True)
replace=os.replace
def interrupted(source,target):
    if sys.argv[2]=='after': replace(source,target)
    os._exit(17)
os.replace=interrupted
preview=store.archive_activation_preview(1)
store.activate_archive(1,preview['version'])
'''
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code, str(self.path), after],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=20,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 17, result.stderr.decode(errors='replace'))
        document = json.loads(self.path.read_bytes())
        self.assertEqual(document['schema_version'], ARCHIVE_SCHEMA if after == 'after' else 'aurora_input_recovery_v2')
        self.assertEqual(next(self.originals.glob('*.json')).read_bytes(), self.before)
        self.assertEqual(len(list(self.segments.glob('*.json'))), 1)
        self.store = self.open(); self.duplicates()
        # A before-commit crash may leave an owned snapshot temp; fixture-root cleanup owns it.

    def test_process_exit_before_manifest_commit_preserves_old_store(self): self.crash_at_commit('before')

    def test_process_exit_after_manifest_commit_reopens_verified_new_store(self): self.crash_at_commit('after')


if __name__ == '__main__': unittest.main()
