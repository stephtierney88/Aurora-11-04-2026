"""DE1b Windows process backend; not a sandbox or receipt authority.

Uses Windows creation-time job assignment so the main thread can remain
suspended in a kill-on-close job until registered with its owner.
Explicit executable/argv/environment only. No shell or native-input fallback.
"""
from contextlib import ExitStack
from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from aurora_direct_contract import DirectOutputBudget, _canonical, parse_direct_binding
from aurora_direct_evidence import _prepared, direct_evidence_identity, direct_output_evidence
from aurora_direct_files import _WindowsFiles

_LAUNCH_LOCK = threading.Lock()


@dataclass(frozen=True)
class DirectProcessResult:
    """Bounded bytes remain separate from metadata and are not a durable receipt."""
    output: bytes = field(repr=False)
    evidence: bytes
    observation: bytes


class DirectProcessError(RuntimeError):
    """Retain observed effects/output on failure; never infer permission to replay."""
    def __init__(self, reason, result):
        self.reason, self.result = reason, result
        super().__init__(reason)


class _WindowsJob:
    """Own exact handles, including the still-suspended primary thread."""
    def __init__(self):
        if os.name != 'nt':
            raise RuntimeError('windows_required')
        import ctypes as c
        from ctypes import wintypes as w
        import _winapi
        self.c, self.w, self.win = c, w, _winapi
        self.api = c.WinDLL('kernel32', use_last_error=True)
        class Basic(c.Structure):
            _fields_ = [('process_time', c.c_int64), ('job_time', c.c_int64),
                        ('flags', w.DWORD), ('minimum', c.c_size_t), ('maximum', c.c_size_t),
                        ('process_limit', w.DWORD), ('affinity', c.c_size_t),
                        ('priority', w.DWORD), ('scheduling', w.DWORD)]
        class Extended(c.Structure):
            _fields_ = [('basic', Basic), ('io', c.c_uint64 * 6),
                        ('process_memory', c.c_size_t), ('job_memory', c.c_size_t),
                        ('peak_process', c.c_size_t), ('peak_job', c.c_size_t)]
        class Accounting(c.Structure):
            _fields_ = [('times', c.c_int64 * 4), ('faults', w.DWORD),
                        ('total', w.DWORD), ('active', w.DWORD), ('terminated', w.DWORD)]
        self.Accounting = Accounting
        class Startup(c.Structure):
            _fields_ = [('cb', w.DWORD), ('reserved', w.LPWSTR), ('desktop', w.LPWSTR), ('title', w.LPWSTR),
                        ('x', w.DWORD), ('y', w.DWORD), ('width', w.DWORD), ('height', w.DWORD),
                        ('chars_x', w.DWORD), ('chars_y', w.DWORD), ('fill', w.DWORD), ('flags', w.DWORD),
                        ('show', w.WORD), ('reserved_size', w.WORD), ('reserved_bytes', w.LPVOID),
                        ('stdin', w.HANDLE), ('stdout', w.HANDLE), ('stderr', w.HANDLE)]
        class StartupEx(c.Structure):
            _fields_ = [('startup', Startup), ('attributes', w.LPVOID)]
        class ProcessInformation(c.Structure):
            _fields_ = [('process', w.HANDLE), ('thread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]
        self.StartupEx, self.ProcessInformation = StartupEx, ProcessInformation
        signatures = {
            'CreateJobObjectW': ([w.LPVOID, w.LPCWSTR], w.HANDLE),
            'SetInformationJobObject': ([w.HANDLE, c.c_int, w.LPVOID, w.DWORD], w.BOOL),
            'QueryInformationJobObject': ([w.HANDLE, c.c_int, w.LPVOID, w.DWORD, w.LPVOID], w.BOOL),
            'IsProcessInJob': ([w.HANDLE, w.HANDLE, c.POINTER(w.BOOL)], w.BOOL),
            'TerminateJobObject': ([w.HANDLE, w.UINT], w.BOOL),
            'ResumeThread': ([w.HANDLE], w.DWORD),
            'GetProcessTimes': ([w.HANDLE, *([c.POINTER(w.FILETIME)] * 4)], w.BOOL),
            'InitializeProcThreadAttributeList': ([w.LPVOID, w.DWORD, w.DWORD, c.POINTER(c.c_size_t)], w.BOOL),
            'UpdateProcThreadAttribute': ([w.LPVOID, w.DWORD, c.c_size_t, w.LPVOID, c.c_size_t, w.LPVOID, w.LPVOID], w.BOOL),
            'DeleteProcThreadAttributeList': ([w.LPVOID], None),
            'CreateProcessW': ([w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL, w.DWORD,
                                w.LPVOID, w.LPCWSTR, w.LPVOID, c.POINTER(ProcessInformation)], w.BOOL),
        }
        for name, (args, restype) in signatures.items():
            getattr(self.api, name).argtypes = args
            getattr(self.api, name).restype = restype
        self.job = self.api.CreateJobObjectW(None, None)
        if not self.job:
            raise c.WinError(c.get_last_error())
        self.process = self.thread = None
        self.assigned = False
        limits = Extended()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE; no breakaway.
        try:
            self.require(self.api.SetInformationJobObject(self.job, 9, c.byref(limits), c.sizeof(limits)))
        except BaseException:
            self.win.CloseHandle(self.job)
            raise

    def require(self, result):
        if not result:
            raise self.c.WinError(self.c.get_last_error())

    def launch(self, executable, argv, cwd, environment, stdin, stdout, stderr):
        handles = [stdin, stdout, stderr]
        command = subprocess.list2cmdline([str(executable), *argv])
        if len(command.encode('utf-16-le')) // 2 >= 32767:
            raise ValueError('windows_command_line_limit')
        # Serialize this adapter's inheritable-handle window. Other launchers
        # must also avoid blanket inheritance; this is not a host-wide lock.
        with _LAUNCH_LOCK:
            try:
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                self._create_assigned(executable, command, cwd, environment, handles)
            finally:
                for handle in handles:
                    os.set_handle_inheritable(handle, False)

    def _create_assigned(self, executable, command, cwd, environment, handles):
        """Creation-time JOB_LIST; unsupported platforms fail without fallback.

        Eliminate the application-level create-then-assign gap. This is not a
        claim about every unobservable kernel failure/power-loss interleaving.
        """
        c, w = self.c, self.w
        size = c.c_size_t()
        self.api.InitializeProcThreadAttributeList(None, 2, 0, c.byref(size))
        if c.get_last_error() != 122 or not size.value or size.value > 65536:
            raise RuntimeError('attribute_list_size_unavailable')
        attributes = c.create_string_buffer(size.value)
        self.require(self.api.InitializeProcThreadAttributeList(attributes, 2, 0, c.byref(size)))
        try:
            inherited = (w.HANDLE * len(handles))(*handles)
            jobs = (w.HANDLE * 1)(self.job)
            for key, values in ((0x20002, inherited), (0x2000D, jobs)):
                self.require(self.api.UpdateProcThreadAttribute(attributes, 0, key, values, c.sizeof(values), None, None))
            info = self.StartupEx()
            info.startup.cb = c.sizeof(info)
            info.startup.flags = subprocess.STARTF_USESTDHANDLES | subprocess.STARTF_USESHOWWINDOW
            info.startup.show = subprocess.SW_HIDE
            info.startup.stdin, info.startup.stdout, info.startup.stderr = handles
            info.attributes = c.cast(attributes, w.LPVOID)
            env = c.create_unicode_buffer('\0'.join(f'{k}={environment[k]}' for k in sorted(environment)) + '\0\0')
            arguments = c.create_unicode_buffer(command)
            process = self.ProcessInformation()
            flags = subprocess.CREATE_NO_WINDOW | 4 | 0x400 | 0x80000  # suspended, Unicode, extended startup
            self.require(self.api.CreateProcessW(str(executable), arguments, None, None, True,
                flags, env, str(cwd), c.byref(info), c.byref(process)))
            self.process, self.thread, self.pid, self.tid = process.process, process.thread, process.pid, process.tid
            self.assigned = True
        finally:
            self.api.DeleteProcThreadAttributeList(attributes)

    def identity(self):
        times = [self.w.FILETIME() for _ in range(4)]
        self.require(self.api.GetProcessTimes(self.process, *(self.c.byref(t) for t in times)))
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return dict(pid=self.pid, started_at_epoch=ticks / 10000000 - 11644473600)

    def assign(self):
        """Verify creation-time membership before registration/resume."""
        member = self.w.BOOL()
        self.require(self.api.IsProcessInJob(self.process, self.job, self.c.byref(member)))
        if not self.assigned or not member.value:
            raise RuntimeError('creation_job_membership_missing')

    def resume(self):
        if self.api.ResumeThread(self.thread) != 1:
            raise RuntimeError('unexpected_resume_state')

    def active(self):
        info = self.Accounting()
        self.require(self.api.QueryInformationJobObject(self.job, 1, self.c.byref(info), self.c.sizeof(info), None))
        return info.active

    def exit_code(self):
        if self.win.WaitForSingleObject(self.process, 0) == self.win.WAIT_TIMEOUT:
            return None
        return self.win.GetExitCodeProcess(self.process)

    def stop(self):
        """Terminate only this job/root, then boundedly verify their exit."""
        if self.assigned:
            self.require(self.api.TerminateJobObject(self.job, 1))
        elif self.process is not None and self.exit_code() is None:
            self.win.TerminateProcess(self.process, 1)
        deadline = time.monotonic() + 3
        while self.process is not None and (self.exit_code() is None or self.assigned and self.active()):
            if time.monotonic() >= deadline:
                raise RuntimeError('process_cleanup_timeout')
            time.sleep(.01)

    def close(self):
        """Attempt every exact handle close even if one acknowledgement fails."""
        failures = []
        for name in ('thread', 'process', 'job'):
            handle = getattr(self, name)
            if handle is not None:
                setattr(self, name, None)  # Close once; an ack failure may follow a real close.
                try:
                    self.win.CloseHandle(handle)
                except OSError as error:
                    failures.append(error)
        if failures:
            raise failures[0]


def _drain_pipe(win, handle, budget, stream):
    """Read at most one available block, so noisy streams cannot starve checks."""
    try:
        available = win.PeekNamedPipe(handle, 0)[0]
        if available:
            chunk, _ = win.ReadFile(handle, min(available, 65536))
            budget.feed(stream, chunk)
        return False
    except OSError as error:
        if error.winerror == 109:  # ERROR_BROKEN_PIPE after buffered bytes drained.
            return True
        raise


def run_direct_process(plan, *, current_binding, check, register_process):
    """Run one explicit Windows executable, with no active runtime route.

    Trusted callbacks check owner/cancellation and register PID/creation before
    resume. Registration is not a lease or durable publication. stdin is a bounded
    temporary seekable file (not a terminal); stdout/stderr are drained pipes.
    Deadline checks surround OS calls, not hard interruption of blocked calls.
    No-console/hidden startup flags are requests, not a ban on GUI creation.
    """
    value = _prepared(plan)
    binding, request = value['binding'], value['request']
    if request['operation'] != 'run_process':
        raise ValueError('process_adapter_only')
    if not all(callable(v) for v in (current_binding, check, register_process)):
        raise ValueError('Supply trusted binding, cancellation and registration callbacks.')
    payload = request['payload']
    budget = DirectOutputBudget(payload['max_output_bytes'])
    observation = dict(process=None, launch_entered=False, resumed=False, job_assigned=False,
                       job_assignment='creation_attribute',
                       cleanup_complete=False, stdin_storage='temporary_seekable_file', stdin_path=None,
                       stdout_eof=False, stderr_eof=False, exit_code=None, failure=None,
                       executable_identity=None, cwd_identity=None, winerror=None)
    identity = direct_evidence_identity(plan)
    deadline = time.monotonic() + payload['timeout_seconds']
    reason = 'adapter_error'
    def guard():
        nonlocal reason
        if check() is not None:
            raise ValueError('invalid_owner_check')
        if _canonical(parse_direct_binding(current_binding())) != _canonical(binding):
            reason = 'ownership_lost'
            raise ValueError('owner_or_policy_changed')
        if time.monotonic() >= deadline:
            reason = 'timeout'
            raise TimeoutError('process_deadline')

    job = None
    failure = None
    try:
        guard()
        api = _WindowsFiles()
        cwd = Path(value['target'])
        executable = Path(next(v['path'] for v in binding['executables'] if v['id'] == payload['executable_id']))
        if executable.suffix.lower() != '.exe':
            raise ValueError('explicit_exe_required')
        with ExitStack() as owned:
            nodes = {}
            for target, is_directory in ((cwd, True), (executable, False)):
                api.local_volume(target.anchor)
                for path in (*reversed(target.parents), target):
                    guard()
                    if path in nodes:
                        continue
                    directory = path != target or is_directory
                    handle = api.open(path, directory)
                    owned.callback(api.close, handle)
                    # Installed interpreters (e.g. Conda) can be hard-linked.
                    # This selected executable is held read-only; file read/write
                    # adapters retain their stricter default rejection.
                    nodes[path] = (handle, directory, api.inspect(handle, path, directory,
                                                                  allow_hard_links=not directory))
            observation['executable_identity'] = dict(nodes[executable][2])
            observation['cwd_identity'] = dict(nodes[cwd][2])
            def verify_nodes():
                for path, (handle, directory, before) in nodes.items():
                    after = api.inspect(handle, path, directory, allow_hard_links=not directory)
                    keys = ('volume', 'file_id', 'attributes') if directory else before.keys()
                    if any(after[k] != before[k] for k in keys):
                        raise ValueError('launch_path_changed')
            job = _WindowsJob()
            # Keep stdin bounded without a blocking writer thread/deadlock when
            # the child ignores input. Windows TemporaryFile deletes on close.
            stdin = owned.enter_context(tempfile.TemporaryFile(mode='w+b', prefix='.aurora-stdin-', dir=cwd))
            observation['stdin_path'] = str(stdin.name)
            stdin.write(payload['stdin_text'].encode('utf-8'))
            stdin.flush()
            stdin.seek(0)
            import msvcrt
            pipe_handles = set()
            def close_pipe(handle):
                if handle in pipe_handles:
                    pipe_handles.remove(handle)  # Never close a possibly reused handle twice.
                    job.win.CloseHandle(handle)
            stdout_read, stdout_write = job.win.CreatePipe(None, 0)
            pipe_handles.update((stdout_read, stdout_write))
            owned.callback(close_pipe, stdout_read)
            owned.callback(close_pipe, stdout_write)
            stderr_read, stderr_write = job.win.CreatePipe(None, 0)
            pipe_handles.update((stderr_read, stderr_write))
            owned.callback(close_pipe, stderr_read)
            owned.callback(close_pipe, stderr_write)
            guard()
            verify_nodes()
            observation['launch_entered'] = True
            job.launch(executable, payload['argv'], cwd, payload['environment'],
                       msvcrt.get_osfhandle(stdin.fileno()), stdout_write, stderr_write)
            observation['process'] = job.identity()
            job.assign()
            observation['job_assigned'] = True
            if register_process(dict(observation['process'])) is not None:
                raise ValueError('invalid_process_registration')
            guard()
            verify_nodes()
            observation['resumed'] = True  # Effect entry, before acknowledgement.
            job.resume()
            # The parent must release its copies; child-only handles produce EOF.
            close_pipe(stdout_write)
            close_pipe(stderr_write)
            while True:
                guard()
                for stream, handle in (('stdout', stdout_read), ('stderr', stderr_read)):
                    if not observation[stream + '_eof']:
                        observation[stream + '_eof'] = _drain_pipe(job.win, handle, budget, stream)
                observation['exit_code'] = job.exit_code()
                if (observation['exit_code'] is not None and not job.active()
                        and observation['stdout_eof'] and observation['stderr_eof']):
                    break
                time.sleep(.005)
            guard()
            verify_nodes()
    except Exception as error:
        failure = error
        if type(error).__name__ == 'WorkCancelled':
            reason = 'cancelled'
    finally:
        if job is not None:
            if job.process is not None and observation['process'] is None:
                try:
                    observation['process'] = job.identity()
                except Exception:
                    pass
            try:
                job.stop()
                job.close()
            except Exception as error:
                failure = failure or error
                try:
                    job.close()
                except Exception:
                    pass
        if failure is None:
            observation['cleanup_complete'] = True
    if failure is None:
        try:
            guard()
        except Exception as error:
            failure = error
            if type(error).__name__ == 'WorkCancelled':
                reason = 'cancelled'
    if failure is None:
        details = dict(process=observation['process'], exit_code=observation['exit_code'],
                       stdout_eof=observation['stdout_eof'], stderr_eof=observation['stderr_eof'],
                       cleanup_complete=observation['cleanup_complete'])
        evidence = dict(**identity, kind='process_exited', details=details, output=direct_output_evidence(budget))
    else:
        observation['failure'] = type(failure).__name__
        code = getattr(failure, 'winerror', None)
        if type(code) is int and 0 <= code < 2**32:
            observation['winerror'] = code
        evidence = dict(**identity, kind='unknown', details=dict(reason=reason), output=direct_output_evidence(budget))
    result = DirectProcessResult(_canonical(budget.snapshot()), _canonical(evidence), _canonical(observation))
    if failure is not None:
        raise DirectProcessError(reason, result) from None
    return result
