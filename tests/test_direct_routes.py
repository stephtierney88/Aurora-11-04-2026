"""Guarded direct owner integration; fixed local files/Python, no live services."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from aurora_control_plane import control_plane_paths
from aurora_direct_routes import CLIENT_ID
from aurora_direct_files import read_direct_file
from aurora_worker_admission_owner import WorkerAdmissionOwner, validate_worker_journal
from tests.test_direct_contract import binding, request, wire
from tests.test_direct_process_lifecycle import open_exact
from tests.direct_process_lifecycle_fixture import identity

OWNED=[]
PROCESSES=[]


@unittest.skipUnless(os.name=='nt','Windows direct backends')
class DirectRoutesTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-direct-routes-270-')
        self.root=Path(self.temp.name);OWNED.append(str(self.root))
        self.workspace=self.root/'workspace';self.workspace.mkdir()
        self.admission=self.root/'admission';self.owners=[];self.pools=[];self.events=[]
        self.addCleanup(self.cleanup)
        self.b=binding();self.b.update(workspace_root=str(self.workspace),executables=[dict(id='python',path=sys.executable)])
        self.owner=self.open_owner();self.routes=self.owner.direct_routes
        self.routes.configure(wire(self.b),expected_revision=0)

    def open_owner(self, **options):
        owner=WorkerAdmissionOwner(self.admission,allow_direct=True,**options)
        self.owners.append(owner);return owner

    def cleanup(self):
        import _winapi
        for event in self.events:event.set()
        for owner in self.owners:owner.close()
        for pool in self.pools:pool.shutdown(wait=True)
        for owner in self.owners:self.assertTrue(owner.close())
        path=control_plane_paths(self.admission)['mutation_log']
        if path.exists():
            for line in path.read_text().splitlines():
                row=json.loads(line)
                if row.get('event')=='mutation_progress' and row['progress']['progress_id']=='direct_process_registered':
                    identity=row['progress']['payload']['process'];PROCESSES.append(dict(identity,root=str(self.root)))
                    handle=open_exact(identity)
                    if handle is not None:
                        try:self.assertEqual(_winapi.WaitForSingleObject(handle,3000),0)
                        finally:_winapi.CloseHandle(handle)
        self.temp.cleanup();self.assertFalse(self.root.exists())

    def read_request(self):
        p=self.workspace/'in.txt';p.write_bytes(b'selected fixture bytes')
        r=request();r['payload'].update(path='in.txt',expected_sha256=hashlib.sha256(p.read_bytes()).hexdigest())
        return r

    def write_request(self, *, replace_existing=False):
        r=request('write_file');r['payload'].update(path='out.txt',text='new fixture bytes')
        if replace_existing:
            (self.workspace/'out.txt').write_bytes(b'original fixture bytes')
            r['payload']['expected_sha256']=hashlib.sha256(b'original fixture bytes').hexdigest()
            self.b.update(revision=2,file_write_mode='in_place_with_backup')
            self.routes.configure(wire(self.b),expected_revision=1);r['binding_revision']=2
        return r

    def process_request(self, code="print('fixture output')"):
        r=request('run_process');r['payload'].update(argv=['-I','-S','-c',code],environment={},timeout_seconds=4)
        return r

    def stages(self):
        return self.routes.inspect('request-a').get('progress',[])

    def test_explicit_default_and_revision_checks(self):
        with WorkerAdmissionOwner(self.root/'legacy') as legacy:
            with self.assertRaises(RuntimeError):_=legacy.direct_routes
            self.assertNotIn('direct_enabled',legacy.summary())
        with self.assertRaises(TypeError):WorkerAdmissionOwner(self.root/'bad',allow_direct=1)
        with self.assertRaises(ValueError):self.routes.configure(wire(self.b),expected_revision=1)
        self.b.update(revision=2,mode='off');self.routes.configure(wire(self.b),expected_revision=1)
        with self.assertRaises(ValueError):self.routes.submit(wire(self.read_request()))
        self.assertEqual(self.owner.summary()['journal']['reserved_count'],0)

    def test_read_publishes_metadata_only_then_restart_returns_history(self):
        r=self.read_request();result=self.routes.submit(wire(r))
        self.assertEqual(result['output'],b'selected fixture bytes')
        self.assertTrue(result['receipt']['durable_completion'])
        self.assertEqual([p['progress_id'] for p in self.stages()],['direct_dispatch_entered','direct_result_observed'])
        text=control_plane_paths(self.admission)['mutation_log'].read_text()
        self.assertNotIn('selected fixture bytes',text)
        self.owner.close();self.owner=self.open_owner();self.routes=self.owner.direct_routes
        self.routes.configure(wire(self.b),expected_revision=0)
        with patch('aurora_direct_routes.read_direct_file',side_effect=AssertionError('no replay')):
            replay=self.routes.submit(wire(r))
        self.assertTrue(replay['receipt']['duplicate_suppressed']);self.assertIsNone(replay['output'])
        self.assertTrue(replay['receipt']['observation_is_historical'])
        self.assertEqual(len(self.stages()),2)

    def test_backup_registration_is_durable_before_creation(self):
        r=self.write_request(replace_existing=True)
        original=self.routes.journal.record_progress
        def record(value):
            if value['progress_id']=='direct_artifact_registered':
                row=value['payload']['artifact'];self.assertFalse(Path(row['path']).exists())
                self.assertFalse(row['verified'])
            return original(value)
        with patch.object(self.routes.journal,'record_progress',side_effect=record):
            result=self.routes.submit(wire(r),editor_state=lambda _:'clean')
        self.assertEqual(result['receipt']['status'],'file_written')
        artifact=self.stages()[1]['payload']['artifact']
        self.assertEqual(Path(artifact['path']).read_bytes(),b'original fixture bytes')
        self.assertEqual((self.workspace/'out.txt').read_bytes(),b'new fixture bytes')
        observed=self.stages()[2]['payload']['observation']
        self.assertTrue(observed['backup']['verified'])

    def test_unknown_editor_blocks_write_and_remains_uncertain(self):
        result=self.routes.submit(wire(self.write_request()))
        self.assertFalse(result['receipt']['terminal']);self.assertFalse((self.workspace/'out.txt').exists())
        self.assertEqual(self.routes.inspect('request-a')['terminal_receipt'],None)

    def test_process_registration_precedes_script_and_nonzero_exit_is_not_task_success(self):
        original=self.routes.journal.record_progress
        def record(value):
            if value['progress_id']=='direct_process_registered':self.assertFalse((self.workspace/'effect').exists())
            return original(value)
        r=self.process_request("from pathlib import Path;Path('effect').write_text('x');print('out');raise SystemExit(23)")
        with patch.object(self.routes.journal,'record_progress',side_effect=record):result=self.routes.submit(wire(r))
        self.assertEqual(result['receipt']['status'],'process_exited')
        self.assertEqual(result['receipt']['direct_evidence']['observed_details']['exit_code'],23)
        self.assertIsNone(result['receipt']['task_success']);self.assertIsNotNone(result['output'])

    def test_process_registration_write_failure_never_resumes(self):
        original=self.routes.journal.record_progress
        def record(value):
            if value['progress_id']=='direct_process_registered':
                original(value);raise OSError('lost acknowledgement')
            return original(value)
        r=self.process_request("open('effect','w').close()")
        with patch.object(self.routes.journal,'record_progress',side_effect=record):result=self.routes.submit(wire(r))
        self.assertFalse((self.workspace/'effect').exists());self.assertFalse(result['receipt']['terminal'])
        self.assertTrue(self.owner.summary()['faulted']);self.assertIsNone(result['output'])
        self.owner.close();self.owner=self.open_owner();self.routes=self.owner.direct_routes
        self.routes.configure(wire(self.b),expected_revision=0)
        result=self.routes.submit(wire(r))
        self.assertEqual(result['receipt']['admission_status'],'duplicate_uncertain')
        self.assertEqual(len(self.stages()),2)

    def test_backup_registration_failure_preserves_target(self):
        r=self.write_request(replace_existing=True);original=self.routes.journal.record_progress
        def record(value):
            if value['progress_id']=='direct_artifact_registered':raise OSError('storage unavailable')
            return original(value)
        with patch.object(self.routes.journal,'record_progress',side_effect=record):
            result=self.routes.submit(wire(r),editor_state=lambda _:'clean')
        self.assertEqual((self.workspace/'out.txt').read_bytes(),b'original fixture bytes')
        self.assertEqual(list(self.workspace.glob('.aurora-original-*')),[])
        self.assertFalse(result['receipt']['terminal'])

    def test_reservation_loss_faults_before_effect(self):
        original=self.routes.journal.reserve
        def reserve(*a,**kw):original(*a,**kw);raise OSError('lost admission acknowledgement')
        with patch.object(self.routes.journal,'reserve',side_effect=reserve):
            with self.assertRaises(OSError):self.routes.submit(wire(self.write_request()),editor_state=lambda _:'clean')
        self.assertTrue(self.owner.summary()['faulted']);self.assertFalse((self.workspace/'out.txt').exists())

    def test_dispatch_marker_loss_prevents_backend(self):
        original=self.routes.journal.record_progress
        def record(value):original(value);raise OSError('lost dispatch acknowledgement')
        with patch.object(self.routes.journal,'record_progress',side_effect=record),patch('aurora_direct_routes.read_direct_file',side_effect=AssertionError('no dispatch')):
            result=self.routes.submit(wire(self.read_request()))
        self.assertFalse(result['receipt']['current_dispatch']);self.assertFalse(result['receipt']['terminal'])

    def test_result_marker_loss_retains_effect_and_blocks_replay(self):
        original=self.routes.journal.record_progress
        def record(value):
            saved=original(value)
            if value['progress_id']=='direct_result_observed':raise OSError('lost result acknowledgement')
            return saved
        r=self.write_request()
        with patch.object(self.routes.journal,'record_progress',side_effect=record):
            result=self.routes.submit(wire(r),editor_state=lambda _:'clean')
        self.assertFalse(result['receipt']['terminal']);self.assertTrue((self.workspace/'out.txt').exists())
        self.owner.close();self.owner=self.open_owner();self.routes=self.owner.direct_routes
        self.routes.configure(wire(self.b),expected_revision=0)
        self.assertEqual(self.routes.submit(wire(r))['receipt']['admission_status'],'duplicate_uncertain')

    def test_terminal_write_before_ack_loss_reopens_as_historical_terminal(self):
        r=self.read_request();original=self.routes.journal.record_terminal
        def record(value):original(value);raise OSError('lost terminal acknowledgement')
        with patch.object(self.routes.journal,'record_terminal',side_effect=record):result=self.routes.submit(wire(r))
        self.assertFalse(result['receipt']['terminal']);self.assertIsNone(result['output'])
        self.owner.close();self.owner=self.open_owner();self.routes=self.owner.direct_routes
        self.routes.configure(wire(self.b),expected_revision=0)
        replay=self.routes.submit(wire(r));self.assertTrue(replay['receipt']['duplicate_suppressed'])
        self.assertIsNotNone(replay['receipt']['prior_direct_evidence']);self.assertIsNone(replay['output'])

    def test_precancel_is_terminal_not_dispatched(self):
        cancel=threading.Event();cancel.set()
        with patch('aurora_direct_routes.read_direct_file',side_effect=AssertionError('no dispatch')):
            result=self.routes.submit(wire(self.read_request()),cancel=cancel)
        self.assertEqual(result['receipt']['status'],'not_dispatched')
        self.assertTrue(result['receipt']['terminal']);self.assertFalse(result['receipt']['current_dispatch'])

    def test_late_binding_change_withholds_read(self):
        r=self.read_request()
        def read(*a,**kw):
            result=read_direct_file(*a,**kw);self.b['revision']=2
            self.routes.configure(wire(self.b),expected_revision=1);return result
        with patch('aurora_direct_routes.read_direct_file',side_effect=read):result=self.routes.submit(wire(r))
        self.assertFalse(result['receipt']['terminal']);self.assertIsNone(result['output'])
        self.assertFalse(result['receipt']['direct_evidence']['owner_current'])

    def test_mismatched_output_or_evidence_never_delivers(self):
        r=self.read_request()
        def read(*a,**kw):return replace(read_direct_file(*a,**kw),content=b'wrong')
        with patch('aurora_direct_routes.read_direct_file',side_effect=read):result=self.routes.submit(wire(r))
        self.assertFalse(result['receipt']['terminal']);self.assertIsNone(result['output'])

    def test_cancel_after_commit_withholds_delivery_without_forgetting_commit(self):
        cancel=threading.Event();original=self.routes.journal.record_terminal
        def record(value):saved=original(value);cancel.set();return saved
        with patch.object(self.routes.journal,'record_terminal',side_effect=record):
            result=self.routes.submit(wire(self.read_request()),cancel=cancel)
        self.assertTrue(result['receipt']['durable_completion']);self.assertIsNone(result['output'])
        self.assertEqual(result['receipt']['delivery_status'],'withheld_after_commit')

    def test_owner_close_cancels_and_drains_before_releasing_gate(self):
        entered=threading.Event();release=threading.Event();self.events.append(release)
        original=self.routes.journal.record_progress
        def record(value):
            saved=original(value)
            if value['progress_id']=='direct_process_registered':entered.set()
            return saved
        pool=ThreadPoolExecutor(max_workers=1);self.pools.append(pool)
        with patch.object(self.routes.journal,'record_progress',side_effect=record):
            future=pool.submit(self.routes.submit,wire(self.process_request('import time;time.sleep(15)')))
            self.assertTrue(entered.wait(3));self.owner.close()
            result=future.result(timeout=6)
        self.assertFalse(result['receipt']['terminal']);self.assertTrue(self.owner.summary()['closed'])

    def test_pending_same_agent_rejected_without_second_admission(self):
        entered=threading.Event();release=threading.Event();self.events.append(release)
        r=self.read_request()
        def read(*a,**kw):entered.set();release.wait(3);return read_direct_file(*a,**kw)
        pool=ThreadPoolExecutor(max_workers=1);self.pools.append(pool)
        with patch('aurora_direct_routes.read_direct_file',side_effect=read):
            future=pool.submit(self.routes.submit,wire(r));self.assertTrue(entered.wait(2))
            other=dict(r,request_id='other-request')
            with self.assertRaises(RuntimeError):self.routes.submit(wire(other))
            self.assertIsNone(self.routes.inspect('other-request'));release.set();self.assertTrue(future.result(4)['receipt']['terminal'])

    def test_default_reopen_refuses_direct_journal_and_changed_ids_conflict(self):
        r=self.read_request();self.routes.submit(wire(r));changed=json.loads(wire(r));changed['payload']['limit']=20
        self.assertEqual(self.routes.submit(wire(changed))['receipt']['status'],'request_conflict')
        self.owner.close()
        with self.assertRaises(ValueError):WorkerAdmissionOwner(self.admission)
        validate_worker_journal(self.admission,allow_direct=True)

    def test_fresh_python_owner_reads_persisted_uncertainty_without_execution(self):
        r=self.read_request()
        with patch('aurora_direct_routes.read_direct_file',side_effect=OSError('fixture interrupted')):
            self.routes.submit(wire(r))
        self.owner.close()
        code="""import json,sys
