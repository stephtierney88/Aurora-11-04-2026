"""Explicit historical receipt adoption; no inference wake or command replay.

Only a trusted controller can bind live task/readback objects. One shared storage
owner holds the gate and admission journal. Durable target reservations survive
restart; staged request data does not automatically return after restart.
"""
from copy import deepcopy
import hashlib
import json
import uuid

from aurora_readback_recovery import _canonical, _identity, preview_readback_recovery
from aurora_readback_store import (ADOPTION_OPERATION_CLIENT, ADOPTION_TARGET_CLIENT,
    MAX_ADOPTIONS, _journal_check)
from aurora_task_continuation import CommandReadbacks, TaskContinuation


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def validate_recovered_row(row):
    """Reject broadened or corrupt payloads at the in-memory publication boundary."""
    row = json.loads(_canonical(row))
    if (row.get('record_kind') != 'recovered_receipt' or row.get('phase') != 'adopted'
            or row.get('included_request_id') != '' or not isinstance(row.get('recovery'), dict)):
        raise ValueError('Invalid recovered readback envelope.')
    recovery = row['recovery']
    if (recovery.get('delivery_now') != 'unknown' or recovery.get('acknowledged_unknown_delivery') is not True
            or recovery.get('actions_replayed') is not False
            or row['record_id'] != 'readback-recovery-' + recovery.get('target_key','')
            or row['command_batch_id'] != 'recovery-' + recovery.get('target_key','')):
        raise ValueError('Invalid recovery lineage or acknowledgement.')
    # Reuse the established exact receipt integrity contract. This copy is used
    # only for validation; the published phase remains non-waking "adopted".
    original = dict(row, phase='pending')
    snapshot = dict(scope='bounded_session_receipts', records=[original], retained=1,
        evicted_pending_total=0, max_records=1, record_char_limit=2*1024*1024, request_char_limit=2*1024*1024)
    view = preview_readback_recovery(snapshot, source_id='adoption-validator', task_id=row['task_id'],
        record_ids=[row['record_id']]).view()
    if not view['records'][0]['candidate_for_review']:
        raise ValueError('Recovered receipt is incomplete or inconsistent.')
    return row


class BoundReadbackTarget:
    """One explicitly selected current task, session and queue, never a saved task."""
    def __init__(self, service, readbacks, task, session_id, task_id):
        self._service, self._readbacks, self._task = service, readbacks, task
        self._session_id, self._task_id = session_id, task_id
        self._nonce = uuid.uuid4().hex


