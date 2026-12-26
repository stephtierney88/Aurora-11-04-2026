"""DE0b typed adapter evidence, not an executor or a second receipt authority.

The caller supplies current binding, send boundary, cancellation and owned-process
facts. These must come from the shared owner, never the adapter/model response.
Consistent evidence may be eligible for journal publication; it is not durable
completion until the existing admission journal confirms that publication.
"""
import hashlib
import math

from aurora_direct_contract import (CORRELATION, DIGEST, DirectOutputBudget,
    PreparedDirectRequest, _canonical, _fields, _integer, _parse,
    parse_direct_binding, prepare_direct_request)

SCHEMA = 'aurora.direct-evidence.v1'
EMPTY_SHA256 = hashlib.sha256(b'').hexdigest()
MAX_COUNT = 2**53 - 1


def _digest(value):
    if type(value) is not str or not DIGEST.fullmatch(value):
        raise ValueError('Evidence requires an exact SHA-256 digest.')
    return value


def _boolean(value):
    if type(value) is not bool:
        raise ValueError('Evidence flags must be Boolean.')
    return value


def _process_identity(value):
    _fields(value, ('pid', 'started_at_epoch'))
    _integer(value['pid'], 1, 2**32 - 1, 'process ID')
    when = value['started_at_epoch']
    if type(when) not in (int, float) or not 0 < when < 10**12 or not math.isfinite(when):
        raise ValueError('Process creation identity must be finite and positive.')
    return value


def _prepared(plan):
    """Do not trust construction of the public dataclass as validation/authority."""
    if not isinstance(plan, PreparedDirectRequest):
        raise TypeError('Use a prepared direct request.')
    value = _parse(plan.wire)
    _fields(value, ('schema', 'binding', 'request', 'target'))
    rebuilt = prepare_direct_request(_canonical(value['request']), binding_raw=_canonical(value['binding']))
    if rebuilt.wire != plan.wire:
        raise ValueError('Direct intent has changed or is noncanonical.')
    return value


def direct_evidence_identity(plan):
    """Exact correlation fields for an adapter response; no input/body disclosure."""
    value = _prepared(plan)
    request = value['request']
    return dict(schema=SCHEMA, intent_sha256=hashlib.sha256(plan.wire).hexdigest(),
                request_id=request['request_id'], job_id=request['job_id'],
                operation=request['operation'], binding_revision=request['binding_revision'],
                correlation={k: request[k] for k in CORRELATION})


def direct_output_evidence(budget):
    """Metadata projection of observed output; prefix bytes stay outside receipts."""
    if not isinstance(budget, DirectOutputBudget):
        raise TypeError('Use the bounded output collector.')
    snapshot = budget.snapshot()
    return dict(limit=snapshot['limit'], streams={name: {k: row[k] for k in
        ('observed_bytes', 'retained_bytes', 'omitted_bytes', 'observed_sha256')}
        for name, row in snapshot['streams'].items()})


def _output(value, limit):
    _fields(value, ('limit', 'streams'))
    if type(value['limit']) is not int or value['limit'] != limit:
        raise ValueError('Output limit does not match the prepared request.')
    _fields(value['streams'], ('stdout', 'stderr'))
    retained = 0
    omitted = 0
    for row in value['streams'].values():
        _fields(row, ('observed_bytes', 'retained_bytes', 'omitted_bytes', 'observed_sha256'))
        for field in ('observed_bytes', 'retained_bytes', 'omitted_bytes'):
            _integer(row[field], 0, MAX_COUNT, field)
        if row['observed_bytes'] != row['retained_bytes'] + row['omitted_bytes']:
            raise ValueError('Output coverage counts are inconsistent.')
        _digest(row['observed_sha256'])
        if row['observed_bytes'] == 0 and row['observed_sha256'] != EMPTY_SHA256:
            raise ValueError('Empty output has a nonempty digest.')
        retained += row['retained_bytes']
        omitted += row['omitted_bytes']
    if retained != min(limit, retained + omitted):
        raise ValueError('Output prefix coverage does not match the shared stdout/stderr cap.')
    return omitted == 0


