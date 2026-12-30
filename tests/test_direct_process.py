"""Owned offline process qualification; no providers, desktop input or capture."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from aurora_control_plane import MutationAdmissionJournal
from aurora_direct_contract import prepare_direct_request
from aurora_direct_evidence import evaluate_direct_evidence
from aurora_direct_process import DirectProcessError, _WindowsJob, run_direct_process
from aurora_runtime_work import CancellationDomain
from tests.test_direct_contract import binding, request, wire

OWNED = []
PROCESSES = []


@unittest.skipUnless(os.name == 'nt', 'Windows process backend qualification')
class DirectProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-direct-process-268-')
        self.root = Path(self.temp.name)
        OWNED.append(str(self.root))
        self.addCleanup(self.cleanup)
        self.b = binding()
        self.b.update(workspace_root=str(self.root), executables=[dict(id='python', path=sys.executable)])
        self.b['limits'].update(timeout_seconds=10, max_output_bytes=65536)
        self.domain = CancellationDomain()
        self.token = self.domain.token()
        self.registered = []

    def cleanup(self):
        import _winapi
        for identity in self.registered:
            try:
                handle = _winapi.OpenProcess(0x100000, False, identity['pid'])
            except OSError as error:
                self.assertEqual(error.winerror, 87)
            else:
                try:
                    self.assertEqual(_winapi.WaitForSingleObject(handle, 0), 0)
                finally:
                    _winapi.CloseHandle(handle)
        self.temp.cleanup()
        self.assertFalse(self.root.exists())

    def plan(self, code="print('ok')", **payload):
        r = request('run_process')
        r['payload'].update(argv=['-I', '-S', '-c', code], max_output_bytes=65536, timeout_seconds=5)
        r['payload'].update(payload)
        return prepare_direct_request(wire(r), binding_raw=wire(self.b))

    def register(self, identity):
        self.registered.append(identity)
        PROCESSES.append(dict(identity, root=str(self.root)))

    def run_job(self, plan=None, **kwargs):
        return run_direct_process(plan or self.plan(), current_binding=kwargs.pop('current_binding', lambda: wire(self.b)),
            check=kwargs.pop('check', self.token.check), register_process=kwargs.pop('register_process', self.register), **kwargs)

    def text(self, result, stream='stdout'):
        return base64.b64decode(json.loads(result.output)['streams'][stream]['prefix_base64'])

    def observation(self, error):
        return json.loads(error.exception.result.observation)

    def test_hidden_process_output_identity_and_terminal_evidence(self):
        plan = self.plan("import ctypes,sys; print(ctypes.windll.kernel32.GetConsoleWindow()); sys.stderr.write('err')")
        result = self.run_job(plan)
        observed = json.loads(result.observation)
        self.assertEqual(self.text(result).strip(), b'0')
        self.assertEqual(self.text(result, 'stderr'), b'err')
        self.assertEqual(len(self.registered), 1)
        self.assertTrue(observed['cleanup_complete'])
        self.assertFalse(Path(observed['stdin_path']).exists())
        self.assertNotIn('prefix_base64', result.evidence.decode())
        review = evaluate_direct_evidence(plan, result.evidence, current_binding_raw=wire(self.b),
            dispatch_state='sent', owned_process=self.registered[0])
        self.assertTrue(review['terminal_eligible'])
        self.assertTrue(review['output_capture_complete'])
        self.assertIsNone(review['task_success'])
        self.assertFalse(review['durable_completion'])

    def test_literal_argument_roundtrip_including_empty_quotes_and_unicode(self):
        args = ['', 'has space', 'a"b', 'tail\\', '\\"', '& echo BAD', '$(text)', '🌌']
        code = 'import sys,json;print(json.dumps(sys.argv[1:]))'
        result = self.run_job(self.plan(argv=['-I', '-S', '-c', code, *args]))
        self.assertEqual(json.loads(self.text(result)), args)

    def test_explicit_environment_no_ambient_secret_and_selected_cwd(self):
        sub = self.root/'sub folder'; sub.mkdir()
        with patch.dict(os.environ, {'AURORA_SYNTHETIC_NOT_FOR_CHILD': 'fixture-secret'}):
            result = self.run_job(self.plan("import os,json;print(json.dumps([os.getcwd(),os.getenv('MODE'),os.getenv('AURORA_SYNTHETIC_NOT_FOR_CHILD')]))",
                cwd='sub folder', environment={'MODE': 'chosen'}))
        observed = json.loads(self.text(result))
        self.assertEqual(os.path.normcase(observed[0]), os.path.normcase(str(sub)))
        self.assertEqual(observed[1:], ['chosen', None])

    def test_bounded_seekable_stdin_exact_utf8_and_nul(self):
        text = 'hello 🌌\x00\r\n'
        result = self.run_job(self.plan('import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())', stdin_text=text))
        self.assertEqual(self.text(result), text.encode())
        result = self.run_job(self.plan('import sys;print(len(sys.stdin.buffer.read()))', stdin_text='x'*8192))
        self.assertEqual(self.text(result).strip(), b'8192')

    def test_empty_environment_and_eof(self):
        result = self.run_job(self.plan('import sys;print(len(sys.stdin.buffer.read()))', environment={}, stdin_text=''))
        self.assertEqual(self.text(result).strip(), b'0')

    def test_output_overflow_drains_and_hashes_all_observed_bytes(self):
        size = 256000
        result = self.run_job(self.plan(f'import sys;sys.stdout.buffer.write(b"a"*{size});sys.stderr.buffer.write(b"b"*{size})',
            max_output_bytes=128))
        snapshot = json.loads(result.output)
        self.assertEqual(sum(r['retained_bytes'] for r in snapshot['streams'].values()), 128)
        for stream, byte in [('stdout', b'a'), ('stderr', b'b')]:
            row = snapshot['streams'][stream]
            self.assertEqual(row['observed_bytes'], size)
            self.assertEqual(row['observed_sha256'], hashlib.sha256(byte*size).hexdigest())
        self.assertTrue(json.loads(result.observation)['stderr_eof'])

    def test_nonzero_exit_is_observation_not_success(self):
        result = self.run_job(self.plan('raise SystemExit(23)'))
        self.assertEqual(json.loads(result.evidence)['details']['exit_code'], 23)

    def test_child_does_not_receive_unrelated_inheritable_handle(self):
        import msvcrt
        with open(self.root/'unrelated.txt', 'w+b') as source:
            handle = msvcrt.get_osfhandle(source.fileno())
            os.set_handle_inheritable(handle, True)
            try:
                # Handle values can be reused for an unrelated object in a child.
                # Compare the unique fixture file, not numeric handle validity.
                code = f'''import ctypes
from ctypes import wintypes as w
api=ctypes.WinDLL('kernel32',use_last_error=True)
get_path=api.GetFinalPathNameByHandleW
get_path.argtypes=[w.HANDLE,w.LPWSTR,w.DWORD,w.DWORD]
get_path.restype=w.DWORD
buf=ctypes.create_unicode_buffer(32768)
n=get_path(w.HANDLE({handle}),buf,len(buf),0)
print(bool(0<n<len(buf) and buf.value.casefold()=={('\\\\?\\' + str(self.root/'unrelated.txt')).casefold()!r}))
'''
                result = self.run_job(self.plan(code))
                self.assertEqual(self.text(result).strip(), b'False')
            finally:
                os.set_handle_inheritable(handle, False)

    def test_large_ignored_stdin_does_not_block_and_binary_output_is_exact(self):
        result = self.run_job(self.plan('import sys;sys.stdout.buffer.write(bytes(range(256)))', stdin_text='x'*8192))
        self.assertEqual(self.text(result), bytes(range(256)))

    def test_invalid_image_fails_without_resume_and_cleans_stdin(self):
        executable = self.root/'not-a-program.exe'; executable.write_bytes(b'fixture-not-an-image')
        self.b['executables'][0]['path'] = str(executable)
        with self.assertRaises(DirectProcessError) as error:
            self.run_job()
        observed = self.observation(error)
        self.assertTrue(observed['launch_entered'])
        self.assertIsNone(observed['process'])
        self.assertFalse(Path(observed['stdin_path']).exists())

    def test_missing_executable_and_wrong_node_never_launch(self):
        for path in (self.root/'missing.exe', self.root):
            self.b['executables'][0]['path'] = str(path)
            with self.assertRaises(DirectProcessError) as error:
                self.run_job()
            self.assertFalse(self.observation(error)['launch_entered'])
        self.assertEqual(self.registered, [])

    def test_non_exe_refuses_no_shell_fallback(self):
        target = self.root/'script.cmd'; target.write_text('echo BAD')
        self.b['executables'][0]['path'] = str(target)
        with self.assertRaises(DirectProcessError) as error:
            self.run_job()
        self.assertFalse(self.observation(error)['launch_entered'])

    def test_register_failure_leaves_script_unexecuted(self):
        def reject(identity):
            self.register(identity)
            raise OSError('registration unavailable')
        with self.assertRaises(DirectProcessError) as error:
            self.run_job(self.plan("from pathlib import Path;Path('effect').write_text('bad')"), register_process=reject)
        self.assertFalse(self.observation(error)['resumed'])
        self.assertFalse((self.root/'effect').exists())

    def test_cancel_before_launch_and_before_resume(self):
        self.domain.cancel('fixture')
        with self.assertRaises(DirectProcessError) as error: self.run_job()
        self.assertEqual(error.exception.reason, 'cancelled')
        self.assertIsNone(self.observation(error)['process'])
        self.token = self.domain.token()
        def register(identity):
            self.register(identity); self.domain.cancel('fixture')
        with self.assertRaises(DirectProcessError) as error:
            self.run_job(self.plan("open('effect','w').close()"), register_process=register)
        self.assertFalse(self.observation(error)['resumed'])
        self.assertFalse((self.root/'effect').exists())

    def test_owner_change_after_registration_prevents_resume(self):
        def register(identity):
            self.register(identity); self.b['revision'] += 1
        with self.assertRaises(DirectProcessError) as error:
            self.run_job(register_process=register)
        self.assertEqual(error.exception.reason, 'ownership_lost')
        self.assertFalse(self.observation(error)['resumed'])

    def test_timeout_kills_only_owned_root(self):
        with self.assertRaises(DirectProcessError) as error:
            self.run_job(self.plan('import time;time.sleep(10)', timeout_seconds=.25))
        self.assertEqual(error.exception.reason, 'timeout')
        self.assertTrue(self.observation(error)['resumed'])

    def test_cancellation_during_output_retains_observed_prefix(self):
        import aurora_direct_process as module
        original = module._drain_pipe
        def drain(win, handle, budget, stream):
            result = original(win, handle, budget, stream)
            if budget.snapshot()['streams']['stdout']['observed_bytes']:
                self.domain.cancel('fixture')
            return result
        with patch.object(module, '_drain_pipe', drain):
            with self.assertRaises(DirectProcessError) as error:
                self.run_job(self.plan('import time;print("ready",flush=True);time.sleep(10)'))
        self.assertEqual(error.exception.reason, 'cancelled')
        self.assertIn(b'ready', self.text(error.exception.result))

    def test_main_exits_with_code_259_without_mistaking_still_active(self):
        result = self.run_job(self.plan('import ctypes;ctypes.windll.kernel32.ExitProcess(259)'))
        self.assertEqual(json.loads(result.evidence)['details']['exit_code'], 259)

    def test_assignment_failure_never_resumes_and_root_is_cleaned(self):
        original = _WindowsJob.identity
        def capture(job):
            value = original(job); self.register(value); return value
        with patch.object(_WindowsJob, 'identity', capture), patch.object(_WindowsJob, 'assign', side_effect=OSError('fixture')):
            with self.assertRaises(DirectProcessError) as error:
                self.run_job(self.plan("open('effect','w').close()"))
        self.assertFalse(self.observation(error)['resumed'])
        self.assertFalse((self.root/'effect').exists())

    def test_late_owner_change_withholds_success_after_exit(self):
        original = _WindowsJob.close
        def close(job):
            original(job); self.b['revision'] += 1
        with patch.object(_WindowsJob, 'close', close):
            with self.assertRaises(DirectProcessError) as error:
                self.run_job()
        self.assertEqual(error.exception.reason, 'ownership_lost')
        self.assertEqual(self.observation(error)['exit_code'], 0)

    def test_output_read_failure_keeps_completion_uncertain(self):
        with patch('aurora_direct_process._drain_pipe', side_effect=OSError('fixture-read-error')):
            with self.assertRaises(DirectProcessError) as error:
                self.run_job(self.plan('import time;time.sleep(10)'))
        self.assertFalse(self.observation(error)['cleanup_complete'])
        self.assertEqual(json.loads(error.exception.result.evidence)['kind'], 'unknown')

    def test_duplicate_after_real_execution_or_receipt_loss_never_reruns(self):
        for terminal in (False, True):
            plan = self.plan("from pathlib import Path; p=Path('count');p.write_text(p.read_text()+'x' if p.exists() else 'x')")
            journal_root = self.root/f'journal-{terminal}'
            journal = MutationAdmissionJournal(journal_root)
            def reserve():
                return journal.reserve(plan.admission_text(), client_id='direct-process-fixture', request_id='request-a')
            admitted = reserve(); self.assertEqual(admitted['decision'], 'admitted')
            self.run_job(plan)
            if terminal:
                self.assertTrue(journal.record_terminal(dict(client_id='direct-process-fixture', request_id='request-a',
                    mutation_admission_id=admitted['admission_id'], command_digest=admitted['command_digest'],
                    terminal=True, status='process_exited')))
            before = (self.root/'count').read_text()
            journal = MutationAdmissionJournal(journal_root)
            with patch.object(_WindowsJob, 'launch', side_effect=AssertionError('no replay')):
                self.assertEqual(reserve()['decision'], 'duplicate_terminal' if terminal else 'duplicate_uncertain')
                changed = self.plan('print("different")')
                self.assertEqual(journal.reserve(changed.admission_text(), client_id='direct-process-fixture',
                    request_id='request-a')['decision'], 'request_conflict')
            self.assertEqual((self.root/'count').read_text(), before)

    def test_not_imported_by_runtime_and_old_commands_unchanged(self):
        source = (Path(__file__).resolve().parents[1]/'aurora2.py').read_text(encoding='utf-8')
        self.assertNotIn('import aurora_direct_process', source)
        self.assertNotIn('from aurora_direct_process', source)


if __name__ == '__main__': unittest.main()
