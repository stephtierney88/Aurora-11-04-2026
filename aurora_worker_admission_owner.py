"""Explicit coordinator lifetime; existing journal and OS gate authorities.

Use a dedicated lab directory, never a live runtime's control-plane directory.
The gate coordinates cooperating owners, not arbitrary writers or remote peers.
Provider routes are optional; the default still admits worker records only.
"""
import json
import os
from pathlib import Path
import re
import threading
from contextlib import contextmanager

from aurora_control_plane import (MutationAdmissionJournal, control_plane_paths,
    MUTATION_ADMISSION_SCHEMA_VERSION, mutation_admission_id, validate_mutation_progress)
from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_worker_admission import WorkerCoordinator, CLIENT_ID, identifier
from aurora_agent_routes import AgentProviderRoutes, CLIENT_ID as PROVIDER_CLIENT_ID
from aurora_direct_routes import DirectRoutes, CLIENT_ID as DIRECT_CLIENT_ID

MAX_JOURNAL_BYTES = 32 * 1024 * 1024
MAX_RECORD_BYTES = 64 * 1024


def validate_worker_journal(root, *, allow_providers=False, allow_direct=False):
    """Reject incomplete/foreign evidence without repairing or discarding originals."""
    if type(allow_providers) is not bool:
        raise TypeError('allow_providers must be Boolean.')
    if type(allow_direct) is not bool:
        raise TypeError('allow_direct must be Boolean.')
    clients = {CLIENT_ID, PROVIDER_CLIENT_ID} if allow_providers else {CLIENT_ID}
    if allow_direct:clients.add(DIRECT_CLIENT_ID)
    paths = control_plane_paths(root)
    if paths['command_log'].exists() or paths['command_log'].is_symlink():
        raise ValueError('Use a dedicated worker admission directory, not runtime command logs.')
    path = paths['mutation_log']
    if not path.exists() and not path.is_symlink():
        return
    if ordinary(path).st_size > MAX_JOURNAL_BYTES:
        raise ValueError('Worker admission capacity exceeded; preserve evidence and inspect.')
    admitted, terminal, progress_ids = {}, set(), {}
    consumed = 0
    with path.open('rb') as source:
        while line := source.readline(MAX_RECORD_BYTES + 1):
            consumed += len(line)
            if consumed > MAX_JOURNAL_BYTES:
                raise ValueError('Worker admission capacity exceeded; preserve evidence and inspect.')
            if len(line) > MAX_RECORD_BYTES or not line.endswith(b'\n'):
                raise ValueError('Incomplete or oversized worker admission record; no automatic repair.')
            row = json.loads(line)
            if (not isinstance(row, dict) or row.get('schema_version') != MUTATION_ADMISSION_SCHEMA_VERSION
                    or type(row.get('client_id')) is not str or row.get('client_id') not in clients):
                raise ValueError('Unrecognized worker admission evidence.')
            client = row['client_id']
            request_id = identifier(row.get('request_id'), 'request_id')
            key = (client, request_id)
            digest = row.get('command_digest')
            admission_id = mutation_admission_id(client, request_id)
            if (row.get('admission_id') != admission_id or not isinstance(digest, str)
                    or not re.fullmatch('[0-9a-f]{64}', digest)):
                raise ValueError('Worker admission identity mismatch.')
            if row.get('event') == 'mutation_admitted':
                if key in admitted or row.get('disposition') != 'admitted':
                    raise ValueError('Repeated or invalid worker admission.')
                admitted[key] = digest
            elif row.get('event') == 'mutation_progress':
                progress = validate_mutation_progress(row.get('progress'))
                stages = progress_ids.setdefault(key, set())
                if (client != DIRECT_CLIENT_ID or key in terminal or admitted.get(key) != digest
                        or progress['client_id'] != client or progress['request_id'] != request_id
                        or progress['mutation_admission_id'] != admission_id
                        or progress['command_digest'] != digest or len(stages) >= 16
                        or progress['progress_id'] in stages):
                    raise ValueError('Uncorrelated direct progress evidence.')
                stages.add(progress['progress_id'])
            elif row.get('event') == 'mutation_terminal':
                receipt = row.get('receipt')
                if (key in terminal or admitted.get(key) != digest
                        or not isinstance(receipt, dict) or receipt.get('terminal') is not True
                        or receipt.get('client_id') != client
                        or receipt.get('request_id') != request_id
                        or receipt.get('mutation_admission_id') != admission_id
                        or receipt.get('command_digest') != digest):
                    raise ValueError('Uncorrelated worker terminal evidence.')
                terminal.add(key)
            else:
                raise ValueError('Unknown worker journal event.')


