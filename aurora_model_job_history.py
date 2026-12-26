"""Explicit body-free model-job history; shared immutable storage, no execution.

Projection saves selected identities/counts and original evidence digests. Prompt,
source, output, credentials and arbitrary raw receipt fields are not exported.
"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import math

from aurora_execution_history import canonical
from aurora_job_history import OfflineJobHistory, JobHistoryError, HASH, MAX_BYTES
from aurora_model_job import parse_model_job

SNAPSHOT_SCHEMA = 'aurora.model-job-snapshot.v1'
NOTICE = ('Historical model-job projection; current outcome and downstream consumption are unknown. '
          'Prompt/source/output/raw receipt bodies are not saved. No session, job, retry or provider call is restored.')
STATES = {'queued', 'running', 'finished'}
STATUSES = {'queued', 'running', 'completed', 'cancelled', 'not_dispatched', 'duplicate_suppressed',
            'delivery_suppressed', 'uncertain'}
PHASES = {'not_submitted', 'submitting', 'historical_admission', 'provider_returned', 'submission_or_evidence_failed'}
TEXT_FIELDS = {'receipt_id', 'request_id', 'mutation_admission_id', 'status', 'delivery_status',
               'admission_status', 'agent_id', 'task_id', 'usage_status', 'reported_model',
               'correlation_request_id', 'message_id', 'provider_model', 'dispatch'}
HASH_FIELDS = {'prepared_sha256', 'job_sha256', 'output_sha256', 'route_sha256', 'provider_route_sha256'}
INT_FIELDS = {'route_revision', 'output_bytes', 'usage_input_tokens', 'usage_output_tokens'}
BOOL_FIELDS = {'terminal', 'duplicate_suppressed', 'current_dispatch', 'output_deliverable', 'prior_evidence'}
RECEIPT_FIELDS = TEXT_FIELDS | HASH_FIELDS | INT_FIELDS | BOOL_FIELDS


def _fail(status='invalid_model_snapshot'):
    raise JobHistoryError(status)


def _keys(value, keys):
    if type(value) is not dict or value.keys() != set(keys):
        _fail()


def _hash(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def _text(value, limit=256):
    return isinstance(value, str) and 0 < len(value) <= limit and '\x00' not in value


def _number(value):
    return type(value) is int and 0 <= value <= 10**12


def _timestamp(value, optional=False):
    if value is None and optional:
        return
    if not _text(value, 80):
        _fail('invalid_timestamp')
    try:
        if datetime.fromisoformat(value.replace('Z', '+00:00')).utcoffset() is None:
            _fail('timezone_required')
    except ValueError:
        _fail('invalid_timestamp')


def _receipt_projection(receipt):
    if receipt is None:
        return None
    wire = canonical(receipt)
    r = receipt if type(receipt) is dict else {}
    correlation = r.get('correlation'); correlation = correlation if type(correlation) is dict else {}
    prior = r.get('duplicate_suppressed') is True
    provider = r.get('prior_provider_evidence') if prior else r.get('provider_evidence')
    provider = provider if type(provider) is dict else {}
    prepared = provider.get('prepared_context'); prepared = prepared if type(prepared) is dict else {}
    job = provider.get('model_job'); job = job if type(job) is dict else {}
    usage = provider.get('usage'); usage = usage if type(usage) is dict else {}
    route = provider.get('route'); route = route if type(route) is dict else {}
    fields = {key:r.get(key) for key in TEXT_FIELDS | BOOL_FIELDS}
    fields.update({key:correlation.get(key) for key in ('agent_id', 'task_id', 'route_revision', 'route_sha256')})
    fields.update(prepared_sha256=prepared.get('preparation_sha256'), job_sha256=job.get('job_sha256'),
        output_sha256=provider.get('output_sha256'), output_bytes=provider.get('output_bytes'),
        usage_input_tokens=usage.get('input_tokens'), usage_output_tokens=usage.get('output_tokens'),
        usage_status=provider.get('usage_status'), reported_model=provider.get('adapter_reported_model'),
        output_deliverable=provider.get('output_deliverable'), prior_evidence=prior,
        correlation_request_id=correlation.get('request_id'), provider_route_sha256=route.get('route_sha256'),
        provider_model=route.get('model'), dispatch=provider.get('dispatch'))
    # Malformed raw fields remain represented by the raw digest, never arbitrary text bodies.
    for key in RECEIPT_FIELDS:
        value = fields[key]
        valid = (_text(value) if key in TEXT_FIELDS else _hash(value) if key in HASH_FIELDS
                 else _number(value) if key in INT_FIELDS else type(value) is bool)
        if not valid:
            fields[key] = None
    return dict(raw_sha256=hashlib.sha256(wire).hexdigest(), raw_bytes=len(wire), fields=fields,
                raw_body_saved=False)


def project_model_job_summary(summary):
    """Freeze selected metadata with explicit omissions; never follow source paths."""
    wire = canonical(summary)
    if len(wire) > MAX_BYTES - 4096:
        _fail('snapshot_too_large')
    value = json.loads(wire)
    keys = {'schema', 'job', 'prepared_context', 'queued_at', 'started_at', 'finished_at', 'elapsed_seconds',
            'status', 'phase', 'objective_verified', 'output_available', 'receipt', 'receipt_omission',
            'error_code', 'submission_attempts', 'state', 'closed', 'draining', 'cancel_requested'}
    _keys(value, keys)
    if value['schema'] != 'aurora.model-job-result.v1' or value['objective_verified'] is not False:
        _fail('unsupported_result')
    try:
        prepared = value['prepared_context']; source = prepared['source']; accounting = prepared['accounting']
        selection = source['selection']; handle = source['handle']; origin = source['source']
        context = dict(preparation_sha256=prepared['preparation_sha256'], model=prepared['model'],
            input_sha256=prepared['input_sha256'], request_bytes=prepared['request_bytes'],
            estimated_input_tokens=accounting['estimated_input_tokens'], payload_digest=accounting['payload_digest'],
            tokenization_complete=accounting['tokenization_complete'], limits=deepcopy(prepared['limits']),
            source=dict(location=origin['location'], source_id=handle['source_id'], source_digest=handle['digest'],
                version=origin['version'], content_sha256=source['content_sha256'], start=selection['start'],
                end=selection['end'], total=source['coverage']['total'], created_at=source['verification']['source_created_at']))
        if prepared['schema'] != 'aurora.prepared-agent-context.v1':
            _fail('invalid_preparation')
    except (KeyError, TypeError):
        _fail('invalid_preparation')
    state_keys = keys - {'schema', 'job', 'prepared_context', 'receipt', 'receipt_omission', 'objective_verified'}
    snapshot = dict(schema=SNAPSHOT_SCHEMA, summary_sha256=hashlib.sha256(wire).hexdigest(),
        job=value['job'], context=context, state={key:value[key] for key in state_keys},
        receipt=_receipt_projection(value['receipt']), receipt_omission=value['receipt_omission'],
        bodies_saved=False)
    validate_model_job_snapshot(snapshot)
    return snapshot


def validate_model_job_snapshot(snapshot):
    """Closed storage schema; checksums/metadata are not authorship or permission."""
    _keys(snapshot, {'schema', 'summary_sha256', 'job', 'context', 'state', 'receipt', 'receipt_omission', 'bodies_saved'})
    if snapshot['schema'] != SNAPSHOT_SCHEMA or snapshot['bodies_saved'] is not False or not _hash(snapshot['summary_sha256']):
        _fail()
    job = snapshot['job']; _keys(job, {'schema', 'job_sha256', 'specification'})
    spec = parse_model_job(canonical(job['specification']))
    if job['schema'] != 'aurora.model-job-evidence.v1' or job['job_sha256'] != hashlib.sha256(canonical(spec)).hexdigest():
        _fail('job_identity_mismatch')
    p = snapshot['context']
    _keys(p, {'preparation_sha256', 'model', 'input_sha256', 'request_bytes', 'estimated_input_tokens',
              'payload_digest', 'tokenization_complete', 'limits', 'source'})
    if any(not _hash(p[k]) for k in ('preparation_sha256', 'input_sha256', 'payload_digest')) or p['preparation_sha256'] != spec['prepared_sha256']:
        _fail('preparation_identity_mismatch')
    if not _text(p['model']) or not _number(p['request_bytes']) or not _number(p['estimated_input_tokens']) or type(p['tokenization_complete']) is not bool:
        _fail('invalid_preparation')
    _keys(p['limits'], {'max_source_bytes', 'max_request_bytes', 'max_estimated_tokens'})
    if any(not _number(v) or v < 1 for v in p['limits'].values()):
        _fail('invalid_preparation_limits')
    source = p['source']
    _keys(source, {'location', 'source_id', 'source_digest', 'version', 'content_sha256', 'start', 'end', 'total', 'created_at'})
    if (not _text(source['location'], 4096) or not _text(source['source_id']) or
            any(not _hash(source[k]) for k in ('source_digest', 'version', 'content_sha256')) or
            any(not _number(source[k]) for k in ('start', 'end', 'total')) or not 0 <= source['start'] <= source['end'] <= source['total']):
        _fail('invalid_source_evidence')
    _timestamp(source['created_at'])
    state = snapshot['state']
    _keys(state, {'queued_at', 'started_at', 'finished_at', 'elapsed_seconds', 'status', 'phase', 'output_available',
                 'error_code', 'submission_attempts', 'state', 'closed', 'draining', 'cancel_requested'})
    if state['state'] not in STATES or state['status'] not in STATUSES or state['phase'] not in PHASES:
        _fail('invalid_state')
    if any(type(state[k]) is not bool for k in ('output_available', 'closed', 'draining', 'cancel_requested')) or state['draining'] != (state['state'] == 'running'):
        _fail('invalid_state')
    if type(state['submission_attempts']) is not int or state['submission_attempts'] not in (0, 1):
        _fail('invalid_attempt_count')
    for key in ('queued_at', 'started_at', 'finished_at'):
        _timestamp(state[key], optional=key != 'queued_at')
    elapsed = state['elapsed_seconds']
    if elapsed is not None and (type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0):
        _fail('invalid_elapsed_time')
    if state['error_code'] is not None and (not _text(state['error_code'], 100) or not state['error_code'].isidentifier()):
        _fail('invalid_error_code')
    if state['state'] == 'finished' and state['finished_at'] is None:
        _fail('missing_finish_time')
    if state['output_available'] and state['status'] != 'completed':
        _fail('invalid_output_claim')
    omission = snapshot['receipt_omission']
    if omission is not None:
        _keys(omission, {'bytes', 'sha256'})
        if not _number(omission['bytes']) or not _hash(omission['sha256']):
            _fail('invalid_receipt_omission')
    receipt = snapshot['receipt']
    if receipt is not None:
        _keys(receipt, {'raw_sha256', 'raw_bytes', 'fields', 'raw_body_saved'})
        if not _hash(receipt['raw_sha256']) or not _number(receipt['raw_bytes']) or receipt['raw_body_saved'] is not False:
            _fail('invalid_receipt_projection')
        fields = receipt['fields']; _keys(fields, RECEIPT_FIELDS)
        for key, value in fields.items():
            if value is None:
                continue
            valid = (_text(value) if key in TEXT_FIELDS else _hash(value) if key in HASH_FIELDS
                     else _number(value) if key in INT_FIELDS else type(value) is bool)
            if not valid:
                _fail('invalid_receipt_projection')


def inspect_model_job_record(record):
    """Derive coverage independently of the recorded completion claim."""
    snapshot = record['snapshot']; spec = snapshot['job']['specification']; state = snapshot['state']
    receipt = snapshot['receipt']; coverage = 'not_submitted_at_snapshot' if not state['submission_attempts'] else 'receipt_missing'
    if snapshot['receipt_omission'] is not None:
        coverage = 'receipt_omitted_by_budget'
    if receipt is not None:
        f = receipt['fields']
        identity = (all(f.get(k) == spec[k] for k in ('agent_id', 'task_id', 'request_id'))
                    and f['correlation_request_id'] == spec['request_id'] and f['message_id'] == spec['task_id']
                    and f['route_revision'] == spec['expected_revision'])
        matched = (f['job_sha256'] == snapshot['job']['job_sha256'] and f['prepared_sha256'] == spec['prepared_sha256']
                   and f['route_sha256'] is not None and f['route_sha256'] == f['provider_route_sha256']
                   and f['provider_model'] == snapshot['context']['model'])
        coverage = 'receipt_identity_mismatch' if not identity else 'receipt_evidence_mismatch' if not matched else 'receipt_unconfirmed'
        if identity and f['duplicate_suppressed'] is True:
            coverage = 'historical_receipt_recorded' if matched else 'historical_admission_only'
        elif identity and matched and f['terminal'] is True:
            if (f['status'] == 'completed' and f['dispatch'] == 'adapter_acknowledged'
                    and f['current_dispatch'] is True and f['output_sha256'] is not None and f['output_bytes'] is not None):
                coverage = 'answer_acknowledgement_recorded'
            elif f['status'] == 'not_dispatched':
                coverage = 'not_dispatched_recorded'
    return dict(snapshot_id=record['snapshot_id'], saved_at=record['saved_at'], job_id=spec['job_id'],
        agent_id=spec['agent_id'], task_id=spec['task_id'], request_id=spec['request_id'],
        job_sha256=snapshot['job']['job_sha256'], prepared_sha256=spec['prepared_sha256'],
        model=snapshot['context']['model'], recorded_status=state['status'], recorded_state=state['state'],
        recorded_phase=state['phase'], coverage=coverage, source=deepcopy(snapshot['context']['source']),
        estimated_input_tokens=snapshot['context']['estimated_input_tokens'],
        recorded_usage={k:receipt['fields'][k] for k in ('usage_status', 'usage_input_tokens', 'usage_output_tokens')} if receipt else None,
        receipt_sha256=receipt['raw_sha256'] if receipt else None, historical=True, current_outcome='unknown',
        can_resume=False, semantic_objective_verified=False, bodies_saved=False, notice=NOTICE)


class ModelJobHistory(OfflineJobHistory):
    """Separate model schema/root; reuse ownership, gate, publication and bounds."""
    record_schema = 'aurora.model-job-export.v1'
    owner_schema = 'aurora.model-job-history-owner.v1'
    marker_name = '.aurora-model-job-history.json'
    content_fields = ('snapshot',)
    notice = NOTICE

    def _validate_content(self, record):
        validate_model_job_snapshot(record['snapshot'])

    def _inspect_record(self, record):
        return inspect_model_job_record(record)

    def _list_metadata(self, record):
        p = record['snapshot']; spec = p['job']['specification']
        return dict(job_id=spec['job_id'], agent_id=spec['agent_id'], recorded_status=p['state']['status'])

    def save(self, summary, *, snapshot_id=None):
        """Explicit metadata projection only; never save complete prompt/output bodies."""
        return self._save_content(dict(snapshot=project_model_job_summary(summary)), snapshot_id=snapshot_id)
