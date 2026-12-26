"""Real process trees and supervisor faults; no live Aurora/native operations."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from aurora_direct_contract import prepare_direct_request
from aurora_direct_process import DirectProcessError, _WindowsJob, run_direct_process
from aurora_runtime_work import CancellationDomain
from aurora_control_plane import MutationAdmissionJournal
from tests.test_direct_contract import binding, request, wire
from tests.direct_process_lifecycle_fixture import identity

FIXTURE = Path(__file__).with_name('direct_process_lifecycle_fixture.py').resolve()
OWNED = []
PROCESSES = []
RESCUES = []


def open_exact(record):
    import _winapi
    try:
        handle = _winapi.OpenProcess(0x100001 | 0x1000, False, record['pid'])
    except OSError as error:
        if error.winerror == 87:
            return None
        raise
    if identity(handle, record['pid']) != {k:record[k] for k in ('pid', 'started_at_epoch')}:
        _winapi.CloseHandle(handle)
        return None  # Original gone; never act on a reused PID.
    return handle


@unittest.skipUnless(os.name == 'nt', 'Windows process lifecycle qualification')
class DirectProcessLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-process-lifecycle-269-')
        self.root = Path(self.temp.name)
        OWNED.append(str(self.root))
        self.records = {}
        self.addCleanup(self.cleanup)
        self.b = binding()
        self.b.update(workspace_root=str(self.root), executables=[dict(id='python', path=sys.executable)])
        self.b['limits'].update(timeout_seconds=10, max_output_bytes=65536)
        self.domain = CancellationDomain()
        self.token = self.domain.token()

    def remember(self, record, root=None):
        key = (record['pid'], record['started_at_epoch'])
        self.records[key] = record
        if not any((r['pid'], r['started_at_epoch']) == key for r in PROCESSES):
            PROCESSES.append(dict(record, root=str(root or self.root)))

    def collect(self):
        for path in self.root.glob('*.json'):
            try:record = json.loads(path.read_text())
            except (OSError, ValueError):continue
            if isinstance(record,dict) and 'pid' in record:
                self.remember(record)

    def cleanup(self):
        import _winapi
        self.collect()
        leaked = []
        for record in self.records.values():
            handle = open_exact(record)
            if handle is None:continue
            try:
                if _winapi.WaitForSingleObject(handle, 2000) != 0:
                    leaked.append(record)
                    RESCUES.append(dict(record, root=str(self.root)))
                    _winapi.TerminateProcess(handle, 99)
                    _winapi.WaitForSingleObject(handle, 2000)
            finally:_winapi.CloseHandle(handle)
        self.temp.cleanup()
        self.assertFalse(self.root.exists())
        self.assertEqual(leaked, [], 'Owned fixture needed rescue; not product cleanup success.')

    def plan(self, *, delay=.1, behavior='normal', timeout=5, code=None):
        r = request('run_process')
        argv = ['-I', '-S', str(FIXTURE), 'node', str(self.root), '--delay', str(delay), '--behavior', behavior]
        if code is not None:argv = ['-I', '-S', '-c', code]
        r['payload'].update(argv=argv, timeout_seconds=timeout, max_output_bytes=65536, environment={})
        return prepare_direct_request(wire(r), binding_raw=wire(self.b))

    def run_job(self, plan=None, *, check=None, register=None):
        return run_direct_process(plan or self.plan(), current_binding=lambda: wire(self.b),
            check=check or self.token.check, register_process=register or self.remember)

    def output(self, result):
        return base64.b64decode(json.loads(result.output)['streams']['stdout']['prefix_base64'])

    def wait_file(self, path, seconds=5):
        deadline = time.monotonic()+seconds
        while time.monotonic()<deadline:
            try:return json.loads(path.read_text())
            except (OSError, ValueError):time.sleep(.01)
        self.fail('Timed out waiting for owned fixture '+path.name)

    def test_root_exit_waits_for_child_and_grandchild_output_and_exit(self):
        result = self.run_job()
        self.collect()
        self.assertEqual(len(self.records), 3)
        for n in range(3):self.assertIn(f'node-{n}'.encode(), self.output(result))
        self.assertTrue(json.loads(result.observation)['cleanup_complete'])

    def test_closed_child_pipes_do_not_fake_tree_completion(self):
        with self.assertRaises(DirectProcessError) as error:
            # Three interpreter starts can exceed 0.6s under a full regression run.
            # Still time out far before the live descendants' 15s sleep; retain
            # all EOF/root-exit/tree assertions rather than retrying the test.
            self.run_job(self.plan(delay=15, behavior='closed_pipes', timeout=2))
        observed = json.loads(error.exception.result.observation)
        self.assertEqual(error.exception.reason, 'timeout')
        self.assertEqual(observed['exit_code'], 0)
        self.assertTrue(observed['stdout_eof'] and observed['stderr_eof'])
        self.collect();self.assertEqual(len(self.records), 3)

    def test_cancel_tree_after_all_three_start(self):
        def check():
            if (self.root/'node-2.json').exists():self.domain.cancel('fixture-tree')
            self.token.check()
        with self.assertRaises(DirectProcessError) as error:
            self.run_job(self.plan(delay=15, behavior='hold_root'), check=check)
        self.assertEqual(error.exception.reason, 'cancelled')
        self.collect();self.assertEqual(len(self.records), 3)

    def test_two_jobs_overlap_and_cancelling_a_does_not_stop_b(self):
        barrier = threading.Barrier(2, timeout=3)
        seen = []
        lock = threading.Lock()
        def register(record):
            with lock:self.remember(record);seen.append(record)
            barrier.wait()
        token_a = self.domain.token()
        def check_a():
            if (self.root/'a'/'started').exists() and (self.root/'b'/'started').exists():self.domain.cancel('only-a')
            token_a.check()
        a = self.plan(code="from pathlib import Path;import time;Path('started').write_text('a');print('a',flush=True);time.sleep(15)")
        b = self.plan(code="from pathlib import Path;import time;Path('started').write_text('b');time.sleep(.4);print('b-finished')")
        # Distinct frozen owners, workspaces, job/request IDs and directories.
        av=json.loads(a.wire);bv=json.loads(b.wire)
        for name,value in [('a',av),('b',bv)]:
            (self.root/name).mkdir()
            value['binding'].update(agent_id='agent-'+name,workspace_id='workspace-'+name,
                                    workspace_root=str(self.root/name))
            value['request'].update(request_id='request-'+name,job_id='job-'+name)
            value['request'].update(agent_id='agent-'+name,workspace_id='workspace-'+name)
        a=prepare_direct_request(wire(av['request']),binding_raw=wire(av['binding']))
        b=prepare_direct_request(wire(bv['request']),binding_raw=wire(bv['binding']))
        def execute(plan, binding_value, check):
            return run_direct_process(plan,current_binding=lambda:wire(binding_value),check=check,register_process=register)
        with ThreadPoolExecutor(max_workers=2) as pool:
            fa=pool.submit(execute,a,av['binding'],check_a)
            fb=pool.submit(execute,b,bv['binding'],lambda:None)
            with self.assertRaises(DirectProcessError):fa.result(timeout=7)
            result=fb.result(timeout=7)
        self.assertEqual(len(seen),2)
        self.assertEqual(self.output(result).strip(),b'b-finished')

    def test_supervisor_death_before_registration_after_registration_and_running(self):
        import _winapi
        for gate in ('created','registered','running'):
            with self.subTest(gate=gate):
                # Each independent supervisor gets a new exact owned root.
                with tempfile.TemporaryDirectory(prefix='aurora-process-lifecycle-269-') as directory:
                    root=Path(directory);OWNED.append(directory)
                    supervisor=subprocess.Popen([sys.executable,'-I','-S',str(FIXTURE),'supervisor',directory,'--gate',gate],
                        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,
                        env={},creationflags=subprocess.CREATE_NO_WINDOW)
                    held=[]
                    try:
                        self.remember(identity(int(supervisor._handle),supervisor.pid), root)
                        target=root/('node-2.json' if gate=='running' else 'gate.json')
                        self.wait_file(target)
                        for path in root.glob('*.json'):
                            row=self.wait_file(path)
                            if 'pid' not in row:continue
                            self.remember(row, root)
                            handle=open_exact(row)
                            if handle is not None:held.append(handle)
                        self.assertGreaterEqual(len(held),2)
                        if gate!='running':self.assertFalse((root/'node-0.json').exists())
                        supervisor.terminate();supervisor.wait(timeout=3)
                        for handle in held:self.assertEqual(_winapi.WaitForSingleObject(handle,3000),0)
                        intent=self.wait_file(root/'intent.json')['text']
                        journal=MutationAdmissionJournal(root/'journal')
                        with patch.object(_WindowsJob,'launch',side_effect=AssertionError('no replay')):
                            self.assertEqual(journal.reserve(intent,client_id='direct-lifecycle-fixture',
                                request_id='request-a')['decision'],'duplicate_uncertain')
                            self.assertEqual(journal.reserve(intent+'changed',client_id='direct-lifecycle-fixture',
                                request_id='request-a')['decision'],'request_conflict')
                    finally:
                        if supervisor.poll() is None:supervisor.kill();supervisor.wait(timeout=3)
                        for handle in held:_winapi.CloseHandle(handle)
                        supervisor.stderr.close()
                    self.assertEqual(list(root.glob('.aurora-stdin-*')),[])
                self.assertFalse(root.exists())

    def test_close_ack_loss_is_uncertain_and_all_handles_get_one_attempt(self):
        original = _WindowsJob.close
        calls=[]
        def close(job):
            thread=job.thread
            close_handle=job.win.CloseHandle
            def lost_ack(handle):
                calls.append(handle)
                close_handle(handle)
                if handle==thread:raise OSError('synthetic lost close acknowledgement')
            with patch.object(job.win,'CloseHandle',lost_ack):original(job)
        with patch.object(_WindowsJob,'close',close):
            with self.assertRaises(DirectProcessError) as error:self.run_job()
        self.assertFalse(json.loads(error.exception.result.observation)['cleanup_complete'])
        self.assertEqual(json.loads(error.exception.result.evidence)['kind'],'unknown')
        self.assertEqual(len(calls),3)
        self.assertEqual(len(set(calls)),3)

    def test_termination_ack_loss_uses_job_close_without_success_claim(self):
        original = _WindowsJob.stop
        def stop(job):
            original(job)
            raise OSError('synthetic stop acknowledgement loss')
        with patch.object(_WindowsJob,'stop',stop):
            with self.assertRaises(DirectProcessError) as error:
                self.run_job(self.plan(delay=15,behavior='hold_root',timeout=.5))
        self.assertFalse(json.loads(error.exception.result.observation)['cleanup_complete'])

    def test_creation_membership_precedes_verification_callback(self):
        original = _WindowsJob.assign
        observed=[]
        def verify(job):
            self.assertTrue(job.assigned)
            self.assertEqual(job.active(),1)
            self.assertFalse((self.root/'node-0.json').exists())
            original(job);observed.append(True)
        with patch.object(_WindowsJob,'assign',verify):self.run_job()
        self.assertEqual(observed,[True])

    def test_termination_failure_still_closes_owned_job_and_kills_tree(self):
        def ready_then_cancel():
            self.collect()
            if len(self.records)==3:self.domain.cancel('tree-ready')
            self.token.check()
        with patch.object(_WindowsJob,'stop',side_effect=OSError('synthetic terminate failure')):
            with self.assertRaises(DirectProcessError) as error:
                self.run_job(self.plan(delay=15,behavior='hold_root'), check=ready_then_cancel)
        self.assertEqual(error.exception.reason,'cancelled')
        self.collect();self.assertEqual(len(self.records),3)
        self.assertFalse(json.loads(error.exception.result.observation)['cleanup_complete'])

    def test_descendant_cannot_request_breakaway(self):
        code="""import subprocess,sys,json
try:
 p=subprocess.Popen([sys.executable,'-I','-S','-c','import time;time.sleep(10)'],creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_BREAKAWAY_FROM_JOB)
except OSError as e:
 print(json.dumps({'blocked':True,'winerror':e.winerror}))
else:
 p.kill();p.wait(timeout=2);print(json.dumps({'blocked':False}))
"""
        result=self.run_job(self.plan(code=code))
        self.assertEqual(json.loads(self.output(result)),dict(blocked=True,winerror=5))

    def test_no_fallback_if_creation_attributes_are_unavailable(self):
        with patch.object(_WindowsJob,'_create_assigned',side_effect=OSError('unsupported job-list')):
            with self.assertRaises(DirectProcessError) as error:self.run_job()
        observed=json.loads(error.exception.result.observation)
        self.assertIsNone(observed['process'])
        self.assertFalse(observed['resumed'])
        self.assertEqual(self.records,{})


if __name__=='__main__':unittest.main()
