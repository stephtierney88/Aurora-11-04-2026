"""Opt-in owned browser scratch records and deliberate, version-bound recovery.

Local trusted-user bookkeeping, not a sandbox. Never discovers/deletes arbitrary
temp directories, kills processes, resumes workers or retries browser operations.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
import uuid

import psutil
from aurora_worker_job import named_job_active_processes

SCHEMA = 'aurora_worker_scratch_v1'
MARKER = '.aurora-owner'


class RecoveryBlocked(RuntimeError):
    """Incomplete, live, changed or unverified ownership; leave storage alone."""


def process_identity(pid=None):
    process = psutil.Process(os.getpid() if pid is None else pid)
    return dict(pid=process.pid, created=process.create_time())


def process_state(identity):
    if not isinstance(identity, dict) or type(identity.get('pid')) is not int or identity['pid'] <= 0:
        return 'unknown'
    created = identity.get('created')
    if type(created) not in (int, float) or not 0 < created < 1e12: return 'unknown'
    try:
        return 'alive' if psutil.Process(identity['pid']).create_time() == created else 'pid_reused'
    except psutil.NoSuchProcess:
        return 'dead'
    except (psutil.Error, OSError):
        return 'unknown'


def session_id():
    if os.name != 'nt': raise RecoveryBlocked('Recovery is qualified on Windows only')
    value = ctypes.c_ulong()
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    if not api.ProcessIdToSessionId(os.getpid(), ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return value.value


def ordinary(path, *, directory=None):
    """Reject links/reparse points in every component, without resolving through them."""
    path = Path(path).absolute()
    for item in [*reversed(path.parents), path]:
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise RecoveryBlocked('Links/reparse points are not owned scratch')
    if directory is True and not path.is_dir(): raise RecoveryBlocked('Expected directory')
    if directory is False and not path.is_file(): raise RecoveryBlocked('Expected file')
    return path


def file_id(path):
    value = path.stat()
    return [value.st_dev, value.st_ino]


def stamp():
    return datetime.now(timezone.utc).isoformat()


class ScratchStore:
    def __init__(self, root=None, *, cancel_event=None):
        self.root = Path(os.path.abspath(root if root is not None else Path(os.environ['LOCALAPPDATA']) / 'Aurora' / 'worker-scratch-v1'))
        self.cancel_event = cancel_event

    def check_cancelled(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise RecoveryBlocked('Inspection cancelled')

    def paths(self, record_id):
        if not isinstance(record_id, str) or not re.fullmatch('[0-9a-f]{32}', record_id):
            raise RecoveryBlocked('Invalid scratch record ID')
        return self.root / (record_id + '.json'), self.root / ('work-' + record_id), self.root / (record_id + '.lock')

    def initialize(self):
        # Check ancestors before mkdir so a configured junction cannot redirect it.
        for parent in reversed([self.root, *self.root.parents]):
            if os.path.lexists(parent): ordinary(parent, directory=True)
            else: parent.mkdir()
        ordinary(self.root, directory=True)

    @contextmanager
    def locked(self, record_id):
        import msvcrt
        ordinary(self.root, directory=True)
        lock = ordinary(self.paths(record_id)[2], directory=False)
        with lock.open('r+b') as stream:
            try: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error: raise RecoveryBlocked('Scratch record is busy') from error
            try: yield
            finally:
                stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    def read(self, record_id):
        manifest, target, _ = self.paths(record_id)
        ordinary(self.root, directory=True); ordinary(manifest, directory=False)
        with manifest.open('rb') as stream: raw = stream.read(32769)
        if len(raw) > 32768: raise RecoveryBlocked('Oversized ownership record')
        value = json.loads(raw)
        required = {'controller', 'worker', 'session', 'phase', 'directory_id', 'launch_started'}
        if (not isinstance(value, dict) or not required <= value.keys()
                or type(value.get('launch_started')) is not bool
                or value.get('schema') != SCHEMA or value.get('id') != record_id
                or value.get('root') != str(self.root) or value.get('path') != str(target)
                or value.get('job') != 'Local\\AuroraWorker-' + record_id):
            raise RecoveryBlocked('Ownership record identity mismatch')
        if (not isinstance(value['phase'], str) or type(value['session']) is not int or value['session'] < 0
                or (value['directory_id'] is not None and (not isinstance(value['directory_id'], list)
                    or len(value['directory_id']) != 2 or any(type(x) is not int for x in value['directory_id'])))):
            raise RecoveryBlocked('Malformed ownership record')
        return value, raw

    def write(self, record):
        manifest, _, _ = self.paths(record['id'])
        ordinary(self.root, directory=True)
        if os.path.lexists(manifest): ordinary(manifest, directory=False)
        temporary = self.root / (record['id'] + '.' + uuid.uuid4().hex + '.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(json.dumps(record, sort_keys=True, allow_nan=False).encode('utf-8'))
                stream.flush(); os.fsync(stream.fileno())
            os.replace(temporary, manifest)
        finally:
            if temporary.exists(): temporary.unlink()

    def create(self):
        self.initialize()
        record_id = uuid.uuid4().hex
        manifest, target, lock = self.paths(record_id)
        with lock.open('xb') as stream:
            stream.write(b'0'); stream.flush(); os.fsync(stream.fileno())
        record = dict(schema=SCHEMA, id=record_id, root=str(self.root), path=str(target),
                      controller=process_identity(), worker=None, session=session_id(),
                      job='Local\\AuroraWorker-' + record_id, phase='prepared', directory_id=None, launch_started=False,
                      created_at=stamp(), updated_at=stamp())
        with self.locked(record_id):
            self.write(record)  # Durable intent BEFORE creating work or launching a child.
            target.mkdir()
            with (target / MARKER).open('xb') as stream:
                stream.write(record_id.encode('ascii')); stream.flush(); os.fsync(stream.fileno())
            record.update(directory_id=file_id(target), phase='allocated', updated_at=stamp())
            self.write(record)
        return OwnedScratch(self, record_id)

    def update(self, record_id, **changes):
        with self.locked(record_id):
            record, _ = self.read(record_id)
            if record['controller'] != process_identity(): raise RecoveryBlocked('Not this scratch owner')
            record.update(changes, updated_at=stamp()); self.write(record)

    def tree(self, record):
        target = self.paths(record['id'])[1]
        ordinary(target, directory=True)
        if file_id(target) != record['directory_id']: raise RecoveryBlocked('Scratch directory was replaced')
        marker = ordinary(target / MARKER, directory=False)
        with marker.open('rb') as stream: marker_bytes = stream.read(33)
        if marker_bytes != record['id'].encode('ascii'): raise RecoveryBlocked('Missing/wrong ownership marker')
        pending = [target]; rows = []; deadline = time.monotonic() + 3
        while pending:
            self.check_cancelled()
            path = pending.pop(); ordinary(path)
            info = path.stat()
            rows.append((str(path.relative_to(target)), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
            if len(rows) > 5000 or time.monotonic() > deadline: raise RecoveryBlocked('Scratch inspection bound exceeded')
            if path.is_dir():
                # Bound enumeration too, before accumulating a giant directory.
                with os.scandir(path) as entries:
                    for entry in entries:
                        pending.append(Path(entry.path))
                        if len(pending) + len(rows) > 5000: raise RecoveryBlocked('Scratch entry bound exceeded')
        return sorted(rows)

    def inspect(self, record_id, *, owner_cleanup=False):
        record, raw = self.read(record_id); reasons = []
        target = self.paths(record_id)[1]
        controller = process_state(record['controller'])
        worker = process_state(record['worker']) if record['worker'] else 'not_recorded'
        if owner_cleanup:
            if record['controller'] != process_identity(): reasons.append('not_current_owner')
        elif controller not in {'dead', 'pid_reused'}: reasons.append('controller_' + controller)
        if record['session'] != session_id(): reasons.append('different_windows_session')
        if record['phase'] not in {'allocated', 'worker_started', 'job_assigned', 'cleaning', 'cleaned'}:
            reasons.append('incomplete_launch_evidence')
        if worker not in {'dead', 'pid_reused', 'not_recorded'}: reasons.append('worker_' + worker)
        if worker == 'not_recorded' and (record['launch_started'] or record['phase'] in {'worker_started', 'job_assigned'}):
            reasons.append('worker_identity_missing')
        job_count = None
        # Opening a job while the controller is alive could delay kill-on-close.
        if not reasons:
            try: job_count = named_job_active_processes(record['job'])
            except OSError: reasons.append('job_unavailable')
            if job_count: reasons.append('job_still_active')
        rows = []
        if os.path.lexists(target):
            if record['phase'] == 'cleaned': reasons.append('retired_path_reappeared')
            try: rows = self.tree(record)
            except (OSError, RecoveryBlocked) as error: reasons.append('directory_unverified: ' + str(error))
        elif record['phase'] not in {'cleaned', 'cleaning'}: reasons.append('directory_missing')
        version = hashlib.sha256(raw + json.dumps(rows, separators=(',', ':')).encode()).hexdigest()
        return dict(id=record_id, path=str(target), phase=record['phase'], controller=controller,
                    worker=worker, job_active_processes=job_count, can_remove=not reasons,
                    reasons=reasons, version=version, entries=len(rows), action='remove_owned_scratch_only',
                    task_replay=False, historical_record_retained=True,
                    evidence={key:record.get(key) for key in ('controller','worker','session','job','directory_id','created_at','updated_at')})

    def preview(self, record_id):
        self.check_cancelled()
        with self.locked(record_id): return self.inspect(record_id)

    def recover(self, record_id, expected_version, *, owner_cleanup=False):
        with self.locked(record_id):
            before = self.inspect(record_id, owner_cleanup=owner_cleanup)
            if before['version'] != expected_version: raise RecoveryBlocked('Preview is stale; inspect again')
            if not before['can_remove']: raise RecoveryBlocked('; '.join(before['reasons']))
            record, _ = self.read(record_id); target = self.paths(record_id)[1]
            if record['phase'] == 'cleaned' and not os.path.lexists(target):
                return dict(status='already_cleaned', before=before, task_replay=False)
            record.update(phase='cleaning', updated_at=stamp()); self.write(record)
            # Exact canonical target and the entire bounded tree were checked above.
            # Windows rmtree does not traverse directory junction targets. Revalidate
            # immediately before removal; this is not a hostile same-user sandbox.
            if os.path.lexists(target):
                self.tree(record)
                shutil.rmtree(target)
            record.update(phase='cleaned', updated_at=stamp()); self.write(record)
            return dict(status='cleaned', before=before, task_replay=False, record_retained=True)

    def list_records(self, limit=100):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise RecoveryBlocked('Record listing limit must be1–100')
        if not os.path.lexists(self.root): return dict(records=[], omitted=False)
        ordinary(self.root, directory=True); rows=[]; examined=0
        with os.scandir(self.root) as entries:
            for entry in entries:
                self.check_cancelled()
                examined+=1
                if examined > 2000: return dict(records=rows, omitted=True)
                if re.fullmatch(r'[0-9a-f]{32}\.json', entry.name):
                    if len(rows) >= limit: return dict(records=rows, omitted=True)
                    record_id=entry.name[:-5]
                    try: rows.append(self.preview(record_id))
                    except (OSError, ValueError, RecoveryBlocked) as error:
                        rows.append(dict(id=record_id, can_remove=False, error=str(error)))
        return dict(records=rows, omitted=False)


class OwnedScratch:
    """TemporaryDirectory-compatible owner path, with retained recovery metadata."""
    def __init__(self, store, record_id):
        self.store, self.record_id = store, record_id
        self.name = str(store.paths(record_id)[1])
        self.job_name = 'Local\\AuroraWorker-' + record_id

    def launching(self): self.store.update(self.record_id, phase='launching', launch_started=True)
    def launched(self, pid): self.store.update(self.record_id, phase='worker_started', worker=process_identity(pid))
    def assigned(self): self.store.update(self.record_id, phase='job_assigned')

    def cleanup(self):
        # The live owner may clean its stopped worker; the public recovery path may not.
        deadline = time.monotonic() + 2
        while True:
            view = self.store.inspect(self.record_id, owner_cleanup=True)
            if view['reasons'] != ['job_still_active'] or time.monotonic() >= deadline: break
            time.sleep(.05)
        return self.store.recover(self.record_id, view['version'], owner_cleanup=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path)
    parser.add_argument('action', choices=['list', 'preview', 'recover'])
    parser.add_argument('record_id', nargs='?')
    parser.add_argument('--expected-version')
    args=parser.parse_args(); store=ScratchStore(args.root)
    try:
        if args.action=='list': result=store.list_records()
        elif args.action=='preview': result=store.preview(args.record_id)
        elif not args.expected_version: raise RecoveryBlocked('Recover requires the exact preview version')
        else: result=store.recover(args.record_id,args.expected_version)
        print(json.dumps(result,indent=2))
    except (OSError, ValueError, RecoveryBlocked) as error:
        print(json.dumps(dict(status='blocked',error=str(error),task_replay=False))); return 2
    return 0


if __name__=='__main__': raise SystemExit(main())
