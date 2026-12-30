"""DE1a opt-in local writes; shared admission/owner integration remains separate.

Creation never overwrites. Explicit replacement uses an exclusive existing
handle and a flushed, verified original artifact. It is recoverable, not atomic.
No rollback/retry, hidden editor override, private journal or runtime route.
"""
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
from pathlib import Path
import time
import uuid

from aurora_direct_contract import _canonical, parse_direct_binding
from aurora_direct_evidence import _prepared, direct_evidence_identity
from aurora_direct_files import DirectReadError, MAX_SOURCE_BYTES, READ_BLOCK_BYTES, _WindowsFiles, directory_probe
from aurora_runtime_work import WorkCancelled


@dataclass(frozen=True)
class DirectFileWrite:
    """Observed bytes and artifact metadata, not a durable receipt/task success."""
    evidence: bytes
    observation: bytes


class DirectWriteError(RuntimeError):
    """Uncertain write boundary; retain evidence and never automatically replay."""

    def __init__(self, reason, evidence, observation):
        self.reason, self.evidence, self.observation = reason, evidence, observation
        super().__init__(reason)


class _WindowsWriter(_WindowsFiles):
    """Exclusive target handles, bounded writes and explicit flushing."""

    def __init__(self):
        super().__init__()
        c, w = self.c, self.w
        for name, args in {
            'WriteFile': [w.HANDLE, w.LPVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID],
            'SetFilePointerEx': [w.HANDLE, c.c_longlong, c.POINTER(c.c_longlong), w.DWORD],
            'SetEndOfFile': [w.HANDLE], 'FlushFileBuffers': [w.HANDLE],
        }.items():
            function = getattr(self.api, name)
            function.argtypes, function.restype = args, w.BOOL

    def open_target(self, path, *, create):
        # OPEN_EXISTING never truncates; CREATE_NEW never replaces a name.
        handle = self.api.CreateFileW(str(path), 0xc0000000, 0, None,
                                     1 if create else 3, 0x00200000, None)
        if handle == self.c.c_void_p(-1).value:
            raise self.c.WinError(self.c.get_last_error())
        return handle

    def seek_start(self, handle):
        if not self.api.SetFilePointerEx(handle, 0, None, 0):
            raise self.c.WinError(self.c.get_last_error())

    def write(self, handle, data):
        buffer = self.c.create_string_buffer(data)
        count = self.w.DWORD()
        if not self.api.WriteFile(handle, buffer, len(data), self.c.byref(count), None):
            raise self.c.WinError(self.c.get_last_error())
        if not 0 < count.value <= len(data):
            raise OSError('Invalid write progress')
        return count.value

    def truncate(self, handle):
        if not self.api.SetEndOfFile(handle):
            raise self.c.WinError(self.c.get_last_error())

    def flush(self, handle):
        if not self.api.FlushFileBuffers(handle):
            raise self.c.WinError(self.c.get_last_error())


def _read_exact(api, handle, size, guard):
    if size > MAX_SOURCE_BYTES:
        raise DirectReadError('source_exceeds_verification_bound')
    api.seek_start(handle)
    result = bytearray()
    while len(result) < size:
        guard()
        chunk = api.read(handle, min(READ_BLOCK_BYTES, size-len(result)))
        if not chunk:
            raise DirectReadError('source_changed')
        result.extend(chunk)
    guard()
    if api.read(handle, 1):
        raise DirectReadError('source_changed')
    return bytes(result)


def _write_all(api, handle, content, guard):
    api.seek_start(handle)
    position = 0
    while position < len(content):
        guard()
        position += api.write(handle, content[position:position+READ_BLOCK_BYTES])
    guard()
    api.truncate(handle)
    api.flush(handle)


