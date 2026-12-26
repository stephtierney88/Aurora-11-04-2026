"""Explicit immutable readback copies under a dedicated cooperating owner.

Controller Python API only. No source-path resolution, replay or automatic request
dispatch. Optional adoption uses the same owner/gate/journal. Scope is supplied by trusted controller setup, not by model arguments.
This is local ownership coordination, not an OS sandbox or authentication service.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import uuid

from aurora_control_plane import (MutationAdmissionJournal, control_plane_paths,
    MUTATION_ADMISSION_SCHEMA_VERSION, mutation_admission_id)
from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_readback_recovery import _canonical, _identity, preview_readback_recovery
from aurora_task_continuation import CommandReadbacks

SCHEMA = 'aurora.readback-store.v1'
CLIENT_ID = 'aurora-readback-storage-v1'
ADOPTION_OPERATION_CLIENT = 'aurora-readback-adopt-operation-v1'
ADOPTION_TARGET_CLIENT = 'aurora-readback-adopt-target-v1'
MAX_ADOPTIONS = 128
MARKER = '.aurora-readback-store.json'
MAX_OBJECTS = 128
MAX_OBJECT_BYTES = 128 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_JOURNAL_BYTES = 4 * 1024 * 1024
MAX_JOURNAL_ROW = 16384
HEX = re.compile(r'[0-9a-f]{64}\Z')
SCOPE_FIELDS = ('agent_id', 'project_id', 'workspace_id', 'environment_id')


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _read(path, limit):
    if not 0 < ordinary(path).st_size <= limit:
        raise ValueError('Invalid recovery file size; preserve and inspect.')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Recovery file exceeds its byte limit.')
    return raw


def _write_new(path, raw):
    with path.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _journal_check(root, *, allow_adoption=False):
    """Bound and correlate the shared journal format before permissive reload."""
    path = control_plane_paths(root)['mutation_log']
    if not os.path.lexists(path):
        return {}
    if ordinary(path).st_size > MAX_JOURNAL_BYTES:
        raise ValueError('Recovery journal capacity exceeded.')
    admitted, terminal, counts = {}, {}, {}
    clients = {CLIENT_ID}
    if allow_adoption: clients.update((ADOPTION_OPERATION_CLIENT, ADOPTION_TARGET_CLIENT))
    with path.open('rb') as stream:
        number = 0
        while raw := stream.readline(MAX_JOURNAL_ROW + 1):
            if number >= (MAX_OBJECTS + (2*MAX_ADOPTIONS if allow_adoption else 0)) * 2 or len(raw) > MAX_JOURNAL_ROW or not raw.endswith(b'\n'):
                raise ValueError('Incomplete or oversized recovery journal; no automatic repair.')
            number += 1
            row = json.loads(raw)
            if type(row) is not dict: raise ValueError('Recovery journal row must be an object.')
            key = row.get('request_id')
            client = row.get('client_id')
            if (row.get('schema_version') != MUTATION_ADMISSION_SCHEMA_VERSION
                    or not isinstance(client, str) or client not in clients or not isinstance(key, str)
                    or not HEX.fullmatch(key) or row.get('admission_id') != mutation_admission_id(client, key)
                    or not isinstance(row.get('command_digest'), str) or not HEX.fullmatch(row['command_digest'])):
                raise ValueError('Foreign or invalid recovery admission evidence.')
            identity = (client, key)
            if row.get('event') == 'mutation_admitted':
                if identity in admitted or row.get('disposition') != 'admitted':
                    raise ValueError('Duplicate recovery admission.')
                admitted[identity] = row['command_digest']
                counts[client] = counts.get(client, 0) + 1
                if counts[client] > (MAX_OBJECTS if client == CLIENT_ID else MAX_ADOPTIONS):
                    raise ValueError('Recovery admission capacity exceeded.')
            elif row.get('event') == 'mutation_terminal':
                receipt = row.get('receipt', {})
                if (type(receipt) is not dict or identity in terminal or admitted.get(identity) != row['command_digest']
                        or receipt.get('terminal') is not True
                        or receipt.get('client_id') != client or receipt.get('request_id') != key
                        or receipt.get('mutation_admission_id') != row['admission_id']
                        or receipt.get('command_digest') != row['command_digest']
                        or not isinstance(receipt.get('artifact_sha256'), str)
                        or not HEX.fullmatch(receipt['artifact_sha256'])):
                    raise ValueError('Uncorrelated recovery terminal evidence.')
                if client == CLIENT_ID:
                    if receipt.get('status') != 'stored' or receipt.get('artifact_id') != key:
                        raise ValueError('Invalid storage terminal evidence.')
                else:
                    if (receipt.get('status') not in {'adopted','duplicate_target','target_uncertain'}
                            or not isinstance(receipt.get('target_key'), str) or not HEX.fullmatch(receipt['target_key'])
                            or not isinstance(receipt.get('artifact_id'), str) or not HEX.fullmatch(receipt['artifact_id'])
                            or client == ADOPTION_TARGET_CLIENT and (receipt['target_key'] != key or receipt['status'] != 'adopted')):
                        raise ValueError('Invalid adoption terminal evidence.')
                terminal[identity] = receipt
            else:
                raise ValueError('Unsupported recovery journal record.')
    for (client, _), receipt in terminal.items():
        if client == ADOPTION_OPERATION_CLIENT:
            claim = (ADOPTION_TARGET_CLIENT, receipt['target_key'])
            if claim not in admitted:
                raise ValueError('Adoption operation lacks its target reservation.')
            if receipt['status'] in {'adopted','duplicate_target'}:
                target = terminal.get(claim, {})
                if any(receipt.get(k) != target.get(k) for k in ('artifact_id','artifact_sha256','record_id')):
                    raise ValueError('Adoption operation lacks matching target publication.')
    return counts


class BoundReadbackSource:
    """Controller-bound live source; a snapshot dictionary cannot substitute for it."""
    def __init__(self, owner, readbacks, session_id):
        self._owner, self._readbacks, self._session_id = owner, readbacks, session_id

    def preview(self, *, task_id, record_id):
        return self._owner.preview(self, task_id=task_id, record_id=record_id)


class ReadbackRecoveryOwner:
    """Opt-in dedicated storage lifetime. Existing volatile runtime stays untouched."""
    def __init__(self, root, *, scope, allow_adoption=False):
        if type(allow_adoption) is not bool: raise TypeError('allow_adoption must be Boolean.')
        self._allow_adoption = allow_adoption
        self._adoptions = None
        if type(scope) is not dict or set(scope) != set(SCOPE_FIELDS):
            raise ValueError('Select exact agent/project/workspace/environment identities.')
        self._scope = {name: _identity(scope[name]) for name in SCOPE_FIELDS}
        self.root = Path(os.path.abspath(root))
        self._lock = threading.RLock()
        self._closed = False
        self._faulted = False
        self._gate = None
        for parent in self.root.parents:
            ordinary(parent, directory=True)
        existed = os.path.lexists(self.root)
        if existed:
            ordinary(self.root, directory=True)
            # Never mark an arbitrary existing folder or borrow worker/runtime state.
            marker_raw = _read(self.root / MARKER, 4096)
        try:
            if not existed:
                self.root.mkdir()
            self._gate = RecordingGate(self.root, exclusive=True)
            info = ordinary(self.root, directory=True)
            directory_id = [info.st_dev, info.st_ino]
            if not existed:
                marker_raw = _canonical(dict(schema=SCHEMA, store_id=uuid.uuid4().hex,
                    scope=self._scope, directory_id=directory_id))
                _write_new(self.root / MARKER, marker_raw)
            self._marker_raw = marker_raw
            self._marker = json.loads(marker_raw)
            if (self._marker.get('schema') != SCHEMA or self._marker.get('scope') != self._scope
                    or self._marker.get('directory_id') != directory_id
                    or not re.fullmatch('[0-9a-f]{32}', str(self._marker.get('store_id', '')))):
                raise ValueError('Recovery storage scope or directory identity changed.')
            self._inventory()
            _journal_check(self.root, allow_adoption=allow_adoption)
            self._journal = MutationAdmissionJournal(self.root)
        except BaseException:
            self.close()
            raise

    def _inventory(self):
        for parent in [self.root, *self.root.parents]:
            ordinary(parent, directory=True)
        info = ordinary(self.root, directory=True)
        if ([info.st_dev, info.st_ino] != self._marker['directory_id']
                or _read(self.root / MARKER, 4096) != self._marker_raw):
            raise ValueError('Recovery owner evidence changed.')
        journal = control_plane_paths(self.root)['mutation_log'].name
        fixed = {MARKER, 'recording.guard', journal}
        objects, size = set(), 0
        with os.scandir(self.root) as entries:
            for number, entry in enumerate(entries):
                if number >= MAX_OBJECTS * 2 + 3:
                    raise ValueError('Recovery directory exceeds its entry bound.')
                info = ordinary(Path(entry.path))
                if entry.name in fixed:
                    if entry.name == journal and info.st_size > MAX_JOURNAL_BYTES - 2 * MAX_JOURNAL_ROW:
                        raise ValueError('Recovery journal is full; preserve originals.')
                    continue
                match = re.fullmatch(r'([0-9a-f]{64})\.(json|pending)', entry.name)
                if not match or info.st_size > MAX_OBJECT_BYTES:
                    raise ValueError('Unknown or oversized recovery artifact; preserve and inspect.')
                objects.add(match[1]); size += info.st_size
        if len(objects) > MAX_OBJECTS or size > MAX_TOTAL_BYTES:
            raise ValueError('Recovery artifact capacity exceeded.')
        return objects, size

    def _available(self):
        if self._closed or self._faulted:
            raise RuntimeError('Recovery owner closed/faulted; inspect before reopening.')
        return self._inventory()

    def bind(self, readbacks, *, session_id):
        """Trusted controller setup only; no source/identity supplied by a model call."""
        with self._lock:
            self._available()
            if type(readbacks) is not CommandReadbacks:
                raise TypeError('Bind the controller CommandReadbacks instance, not an imported snapshot.')
            return BoundReadbackSource(self, readbacks, _identity(session_id))

    @property
    def adoptions(self):
        """Explicit optional service sharing this owner, gate and admission journal."""
        with self._lock:
            self._available()
            if not self._allow_adoption:
                raise RuntimeError('Adoption requires explicit allow_adoption=True.')
            if self._adoptions is None:
                from aurora_readback_adoption import ReadbackAdoptions
                self._adoptions = ReadbackAdoptions(self)
            return self._adoptions

    def _freeze(self, source, task_id, record_id):
        if type(source) is not BoundReadbackSource or source._owner is not self:
            raise ValueError('Foreign recovery source binding.')
        snapshot = source._readbacks.snapshot()
        preview = preview_readback_recovery(snapshot, source_id=source._session_id,
            task_id=task_id, record_ids=[record_id]).view()
        provenance = dict(self._scope, runtime_session_id=source._session_id,
            task_id=task_id, record_id=record_id)
        key = _hash(_canonical(provenance))
        version = 'rbs1:' + _hash(_canonical(dict(store_id=self._marker['store_id'],
            provenance=provenance, preview_version=preview['version'])))
        row = next((row for row in snapshot['records'] if row['record_id'] == record_id), None)
        return preview, provenance, key, version, row

    def preview(self, source, *, task_id, record_id):
        with self._lock:
            self._available()
            preview, provenance, key, version, _ = self._freeze(source, task_id, record_id)
            return dict(version=version, artifact_id=key, provenance=provenance,
                evidence=preview, storage_written=False, context_included=False)

    def persist(self, source, *, task_id, record_id, expected_version, check=lambda: None):
        """Save one exact receipt revision once; uncertainty never permits replay."""
        with self._lock:
            objects, size = self._available()
            def guard():
                check()
                self._available()
            guard()
            preview, provenance, key, version, row = self._freeze(source, task_id, record_id)
            if expected_version != version:
                raise ValueError('Stale recovery preview; inspect the current source again.')
            if not preview['records'][0]['candidate_for_review']:
                raise ValueError('Only exact correlated full receipt payloads can be saved.')
            if row.get('record_kind') == 'recovered_receipt':
                raise ValueError('Store the original receipt; chained recovered copies are not supported.')
            # The first exact revision is immutable. A different operation label
            # cannot bypass this source-session/task/record identity reservation.
            content = dict(schema=SCHEMA, store_id=self._marker['store_id'], provenance=provenance,
                record=row, coverage='reviewed_receipt_fields_only')
            command = _canonical(content).decode('ascii')
            entry = self._journal.inspect_entry(client_id=CLIENT_ID, request_id=key)
            if entry is None and key in objects:
                raise ValueError('Artifact lacks admission evidence; preserve without replay.')
            if entry is None and (len(objects) >= MAX_OBJECTS
                    or _journal_check(self.root, allow_adoption=self._allow_adoption).get(CLIENT_ID, 0) >= MAX_OBJECTS):
                raise ValueError('Recovery record capacity reached; nothing deleted.')
            # Recording time belongs to the copy, not the original event.
            artifact = dict(content, recorded_at=datetime.now(timezone.utc).isoformat(),
                source_preview_version=preview['version'], original_event_time=None)
            raw = _canonical(artifact, MAX_OBJECT_BYTES)
            if entry is None and size + len(raw) > MAX_TOTAL_BYTES:
                raise ValueError('Recovery byte capacity reached; nothing deleted.')
            guard()
            try:
                decision = self._journal.reserve(command, client_id=CLIENT_ID, request_id=key,
                    message_id=task_id, command_name='PERSIST_READBACK')
                if decision['decision'] != 'admitted':
                    result = dict(status=decision['decision'], artifact_id=key,
                        duplicate_suppressed=True, storage_written=False, context_included=False,
                        storage_availability='not_rechecked')
                    if decision['decision'] == 'duplicate_terminal':
                        result['historical_receipt'] = deepcopy(decision['terminal_receipt'])
                    return result
                guard()
                pending = self.root / (key + '.pending')
                target = self.root / (key + '.json')
                _write_new(pending, raw)
                if _read(pending, MAX_OBJECT_BYTES) != raw:
                    raise ValueError('Recovery artifact verification failed.')
                guard()
                if os.path.lexists(target):
                    raise ValueError('Recovery target already exists; preserve originals.')
                # Atomic visibility under our exclusive cooperating owner. The
                # admission remains uncertain until the terminal record is durable.
                os.rename(pending, target)
                if _read(target, MAX_OBJECT_BYTES) != raw:
                    raise ValueError('Published recovery artifact changed.')
                guard()
                receipt = dict(client_id=CLIENT_ID, request_id=key, message_id=task_id,
                    mutation_admission_id=decision['admission_id'], command_digest=decision['command_digest'],
                    terminal=True, status='stored', artifact_id=key, artifact_sha256=_hash(raw),
                    artifact_bytes=len(raw), recorded_at=artifact['recorded_at'],
                    context_included=False, actions_replayed=False, model_consumption='unknown')
                if not self._journal.record_terminal(receipt):
                    raise RuntimeError('Recovery terminal receipt was not accepted.')
                return deepcopy(receipt)
            except Exception as error:
                self._faulted = True
                return dict(status='storage_uncertain', artifact_id=key, terminal=False,
                    error_type=type(error).__name__, context_included=False, actions_replayed=False)

    def read(self, artifact_id, *, expected_sha256):
        """Explicit exact bounded read; no reference traversal or model inclusion."""
        with self._lock:
            self._available()
            if not isinstance(artifact_id, str) or not HEX.fullmatch(artifact_id):
                raise ValueError('Exact recovery artifact identity required.')
            entry = self._journal.inspect_entry(client_id=CLIENT_ID, request_id=artifact_id)
            receipt = entry.get('terminal_receipt') if entry else None
            if not receipt:
                raise ValueError('Recovery publication is missing or uncertain.')
            if receipt.get('artifact_sha256') != expected_sha256:
                raise ValueError('Stale recovery artifact version.')
            raw = _read(self.root / (artifact_id + '.json'), MAX_OBJECT_BYTES)
            if len(raw) != receipt['artifact_bytes'] or _hash(raw) != expected_sha256:
                raise ValueError('Missing or corrupt recovery artifact; do not replay the command.')
            value = json.loads(raw)
            if (value.get('schema') != SCHEMA or value.get('store_id') != self._marker['store_id']
                    or any(value['provenance'].get(k) != v for k,v in self._scope.items())
                    or _hash(_canonical(value['provenance'])) != artifact_id):
                raise ValueError('Recovery artifact owner mismatch.')
            return value

    def catalogue(self, *, offset=0, limit=10):
        """Bounded metadata for explicit operator selection; never read payload bodies."""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError('Invalid recovery catalogue bounds.')
        with self._lock:
            objects, _ = self._available()
            keys = set(objects)
            _journal_check(self.root, allow_adoption=self._allow_adoption)
            journal = control_plane_paths(self.root)["mutation_log"]
            if journal.exists():
                for line in _read(journal, MAX_JOURNAL_BYTES).splitlines():
                    entry = json.loads(line)
                    if entry.get("client_id") == CLIENT_ID:keys.add(entry["request_id"])
            keys = sorted(keys)
            rows = []
            for key in keys[offset:offset+limit]:
                entry = self._journal.inspect_entry(client_id=CLIENT_ID, request_id=key)
                receipt = entry.get('terminal_receipt') if entry else None
                rows.append(dict(artifact_id=key, artifact_sha256=receipt.get('artifact_sha256') if receipt else None,
                    recorded_at=receipt.get('recorded_at') if receipt else None,
                    publication='recorded' if receipt else 'uncertain',
                    availability='not_verified', bytes=receipt.get('artifact_bytes') if receipt else None))
            return dict(offset=offset, total=len(keys), rows=rows, next_offset=offset+len(rows) if offset+len(rows)<len(keys) else None)

    def close(self):
        with self._lock:
            self._closed = True
            if self._gate is not None:
                self._gate.close()
                self._gate = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
