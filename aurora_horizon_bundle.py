"""Dormant six-horizon documents and detached views; no runtime publication.

The original task document remains a strict v1/v2/v3/legacy document. The wrapper
adds native near/extra-long rows without changing its fields or inferring them
from hierarchy levels. Content digests are evidence, not live edit/admission tokens.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid

import aurora_goal_store as tasks
from aurora_horizon_identity import HORIZON_FIELDS, valid_uid, PROVENANCE_IDENTITY_SCHEMA
from aurora_horizon_provenance import validate_provenance, validate_write_evidence, updated_provenance

BUNDLE_SCHEMA = 'aurora_horizon_bundle_v1'
EXTENSION_SCHEMA = 'aurora_horizon_extension_v1'
NATIVE_HORIZONS = ('immediate', 'near', 'short', 'medium', 'long', 'extra_long')
EXTENDED_HORIZONS = ('near', 'extra_long')
COLLAPSED_HORIZONS = ('immediate', 'short', 'medium', 'long')
MAX_BYTES = tasks.MAX_BYTES
MAX_EXTENSION_ROWS = 10000  # Codec safety bound; not a runtime capacity default.


class BundleWriteError(RuntimeError):
    """I/O uncertainty for callers; a publication attempt is never safe to auto-retry."""
    def __init__(self, message, *, commitment, destination, cleanup_path=None):
        super().__init__(message)
        self.commitment = commitment
        self.destination = str(destination)
        self.cleanup_path = str(cleanup_path) if cleanup_path is not None else None


class HorizonExtensionState:
    """Caller-owned extension state; no lock, admission, persistence or scheduler.

    A fresh instance rotates the edit epoch even when saved content is identical.
    Runtime integration must use the shared publication service under its locks.
    """
    def __init__(self, saved=None):
        self._value = create_extension() if saved is None else _validate_extension(saved, set())
        self.epoch = uuid.uuid4().hex
        self.revision = 1

    def export(self):
        """Return detached persisted content, excluding session-only edit tokens."""
        return _validate_extension(self._value, set())


def normalize_horizon(value):
    """Explicit aliases for this new service only; old command parsers stay strict."""
    if not isinstance(value, str):
        raise ValueError('Horizon selector must be text.')
    name = value.strip().lower()
    name = {'extra-long': 'extra_long', 'xlong': 'extra_long'}.get(name, name)
    if name not in NATIVE_HORIZONS:
        raise ValueError('Unknown horizon selector.')
    return name


def _bytes(value, *, pretty=False):
    try:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                          indent=2 if pretty else None,
                          separators=None if pretty else (',', ':')).encode('utf-8')
    except (TypeError, ValueError, RecursionError, UnicodeError) as error:
        raise ValueError('Horizon document is not finite UTF-8 JSON.') from error
    if len(data) > MAX_BYTES:
        raise ValueError('Horizon document exceeds size limit.')
    return data


def _digest(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def new_extension_entry(text, *, goal_uid=None, evidence=None):
    """Explicitly allocate one dormant row; never infer an old row's identity."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('New horizon entry requires nonempty text.')
    if goal_uid is not None and not valid_uid(goal_uid):
        raise ValueError('Invalid linked goal UID.')
    row = dict(entry_id=uuid.uuid4().hex, text=text, revision=1, goal_uid=goal_uid)
    if evidence is not None:
        event = validate_write_evidence(evidence, operations={'replace', 'append', 'hierarchy_sync'})
        row['provenance'] = updated_provenance(None, event, content_changed=True, created=True)
    _bytes(row)
    return row


def create_extension(*, near=None, extra_long=None):
    """None means not recorded; an explicit list (including []) is recorded."""
    values = dict(near=near, extra_long=extra_long)
    result = dict(schema_version=EXTENSION_SCHEMA,
                  coverage={k: 'not_recorded' if v is None else 'recorded' for k, v in values.items()},
                  rows={k: [] if v is None else copy.deepcopy(v) for k, v in values.items()})
    return _validate_extension(result, set())


