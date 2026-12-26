"""Bounded stdio worker/client for MC4a offline fixtures; no listening socket."""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tempfile
import time
import uuid

# -I removes the working directory and PYTHONPATH. Import only our fixed sibling.
if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from aurora_environment_lab import EnvironmentSession, utc_now


def serve(environment_id, *, idle_seconds=120, lifetime_seconds=900, backend='synthetic'):
    """Private inherited pipe, bounded messages, idle/deadline and EOF shutdown."""
    incoming = queue.Queue(maxsize=8)

    def read_lines():
        buffer = b''
        while True:
            # Raw descriptor read avoids a daemon holding Python's buffered-stdin
            # lock when an idle/deadline/Stop shutdown finalizes the interpreter.
            part = os.read(sys.stdin.fileno(), 1024)
            if not part:
                incoming.put(b'')
                return
            buffer += part
            while b'\n' in buffer:
                line, buffer = buffer.split(b'\n', 1)
                incoming.put(line + b'\n')
            if len(buffer) > 8192:
                incoming.put(buffer)
                return

    threading.Thread(target=read_lines, daemon=True, name='aurora-lab-stdin').start()

    def emit(value):
        print(json.dumps(value, ensure_ascii=True, allow_nan=False), flush=True)

    surface = None
    try:
        if backend == 'browser_fixture':
            # Parent assigns the process job BEFORE allowing any descendants.
            if incoming.get(timeout=5).strip() != b'prepare-browser-fixture':
                return
            from aurora_browser_fixture import BrowserFixture
            surface = BrowserFixture()
        session = EnvironmentSession(environment_id, backend=surface)
        ready = dict(status='ready', state=session.snapshot(), pid=os.getpid())
        if surface: ready['image'] = surface.image(session.frame_id)
        emit(ready)
        deadline = time.monotonic() + lifetime_seconds
        while not session.stopped:
            remaining = min(idle_seconds, deadline - time.monotonic())
            if remaining <= 0:
                break
            try:
                line = incoming.get(timeout=remaining)
            except queue.Empty:
                break
            if not line or len(line) > 8192:
                break
            try:
                request = json.loads(line)
            except (ValueError, UnicodeError):
                break
            result = session.handle(request)
            if surface and not result['duplicate'] and not session.stopped:
                result['image'] = surface.image(session.frame_id)
            emit(result)
    except Exception as error:
        # Startup errors are bounded and do not copy environment variables.
        emit(dict(status='startup_failed', reason=type(error).__name__,
                  hint='Check the optional browser dependencies and Chromium installation.'))
    finally:
        if surface: surface.close()


class WorkerCancelled(RuntimeError):
    """Explicit cancellation; unfinished effects are not presumed rolled back."""


class WorkerQueueRejected(RuntimeError):
    """This submission never acquired dispatch; do not confuse it with lost acknowledgement."""

    def __init__(self, reason, request, environment_id):
        super().__init__('Worker request not dispatched: '+reason+'. No automatic retry.')
        self.receipt = dict(authority='controller', status='not_dispatched', reason=reason,
                            request_id=request.get('request_id'), environment_id=environment_id,
                            recorded_at=utc_now(), dispatched=False, replay_attempted=False,
                            scope='this_submission_only', prior_request_outcome='not_checked')


