"""Optional durable input receipts and explicit recovery; never auto-replay.

One runtime owns the file lease. Atomic snapshots precede queue admission and
request submission; a crash leaves held/uncertain input for operator inspection.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import uuid
from aurora_message_routes import validate_message_route_intent, message_route_digest

SCHEMA = 'aurora_input_recovery_v1'
COMPACT_SCHEMA = 'aurora_input_recovery_v2'
ARCHIVE_SCHEMA = 'aurora_input_recovery_v3'
RESULT_SCHEMA = 'aurora_memory_command_result_v1'
COMMANDS = {'SHOW_INPUT_RECOVERY', 'CANCEL_QUEUED_INPUT', 'RETRY_INPUT',
            'SHOW_INPUT_RECOVERY_STATUS', 'ACK_INPUT_RECOVERY_DIAGNOSTIC',
            'INSPECT_INPUT_RECOVERY_STORAGE',
            'PREVIEW_INPUT_RECOVERY_ARCHIVE',
            'PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION', 'ACTIVATE_INPUT_RECOVERY_ARCHIVE',
            'PREVIEW_INPUT_RECOVERY_COMPACTION', 'COMPACT_INPUT_RECOVERY',
            'PREVIEW_INPUT_RECONCILIATION', 'RECONCILE_INPUT_DELIVERY'}
PHASES = {'queued', 'claimed', 'preparing', 'prepared', 'submitted', 'responded',
          'failed', 'cancelled', 'not_sent', 'held', 'uncertain'}
ACTIVE = {'claimed', 'preparing', 'prepared', 'submitted'}
DEFAULT_MAX_ROWS = 1000
DEFAULT_MAX_TOMBSTONES = 10000
MAX_BYTES = 8 * 1024 * 1024
ARCHIVE_SEGMENT_SCHEMA = 'aurora_input_recovery_segment_v1'
ARCHIVE_PREVIEW_SCHEMA = 'aurora_input_recovery_archive_preview_v1'
ARCHIVE_SEGMENT_MAX_BYTES = 4 * 1024 * 1024
ARCHIVE_SEGMENT_MAX_RECORDS = 10000
ARCHIVE_STAGING_MAX_OBJECTS = 8
ARCHIVE_STAGING_MAX_BYTES = 32 * 1024 * 1024
ARCHIVE_MANIFEST_MAX_SEGMENTS = 8
ARCHIVE_MANIFEST_MAX_BYTES = 32 * 1024 * 1024
ARCHIVE_ORIGINAL_SCHEMA = 'aurora_input_recovery_original_v1'
ARCHIVE_ORIGINAL_MAX_OBJECTS = 8
ARCHIVE_ORIGINAL_MAX_BYTES = 64 * 1024 * 1024
STORAGE_INSPECTION_SECONDS = 2.0
_DIGEST_PATTERN = re.compile(r'[0-9a-f]{64}')


def _recovery_storage_stat(path, *, directory=False):
    """Metadata only; never follow a link/reparse point or read object contents."""
    try:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            return dict(state='redirected', bytes=None)
        if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
            return dict(state='unexpected_type', bytes=None)
        return dict(state='present', bytes=None if directory else info.st_size)
    except FileNotFoundError:
        return dict(state='missing', bytes=None)
    except OSError as error:
        return dict(state='unavailable', bytes=None, error_type=type(error).__name__)


def _inspect_recovery_directory(directory, references, *, limit, object_cap, byte_cap, tick):
    """Bounded direct children only; absence from one snapshot is not disposal permission."""
    state = _recovery_storage_stat(directory, directory=True)
    result = dict(directory=directory.name, state=state['state'], complete=False, stop_reason=None,
                  objects=[], references=[], observed_objects=0, observed_regular_bytes=0,
                  object_limit=object_cap, byte_limit=byte_cap, contents_verified=False)
    if state['state'] == 'missing':
        result.update(complete=True, stop_reason='directory_missing')
    elif state['state'] != 'present':
        result['stop_reason'] = state['state']
    for reference in references:
        if not tick():
            result['stop_reason'] = 'time_budget';break
        observed = (_recovery_storage_stat(directory / reference['filename']) if state['state'] == 'present'
                    else dict(state='missing' if state['state'] == 'missing' else 'not_checked', bytes=None))
        result['references'].append(dict(filename=reference['filename'], declared_bytes=reference['bytes'],
            **observed, size_matches=(observed['bytes'] == reference['bytes'] if observed['state'] == 'present' else None)))
    names = {reference['filename'] for reference in references}
    if state['state'] == 'present' and result['stop_reason'] != 'time_budget':
        try:
            with os.scandir(directory) as entries:
                while True:
                    if not tick():result['stop_reason']='time_budget';break
                    entry = next(entries, None)
                    if entry is None:result.update(complete=True,stop_reason='exhausted');break
                    if len(result['objects']) >= limit:result['stop_reason']='entry_limit';break
                    observed = _recovery_storage_stat(directory / entry.name)
                    result['objects'].append(dict(filename=entry.name,
                        relation='listed_in_initial_snapshot' if entry.name in names else 'not_listed_in_initial_snapshot',
                        **observed))
        except OSError as error:
            result.update(stop_reason='scan_error',error_type=type(error).__name__)
    result['observed_objects'] = len(result['objects'])
    result['observed_regular_bytes'] = sum(item['bytes'] or 0 for item in result['objects'])
    exact = result['complete'] and all(item['state']=='present' for item in result['objects'])
    result['byte_coverage'] = 'complete_metadata' if exact else 'lower_bound'
    result['new_object_slots_upper_bound'] = max(0,object_cap-result['observed_objects'])
    result['remaining_bytes_upper_bound'] = max(0,byte_cap-result['observed_regular_bytes'])
    result['capacity_state'] = ('at_or_over_limit' if result['observed_objects']>=object_cap or result['observed_regular_bytes']>=byte_cap
                                else 'within_metadata_limits' if exact else 'unknown')
    result['references_complete'] = len(result['references']) == len(references)
    result['reference_metadata_state'] = ('not_checked' if not result['references_complete'] else
        'not_applicable' if not references else
        'sizes_match_only' if all(item['state']=='present' and item['size_matches'] for item in result['references']) else
        'missing_unavailable_or_size_mismatch')
    return result


class RecoveryArchiveCommitUncertain(RuntimeError):
    """The active snapshot may have changed; only verified reopening can resolve it."""


def is_digest(value):
    """Exact lowercase ASCII SHA-256 shape; retain full validation on every read."""
    return isinstance(value, str) and len(value) == 64 and _DIGEST_PATTERN.fullmatch(value) is not None


def text_digest(text):
    return hashlib.sha256(text.encode('utf-8', errors='surrogatepass')).hexdigest()


def decode_recovery_document(data):
    """Bounded JSON decoding with duplicate fields rejected at every depth."""
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise ValueError('Recovery document exceeds size limit.')
    def unique_pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate recovery JSON field.')
            result[key] = value
        return result
    return json.loads(data, object_pairs_hook=unique_pairs)


def validate_archive_original(descriptor):
    if (not isinstance(descriptor, dict)
            or set(descriptor) != {'schema_version', 'filename', 'sha256', 'bytes', 'source_schema'}
            or descriptor['schema_version'] != ARCHIVE_ORIGINAL_SCHEMA
            or not is_digest(descriptor['sha256']) or descriptor['filename'] != descriptor['sha256'] + '.json'
            or type(descriptor['bytes']) is not int or not 1 <= descriptor['bytes'] <= MAX_BYTES
            or descriptor['source_schema'] not in {SCHEMA, COMPACT_SCHEMA, ARCHIVE_SCHEMA}):
        raise ValueError('Invalid preserved recovery original descriptor.')


def read_recovery_original(directory, descriptor):
    """Verify a named original snapshot; returning bytes never restores it."""
    validate_archive_original(descriptor)
    directory = _archive_directory(directory)
    path = directory / descriptor['filename']
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode) or path.resolve().parent != directory.resolve():
        raise ValueError('Preserved recovery original must be an unredirected regular file.')
    with path.open('rb') as source:
        raw = source.read(MAX_BYTES + 1)
    if len(raw) != descriptor['bytes'] or hashlib.sha256(raw).hexdigest() != descriptor['sha256']:
        raise ValueError('Preserved recovery original bytes/digest mismatch.')
    document = decode_recovery_document(raw)
    if not isinstance(document, dict) or document.get('schema_version') != descriptor['source_schema']:
        raise ValueError('Preserved recovery original schema mismatch.')
    return raw


def preserve_recovery_original(directory, data, descriptor, *, check):
    """Publish and verify an immutable original without overwriting older evidence."""
    validate_archive_original(descriptor)
    if len(data) != descriptor['bytes'] or hashlib.sha256(data).hexdigest() != descriptor['sha256']:
        raise ValueError('Original candidate bytes/digest mismatch.')
    check()
    directory = Path(directory)
    directory.mkdir(exist_ok=True)
    directory = _archive_directory(directory)
    target, temporary = directory / descriptor['filename'], None
    try:
        if not target.exists():
            _check_archive_staging_capacity(directory, len(data), max_objects=ARCHIVE_ORIGINAL_MAX_OBJECTS,
                                            max_bytes=ARCHIVE_ORIGINAL_MAX_BYTES)
            with tempfile.NamedTemporaryFile(dir=directory, prefix='.aurora-original-', suffix='.pending', delete=False) as output:
                temporary = Path(output.name)
                output.write(data); output.flush(); os.fsync(output.fileno())
            check()
            with temporary.open('rb') as source:
                stored = source.read(MAX_BYTES + 1)
            if len(stored) != descriptor['bytes'] or hashlib.sha256(stored).hexdigest() != descriptor['sha256']:
                raise ValueError('Preserved recovery original staging failed verification.')
            try:
                os.link(temporary, target)
            except FileExistsError:
                pass
        read_recovery_original(directory, descriptor)
        check()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def validate_recovery_tombstone(key, record):
    """One identity contract shared by the active index and immutable segments."""
    if (not is_digest(key) or not isinstance(record, dict)
            or set(record) not in ({'text_sha256', 'text_chars', 'phase', 'attempt'},
                                  {'text_sha256', 'text_chars', 'phase', 'attempt', 'route_sha256'})
            or not is_digest(record['text_sha256']) or type(record['text_chars']) is not int
            or not 1 <= record['text_chars'] <= 64000 or record['phase'] not in {'responded', 'cancelled'}
            or type(record['attempt']) is not int or record['attempt'] < 1):
        raise ValueError('Invalid recovery deduplication record.')
    if 'route_sha256' in record and not is_digest(record['route_sha256']):
        raise ValueError('Invalid recovery route digest.')


def validate_archive_descriptor(descriptor):
    """Require an exact bounded locator; a filename is never an arbitrary path."""
    if (not isinstance(descriptor, dict)
            or set(descriptor) != {'schema_version', 'filename', 'sha256', 'bytes', 'record_count'}
            or descriptor['schema_version'] != ARCHIVE_SEGMENT_SCHEMA
            or not is_digest(descriptor['sha256'])
            or descriptor['filename'] != descriptor['sha256'] + '.json'
            or type(descriptor['bytes']) is not int or not 1 <= descriptor['bytes'] <= ARCHIVE_SEGMENT_MAX_BYTES
            or type(descriptor['record_count']) is not int
            or not 1 <= descriptor['record_count'] <= ARCHIVE_SEGMENT_MAX_RECORDS):
        raise ValueError('Invalid recovery archive descriptor.')


def validate_archive_segment(data, descriptor):
    """Verify exact bytes, canonical JSON, identity schema and count before use."""
    validate_archive_descriptor(descriptor)
    if (not isinstance(data, bytes) or len(data) != descriptor['bytes']
            or hashlib.sha256(data).hexdigest() != descriptor['sha256']):
        raise ValueError('Recovery archive bytes/digest mismatch.')

    def unique_pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate recovery archive field.')
            result[key] = value
        return result

    payload = json.loads(data, object_pairs_hook=unique_pairs)
    if (not isinstance(payload, dict) or set(payload) != {'schema_version', 'records'}
            or payload['schema_version'] != ARCHIVE_SEGMENT_SCHEMA
            or not isinstance(payload['records'], dict)
            or len(payload['records']) != descriptor['record_count']):
        raise ValueError('Invalid recovery archive records.')
    for key, record in payload['records'].items():
        validate_recovery_tombstone(key, record)
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if data != canonical:
        raise ValueError('Recovery archive is not canonical.')
    return payload['records']


def _archive_directory(directory):
    directory = Path(directory)
    if (directory.is_symlink() or not directory.is_dir()
            or directory.resolve() != directory.parent.resolve() / directory.name):
        raise ValueError('Recovery archive directory must be a local, unredirected directory.')
    return directory


def read_archive_segment(directory, descriptor):
    """Read only a named verified segment; never discover or activate archives."""
    validate_archive_descriptor(descriptor)
    directory = _archive_directory(directory)
    path = directory / descriptor['filename']
    if (path.is_symlink() or not stat.S_ISREG(path.stat().st_mode)
            or path.resolve().parent != directory.resolve()):
        raise ValueError('Recovery archive must be an unredirected regular file.')
    with path.open('rb') as handle:
        data = handle.read(ARCHIVE_SEGMENT_MAX_BYTES + 1)
    return validate_archive_segment(data, descriptor)


def validate_archive_manifest(descriptors):
    """Validate explicit references and aggregate limits without opening files."""
    if not isinstance(descriptors, list) or not 1 <= len(descriptors) <= ARCHIVE_MANIFEST_MAX_SEGMENTS:
        raise ValueError('Recovery archive manifest must reference 1..8 segments.')
    seen, used = set(), 0
    for descriptor in descriptors:
        validate_archive_descriptor(descriptor)
        if descriptor['sha256'] in seen:
            raise ValueError('Duplicate recovery archive reference.')
        seen.add(descriptor['sha256'])
        used += descriptor['bytes']
    if used > ARCHIVE_MANIFEST_MAX_BYTES:
        raise ValueError('Recovery archive manifest exceeds the byte limit.')


def read_archive_index(directory, descriptors, *, active_keys=()):
    """Verify every referenced segment before returning a duplicate lookup index."""
    descriptors = copy.deepcopy(descriptors)
    validate_archive_manifest(descriptors)
    active_keys, index = set(active_keys), {}
    for descriptor in descriptors:
        records = read_archive_segment(directory, descriptor)
        if set(records) & (active_keys | index.keys()):
            raise ValueError('Recovery archive identity overlaps another archive or active record.')
        index.update(records)
    return index


def _check_archive_staging_capacity(directory, additional_bytes, *, max_objects=None, max_bytes=None):
    """Count all existing objects, including crash leftovers; never auto-delete."""
    max_objects = ARCHIVE_STAGING_MAX_OBJECTS if max_objects is None else max_objects
    max_bytes = ARCHIVE_STAGING_MAX_BYTES if max_bytes is None else max_bytes
    count, used = 0, 0
    for path in directory.iterdir():
        count += 1
        if count >= max_objects:
            raise ValueError('Recovery archive staging is full; inspect retained objects.')
        if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError('Unexpected recovery archive staging object.')
        used += path.stat().st_size
        if used + additional_bytes > max_bytes:
            raise ValueError('Recovery archive staging byte limit reached.')
    if additional_bytes > max_bytes:
        raise ValueError('Recovery archive staging byte limit reached.')


def parse_arguments(name, args):
    name, args = name.upper(), list(args)
    if any(not isinstance(arg, str) or '\x00' in arg for arg in args):
        raise ValueError('Recovery arguments must be text without NUL.')
    if name == 'INSPECT_INPUT_RECOVERY_STORAGE':
        if len(args)>1:
            raise ValueError('Use INSPECT_INPUT_RECOVERY_STORAGE([limit=32]).')
        limit=int(args[0]) if args else 32
        if not 1<=limit<=64:
            raise ValueError('Storage inspection limit is 1..64 entries per directory.')
        return dict(limit=limit)
    if name == 'SHOW_INPUT_RECOVERY_STATUS':
        if args:
            raise ValueError('SHOW_INPUT_RECOVERY_STATUS takes no arguments.')
        return {}
    if name in {'PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION', 'ACTIVATE_INPUT_RECOVERY_ARCHIVE'}:
        apply = name == 'ACTIVATE_INPUT_RECOVERY_ARCHIVE'
        if (apply and len(args) != 3) or (not apply and len(args) > 1):
            raise ValueError('Preview activation with [limit]; apply requires limit, exact preview version, activate_v3.')
        limit = int(args[0]) if args else 1000
        if not 1 <= limit <= ARCHIVE_SEGMENT_MAX_RECORDS:
            raise ValueError('Activation limit is 1..10000 compacted identities.')
        options = dict(limit=limit)
        if apply:
            if not is_digest(args[1]) or args[2] != 'activate_v3':
                raise ValueError('Use the exact activation preview version and activate_v3 acknowledgement.')
            options['version'] = args[1]
        return options
    if name == 'PREVIEW_INPUT_RECOVERY_ARCHIVE':
        if len(args)>1:
            raise ValueError('Use PREVIEW_INPUT_RECOVERY_ARCHIVE([limit=1000]).')
        limit = int(args[0]) if args else 1000
        if not 1 <= limit <= ARCHIVE_SEGMENT_MAX_RECORDS:
            raise ValueError('Archive preview limit is 1..10000 compacted identities.')
        return dict(limit=limit)
    if name == 'ACK_INPUT_RECOVERY_DIAGNOSTIC':
        if len(args) != 1 or not is_digest(args[0]):
            raise ValueError('Use the exact diagnostic version from SHOW_INPUT_RECOVERY_STATUS.')
        return dict(version=args[0])
    if name in {'PREVIEW_INPUT_RECONCILIATION','RECONCILE_INPUT_DELIVERY'}:
        apply=name=='RECONCILE_INPUT_DELIVERY'
        if len(args)!=(3 if apply else 2) or not all(is_digest(arg) for arg in args):
            raise ValueError('Use exact entry_id, version from SHOW_INPUT_RECOVERY; apply also requires the preview evidence_version.')
        return dict(zip(('entry_id','version','evidence_version'),args))
    if name in {'PREVIEW_INPUT_RECOVERY_COMPACTION', 'COMPACT_INPUT_RECOVERY'}:
        apply = name == 'COMPACT_INPUT_RECOVERY'
        if (apply and len(args) != 4) or (not apply and len(args) > 2):
            raise ValueError('Use PREVIEW_INPUT_RECOVERY_COMPACTION([keep_terminal, limit]) then its exact apply_command.')
        keep, limit = int(args[0]) if args else 20, int(args[1]) if len(args) > 1 else 100
        if not 0 <= keep <= 1000 or not 1 <= limit <= 100:
            raise ValueError('Compaction keep_terminal is 0..1000; limit is 1..100.')
        options = dict(keep_terminal=keep, limit=limit)
        if apply:
            if not is_digest(args[2]) or args[3] != 'discard_text':
                raise ValueError('Apply requires the preview version and explicit discard_text acknowledgement.')
            options['version'] = args[2]
        return options
    if name == 'SHOW_INPUT_RECOVERY':
        if len(args) > 2:
            raise ValueError('Use SHOW_INPUT_RECOVERY([offset, limit]).')
        offset, limit = int(args[0]) if args else 0, int(args[1]) if len(args) > 1 else 30
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError('Recovery offset >= 0; limit 1..100.')
        return dict(offset=offset, limit=limit)
    if name not in COMMANDS or len(args) not in ({2, 3} if name == 'RETRY_INPUT' else {2}):
        raise ValueError('Use entry_id, version from SHOW_INPUT_RECOVERY; retry optionally accepts allow_uncertain.')
    if any(len(arg) != 64 or any(char not in '0123456789abcdef' for char in arg) for arg in args[:2]):
        raise ValueError('Use exact recovery entry_id and version hashes.')
    if len(args) == 3 and args[2] != 'allow_uncertain':
        raise ValueError('The optional retry acknowledgement is allow_uncertain.')
    result = dict(entry_id=args[0], version=args[1])
    if name == 'RETRY_INPUT':
        result['allow_uncertain'] = len(args) == 3
    return result


def describe_contract(name):
    if name.upper() == 'INSPECT_INPUT_RECOVERY_STORAGE':
        return dict(parameter_validation='pre_dispatch',argument_style='positional',min_arguments=0,max_arguments=1,
            parameters=[dict(name='limit',type='integer',required=False,minimum=1,maximum=64)],
            effects='Inspect bounded recovery storage metadata without writes or automatic cleanup',
            semantics='Requires an already-open durable owner; never opens or repairs it. Default32, max64 entries per directory. '
                      'Two-second cooperative scan budget, no recursion or object-body reads. Reports active capacity, declared '
                      'references, observed sizes, partial coverage and files not listed by the initial snapshot. '
                      'Older originals can be historical evidence. Metadata is not digest verification, free disk space, '
                      'an activation preview or deletion permission; no replay and no automatic scans.',
            result=dict(protocol=RESULT_SCHEMA,receipt_field='memory_command_results',
                        failure_policy='Invalid/unopened/closed/source-mismatch/cancelled inspections stop the batch; partial scans report coverage.'))
    if name.upper() in {'PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION', 'ACTIVATE_INPUT_RECOVERY_ARCHIVE'}:
        apply = name.upper() == 'ACTIVATE_INPUT_RECOVERY_ARCHIVE'
        return dict(parameter_validation='pre_dispatch', argument_style='positional',
            min_arguments=3 if apply else 0, max_arguments=3 if apply else 1,
            parameters=[dict(name='limit', type='integer', required=apply, minimum=1, maximum=10000)] +
                ([dict(name='version', type='string', required=True),
                  dict(name='acknowledgement', type='string', required=True, enum=['activate_v3'])] if apply else []),
            effects='Preserve original and activate verified duplicate-protection archive' if apply else 'Verify exact activation candidate without writing',
            semantics='Durable recovery and verified archive support required. Preview default 1000, maximum 10000 identities. '
                      'Apply is operator-only, execution-unlocked, paused with empty queue and no active model/delivery work. '
                      'Requires fresh preview version and activate_v3. Preserves original bytes; atomically commits reference and reduced index. '
                      'Configure verified support for subsequent launches. No automatic replay, downgrade or original restoration.',
            result=dict(protocol=RESULT_SCHEMA, receipt_field='memory_command_results',
                failure_policy='Reject/stale/cancel stops the batch. Failure after replacement attempt is failed_uncertain, closes the owner, '
                               'and requires verified runtime restart; never auto-retry. Precommit may retain immutable unreferenced artifacts.'))
    if name.upper() == 'PREVIEW_INPUT_RECOVERY_ARCHIVE':
        return dict(parameter_validation='pre_dispatch', argument_style='positional',
            min_arguments=0, max_arguments=1, parameters=[dict(name='limit',type='integer',required=False)],
            effects='Preview a bounded immutable duplicate-protection segment without writing or activating it',
            semantics='Durable mode only. Default 1000, maximum 10000 compacted identities, sorted by identity hash. '
                      'Reports exact candidate byte digest/size and source version; no full text, files, eviction, migration or replay. '
                      'Savings are hypothetical; this preview supplies no apply handle. Use PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION '
                      'with verified support for the separate activation workflow.',
            result=dict(protocol=RESULT_SCHEMA, receipt_field='memory_command_results',
                        failure_policy='Failures stop the batch tail. Invalid or closed stores produce no candidate.'))
    if name.upper() in {'SHOW_INPUT_RECOVERY_STATUS', 'ACK_INPUT_RECOVERY_DIAGNOSTIC'}:
        apply = name.upper() == 'ACK_INPUT_RECOVERY_DIAGNOSTIC'
        return dict(parameter_validation='pre_dispatch', argument_style='positional',
            min_arguments=int(apply), max_arguments=int(apply),
            parameters=[dict(name='version', type='string', required=True)] if apply else [],
            effects='Mark one exact recovery diagnostic seen' if apply else 'Inspect recovery readiness without opening its store',
            semantics='Available in legacy and durable modes. Acknowledgement is operator-only and execution-unlocked; '
                      'it never clears failures, changes records/settings, authorizes retries or proves disk health. '
                      'Diagnostics are session-only; a new failure needs a new acknowledgement.',
            result=dict(protocol=RESULT_SCHEMA, receipt_field='memory_command_results',
                        failure_policy='Failures stop the batch tail; stale diagnostic versions change nothing.'))
    if name.upper() in {'PREVIEW_INPUT_RECONCILIATION','RECONCILE_INPUT_DELIVERY'}:
        apply=name.upper()=='RECONCILE_INPUT_DELIVERY'
        return dict(parameter_validation='pre_dispatch',argument_style='positional',
            min_arguments=3 if apply else 2,max_arguments=3 if apply else 2,
            parameters=[dict(name=key,type='string',required=True) for key in
                        (('entry_id','version','evidence_version') if apply else ('entry_id','version'))],
            effects='Reconcile unresolved bookkeeping from exact delivery or undispatched owner-release evidence' if apply else 'Preview delivery or undispatched owner-release reconciliation without mutation',
            semantics='Durable mode only. Exact current attempt and turn; complete local receipt chain within a bounded log window, '
                      'or current-session evidence that the queue owner exited before model dispatch and could not save abandonment. '
                      'Owner-release evidence expires on restart/state change and marks not_sent only; missing receipts alone are insufficient. '
                      'Operator-only apply requires paused inference, idle model I/O, execution unlocked and unchanged entry/evidence. '
                      'Never sends input, restores context, executes actions or confirms remote cancellation. Missing/conflicting evidence stays unresolved.',
            result=dict(protocol=RESULT_SCHEMA,receipt_field='memory_command_results',
                        failure_policy='Failures stop the batch tail. Reinspect after uncertain writes; never retry model work automatically.'))
    if name.upper() in {'PREVIEW_INPUT_RECOVERY_COMPACTION', 'COMPACT_INPUT_RECOVERY'}:
        apply = name.upper() == 'COMPACT_INPUT_RECOVERY'
        return dict(parameter_validation='pre_dispatch', argument_style='positional',
            min_arguments=4 if apply else 0, max_arguments=4 if apply else 2,
            parameters=[dict(name=key, type='integer' if key in {'keep_terminal','limit'} else 'string', required=apply)
                        for key in (('keep_terminal','limit','version','discard_text') if apply else ('keep_terminal','limit'))],
            effects='Discard selected terminal recovery text; preserve deduplication hashes' if apply else 'Preview bounded recovery compaction without mutation',
            semantics='Durable mode only. Keeps newest eligible records by admission order, not date. At most 100 removals. Operator-only apply requires a fresh whole-store preview version and discard_text. Pending/failed/uncertain records stay. No log erasure or undo; no automatic eviction of deduplication hashes.',
            result=dict(protocol=RESULT_SCHEMA, receipt_field='memory_command_results',
                        failure_policy='Failures stop the batch tail; stale preview or disk failure leaves data unchanged.'))
    read = name.upper() == 'SHOW_INPUT_RECOVERY'
    return dict(parameter_validation='pre_dispatch', argument_style='positional',
        min_arguments=0 if read else 2, max_arguments=2 if name.upper() != 'RETRY_INPUT' else 3,
        parameters=[dict(name=key, type='integer' if read else 'string', required=not read and key != 'allow_uncertain') for key in
                    (('offset', 'limit') if read else ('entry_id', 'version', 'allow_uncertain') if name.upper() == 'RETRY_INPUT' else ('entry_id', 'version'))],
        effects='Inspect durable input' if read else 'Operator-only explicit queued input recovery',
        semantics='Durable mode only. Recovered input never auto-runs. Use fresh IDs/versions; active input requires Cancel work. Retry creates a fresh request; uncertain prior delivery needs allow_uncertain and idle model I/O.',
        result=dict(protocol=RESULT_SCHEMA, receipt_field='memory_command_results',
                    failure_policy='Failures stop the batch tail. No automatic resend or rollback of earlier effects.'))


def identity_key(identity):
    if not isinstance(identity, dict) or set(identity) != {'client_id', 'request_id', 'message_id'}:
        raise ValueError('Recovery requires complete input identity.')
    if any(not isinstance(v, str) or not v or len(v) > 512 for v in identity.values()):
        raise ValueError('Invalid input identity.')
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


class RecoveryDiagnostics:
    """Session-only evidence. Seeing an error is independent of fixing it or retrying."""
    def __init__(self):
        self.lock = threading.RLock()
        self.epoch, self.sequence = uuid.uuid4().hex, 0
        self.diagnostic, self.last_write = None, 'not_observed'

    def failure(self, operation, error):
        if operation not in {'open', 'write', 'delivery'}:
            raise ValueError('Unknown recovery diagnostic operation.')
        # Never export exception messages, paths, credentials or retained text.
        kind = next((k.__name__ for k in (PermissionError, OSError, ValueError, RuntimeError)
                     if isinstance(error, k)), 'Exception')
        with self.lock:
            self.sequence += 1
            self.diagnostic = dict(version=text_digest(f'{self.epoch}:{self.sequence}'),
                operation=operation, error_type=kind, observed_at_epoch=time.time(), acknowledged=False)
            if operation in {'write', 'delivery'}:
                self.last_write = 'failed'

    def wrote(self):
        with self.lock:
            self.last_write = 'succeeded'

    def snapshot(self):
        with self.lock:
            return dict(diagnostic=copy.deepcopy(self.diagnostic), last_write=self.last_write)

    def acknowledge(self, version):
        with self.lock:
            if not self.diagnostic or version != self.diagnostic['version']:
                raise ValueError('Recovery diagnostic changed/reloaded; inspect the current version.')
            changed = not self.diagnostic['acknowledged']
            self.diagnostic['acknowledged'] = True
            return changed


def recovery_readiness(mode, store, diagnostics, *, startup_mode, startup_source):
    """Read cached evidence only; never acquire a lease, probe disk or modify input."""
    state = diagnostics.snapshot()
    summary = store.summary() if store is not None else {}
    opened = bool(store is not None and store.lease is not None)
    phases = summary.get('phases', {})
    return dict(schema_version='aurora_input_recovery_readiness_v1', effective_mode=mode,
        startup_mode=startup_mode, startup_source=startup_source,
        store_state='open' if opened else 'closed' if store is not None else 'not_open',
        records_available=mode == 'durable' and opened,
        held=phases.get('held') if opened else None, uncertain=phases.get('uncertain') if opened else None,
        active=sum(phases.get(p, 0) for p in ACTIVE) if opened else None, summary=summary, **state,
        persistence_scope='identified operator inbox input; shell/audio not covered',
        note='Open store is not a disk-health guarantee. Acknowledgement only marks a diagnostic seen. '
             'No automatic replay; uncertain delivery still needs explicit review/retry.')


class InputRecoveryDeliveryError(RuntimeError):
    """A required delivery record failed; stop this turn without replaying it."""

    def __init__(self, phase):
        self.phase = phase
        super().__init__(f'Durable input delivery blocked at {phase}; inspect recovery before explicit retry.')


def phase_after_reopen(phase):
    """Classify durable evidence without taking a lease or starting work."""
    if phase not in PHASES:
        raise ValueError('Unknown recovery phase.')
    if phase == 'queued':return 'held'
    return 'uncertain' if phase in ACTIVE else phase


class InputRecovery:
    def __init__(self, path, *, max_rows=DEFAULT_MAX_ROWS, max_tombstones=DEFAULT_MAX_TOMBSTONES, diagnostics=None, allow_archives=False,
                 binding_id=None, entry_validator=None):
        if binding_id is not None and not is_digest(binding_id):
            raise ValueError('Recovery binding must be an exact SHA-256 identity.')
        if entry_validator is not None and (binding_id is None or not callable(entry_validator)):
            raise ValueError('Entry validation requires a bound store and callable validator.')
        self.binding_id, self.entry_validator = binding_id, entry_validator
        if type(allow_archives) is not bool:
            raise ValueError('allow_archives must be a Boolean.')
        self.allow_archives = allow_archives
        self.archives = []
        self.archive_origin = None
        self.archive_verification = dict(state='not_checked', checked_at_epoch=None, identity_count=None)
        self.diagnostics = diagnostics
        self.path, self.max_rows = Path(path), max_rows
        self.schema, self.tombstones, self.max_tombstones = SCHEMA, {}, max_tombstones
        self.lock, self.epoch, self.rows = threading.RLock(), uuid.uuid4().hex, {}
        self._undispatched_claim_releases = {}  # Session-only, exact row version; never persisted or inferred on load.
        self.serialized_bytes = len(json.dumps(dict(schema_version=SCHEMA, rows={})).encode())
        if self.binding_id is not None:
            self.serialized_bytes = len(json.dumps(dict(schema_version=SCHEMA, rows={}, binding_id=self.binding_id)).encode())
        self.lease = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.with_suffix('.lock').open('a+b')
        try:
            handle.seek(0, 2)
            if not handle.tell():
                handle.write(b'0'); handle.flush()
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.lease = handle
            if self.path.exists():
                with self.path.open('rb') as source:
                    data = source.read(MAX_BYTES + 1)
                saved = decode_recovery_document(data)
                self.rows = self.validate(saved)
                self.schema = saved['schema_version']
                self.tombstones = copy.deepcopy(saved.get('tombstones', {}))
                self.archives = copy.deepcopy(saved.get('archives', []))
                self.archive_origin = copy.deepcopy(saved.get('archive_origin'))
                if self.schema == ARCHIVE_SCHEMA:
                    self._verified_archive_index()
                self.serialized_bytes = len(json.dumps(saved, ensure_ascii=True, allow_nan=False).encode())
                changed = False
                for row in self.rows.values():
                    restored = phase_after_reopen(row['phase'])
                    if restored != row['phase']:
                        row['phase'] = restored
                        row['revision'] += 1
                        changed = True
                if changed:
                    self._publish(self.rows)
        except Exception:
            handle.close()
            self.lease = None
            raise

    def close(self):
        with self.lock:
            self._undispatched_claim_releases.clear()
            if self.lease is not None:
                self.lease.close()
                self.lease = None

    def require_open(self):
        """Reject use of an owner closed after an uncertain commit; never reopen it."""
        if self.lease is None:
            raise RuntimeError('Recovery store is closed; stop/restart with the configured archive support and inspect. Do not auto-retry.')

    def configure_archive_support(self, enabled):
        """Change lookup permission only; no migration, lease replacement or replay."""
        if type(enabled) is not bool:
            raise ValueError('Archive support must be a Boolean.')
        with self.lock:
            self.require_open()
            if not enabled and self.schema == ARCHIVE_SCHEMA:
                raise ValueError('An active v3 recovery store requires verified archive support; it cannot be downgraded.')
            if enabled != self.allow_archives and any(row['phase'] in ACTIVE for row in self.rows.values()):
                raise ValueError('Resolve active delivery evidence before changing archive support.')
            self.allow_archives = enabled
            return enabled

    def validate(self, saved):
        return self.validate_snapshot(saved, allow_archives=self.allow_archives,
            binding_id=self.binding_id, entry_validator=self.entry_validator,
            max_rows=self.max_rows, max_tombstones=self.max_tombstones)

    @staticmethod
    def validate_snapshot(saved, *, binding_id, entry_validator, allow_archives=False,
                          max_rows=DEFAULT_MAX_ROWS, max_tombstones=DEFAULT_MAX_TOMBSTONES):
        """Shared document checks only. No lease, restore, archive lookup or publication."""
        schemas = {SCHEMA, COMPACT_SCHEMA} | ({ARCHIVE_SCHEMA} if allow_archives else set())
        if not isinstance(saved, dict) or saved.get('schema_version') not in schemas:
            raise ValueError('Invalid recovery document.')
        expected = {'schema_version', 'rows'} | ({'tombstones'} if saved['schema_version'] != SCHEMA else set())
        if binding_id is not None:
            expected.add('binding_id')
            if saved.get('binding_id') != binding_id:
                raise ValueError('Recovery store belongs to another binding; no adoption or replay.')
        if saved['schema_version'] == ARCHIVE_SCHEMA:
            expected.add('archives')
            if 'archive_origin' in saved:
                expected.add('archive_origin')
                validate_archive_original(saved['archive_origin'])
        if set(saved) != expected or not isinstance(saved['rows'], dict):
            raise ValueError('Invalid recovery document fields.')
        if saved['schema_version'] == ARCHIVE_SCHEMA:
            validate_archive_manifest(saved['archives'])
        tombstones = saved.get('tombstones', {})
        if not isinstance(tombstones, dict) or len(tombstones) > max_tombstones or set(tombstones) & set(saved['rows']):
            raise ValueError('Invalid or full recovery deduplication index.')
        for key, tombstone in tombstones.items():
            validate_recovery_tombstone(key, tombstone)
        if len(saved['rows']) > max_rows:
            raise ValueError('Too many retained recovery inputs.')
        attempts = set()
        for key, row in saved['rows'].items():
            required = {'original_identity', 'identity', 'text', 'phase', 'revision', 'attempt', 'request_started', 'turn_id', 'sequence'}
            if not isinstance(row, dict) or set(row) not in (required, required | {'route_intent'}):
                raise ValueError('Invalid recovery row fields.')
            if 'route_intent' in row:
                if row['route_intent'] is None:
                    raise ValueError('A stored route selection cannot be null; omit it for legacy inputs.')
                validate_message_route_intent(row['route_intent'])
            if key != identity_key(row['original_identity']):
                raise ValueError('Recovery identity mismatch.')
            attempt_key = identity_key(row['identity'])
            if attempt_key in attempts:
                raise ValueError('Duplicate recovery attempt identity.')
            attempts.add(attempt_key)
            if row['phase'] not in PHASES or type(row['revision']) is not int or row['revision'] < 1 or type(row['attempt']) is not int or row['attempt'] < 1:
                raise ValueError('Invalid recovery state/version.')
            if type(row['request_started']) is not bool or type(row['sequence']) is not int or row['sequence'] < 0 or not isinstance(row['turn_id'], str):
                raise ValueError('Invalid delivery evidence.')
            if not isinstance(row['text'], str) or not row['text'] or len(row['text']) > 64000:
                raise ValueError('Recovery input must contain 1..64000 characters.')
            if entry_validator is not None:entry_validator(copy.deepcopy(row))
        return copy.deepcopy(saved['rows'])

    def _verified_archive_index(self, *, rows=None, tombstones=None, archives=None):
        """Fresh bounded verification; never trust a cached successful lookup."""
        if self.schema != ARCHIVE_SCHEMA and archives is None:
            return {}
        try:
            if self.lease is None:
                raise RuntimeError('Recovery store is closed.')
            if not self.allow_archives:
                raise ValueError('Recovery archive support is not enabled.')
            rows = self.rows if rows is None else rows
            tombstones = self.tombstones if tombstones is None else tombstones
            references = self.archives if archives is None else archives
            index = read_archive_index(self.path.with_name(self.path.name + '.archives'), references,
                                       active_keys=set(rows) | set(tombstones))
        except Exception as error:
            self.archive_verification = dict(state='failed', checked_at_epoch=time.time(),
                identity_count=None, error_type=next((kind.__name__ for kind in
                    (PermissionError, OSError, ValueError, RuntimeError) if isinstance(error, kind)), 'Exception'))
            raise
        self.archive_verification = dict(state='passed', checked_at_epoch=time.time(), identity_count=len(index))
        return index

    def archive_summary(self):
        """Cached evidence, not a disk-health probe or permission to admit input."""
        with self.lock:
            return dict(enabled=self.allow_archives, referenced_segments=len(self.archives),
                declared_bytes=sum(item['bytes'] for item in self.archives),
                segment_limit=ARCHIVE_MANIFEST_MAX_SEGMENTS, byte_limit=ARCHIVE_MANIFEST_MAX_BYTES,
                last_verification=copy.deepcopy(self.archive_verification), lease_open=self.lease is not None,
                preserved_original=copy.deepcopy(self.archive_origin),
                lookup_policy='verify_all_before_admission_and_publication', activation_available=False,
                note='Last verification is historical evidence, not current disk health. '
                     'Legacy activation_available is not runtime command availability; consult archive_support status. '
                     'All referenced segments are reverified before admission/publication; no automatic replay or eviction.')

    def inspect_storage(self, limit=32, *, check=None):
        """Explicit bounded metadata observation; no writes, verification-cache updates or repair."""
        if type(limit) is not int or not 1<=limit<=64:
            raise ValueError('Storage inspection limit is 1..64 entries per directory.')
        with self.lock:
            self.require_open()
            started=time.monotonic();checked_at=time.time()
            def tick():
                if check is not None:check()
                return time.monotonic()-started < STORAGE_INSPECTION_SECONDS
            if check is not None:check()
            raw, _ = self._read_current_snapshot()
            digest=hashlib.sha256(raw).hexdigest()
            active=dict(filename=self.path.name,source_sha256=digest,observed_bytes=len(raw),
                        source_schema=self.schema,capacity=self.capacity_summary())
            references=copy.deepcopy(self.archives)
            originals=[copy.deepcopy(self.archive_origin)] if self.archive_origin is not None else []
            archives=_inspect_recovery_directory(self.path.with_name(self.path.name+'.archives'),references,
                limit=limit,object_cap=ARCHIVE_STAGING_MAX_OBJECTS,byte_cap=ARCHIVE_STAGING_MAX_BYTES,tick=tick)
            preserved=_inspect_recovery_directory(self.path.with_name(self.path.name+'.originals'),originals,
                limit=limit,object_cap=ARCHIVE_ORIGINAL_MAX_OBJECTS,byte_cap=ARCHIVE_ORIGINAL_MAX_BYTES,tick=tick)
            consistency='not_rechecked_time_budget'
            if tick():
                try:
                    after,_=self._read_current_snapshot()
                    consistency='unchanged' if hashlib.sha256(after).hexdigest()==digest else 'changed'
                except (OSError,ValueError):
                    consistency='changed_or_unavailable'
            if check is not None:check()
            return dict(schema_version='aurora_input_recovery_storage_v1',checked_at_epoch=checked_at,
                elapsed_seconds=round(time.monotonic()-started,6),limit_per_directory=limit,
                cooperative_budget_seconds=STORAGE_INSPECTION_SECONDS,source_consistency=consistency,
                active=active,archives=archives,originals=preserved,
                declared_archive_identities=sum(item['record_count'] for item in references),
                declared_archive_bytes=sum(item['bytes'] for item in references),
                complete=consistency=='unchanged' and all(part['complete'] and part['references_complete'] for part in (archives,preserved)),
                contents_verified=False,changed=False,
                note='Read-only non-atomic metadata observation; no archive/original bodies read. Declared counts are not fresh digest verification. '
                     'Not listed in the initial snapshot does not mean disposable: earlier originals can preserve history. '
                     'Never auto-delete, activate, restore originals or replay input. Partial totals are lower bounds; '
                     'headroom is only an upper bound, not free disk space or guaranteed admission. OS calls can outlast the cooperative budget.')

    def _publish(self, rows, *, tombstones=None, **publication_options):
        try:
            self._publish_snapshot(rows, tombstones=tombstones, **publication_options)
        except Exception as error:
            if self.diagnostics is not None:
                self.diagnostics.failure('write', error)
            raise
        if self.diagnostics is not None:
            self.diagnostics.wrote()

    def _publish_snapshot(self, rows, *, tombstones=None, archives=None, archive_origin=None, check=None, before_replace=None):
        if self.lease is None:
            raise RuntimeError('Recovery store is closed.')
        tombstones = self.tombstones if tombstones is None else tombstones
        schema = ARCHIVE_SCHEMA if self.schema == ARCHIVE_SCHEMA or archives is not None else COMPACT_SCHEMA if tombstones or self.schema == COMPACT_SCHEMA else SCHEMA
        references = copy.deepcopy(self.archives if archives is None else archives)
        origin = copy.deepcopy(self.archive_origin if archive_origin is None else archive_origin)
        document = dict(schema_version=schema, rows=rows)
        if self.binding_id is not None:document['binding_id'] = self.binding_id
        if schema != SCHEMA:
            document['tombstones'] = tombstones
        if schema == ARCHIVE_SCHEMA:
            document['archives'] = references
            if origin is not None:
                document['archive_origin'] = origin
        self.validate(document)
        data = json.dumps(document, ensure_ascii=True, allow_nan=False).encode()
        if len(data) > MAX_BYTES:
            raise ValueError('Recovery document full; inspect retained inputs.')
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix='.aurora-input-', suffix='.tmp', delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(data); handle.flush(); os.fsync(handle.fileno())
            if check is not None:
                check()
            self._verified_archive_index(rows=rows, tombstones=tombstones,
                                         archives=references if schema == ARCHIVE_SCHEMA else None)
            if before_replace is not None:
                before_replace()
            os.replace(temporary, self.path)
            temporary = None  # Replace consumed it; do not fail after commit trying to unlink it again.
            self.rows, self.tombstones, self.schema = rows, tombstones, schema
            self.archives, self.archive_origin = references, origin
            self.serialized_bytes = len(data)
            self._undispatched_claim_releases = {
                key: version for key, version in self._undispatched_claim_releases.items()
                if key in rows and self.version(key, rows[key]) == version}
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def version(self, key, row):
        return hashlib.sha256(json.dumps([self.epoch, key, row], sort_keys=True).encode()).hexdigest()

    def snapshot(self, offset=0, limit=30):
        with self.lock:
            total = len(self.rows)
            rows = [dict(copy.deepcopy(row), entry_id=key, version=self.version(key, row)) for key, row in list(self.rows.items())[offset:offset+limit]]
            for row in rows:
                if self.lease is not None and self._undispatched_claim_releases.get(row['entry_id']) == row['version']:
                    row['reconciliation_evidence_source'] = 'undispatched_owner_release'
                    row['reconciliation_preview_command'] = f"PREVIEW_INPUT_RECONCILIATION({row['entry_id']},{row['version']})"
            result = dict(total=total, compacted=len(self.tombstones), offset=offset, omitted_before=min(offset,total),
                          omitted=max(0, total-min(offset, total)-limit), entries=rows)
            if self.schema == ARCHIVE_SCHEMA:
                result['archive'] = self.archive_summary()
            return result

    def summary(self):
        with self.lock:
            result = dict(total=len(self.rows), compacted=len(self.tombstones),
                        text_capacity=self.max_rows, deduplication_capacity=self.max_tombstones,
                        capacity=self.capacity_summary(),
                        schema_version=self.schema,
                        phases={phase: sum(row['phase'] == phase for row in self.rows.values()) for phase in sorted(PHASES)})
            if self.schema == ARCHIVE_SCHEMA:
                result['archive'] = self.archive_summary()
            return result


    def capacity_summary(self):
        """Cached size plus live counts; no disk probe, serialization or eviction."""
        with self.lock:
            eligible = sum(row['phase'] == 'responded' or
                           (row['phase'] == 'cancelled' and not row['request_started']) for row in self.rows.values())
            slots = max(0, self.max_rows-len(self.rows))
            index_slots = max(0, self.max_tombstones-len(self.tombstones))
            bytes_remaining = max(0, MAX_BYTES-self.serialized_bytes)
            return dict(schema_version='aurora_input_recovery_capacity_v1',
                retained_used=len(self.rows), retained_limit=self.max_rows, retained_available=slots,
                deduplication_used=len(self.tombstones), deduplication_limit=self.max_tombstones,
                deduplication_available=index_slots,
                snapshot_bytes=self.serialized_bytes, snapshot_byte_limit=MAX_BYTES,
                snapshot_bytes_available=bytes_remaining,
                eligible_terminal=eligible, protected_payloads=len(self.rows)-eligible,
                compaction_slots=min(eligible,index_slots),
                compaction_blocked_by_index=eligible>index_slots,
                new_input_capacity='retained_limit' if not slots else 'byte_limit' if not bytes_remaining else 'payload_dependent',
                index_policy='retain_all_stop_at_limit', archive_rollover_available=False,
                note='Snapshot bytes are the canonical loaded/published encoding, not disk free space. '
                     'Message size and later state transitions can still exceed the byte limit. '
                     'A full deduplication index blocks further compaction, not use of remaining retained-input slots. '
                     'Original-envelope identities are never silently evicted; no automatic archive or replay.')

    def admit(self, text, identity, *, route_intent=None):
        with self.lock:
            self.require_open()
            route = validate_message_route_intent(route_intent)
            route_digest = message_route_digest(route)
            key = identity_key(identity)
            if not isinstance(text, str) or not 1 <= len(text) <= 64000:
                raise ValueError('Recovery input must contain 1..64000 characters.')
            archived = self._verified_archive_index()
            if key in archived:
                tombstone = archived[key]
                if (tombstone['text_chars'] != len(text) or tombstone['text_sha256'] != text_digest(text)
                        or tombstone.get('route_sha256', '') != route_digest):
                    raise ValueError('Archived input identity already belongs to different text or route.')
                return False
            if key in self.tombstones:
                tombstone = self.tombstones[key]
                if (tombstone['text_chars'] != len(text) or tombstone['text_sha256'] != text_digest(text)
                        or tombstone.get('route_sha256', '') != route_digest):
                    raise ValueError('Compacted input identity already belongs to different text or route.')
                return False
            if key in self.rows:
                if self.rows[key]['text'] != text or self.rows[key].get('route_intent') != route:
                    raise ValueError('Input identity already belongs to different text or route.')
                return False
            rows = copy.deepcopy(self.rows)
            if len(rows) >= self.max_rows:
                raise ValueError('Recovery store full; retained identities were preserved. No input was admitted.')
            rows[key] = dict(original_identity=copy.deepcopy(identity), identity=copy.deepcopy(identity), text=str(text),
                phase='queued', revision=1, attempt=1, request_started=False, turn_id='', sequence=0)
            if route is not None:
                rows[key]['route_intent'] = route
            self._publish(rows)
            return True

    def compaction_preview(self, keep_terminal=20, limit=100):
        """Select by original admission order; never discard unresolved payloads."""
        if type(keep_terminal) is not int or not 0 <= keep_terminal <= 1000 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Invalid compaction bounds.')
        with self.lock:
            eligible = [(key,row) for key,row in self.rows.items()
                        if row['phase'] == 'responded' or (row['phase'] == 'cancelled' and not row['request_started'])]
            available = max(0,len(eligible)-keep_terminal)
            capacity = max(0,self.max_tombstones-len(self.tombstones))
            selected = eligible[:min(available, limit, capacity)]
            version_parts = [self.epoch,self.schema,list(self.rows.items()),
                self.tombstones,keep_terminal,limit,self.max_tombstones]
            if self.schema == ARCHIVE_SCHEMA:
                version_parts.append(self.archives)
                if self.archive_origin is not None:
                    version_parts.append(self.archive_origin)
            version = hashlib.sha256(json.dumps(version_parts, sort_keys=True).encode()).hexdigest()
            entries = [dict(entry_id=key, phase=row['phase'], attempt=row['attempt'],
                            text_chars=len(row['text']), text_sha256=text_digest(row['text']),
                            **({'route_sha256': message_route_digest(row['route_intent'])} if 'route_intent' in row else {})) for key,row in selected]
            if not eligible:
                selection_reason = 'no_eligible_terminal_inputs'
            elif not available:
                selection_reason = 'retention_floor'
            elif not capacity:
                selection_reason = 'deduplication_limit'
            elif len(entries) < available:
                selection_reason = 'batch_and_index_limit' if capacity==limit else 'deduplication_limit' if capacity<limit else 'batch_limit'
            else:
                selection_reason = 'all_candidates_selected'
            return dict(version=version,keep_terminal=keep_terminal,limit=limit,eligible=len(eligible),
                selected=entries,selected_count=len(entries),text_chars=sum(r['text_chars'] for r in entries),
                deduplication_available=capacity,capacity_blocked=available>capacity,
                selection_reason=selection_reason,capacity=self.capacity_summary(),
                remaining_candidates=available-len(entries),
                apply_command=f'COMPACT_INPUT_RECOVERY({keep_terminal},{limit},{version},discard_text)',
                note='Removes selected recovery text only; hashes prevent original-envelope replay. No undo, no deletion of inbox/chat/receipt logs. Ordering is original admission, not wall-clock age.')

    def archive_candidate(self, limit=1000):
        """Freeze exact prospective segment bytes/manifest; no filesystem side effects."""
        if type(limit) is not int or not 1 <= limit <= ARCHIVE_SEGMENT_MAX_RECORDS:
            raise ValueError('Archive preview limit is 1..10000 compacted identities.')
        with self.lock:
            if self.lease is None:
                raise RuntimeError('Recovery store is closed.')
            if self.schema == SCHEMA and self.tombstones:
                raise ValueError('Legacy recovery schema cannot contain compacted identities.')
            document = dict(schema_version=self.schema, rows=self.rows)
            if self.binding_id is not None:document['binding_id'] = self.binding_id
            if self.schema != SCHEMA:
                document['tombstones'] = self.tombstones
            if self.schema == ARCHIVE_SCHEMA:
                document['archives'] = self.archives
                if self.archive_origin is not None:
                    document['archive_origin'] = self.archive_origin
            self.validate(document)
            selected = {key:copy.deepcopy(self.tombstones[key]) for key in sorted(self.tombstones)[:limit]}
            payload = dict(schema_version=ARCHIVE_SEGMENT_SCHEMA, records=selected)
            encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',',':'), allow_nan=False).encode('utf-8') if selected else b''
            digest = hashlib.sha256(encoded).hexdigest() if selected else None
            source_version = hashlib.sha256(json.dumps([self.epoch, document, limit,
                self.max_rows, self.max_tombstones, MAX_BYTES,
                ARCHIVE_SEGMENT_MAX_BYTES, ARCHIVE_SEGMENT_MAX_RECORDS], sort_keys=True, ensure_ascii=True).encode()).hexdigest()
            fits = bool(selected) and len(encoded)<=ARCHIVE_SEGMENT_MAX_BYTES
            manifest = dict(schema_version=ARCHIVE_PREVIEW_SCHEMA, source_version=source_version,
                source_schema=self.schema, selection_order='identity_hash_ascending', limit=limit,
                selected_count=len(selected), omitted=len(self.tombstones)-len(selected),
                selected_entry_ids=list(selected), segment_schema=ARCHIVE_SEGMENT_SCHEMA,
                segment_sha256=digest, segment_bytes=len(encoded),
                segment_record_limit=ARCHIVE_SEGMENT_MAX_RECORDS, segment_byte_limit=ARCHIVE_SEGMENT_MAX_BYTES,
                proposed_archive_limits=dict(segments=8,total_bytes=32*1024*1024,implemented=False),
                candidate_fits=fits, selection_reason='no_compacted_identities' if not selected else 'within_segment_limits' if fits else 'segment_byte_limit',
                active_index_count=len(self.tombstones), actual_slots_freed=0,
                hypothetical_slots_freed=len(selected) if fits else 0,
                archive_state='not_created', archive_activation_available=False, migration_performed=False,
                privacy='Private identity/content hashes and metadata; not anonymized and no full message text.',
                note='Read-only candidate only. No archive was written or activated, no identity was removed, and duplicate lookup is unchanged. '
                     'Legacy availability/limit flags describe this candidate-only interface. Use the separate activation preview/apply '
                     'with verified support; it revalidates source and bytes and preserves lookup through every referenced segment.')
            return encoded, manifest

    def archive_preview(self, limit=1000):
        """Metadata-only command projection; candidate bytes stay out of receipts."""
        return self.archive_candidate(limit)[1]

    def stage_archive_segment(self, limit, source_version, *, check=None):
        """Explicit internal staging only: preserve active file/index and v1/v2 lookup.

        A published object is unreferenced until a future atomic activation path.
        Post-publication failure may leave that object; retry verifies it, never
        overwrites it. The check callback can raise to cancel at each boundary.
        """
        check = check or (lambda: None)
        with self.lock:
            check()
            data, preview = self.archive_candidate(limit)
            if not is_digest(source_version) or source_version != preview['source_version']:
                raise ValueError('Recovery store changed/reloaded; preview archive again.')
            if not preview['candidate_fits']:
                raise ValueError('No bounded recovery archive candidate to stage.')
            descriptor = dict(schema_version=ARCHIVE_SEGMENT_SCHEMA,
                filename=preview['segment_sha256'] + '.json', sha256=preview['segment_sha256'],
                bytes=len(data), record_count=preview['selected_count'])
            validate_archive_segment(data, descriptor)
            directory = self.path.with_name(self.path.name + '.archives')
            directory.mkdir(exist_ok=True)
            directory = _archive_directory(directory)
            target = directory / descriptor['filename']
            temporary = None
            created = False

            def require_current():
                check()
                if self.archive_preview(limit)['source_version'] != source_version:
                    raise ValueError('Recovery store changed/reloaded; preview archive again.')

            try:
                require_current()
                if not target.exists():
                    _check_archive_staging_capacity(directory, len(data))
                    with tempfile.NamedTemporaryFile(dir=directory, prefix='.aurora-archive-', suffix='.pending', delete=False) as handle:
                        temporary = Path(handle.name)
                        handle.write(data); handle.flush(); os.fsync(handle.fileno())
                    with temporary.open('rb') as handle:
                        validate_archive_segment(handle.read(ARCHIVE_SEGMENT_MAX_BYTES + 1), descriptor)
                    require_current()
                    try:
                        os.link(temporary, target)  # No overwrite; no non-atomic fallback.
                        created = True
                    except FileExistsError:
                        pass  # A contender's exact bytes must pass readback below.
                records = read_archive_segment(directory, descriptor)
                require_current()
                if records != {key: self.tombstones[key] for key in preview['selected_entry_ids']}:
                    raise ValueError('Recovery archive identities differ from the active index.')
                return dict(descriptor=descriptor, source_version=source_version,
                    archive_state='verified_unreferenced', created=created,
                    actual_slots_freed=0, archive_activation_available=False, migration_performed=False)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

    def _read_current_snapshot(self):
        """Read exact original bytes and reject out-of-band changes to this owner."""
        if self.lease is None:
            raise RuntimeError('Recovery store is closed.')
        if self.path.is_symlink() or not stat.S_ISREG(self.path.stat().st_mode):
            raise ValueError('Recovery activation requires an unredirected regular source file.')
        with self.path.open('rb') as source:
            raw = source.read(MAX_BYTES + 1)
        document = decode_recovery_document(raw)
        self.validate(document)
        expected = dict(schema_version=self.schema, rows=self.rows)
        if self.binding_id is not None:expected['binding_id'] = self.binding_id
        if self.schema != SCHEMA:
            expected['tombstones'] = self.tombstones
        if self.schema == ARCHIVE_SCHEMA:
            expected['archives'] = self.archives
            if self.archive_origin is not None:
                expected['archive_origin'] = self.archive_origin
        if document != expected or list(document['rows']) != list(self.rows):
            raise ValueError('Recovery file differs from the current owner; close and inspect before activation.')
        return raw, document

    def _archive_activation_plan(self, limit):
        if not self.allow_archives:
            raise ValueError('Archive activation requires explicit archive support.')
        _, candidate = self.archive_candidate(limit)
        if not candidate['candidate_fits']:
            raise ValueError('No bounded recovery archive candidate to activate.')
        self._verified_archive_index()
        raw, source = self._read_current_snapshot()
        segment = dict(schema_version=ARCHIVE_SEGMENT_SCHEMA, filename=candidate['segment_sha256'] + '.json',
                       sha256=candidate['segment_sha256'], bytes=candidate['segment_bytes'],
                       record_count=candidate['selected_count'])
        original_hash = hashlib.sha256(raw).hexdigest()
        original = dict(schema_version=ARCHIVE_ORIGINAL_SCHEMA, filename=original_hash + '.json',
                        sha256=original_hash, bytes=len(raw), source_schema=self.schema)
        selected = set(candidate['selected_entry_ids'])
        remaining = {key: copy.deepcopy(value) for key, value in self.tombstones.items() if key not in selected}
        target = dict(schema_version=ARCHIVE_SCHEMA, rows=copy.deepcopy(self.rows))
        if self.binding_id is not None:target['binding_id'] = self.binding_id
        target.update(tombstones=remaining, archives=copy.deepcopy(self.archives) + [segment], archive_origin=original)
        self.validate(target)
        target_bytes = json.dumps(target, ensure_ascii=True, allow_nan=False).encode()
        if len(target_bytes) > MAX_BYTES:
            raise ValueError('Activated recovery document would exceed the byte limit.')
        target_hash = hashlib.sha256(target_bytes).hexdigest()
        version = text_digest(json.dumps([candidate['source_version'], original_hash, target_hash,
            ARCHIVE_MANIFEST_MAX_SEGMENTS, ARCHIVE_MANIFEST_MAX_BYTES,
            ARCHIVE_ORIGINAL_MAX_OBJECTS, ARCHIVE_ORIGINAL_MAX_BYTES], sort_keys=True))
        preview = dict(schema_version='aurora_input_recovery_activation_preview_v1', version=version,
            limit=limit, source_version=candidate['source_version'], source_schema=self.schema,
            target_schema=ARCHIVE_SCHEMA, target_sha256=target_hash, target_bytes=len(target_bytes),
            selected_count=candidate['selected_count'], before_active=len(self.tombstones),
            after_active=len(remaining), retained_rows=len(self.rows), segment=segment, original=original,
            actual_slots_freed=0, hypothetical_slots_freed=candidate['selected_count'],
            note='Opt-in read-only activation preview. Original snapshot may contain private message text. '
                 'Apply preserves it before one atomic reference/index commit; no input replay or automatic rollback.')
        return preview, raw, target

    def archive_activation_preview(self, limit=1000):
        """Read-only source/reference verification for an exact opt-in activation."""
        with self.lock:
            return self._archive_activation_plan(limit)[0]

    def activate_archive(self, limit, version, *, check=None):
        """Preserve original, then atomically commit reference and reduced index.

        This internal service does not enable a runtime setting or execute input.
        Once replacement is attempted, an unconfirmed outcome closes the owner;
        reopening verifies whichever complete document survived. Never auto-retry.
        """
        check = check or (lambda: None)
        with self.lock:
            check()
            preview, original_bytes, target = self._archive_activation_plan(limit)
            if not is_digest(version) or version != preview['version']:
                raise ValueError('Archive activation source changed/reloaded; preview again.')
            original_dir = self.path.with_name(self.path.name + '.originals')
            commit_attempted = False

            def require_current():
                check()
                current, _ = self._read_current_snapshot()
                if (hashlib.sha256(current).hexdigest() != preview['original']['sha256']
                        or self.archive_preview(limit)['source_version'] != preview['source_version']):
                    raise ValueError('Archive activation source changed/reloaded; preview again.')

            def precommit():
                require_current()
                read_recovery_original(original_dir, preview['original'])

            def committing():
                nonlocal commit_attempted
                check()  # Recheck cancellation/quiescence after potentially expensive reference verification.
                commit_attempted = True

            try:
                preserve_recovery_original(original_dir, original_bytes, preview['original'], check=require_current)
                staged = self.stage_archive_segment(limit, preview['source_version'], check=require_current)
                if staged['descriptor'] != preview['segment']:
                    raise ValueError('Staged recovery archive differs from the preview.')
                self._publish(target['rows'], tombstones=target['tombstones'], archives=target['archives'],
                              archive_origin=target['archive_origin'], check=precommit, before_replace=committing)
                actual, _ = self._read_current_snapshot()
                if hashlib.sha256(actual).hexdigest() != preview['target_sha256']:
                    raise ValueError('Activated recovery document failed exact readback.')
                self._verified_archive_index()
                read_recovery_original(original_dir, preview['original'])
            except Exception as error:
                if commit_attempted:
                    self.archive_verification = dict(state='commit_uncertain', checked_at_epoch=time.time(), identity_count=None)
                    self.close()
                    if self.diagnostics is not None:
                        self.diagnostics.failure('write', error)
                    raise RecoveryArchiveCommitUncertain('Archive activation commit is unconfirmed; reopen with archive support and inspect. Do not auto-retry.') from error
                raise
            return dict(status='activated', source_version=version, source_schema=preview['source_schema'],
                target_schema=ARCHIVE_SCHEMA, target_sha256=preview['target_sha256'],
                segment=preview['segment'], original=preview['original'],
                actual_slots_freed=preview['selected_count'], before_active=preview['before_active'],
                after_active=len(self.tombstones), summary=self.summary(),
                note='Original bytes preserved; archived identities remain duplicate-protected. No input was executed or replayed.')

    def compact(self, keep_terminal, limit, version):
        with self.lock:
            preview = self.compaction_preview(keep_terminal,limit)
            if version != preview['version']:
                raise ValueError('Recovery store changed/reloaded; preview compaction again.')
            rows, tombstones = copy.deepcopy(self.rows), copy.deepcopy(self.tombstones)
            for selected in preview['selected']:
                key = selected['entry_id']
                tombstones[key] = {k:selected[k] for k in ('text_sha256','text_chars','phase','attempt')}
                if 'route_sha256' in selected:
                    tombstones[key]['route_sha256'] = selected['route_sha256']
                del rows[key]
            if preview['selected_count']:
                self._publish(rows, tombstones=tombstones)
            return dict(compacted_count=preview['selected_count'], discarded_text_chars=preview['text_chars'],
                        summary=self.summary(), remaining_candidates=preview['remaining_candidates'],
                        selection_reason=preview['selection_reason'], capacity_blocked=preview['capacity_blocked'],
                        note=preview['note'])

    def claim(self, identities):
        with self.lock:
            wanted = {identity_key(i) for i in identities}
            rows, accepted = copy.deepcopy(self.rows), set()
            for row in rows.values():
                key = identity_key(row['identity'])
                if key in wanted and row['phase'] == 'queued':
                    row.update(phase='claimed', revision=row['revision']+1)
                    accepted.add(key)
            if accepted:
                self._publish(rows)
            return accepted

    def delivery(self, references, phase, turn_id, sequence, request_started):
        with self.lock:
            wanted = {identity_key(i) for i in references}
            rows, changed = copy.deepcopy(self.rows), False
            for row in rows.values():
                if identity_key(row['identity']) not in wanted:
                    continue
                if phase == 'preparing' and row['phase'] != 'claimed':
                    raise ValueError('Recovered input was not freshly claimed; explicit retry is required.')
                if row['phase'] not in ACTIVE:
                    continue
                if row['turn_id'] and row['turn_id'] != turn_id or sequence <= row['sequence']:
                    continue
                row.update(phase=phase, turn_id=turn_id, sequence=sequence,
                           request_started=row['request_started'] or request_started, revision=row['revision']+1)
                changed = True
            if changed:
                self._publish(rows)

    def abandon_claims(self, identities, *, undispatched=False):
        with self.lock:
            wanted = {identity_key(i) for i in identities}
            rows = copy.deepcopy(self.rows)
            changed = False
            for row in rows.values():
                if identity_key(row['identity']) in wanted and row['phase'] == 'claimed':
                    row.update(phase='not_sent', revision=row['revision']+1)
                    changed = True
            if changed:
                try:
                    self._publish(rows)
                except Exception:
                    # Only the queue owner's exiting pre-dispatch scope may assert
                    # this fact. A missing turn ID or idle model is not evidence.
                    if undispatched and self.lease is not None:
                        for key, row in self.rows.items():
                            if (identity_key(row['identity']) in wanted and row['phase'] == 'claimed'
                                    and not row['turn_id'] and row['sequence'] == 0 and not row['request_started']):
                                self._undispatched_claim_releases[key] = self.version(key, row)
                    raise

    def _undispatched_release_evidence(self, entry_id, row):
        version = self.version(entry_id, row)
        if (self.lease is None or self._undispatched_claim_releases.get(entry_id) != version
                or row['phase'] != 'claimed' or row['turn_id'] or row['sequence'] != 0 or row['request_started']):
            raise ValueError('No exact current-session owner-release evidence; keep input unresolved.')
        material = ['aurora_undispatched_owner_release_v1', self.epoch, entry_id, version]
        evidence_version = hashlib.sha256(json.dumps(material, separators=(',', ':')).encode()).hexdigest()
        return dict(version=evidence_version,
                    terminal=dict(phase='not_sent', sequence=0, request_started=False),
                    evidence=dict(kind='undispatched_owner_release', store_epoch=self.epoch,
                        scope='Current queue owner exited before model dispatch; not provider receipt evidence.'),
                    coverage=dict(source='current_runtime_owner', dispatch_entered=False,
                                  survives_restart=False, restores_context=False))

    def act(self, entry_id, version, *, retry=False, allow_uncertain=False, route_intent_supported=False):
        with self.lock:
            row = self.rows.get(entry_id)
            if row is None or self.version(entry_id, row) != version:
                raise ValueError('Recovery entry changed/reloaded; inspect again.')
            if retry and 'route_intent' in row and route_intent_supported is not True:
                raise ValueError('This retry caller does not support frozen message routes; input was not changed or queued.')
            if row['phase'] in ACTIVE or row['phase'] == 'responded':
                raise ValueError('Active/responded input cannot be retried or cancelled here; inspect or use Cancel work.')
            if retry and row['phase'] == 'queued':
                raise ValueError('Input is already queued.')
            if retry and (row['request_started'] or row['phase'] == 'uncertain') and not allow_uncertain:
                raise ValueError('Previous delivery is uncertain; inspect before explicitly choosing allow_uncertain.')
            rows = copy.deepcopy(self.rows)
            changed = rows[entry_id]
            changed['revision'] += 1
            if retry:
                identity = dict(client_id=row['identity']['client_id'], request_id='retry-'+uuid.uuid4().hex, message_id='retry-'+uuid.uuid4().hex)
                changed.update(identity=identity, phase='queued', attempt=row['attempt']+1, request_started=False, turn_id='', sequence=0)
            else:
                changed['phase'] = 'cancelled'
            self._publish(rows)
            return copy.deepcopy(changed)

    def preview_reconciliation(self, entry_id, version, receipt_path):
        from aurora_recovery_reconciliation import delivery_evidence
        with self.lock:
            row=self.rows.get(entry_id)
            if row is None or self.version(entry_id,row)!=version:
                raise ValueError('Recovery entry changed/reloaded; inspect again.')
            evidence = (self._undispatched_release_evidence(entry_id, row)
                        if row['phase'] == 'claimed' and not row['turn_id']
                        else delivery_evidence(receipt_path, row))
            return dict(entry_id=entry_id,version=version,evidence_version=evidence['version'],
                before=dict(phase=row['phase'],sequence=row['sequence'],request_started=row['request_started'],attempt=row['attempt']),
                after=evidence['terminal'],turn_id=row['turn_id'],identity=copy.deepcopy(row['identity']),
                evidence=evidence['evidence'],coverage=evidence['coverage'],
                apply_command=f"RECONCILE_INPUT_DELIVERY({entry_id},{version},{evidence['version']})",
                note='Recovery bookkeeping only. Does not restore reply text/context, resend input, execute actions or verify remote cancellation.')

    def reconcile_delivery(self, entry_id, version, evidence_version, receipt_path, *, before_publish=None):
        with self.lock:
            preview=self.preview_reconciliation(entry_id,version,receipt_path)
            if preview['evidence_version']!=evidence_version:
                raise ValueError('Delivery evidence changed; preview reconciliation again.')
            rows=copy.deepcopy(self.rows);row=rows[entry_id]
            row.update(preview['after'],revision=row['revision']+1)
            if before_publish is not None:before_publish()
            self._publish(rows)
            return dict(entry_id=entry_id,before=preview['before'],after=preview['after'],
                        evidence=preview['evidence'],evidence_version=evidence_version,
                        version=self.version(entry_id,row),note=preview['note'])