def _validate_extension(value, existing_ids):
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'coverage', 'rows'}
            or value['schema_version'] != EXTENSION_SCHEMA):
        raise ValueError('Invalid horizon extension envelope.')
    rows, coverage = value['rows'], value['coverage']
    if (not isinstance(rows, dict) or set(rows) != set(EXTENDED_HORIZONS)
            or not isinstance(coverage, dict) or set(coverage) != set(EXTENDED_HORIZONS)):
        raise ValueError('Invalid extension horizon fields.')
    seen, count = set(existing_ids), 0
    for horizon in EXTENDED_HORIZONS:
        status, entries = coverage[horizon], rows[horizon]
        if status not in ('recorded', 'not_recorded') or not isinstance(entries, list):
            raise ValueError('Invalid extension coverage or rows.')
        if status == 'not_recorded' and entries:
            raise ValueError('Unrecorded extension cannot contain rows.')
        count += len(entries)
        if count > MAX_EXTENSION_ROWS:
            raise ValueError('Too many extension rows.')
        for row in entries:
            fields = {'entry_id', 'text', 'revision', 'goal_uid'}
            if not isinstance(row, dict) or set(row) not in (fields, fields | {'provenance'}):
                raise ValueError('Invalid extension entry fields.')
            if not valid_uid(row['entry_id']) or row['entry_id'] in seen:
                raise ValueError('Horizon entry IDs must be globally unique.')
            seen.add(row['entry_id'])
            if not isinstance(row['text'], str) or not row['text'].strip():
                raise ValueError('Extension entry requires nonempty text.')
            if type(row['revision']) is not int or row['revision'] < 1:
                raise ValueError('Invalid extension entry revision.')
            if row['goal_uid'] is not None and not valid_uid(row['goal_uid']):
                raise ValueError('Invalid extension goal UID.')
            if 'provenance' in row:
                validate_provenance(row['provenance'])
    _bytes(value)
    return copy.deepcopy(value)


def validate_bundle(value):
    """Detach/validate all data without normalizing absent old fields into stored data."""
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'task', 'extension'}
            or value['schema_version'] != BUNDLE_SCHEMA):
        raise ValueError('Invalid horizon bundle envelope.')
    _bytes(value)
    result = copy.deepcopy(value)
    state = tasks.validate_document(result['task'])
    ids = {row['entry_id'] for rows in state.get('horizon_identity', {}).get('rows', {}).values()
           for row in rows}
    result['extension'] = _validate_extension(result['extension'], ids)
    return result


def from_task_document(document, *, extension=None):
    """Wrap an existing task, preserving absence and hierarchy; no base ID allocation."""
    return validate_bundle(dict(schema_version=BUNDLE_SCHEMA, task=document,
                                extension=create_extension() if extension is None else extension))


def bundle_version(bundle):
    """Content identity only; future runtime publication must also bind a live epoch."""
    return _digest(validate_bundle(bundle))


def encode_bundle(bundle):
    return _bytes(validate_bundle(bundle), pretty=True)


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('Duplicate JSON field in horizon document.')
        value[key] = item
    return value


def decode_bundle(data):
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise ValueError('Expected bounded horizon document bytes.')
    try:
        value = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise ValueError('Invalid horizon document JSON.') from error
    return validate_bundle(value)


def read_bundle(path):
    with Path(path).open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    return decode_bundle(data), hashlib.sha256(data).hexdigest()


def _create_document(path, data, check_cancel):
    """Publish a new file by exclusive hard-link; never replace any existing path.

    Unsupported filesystems fail with no rename/overwrite fallback. The caller
    owns admission and uncertainty after commitment. No cancellation after link.
    """
    path = Path(path)
    temporary = None
    attempted = False
    failure = None
    cleanup_error = None
    with tasks.GOAL_LOCK:
        check_cancel()
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.aurora-horizon-',
                                             suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            check_cancel()
            attempted = True
            os.link(temporary, path)
        except BaseException as error:
            failure = error
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError as error:
                    cleanup_error = error
        if failure is not None:
            if not attempted and cleanup_error is None:
                raise failure
            # FileExistsError proves this exclusive link did not replace a target;
            # other publication errors may follow a committed operation/lost ack.
            commitment = 'not_created' if isinstance(failure, FileExistsError) else 'unknown' if attempted else 'not_attempted'
            raise BundleWriteError('Horizon document write failed; inspect before retrying.',
                                   commitment=commitment, destination=path,
                                   cleanup_path=temporary if cleanup_error else None) from failure
        receipt = dict(path=str(path), bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                       publication='created', replaces_existing=False)
        if cleanup_error is not None:
            receipt.update(cleanup_warning=type(cleanup_error).__name__, cleanup_path=str(temporary))
        return receipt


def write_bundle(path, bundle, *, check_cancel=lambda: None):
    """Create-only rich document; no live memory or existing file changes."""
    check_cancel()
    frozen = validate_bundle(bundle)
    receipt = _create_document(path, _bytes(frozen, pretty=True), check_cancel)
    return dict(receipt, schema_version=BUNDLE_SCHEMA, source_version=_digest(frozen))


