"""Opt-in Chat identity/storage catalog. Never imports history or starts a runtime.

One local cooperating owner uses Aurora's existing OS lease and mutation journal.
Chat identity is distinct from title, path, agent, provider session and credentials.
Scoped storage consumers are optional; no runtime or provider is started here.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import uuid

from aurora_agent_manifest import _root, _inspect_root, _overlap, _unique_object
from aurora_agent_storage import _read, _publish_new, _file_id, _entries, _no_owned_ancestor
from aurora_control_plane import (MutationAdmissionJournal, control_plane_paths,
    mutation_admission_id, normalize_identifier, MUTATION_ADMISSION_SCHEMA_VERSION)
from aurora_environment_lab import utc_now
from aurora_execution_history import canonical, ordinary
from aurora_recording_gate import RecordingGate

SCHEMA = 'aurora.chat-catalog.v1'
CHAT_SCHEMA = 'aurora.chat-storage.v1'
CATALOG_MARKER = '.aurora-chat-catalog.json'
CHAT_MARKER = '.aurora-chat-storage.json'
CLIENT_ID = 'aurora_chat_catalog'
SLOTS = ('history', 'context', 'queue', 'artifacts')
MAX_CHATS = 128
MAX_SETTINGS_WRITES = 512
MAX_JOURNAL_BYTES = 4 * 1024 * 1024
MAX_RECORD_BYTES = 65536
ID = re.compile(r'chat-[0-9a-f]{32}\Z')
REQUEST_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}\Z')
HEX = re.compile(r'[0-9a-f]{32}\Z')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')


class ChatCatalogBlocked(RuntimeError):
    """Ownership/publication is unavailable; preserve evidence, never replay."""


def _title(value):
    if (type(value) is not str or not value.strip() or value != value.strip()
            or len(value) > 160 or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError('Chat title must be 1..160 trimmed characters without controls.')
    value.encode('utf-8')
    return value


def _request_id(value):
    if type(value) is not str or not REQUEST_ID.fullmatch(value) or normalize_identifier(value) != value:
        raise ValueError('Use an exact bounded request ID; IDs are never normalized silently.')
    return value


class ChatCatalog:
    """Exclusive bounded catalog; explicit new roots or verified reopen only.

    Root and legacy_root must be separate ordinary local locations with existing
    parents. Legacy content is not scanned. Close drains this owner's serialized
    operation; it does not close agents, accounts, processes or another runtime.
    This bookkeeping does not isolate hostile/noncooperating filesystem writers.
    """
    def __init__(self, root, *, legacy_root, reserved_roots=(), allow_settings=False, allow_workers=None):
        self._lock = threading.RLock()
        self._closed = False
        self._faulted = False
        self._gate = None
        self._inputs = {}
        self._histories = {}
        self._workers = {}
        self._managed = {}
        self._worker_permit = None
        self._worker_control = None
        if type(allow_settings) is not bool:raise TypeError('allow_settings must be Boolean.')
        self.allow_settings = allow_settings
        if allow_workers is None:allow_workers = allow_settings
        if type(allow_workers) is not bool or (allow_workers and not allow_settings):
            raise ValueError('Temporary reviewers require enabled Chat settings and a Boolean capability.')
        self.allow_workers = allow_workers
        if type(reserved_roots) not in (list, tuple) or len(reserved_roots) > 30:
            raise ValueError('Supply at most 30 explicit reserved roots.')
        _, self.root = _inspect_root(_root(str(root)), lambda: None, children=False)
        _, self.legacy_root = _inspect_root(_root(str(legacy_root)), lambda: None, children=False)
        ordinary(self.root.parent, directory=True)
        ordinary(self.legacy_root, directory=True)
        for value in (str(self.legacy_root), *reserved_roots):
            _, reserved = _inspect_root(_root(value), lambda: None, children=False)
            if _overlap(self.root, reserved):
                raise ChatCatalogBlocked('Chat catalog overlaps a legacy/reserved location.')
        _no_owned_ancestor(self.root)
        try:
            if not os.path.lexists(self.root):
                self.root.mkdir()
                self._gate = RecordingGate(self.root, exclusive=True)
                self._marker = dict(schema=SCHEMA, catalog_id=uuid.uuid4().hex,
                    root=str(self.root), directory_id=_file_id(self.root), legacy_root=str(self.legacy_root))
                _publish_new(self.root / CATALOG_MARKER, self._marker)
            else:
                self._marker = _read(self.root / CATALOG_MARKER)
                self._validate_root()
                self._gate = RecordingGate(self.root, exclusive=True, create=False)
            self._guard_id = _file_id(self.root / 'recording.guard', directory=False)
            self._validate_root()
            self._rows = self._load()
            self._journal = MutationAdmissionJournal(self.root)
        except BaseException:
            self.close()
            raise

    def _validate_root(self):
        existing, physical = _inspect_root(self.root, lambda: None, children=False)
        value = _read(self.root / CATALOG_MARKER)
        if (not existing or physical != self.root or value != self._marker
                or set(value) != {'schema','catalog_id','root','directory_id','legacy_root'}
                or value['schema'] != SCHEMA or type(value['catalog_id']) is not str
                or not HEX.fullmatch(value['catalog_id']) or value['root'] != str(self.root)
                or value['legacy_root'] != str(self.legacy_root)
                or value['directory_id'] != _file_id(self.root)):
            raise ChatCatalogBlocked('Chat catalog ownership changed or is invalid.')
        if hasattr(self, '_guard_id') and self._guard_id != _file_id(self.root / 'recording.guard', directory=False):
            raise ChatCatalogBlocked('Catalog lease identity changed.')

    def _chat_id(self, request_id):
        return 'chat-' + uuid.uuid5(uuid.UUID(hex=self._marker['catalog_id']), request_id).hex

    def _journal_rows(self):
        """Strict wrapper around the shared journal: no ignored tails/foreign rows."""
        path = control_plane_paths(self.root)['mutation_log']
        if not os.path.lexists(path):return {}
        if ordinary(path).st_size > MAX_JOURNAL_BYTES:raise ChatCatalogBlocked('Catalog journal capacity exceeded.')
        rows = {}
        counts = {}
        consumed = 0
        with path.open('rb') as stream:
            while line := stream.readline(MAX_RECORD_BYTES + 1):
                consumed += len(line)
                if consumed > MAX_JOURNAL_BYTES or len(line) > MAX_RECORD_BYTES or not line.endswith(b'\n'):
                    raise ChatCatalogBlocked('Incomplete or oversized catalog journal record.')
                value = json.loads(line, object_pairs_hook=_unique_object)
                if (type(value) is not dict or type(value.get('schema_version')) is not str
                        or value.get('schema_version') != MUTATION_ADMISSION_SCHEMA_VERSION
                        or value.get('client_id') != CLIENT_ID):
                    raise ChatCatalogBlocked('Foreign catalog journal evidence.')
                request = _request_id(value.get('request_id'))
                digest = value.get('command_digest')
                if (type(digest) is not str or not DIGEST.fullmatch(digest)
                        or value.get('admission_id') != mutation_admission_id(CLIENT_ID, request)):
                    raise ChatCatalogBlocked('Invalid catalog admission identity.')
                if value.get('event') == 'mutation_admitted':
                    command = value.get('command_name')
                    if command == 'SAVE_CHAT_SETTINGS':
                        if not self.allow_settings:
                            raise ChatCatalogBlocked('Chat settings evidence requires explicit allow_settings=True; no downgrade.')
                        if type(value.get('message_id')) is not str or not ID.fullmatch(value['message_id']):
                            raise ChatCatalogBlocked('Settings admission needs an exact target Chat.')
                        bound = MAX_SETTINGS_WRITES
                    elif command == 'SAVE_PROJECT_SHELF':
                        from aurora_chat_project_shelves import MAX_WRITES, validate_admission
                        validate_admission(self,value)
                        # Keep a separate withdrawal for every admitted publication.
                        bound = MAX_WRITES * 2
                    elif command == 'CREATE_CHAT_STORAGE':bound = MAX_CHATS
                    elif isinstance(command, str) and command.startswith('CHAT_REVIEWER_'):
                        from aurora_chat_worker_records import validate_admission
                        validate_admission(self, value)
                        bound = MAX_CHATS
                    else:raise ChatCatalogBlocked('Unknown Chat mutation.')
                    count = counts.get(command, 0)
                    if request in rows or count >= bound or value.get('disposition') != 'admitted':
                        raise ChatCatalogBlocked('Repeated, foreign or excessive catalog admission.')
                    counts[command] = count + 1
                    rows[request] = dict(admission=value, receipt=None)
                elif value.get('event') == 'mutation_terminal':
                    row = rows.get(request);receipt = value.get('receipt')
                    if row and row['admission']['command_name'].startswith('CHAT_REVIEWER_'):
                        from aurora_chat_worker_records import validate_terminal
                        validate_terminal(self, value, row)
                        row['receipt'] = receipt
                        continue
                    if row and row['admission']['command_name'] == 'SAVE_PROJECT_SHELF':
                        from aurora_chat_project_shelves import validate_terminal
                        validate_terminal(self,value,row)
                        row['receipt'] = receipt
                        continue
                    if row and row['admission']['command_name'] == 'SAVE_CHAT_SETTINGS':
                        from aurora_chat_settings import validate_settings_receipt
                        validate_settings_receipt(value, row, self._marker['catalog_id'])
                        row['receipt'] = receipt
                        continue
                    if (row is None or row['receipt'] is not None or row['admission']['command_digest'] != digest
                            or type(receipt) is not dict or receipt.get('terminal') is not True
                            or set(receipt) != {'schema','status','terminal','client_id','request_id',
                                'mutation_admission_id','command_digest','catalog_id','chat_id',
                                'metadata_sha256','replay_attempted','runtime_activation','recorded_at'}
                            or receipt.get('schema') != 'aurora.chat-create-receipt.v1'
                            or receipt.get('replay_attempted') is not False or receipt.get('runtime_activation') is not False
                            or receipt.get('client_id') != CLIENT_ID or receipt.get('request_id') != request
                            or receipt.get('mutation_admission_id') != value['admission_id']
                            or receipt.get('command_digest') != digest or receipt.get('status') != 'created'
                            or receipt.get('catalog_id') != self._marker['catalog_id']
                            or receipt.get('chat_id') != self._chat_id(request)):
                        raise ChatCatalogBlocked('Uncorrelated catalog terminal receipt.')
                    row['receipt'] = receipt
                else:
                    raise ChatCatalogBlocked('Unknown catalog journal event; no repair attempted.')
        return rows

    def _metadata(self, path, request, row):
        value = _read(path / CHAT_MARKER)
        required = {'schema','catalog_id','chat_id','title','revision','created_at','request_id',
                    'command_digest','root','directory_id','slots'}
        schema = CHAT_SCHEMA
        if 'worker_id' in value:
            schema = 'aurora.chat-storage.managed.v1'
            required.add('worker_id')
        if (set(value) != required or value['schema'] != schema
                or value['catalog_id'] != self._marker['catalog_id'] or value['chat_id'] != path.name
                or value['request_id'] != request or value['command_digest'] != row['admission']['command_digest']
                or value['root'] != str(path) or value['directory_id'] != _file_id(path)
                or type(value['revision']) is not int or value['revision'] != 1
                or type(value['created_at']) is not str or not 1 <= len(value['created_at']) <= 64
                or type(value['slots']) is not dict or set(value['slots']) != set(SLOTS)):
            raise ChatCatalogBlocked('Chat storage identity changed or is invalid.')
        _title(value['title'])
        expected = self._intent(value['title'])
        if hashlib.sha256(expected.encode('utf-8')).hexdigest() != value['command_digest']:
            raise ChatCatalogBlocked('Chat metadata differs from admitted content.')
        for slot in SLOTS:
            if value['slots'][slot] != {'path':str(path / slot),'directory_id':_file_id(path / slot)}:
                raise ChatCatalogBlocked('Chat slot ownership changed.')
        if row['receipt'] is not None and row['receipt'].get('metadata_sha256') != hashlib.sha256(canonical(value)).hexdigest():
            raise ChatCatalogBlocked('Chat metadata no longer matches its receipt.')
        return value

    def _load(self):
        all_rows = self._journal_rows()
        rows = [(self._chat_id(k), k, v) for k,v in all_rows.items()
                if v['admission']['command_name'] == 'CREATE_CHAT_STORAGE']
        allowed = {CATALOG_MARKER, 'recording.guard', control_plane_paths(self.root)['mutation_log'].name}
        allowed.update(chat_id for chat_id, _, _ in rows)
        present = _entries(self.root, MAX_CHATS + 3)
        if present - allowed:
            raise ChatCatalogBlocked('Unowned catalog contents; preserve and inspect.')
        result = {}
        for chat_id, request, row in rows:
            path = self.root / chat_id
            metadata = None
            if chat_id in present:
                ordinary(path, directory=True)
                children = _entries(path, len(SLOTS) + 1)
                if children - {CHAT_MARKER,*SLOTS}:
                    raise ChatCatalogBlocked('Unexpected Chat root contents.')
                if CHAT_MARKER in children:
                    # _metadata obtains fresh ordinary, no-reparse identities for
                    # the directory and every slot, including partial admissions.
                    metadata = self._metadata(path, request, row)
                else:
                    # An interrupted allocation may have no marker yet. No receipt
                    # can substitute for the checks on its remaining directories.
                    for name in children:
                        ordinary(path / name, directory=True)
            if row['receipt'] is not None and metadata is None:
                raise ChatCatalogBlocked('Completed Chat storage is missing; no recreation attempted.')
            result[chat_id] = dict(chat_id=chat_id, catalog_id=self._marker['catalog_id'],
                status='created' if row['receipt'] else 'uncertain', metadata=metadata,
                receipt=row['receipt'], request_id=request, replay_allowed=False)
        for row in all_rows.values():
            if row['admission']['command_name'] == 'SAVE_CHAT_SETTINGS':
                target = result.get(row['admission']['message_id'])
                if target is None or target['status'] != 'created':
                    raise ChatCatalogBlocked('Settings target has no confirmed Chat allocation.')
        if any(r['admission']['command_name'].startswith('CHAT_REVIEWER_') for r in all_rows.values()):
            from aurora_chat_worker_records import load_workers
            self._workers, self._managed = load_workers(self, all_rows, result)
        elif self._managed or any('worker_id' in (row['metadata'] or {}) for row in result.values()):
            raise ChatCatalogBlocked('Managed child declaration is missing. No ordinary Chat conversion.')
        self._project_writes = sum(r['admission']['command_name']=='SAVE_PROJECT_SHELF'
                                   for r in all_rows.values())
        self._projects = {}
        self._project_publications = 0
        self._project_versions = {}
        if self._project_writes:
            from aurora_chat_project_shelves import replay
            self._projects = replay(self,result,all_rows)
        return result

    def _authorize_chat(self, chat_id, operation, permit=None):
        """Call under the catalog lock after refresh. Grants are consumed exactly once."""
        if chat_id not in self._managed:
            if permit is not None:
                raise ChatCatalogBlocked('A reviewer permit cannot target an ordinary Chat.')
            return
        if (permit is None or self._worker_permit is not permit or
                permit[:3] != (chat_id, operation, threading.get_ident())):
            raise ChatCatalogBlocked('This Chat belongs to a temporary reviewer. Use its parent controls.')
        self._worker_permit = None
        permit[3]()

    def require_ordinary(self, chat_id):
        """Keep generic dispatch, mutable settings and workspace tools out of managed Chats."""
        with self._lock:
            self._refresh()
            self._authorize_chat(chat_id, 'ordinary')

    @property
    def settings(self):
        """Explicit optional preferences service, sharing this owner's lease/journal."""
        if not self.allow_settings:raise ChatCatalogBlocked('Chat settings require allow_settings=True.')
        from aurora_chat_settings import ChatSettings
        return ChatSettings(self)

    def open_inputs(self, chat_id, *, _permit=None):
        """Explicit scoped input/recovery owner; never starts inference or imports history."""
        with self._lock:
            self._refresh()
            if not self.allow_settings:raise ChatCatalogBlocked('Chat inputs require enabled settings plans.')
            existing = self._inputs.get(chat_id)
            if existing is not None and not existing.closed:return existing
            from aurora_chat_inputs import ChatInputs
            channel = ChatInputs(self, chat_id, _permit=_permit)
            self._inputs[chat_id] = channel
            return channel

    def _refresh(self):
        if self._closed or self._faulted:raise ChatCatalogBlocked('Catalog owner is closed/faulted; close and inspect before further work.')
        try:
            self._validate_root()
            self._rows = self._load()
            self._journal.reload()
        except BaseException:
            self._faulted = True
            raise

    def open_history(self, chat_id, *, _permit=None, _existing_only=False):
        """Explicit scoped originals/turn-evidence owner; never restores live context."""
        with self._lock:
            self._refresh()
            existing = self._histories.get(chat_id)
            if existing is not None and not existing.closed:return existing
            from aurora_chat_history import ChatHistory
            history = ChatHistory(self, chat_id, _permit=_permit, _existing_only=_existing_only)
            self._histories[chat_id] = history
            return history

    def _intent(self, title):
        return canonical(dict(schema=SCHEMA, operation='create',catalog_id=self._marker['catalog_id'],title=title)).decode('utf-8')

    def list_chats(self, *, offset=0, limit=30):
        """Bounded detached metadata; never opens slot contents or selects a Chat."""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_CHATS:
            raise ValueError('Use a nonnegative offset and limit from 1 to 128.')
        with self._lock:
            self._refresh();rows=list(self._rows.values())
            return deepcopy(dict(catalog_id=self._marker['catalog_id'],total=len(rows),offset=offset,
                omitted_after=max(0,len(rows)-offset-limit),entries=rows[offset:offset+limit],
                legacy=dict(chat_id='legacy',kind='legacy_singleton',root=str(self.legacy_root),
                            imported=False,runtime_selected=None),runtime_activation=False))

    def inspect(self, chat_id):
        if type(chat_id) is not str or not ID.fullmatch(chat_id):raise ValueError('An exact generated Chat ID is required.')
        with self._lock:
            self._refresh()
            if chat_id not in self._rows:raise KeyError(chat_id)
            return deepcopy(self._rows[chat_id])

    def create(self, title, *, request_id, check=lambda: None, _permit=None):
        """Prepare empty owned slots once. Same-ID failures never replay creation."""
        title = _title(title);request_id = _request_id(request_id)
        def guarded_check():
            check()
            if self._closed or self._faulted:
                raise ChatCatalogBlocked('Catalog closed/faulted during cancellation check.')
            self._validate_root()
        with self._lock:
            self._refresh();guarded_check()
            chat_id = self._chat_id(request_id)
            self._authorize_chat(chat_id, 'create', _permit)
            if (chat_id not in self._managed and len(self._rows.keys() | self._managed.keys()) >= MAX_CHATS
                    and self._journal.inspect_entry(client_id=CLIENT_ID,request_id=request_id) is None):
                raise ChatCatalogBlocked('Catalog is full; no identity or evidence is evicted.')
            try:
                decision = self._journal.reserve(self._intent(title),client_id=CLIENT_ID,
                    request_id=request_id,command_name='CREATE_CHAT_STORAGE')
                if decision['decision'] != 'admitted':return deepcopy(decision)
                chat_id = self._chat_id(request_id);path = self.root / chat_id
                guarded_check();path.mkdir()
                directory_id = _file_id(path)
                slots = {}
                for name in SLOTS:
                    guarded_check();(path / name).mkdir()
                    slots[name] = dict(path=str(path/name),directory_id=_file_id(path/name))
                metadata = dict(schema=CHAT_SCHEMA,catalog_id=self._marker['catalog_id'],chat_id=chat_id,
                    title=title,revision=1,created_at=utc_now(),request_id=request_id,command_digest=decision['command_digest'],
                    root=str(path),directory_id=directory_id,slots=slots)
                if chat_id in self._managed:
                    metadata.update(schema='aurora.chat-storage.managed.v1', worker_id=self._managed[chat_id])
                guarded_check()
                if directory_id != _file_id(path) or any(slots[n]['directory_id'] != _file_id(path/n) for n in SLOTS):
                    raise ChatCatalogBlocked('Prepared Chat storage changed before publication.')
                _publish_new(path / CHAT_MARKER,metadata)
                receipt = dict(schema='aurora.chat-create-receipt.v1',status='created',terminal=True,
                    client_id=CLIENT_ID,request_id=request_id,mutation_admission_id=decision['admission_id'],
                    command_digest=decision['command_digest'],catalog_id=self._marker['catalog_id'],chat_id=chat_id,
                    metadata_sha256=hashlib.sha256(canonical(metadata)).hexdigest(),replay_attempted=False,
                    runtime_activation=False,recorded_at=utc_now())
                guarded_check()
                observed = self._metadata(path, request_id, {'admission':decision,'receipt':None})
                if observed != metadata:
                    raise ChatCatalogBlocked('Chat metadata changed before its terminal receipt.')
                if not self._journal.record_terminal(receipt):raise ChatCatalogBlocked('Creation receipt was not confirmed.')
                self._rows = self._load()
                return deepcopy(dict(decision='created',receipt=receipt,chat=self._rows[chat_id]))
            except BaseException:
                self._faulted = True
                raise

    def close(self):
        with self._lock:
            if self._worker_control is not None and self._worker_control._creating:
                raise ChatCatalogBlocked('Wait for reviewer preparation to finish before closing its catalog.')
            if self._worker_control is not None and (self._worker_control.active is not None or self._worker_control.draining()):
                raise ChatCatalogBlocked('Stop the active reviewer and wait for its receipt before closing.')
            for history in self._histories.values():history.close()
            self._histories.clear()
            for channel in self._inputs.values():channel.close()
            self._inputs.clear()
            self._closed = True
            if self._gate is not None:self._gate.close();self._gate = None

    def __enter__(self):return self
    def __exit__(self, *_):self.close()