def evaluate_direct_evidence(plan, raw, *, current_binding_raw, dispatch_state,
                             cancellation=None, owned_process=None):
    """Validate evidence and publication eligibility without I/O or journal writes.

    Stale ownership or cancellation after send preserves observations but cannot
    publish terminal success. Missing/malformed acknowledgements must be handled
    as uncertainty by the caller; a validation error is not a failure receipt.
    Eligibility describes supplied owner facts only. Recheck under the existing
    owner at publication; this pure review does not close a later cancellation race.
    """
    value = _prepared(plan)
    request, binding = value['request'], value['binding']
    if dispatch_state not in ('not_sent', 'sent', 'unknown'):
        raise ValueError('Supply the owner-observed dispatch boundary.')
    if cancellation not in (None, 'cancelled', 'timeout'):
        raise ValueError('Supply an explicit cancellation reason or None.')
    if owned_process is not None:
        owned_process = dict(_process_identity(owned_process))
    current = parse_direct_binding(current_binding_raw)
    evidence = _parse(raw)
    identity = direct_evidence_identity(plan)
    _fields(evidence, (*identity, 'kind', 'details', 'output'))
    if any(type(evidence[k]) is not type(v) or evidence[k] != v for k, v in identity.items()):
        raise ValueError('Uncorrelated direct evidence; retain unresolved admission.')
    kind, details, output = evidence['kind'], evidence['details'], evidence['output']
    operation, payload = request['operation'], request['payload']
    allowed = {'not_started', 'interrupted', 'unknown',
               {'read_file': 'file_read', 'write_file': 'file_written', 'run_process': 'process_exited'}[operation]}
    if type(kind) is not str or kind not in allowed:
        raise ValueError('Evidence kind does not match the operation.')
    capture_complete = None
    retained_complete = None
    cleanup_complete = None
    effect = 'unknown'
    if kind in ('not_started', 'interrupted', 'unknown'):
        _fields(details, ('reason',))
        reasons = {'cancelled', 'timeout', 'precondition_failed', 'adapter_unavailable', 'rejected'} if kind == 'not_started' else {
            'cancelled', 'timeout', 'adapter_error', 'lost_ack', 'ownership_lost'}
        if type(details['reason']) is not str or details['reason'] not in reasons:
            raise ValueError('Unsupported stop/evidence reason.')
        if kind == 'not_started':
            if output is not None or owned_process is not None:
                raise ValueError('Not-started evidence cannot contain process/output effects.')
            if cancellation is not None and details['reason'] != cancellation:
                raise ValueError('Pre-send stop reason disagrees with the owner.')
        elif output is not None:
            if operation != 'run_process':
                raise ValueError('File evidence cannot contain process output.')
            _output(output, payload['max_output_bytes'])
            retained_complete = False  # Only observed prefixes exist; EOF is unknown.
    elif kind == 'file_read':
        _fields(details, ('target', 'source_sha256', 'source_bytes', 'offset', 'read_bytes', 'content_sha256'))
        if details['target'] != value['target'] or details['source_sha256'] != payload['expected_sha256']:
            raise ValueError('Read target/revision does not match the request.')
        for key in ('source_bytes', 'offset', 'read_bytes'):
            _integer(details[key], 0, MAX_COUNT, key)
        if details['source_bytes'] == 0 and details['source_sha256'] != EMPTY_SHA256:
            raise ValueError('Empty source has a nonempty digest.')
        expected = min(payload['limit'], max(0, details['source_bytes'] - payload['offset']))
        if details['offset'] != payload['offset'] or details['read_bytes'] != expected:
            raise ValueError('Read coverage does not match the requested range.')
        _digest(details['content_sha256'])
        if details['read_bytes'] == 0 and details['content_sha256'] != EMPTY_SHA256:
            raise ValueError('Empty read has a nonempty digest.')
        effect = 'read_observed'
    elif kind == 'file_written':
        _fields(details, ('target', 'before_sha256', 'after_sha256', 'written_bytes'))
        content = payload['text'].encode('utf-8')
        _integer(details['written_bytes'], 0, MAX_COUNT, 'written bytes')
        if (details['target'] != value['target'] or details['before_sha256'] != payload['expected_sha256']
                or details['after_sha256'] != hashlib.sha256(content).hexdigest()
                or details['written_bytes'] != len(content)):
            raise ValueError('Write evidence does not match exact precondition/content.')
        effect = 'write_observed'
    else:
        _fields(details, ('process', 'exit_code', 'stdout_eof', 'stderr_eof', 'cleanup_complete'))
        _process_identity(details['process'])
        _process_identity(owned_process)
        if details['process'] != owned_process:
            raise ValueError('Process creation identity does not match the owned process.')
        _integer(details['exit_code'], -(2**31), 2**32 - 1, 'exit code')
        capture_complete = _boolean(details['stdout_eof']) & _boolean(details['stderr_eof'])
        cleanup_complete = _boolean(details['cleanup_complete'])
        retained_complete = _output(output, payload['max_output_bytes']) and capture_complete
    if operation != 'run_process' and (output is not None or owned_process is not None):
        raise ValueError('File result cannot claim a process or stream output.')

    status, reason, terminal = 'uncertain', 'incomplete_evidence', False
    owner_current = _canonical(current) == _canonical(binding)
    if not owner_current:
        reason = 'owner_or_policy_changed'
    elif dispatch_state == 'unknown':
        reason = 'dispatch_unknown'
    elif kind == 'not_started':
        if dispatch_state == 'not_sent':
            status, reason, terminal, effect = 'not_dispatched', details['reason'], True, 'none'
        else:
            reason = 'not_started_conflicts_with_send_boundary'
    elif dispatch_state == 'not_sent':
        reason = 'completion_conflicts_with_no_send_boundary'
    elif cancellation is not None:
        reason = cancellation + '_after_send'
    elif kind in ('unknown', 'interrupted'):
        reason = details['reason']
    elif kind == 'process_exited' and not cleanup_complete:
        reason = 'owned_process_cleanup_unconfirmed'
    else:
        status, reason, terminal = kind, 'adapter_completion_observed', True
    return dict(schema='aurora.direct-evidence-review.v1', **{k: identity[k] for k in identity if k != 'schema'},
        status=status, reason=reason, terminal_eligible=terminal, durable_completion=False,
        publication_recheck_required=True,
        owner_current=owner_current, dispatch_state=dispatch_state, cancellation=cancellation,
        observed_kind=kind, observed_details=details, effects=effect, task_success=None,
        output=output, output_capture_complete=capture_complete, output_retention_complete=retained_complete,
        cleanup_complete=cleanup_complete, evidence_scope='adapter_reported; not independently verified',
        replay_permitted=False)
