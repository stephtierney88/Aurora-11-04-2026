"""WB1a guarded local NTFS roots and one shared direct runtime delivery slot."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from aurora_direct_contract import prepare_direct_request
from aurora_direct_files import (DirectReadError,DirectReadGuard,_WindowsFiles,checked_directory_identity,
                                 ScopedChecks,chain_checks,directory_probe,
                                inspect_direct_directory,retain_direct_directory,read_direct_file)
from aurora_runtime_work import WorkCancelled
from tests import test_direct_runtime as fixtures
from tests.test_direct_contract import wire


@unittest.skipUnless(os.name=='nt','Scoped direct read uses qualified Windows NTFS handles')
class ScopedReadTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.DirectRuntimeTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.service=self.base.select();self.workspace=inspect_direct_directory(self.base.workspace);self.receipts=inspect_direct_directory(self.base.state)

    def kwargs(self,**changes):
        args=dict(expected_service_id=self.service.service_id,expected_binding_sha256=hashlib.sha256(self.service.raw).hexdigest(),
                  workspace_identity=self.workspace,receipt_identity=self.receipts,check_association=lambda:None)
        args.update(changes);return args

    def call(self,r=None,**changes):
        return self.service.run_scoped_read(wire(r or self.base.read_request()),self.base.domain.token(),**self.kwargs(**changes))

    def owned_move(self,source,dest):
        root=self.base.root.resolve();self.assertTrue(source.resolve().is_relative_to(root));self.assertTrue(dest.resolve().is_relative_to(root))
        source.rename(dest)

    def test_scoped_result_preserves_legacy_cache_and_shared_owners(self):
        legacy=self.base.read_request(b'legacy');legacy['request_id']='legacy';self.base.run_request(legacy)
        owner=self.service.owner;executor=self.service.executor;receipt=deepcopy(self.service.result)
        scoped=self.base.read_request(b'scoped exact bytes');scoped['request_id']='scoped'
        result=self.call(scoped)
        self.assertEqual(result['output'],b'scoped exact bytes');self.assertTrue(result['receipt']['durable_completion'])
        self.assertFalse(result['durable_chat_publication']);self.assertEqual(result['output_destination'],'scoped_caller_only')
        self.assertEqual(self.service.output,b'legacy');self.assertEqual(self.service.result,receipt)
        self.assertIs(self.service.owner,owner);self.assertIs(self.service.executor,executor)
        self.assertEqual(self.service.read('legacy',hashlib.sha256(b'legacy').hexdigest(),0,6)['output']['text'],'legacy')

    def test_foreign_service_binding_and_operation_reject_before_owner(self):
        request=self.base.read_request()
        with patch.object(_WindowsFiles,'open_directory_lease',side_effect=AssertionError('must not acquire handles')):
            for change in (dict(expected_service_id='old-service'),dict(expected_binding_sha256='0'*64)):
                with self.subTest(change=change),self.assertRaises(ValueError):self.call(request,**change)
            with self.assertRaises(ValueError):self.call(self.base.process_request())
        self.assertIsNone(self.service.owner);self.assertIsNone(self.service.executor);self.assertFalse(list(self.base.state.iterdir()))

    def test_wrong_root_ids_reject_before_admission_or_content(self):
        request=self.base.read_request()
        for field,identity in (('workspace_identity',self.workspace),('receipt_identity',self.receipts)):
            with self.subTest(field=field),patch.object(_WindowsFiles,'read',side_effect=AssertionError('no content')):
                with self.assertRaisesRegex(DirectReadError,'directory_identity_changed'):
                    self.call(request,**{field:dict(identity,file_id=identity['file_id']+1)})
        self.assertIsNone(self.service.owner);self.assertFalse(list(self.base.state.iterdir()))

    def test_identical_replacement_workspace_rejects_but_legacy_semantics_remain(self):
        request=self.base.read_request(b'same bytes');old=self.base.root/'old-workspace'
        self.owned_move(self.base.workspace,old);self.base.workspace.mkdir();(self.base.workspace/'input.txt').write_bytes(b'same bytes')
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no content')):
            with self.assertRaisesRegex(DirectReadError,'directory_identity_changed'):self.call(request)
        self.assertIsNone(self.service.owner);self.assertTrue(self.base.run_request(request)['success'])

    def test_replaced_receipt_directory_is_not_acquired(self):
        request=self.base.read_request();self.owned_move(self.base.state,self.base.root/'old-receipts');self.base.state.mkdir()
        with self.assertRaisesRegex(DirectReadError,'directory_identity_changed'):self.call(request)
        self.assertIsNone(self.service.owner);self.assertFalse(list(self.base.state.iterdir()))

    def test_only_strict_parents_use_the_component_callback(self):
        visits=[]
        full=lambda:visits.append('full')
        probes=chain_checks(lambda:visits.append('local'),
                            ScopedChecks(full,lambda:visits.append('ancestor')))
        workspace=self.base.workspace
        for node in (workspace,workspace/'sub',workspace/'sub'/'file.txt',workspace.parent/'other'):
            visits.clear()
            directory_probe(probes,node,workspace)()
            self.assertEqual(visits,['local','full'])
        for parent in workspace.parents:
            visits.clear()
            directory_probe(probes,parent,workspace)()
            self.assertEqual(visits,['local','ancestor'])
            self.assertIs(directory_probe(full,parent,workspace),full)
        with self.assertRaises(TypeError):ScopedChecks(full,None)
        with self.assertRaises(ValueError):
            directory_probe(chain_checks(full,ScopedChecks(full,lambda:True)),workspace.parent,workspace)()

    def test_each_walk_rechecks_the_root_including_release(self):
        checks=[]
        full=lambda:checks.append('root')
        probes=ScopedChecks(full,lambda:checks.append('ancestor'))
        with retain_direct_directory(self.base.workspace,expected_identity=self.workspace,check=probes) as lease:
            lease.verify()
        walk=['ancestor']*len(self.base.workspace.parents)+['root']
        self.assertEqual(checks,['root']+walk*4)
        checks.clear()
        with retain_direct_directory(self.base.workspace,expected_identity=self.workspace,check=full) as lease:
            lease.verify()
        self.assertEqual(checks,['root']*(1+len(walk)*4))

    def test_ancestor_cancellation_stops_before_service_acquisition(self):
        reached=[]
        def cancel():
            reached.append(True)
            self.base.domain.cancel('ancestor traversal')
        with self.assertRaises(WorkCancelled):
            self.call(check_association=ScopedChecks(lambda:None,cancel))
        self.assertEqual(reached,[True]);self.assertIsNone(self.service.owner)
        self.assertFalse(self.service.status()['busy'])
        self.owned_move(self.base.workspace,self.base.root/'released')

    def test_failed_root_recheck_cannot_open_service_or_disclose_output(self):
        walked=[]
        def root():
            if walked:raise ValueError('association changed')
        with self.assertRaisesRegex(ValueError,'association changed'):
            self.call(check_association=ScopedChecks(root,lambda:walked.append(True)))
        self.assertTrue(walked)
        self.assertIsNone(self.service.owner);self.assertIsNone(self.service.output)
        self.owned_move(self.base.state,self.base.root/'released')

    def test_directory_lease_blocks_rename_and_releases_on_exit(self):
        with retain_direct_directory(self.base.workspace,expected_identity=self.workspace) as retained:
            self.assertEqual(retained.identity(),self.workspace)
            with self.assertRaises(OSError):self.owned_move(self.base.workspace,self.base.root/'moved')
            (self.base.workspace/'sibling.txt').write_text('unrelated sibling changes are allowed');retained.verify()
        with self.assertRaisesRegex(DirectReadError,'directory_lease_closed'):retained.verify()
        self.owned_move(self.base.workspace,self.base.root/'moved')

    def test_real_junction_before_and_below_selected_root_stops_before_bytes(self):
        import _winapi
        workspace=self.base.workspace
        target=workspace/'ordinary'
        (target/'child').mkdir(parents=True)
        (target/'child'/'input.txt').write_bytes(b'protected')
        link=workspace/'alias'
        request=self.base.read_request(b'protected')
        request['payload']['path']='alias/child/input.txt'
        plan=prepare_direct_request(wire(request),binding_raw=self.service.raw)
        probes=ScopedChecks(lambda:None,lambda:None)
        self.assertTrue(target.resolve().is_relative_to(self.base.root.resolve()))
        self.assertEqual(link.parent.resolve(),workspace.resolve())
        _winapi.CreateJunction(str(target),str(link))
        try:
            with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no bytes')) as read:
                with self.assertRaisesRegex(DirectReadError,'ordinary_disk_node_required'):
                    with retain_direct_directory(link/'child',check=probes):
                        self.fail('Leased a redirected parent.')
                with self.assertRaisesRegex(DirectReadError,'ordinary_disk_node_required'):
                    read_direct_file(plan,current_binding=lambda:self.service.raw,check=probes,
                                     expected_workspace_identity=self.workspace)
                read.assert_not_called()
        finally:
            link.rmdir()
        self.assertEqual((target/'child'/'input.txt').read_bytes(),b'protected')

    def test_backend_checks_selected_root_before_reading_content(self):
        request=self.base.read_request();plan=prepare_direct_request(wire(request),binding_raw=self.service.raw)
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no content')):
            with self.assertRaisesRegex(DirectReadError,'workspace_root_identity_changed'):
                read_direct_file(plan,current_binding=lambda:self.service.raw,check=lambda:None,
                    expected_workspace_identity=dict(self.workspace,file_id=self.workspace['file_id']+1))
        self.assertEqual(read_direct_file(plan,current_binding=lambda:self.service.raw,check=lambda:None).content,b'known selected text')

    def test_invalid_identity_and_guard_are_inert(self):
        for bad in ({},dict(volume_serial=True,file_id=1),dict(volume_serial=0,file_id=0),dict(volume_serial=0,file_id=1,extra=2)):
            with self.subTest(bad=bad),self.assertRaises(ValueError):checked_directory_identity(bad)
        with self.assertRaises(TypeError):DirectReadGuard(0,1,None)
        with self.assertRaises(ValueError):self.call(check_association=lambda:False)
        self.assertIsNone(self.service.owner)

    def test_association_callbacks_run_without_runtime_or_route_lock(self):
        observed=[]
        def check():
            self.assertFalse(self.service.lock._is_owned())
            if self.service.commands is not None:self.assertFalse(self.service.commands.routes._lock._is_owned())
            observed.append(True)
        self.assertIsNotNone(self.call(check_association=check)['output']);self.assertGreater(len(observed),3)

    def test_cancel_during_read_withholds_scoped_output_and_releases_handles(self):
        request=self.base.read_request(b'x'*150000);original=_WindowsFiles.read;calls=[]
        def read(api,handle,count):
            data=original(api,handle,count)
            if not calls:calls.append(True);self.base.domain.cancel('fixture cancellation')
            return data
        with patch.object(_WindowsFiles,'read',read),self.assertRaises(WorkCancelled):self.call(request)
        self.assertIsNone(self.service.output);self.assertFalse(self.service.status()['busy'])
        self.owned_move(self.base.workspace,self.base.root/'released')

    def test_changed_association_during_io_withholds_output(self):
        request=self.base.read_request(b'x'*150000);original=_WindowsFiles.read;current=[True]
        def read(api,handle,count):data=original(api,handle,count);current[0]=False;return data
        def check():
            if not current[0]:raise ValueError('association changed')
        with patch.object(_WindowsFiles,'read',read),self.assertRaisesRegex(ValueError,'association changed'):
            self.call(request,check_association=check)
        self.assertIsNone(self.service.output)

    def test_roots_remain_held_through_terminal_recording(self):
        self.service._open();journal=self.service.owner.direct_routes.journal;record=journal.record_terminal;attempts=[]
        def terminal(receipt):
            for source,name in ((self.base.workspace,'moved-workspace'),(self.base.state,'moved-receipts')):
                with self.assertRaises(OSError):self.owned_move(source,self.base.root/name)
                attempts.append(True)
            return record(receipt)
        with patch.object(journal,'record_terminal',terminal):self.assertIsNotNone(self.call()['output'])
        self.assertEqual(len(attempts),2)

    def test_late_association_change_preserves_terminal_but_withholds_bytes(self):
        self.service._open();journal=self.service.owner.direct_routes.journal;record=journal.record_terminal;current=[True]
        def terminal(receipt):result=record(receipt);current[0]=False;return result
        def check():
            if not current[0]:raise ValueError('association retired after read')
        request=self.base.read_request()
        with patch.object(journal,'record_terminal',terminal),self.assertRaisesRegex(ValueError,'association retired'):
            self.call(request,check_association=check)
        stored=self.service.commands.inspect(request['request_id'])['record']
        self.assertIsNotNone(stored['terminal_receipt']);self.assertIsNone(self.service.output)

    def test_duplicate_and_restart_do_not_restore_or_reread_output(self):
        request=self.base.read_request();first=self.call(request);self.assertIsNotNone(first['output'])
        (self.base.workspace/'input.txt').write_bytes(b'changed after completed read')
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('duplicate cannot reread')):
            duplicate=self.call(request)
            self.assertIsNone(duplicate['output']);self.assertTrue(duplicate['receipt']['duplicate_suppressed'])
            old_id=self.service.service_id;self.assertTrue(self.service.close());self.service=self.base.select()
            self.assertNotEqual(old_id,self.service.service_id)
            with self.assertRaises(ValueError):self.call(request,expected_service_id=old_id)
            restarted=self.call(request);self.assertIsNone(restarted['output']);self.assertTrue(restarted['receipt']['duplicate_suppressed'])

    def test_changed_arguments_conflict_under_same_request_id(self):
        request=self.base.read_request();self.call(request);request['payload']['offset']=1
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('conflict cannot read')):
            result=self.call(request)
        self.assertIsNone(result['output']);self.assertNotEqual(result['receipt'].get('status'),'file_read')

    def test_lost_terminal_ack_never_restores_bytes_on_reopen(self):
        self.service._open();journal=self.service.owner.direct_routes.journal;record=journal.record_terminal;request=self.base.read_request()
        def lost(receipt):record(receipt);raise OSError('ack lost')
        with patch.object(journal,'record_terminal',lost),self.assertRaises(ValueError):self.call(request)
        self.assertIsNone(self.service.output);self.service.close();self.service=self.base.select()
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no replay')):
            result=self.call(request)
        self.assertTrue(result['receipt']['duplicate_suppressed']);self.assertIsNone(result['output'])

    def test_slot_stays_busy_after_worker_done_until_legacy_delivery(self):
        request=self.base.read_request();release=threading.Event();original=_WindowsFiles.read;observed=[]
        def read(api,handle,count):
            if not release.wait(3):raise RuntimeError('fixture release timed out')
            return original(api,handle,count)
        other=deepcopy(request);other['request_id']='other'
        def control():
            if observed:return
            release.set();self.service.future.result(timeout=2)
            self.assertTrue(self.service.status()['busy'])
            with self.assertRaises(ValueError):self.service.run(wire(other),self.base.domain.token())
            observed.append(True)
        with patch.object(_WindowsFiles,'read',read):result=self.service.run(wire(request),self.base.domain.token(),control)
        self.assertEqual(len(observed),1);self.assertEqual(result['receipt']['status'],'file_read');self.assertFalse(self.service.status()['busy'])

    def test_scoped_and_legacy_calls_share_the_slot(self):
        request=self.base.read_request();release=threading.Event();original=_WindowsFiles.read;observed=[]
        def read(api,handle,count):
            if not release.wait(3):raise RuntimeError('fixture release timed out')
            return original(api,handle,count)
        other=deepcopy(request);other['request_id']='blocked-other'
        def control():
            if observed:return
            with self.assertRaises(ValueError):self.call(other)
            release.set();self.service.future.result(timeout=2)
            with self.assertRaises(ValueError):self.service.run(wire(other),self.base.domain.token())
            observed.append(True)
        with patch.object(_WindowsFiles,'read',read):result=self.call(request,service_control=control)
        self.assertEqual(len(observed),1);self.assertEqual(result['output'],b'known selected text');self.assertIsNone(self.service.output)

    def test_executor_submission_failure_releases_reservation(self):
        request=self.base.read_request()
        with patch('aurora_direct_runtime.ThreadPoolExecutor.submit',side_effect=RuntimeError('fixture failure')):
            with self.assertRaisesRegex(RuntimeError,'fixture failure'):self.call(request)
        self.assertIsNone(self.service.active_call);self.assertFalse(self.service.status()['busy']);self.assertIsNotNone(self.call(request)['output'])

    def test_cancelled_worker_retains_draining_slot_until_handles_release(self):
        request=self.base.read_request();release=threading.Event();entered=threading.Event();original=_WindowsFiles.read
        self.addCleanup(release.set)
        def read(api,handle,count):
            entered.set()
            if not release.wait(8):raise RuntimeError('fixture release timed out')
            return original(api,handle,count)
        def control():
            if entered.is_set():self.base.domain.cancel('cancel blocked read')
        with patch.object(_WindowsFiles,'read',read):
            with self.assertRaises(WorkCancelled):self.call(request,service_control=control)
            self.assertTrue(self.service.status()['busy'])
            with self.assertRaises(ValueError):self.service.run(wire(request),self.base.domain.token())
            release.set()
            try:self.service.future.result(timeout=3)
            except WorkCancelled:pass
        self.assertFalse(self.service.status()['busy']);self.owned_move(self.base.workspace,self.base.root/'released')
