"""Opt-in local agent storage preparation, never worker activation or replay.

One cooperating registry owner holds the existing OS RecordingGate throughout
its lifetime. Immutable intent/ready evidence stays outside private agent roots.
Incomplete preparation is retained and blocked; no automatic repair or removal.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import uuid

from aurora_agent_manifest import _root, _inspect_root, _overlap, _unique_object, parse_agent_manifest, preview_agent_manifest
from aurora_environment_lab import utc_now
from aurora_execution_history import ordinary, canonical
from aurora_recording_gate import RecordingGate

SCHEMA = 'aurora.agent-storage.v1'
REGISTRY_MARKER = '.aurora-agent-registry.json'
AGENT_MARKER = '.aurora-agent-storage.json'
MAX_AGENTS = 64
MAX_RECORD_BYTES = 65536
CHILDREN = ('state', 'queue', 'artifacts')
HEX = re.compile('[0-9a-f]{32}\\Z')


class AgentStorageBlocked(RuntimeError):
    """Ownership, evidence or preparation is unavailable; retain all originals."""


def _file_id(path, *, directory=True):
    info = ordinary(path, directory=directory)
    return [info.st_dev, info.st_ino]


def _read(path, *, exact=False):
    """Read a bounded record. Opt-in immutable seals also require canonical bytes."""
    observed = ordinary(path)
    if not 0 < observed.st_size <= MAX_RECORD_BYTES:
        raise AgentStorageBlocked('Ownership record size is invalid.')
    with path.open('rb') as stream:
        if exact:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(observed, opened) or opened.st_nlink != 1:
                raise AgentStorageBlocked('A sealed record changed ownership or has multiple links.')
        raw = stream.read(MAX_RECORD_BYTES + 1)
    if len(raw) > MAX_RECORD_BYTES:
        raise AgentStorageBlocked('Ownership record exceeds the read bound.')
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if type(value) is not dict:
        raise AgentStorageBlocked('Ownership record must be an object.')
    if exact:
        current = ordinary(path)
        if (not os.path.samestat(opened, current) or current.st_nlink != 1
                or current.st_size != len(raw) or raw != canonical(value)):
            raise AgentStorageBlocked('A sealed record changed or has noncanonical bytes.')
    return value


def _publish_new(path, value):
    """Exclusive immutable publication. Torn/uncertain writes are never overwritten."""
    raw = canonical(value)
    if len(raw) > MAX_RECORD_BYTES:
        raise AgentStorageBlocked('Ownership record exceeds the write bound.')
    with path.open('xb') as stream:
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())


def _no_owned_ancestor(path):
    # Metadata only, bounded by the manifest path limit. No ancestor file bodies.
    for parent in path.parents:
        if any(os.path.lexists(parent / marker) for marker in
               (AGENT_MARKER, REGISTRY_MARKER, '.aurora-chat-catalog.json', '.aurora-chat-storage.json')):
            raise AgentStorageBlocked('A private agent/registry root cannot contain another owned root.')


def _entries(root, bound):
    names = set()
    with os.scandir(root) as entries:
        for entry in entries:
            names.add(entry.name)
            if len(names) > bound:
                raise AgentStorageBlocked('Storage metadata capacity exceeded; inspect without deleting evidence.')
    return names


def _key(agent_id):
    return hashlib.sha256(agent_id.encode('utf-8')).hexdigest()


class AgentStorageOwner:
    """Explicit registry lease; separate folders only, no credentials or live jobs.

    Parent folders must already exist. Only newly created roots or exact completed
    records from this registry are accepted. Close waits for bounded preparation;
    callers can provide a cooperative cancellation check. External noncooperating
    filesystem writers are not isolated by this trusted-local bookkeeping.
    """
    def __init__(self, registry_root, *, reserved_roots=(), check=lambda: None):
        self._lock = threading.RLock(); self._closed = False; self._gate = None
        self._records = {}
        if type(reserved_roots) not in (list, tuple) or len(reserved_roots) > 31:
            raise ValueError('Supply at most 31 reserved roots; the registry is reserved automatically.')
        self._reserved = tuple(reserved_roots)
        for value in self._reserved: _root(value)
        check()
        path = _root(str(registry_root))
        _, self.root = _inspect_root(path, check, children=False)
        for value in self._reserved:
            _, reserved = _inspect_root(_root(value), check, children=False)
            if _overlap(self.root,reserved):
                raise AgentStorageBlocked('Registry overlaps a reserved root; choose a separate metadata location.')
        _no_owned_ancestor(self.root)
        ordinary(self.root.parent, directory=True)
        try:
            if not os.path.lexists(self.root):
                check(); self.root.mkdir()
                self._gate = RecordingGate(self.root, exclusive=True)
                self._registry = dict(schema=SCHEMA, registry_id=uuid.uuid4().hex,
                    root=str(self.root), directory_id=_file_id(self.root))
                _publish_new(self.root / REGISTRY_MARKER, self._registry)
            else:
                # Never add a guard/marker to an arbitrary preexisting directory.
                ordinary(self.root, directory=True)
                self._registry = _read(self.root / REGISTRY_MARKER)
                self._validate_registry()
                self._gate = RecordingGate(self.root, exclusive=True, create=False)
            self._guard_id = _file_id(self.root / 'recording.guard', directory=False)
            self._validate_registry(); check(); self._records = self._load_records(check)
        except BaseException:
            if self._gate is not None: self._gate.close()
            self._closed = True
            # Retain even an incomplete registry. It is not silently adopted later.
            raise

    def _validate_registry(self):
        value = self._registry
        if (set(value) != {'schema','registry_id','root','directory_id'} or value['schema'] != SCHEMA
                or not isinstance(value['registry_id'],str) or not HEX.fullmatch(value['registry_id'])
                or value['root'] != str(self.root) or value['directory_id'] != _file_id(self.root)):
            raise AgentStorageBlocked('Registry identity changed or is unrecognized.')
        if _read(self.root / REGISTRY_MARKER) != value:
            raise AgentStorageBlocked('Registry marker changed.')

    def _require_open(self):
        if self._closed or self._gate is None:
            raise AgentStorageBlocked('Storage owner is closed; no preparation or lease authority.')

    def _load_records(self, check=lambda: None):
        names = _entries(self.root, 2 + 2 * MAX_AGENTS)
        fixed = {REGISTRY_MARKER, 'recording.guard'}
        files = names - fixed
        if any(not re.fullmatch('[0-9a-f]{64}\\.(intent|ready)\\.json', name) for name in files):
            raise AgentStorageBlocked('Unknown registry entries; no automatic adoption or cleanup.')
        intents = sorted(name for name in files if name.endswith('.intent.json'))
        if len(intents) > MAX_AGENTS:
            raise AgentStorageBlocked('Agent registry capacity reached.')
        records = {}
        for name in intents:
            check()
            value = _read(self.root / name)
            required = {'schema','registry_id','allocation_id','agent_id','manifest','manifest_sha256','root','created_at','phase'}
            if set(value) != required or value['schema'] != SCHEMA or value['phase'] != 'intent':
                raise AgentStorageBlocked('Invalid preparation intent; preserve evidence.')
            wire = canonical(value['manifest']); manifest = parse_agent_manifest(wire)
            if (value['registry_id'] != self._registry['registry_id'] or value['agent_id'] != manifest['agent_id']
                    or name != _key(value['agent_id'])+'.intent.json'
                    or value['manifest_sha256'] != hashlib.sha256(wire).hexdigest()
                    or not isinstance(value['allocation_id'],str) or not HEX.fullmatch(value['allocation_id'])
                    or not isinstance(value['created_at'],str) or not value['created_at']
                    or str(_root(value['root'])) != value['root']):
                raise AgentStorageBlocked('Preparation identity mismatch.')
            # Preserve canonical physical root from preparation; no metadata scan
            # into agent contents on registry startup.
            ready_name = _key(value['agent_id'])+'.ready.json'
            ready = _read(self.root / ready_name) if ready_name in files else None
            if ready is not None: self._validate_ready_record(value, ready)
            records[value['agent_id']] = dict(intent=value, ready=ready)
        if files != {name for agent,row in records.items() for name in
                     [_key(agent)+'.intent.json', *([_key(agent)+'.ready.json'] if row['ready'] else [])]}:
            raise AgentStorageBlocked('Ready evidence has no matching intent.')
        return records

    def _validate_ready_record(self, intent, ready):
        required = {'schema','registry_id','allocation_id','agent_id','manifest_sha256','root','phase','prepared_at','directory_id','children_ids'}
        if (set(ready) != required or ready['schema'] != SCHEMA or ready['phase'] != 'ready'
                or any(ready[k] != intent[k] for k in ['registry_id','allocation_id','agent_id','manifest_sha256','root'])
                or not isinstance(ready['prepared_at'],str) or not ready['prepared_at']
                or type(ready['children_ids']) is not dict or set(ready['children_ids']) != set(CHILDREN)):
            raise AgentStorageBlocked('Ready evidence does not match the immutable intent.')
        for identity in [ready['directory_id'], *ready['children_ids'].values()]:
            if type(identity) is not list or len(identity)!=2 or any(type(v) is not int or v<0 for v in identity):
                raise AgentStorageBlocked('Invalid prepared directory identity.')

    def _verify_prepared(self, row, check):
        intent, ready = row['intent'], row['ready']
        if ready is None:
            raise AgentStorageBlocked('Preparation is incomplete or uncertain; no automatic retry, repair or replay.')
        target = Path(intent['root']); _inspect_root(target, check)
        if (_file_id(target) != ready['directory_id'] or _read(target / AGENT_MARKER) != ready
                or _entries(target,4) != {AGENT_MARKER,*CHILDREN}):
            raise AgentStorageBlocked('Prepared root/marker changed; no automatic adoption.')
        for child in CHILDREN:
            check()
            if _file_id(target/child) != ready['children_ids'][child]:
                raise AgentStorageBlocked('A private directory was replaced; preserve contents.')

    def prepare(self, raw_manifest, *, peers=(), check=lambda: None):
        """Create a fresh owned root or verify a completed exact allocation; no jobs."""
        with self._lock:
            def guard():
                self._require_open(); check(); self._require_open()
            guard(); _inspect_root(self.root,guard,children=False); self._validate_registry()
            if _file_id(self.root/'recording.guard',directory=False) != self._guard_id:
                raise AgentStorageBlocked('Registry guard changed; ownership is uncertain.')
            self._records = self._load_records(guard)
            manifest = parse_agent_manifest(raw_manifest); wire = canonical(manifest)
            digest = hashlib.sha256(wire).hexdigest(); agent = manifest['agent_id']
            existing = self._records.get(agent)
            if existing and existing['intent']['manifest_sha256'] != digest:
                raise AgentStorageBlocked('Agent identity already has a different declaration; migration must be explicit.')
            known = [canonical(r['intent']['manifest']) for key,r in self._records.items() if key!=agent]
            # Reuse the shared preview in bounded batches; every stored reservation
            # matters even when a registry exceeds the preview's 32-peer UI bound.
            preview = preview_agent_manifest(wire, peers=peers,
                reserved_roots=[str(self.root),*self._reserved], check=guard)
            if preview['status']!='compatible':raise AgentStorageBlocked('Declaration conflicts with supplied roots/peers.')
            for start in range(0,len(known),32):
                other = preview_agent_manifest(wire, peers=known[start:start+32],check=guard)
                if other['status']!='compatible':raise AgentStorageBlocked('Declaration conflicts with retained agent reservations.')
            target = Path(preview['paths']['state']).parent
            _no_owned_ancestor(target)
            if any(_overlap(target,Path(row['intent']['root'])) for key,row in self._records.items() if key!=agent):
                raise AgentStorageBlocked('Root overlaps a retained physical allocation; no automatic reuse.')
            if existing:
                if str(target)!=existing['intent']['root']:raise AgentStorageBlocked('Resolved root changed.')
                self._verify_prepared(existing,guard)
                return self._receipt(existing,'already_prepared')
            if len(self._records)>=MAX_AGENTS:raise AgentStorageBlocked('Agent registry capacity reached; no evidence evicted.')
            ordinary(target.parent,directory=True)
            if os.path.lexists(target):raise AgentStorageBlocked('Private root already exists without this exact ownership; it is not adopted.')
            intent = dict(schema=SCHEMA, registry_id=self._registry['registry_id'], allocation_id=uuid.uuid4().hex,
                agent_id=agent, manifest=manifest, manifest_sha256=digest, root=str(target), phase='intent',created_at=utc_now())
            guard(); _publish_new(self.root/(_key(agent)+'.intent.json'),intent)
            # From here, every failure retains intent/partial files. Reopening never
            # repairs it implicitly or erases duplicate/action evidence elsewhere.
            self._records[agent]=dict(intent=intent,ready=None)
            guard(); target.mkdir()
            for child in CHILDREN:
                guard(); _inspect_root(target,guard); (target/child).mkdir()
            ready = {k:intent[k] for k in ['schema','registry_id','allocation_id','agent_id','manifest_sha256','root']}
            ready.update(phase='ready',prepared_at=utc_now(),directory_id=_file_id(target),
                         children_ids={name:_file_id(target/name) for name in CHILDREN})
            guard(); _publish_new(target/AGENT_MARKER,ready)
            self._verify_prepared(dict(intent=intent,ready=ready),guard)
            guard(); _publish_new(self.root/(_key(agent)+'.ready.json'),ready)
            self._records[agent]=dict(intent=intent,ready=ready)
            return self._receipt(self._records[agent],'prepared')

    def _receipt(self, row, status):
        return dict(status=status,allocation_id=row['intent']['allocation_id'],agent_id=row['intent']['agent_id'],
            manifest_sha256=row['intent']['manifest_sha256'],registry_root=str(self.root),
            paths={name:str(Path(row['intent']['root'])/name) for name in CHILDREN},
            registry_lease='held_by_this_owner',execution_authority='not_granted',provider_access='not_checked',
            notice='Storage preparation only. Saved receipts do not grant ownership or resume any job.')

    def summary(self):
        """Cached evidence; ready is preparation status, not active worker state."""
        with self._lock:
            return dict(root=str(self.root),closed=self._closed,registry_lease='closed' if self._closed else 'held',
                agents=[dict(agent_id=key,allocation_id=row['intent']['allocation_id'],
                    phase='ready' if row['ready'] else 'incomplete',root=row['intent']['root']) for key,row in self._records.items()])

    def close(self):
        with self._lock:
            if self._gate is not None:self._gate.close();self._gate=None
            self._closed=True

    def __enter__(self):return self
    def __exit__(self,*_):self.close()
