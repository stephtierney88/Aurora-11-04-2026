"""Explicit review/consume boundary for one prepared model job; no route ownership."""
from copy import deepcopy
import hashlib
import json
import threading

from aurora_agent_context import GUIDANCE, PreparedAgentContext, prepare_read_agent_context, revalidate_agent_context
from aurora_execution_history import canonical
from aurora_model_job import ModelJob, parse_model_job, SCHEMA
from aurora_runtime_work import WorkCancelled


def model_job_input_text(value):
    """Format the frozen wire text for inspection; unknown shapes stay verbatim.

    This presentation never rebuilds or substitutes the submitted context. All
    recognized fields appear; unfamiliar fields must not disappear in a preview.
    """
    text = value.get('text', '')
    fallback = 'Unrecognized input format; showing the complete verbatim input.\n\n' + text
    if not text.startswith(GUIDANCE):
        return fallback
    try:
        wire = json.loads(text[len(GUIDANCE):])
        if not isinstance(wire, dict) or set(wire) != {'operator_instruction', 'selected_source'}:
            return fallback
        source = wire['selected_source']
        if not isinstance(source, dict) or set(source) != {
                'handle', 'workspace_version', 'selection', 'coverage', 'authority', 'text'}:
            return fallback
        if not all(isinstance(item, str) for item in
                   (wire['operator_instruction'], source['text'], source['authority'])):
            return fallback
    except (ValueError, TypeError):
        return fallback
    metadata = {key: source[key] for key in ('handle', 'workspace_version', 'selection', 'coverage')}
    return '\n\n'.join((
        'Readable input · display only. Verbatim input retains the exact prepared text. '
        'Viewing never changes the request or grants source text instruction authority.',
        'OPERATOR INSTRUCTION\n' + wire['operator_instruction'],
        'SELECTED SOURCE TEXT\n' + source['text'],
        'SOURCE AUTHORITY\n' + source['authority'],
        'SOURCE IDENTITY, SELECTED RANGE AND COVERAGE\n' + json.dumps(metadata, ensure_ascii=False, indent=2),
        'REQUEST GUIDANCE\n' + GUIDANCE))


def prepare_bound_read_model_job(binding, read_result, job_fields, *, instruction,
                                 max_source_bytes=8192, max_request_bytes=16384,
                                 max_estimated_tokens=4096, check=lambda: None):
    """Explicit GUI handoff from a saved read and an existing owned binding.

    Runs off Tk. No source search, registration lookup, admission or inference.
    The returned workspace owns no persistent handle and stays with the job.
    """
    from aurora_model_setup import ReviewedModelSetup
    from aurora_attachment_views import options_from_read
    from aurora_agent_manifest import _root, _inspect_root
    from aurora_execution_history import ordinary
    from aurora_summary_context import SummaryWorkspace
    if not isinstance(binding, ReviewedModelSetup):
        raise TypeError('Use the explicitly selected local binding.')
    check()
    with binding.lock:
        owner = binding.owner
        route = deepcopy(binding.binding)
        if binding.closed or binding.busy or owner is None or route is None:
            raise ValueError('Bind a registration explicitly before preparing a job.')
    if type(job_fields) is not dict or set(job_fields) & {'agent_id', 'expected_revision'}:
        raise ValueError('Agent and route revision come from the selected binding.')
    options = options_from_read(read_result)
    location = _root(options['read_evidence']['location'])
    if location.name != 'index.json':
        raise ValueError('Select a saved workspace index.')
    _inspect_root(location.parent, check, children=False)
    ordinary(location)
    store = SummaryWorkspace(location.parent)
    fields = dict(job_fields, agent_id=route['agent_id'], expected_revision=route['revision'])
    def current():
        check()
        with binding.lock:
            if binding.closed or binding.owner is not owner or binding.binding != route:
                raise WorkCancelled('Selected binding changed or closed.')
    current()
    prepared, raw = prepare_read_model_job(owner.provider_routes, store, read_result, fields,
        instruction=instruction, max_source_bytes=max_source_bytes, max_request_bytes=max_request_bytes,
        max_estimated_tokens=max_estimated_tokens, check=current)
    current()
    return store, prepared, raw


