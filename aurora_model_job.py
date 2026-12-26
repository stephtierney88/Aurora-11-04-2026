"""Explicit single-inference jobs; no tools, scheduling, retry or automatic restore.

The provider route owns admission, credentials and draining. This wrapper owns only
its cancellation event and in-memory result. OfflineJob retains its old meaning.
"""
from copy import deepcopy
import hashlib
import json
import math
import re
import threading
import time

from aurora_agent_context import PreparedAgentContext
from aurora_agent_manifest import _unique_object
from aurora_environment_lab import utc_now
from aurora_execution_history import canonical
from aurora_worker_admission import identifier

SCHEMA = 'aurora.model-job.v1'


def parse_model_job(raw):
    """Read bounded explicit IDs, context identity and limits; no side effects."""
    if type(raw) is not bytes or not 0 < len(raw) <= 16384:
        raise ValueError('Model job requires at most 16 KiB of UTF-8 JSON bytes.')
    value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_object)
    fields = {'schema', 'job_id', 'sender_id', 'agent_id', 'task_id', 'request_id',
              'expected_revision', 'prepared_sha256', 'timeout_seconds',
              'max_receipt_bytes', 'catalogue_policy'}
    if type(value) is not dict or value.keys() != fields or value['schema'] != SCHEMA:
        raise ValueError('Unknown model job fields or schema.')
    for key in ('job_id', 'sender_id', 'agent_id', 'task_id', 'request_id'):
        identifier(value[key], key)
    if type(value['expected_revision']) is not int or value['expected_revision'] < 1:
        raise ValueError('Exact route revision required.')
    if not isinstance(value['prepared_sha256'], str) or not re.fullmatch('[0-9a-f]{64}', value['prepared_sha256']):
        raise ValueError('Exact prepared context digest required.')
    seconds = value['timeout_seconds']
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not .05 <= seconds <= 120:
        raise ValueError('timeout_seconds must be finite, 0.05..120.')
    if type(value['max_receipt_bytes']) is not int or not 8192 <= value['max_receipt_bytes'] <= 262144:
        raise ValueError('max_receipt_bytes must be 8192..262144.')
    if value['catalogue_policy'] not in ('legacy', 'bounded'):
        raise ValueError('Unknown catalogue policy.')
    return value


def model_job_evidence(raw, *, agent_id, task_id, request_id, expected_revision,
                       prepared_sha256, timeout, catalogue_policy):
    """Validate body-free job identity against the exact admitted request."""
    spec = parse_model_job(raw)
    actual = dict(agent_id=agent_id, task_id=task_id, request_id=request_id,
                  expected_revision=expected_revision, prepared_sha256=prepared_sha256,
                  timeout_seconds=timeout, catalogue_policy=catalogue_policy)
    if any(spec[key] != value for key, value in actual.items()):
        raise ValueError('Model job does not match the explicit submission.')
    return dict(schema='aurora.model-job-evidence.v1', job_sha256=hashlib.sha256(canonical(spec)).hexdigest(),
                specification=spec)