class EnvironmentWorkerClient:
    """Own exactly one child. Timeouts are uncertain, close it, never auto-retry."""

    def __init__(self, *, timeout=3.0, idle_seconds=120, lifetime_seconds=900, backend='synthetic', cancel_event=None,
                 scratch_policy='legacy', recovery_root=None, max_pending_requests=0, queue_wait_seconds=None,
                 working_directory=None):
        if backend not in {'synthetic', 'browser_fixture'}:
            raise ValueError('Unknown worker backend')
        if scratch_policy not in {'legacy', 'tracked'} or (scratch_policy == 'tracked' and backend != 'browser_fixture'):
            raise ValueError('Tracked scratch requires the offline browser backend')
        if recovery_root is not None and scratch_policy != 'tracked':
            raise ValueError('Recovery root requires tracked scratch')
        if type(max_pending_requests) is not int or max_pending_requests < 0:
            raise ValueError('max_pending_requests must be a nonnegative integer; zero preserves unlimited waiting')
        if queue_wait_seconds is not None and (type(queue_wait_seconds) not in (int, float)
                or not math.isfinite(queue_wait_seconds) or queue_wait_seconds <= 0):
            raise ValueError('queue_wait_seconds must be a positive finite number or None')
        self.max_pending_requests = max_pending_requests
        self.queue_wait_seconds = queue_wait_seconds
        self._pending_requests = 0
        self.scratch_policy = scratch_policy
        self.timeout = timeout
        self.backend = backend
        self.job = None
        self.scratch = None
        self.last_image = None
        self.image_frame_id = None
        self.lock = threading.Lock()
        self.state_guard = threading.Lock()
        self.cleanup_lock = threading.Lock()
        self.cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self.working_directory = Path(__file__).resolve().parent
        if working_directory is not None:
            from aurora_agent_manifest import _root, _inspect_root
            present, self.working_directory = _inspect_root(_root(str(working_directory)), self._check_cancelled, children=False)
            if not present:raise FileNotFoundError('Worker working directory must already exist.')
        self.cancel_receipt = None
        self.in_flight = None
        self.last_completed_request_id = None
        self.cleanup_complete = False
        if self.cancel_event.is_set():
            raise WorkerCancelled('Worker startup cancelled before launch')
        self.responses = queue.Queue(maxsize=8)
        self.state = None
        self.closed = False
        self.environment_id = 'lab-' + uuid.uuid4().hex
        # No auth/provider variables are needed by this child. This is not a sandbox.
        env = {k: v for k, v in os.environ.items() if k.upper() in
               {'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'PATH', 'COMSPEC', 'PATHEXT', 'LOCALAPPDATA'}}
        if backend == 'browser_fixture':
            if scratch_policy == 'tracked':
                from aurora_worker_scratch import ScratchStore
                self.scratch = ScratchStore(recovery_root).create()
            else:
                self.scratch = tempfile.TemporaryDirectory(prefix='aurora-browser-worker-')
                if Path(self.scratch.name).resolve().parent != Path(tempfile.gettempdir()).resolve():
                    raise RuntimeError('Unexpected worker scratch root')
            env.update(TEMP=self.scratch.name, TMP=self.scratch.name)
        try:
            if scratch_policy == 'tracked': self.scratch.launching()
            self.process = subprocess.Popen(
            [sys.executable, '-I', '-u', str(Path(__file__).resolve()), '--serve',
             self.environment_id, '--idle-seconds', str(idle_seconds),
             '--lifetime-seconds', str(lifetime_seconds), '--backend', backend],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding='utf-8', cwd=str(self.working_directory), env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except Exception:
            # Unknown launch publication stays blocked in tracked mode; don't
            # erase its evidence by guessing that no process could have started.
            if self.scratch and scratch_policy == 'legacy': self.scratch.cleanup()
            raise
        self.pid = self.process.pid
        self.started_at = time.time()
        self.reader = threading.Thread(target=self._read, daemon=True, name=f'aurora-lab-{self.pid}')
        self.reader.start()
        try:
            if backend == 'browser_fixture':
                from aurora_worker_job import WindowsWorkerJob
                if scratch_policy == 'tracked': self.scratch.launched(self.pid)
                self.job = WindowsWorkerJob(self.process, name=getattr(self.scratch, 'job_name', None))
                if scratch_policy == 'tracked': self.scratch.assigned()
                self.process.stdin.write('prepare-browser-fixture\n')
                self.process.stdin.flush()
                self.timeout = max(20, timeout)
            self._check_cancelled()
            ready = self._receive()
            self._check_cancelled()
            if ready.get('status') != 'ready' or ready.get('pid') != self.pid:
                raise RuntimeError('Worker startup failed. Install requirements-worker-browser.txt and Chromium for browser mode.')
            self.state = ready['state']
            if self.state.get('environment_id') != self.environment_id:
                raise RuntimeError('Wrong worker startup identity')
            self._accept_image(ready)
            self.timeout = max(8, timeout) if backend == 'browser_fixture' else timeout
        except Exception:
            self.close()
            raise

    def _read(self):
        try:
            while not self.closed:
                line = self.process.stdout.readline(1048577)
                if not line or len(line) > 1048576:
                    break
                self.responses.put(json.loads(line), timeout=1)
        except (OSError, ValueError, queue.Full):
            pass
        finally:
            try:
                self.responses.put(None, timeout=1)
            except queue.Full:
                pass

    def _receive(self):
        deadline = time.monotonic() + self.timeout
        while True:
            self._check_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError('Worker timeout; outcome unknown. No automatic retry.')
            try:
                value = self.responses.get(timeout=min(.1, remaining))
                break
            except queue.Empty:
                continue
        self._check_cancelled()
        if value is None:
            raise RuntimeError('Worker disconnected; outcome unknown. No automatic retry.')
        return value

    def _check_cancelled(self):
        if self.cancel_event.is_set():
            raise WorkerCancelled('Worker cancelled; unfinished outcome unknown. No automatic retry.')

    def envelope(self, op, *, actor='human', payload=None):
        state = self.state
        if state is None:
            raise RuntimeError('Worker has no observed state')
        result = dict(request_id=uuid.uuid4().hex, environment_id=state['environment_id'],
                    epoch=state['epoch'], lease=state['lease'], frame_id=state['frame_id'],
                    op=op, actor=actor, payload=payload)
        if 'target_id' in state: result['target_id'] = state['target_id']
        return result

    def _accept_image(self, result):
        picture = result.pop('image', None)
        if picture is None:
            return
        state = result['state']
        raw = base64.b64decode(picture['png'], validate=True)
        if (picture['frame_id'] != state['frame_id'] or len(raw) > 262144
                or len(raw) != state['image_bytes'] or not raw.startswith(b'\x89PNG\r\n\x1a\n')
                or hashlib.sha256(raw).hexdigest() != state['image_sha256']):
            raise RuntimeError('Invalid browser frame evidence')
        self.last_image, self.image_frame_id = raw, picture['frame_id']

    @property
    def pending_requests(self):
        """Active plus waiting submissions; no persistent queue or replay promise."""
        with self.state_guard:
            return self._pending_requests

    @contextmanager
    def _dispatch_slot(self, request):
        with self.state_guard:
            self._check_cancelled()
            if self.closed:
                raise RuntimeError('Worker is closed; create a new lab explicitly.')
            if self.max_pending_requests and self._pending_requests >= self.max_pending_requests:
                raise WorkerQueueRejected('queue_capacity', request, self.environment_id)
            self._pending_requests += 1
        deadline = None if self.queue_wait_seconds is None else time.monotonic()+self.queue_wait_seconds
        acquired = False
        try:
            while not acquired:
                self._check_cancelled()
                if self.closed:
                    raise RuntimeError('Worker closed while waiting; request not dispatched.')
                remaining = None if deadline is None else deadline-time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise WorkerQueueRejected('queue_timeout', request, self.environment_id)
                acquired = self.lock.acquire(timeout=.05 if remaining is None else min(.05, remaining))
            if deadline is not None and time.monotonic() >= deadline:
                raise WorkerQueueRejected('queue_timeout', request, self.environment_id)
            yield
        finally:
            if acquired:self.lock.release()
            with self.state_guard:self._pending_requests -= 1

    def submit(self, request):
        # Freeze before waiting, not when a mutable caller object reaches the head.
        # Local validation never closes an unrelated in-flight request.
        if not isinstance(request, dict):raise ValueError('Worker request must be an object')
        wire = json.dumps(request, allow_nan=False, ensure_ascii=True)
        if len(wire) > 8192:raise ValueError('Request exceeds pipe bound')
        request = json.loads(wire)
        with self._dispatch_slot(request):
            try:
                with self.state_guard:
                    self._check_cancelled()
                    if self.closed:
                        raise RuntimeError('Worker is closed; create a new lab explicitly.')
                    self.in_flight = dict(request_id=request.get('request_id'), op=request.get('op'),
                                          frame_id=request.get('frame_id'), sent_at=utc_now())
                # Never hold the cancellation guard across pipe I/O. A stalled
                # receiver can fill the pipe; forced close kills it before flush.
                self.process.stdin.write(wire + '\n')
                self.process.stdin.flush()
                result = self._receive()
                if result.get('request_id') != request.get('request_id'):
                    raise RuntimeError('Uncorrelated worker receipt')
                state = result.get('state', {})
                if state.get('environment_id') != self.environment_id or state.get('epoch') != self.state['epoch']:
                    raise RuntimeError('Wrong worker identity in receipt')
                # Cached receipt state is historical: never roll the client back to it.
                with self.state_guard:
                    self._check_cancelled()
                    if self.closed:
                        raise RuntimeError('Worker closed before receipt acceptance; outcome unknown.')
                    if not result.get('duplicate'):
                        self._accept_image(result)
                        self.state = deepcopy(state)
                    self.last_completed_request_id = request.get('request_id')
                    self.in_flight = None
                return result
            except OSError as error:
                self.close()
                self._check_cancelled()
                raise RuntimeError('Worker disconnected; outcome unknown. No automatic retry.') from error
            except Exception:
                self.close()
                raise

    def request(self, op, *, actor='human', payload=None):
        return self.submit(self.envelope(op, actor=actor, payload=payload))

    def abort(self):
        """Revoke this channel immediately; report uncertainty without replay or rollback."""
        with self.state_guard:
            self.cancel_event.set()
            self.closed = True
            if self.cancel_receipt is None:
                self.cancel_receipt = dict(request_id=uuid.uuid4().hex, recorded_at=utc_now(),
                    authority='controller', environment_id=self.environment_id,
                    status='cancelled_uncertain' if self.in_flight else 'cancelled',
                    reason='controller_cancelled_no_replay', interrupted=deepcopy(self.in_flight),
                    last_completed_request_id=self.last_completed_request_id,
                    state=deepcopy(self.state), observation_is_historical=True, cleanup='pending')
        try:
            self.close(force=True)
        except Exception:
            with self.state_guard: self.cancel_receipt['cleanup'] = 'failed'
            raise
        with self.state_guard:
            self.cancel_receipt['cleanup'] = 'complete'
            return deepcopy(self.cancel_receipt)

    def close(self, *, force=False):
        """Serialize cleanup independently of a blocked request; touch only owned resources."""
        with self.cleanup_lock:
            if self.cleanup_complete:
                return
            with self.state_guard: self.closed = True
            force = force or self.cancel_event.is_set()
            if force:
                if self.job: self.job.close()
                if self.process.poll() is None: self.process.kill()
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=2)
            if self.job: self.job.close()
            self.reader.join(timeout=2)
            if self.reader.is_alive(): raise RuntimeError('Worker reader did not stop')
            self.process.stdout.close()
            if self.scratch:
                # Job termination is asynchronous; remove only this owned temp root.
                for attempt in range(20):
                    try:
                        self.scratch.cleanup()
                        break
                    except PermissionError:
                        if attempt == 19: raise
                        time.sleep(.1)
            self.cleanup_complete = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serve', required=True)
    parser.add_argument('--idle-seconds', type=float, default=120)
    parser.add_argument('--lifetime-seconds', type=float, default=900)
    parser.add_argument('--backend', choices=['synthetic', 'browser_fixture'], default='synthetic')
    args = parser.parse_args()
    serve(args.serve, idle_seconds=max(.1, min(args.idle_seconds, 120)),
          lifetime_seconds=max(.1, min(args.lifetime_seconds, 900)), backend=args.backend)
