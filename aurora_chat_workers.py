"""Selected-context reviewer creation, exact evidence lookup and ownership.

The parent owns the immutable declaration. Child Chat storage, history, settings
and input recovery remain the authorities for their own writes and identities.
"""
from collections import OrderedDict
from copy import deepcopy
import math
import os
import threading
import time

from aurora_agent_storage import _entries
from aurora_chat_catalog import ChatCatalogBlocked, MAX_CHATS
from aurora_chat_context import context_view
from aurora_chat_history import MARKER
from aurora_chat_settings import digest
from aurora_chat_worker_material import (
    PROFILE, SCHEMA, WORKER_ID, build_material, checked_spec, child_defaults, child_request,
    context_request, input_identity, worker_key,
)
from aurora_chat_inputs import READER_INPUT_SCHEMA
from aurora_chat_worker_records import (
    ACTIVE_LIMIT, _command, _require, complete_step, declare, receipt, reserve_step,
)
from aurora_chat_worker_runtime import ReviewerRun, lifecycle, result_evidence
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled

PREVIEW_SECONDS = 300
MAX_PREVIEWS = 32


def _lifetime(worker):
    """Use the shorter of absolute and monotonic eligibility. A reset clock cannot grant time."""
    artifact = worker['artifact']
    if artifact is None:
        return 'unconfirmed', 0.0
    now, tick = time.time(), time.monotonic()
    duration = artifact['material']['spec']['lifetime_seconds']
    elapsed = tick - artifact['monotonic_at']
    wall = now - artifact['created_at']
    if wall >= duration or elapsed >= duration:
        return 'expired', 0.0
    if elapsed < 0 or wall < 0 or wall + 1 < elapsed:
        return 'clock_held', 0.0
    return 'eligible', min(artifact['expires_at'] - now, duration - elapsed)


def _check_lifetime(worker):
    state, remaining = _lifetime(worker)
    if state != 'eligible':
        raise WorkCancelled('Reviewer eligibility ended or the clock is uncertain. Inspect the saved evidence.')
    return remaining


def _setup_proof(owner, worker):
    """Verify all setup receipts without reissuing any setup operation."""
    child, wid = worker['child_id'], worker['worker_id']
    creation = owner._rows.get(child, {}).get('receipt')
    if not creation or not worker['artifact']:
        return None
    data = worker['artifact']['material']
    root = owner.root / child
    if not os.path.lexists(root / 'history' / MARKER):
        return None
    history = owner.open_history(child)
    state = history._load()
    original = state['context_requests'].get(context_request(wid))
    if not original:
        return None
    view = context_view(history.scope, original)
    _require(view['revision'] == 1 and state['context_latest'] == original
             and view['config'] == data['config'], 'Child context no longer matches the approved selection.')
    plan = owner.settings.plan(child, **child_defaults(data))
    _require(plan.sha256 == data['child_plan_sha256'], 'Frozen reviewer preferences differ.')
    if not os.path.lexists(root / 'queue' / 'chat-input-recovery.json'):
        return None
    channel = owner.open_inputs(child)
    channel._ensure()
    key = data['entry_id']
    if not channel._recovery.rows:
        return None
    _require(set(channel._recovery.rows) == {key} and not channel._recovery.tombstones,
             'The reviewer must have exactly one admitted input.')
    row = channel._row(key)
    version = channel._recovery.version(key, row)
    value = channel.read(key, version)
    expected = dict(schema=READER_INPUT_SCHEMA, scope=channel.scope,
                    message=dict(identity=input_identity(wid), text=data['spec']['objective']),
                    context_reference=view['reference'], plan=plan.to_dict(), plan_sha256=plan.sha256,
                    reader_task=data['reader_task'])
    _require(canonical(value) == canonical(expected), 'Admitted input differs from the approved reviewer.')
    original_input = state['inputs'].get(key)
    _require((not original_input or canonical(original_input['payload']['input']) == canonical(expected))
             and not (set(state['inputs']) - {key}), 'Foreign input in managed history.')
    evidence = dict(creation_sha256=digest(creation), context_reference=view['reference'],
                    entry_id=key, input_sha256=digest(value), task_id=data['reader_task']['task_id'],
                    plan_sha256=plan.sha256)
    if receipt(worker, 'ready'):
        _require(receipt(worker, 'ready')['evidence'] == evidence, 'Reviewer setup no longer matches its receipts.')
    return dict(evidence=evidence, history=history, state=state, channel=channel, row=row,
                version=version, value=value)