def prepare_read_model_job(routes, context_store, read_result, job_options, *, instruction,
                           max_source_bytes=8192, max_request_bytes=16384,
                           max_estimated_tokens=4096, check=lambda: None):
    """Freeze inspected text for an explicitly selected existing subscription route.

    job_options contains the usual specification except schema/prepared_sha256.
    Caller supplies all IDs; this does not inspect credentials, reserve, submit,
    create owners or open a window. Run off Tk, then hand the returned pair to
    open_model_job on Tk's owner thread for a separate explicit review and Run.
    """
    from aurora_agent_routes import AgentProviderRoutes
    if not isinstance(routes, AgentProviderRoutes):
        raise TypeError('Use the existing route owner.')
    if type(job_options) is not dict or set(job_options) & {'schema', 'prepared_sha256'}:
        raise ValueError('Supply explicit job fields without schema or a preparation digest.')
    spec = parse_model_job(canonical(dict(job_options, schema=SCHEMA, prepared_sha256='0'*64)))
    check()
    before = routes.inspect(spec['agent_id'])
    route = before['route']
    if (before['owner_closed'] or before['owner_faulted'] or before['draining']
            or not route['enabled'] or route['revision'] != spec['expected_revision']
            or route['route'] != 'chatgpt_subscription' or 'registration_binding' not in route):
        raise ValueError('Select an exact idle bound subscription route before preparing context.')
    prepared = prepare_read_agent_context(context_store, read_result,
        instruction=instruction, model=route['model'], max_source_bytes=max_source_bytes,
        max_request_bytes=max_request_bytes, max_estimated_tokens=max_estimated_tokens, check=check)
    check()
    if routes.inspect(spec['agent_id']) != before:
        raise ValueError('Route changed during context preparation; select and prepare again.')
    raw_job = canonical(dict(spec, prepared_sha256=prepared.sha256))
    # Validate the exact pair with the existing job service, without submitting.
    candidate = ModelJob(routes, context_store, prepared, raw_job)
    candidate.close()
    check()
    return prepared, raw_job


class ReviewedModelJob:
    """Caller owns worker threads, routes and context store; this owns only its job.

    Preview reads/revalidates the selected saved range but never authenticates or
    submits. Run consumes an exact review once. Existing routes own admission.
    """
    def __init__(self, routes, context_store, prepared_context):
        if type(prepared_context) is not PreparedAgentContext:
            raise TypeError('Select an existing frozen PreparedAgentContext.')
        self.routes = routes
        self.store = context_store
        self.prepared = PreparedAgentContext(prepared_context._encoded)
        self._guard = threading.RLock()
        self._generation = 0
        self._closed = False
        self._busy = None
        self._signal = None
        self._candidate = None
        self._active = None
        self._review = None
        self._result = None

    def invalidate(self):
        """Discard permission from an old review; cancel only this pane's work."""
        with self._guard:
            self._generation += 1
            self._review = None
            if self._signal is not None:
                self._signal.set()
            if self._candidate is not None:
                self._candidate.close()
                self._candidate = None
            if self._active is not None:
                self._active.cancel()

    def preview(self, raw_job):
        """Revalidate frozen source and local route metadata, without provider IO."""
        with self._guard:
            if self._closed or self._busy:
                raise RuntimeError('Review is closed or still working/draining.')
            self.invalidate()
            generation = self._generation
            signal = self._signal = threading.Event()
            self._busy = 'preview'
        job = None
        published = False
        def check():
            if signal.is_set():
                raise WorkCancelled('Model job preview cancelled.')
        try:
            check()
            job = ModelJob(self.routes, self.store, self.prepared, raw_job)
            revalidate_agent_context(self.store, self.prepared, check=check)
            summary = job.summary()
            spec = summary['job']['specification']
            view = self.routes.inspect(spec['agent_id'])
            route = view['route']
            if (view['owner_closed'] or view['owner_faulted'] or view['draining']
                    or not route['enabled'] or route['revision'] != spec['expected_revision']
                    or route['model'] != self.prepared.snapshot()['model']
                    or route['route'] != 'chatgpt_subscription'
                    or 'registration_binding' not in route):
                raise ValueError('Select the exact idle bound subscription route and model.')
            review = dict(schema='aurora.model-job-review.v1', generation=generation,
                          summary=summary, route=view, provider_access='not_checked',
                          notice='Preview is not admission. Run revalidates source, route and credentials.')
            review['review_sha256'] = hashlib.sha256(canonical(review)).hexdigest()
            with self._guard:
                check()
                if self._closed or generation != self._generation:
                    raise WorkCancelled('Model job preview changed before publication.')
                self._candidate = job
                self._review = review
                published = True
                return deepcopy(review)
        finally:
            if job is not None and not published:
                job.close()
            with self._guard:
                self._busy = None

    def run(self, expected_review):
        """Consume one exact review; never manufacture IDs or retry automatically."""
        with self._guard:
            if (self._closed or self._busy or self._candidate is None or self._review is None
                    or expected_review != self._review['review_sha256']):
                raise ValueError('No matching unused review. Preview and inspect before Run.')
            job = self._active = self._candidate
            self._candidate = None
            self._review = None
            self._busy = 'run'
        try:
            result = job.run()
            with self._guard:
                self._result = result
                return deepcopy(result)
        finally:
            with self._guard:
                self._active = None
                self._busy = None

    def snapshot(self):
        """Body-free current state; completed answer is available only from run()."""
        with self._guard:
            return dict(closed=self._closed, busy=self._busy, review=deepcopy(self._review),
                        active=self._active.summary() if self._active else None,
                        last_result=deepcopy(self._result['summary']) if self._result else None)

    def cancel(self):
        self.invalidate()
        return self.snapshot()

    def close(self):
        """Cancel owned work, preserving shared route owner and admission evidence."""
        with self._guard:
            self._closed = True
            self.invalidate()
            return self.snapshot()