sys.path.insert(0,sys.argv[1])
from aurora_worker_admission_owner import WorkerAdmissionOwner
with WorkerAdmissionOwner(sys.argv[2],allow_direct=True) as owner:
 owner.direct_routes.configure(sys.argv[3].encode(),expected_revision=0)
 result=owner.direct_routes.submit(sys.argv[4].encode())
 print(json.dumps({'decision':result['receipt']['admission_status'],'output':result['output'],'stages':len(owner.direct_routes.inspect('request-a')['progress'])}))
"""
        child=subprocess.Popen([sys.executable,'-I','-c',code,str(Path(__file__).resolve().parents[1]),str(self.admission),wire(self.b).decode(),wire(r).decode()],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            env={'SYSTEMROOT':os.environ['SYSTEMROOT']},creationflags=subprocess.CREATE_NO_WINDOW)
        PROCESSES.append(dict(identity(int(child._handle),child.pid),root=str(self.root)))
        try:
            stdout,stderr=child.communicate(timeout=8)
            self.assertEqual(child.returncode,0,stderr.decode(errors='replace'))
            self.assertEqual(json.loads(stdout),dict(decision='duplicate_uncertain',output=None,stages=2))
        finally:
            if child.poll() is None:child.kill();child.wait(timeout=3)
            child.stdout.close();child.stderr.close()

    def test_direct_and_provider_share_journal_with_separate_client_identity(self):
        from tests.test_provider_admission_owner import configure
        self.owner.close();self.owner=self.open_owner(allow_providers=True);self.routes=self.owner.direct_routes
        self.routes.configure(wire(self.b),expected_revision=0);configure(self.owner,self.root)
        self.assertIs(self.routes.journal,self.owner.provider_routes.journal)
        self.routes.submit(wire(self.read_request()))
        def fake(request,signal):return dict(correlation=request['correlation'],output_text='fake',usage=None,reported_model='fixture-model')
        result=self.owner.provider_routes.submit('a',expected_revision=1,task_id='job-a',request_id='request-a',input_text='fixture',adapter=fake)
        self.assertEqual(result['output_text'],'fake')
        self.assertEqual(self.owner.summary()['journal']['reserved_count'],2)
        self.owner.close();validate_worker_journal(self.admission,allow_providers=True,allow_direct=True)

    def test_shared_fault_blocks_new_sibling_calls(self):
        self.owner._coordinator.faulted=True
        with self.assertRaises(RuntimeError):self.routes.submit(wire(self.read_request()))
        self.assertIsNone(self.routes.inspect('request-a'))
        self.owner._coordinator.faulted=False;self.routes.faulted=True
        with self.assertRaises(RuntimeError):self.owner.submit(None,{},agent_id='other',task_id='other')

    def test_concurrent_agents_keep_output_and_cancellation_separate(self):
        b=dict(self.b,agent_id='agent-b',binding_id='binding-b')
        self.routes.configure(wire(b),expected_revision=0)
        read=self.read_request();read.update(agent_id='agent-b',binding_id='binding-b',request_id='request-b',job_id='job-b')
        entered=threading.Event();original=self.routes.journal.record_progress
        def record(value):
            saved=original(value)
            if value['progress_id']=='direct_process_registered':entered.set()
            return saved
        pool=ThreadPoolExecutor(max_workers=1);self.pools.append(pool)
        with patch.object(self.routes.journal,'record_progress',side_effect=record):
            running=pool.submit(self.routes.submit,wire(self.process_request('import time;time.sleep(15)')))
            self.assertTrue(entered.wait(3))
            result=self.routes.submit(wire(read));self.routes.cancel('agent-a')
            stopped=running.result(timeout=6)
        self.assertEqual(result['output'],b'selected fixture bytes');self.assertTrue(result['receipt']['terminal'])
        self.assertFalse(stopped['receipt']['terminal']);self.assertIsNone(stopped['output'])


if __name__=='__main__':unittest.main()
