"""Explicit immutable offline-job snapshots; no worker start, restore or replay.

Uses the existing cooperating RecordingGate and ordinary-local-file checks.
Checksums detect corruption, not hostile authors. The action ledger alone owns
duplicate admission; this optional archive never supplies execution authority.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import os
import re
import threading
import uuid

from aurora_agent_manifest import _root, _inspect_root, _unique_object, parse_agent_manifest
from aurora_agent_storage import _no_owned_ancestor
from aurora_environment_lab import utc_now
from aurora_execution_history import canonical, ordinary
from aurora_offline_jobs import parse_offline_job, job_request_id
from aurora_recording_gate import RecordingGate

SCHEMA = 'aurora.offline-job-export.v1'
MARKER = '.aurora-job-history.json'
HANDLE = re.compile(r'[0-9a-f]{32}\Z')
HASH = re.compile(r'[0-9a-f]{64}\Z')
MAX_BYTES = 512 * 1024
MAX_RECORDS = 64
MAX_ENTRIES = 128
NOTICE = ('Historical job evidence only; current outcome is unknown. No worker, '
          'queue, lease, provider session, retry permission or action is restored. '
          'Recorded acknowledgements do not verify the semantic objective.')


class JobHistoryError(ValueError):
    def __init__(self, status, *, snapshot_id=None):
        self.status = status
        self.snapshot_id = snapshot_id
        super().__init__(status)


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _file_id(path, *, directory=False):
    info = ordinary(path, directory=directory)
    return [info.st_dev, info.st_ino]


def _read(path, bound=MAX_BYTES):
    before = ordinary(path)
    if not 0 < before.st_size <= bound:
        raise JobHistoryError('record_size_invalid')
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        if _identity(opened) != _identity(before):
            raise JobHistoryError('changed_during_read')
        raw = stream.read(bound + 1)
        after = os.fstat(stream.fileno())
    final = ordinary(path)
    if (len(raw) > bound or _identity(opened) != _identity(after) or
            _identity(before) != _identity(final) or before.st_ctime_ns != final.st_ctime_ns):
        raise JobHistoryError('changed_during_read')
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
        canonical(value)  # Reject non-finite JSON numbers, including retained receipts.
    except (ValueError, UnicodeError, TypeError, RecursionError) as error:
        raise JobHistoryError('corrupt_record') from error
    return value, raw


def _publish(path, raw):
    # Keep even partial/uncertain output. Never overwrite a previously used handle.
    with path.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _validated_snapshot(manifest, result):
    """Validate envelope consistency without discarding anomalous raw receipts."""
    raw = canonical(dict(manifest=manifest, result=result))
    if len(raw) > MAX_BYTES - 4096:
        raise JobHistoryError('snapshot_too_large')
    frozen = json.loads(raw)
    manifest, result = frozen['manifest'], frozen['result']
    utf8 = lambda value: json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    manifest = parse_agent_manifest(utf8(manifest))
    if type(result) is not dict or result.get('schema') != 'aurora.offline-job-result.v1':
        raise JobHistoryError('unsupported_result')
    required = {'schema','job','job_sha256','manifest_sha256','references_verified','status','phase',
                'terminal','queued_at','started_at','finished_at','binding','attempted_steps','completed_steps',
                'receipt_bytes','receipts','reason','cancel_requested','stop_reason','cleanup_complete',
                'cleanup_error','no_automatic_replay','scope'}
    optional = {'evidence_error','omitted_receipt','error_type','cleanup_scope','watchdog_alive'}
    if not required <= result.keys() or result.keys() - required - optional:
        raise JobHistoryError('invalid_result_fields')
    job = parse_offline_job(utf8(result['job']))
    if (result['job_sha256'] != hashlib.sha256(canonical(job)).hexdigest() or
            result['manifest_sha256'] != hashlib.sha256(canonical(manifest)).hexdigest() or
            any(job[k] != manifest[k] for k in ('agent_id','project_id')) or
            manifest['billing'] != dict(provider='none',route='offline',credential_ref=None) or manifest['shared_resources']):
        raise JobHistoryError('description_identity_mismatch')
    if result['references_verified'] is not False or result['no_automatic_replay'] is not True:
        raise JobHistoryError('unsupported_authority_claim')
    if result['status'] not in {'queued','running','completed','blocked','cancelled','budget_exhausted','failed','uncertain'}:
        raise JobHistoryError('invalid_recorded_status')
    if result['phase'] not in {'queued','starting','dispatching','closing','finished'}:
        raise JobHistoryError('invalid_recorded_phase')
    if result['binding'] is not None and type(result['binding']) is not dict:
        raise JobHistoryError('invalid_binding')
    binding = result['binding']
    if binding is not None and (len(canonical(binding))>16384 or
            any(binding.get(k)!=job[k] for k in ('agent_id','project_id')) or
            binding.get('billing_route')!='offline' or binding.get('backend')!='synthetic'):
        raise JobHistoryError('invalid_binding_identity')
    omitted = result.get('omitted_receipt')
    if omitted is not None and (type(omitted) is not dict or omitted.keys()!={'request_id','sha256','bytes'} or
            type(omitted['bytes']) is not int or omitted['bytes']<1 or
            not isinstance(omitted['sha256'],str) or not HASH.fullmatch(omitted['sha256']) or
            omitted['request_id'] not in [job_request_id(job,i) for i in range(len(job['steps']))]):
        raise JobHistoryError('invalid_omitted_receipt')
    for key in ('reason','stop_reason','scope','cleanup_error','cleanup_scope','evidence_error','error_type'):
        value = result.get(key)
        if value is not None and (not isinstance(value,str) or len(value)>2000):raise JobHistoryError('invalid_result_text')
    for key in ('terminal','cancel_requested'):
        if type(result[key]) is not bool:raise JobHistoryError('invalid_result_boolean')
    if result['cleanup_complete'] is not None and type(result['cleanup_complete']) is not bool:
        raise JobHistoryError('invalid_cleanup_status')
    for key in ('queued_at','started_at','finished_at'):
        value = result[key]
        if value is None and key != 'queued_at':continue
        if not isinstance(value,str) or not 1 <= len(value) <= 80:raise JobHistoryError('invalid_timestamp')
        if datetime.fromisoformat(value.replace('Z','+00:00')).utcoffset() is None:raise JobHistoryError('timezone_required')
    attempted, completed, receipts = result['attempted_steps'], result['completed_steps'], result['receipts']
    if (type(attempted) is not int or type(completed) is not int or
            not 0 <= completed <= attempted <= len(job['steps']) or type(receipts) is not list or
            not completed <= len(receipts) <= attempted or type(result['receipt_bytes']) is not int or
            result['receipt_bytes'] != sum(len(canonical(r)) for r in receipts) or
            result['receipt_bytes'] > job['limits']['max_receipt_bytes']):
        raise JobHistoryError('invalid_receipt_counts')
    if result['status'] == 'completed' and (completed != len(job['steps']) or result['terminal'] is not True):
        raise JobHistoryError('inconsistent_completion')
    return manifest, result


def inspect_job_record(record):
    """Compact coverage; preserve raw evidence separately, never infer live success."""
    result = record['result']; job = result['job']; binding = result['binding'] or {}
    steps = []
    for index, step in enumerate(job['steps']):
        request_id = job_request_id(job,index)
        receipt = result['receipts'][index] if index < len(result['receipts']) else None
        coverage = 'not_attempted_at_snapshot' if index >= result['attempted_steps'] else 'receipt_missing'
        status = None
        if receipt is not None:
            coverage = 'receipt_present_unconfirmed'; status = receipt.get('status') if type(receipt) is dict else None
            if type(receipt) is dict:
                correlation = receipt.get('correlation') or {}
                expected_op = 'watch' if step['op']=='watch' else 'act'
                correlated = (type(correlation) is dict and receipt.get('request_id')==request_id and
                    correlation.get('worker_request_id')==request_id and correlation.get('operation')==expected_op and
                    all(correlation.get(k)==binding.get(k) and binding.get(k) is not None
                        for k in ('agent_id','task_id','environment_id','epoch')))
                if not correlated:coverage = 'receipt_correlation_mismatch'
                elif index < result['completed_steps']:
                    evidence = receipt.get('worker_evidence') or {}
                    state = evidence.get('state') if type(evidence) is dict else None
                    acknowledged = (receipt.get('terminal') is True and
                        receipt.get('status')==('observed' if step['op']=='watch' else 'applied') and
                        receipt.get('current_dispatch') is not False and not receipt.get('duplicate_suppressed') and
                        not receipt.get('observation_is_historical') and type(state) is dict and
                        all(state.get(k)==binding.get(k) for k in ('environment_id','epoch')))
                    coverage = 'acknowledgement_recorded' if acknowledged else 'acknowledgement_evidence_mismatch'
        steps.append(dict(index=index,request_id=request_id,operation=step['op'],coverage=coverage,recorded_receipt_status=status))
    return dict(snapshot_id=record['snapshot_id'],saved_at=record['saved_at'],job_id=job['job_id'],sender_id=job['sender_id'],
        agent_id=job['agent_id'],project_id=job['project_id'],objective_preview=job['objective'][:180],
        objective_shortened=len(job['objective'])>180,reference_count=len(job['references']),references_verified=False,
        recorded_status=result['status'],recorded_phase=result['phase'],recorded_terminal=result['terminal'],
        recorded_reason=(result['reason'] or '')[:240],attempted_steps=result['attempted_steps'],acknowledged_steps=result['completed_steps'],
        receipt_bytes=result['receipt_bytes'],steps=steps,omitted_receipt=deepcopy(result.get('omitted_receipt')),
        binding={k:deepcopy(binding[k]) for k in ('binding_id','agent_id','project_id','task_id','environment_id','epoch',
            'requested_environment_id','backend','billing_route','pid','started_at') if k in binding} if binding else None,
        cleanup_complete=result['cleanup_complete'],cleanup_error=result['cleanup_error'],
        cleanup_scope=result.get('cleanup_scope'),watchdog_alive=result.get('watchdog_alive'),
        job_sha256=result['job_sha256'],manifest_sha256=result['manifest_sha256'],historical=True,current_outcome='unknown',
        semantic_objective_verified=False,can_resume=False,notice=NOTICE)


class OfflineJobHistory:
    """Explicit standalone archive. Construction is inert; reads never create it.

    No eviction, overwrite or replay APIs. Cooperating readers/writers use one
    existing OS gate; a moved/replaced root or guard invalidates ownership.
    """
    record_schema = SCHEMA
    owner_schema = 'aurora.job-history-owner.v1'
    marker_name = MARKER
    content_fields = ('manifest', 'result')
    notice = NOTICE

    def _validate_content(self, record):
        _validated_snapshot(record['manifest'], record['result'])

    def _inspect_record(self, record):
        return inspect_job_record(record)

    def _list_metadata(self, record):
        result=record['result'];job=result['job']
        return dict(job_id=job['job_id'],agent_id=job['agent_id'],recorded_status=result['status'])

    def __init__(self, root, *, capacity=MAX_RECORDS):
        self.root = _root(str(root)); self._marker = None; self._lock = threading.RLock()
        if type(capacity) is not int or not 1 <= capacity <= MAX_RECORDS:
            raise ValueError('capacity must be 1..64')
        self.capacity = capacity

    def _path(self, handle):
        if not isinstance(handle,str) or not HANDLE.fullmatch(handle):raise JobHistoryError('invalid_snapshot_id')
        return self.root/(handle+'.json')

    def _ownership(self):
        value, _ = _read(self.root/self.marker_name,4096)
        fields = {'schema','store_id','root','directory_id','guard_id'}
        if (type(value) is not dict or value.keys()!=fields or value['schema']!=self.owner_schema or
                not isinstance(value['store_id'],str) or not HANDLE.fullmatch(value['store_id']) or
                value['root']!=str(self.root) or value['directory_id']!=_file_id(self.root,directory=True) or
                value['guard_id']!=_file_id(self.root/'recording.guard') or
                self._marker is not None and value!=self._marker):
            raise JobHistoryError('ownership_changed')
        self._marker = value

    @contextmanager
    def _lease(self, *, write=False):
        with self._lock:
            _inspect_root(self.root,lambda: None,children=False)
            _no_owned_ancestor(self.root)
            gate = None
            try:
                if not os.path.lexists(self.root):
                    if not write:raise JobHistoryError('missing_store')
                    if self._marker is not None:raise JobHistoryError('ownership_changed')
                    ordinary(self.root.parent,directory=True)
                    self.root.mkdir()
                    gate = RecordingGate(self.root,exclusive=True)
                    marker = dict(schema=self.owner_schema,store_id=uuid.uuid4().hex,root=str(self.root),
                        directory_id=_file_id(self.root,directory=True),guard_id=_file_id(self.root/'recording.guard'))
                    _publish(self.root/self.marker_name,canonical(marker))
                else:
                    self._ownership()  # Never add a marker/guard to an unowned folder.
                    gate = RecordingGate(self.root,exclusive=write,create=False)
                self._ownership()
                yield
                self._ownership()
            finally:
                if gate is not None:gate.close()

    def _inventory(self):
        records = []; unrelated = 0
        with os.scandir(self.root) as entries:
            for index, entry in enumerate(entries):
                if index >= MAX_ENTRIES:raise JobHistoryError('directory_scan_limit')
                if entry.name in {self.marker_name,'recording.guard'}:continue
                if entry.name.endswith('.json') and HANDLE.fullmatch(entry.name[:-5]):records.append(entry.name[:-5])
                else:unrelated += 1
        if len(records)>MAX_RECORDS:raise JobHistoryError('archive_over_capacity')
        return sorted(records),unrelated

    def _load(self, handle):
        record, raw = _read(self._path(handle))
        fields = {'schema','store_id','snapshot_id','saved_at','sha256'} | set(self.content_fields)
        if (type(record) is not dict or record.keys()!=fields or record['schema']!=self.record_schema or
                record['snapshot_id']!=handle or record['store_id']!=self._marker['store_id'] or
                not isinstance(record['saved_at'],str) or not 1<=len(record['saved_at'])<=80):
            raise JobHistoryError('invalid_record')
        payload = {k:v for k,v in record.items() if k!='sha256'}
        if record['sha256']!=hashlib.sha256(canonical(payload)).hexdigest():raise JobHistoryError('checksum_mismatch')
        if datetime.fromisoformat(record['saved_at'].replace('Z','+00:00')).utcoffset() is None:
            raise JobHistoryError('timezone_required')
        self._validate_content(record)
        return record,raw

    def save(self, raw_manifest, result, *, snapshot_id=None):
        """Export one detached point, including running/uncertain points. No auto-save."""
        manifest,result = _validated_snapshot(parse_agent_manifest(raw_manifest),result)
        return self._save_content(dict(manifest=manifest,result=result),snapshot_id=snapshot_id)

    def _save_content(self, content, *, snapshot_id=None):
        """Shared immutable publication; subclasses supply a separately validated schema."""
        if set(content)!=set(self.content_fields):raise JobHistoryError('invalid_content_fields')
        content=json.loads(canonical(content))
        self._validate_content(content)
        handle = uuid.uuid4().hex if snapshot_id is None else snapshot_id; path = self._path(handle)
        with self._lease(write=True):
            if os.path.lexists(path):
                record,_ = self._load(handle)
                if any(record[key]!=value for key,value in content.items()):raise JobHistoryError('snapshot_conflict')
                # Re-establish fsync evidence even after a prior uncertain publication.
                try:
                    with path.open('r+b') as stream:os.fsync(stream.fileno())
                except OSError as error:raise JobHistoryError('publication_uncertain',snapshot_id=handle) from error
                status = 'already_saved'
            else:
                records,_ = self._inventory()
                if len(records)>=self.capacity:raise JobHistoryError('capacity_reached')
                payload = dict(schema=self.record_schema,store_id=self._marker['store_id'],snapshot_id=handle,
                    saved_at=utc_now(),**content)
                record = dict(payload,sha256=hashlib.sha256(canonical(payload)).hexdigest())
                raw = canonical(record)
                if len(raw)>MAX_BYTES:raise JobHistoryError('snapshot_too_large')
                try:_publish(path,raw)
                except OSError as error:raise JobHistoryError('publication_uncertain',snapshot_id=handle) from error
                status = 'saved'
            verified,wire = self._load(handle)
            if verified!=record or wire!=canonical(record):raise JobHistoryError('publication_verification_failed')
            return dict(status=status,snapshot_id=handle,sha256=record['sha256'],bytes=len(wire),original_preserved=True,
                inspection=self._inspect_record(record),integrity='checksum_matches_not_a_signature')

    def load(self, snapshot_id, *, include_record=False):
        if type(include_record) is not bool:raise TypeError('include_record must be Boolean')
        self._path(snapshot_id)
        with self._lease():
            record,raw = self._load(snapshot_id)
            result = dict(status='loaded',snapshot_id=snapshot_id,sha256=record['sha256'],bytes=len(raw),
                archive_identity=hashlib.sha256(canonical(self._marker)).hexdigest(),
                inspection=self._inspect_record(record),integrity='checksum_matches_not_a_signature')
            if include_record:result['record']=record
            return result

    def list(self):
        """Bounded metadata listing; invalid/partial records remain visible, untouched."""
        with self._lease():
            handles,unrelated = self._inventory(); rows=[]
            for handle in handles:
                try:
                    record,_ = self._load(handle)
                    rows.append(dict(snapshot_id=handle,status='available',saved_at=record['saved_at'],
                        sha256=record['sha256'],
                        **self._list_metadata(record)))
                except (OSError,ValueError,TypeError,RecursionError) as error:
                    rows.append(dict(snapshot_id=handle,status=getattr(error,'status','unreadable')))
            return dict(status='listed',records=rows,unrelated_files=unrelated,capacity=self.capacity,
                archive_identity=hashlib.sha256(canonical(self._marker)).hexdigest(),
                historical=True,notice=self.notice,retention='No automatic deletion or recovery; invalid records occupy capacity.')
