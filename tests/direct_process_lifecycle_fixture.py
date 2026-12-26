"""Bounded offline child/supervisor fixtures, only explicit test-owned roots."""
import argparse
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def identity(handle=None, pid=None):
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.GetProcessTimes.argtypes = [w.HANDLE, *([ctypes.POINTER(w.FILETIME)] * 4)]
    api.GetProcessTimes.restype = w.BOOL
    times = [w.FILETIME() for _ in range(4)]
    if not api.GetProcessTimes(handle if handle is not None else w.HANDLE(-1),
                               *(ctypes.byref(t) for t in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    return dict(pid=os.getpid() if pid is None else pid, started_at_epoch=ticks / 10000000 - 11644473600)


def write_record(root, name, value):
    with (root/name).open('x', encoding='utf-8') as f:
        json.dump(value, f)
        f.flush()
        os.fsync(f.fileno())


def node(root, level, delay, behavior):
    write_record(root, f'node-{level}.json', identity())
    if level < 2:
        child = subprocess.Popen([sys.executable, '-I', '-S', __file__, 'node', str(root),
            '--level', str(level+1), '--delay', str(delay), '--behavior', behavior],
            stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr,
            close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
        # No wait is intentional: the job, not just the main process, owns life.
        del child
    if behavior == 'closed_pipes':
        os.close(1)
        os.close(2)
    else:
        print(f'node-{level}', flush=True)
    if level or behavior == 'hold_root':
        time.sleep(delay)


def supervisor(root, gate):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from aurora_direct_contract import prepare_direct_request
    from aurora_direct_process import _WindowsJob, run_direct_process
    from aurora_control_plane import MutationAdmissionJournal
    def wire(value):return json.dumps(value).encode('utf-8')
    write_record(root, 'supervisor.json', identity())
    correlation=dict(agent_id='agent-a',project_id='project-a',workspace_id='workspace-a',
                     environment_id='environment-a',epoch='epoch-a',binding_id='binding-a')
    b=dict(schema='aurora.direct-binding.v1',mode='explicit',revision=1,**correlation,
           workspace_root=str(root),capabilities=['run_process'],executables=[dict(id='python',path=sys.executable)],
           environment_keys=[],limits=dict(max_read_bytes=1024,max_write_bytes=1024,max_output_bytes=512,timeout_seconds=30))
    r=dict(schema='aurora.direct-request.v1',request_id='request-a',job_id='job-a',**correlation,
           binding_revision=1,operation='run_process',payload=dict(executable_id='python',cwd='.',stdin_text='',
           argv=['-I','-S',__file__,'node',str(root),'--delay','20','--behavior','hold_root'],
           environment={},timeout_seconds=25,max_output_bytes=512))
    plan = prepare_direct_request(wire(r), binding_raw=wire(b))
    intent = plan.admission_text()
    admitted = MutationAdmissionJournal(root/'journal').reserve(intent,
        client_id='direct-lifecycle-fixture', request_id='request-a')
    if admitted['decision'] != 'admitted':
        raise RuntimeError('Fixture did not acquire fresh admission')
    write_record(root, 'intent.json', dict(text=intent))
    def pause(value):
        write_record(root, 'gate.json', value)
        time.sleep(20)
    if gate == 'created':
        original = _WindowsJob.assign
        def assign(job):
            pause(job.identity())
            original(job)
        _WindowsJob.assign = assign
    def register(value):
        write_record(root, 'registered.json', value)
        if gate == 'registered':
            pause(value)
    run_direct_process(plan, current_binding=lambda: wire(b), check=lambda: None, register_process=register)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['node', 'supervisor'])
    parser.add_argument('root', type=Path)
    parser.add_argument('--level', type=int, choices=[0, 1, 2], default=0)
    parser.add_argument('--delay', type=float, default=.1)
    parser.add_argument('--behavior', choices=['normal', 'hold_root', 'closed_pipes'], default='normal')
    parser.add_argument('--gate', choices=['created', 'registered', 'running'], default='created')
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    if not root.name.startswith('aurora-process-lifecycle-269-') or not 0 <= args.delay <= 30:
        raise ValueError('Use a bounded lifecycle fixture root.')
    if args.mode == 'node':
        node(root, args.level, args.delay, args.behavior)
    else:
        supervisor(root, args.gate)


if __name__ == '__main__': main()