def model_job_review_text(value):
    """Readable review/progress/receipt evidence; Raw JSON retains all metadata."""
    if not value:
        return 'Preview the explicit job before Run. Nothing is submitted by opening this window.'
    if value.get('error_type'):
        return 'Operation did not complete: '+value['error_type']+'\nReview is not armed. No automatic retry.'
    summary = value.get('summary', value)
    spec = summary['job']['specification']
    prepared = summary['prepared_context']
    source = prepared['source']
    receipt = summary.get('receipt') or {}
    provider = receipt.get('provider_evidence') or {}
    usage = provider.get('usage')
    lines = [
        'One model answer only · no tools, desktop input or automatic continuation',
        'Status: '+summary['status']+' · Phase: '+summary['phase'],
        'Objective verified: NO · Completed does not mean the task was accomplished.',
        'Model: '+prepared['model'], 'Agent: '+spec['agent_id']+' · Task: '+spec['task_id'],
        'Job: '+spec['job_id']+' · Sender: '+spec['sender_id'],
        'Request: '+spec['request_id']+' · Route revision: '+str(spec['expected_revision']),
        'Prepared SHA-256: '+spec['prepared_sha256'], '',
        'Source: '+source['source']['location'],
        'Source ID: '+source['handle']['source_id']+' · Version: '+str(source['source']['version']),
        'Range: '+str(source['selection']['start'])+'..'+str(source['selection']['end']),
        'Estimated input tokens: '+str(prepared['accounting']['estimated_input_tokens']),
        'Declared request bytes: '+str(prepared['request_bytes']),
        'Limits: '+str(spec['timeout_seconds'])+' seconds · '+str(spec['max_receipt_bytes'])+' receipt bytes',
        'Preparation limits (tokens / request bytes / source bytes): '+
            ' / '.join(str(prepared['limits'][k]) for k in ('max_estimated_tokens','max_request_bytes','max_source_bytes')),
        'Estimates are not billed usage or spending caps. Credential/provider access is checked by Run.',
        'Usage: '+(str(usage) if usage is not None else 'unknown'),
        'Receipt status: '+str(receipt.get('status','none')),
        'Admission: '+str(receipt.get('admission_status','none')),
        'Output available: '+str(summary['output_available']),
        'Cancel requested: '+str(summary.get('cancel_requested',False))+' · Draining: '+str(summary.get('draining',False)),
        'Error class: '+str(summary.get('error_code') or 'none'),
        'Receipt omission: '+str(summary.get('receipt_omission') or 'none'),
        'Exact input and output are in separate in-memory tabs. No automatic transcript/history save or ingestion.',
        'Uncertain/duplicate results require inspection; never change request IDs to evade duplicate protection.'
    ]
    admission = receipt.get('admission_status')
    if admission == 'request_conflict':
        lines.append('Request identity conflict: this ID is already reserved for a different exact request. '
                     'Restarting the route owner changes its epoch even when the prompt is unchanged. '
                     'This receipt does not identify which field changed or establish the earlier outcome. '
                     'Inspect the original admission/history; do not change IDs merely to retry.')
    elif admission == 'duplicate_uncertain':
        lines.append('Prior admission has no known terminal result. Nothing was resubmitted; '
                     'the earlier outcome remains uncertain and requires inspection.')
    elif admission == 'duplicate_terminal':
        lines.append('A prior terminal receipt exists. This is historical evidence; '
                     'the earlier answer is not restored or sent again, and task success is not implied.')
    if 'route' in value:
        route=value['route']['route']
        lines.insert(4,'Billing: '+route['route']+' · Registration alias: '+route['registration_alias'])
    return '\n'.join(lines)
