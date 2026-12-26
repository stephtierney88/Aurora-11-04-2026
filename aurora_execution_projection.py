"""Pure bounded execution-inspection projection; no UI, disk or runtime actions."""
import copy
import json
import re
from aurora_task_continuation import TaskProgress
from aurora_capture_artifacts import FIELDS as ARTIFACT_FIELDS
from aurora_execution_evidence import transport_snapshot, receipt_snapshot
from aurora_provider_failures import failure_snapshot


LIMIT = 64
TEXT_LIMIT = 160
NOTICE = ("Read-only frozen export. Load latest export explicitly to follow progress or switch tasks. "
          "Linked details show the latest retained record in this snapshot, not its state at the selected event. "
          "Select a request to check its local screenshot file now. That check is separate from the frozen export. "
          "Execution receipts and file integrity are not verification of the intended result. No replay or undo.")
FIELDS = {
    'events': ('sequence', 'kind', 'identity', 'observed_at_seconds', 'status', 'frame_id',
               'capture_request_generation', 'observation_generation'),
    'commands': ('command_batch_id', 'origin_request_id', 'receipt_id', 'admitted_at', 'receipt_at',
                 'status', 'binding_count', 'binding_names_omitted', 'executed_count', 'failed_count',
                 'blocked_count', 'cancelled_count', 'observation_generation', 'required_request_generation',
                 'observation_requested_at', 'frame_id', 'frame_observed_at', 'capture_request_generation',
                 'frame_prepared_at', 'frame_request_id', 'readback_prepared_at', 'readback_request_id'),
    'requests': ('inference_request_id', 'phase', 'model', 'frame_id', 'request_started', 'result_phase', 'provider_model',
                 'recovery_from_request_id', 'recovery_ticket_id'),
}
NESTED = {
    'latency_ms': ('admission_to_receipt', 'observation_wait', 'receipt_to_frame_observed',
                   'receipt_to_readback_prepared', 'frame_observed_to_request_prepared', 'preparation',
                   'prepared_to_submitted', 'submitted_to_response', 'submitted_to_terminal'),
    'phase_times': tuple(TaskProgress.PHASES),
    'prepared_settings': ('reasoning_effort', 'service_tier', 'configured_transport', 'configured_auth', 'review_turn', 'critique_turn'),
    'frame_provenance': ('status', 'frame_id', 'session_id', 'sequence', 'lifecycle', 'request_generation',
                         'acquired_start_epoch', 'acquired_end_epoch', 'acquired_start_monotonic', 'acquired_end_monotonic'),
    'reported_usage': ('input_tokens', 'output_tokens', 'total_tokens'),
    'frame_artifact': ARTIFACT_FIELDS,
}


def _identity_field(key):
    return key == 'identity' or key.endswith('_id') or key in ('artifact_name', 'sha256') or key.endswith('_sha256')


def _project_fields(value, keys, path, shortened):
    """Keep bounded display text, but never manufacture a shorter identity."""
    value = value if isinstance(value, dict) else {}
    for key in keys:
        item = value.get(key)
        if _identity_field(key) and item is not None:
            if not isinstance(item, str) or len(item) > TEXT_LIMIT:
                raise ValueError('Invalid or oversized ledger identity; no shortened-ID joins shown.')
    result = TaskProgress.safe_fields(value, keys)
    for key, item in result.items():
        if isinstance(item, str) and len(value[key]) > TEXT_LIMIT:
            shortened[path + '.' + key] = len(value[key])
    return result


def _text_fields(snapshot):
    """Known projection paths only; metadata cannot introduce arbitrary text."""
    for key, value in snapshot.get('task', {}).items():
        yield 'task.' + key, key, value
    for name, fields in FIELDS.items():
        for index, row in enumerate(snapshot.get('collections', {}).get(name, [])):
            path = f'collections.{name}.{index}'
            for key in fields:
                yield path + '.' + key, key, row.get(key)
            for key, nested in NESTED.items():
                for field, value in row.get(key, {}).items():
                    if field in nested:
                        yield path + '.' + key + '.' + field, field, value
            for key in ('binding_names', 'readback_batch_ids', 'frame_batch_ids'):
                for number, value in enumerate(row.get(key, [])):
                    field = 'identity' if key != 'binding_names' else key
                    yield f'{path}.{key}.{number}', field, value


def inspection_limits(snapshot):
    """View-only limits, including old exports whose prior shortening is unknown."""
    boundary = [path for path, key, value in _text_fields(snapshot)
                if _identity_field(key) and isinstance(value, str) and len(value) >= TEXT_LIMIT]
    return dict(shortened_fields=dict(snapshot.get('shortened_fields', {})),
        identity_boundary_fields=boundary,
        explanation='Display strings are bounded at 160 characters. Known shortening records the original character count. '
                    'Earlier upstream shortening may be unknown. IDs at that boundary remain viewable, but cannot establish links.')


