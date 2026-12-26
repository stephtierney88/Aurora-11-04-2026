"""Opt-in coordinator admission for fixed offline workers; no new execution route.

Inject ONE coordinator-owned MutationAdmissionJournal. This adapter neither opens
its own journal nor promises cross-process ownership, task restoration or replay.
Direct legacy lab calls remain available. All coordinated request IDs share one
namespace: reusing an ID for another agent/task/environment is a conflict.
"""
from copy import deepcopy
import json
import re
import threading

from aurora_control_plane import MutationAdmissionJournal, build_mutation_decision_receipt
from aurora_environment_worker import EnvironmentWorkerClient, WorkerQueueRejected
from aurora_environment_lab import utc_now

CLIENT_ID = 'aurora-worker-coordinator-v1'
IDENTITY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}\Z')


def identifier(value, field):
    if not isinstance(value, str) or not IDENTITY.fullmatch(value):
        raise ValueError(field+' requires an exact 1..100 character identifier; no normalization.')
    return value


def freeze_request(request, agent_id, task_id):
    """Freeze bounded JSON and correlation before admission, preserving target/frame."""
    identifier(agent_id, 'agent_id'); identifier(task_id, 'task_id')
    if not isinstance(request, dict):
        raise ValueError('Worker request must be an object')
    wire = json.dumps(request, sort_keys=True, ensure_ascii=True, allow_nan=False)
    if len(wire) > 8192:
        raise ValueError('Request exceeds pipe bound')
    frozen = json.loads(wire)
    identifier(frozen.get('request_id'), 'request_id')
    for field in ('environment_id', 'epoch'):
        identifier(frozen.get(field), field)
    if frozen.get('op') not in {'watch','take_control','release','act','stop'}:
        raise ValueError('Unsupported worker operation')
    correlation = dict(agent_id=agent_id, task_id=task_id,
                       environment_id=frozen['environment_id'], epoch=frozen['epoch'],
                       worker_request_id=frozen['request_id'], operation=frozen['op'],
                       requested_observation=observation_identity(frozen))
    command = json.dumps(dict(schema='aurora_worker_request_v1', correlation=correlation,
                              request=frozen), sort_keys=True, ensure_ascii=True, allow_nan=False)
    return frozen, correlation, command


def observation_identity(state):
    """No pixels, text or arbitrary worker fields in the durable coordinator receipt."""
    allowed=('environment_id','epoch','frame_id','lease','owner','stopped','counter',
             'target_id','observed_at','image_sha256','image_bytes')
    return {key:state[key] for key in allowed if key in state and
            (type(state[key]) in (bool, int) or
             isinstance(state[key], str) and len(state[key]) <= 160)}