class ModelJob:
    """One explicit blocking call; caller owns its run thread and route lifetime.

Construction/summary never call a provider. Run once, or inspect the cached result.
No new request IDs, retries, automatic persistence, owner close or tool execution.
"""
    def __init__(self, routes, context_store, prepared_context, raw_job):
        from aurora_agent_routes import AgentProviderRoutes
        from aurora_summary_context import SummaryWorkspace
        if not isinstance(routes, AgentProviderRoutes) or not isinstance(context_store, SummaryWorkspace):
            raise TypeError('Use the existing route owner and an explicit SummaryWorkspace.')
        if type(prepared_context) is not PreparedAgentContext:
            raise TypeError('Select an explicit PreparedAgentContext.')
        self._prepared = PreparedAgentContext(prepared_context._encoded)
        self._spec = parse_model_job(raw_job)
        if self._prepared.sha256 != self._spec['prepared_sha256']:
            raise ValueError('Model job preparation digest is stale.')
        self._raw = canonical(self._spec)
        self._evidence = model_job_evidence(self._raw, agent_id=self._spec['agent_id'],
            task_id=self._spec['task_id'], request_id=self._spec['request_id'],
            expected_revision=self._spec['expected_revision'], prepared_sha256=self._prepared.sha256,
            timeout=self._spec['timeout_seconds'], catalogue_policy=self._spec['catalogue_policy'])
        self._routes = routes
        self._store = context_store
        self._guard = threading.RLock()
        self._cancel = threading.Event()
        self._state = 'queued'
        self._closed = False
        self._output = None
        self._record = dict(schema='aurora.model-job-result.v1', job=self._evidence,
            prepared_context=self._prepared.evidence(), queued_at=utc_now(), started_at=None,
            finished_at=None, elapsed_seconds=None, status='queued', phase='not_submitted',
            objective_verified=False, output_available=False, receipt=None, receipt_omission=None,
            error_code=None, submission_attempts=0)

    def summary(self):
        """Detached body-free inspection; durable receipts remain the authority."""
        with self._guard:
            result = deepcopy(self._record)
            result.update(state=self._state, closed=self._closed, draining=self._state == 'running',
                          cancel_requested=self._cancel.is_set())
            return result

    def cancel(self):
        """Signal this job only; never cancel a different call by agent label."""
        with self._guard:
            if self._state != 'finished':
                self._cancel.set()
            return self.summary()

    def close(self):
        """Stop future work and request cancellation; caller still owns run thread."""
        with self._guard:
            self._closed = True
            return self.cancel()

    def _accept(self, response):
        """Retain correlated bounded receipt evidence, never execute output text."""
        from aurora_agent_routes import MAX_OUTPUT_BYTES
        if type(response) is not dict or response.keys() != {'receipt', 'output_text'}:
            raise ValueError('Invalid response envelope.')
        receipt = response['receipt']
        wire = canonical(receipt)
        if len(wire) > self._spec['max_receipt_bytes']:
            self._record['receipt_omission'] = dict(bytes=len(wire), sha256=hashlib.sha256(wire).hexdigest())
            raise ValueError('Receipt exceeds declared inspection budget.')
        if type(receipt) is not dict:
            raise ValueError('Invalid receipt.')
        correlation = receipt.get('correlation', {})
        for key in ('agent_id', 'task_id', 'request_id'):
            if correlation.get(key) != self._spec[key]:
                raise ValueError('Receipt identity mismatch.')
        if correlation.get('route_revision') != self._spec['expected_revision']:
            raise ValueError('Receipt revision mismatch.')
        self._record['receipt'] = deepcopy(receipt)
        if receipt.get('duplicate_suppressed') is True:
            self._record.update(status='duplicate_suppressed', phase='historical_admission')
            return
        evidence = receipt.get('provider_evidence', {})
        if evidence.get('model_job') != self._evidence:
            raise ValueError('Receipt job evidence mismatch.')
        if evidence.get('prepared_context', {}).get('preparation_sha256') != self._prepared.sha256:
            raise ValueError('Receipt preparation mismatch.')
        text = response['output_text']
        if text is not None and (not isinstance(text, str) or len(text.encode('utf-8')) > MAX_OUTPUT_BYTES):
            raise ValueError('Invalid output text.')
        self._record['phase'] = 'provider_returned'
        if receipt.get('status') == 'not_dispatched' and receipt.get('terminal') is True:
            self._record['status'] = 'not_dispatched'
        elif (receipt.get('status') == 'completed' and receipt.get('terminal') is True
              and receipt.get('delivery_status') == 'completed' and evidence.get('output_deliverable') is True
              and text is not None):
            encoded = text.encode('utf-8')
            if evidence.get('output_sha256') != hashlib.sha256(encoded).hexdigest() or evidence.get('output_bytes') != len(encoded):
                raise ValueError('Output does not match receipt evidence.')
            self._record['status'] = 'completed'
            self._output = text
        elif receipt.get('delivery_status') == 'suppressed_after_recording':
            self._record['status'] = 'delivery_suppressed'
        else:
            self._record['status'] = 'uncertain'

    def run(self):
        """Run one inference off the UI thread; repeat returns explicitly cached data."""
        with self._guard:
            if self._state == 'running':
                raise RuntimeError('This model job is still running/draining.')
            if self._state == 'finished':
                return dict(summary=self.summary(), output_text=self._output, cached=True)
            self._state = 'running'
            start = time.monotonic()
            self._record.update(started_at=utc_now(), status='running')
        try:
            if self._cancel.is_set():
                with self._guard:
                    self._record.update(status='cancelled', phase='not_submitted')
            else:
                with self._guard:
                    self._record.update(phase='submitting', submission_attempts=1)
                response = self._routes.submit_prepared_chatgpt(self._spec['agent_id'],
                    expected_revision=self._spec['expected_revision'], task_id=self._spec['task_id'],
                    request_id=self._spec['request_id'], context_store=self._store,
                    prepared_context=self._prepared, cancel=self._cancel, timeout=self._spec['timeout_seconds'],
                    catalogue_policy=self._spec['catalogue_policy'], model_job=self._raw)
                with self._guard:
                    self._accept(response)
                    if self._cancel.is_set() and self._output is not None:
                        self._output = None
                        self._record['status'] = 'delivery_suppressed'
        except BaseException as exc:
            with self._guard:
                self._output = None
                self._record.update(status='uncertain', phase='submission_or_evidence_failed',
                                    error_code=type(exc).__name__)
            if not isinstance(exc, Exception):
                raise
        finally:
            with self._guard:
                if self._cancel.is_set() and self._output is not None:
                    self._output = None
                    self._record['status'] = 'delivery_suppressed'
                self._state = 'finished'
                self._record.update(finished_at=utc_now(), elapsed_seconds=round(time.monotonic()-start, 6),
                                    output_available=self._output is not None)
        return dict(summary=self.summary(), output_text=self._output, cached=False)
