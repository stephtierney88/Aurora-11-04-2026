"""Bridge the managed reviewer to the existing sequential reader, without a new dispatcher."""
from copy import deepcopy
import time

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_reader_lifecycle import task_turn_id
from aurora_chat_reader_policy import reader_attempt
from aurora_chat_reader_runtime import run_reader_input
from aurora_chat_settings import digest
from aurora_chat_worker_records import _require, receipt
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled


def _reference(event):
    return dict(event_id=event['event_id'], event_hash=event['event_hash'])


def result_evidence(worker, proof):
    """Only an exact recorded attempt, responded recovery and accepted final can link."""
    admitted = receipt(worker, 'dispatch')
    if not admitted or not proof:
        return None
    binding = admitted['evidence']['binding']
    row = proof['row']
    scope = proof['channel'].scope
    expected = reader_attempt(scope, proof['value'], row, binding['owner_epoch'])
    _require(canonical(expected) == canonical(binding), 'The recorded reviewer attempt differs from the child.')
    life = proof['state'].get('reader_lifecycle', {}).get((binding['task_id'], binding['attempt']))
    if not life or not life['terminal'] or not life['final']:
        return None
    terminal, final = life['terminal'], life['final']
    payload = terminal['payload']
    if (payload['outcome'] != 'accepted' or row['phase'] != 'responded' or not row['request_started']
            or row['turn_id'] != task_turn_id(binding) or row['sequence'] != payload['sequence']
            or canonical(life['binding']) != canonical(binding)
            or payload['final_reference'] != _reference(final)):
        return None
    text = final['payload']['answer']
    return dict(binding_sha256=digest(binding), final=_reference(final), terminal=_reference(terminal),
                answer_sha256=digest(text), answer_chars=len(text))


def lifecycle(view, service, worker, proof):
    """Derive visible state from the owners. A link by itself is never sufficient."""
    wid = worker['worker_id']
    active = service.active if service.active and service.active.worker_id == wid else None
    reserved = 'dispatch' in worker['steps']
    phase = view['input_phase']
    link = receipt(worker, 'result')
    proven = result_evidence(worker, proof)
    if link:
        _require(proven and canonical(link['evidence']) == canonical(proven),
                 'Reviewer result does not match the accepted original and recovery receipt.')
        binding = receipt(worker, 'dispatch')['evidence']['binding']
        view['result_reference'] = dict(catalog_id=binding['scope']['catalog_id'], child_id=worker['child_id'],
            task_id=binding['task_id'], entry_id=binding['entry_id'], attempt=binding['attempt'],
            final=proven['final'], terminal=proven['terminal'], answer_sha256=proven['answer_sha256'],
            answer_chars=proven['answer_chars'])
    draining = service.draining(wid)
    if receipt(worker, 'close'):
        status = 'closed'
    elif active:
        status = 'stop_requested' if active.token.event.is_set() else 'running'
    elif draining:
        status = 'draining'
    elif link:
        status = 'accepted_result'
    elif proven:
        status = 'result_unlinked'
    elif not view['setup_linked']:
        status = 'preparation_unconfirmed'
    elif phase in ('cancelled', 'failed', 'not_sent'):
        status = 'cancelled' if phase == 'cancelled' else 'failed'
    elif reserved or phase not in ('queued','held') or proof['state']['inputs']:
        status = 'uncertain'
    else:
        status = view['status']
    can_stop = phase in ('queued','held') and not link
    can_sync = bool((not view['setup_linked'] and proof) or (proven and not link))
    closing = 'close' in worker['steps']
    return dict(view, status=status, dispatch_reserved=reserved, draining=draining,
        stop_version=active.version if active else view['version'],
        can_run=status == 'queued' and not closing, can_requeue=status == 'held' and not closing,
        can_stop=bool((can_stop or active) and not closing), can_sync=bool(can_sync and not closing),
        can_close=bool(not (can_stop or active or draining or can_sync or receipt(worker,'close'))),
        remote_cancellation_confirmed=False, usage=deepcopy(service.usage.get(wid, 'unknown')))


class ReviewerRun:
    """One live attempt. The runtime owns cancellation, slot, transport and reader budgets."""
    def __init__(self, service, worker, view, check):
        self.service = service
        self.runtime = service.runtime
        self.worker_id = worker['worker_id']
        self.parent_id = worker['parent_id']
        self.child_id = worker['child_id']
        self.entry_id = view['entry_id']
        self.version = view['version']
        self.input_version = view['input_version']
        self.token = self.runtime.MODEL_WORK.current()
        self._command_check = check
        self._worker = worker
        self.deadline = time.monotonic() + service.remaining(worker)
        self.binding = None
        self._totals = []

    def bind(self, runtime, chat_id, entry_id, version):
        if (runtime is not self.runtime or self.binding is not None or
                (chat_id, entry_id, version) != (self.child_id, self.entry_id, self.input_version)):
            raise ChatCatalogBlocked('Wrong or already spent reviewer attempt.')
        self.check()

    def check(self):
        self.token.check()
        self._command_check()
        if self.service.active is not self or time.monotonic() >= self.deadline:
            raise WorkCancelled('Reviewer lifetime ended. No late acceptance.')
        self.service.remaining(self._worker)

    def owns(self, history, binding):
        return (self.binding is not None and history.chat_id == self.child_id
                and history.catalog is self.service.owner
                and (binding is None or canonical(self.binding) == canonical(binding)))

    def claim(self, channel, binding, token):
        """Only spend the single dispatch privilege after reader preflight and FIFO checks."""
        def reserve():
            self.check()
            _require(token is self.token and self.binding is None and channel.catalog is self.service.owner
                     and channel.chat_id == self.child_id and binding['entry_id'] == self.entry_id)
            self.service.reserve_dispatch(self, binding)
            self.binding = deepcopy(binding)
            self.check()

        return self.service._call(self.child_id, 'claim', reserve, channel.claim, self.entry_id,
                                  self.input_version, reader_binding=binding)

    def observe_usage(self, usage):
        tokens = usage.get('total_tokens') if type(usage) is dict else None
        self._totals.append(tokens if type(tokens) is int and 0 <= tokens <= 2**53-1 else None)

    def perform(self, timeout):
        run_reader_input(self.runtime, self.service.owner, self.child_id, self.entry_id, self.input_version,
                         timeout=timeout, _review=self)
        if self._totals and None not in self._totals:
            self.service.usage[self.worker_id] = dict(total_tokens=sum(self._totals),
                source='provider_reported', scope='session_only')