class WorkerCoordinator:
    """One injected authority shared across workers; never locks across worker I/O."""
    def __init__(self, journal):
        if not isinstance(journal, MutationAdmissionJournal):
            raise TypeError('Inject the existing coordinator-owned MutationAdmissionJournal.')
        self.journal = journal
        self._guard = threading.RLock()
        self.faulted = False

    def _reserve(self, request, correlation, command):
        with self._guard:
            if self.faulted:
                raise RuntimeError('Coordinator storage is faulted; inspect/reopen its authority. No dispatch.')
            try:
                return deepcopy(self.journal.reserve(command, client_id=CLIENT_ID,
                    request_id=request['request_id'], message_id=correlation['task_id'],
                    command_name='WORKER_'+request['op'].upper(),
                    reason='worker_correlation:'+json.dumps(correlation,sort_keys=True)))
            except Exception as error:
                # A write may have reached disk before fsync/ack failed. Block the
                # owner instead of retrying into an uncertain storage tail.
                self.faulted = True
                raise RuntimeError('Worker admission storage failed; this call was not dispatched. Inspect/reopen authority.') from error

    def _record(self, receipt):
        with self._guard:
            if self.faulted:
                return False
            try:
                if not self.journal.record_terminal(deepcopy(receipt)):
                    raise RuntimeError('Terminal receipt was not accepted')
                return True
            except Exception:
                self.faulted = True
                return False

    def submit(self, worker, request, *, agent_id, task_id):
        """Reserve once, dispatch once, retain minimal correlated evidence; no retries."""
        if not isinstance(worker, EnvironmentWorkerClient):
            raise TypeError('Only the fixed offline EnvironmentWorkerClient is supported.')
        frozen, correlation, command = freeze_request(request, agent_id, task_id)
        decision = self._reserve(frozen, correlation, command)
        if decision['decision'] != 'admitted':
            receipt = build_mutation_decision_receipt(decision, command='WORKER_'+frozen['op'].upper(),
                source='worker_coordinator', message_id=task_id)
            # The generic builder intentionally copies only runtime result fields.
            # Expose the coordinator's bounded prior evidence separately, detached.
            receipt.update(correlation=correlation, current_dispatch=False,
                           observation_is_historical=True, recorded_at=utc_now(), is_user=False)
            if decision['decision']=='duplicate_terminal':
                receipt['prior_worker_evidence'] = deepcopy(decision['terminal_receipt'].get('worker_evidence',{}))
            return deepcopy(receipt)

        receipt = dict(receipt_schema_version='aurora_worker_receipt_v1',
            receipt_id='worker-receipt-'+decision['admission_id'], request_id=frozen['request_id'],
            client_id=CLIENT_ID, message_id=task_id, source='worker_coordinator',
            mutation_admission_id=decision['admission_id'], command_digest=decision['command_digest'],
            correlation=correlation, recorded_at=utc_now(), duplicate_suppressed=False,
            replay_attempted=False, replayed=False, terminal=False,
            status='uncertain', delivery_status='uncertain',
            worker_evidence=dict(correlation=correlation, outcome='unknown', dispatch='unknown'))
        try:
            result = worker.submit(frozen)
        except WorkerQueueRejected as error:
            # Only the newly admitted attempt can publish this no-dispatch fact.
            receipt.update(status='not_dispatched', delivery_status='not_dispatched', terminal=True)
            receipt['worker_evidence'].update(outcome='not_dispatched', dispatch='not_sent',
                reason=error.receipt['reason'], scope='this_submission_only')
        except Exception as error:
            # Closed/cancelled/write/ack errors lack an exact pre-send boundary.
            # Leave the durable admission unresolved, never guess or replay.
            receipt['worker_evidence']['error_type']=type(error).__name__
            return deepcopy(receipt)
        else:
            result = result if isinstance(result, dict) else {}
            state=result.get('state')
            status=result.get('status')
            valid=(isinstance(state, dict) and isinstance(status, str) and
                   result.get('request_id')==frozen['request_id'] and
                   state.get('environment_id')==frozen['environment_id'] and
                   state.get('epoch')==frozen['epoch'] and
                   status in {'applied','observed','rejected','failed_uncertain'})
            if not valid:
                receipt['worker_evidence']['error_type']='UncorrelatedWorkerEvidence'
                return deepcopy(receipt)
            receipt['worker_evidence'].update(outcome=status, dispatch='acknowledged',
                reason=result.get('reason') if isinstance(result.get('reason'), str)
                    and re.fullmatch(r'[a-z_]{1,100}', result['reason']) else 'unspecified',
                worker_duplicate=bool(result.get('duplicate')),
                state=observation_identity(state))
            if isinstance(result.get('before'),dict):
                receipt['worker_evidence']['before']=observation_identity(result['before'])
            if status=='failed_uncertain':
                return deepcopy(receipt)
            receipt.update(status='historical_worker_result' if result.get('duplicate') else status,
                delivery_status='completed', terminal=True,
                observation_is_historical=bool(result.get('duplicate')))

        if not self._record(receipt):
            # Observed effects remain useful evidence, but durable completion is
            # not established. A restart must inspect the shared journal first.
            receipt.update(status='uncertain', terminal=False, delivery_status='recording_uncertain',
                           recording_error='terminal_not_confirmed', coordinator_faulted=True)
        return deepcopy(receipt)