def write_direct_file(plan, *, current_binding, check, editor_state, retain_artifact, write_guard=None):
    """Execute one caller-admitted write with explicit editor/artifact contracts.

    All callbacks come from the trusted owner. editor_state(target) must return
    clean or disk_only_authorized; dirty/unknown is refused. retain_artifact()
    registers exact recovery metadata BEFORE creation, must return None, and must
    not imply that candidate bytes already exist. Originals/artifact candidates
    are retained on success/failure; explicit later recovery/retention is separate.
    OS calls use cooperative bounds. No hard cancellation or crash rollback.
    """
    value = _prepared(plan)
    guarded=None
    if write_guard is not None:
        from aurora_direct_write_guard import DirectWriteGuard
        if type(write_guard) is not DirectWriteGuard:raise TypeError('Trusted scoped write guard required.')
        guarded=write_guard.validate(plan)
    binding, request = value['binding'], value['request']
    if request['operation'] != 'write_file':
        raise ValueError('Write adapter requires write_file intent.')
    if not all(callable(f) for f in (current_binding, check, editor_state, retain_artifact)):
        raise ValueError('Supply trusted owner, editor and artifact callbacks.')
    payload = request['payload']
    create = payload['expected_sha256'] == 'absent'
    mode = binding.get('file_write_mode', 'create_only')
    if not create and mode != 'in_place_with_backup':
        raise ValueError('Replacement requires explicit in_place_with_backup binding mode.')
    identity = direct_evidence_identity(plan)
    target = Path(value['target'])
    content = payload['text'].encode('utf-8')
    deadline = time.monotonic() + binding['limits']['timeout_seconds']
    observation = dict(schema='aurora.direct-write-observation.v1', mode=mode,
                       target=value['target'], intent_sha256=identity['intent_sha256'],
                       mutation_entered=False, mutation_verified=False, backup=None,
                       original_preserved=None, cleanup_complete=False, editor_state='unknown',
                       atomic_replace=False, durable_completion=False,
                       owner_publication_recheck_required=True, replay_permitted=False)

    workspace=Path(binding['workspace_root']) if guarded is not None else None

    def guard(node=None):
        probe=check if node is None else directory_probe(check,node,workspace)
        if probe() is not None:
            raise DirectReadError('invalid_owner_check')
        if _canonical(parse_direct_binding(current_binding())) != _canonical(binding):
            raise DirectReadError('owner_or_policy_changed')
        if time.monotonic() >= deadline:
            raise DirectReadError('timeout')

    def editor_guard():
        state = editor_state(value['target'])
        if state not in ('clean', 'disk_only_authorized'):
            raise DirectReadError('editor_conflict_or_unknown')
        observation['editor_state'] = state

    try:
        guard()
        editor_guard()
        api = _WindowsWriter()
        api.local_volume(target.anchor)
        with ExitStack() as owned:
            parents = []
            for path in reversed(target.parents):
                guard(path)
                handle = api.open(path, True)
                owned.callback(api.close, handle)
                info = api.inspect(handle, path, True)
                if parents and info['volume'] != parents[0][2]['volume']:
                    raise DirectReadError('volume_changed')
                if guarded is not None and path==Path(binding['workspace_root']):
                    if dict(volume_serial=info['volume'],file_id=info['file_id'])!=guarded['workspace']:raise DirectReadError('selected_workspace_changed')
                parents.append((handle, path, info))

            def verify_parents():
                for handle, path, initial in parents:
                    guard(path)
                    current = api.inspect(handle, path, True)
                    if any(current[k] != initial[k] for k in ('volume', 'file_id', 'attributes')):
                        raise DirectReadError('parent_changed')

            verify_parents()
            guard()
            editor_guard()
            if create:
                observation['mutation_entered'] = True  # creation can persist before acknowledgement
            handle = api.open_target(target, create=create)
            owned.callback(api.close, handle)
            before = api.inspect(handle, target, False)
            if guarded is not None and dict(volume_serial=before['volume'],file_id=before['file_id'])!=guarded['file']:
                raise DirectReadError('selected_target_identity_changed')
            if before['volume'] != parents[0][2]['volume']:
                raise DirectReadError('volume_changed')
            verify_parents()
            if not create:
                original = _read_exact(api, handle, before['size'], guard)
                if hashlib.sha256(original).hexdigest() != payload['expected_sha256']:
                    raise DirectReadError('source_revision_mismatch')
                if api.inspect(handle, target, False) != before:
                    raise DirectReadError('source_changed')
                backup_path = target.parent / ('.aurora-original-' + identity['intent_sha256'][:12]
                                                + '-' + uuid.uuid4().hex + '.bin')
                artifact = dict(path=str(backup_path), source_target=value['target'],
                                source_sha256=payload['expected_sha256'], source_bytes=len(original),
                                intent_sha256=identity['intent_sha256'], request_id=request['request_id'],
                                job_id=request['job_id'], verified=False)
                observation['backup'] = dict(artifact)
                if retain_artifact(dict(artifact)) is not None:
                    raise DirectReadError('invalid_artifact_registration')
                guard()
                verify_parents()
                backup = api.open_target(backup_path, create=True)
                owned.callback(api.close, backup)
                backup_info = api.inspect(backup, backup_path, False)
                if backup_info['volume'] != before['volume']:
                    raise DirectReadError('volume_changed')
                _write_all(api, backup, original, guard)
                saved = _read_exact(api, backup, len(original), guard)
                if hashlib.sha256(saved).hexdigest() != payload['expected_sha256']:
                    raise DirectReadError('backup_verification_failed')
                api.inspect(backup, backup_path, False)
                observation['backup']['verified'] = True
                observation['original_preserved'] = True
                # Retain exclusive target handle: no close/reopen hash-check gap.
                if api.inspect(handle, target, False) != before:
                    raise DirectReadError('source_changed')
            verify_parents()
            guard()
            editor_guard()
            # Callbacks can yield: check the target again after the last one.
            current = api.inspect(handle, target, False)
            if not create and current != before:
                raise DirectReadError('source_changed')
            if create and (current['size'] != 0 or any(current[k] != before[k] for k in ('volume', 'file_id'))):
                raise DirectReadError('source_changed')
            observation['mutation_entered'] = True
            _write_all(api, handle, content, guard)
            written = api.inspect(handle, target, False)
            if any(written[k] != before[k] for k in ('volume', 'file_id')) or written['size'] != len(content):
                raise DirectReadError('written_identity_or_size_mismatch')
            actual = _read_exact(api, handle, len(content), guard)
            if actual != content:
                raise DirectReadError('written_content_mismatch')
            verify_parents()
            if api.inspect(handle, target, False) != written:
                raise DirectReadError('source_changed')
            guard()
            observation['mutation_verified'] = True
            observation['target_identity'] = dict(volume=written['volume'], file_id=written['file_id'])
        observation['cleanup_complete'] = True
        guard()
        evidence = dict(**identity, kind='file_written', output=None,
                        details=dict(target=value['target'], before_sha256=payload['expected_sha256'],
                                     after_sha256=hashlib.sha256(content).hexdigest(), written_bytes=len(content)))
        return DirectFileWrite(_canonical(evidence), _canonical(observation))
    except Exception as error:
        reason = 'cancelled' if isinstance(error, WorkCancelled) else getattr(error, 'reason', 'adapter_error')
        if type(reason) is not str or len(reason) > 128:
            reason = 'adapter_error'
        evidence_reason = reason if reason in ('cancelled', 'timeout') else (
            'ownership_lost' if reason == 'owner_or_policy_changed' else 'adapter_error')
        evidence = dict(**identity, kind='unknown', output=None, details=dict(reason=evidence_reason))
        observation['failure_reason'] = reason
        code = getattr(error, 'winerror', None)
        observation['winerror'] = code if type(code) is int and 0 <= code <= 2**32-1 else None
        raise DirectWriteError(reason, _canonical(evidence), _canonical(observation)) from error