class _OwnedProviderRoutes(AgentProviderRoutes):
    """Borrow the owner's journal/gate for the full existing submission lifetime."""
    def __init__(self, owner, journal):
        super().__init__(journal)
        self._admission_owner = owner

    def submit(self, *args, **kwargs):
        with self._admission_owner._operation():
            return super().submit(*args, **kwargs)


class _OwnedDirectRoutes(DirectRoutes):
    """Share gate, fault state and full operation lifetime; default stays off."""
    def __init__(self, owner, journal):
        super().__init__(journal)
        self._admission_owner = owner

    def _available(self):
        super()._available()
        owner = self._admission_owner
        if owner._closing or owner._closed or owner._faulted():
            raise RuntimeError('Shared owner is closing or faulted.')

    def configure(self, *args, **kwargs):
        with self._admission_owner._operation():
            return super().configure(*args, **kwargs)

    def submit(self, *args, **kwargs):
        with self._admission_owner._operation():
            return super().submit(*args, **kwargs)


class WorkerAdmissionOwner:
    """One exclusive journal lifetime; close drains existing calls without replay."""
    def __init__(self, root, *, allow_providers=False, allow_direct=False):
        if type(allow_providers) is not bool:
            raise TypeError('allow_providers must be Boolean.')
        if type(allow_direct) is not bool:
            raise TypeError('allow_direct must be Boolean.')
        self.root = Path(os.path.abspath(root))
        self._lock = threading.RLock()
        self._active = 0
        self._closing = False
        self._closed = False
        self._gate = None
        self._providers = None
        self._direct = None
        self.allow_providers = allow_providers
        self.allow_direct = allow_direct
        # Refuse redirecting ancestors before creating anything. The permanent
        # guard must never be deleted/replaced while any owner can be alive.
        for parent in reversed([self.root, *self.root.parents]):
            if os.path.lexists(parent): ordinary(parent, directory=True)
            else: parent.mkdir()
        try:
            self._gate = RecordingGate(self.root, exclusive=True)
            validate_worker_journal(self.root, allow_providers=allow_providers, allow_direct=allow_direct)
            self._coordinator = WorkerCoordinator(MutationAdmissionJournal(self.root))
            if allow_providers:
                self._providers = _OwnedProviderRoutes(self, self._coordinator.journal)
            if allow_direct:
                self._direct = _OwnedDirectRoutes(self, self._coordinator.journal)
        except BaseException:
            if self._gate is not None: self._gate.close()
            self._closed = True
            raise

    @property
    def provider_routes(self):
        """Explicit optional routes; owner creation never configures or binds them."""
        if self._providers is None:
            raise RuntimeError('Provider routes require explicit allow_providers=True at owner creation.')
        return self._providers

    @contextmanager
    def _operation(self):
        with self._lock:
            if self._closing or self._closed:
                raise RuntimeError('Worker admission owner is closing/closed; no dispatch.')
            if (self.allow_providers or self.allow_direct) and self._faulted():
                raise RuntimeError('Shared admission owner is faulted; inspect evidence before new work.')
            self._active += 1
        try:
            yield
        finally:
            with self._lock:
                self._active -= 1
                if self._closing and not self._active:
                    self._release()

    def submit(self, worker, request, *, agent_id, task_id):
        with self._operation():
            return self._coordinator.submit(worker, request, agent_id=agent_id, task_id=task_id)

    def _faulted(self):
        return (self._coordinator.faulted or bool(self._providers and self._providers.faulted)
                or bool(self._direct and self._direct.faulted))

    @property
    def direct_routes(self):
        if self._direct is None:
            raise RuntimeError('Direct routes require explicit allow_direct=True at owner creation.')
        return self._direct

    def summary(self):
        """Cached metadata only; no disk reads, reopen or admission."""
        with self._lock:
            value = dict(root=str(self.root), closing=self._closing, closed=self._closed,
                active_calls=self._active, faulted=self._faulted(),
                accepting=not (self._closing or self._closed or self._faulted()),
                journal=self._coordinator.journal.summary())
            if self.allow_providers:
                value.update(providers_enabled=True, provider_faulted=self._providers.faulted)
            if self.allow_direct:
                value.update(direct_enabled=True, direct_faulted=self._direct.faulted)
            return value

    def _release(self):
        if self._gate is not None:
            self._gate.close()
            self._gate = None
        self._closed = True

    def close(self):
        """Signal optional providers and drain calls before release. No worker stop."""
        with self._lock:
            self._closing = True
            if self._providers is not None:
                self._providers.close()
            if self._direct is not None:
                self._direct.close()
            if not self._active:
                self._release()
            return self._closed

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