def _link(owner, worker, stage, evidence, *, recover=False):
    value, _ = reserve_step(owner, worker, stage, evidence, recover=recover)
    complete_step(owner, value)


def _view(worker, proof):
    """Detached bounded status. No text, credentials, live capabilities or automatic activation."""
    artifact = worker['artifact']
    data = artifact['material'] if artifact else None
    eligibility, remaining = _lifetime(worker)
    steps = worker['steps']
    linked = bool(receipt(worker, 'ready'))
    row = proof['row'] if proof else {}
    phase = row.get('phase')
    status = 'preparation_unconfirmed'
    if linked:
        _require(proof, 'The reviewer is missing original setup evidence. Nothing was recreated.')
        status = phase
        if phase in ('queued','held') and eligibility != 'eligible':
            status = eligibility
    if receipt(worker, 'close'):
        status = 'closed'
    spec = data['spec'] if data else {}
    auth = data['parent_effective']['auth.mode'] if data else {}
    overrides = spec.get('overrides', {})
    plan = proof['value']['plan'] if proof else None
    return dict(schema=SCHEMA, profile=PROFILE, worker_id=worker['worker_id'],
        parent_id=worker['parent_id'], child_id=worker['child_id'], title=spec.get('title'),
        status=status, eligibility=eligibility, remaining_seconds=max(0, math.ceil(remaining)),
        created_at=artifact['created_at'] if artifact else None,
        expires_at=artifact['expires_at'] if artifact else None,
        entry_id=data['entry_id'] if data else None, input_version=proof['version'] if proof else None,
        input_phase=phase, attempt=row.get('attempt'), task_id=data['reader_task']['task_id'] if data else None,
        route=overrides.get('auth.mode', auth.get('value')),
        route_source='worker_override' if 'auth.mode' in overrides else auth.get('source'),
        provider_access='not_checked', parent_plan_sha256=data['parent_plan_sha256'] if data else None,
        child_plan_sha256=data['child_plan_sha256'] if data else None,
        model=plan['effective']['model.text']['value'] if plan else None,
        policy=deepcopy(data['reader_task']['policy']) if data else None,
        context_reference=deepcopy(proof['evidence']['context_reference']) if proof else None,
        material_sha256=data['config_sha256'] if data else None,
        selected_snapshot=bool(spec.get('context_reference')), excerpt_count=len(spec.get('excerpts', [])),
        instruction_chars=len(data['config']['instructions']) if data else 0,
        reference_count=len(data['config']['references']) if data else 0,
        setup_linked=linked, preparation_proven=proof is not None, result_reference=None,
        steps={name: dict(request_id=entry['admission']['request_id'],
                          admission_id=entry['admission']['admission_id'], confirmed=bool(entry['receipt']))
               for name, entry in steps.items()},
        version=digest([steps, proof['version'] if proof else None, proof['state']['head_hash'] if proof else None]),
        automatic_dispatch=False, replay_attempted=False, parent_injection=False, usage='unknown')