def inspection_snapshot(state):
    """Freeze an allowlisted single-export projection; never join global last-* data."""
    state = state if isinstance(state, dict) else {}
    def mapping(value):
        return value if isinstance(value, dict) else {}
    continuation = mapping(state.get('continuation'))
    task = mapping(continuation.get('active_task'))
    progress = mapping(task.get('progress'))
    shortened = {}
    result = dict(schema='aurora_execution_inspector_v1', notice=NOTICE,
                  task={},
                  mode=continuation.get('mode') if continuation.get('mode') in ('legacy', 'bounded') else 'unknown',
                  retention=TaskProgress.safe_fields(progress, ('events_total', 'events_evicted', 'batches_evicted', 'requests_evicted')),
                  collections={}, display_omitted={}, available=False)
    def project(value, fields, path):
        try:
            return _project_fields(value, fields, path, shortened)
        except ValueError as error:
            result['unavailable_reason'] = str(error)
            return None
    result['task'] = project(task, ('task_id', 'status', 'stop_reason', 'turns', 'elapsed_seconds', 'max_turns', 'max_seconds'), 'task')
    if result['task'] is None:
        result['task'] = {}
        return result
    timestamp = state.get('timestamp')
    result['source_export'] = {'timestamp': timestamp if isinstance(timestamp, str) and re.fullmatch(
        r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?', timestamp) else None}
    if not task.get('task_id') or progress.get('schema') != 'aurora_task_progress_v1':
        result['unavailable_reason'] = 'No bounded task ledger in this export. Legacy operation remains available.'
        return result
    for name, fields in FIELDS.items():
        source = progress.get(name)
        if not isinstance(source, list):
            result['unavailable_reason'] = 'Detailed progress was not retained in this export.'
            return result
        selected = []
        identities = set()
        for value in source[-LIMIT:]:
            if not isinstance(value, dict):
                continue
            path = f'collections.{name}.{len(selected)}'
            row = project(value, fields, path)
            if row is None:
                return result
            identity_key = {'events': 'sequence', 'commands': 'command_batch_id', 'requests': 'inference_request_id'}[name]
            identity = row.get(identity_key)
            valid = (type(identity) is int and identity > 0) if name == 'events' else (isinstance(identity, str) and bool(identity))
            if not valid or identity in identities:
                result['unavailable_reason'] = 'Invalid or duplicate ledger identities; no ambiguous joins shown.'
                return result
            identities.add(identity)
            if name != 'events':
                if 'transport_evidence' in value:
                    row['transport_evidence'] = transport_snapshot(value['transport_evidence'])
                if 'receipt_evidence' in value:
                    row['receipt_evidence'] = receipt_snapshot(value['receipt_evidence'])
                if 'provider_failure' in value:
                    row['provider_failure'] = failure_snapshot(value['provider_failure'])
                for key, nested_fields in NESTED.items():
                    if key in value:
                        row[key] = project(value[key], nested_fields, path + '.' + key)
                        if row[key] is None:
                            return result
                for key in ('binding_names', 'readback_batch_ids', 'frame_batch_ids'):
                    if isinstance(value.get(key), list):
                        row[key] = []
                        for item in value[key][:LIMIT]:
                            if key != 'binding_names' and (not isinstance(item, str) or len(item) > TEXT_LIMIT):
                                result['unavailable_reason'] = 'Invalid or oversized ledger identity; no shortened-ID joins shown.'
                                return result
                            if isinstance(item, str):
                                if len(item) > TEXT_LIMIT:
                                    shortened[f'{path}.{key}.{len(row[key])}'] = len(item)
                                row[key].append(item[:TEXT_LIMIT])
            selected.append(row)
        result['collections'][name] = selected
        result['display_omitted'][name] = len(source) - len(selected)
    result['available'] = True
    if shortened:
        result['shortened_fields'] = shortened
    return result


def inspection_detail(snapshot, collection, identity):
    """Exact joins only; absence and truncation never imply a negative outcome."""
    if not snapshot.get('available'):
        return {'unknown': snapshot.get('unavailable_reason', 'No snapshot')}
    rows = snapshot['collections']
    field = {'events': 'sequence', 'commands': 'command_batch_id', 'requests': 'inference_request_id'}[collection]
    selected = next((row for row in rows[collection] if str(row.get(field)) == str(identity)), None)
    if selected is None:
        return {'unknown': 'Selected record is missing or evicted.'}
    def joinable(value):
        return isinstance(value, str) and 0 < len(value) < TEXT_LIMIT
    task_exact = joinable(snapshot['task']['task_id'])
    commands = {r['command_batch_id']: r for r in rows['commands'] if task_exact and joinable(r['command_batch_id'])}
    requests = {r['inference_request_id']: r for r in rows['requests'] if task_exact and joinable(r['inference_request_id'])}
    def linked_record(book, value, field, missing):
        reason = missing if task_exact and joinable(value) else 'Identity may have been shortened upstream; link withheld.'
        return book.get(value) or {field: value, 'unknown': reason}
    command, request = None, None
    if collection == 'commands':
        command = selected
    elif collection == 'requests':
        request = selected
    elif selected.get('kind') in {'command_admitted', 'command_receipt', 'observation_requested', 'frame_observed'}:
        command = commands.get(selected.get('identity'))
    elif str(selected.get('kind', '')).startswith('model_'):
        request = requests.get(selected.get('identity'))
    linked = {}
    if command:
        for key in ('origin_request_id', 'frame_request_id', 'readback_request_id'):
            if command.get(key):
                linked[key] = linked_record(requests, command[key], 'inference_request_id', 'Request not retained.')
    if request:
        if request.get('recovery_from_request_id'):
            identity = request['recovery_from_request_id']
            linked['recovery_from_request'] = linked_record(requests, identity, 'inference_request_id', 'Request not retained.')
        for key in ('readback_batch_ids', 'frame_batch_ids'):
            linked[key] = [linked_record(commands, i, 'command_batch_id', 'Batch not retained.') for i in request.get(key, [])]
    return copy.deepcopy(dict(task_id=snapshot['task']['task_id'], selected_event_or_record=selected,
        latest_command_in_snapshot=command, latest_request_in_snapshot=request, linked_records=linked,
        evidence=dict(verification='unknown; no independent outcome proof in this ledger',
            transport='Attempts are observed local HTTP dispatch boundaries, not proof of bytes sent or provider acceptance. Auth/catalog traffic is excluded; zero attempts means none observed.',
            provider_effort='Prepared/controller selections are not provider confirmation; per-attempt reported fields may echo request-level settings, especially with configuration updates.',
            screenshot_pixels='not displayed; optional file check verifies source bytes only',
            provider_call_id='Per-attempt IDs when reported; otherwise unknown. inference_request_id is Aurora local identity.'),
        retention=snapshot['retention'], display_omitted=snapshot['display_omitted'], projection_limits=inspection_limits(snapshot)))


def normalize_inspection(snapshot):
    """Re-project a saved view; preserve explicit omissions without trusting extras."""
    if not isinstance(snapshot, dict) or snapshot.get('schema') != 'aurora_execution_inspector_v1' or snapshot.get('available') is not True:
        raise ValueError('No supported bounded inspection snapshot.')
    collections = snapshot.get('collections')
    if not isinstance(collections, dict) or any(not isinstance(collections.get(key), list) or len(collections[key]) > LIMIT for key in FIELDS):
        raise ValueError('Invalid or oversized inspection collections.')
    if any(not isinstance(snapshot.get(key), dict) for key in ('task', 'retention', 'display_omitted')):
        raise ValueError('Invalid inspection metadata.')
    task = dict(snapshot.get('task') or {})
    progress = dict(snapshot.get('retention') or {})
    progress.update(collections, schema='aurora_task_progress_v1')
    task['progress'] = progress
    source = snapshot.get('source_export') if isinstance(snapshot.get('source_export'), dict) else {}
    clean = inspection_snapshot({'timestamp': source.get('timestamp'),
        'continuation': {'mode': snapshot.get('mode'), 'active_task': task}})
    if not clean['available']:
        raise ValueError('Ambiguous inspection identities.')
    omitted = snapshot.get('display_omitted') or {}
    for key in FIELDS:
        count = omitted.get(key, 0)
        if type(count) is not int or not 0 <= count <= 1000000000:
            raise ValueError('Invalid inspection omission count.')
        clean['display_omitted'][key] = count
    if 'shortened_fields' in snapshot:
        metadata = snapshot['shortened_fields']
        eligible = {path for path, key, value in _text_fields(clean)
                    if not _identity_field(key) and isinstance(value, str) and len(value) == TEXT_LIMIT}
        if not isinstance(metadata, dict) or not metadata or len(metadata) > len(eligible):
            raise ValueError('Invalid shortening metadata.')
        for path, count in metadata.items():
            if path not in eligible or type(count) is not int or not TEXT_LIMIT < count <= 1000000000:
                raise ValueError('Invalid shortening metadata.')
            if path in clean.get('shortened_fields', {}) and clean['shortened_fields'][path] != count:
                raise ValueError('Conflicting shortening metadata.')
        clean.setdefault('shortened_fields', {}).update(metadata)
    return clean
