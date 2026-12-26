"""Bounded metadata coverage must never mutate or authorize archived evidence."""
import copy
import json
from pathlib import Path
import stat
import unittest
from unittest.mock import patch

import aurora_input_recovery as recovery
from aurora_command_contracts import validate_command_arguments,command_failure_stops_batch,reviewed_command_description
import test_aurora_recovery_archive_activation as activation

COMMAND='INSPECT_INPUT_RECOVERY_STORAGE'


class RecoveryStorageTests(unittest.TestCase):
    def setUp(self):
        self.fixture=activation.ArchiveActivationTests('test_preview_is_readonly_and_detached')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.store=self.fixture.store;self.path=self.fixture.path

    def tree(self):
        # The owned Windows lease deliberately forbids reading its lock file.
        paths=[self.path]+list(self.fixture.segments.glob('*'))+list(self.fixture.originals.glob('*'))
        return {str(p.relative_to(self.path.parent)):p.read_bytes() for p in paths if p.is_file()}

    def test_v2_missing_directories_are_not_created(self):
        before=self.tree();report=self.store.inspect_storage()
        self.assertTrue(report['complete']);self.assertEqual(report['archives']['state'],'missing')
        self.assertEqual(report['originals']['observed_objects'],0);self.assertEqual(self.tree(),before)
        self.assertEqual(report['active']['observed_bytes'],len(self.path.read_bytes()))

    def test_references_and_historical_originals_remain_distinct(self):
        self.fixture.apply();self.fixture.apply();before=self.tree()
        report=self.store.inspect_storage()
        self.assertTrue(report['complete']);self.assertEqual(report['declared_archive_identities'],2)
        self.assertEqual(len(report['archives']['references']),2)
        self.assertEqual(len(report['originals']['references']),1)
        self.assertEqual([r['relation'] for r in report['originals']['objects']].count('not_listed_in_initial_snapshot'),1)
        self.assertIn('earlier originals',report['note']);self.assertEqual(self.tree(),before)
        self.fixture.duplicates()

    def test_staged_segment_is_unreferenced_not_activated(self):
        p=self.store.archive_preview(1);self.store.stage_archive_segment(1,p['source_version'])
        before=self.tree();report=self.store.inspect_storage()
        self.assertEqual(report['archives']['objects'][0]['relation'],'not_listed_in_initial_snapshot')
        self.assertEqual(report['declared_archive_identities'],0);self.assertEqual(self.tree(),before)
        self.fixture.duplicates()

    def test_private_retained_payload_never_enters_report(self):
        self.store.admit('UNIQUE_PRIVATE_BODY',dict(client_id='private',request_id='private',message_id='private'))
        report=self.store.inspect_storage();self.assertNotIn('UNIQUE_PRIVATE_BODY',json.dumps(report))
        self.assertNotIn('original_identity',json.dumps(report))

    def test_entry_budget_returns_lower_bounds_and_no_recursive_scan(self):
        directory=self.fixture.segments;directory.mkdir()
        for n in range(7):(directory/f'{n}.pending').write_bytes(b'abc')
        (directory/'nested').mkdir();(directory/'nested'/'private').write_bytes(b'not read')
        report=self.store.inspect_storage(2)['archives']
        self.assertFalse(report['complete']);self.assertEqual(report['stop_reason'],'entry_limit')
        self.assertEqual(report['observed_objects'],2);self.assertEqual(report['byte_coverage'],'lower_bound')
        self.assertLessEqual(report['observed_regular_bytes'],6)
        self.assertEqual(report['capacity_state'],'unknown')

    def test_full_directory_reports_no_new_object_slots(self):
        directory=self.fixture.segments;directory.mkdir()
        for n in range(recovery.ARCHIVE_STAGING_MAX_OBJECTS):(directory/f'{n}.pending').write_bytes(b'a')
        report=self.store.inspect_storage()['archives']
        self.assertEqual(report['capacity_state'],'at_or_over_limit');self.assertEqual(report['new_object_slots_upper_bound'],0)
        self.assertEqual(len(list(directory.iterdir())),recovery.ARCHIVE_STAGING_MAX_OBJECTS)

    def test_missing_reference_does_not_count_as_empty_healthy_archive(self):
        self.fixture.apply();name=self.store.archives[0]['filename'];(self.fixture.segments/name).unlink()
        report=self.store.inspect_storage();self.assertEqual(report['archives']['references'][0]['state'],'missing')
        self.assertEqual(report['archives']['reference_metadata_state'],'missing_unavailable_or_size_mismatch')
        self.assertFalse(report['contents_verified']);self.assertEqual(report['declared_archive_identities'],1)
        with self.assertRaises(FileNotFoundError):self.fixture.duplicates()

    def test_corruption_is_not_claimed_verified_or_read_as_payload(self):
        self.fixture.apply();target=self.fixture.segments/self.store.archives[0]['filename']
        target.write_bytes(b'x'*target.stat().st_size)
        old=copy.deepcopy(self.store.archive_verification);opened=[];real_open=Path.open
        def guard(path,*args,**kwargs):
            opened.append(path);self.assertEqual(path,self.path);return real_open(path,*args,**kwargs)
        with patch.object(Path,'open',guard):report=self.store.inspect_storage()
        self.assertEqual(opened,[self.path,self.path]);self.assertTrue(report['archives']['references'][0]['size_matches'])
        self.assertFalse(report['contents_verified']);self.assertEqual(self.store.archive_verification,old)
        with self.assertRaises(ValueError):self.fixture.duplicates()

    def test_wrong_size_reference_is_explicit(self):
        self.fixture.apply();(self.fixture.segments/self.store.archives[0]['filename']).write_bytes(b'bad')
        self.assertFalse(self.store.inspect_storage()['archives']['references'][0]['size_matches'])

    def test_reparse_directory_never_enumerated(self):
        real=recovery._recovery_storage_stat
        def probe(path,**kw):
            return dict(state='redirected',bytes=None) if path==self.fixture.segments else real(path,**kw)
        with patch.object(recovery,'_recovery_storage_stat',side_effect=probe),patch.object(recovery.os,'scandir',side_effect=AssertionError('followed redirect')):
            report=self.store.inspect_storage()
        self.assertEqual(report['archives']['state'],'redirected');self.assertFalse(report['complete'])

    def test_file_reparse_attribute_rejected_without_following(self):
        from types import SimpleNamespace
        with patch.object(Path,'lstat',return_value=SimpleNamespace(st_mode=stat.S_IFREG,st_file_attributes=0x400,st_size=4)):
            self.assertEqual(recovery._recovery_storage_stat(Path('unused'))['state'],'redirected')

    def test_scan_permission_failure_has_explicit_partial_coverage(self):
        self.fixture.segments.mkdir()
        with patch.object(recovery.os,'scandir',side_effect=PermissionError('do not expose private path')):
            report=self.store.inspect_storage()['archives']
        self.assertEqual(report['stop_reason'],'scan_error');self.assertFalse(report['complete'])
        self.assertNotIn('private path',json.dumps(report))

    def test_time_budget_is_partial_not_complete(self):
        self.fixture.apply()
        with patch.object(recovery,'STORAGE_INSPECTION_SECONDS',0):report=self.store.inspect_storage()
        self.assertFalse(report['complete']);self.assertEqual(report['source_consistency'],'not_rechecked_time_budget')
        self.assertEqual(report['archives']['stop_reason'],'time_budget')

    def test_cancellation_propagates_without_changes(self):
        before=self.tree();count=0
        def cancel():
            nonlocal count
            count+=1
            if count==3:raise InterruptedError('cancelled')
        with self.assertRaises(InterruptedError):self.store.inspect_storage(check=cancel)
        self.assertEqual(self.tree(),before)

    def test_source_changed_during_scan_is_not_consistent(self):
        original=self.store._read_current_snapshot;calls=0
        def read():
            nonlocal calls
            calls+=1
            if calls==2:raise ValueError('changed')
            return original()
        with patch.object(self.store,'_read_current_snapshot',side_effect=read):report=self.store.inspect_storage()
        self.assertEqual(report['source_consistency'],'changed_or_unavailable');self.assertFalse(report['complete'])

    def test_initial_source_mismatch_rejects_before_enumeration(self):
        self.path.write_text('{}')
        with patch.object(recovery.os,'scandir',side_effect=AssertionError('unexpected scan')),self.assertRaises(ValueError):self.store.inspect_storage()

    def test_closed_owner_is_not_reopened(self):
        self.store.close();before=self.tree()
        with self.assertRaises(RuntimeError):self.store.inspect_storage()
        self.assertIsNone(self.store.lease);self.assertEqual(self.tree(),before)

    def test_limits_and_shared_command_contract(self):
        self.assertEqual(recovery.parse_arguments(COMMAND,[]),dict(limit=32))
        for value in ('1','64'):validate_command_arguments(COMMAND,[value])
        for args in (['0'],['65'],['1.0'],['1','2'],[1],['1\0']):
            with self.subTest(args=args),self.assertRaises(ValueError):validate_command_arguments(COMMAND,args)
        for value in (0,65,True,'2'):
            with self.subTest(value=value),self.assertRaises(ValueError):self.store.inspect_storage(value)
        self.assertTrue(command_failure_stops_batch(COMMAND))
        self.assertIn('limit=32',reviewed_command_description(COMMAND)['signature'])


if __name__=='__main__':unittest.main()