class TemporaryReviewers:
    """One catalog-bound controller. All writes run under its existing exclusive lease."""
    def __init__(self, runtime, catalog):
        with catalog._lock:
            if not catalog.allow_workers or catalog._worker_control is not None:
                raise ChatCatalogBlocked('Use the single enabled temporary reviewer owner for this catalog.')
            self.runtime = runtime
            self.owner = catalog
            self.active = None
            self._drain = None
            self.usage = {}
            self._previews = OrderedDict()
            self._creating = False
            catalog._worker_control = self

    def _authorized(self, *, writing=False):
        if not self.runtime.is_operator_authorized():
            raise ValueError('Temporary reviewers are operator-only.')
        if writing:
            self.runtime.require_runtime_setting_unlocked('execution', 'Temporary reviewer')
        if self.owner._worker_control is not self:
            raise ChatCatalogBlocked('The reviewer catalog owner has changed.')

    def _parent(self, parent_id):
        self._authorized()
        parent = self.owner.inspect(parent_id)
        if parent['status'] != 'created' or parent_id in self.owner._managed:
            raise ValueError('Choose a confirmed ordinary Chat. Reviewers cannot create descendants.')
        return parent

    def _get(self, parent_id, worker_id):
        self._authorized()
        if type(worker_id) is not str or not WORKER_ID.fullmatch(worker_id):
            raise ValueError('Choose an exact reviewer ID.')
        self.owner._refresh()
        worker = self.owner._workers.get(worker_id)
        if not worker or worker['parent_id'] != parent_id:
            raise ValueError('This reviewer is missing or belongs to another parent Chat.')
        return worker

    def _capacity(self, parent_id):
        owner = self.owner
        open_workers = [w for w in owner._workers.values() if not receipt(w, 'close') and not receipt(w, 'result')]
        if any(w['parent_id'] == parent_id for w in open_workers):
            raise ValueError('This Chat already has an unfinished reviewer. Inspect or close it first.')
        if len(open_workers) >= ACTIVE_LIMIT:
            raise ValueError('This catalog already has four unfinished reviewers.')
        if len(owner._rows.keys() | owner._managed.keys()) >= MAX_CHATS:
            raise ValueError('No Chat storage slots remain. Existing evidence is retained.')
        allowed = {w['worker_id'] + '.json' for w in owner._workers.values() if w['parent_id'] == parent_id}
        if _entries(owner.root / parent_id / 'artifacts', MAX_CHATS) - allowed:
            raise ChatCatalogBlocked('Parent artifacts include unowned files. No changes were made.')

    def _material(self, parent, spec):
        plan = self.runtime.prepare_scoped_chat_plan(self.owner, parent['chat_id'])
        return build_material(self.owner, parent, spec, plan)

    def _identity(self, parent, spec):
        cid = parent['catalog_id']
        for worker in self.owner._workers.values():
            if (worker['parent_id'] != parent['chat_id'] and
                    worker_key(cid, worker['parent_id'], spec) == worker['worker_id']):
                raise ValueError('That reviewer request belongs to another parent Chat.')
        return worker_key(cid, parent['chat_id'], spec)

    def preview(self, parent_id, spec):
        spec = checked_spec(spec)
        with self.owner._lock:
            parent = self._parent(parent_id)
            wid = self._identity(parent, spec)
            if wid in self.owner._workers:
                raise ValueError('This reviewer ID is already reserved. Inspect the existing declaration.')
            self._capacity(parent_id)
            data, plan = self._material(parent, spec)
            review = digest(data)
            self._previews[review] = time.monotonic() + PREVIEW_SECONDS
            self._previews.move_to_end(review)
            while len(self._previews) > MAX_PREVIEWS:
                self._previews.popitem(last=False)
            return dict(worker_id=wid, parent_id=parent_id, child_id=data['child_id'],
                        profile=PROFILE, review_sha256=review, valid_seconds=PREVIEW_SECONDS,
                        objective_chars=len(spec['objective']), lifetime_seconds=spec['lifetime_seconds'],
                        sources=deepcopy(data['sources']), material_sha256=data['config_sha256'],
                        material_bytes=len(canonical(data['config'])), instruction_chars=len(data['config']['instructions']),
                        references=[dict(label=r['label'], chars=len(r['text']), role='reference') for r in data['config']['references']],
                        parent_plan_sha256=data['parent_plan_sha256'], parent_effective=deepcopy(data['parent_effective']),
                        child_plan_sha256=data['child_plan_sha256'], effective=deepcopy(plan['effective']),
                        route=plan['route']['mode'], provider_access='not_checked', policy=data['reader_task']['policy'],
                        read_only=True, runtime_activation=False)

    def _call(self, child, operation, verify, fn, *args, **kwargs):
        """Unserializable, exact-stage permission. A callback cannot borrow ambient authority."""
        if self.owner._worker_permit is not None:
            raise ChatCatalogBlocked('A reviewer stage is already entering an owner.')
        permit = (child, operation, threading.get_ident(), verify)
        self.owner._worker_permit = permit
        try:
            return fn(*args, _permit=permit, **kwargs)
        finally:
            self.owner._worker_permit = None

    def create(self, parent_id, spec, review_sha256, *, check=lambda: None):
        spec = checked_spec(spec)
        owner = self.owner
        with owner._lock:
            self._authorized(writing=True)
            parent = self._parent(parent_id)
            wid = self._identity(parent, spec)
            if wid in owner._workers:
                w = owner._workers[wid]
                evidence = dict(spec_sha256=digest(spec), review_sha256=review_sha256)
                expected = _command(owner, parent_id, wid, 'declare', None, evidence)
                if digest(expected) != w['steps']['declare']['admission']['command_digest']:
                    raise ValueError('Reviewer identity already reserved for different material or instructions.')
                status = self.inspect(parent_id, wid)
                return dict(status, duplicate_suppressed=True,
                            decision='duplicate_terminal' if status['setup_linked'] else 'duplicate_uncertain')
            if self._creating or self.active is not None or any(c._active_claim for c in owner._inputs.values()):
                raise ValueError('A Chat or reviewer operation is active. Wait before creating another reviewer.')
            self._creating = True
            try:
                check()
                data, _ = self._material(parent, spec)
                if (review_sha256 != digest(data) or time.monotonic() >= self._previews.get(review_sha256, -1)):
                    raise ValueError('Reviewer preview changed or expired. Review the exact selection and route again.')
                self._capacity(parent_id)

                def still_authorized():
                    check()
                    self._authorized(writing=True)

                self._authorized(writing=True)
                declare(owner, data, still_authorized)
                self._previews.pop(review_sha256, None)
                self._prepare(data, check)
                return dict(self.inspect(parent_id, wid), decision='created', duplicate_suppressed=False)
            finally:
                self._creating = False

    def _prepare(self, data, check):
        owner = self.owner
        child, wid, parent, spec = data['child_id'], data['worker_id'], data['parent_id'], data['spec']

        def current():
            check()
            self._authorized(writing=True)
            worker = self._get(parent, wid)
            _check_lifetime(worker)
            _require(not (worker['steps'].keys() - {'declare'}) and worker['artifact']['material'] == data,
                     'The reviewer is no longer in its declared preparation stage.')

        current()
        created = self._call(child, 'create', current, owner.create, spec['title'],
                             request_id=child_request(wid), check=current)
        _require(created['decision'] == 'created' and created['chat']['chat_id'] == child)
        current()
        history = self._call(child, 'init_history', current, owner.open_history, child)
        before = history.context()
        _require(before['revision'] == 0)
        saved = self._call(child, 'context', current, history.save_context, data['config'],
                           expected_version=before['version'], request_id=context_request(wid), check=current)
        _require(not saved['receipt']['duplicate'])
        current()
        plan = owner.settings.plan(child, **child_defaults(data))
        _require(plan.sha256 == data['child_plan_sha256'])
        channel = self._call(child, 'init_queue', current, owner.open_inputs, child)
        result = self._call(child, 'enqueue', current, channel.enqueue, spec['objective'],
                            identity=input_identity(wid), plan=plan, context=saved['context']['reference'],
                            reader_policy=data['reader_task']['policy'], check=current)
        _require(result['queued_now'] and result['receipt']['entry_id'] == data['entry_id'])
        current()
        worker = self._get(parent, wid)
        proof = _setup_proof(owner, worker)
        _require(proof, 'Reviewer input was not confirmed.')
        _check_lifetime(worker)
        _link(owner, worker, 'ready', proof['evidence'])

    def inspect(self, parent_id, worker_id):
        with self.owner._lock:
            w = self._get(parent_id, worker_id)
            proof = _setup_proof(self.owner, w)
            return lifecycle(_view(w, proof), self, w, proof)

    def list(self, parent_id, *, offset=0, limit=10):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError('Use a nonnegative offset and between 1 and 20 reviewers.')
        with self.owner._lock:
            self._parent(parent_id)
            ids = [wid for wid, w in self.owner._workers.items() if w['parent_id'] == parent_id][::-1]
            entries = [self.inspect(parent_id, wid) for wid in ids[offset:offset+limit]]
            return dict(parent_id=parent_id, total=len(ids), offset=offset,
                        omitted_after=max(0, len(ids)-offset-limit), entries=entries, read_only=True)

    def reconcile(self, parent_id, worker_id, version, *, check=lambda: None):
        """Fill a proven relationship gap only. Never create, save, enqueue or dispatch."""
        with self.owner._lock:
            check()
            self._authorized(writing=True)
            self._idle()
            worker = self._get(parent_id, worker_id)
            proof = _setup_proof(self.owner, worker)
            before = _view(worker, proof)
            if version != before['version'] or 'close' in worker['steps']:
                raise ValueError('Reviewer changed or closed. Inspect its current receipts.')
            if not proof:
                raise ValueError('Preparation is unconfirmed. Missing steps cannot be replayed.')
            if not receipt(worker, 'ready'):
                _link(self.owner, worker, 'ready', proof['evidence'], recover=True)
            elif not receipt(worker, 'result'):
                evidence = result_evidence(worker, proof)
                if evidence:
                    _link(self.owner, worker, 'result', evidence, recover=True)
            return self.inspect(parent_id, worker_id)

    @staticmethod
    def remaining(worker):
        return _check_lifetime(worker)

    def draining(self, worker_id=None):
        """A cancelled token can still own transport. Never attribute a successor's I/O to it."""
        if not self._drain:
            return False
        wid, token = self._drain
        if not self.runtime.MODEL_IO.owns(token):
            self._drain = None
            return False
        return worker_id is None or worker_id == wid

    def _idle(self):
        if self.active is not None or self._creating or self.draining():
            raise ValueError('A temporary reviewer is active or draining. Inspect its state before continuing.')

    def _selected(self, parent_id, worker_id, version):
        worker = self._get(parent_id, worker_id)
        proof = _setup_proof(self.owner, worker)
        view = lifecycle(_view(worker, proof), self, worker, proof)
        if version != view['version']:
            raise ValueError('This reviewer or its input changed. Inspect the current version.')
        return worker, proof, view

    def reserve_dispatch(self, run, binding):
        """Called under the catalog lock by the exact reader claim. No second attempt."""
        self._authorized(writing=True)
        worker, proof, view = self._selected(run.parent_id, run.worker_id, run.version)
        _require(self.active is run and view['setup_linked'] and proof and not view['dispatch_reserved']
                 and 'close' not in worker['steps'] and view['input_phase'] == 'queued'
                 and view['input_version'] == run.input_version and not proof['state']['inputs'])
        self.remaining(worker)
        _link(self.owner, worker, 'dispatch', dict(binding=binding, queued_version=run.input_version))

    def run(self, parent_id, worker_id, version, *, timeout=60, check=lambda: None):
        """Execute one explicit reader. Never infer success from a transport packet."""
        with self.owner._lock:
            check()
            self._authorized(writing=True)
            self._idle()
            worker, _, view = self._selected(parent_id, worker_id, version)
            if not view['can_run']:
                raise ValueError('Only a queued, unclaimed, eligible reviewer can run. Inspect its current state.')
            run = self.active = ReviewerRun(self, worker, view, check)
        failure = None
        try:
            run.perform(timeout)
        except Exception as exc:
            # A busy or rejected preflight did not spend a dispatch. Keep its normal refusal.
            with self.owner._lock:
                if 'dispatch' not in self._get(parent_id, worker_id)['steps']:
                    raise
            failure = type(exc).__name__
        finally:
            with self.owner._lock:
                if run.binding is not None and run.token.event.is_set() and self.runtime.MODEL_IO.owns(run.token):
                    self._drain = (worker_id, run.token)
                self.active = None
        with self.owner._lock:
            check()
            worker = self._get(parent_id, worker_id)
            proof = _setup_proof(self.owner, worker)
            evidence = result_evidence(worker, proof)
            if evidence and not receipt(worker, 'result'):
                try:
                    _link(self.owner, worker, 'result', evidence)
                except (OSError, ChatCatalogBlocked) as exc:
                    # Losing this link is a visible repairable gap, never a reason to run again.
                    failure = type(exc).__name__
            result = self.inspect(parent_id, worker_id)
            return dict(result, decision='accepted' if result['result_reference'] else 'rejected',
                        failure_type=failure)

    def stop(self, parent_id, worker_id, version, *, check=lambda: None):
        """Stop only the exact active token or cancel the exact retained queued input."""
        with self.owner._lock:
            check()
            self._authorized()
            active = self.active
            if active:
                if (active.parent_id, active.worker_id, active.version) != (parent_id, worker_id, version):
                    raise ValueError('The selected reviewer does not own this active run.')
                cancelled = self.runtime.MODEL_WORK.cancel_if_current(active.token, 'Operator stopped the temporary reviewer.')
                return dict(worker_id=worker_id, parent_id=parent_id, status='stop_requested',
                            cancellation_sent=cancelled, remote_cancellation_confirmed=False,
                            replay_attempted=False, parent_injection=False)
            worker, proof, view = self._selected(parent_id, worker_id, version)
            if not view['can_stop'] or not proof:
                raise ValueError('No queued, held or active input belongs to this selection.')
            self._call(worker['child_id'], 'cancel', check, proof['channel']._act, view['entry_id'],
                       proof['version'], retry=False, allow_uncertain=False)
            return self.inspect(parent_id, worker_id)

    def requeue(self, parent_id, worker_id, version, *, check=lambda: None):
        """Only an interrupted queue with no claim, submission or history may be requeued."""
        with self.owner._lock:
            check()
            self._authorized(writing=True)
            self._idle()
            worker, proof, view = self._selected(parent_id, worker_id, version)
            if (not view['can_requeue'] or proof['row']['request_started'] or proof['row']['turn_id']
                    or proof['row']['sequence'] or proof['state']['inputs']):
                raise ValueError('Only never-claimed held work can be requeued. A spent attempt cannot be retried.')
            def current():
                check()
                self.remaining(worker)
            self._call(worker['child_id'], 'requeue', current, proof['channel']._act, view['entry_id'],
                       proof['version'], retry=True, allow_uncertain=False)
            return self.inspect(parent_id, worker_id)

    def close(self, parent_id, worker_id, version, *, check=lambda: None):
        """Close eligibility while retaining all child and catalog duplicate evidence."""
        with self.owner._lock:
            check()
            self._idle()
            worker, proof, view = self._selected(parent_id, worker_id, version)
            if view['status'] == 'closed':
                return view
            if not view['can_close']:
                raise ValueError('Stop and drain the reviewer or sync its verified receipts before closing.')
            if not proof and os.path.lexists(self.owner.root / worker['child_id'] / 'queue' / 'chat-input-recovery.json'):
                raise ChatCatalogBlocked('Unverified input evidence exists. Preserve and inspect the child.')
            evidence = dict(state=view['status'], input_sha256=proof['evidence']['input_sha256'] if proof else None,
                            attempt=view['attempt'] or 0)
            _link(self.owner, worker, 'close', evidence, recover=True)
            return self.inspect(parent_id, worker_id)

    def read_result(self, parent_id, worker_id, version, *, offset=0, limit=2048):
        """Return only a bounded excerpt of a linked final. No parent history append."""
        with self.owner._lock:
            _, proof, view = self._selected(parent_id, worker_id, version)
            ref = view['result_reference']
            if not ref:
                raise ValueError('No verified linked answer. Inspect the child or sync a proven result.')
            excerpt = proof['history'].read_excerpt(**ref['final'], offset=offset, limit=limit)
            return dict(excerpt, worker_id=worker_id, result_reference=ref, version=version,
                        parent_id=parent_id, parent_injection=False, read_only=True)