def project_bundle(bundle, *, view='full', limits=None, offset=0, limit=50):
    """Read a bounded page; mapping/caps never change native rows or merge equal text."""
    frozen = validate_bundle(bundle)
    if view not in ('full', 'collapsed'):
        raise ValueError('View must be full or collapsed.')
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('Use nonnegative offset and page limit 1..200.')
    display_order = NATIVE_HORIZONS if view == 'full' else COLLAPSED_HORIZONS
    if limits is None:
        limits = {}
    if not isinstance(limits, dict):
        raise ValueError('View limits must be a mapping.')
    caps = {}
    for name, cap in limits.items():
        normalized = normalize_horizon(name)
        if normalized not in display_order or normalized in caps or type(cap) is not int or cap < 0:
            raise ValueError('Invalid or duplicate display-bucket limit.')
        caps[normalized] = cap
    original = frozen['task'].get('state', {}) if 'schema_version' in frozen['task'] else frozen['task']
    state = tasks.validate_document(frozen['task'])
    identity = state.get('horizon_identity', {}).get('rows', {})
    goals = {}
    pending = list(state['goals_list'])
    while pending:
        goal = pending.pop()
        if goal.get('uid'):
            goals[goal['uid']] = goal
        pending.extend(goal['sub_goals'])
    eligible, coverage = [], {}
    native_counts = dict.fromkeys(NATIVE_HORIZONS, 0)
    kept = dict.fromkeys(display_order, 0)
    omitted = dict.fromkeys(NATIVE_HORIZONS, 0)
    for native in NATIVE_HORIZONS:
        display = {'near': 'short', 'extra_long': 'long'}.get(native, native) if view == 'collapsed' else native
        if native in EXTENDED_HORIZONS:
            entries = frozen['extension']['rows'][native]
            coverage[native] = frozen['extension']['coverage'][native]
        else:
            field = HORIZON_FIELDS[native]
            coverage[native] = 'field_present' if field in original else 'not_recorded'
            entries = identity.get(field)
            if entries is None:
                entries = [dict(text=value, entry_id=None, revision=None, goal_uid=None)
                           for value in state[field]]
        native_counts[native] = len(entries)
        for index, entry in enumerate(entries):
            if display in caps and kept[display] >= caps[display]:
                omitted[native] += 1
                continue
            kept[display] += 1
            target = entry['goal_uid']
            row = dict(copy.deepcopy(entry), native_horizon=native, display_horizon=display,
                       source_index=index, identity='recorded' if entry['entry_id'] else 'not_recorded',
                       text_is_string=isinstance(entry['text'], str),
                       link_state='unlinked' if target is None else 'resolved' if target in goals else 'missing',
                       record_digest=_digest([native, entry]))
            eligible.append(row)
    # Canonical native order makes near precede short and extra-long follow long.
    return dict(schema_version='aurora_horizon_view_v1', source_version=_digest(frozen), view=view,
                coverage=coverage, native_counts=native_counts, display_counts=kept,
                omitted_by_cap=omitted, limits=caps, offset=offset, limit=limit,
                eligible_count=len(eligible), source_count=sum(native_counts.values()),
                omitted_before=min(offset, len(eligible)), omitted_after=max(0, len(eligible)-offset-limit),
                entries=eligible[offset:offset+limit], mutation=False)


def preview_task_export(bundle, *, format='versioned'):
    """Return an old-format candidate and complete extension/identity loss disclosure."""
    frozen = validate_bundle(bundle)
    if format not in ('legacy', 'versioned'):
        raise ValueError('Unknown task export format.')
    state = tasks.validate_document(frozen['task'])
    identity = state.get('horizon_identity')
    identity_lost = format == 'legacy' and identity is not None
    provenance_lost = identity_lost and identity['schema_version'] == PROVENANCE_IDENTITY_SCHEMA
    if identity_lost:
        state.pop('horizon_identity')
        pending = list(state['goals_list'])
        while pending:
            goal = pending.pop()
            goal.pop('uid', None)
            pending.extend(goal['sub_goals'])
    schema = (tasks.PROVENANCE_TASK_SCHEMA if identity and identity['schema_version'] == PROVENANCE_IDENTITY_SCHEMA
              else tasks.IDENTITY_TASK_SCHEMA if identity else tasks.SCHEMA)
    document = state if format == 'legacy' else dict(schema_version=schema, state=state)
    tasks.validate_document(document)
    losses = {h: dict(count=len(frozen['extension']['rows'][h]),
                     entry_ids=[r['entry_id'] for r in frozen['extension']['rows'][h]],
                     coverage=frozen['extension']['coverage'][h]) for h in EXTENDED_HORIZONS}
    return dict(source_version=_digest(frozen), format=format, document=document, lossy=True,
                extension_omitted=losses, identity_omitted=identity_lost,
                provenance_omitted=bool(provenance_lost),
                notice='Old formats omit the extension, its coverage and row metadata even when empty. Rich original required for restoration.')


def export_task_document(path, bundle, *, expected_version, allow_loss=False, format='versioned',
                         check_cancel=lambda: None):
    """Create an old-format copy after exact-version loss acknowledgement; never replace."""
    check_cancel()
    preview = preview_task_export(bundle, format=format)
    if expected_version != preview['source_version']:
        raise ValueError('Horizon source changed; inspect the export again.')
    if allow_loss is not True:
        raise ValueError('Explicit loss acknowledgement is required.')
    receipt = _create_document(path, _bytes(preview['document'], pretty=True), check_cancel)
    return dict(receipt, **{key: value for key, value in preview.items() if key != 'document'})