class ReadbackAdoptions:
    def __init__(self, owner):
        self._owner = owner

    def bind_target(self, readbacks, task, *, session_id, task_id, scope):
        with self._owner._lock:
            self._owner._available()
            if (type(readbacks) is not CommandReadbacks or type(task) is not TaskContinuation
                    or scope != self._owner._scope):
                raise ValueError('Select matching controller scope and live task/readback authorities.')
            _identity(session_id)
            with task.readback_adoption_guard(task_id):
                return BoundReadbackTarget(self, readbacks, task, session_id, task_id)

    def _plan(self, target, artifact_id, artifact_sha256, acknowledge_delivery_unknown):
        if type(target) is not BoundReadbackTarget or target._service is not self:
            raise ValueError('Foreign or replaced recovery target binding.')
        if type(acknowledge_delivery_unknown) is not bool:
            raise ValueError('Delivery acknowledgement must be Boolean.')
        artifact = self._owner.read(artifact_id, expected_sha256=artifact_sha256)
        origin = artifact['provenance']
        if target._task_id == origin['task_id']:
            raise ValueError('Select a different current task; do not resume the original task.')
        with target._task.readback_adoption_guard(target._task_id) as task_state:
            capacity = target._readbacks.recovery_capacity()
        target_identity = dict(self._owner._scope, runtime_session_id=target._session_id, task_id=target._task_id)
        target_key = _digest(dict(artifact_id=artifact_id, target=target_identity))
        intent = dict(artifact_id=artifact_id, artifact_sha256=artifact_sha256, target=target_identity,
            acknowledge_delivery_unknown=acknowledge_delivery_unknown)
        row = deepcopy(artifact['record'])
        if row.get('record_kind') == 'recovered_receipt':
            raise ValueError('Chained recovery copies are not supported; select original evidence.')
        row.update(record_id='readback-recovery-'+target_key, command_batch_id='recovery-'+target_key,
            task_id=target._task_id, phase='adopted', included_request_id='', record_kind='recovered_receipt',
            recovery=dict(target_key=target_key, artifact_id=artifact_id, artifact_sha256=artifact_sha256,
                origin=origin, source_store_id=artifact['store_id'], source_recorded_at=artifact['recorded_at'],
                source_command_batch_id=artifact['record']['command_batch_id'],
                recorded_delivery_phase=artifact['record']['phase'], delivery_now='unknown',
                acknowledged_unknown_delivery=True, actions_replayed=False))
        row = validate_recovered_row(row)
        prepared_chars = len(json.dumps(dict(row, phase='prepared', included_request_id='x'*160), ensure_ascii=True))
        fits = (capacity['retained'] < capacity['max_records'] and row['payload_chars'] <= capacity['record_chars']
            and prepared_chars <= capacity['request_chars'])
        version = 'rba1:' + _digest(dict(intent=intent, binding=target._nonce,
            task_version=task_state['version'], capacity_version=capacity['version']))
        return dict(intent=intent, row=row, target_key=target_key, version=version,
            task_version=task_state['version'], capacity_version=capacity['version'], fits=fits,
            prepared_row_chars=prepared_chars)

    def preview(self, target, *, artifact_id, artifact_sha256, acknowledge_delivery_unknown=False):
        with self._owner._lock:
            self._owner._available()
            plan = self._plan(target, artifact_id, artifact_sha256, acknowledge_delivery_unknown)
            return dict(version=plan['version'], target_key=plan['target_key'], target=plan['intent']['target'],
                artifact_id=artifact_id, artifact_sha256=artifact_sha256,
                recorded_delivery_phase=plan['row']['recovery']['recorded_delivery_phase'],
                delivery_now='unknown', acknowledgement_required=True,
                acknowledged=acknowledge_delivery_unknown, fits=plan['fits'],
                payload_chars=plan['row']['payload_chars'], prepared_row_chars=plan['prepared_row_chars'],
                estimated_tokens=None, token_accounting='At actual request construction; preview is character bounds only.',
                context_included=False, actions_replayed=False, inference_started=False)

    def adopt(self, target, *, operation_id, artifact_id, artifact_sha256,
              expected_version, acknowledge_delivery_unknown=False, check=lambda: None):
        """Reserve operation + content/target before staging; never retry uncertainty."""
        owner = self._owner
        with owner._lock:
            owner._available()
            _identity(operation_id)
            check(); owner._available()
            plan = self._plan(target, artifact_id, artifact_sha256, acknowledge_delivery_unknown)
            if plan['version'] != expected_version:
                raise ValueError('Stale adoption preview; inspect source and current target again.')
            if not acknowledge_delivery_unknown:
                raise ValueError('Acknowledge unknown current delivery before deliberate reuse.')
            operation_key = _digest(dict(operation_id=operation_id))
            target_key = plan['target_key']
            journal = owner._journal
            prior_operation = journal.inspect_entry(client_id=ADOPTION_OPERATION_CLIENT, request_id=operation_key)
            prior_target = journal.inspect_entry(client_id=ADOPTION_TARGET_CLIENT, request_id=target_key)
            if not prior_target and not plan['fits']:
                raise ValueError('Recovered data exceeds current readback bounds; nothing admitted or evicted.')
            counts = _journal_check(owner.root, allow_adoption=True)
            for client, prior in ((ADOPTION_OPERATION_CLIENT, prior_operation), (ADOPTION_TARGET_CLIENT, prior_target)):
                if not prior and counts.get(client, 0) >= MAX_ADOPTIONS:
                    raise ValueError('Adoption admission capacity reached; preserve duplicate evidence.')
            command = _canonical(plan['intent']).decode('ascii')
            def reserve(client, key):
                return journal.reserve(command, client_id=client, request_id=key,
                    message_id=target._task_id, command_name='ADOPT_READBACK')
            def receipt(decision, status, **fields):
                return dict(client_id=decision['client_id'], request_id=decision['request_id'],
                    message_id=target._task_id, mutation_admission_id=decision['admission_id'],
                    command_digest=decision['command_digest'], terminal=True, status=status,
                    target_key=target_key, artifact_id=artifact_id, artifact_sha256=artifact_sha256,
                    record_id=plan['row']['record_id'], context_included=False, actions_replayed=False,
                    inference_started=False, model_consumption='unknown', **fields)
            try:
                decision = reserve(ADOPTION_OPERATION_CLIENT, operation_key)
                if decision['decision'] != 'admitted':
                    return dict(status=decision['decision'], duplicate_suppressed=True,
                        historical_receipt=deepcopy(decision.get('terminal_receipt')),
                        newly_staged=False, delivery_restored=False, context_included=False)
                check(); owner._available()
                claim = reserve(ADOPTION_TARGET_CLIENT, target_key)
                if claim['decision'] != 'admitted':
                    status = 'duplicate_target' if claim['decision']=='duplicate_terminal' else 'target_uncertain'
                    result = receipt(decision, status, newly_staged=False, target_decision=claim['decision'])
                else:
                    check(); owner._available()
                    # All disk reads precede the short task/queue critical section.
                    owner.read(artifact_id, expected_sha256=artifact_sha256)
                    with target._task.readback_adoption_guard(target._task_id, expected_version=plan['task_version']):
                        target._readbacks.stage_recovered(plan['row'], expected_capacity_version=plan['capacity_version'])
                    check(); owner._available()
                    target_receipt = receipt(claim, 'adopted', newly_staged=True)
                    if not journal.record_terminal(target_receipt):
                        raise RuntimeError('Target publication acknowledgement failed.')
                    result = receipt(decision, 'adopted', newly_staged=True)
                if not journal.record_terminal(result):
                    raise RuntimeError('Adoption operation acknowledgement failed.')
                if result['newly_staged']:
                    check(); owner._available()
                    with target._task.readback_adoption_guard(target._task_id, expected_version=plan['task_version']):
                        target._readbacks.activate_recovered(plan['row']['record_id'])
                    result['available_for_next_request'] = True
                return deepcopy(result)
            except Exception as error:
                owner._faulted = True
                return dict(status='adoption_uncertain', terminal=False, target_key=target_key,
                    error_type=type(error).__name__, newly_staged=None,
                    context_included=False, actions_replayed=False, inference_started=False)
