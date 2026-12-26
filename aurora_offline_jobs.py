"""Bounded explicit jobs on fresh fixed synthetic workers; never restore/replay.

The shared worker admission remains the action authority. Job descriptions are
data, not Python, prompts, imported permissions or executable reference handles.
"""
from copy import deepcopy
import hashlib
import json
import math
import threading
import time

from aurora_agent_binding import OfflineAgentTeam, BindingRejected
from aurora_agent_manifest import parse_agent_manifest, _unique_object
from aurora_environment_lab import utc_now
from aurora_execution_history import canonical
from aurora_worker_admission import identifier

SCHEMA = 'aurora.offline-job.v1'
MAX_JOB_BYTES = 16384
RECEIPT_RESERVATION = 8192


def _text(value, field, limit, *, empty=False):
    if not isinstance(value,str) or not (0 if empty else 1)<=len(value)<=limit:
        raise ValueError(field+' has invalid text length.')
    value.encode('utf-8')


def parse_offline_job(raw):
    """Strict bounded metadata and fixed operations; no file/tool/model access."""
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_JOB_BYTES:
        raise ValueError('Job must be UTF-8 JSON bytes, at most 16 KiB.')
    value=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_unique_object)
    fields={'schema','job_id','sender_id','agent_id','project_id','objective','references','steps','limits'}
    if type(value) is not dict or value.keys()!=fields or value['schema']!=SCHEMA:
        raise ValueError('Unknown job schema or fields.')
    for field in ('job_id','sender_id','agent_id','project_id'):identifier(value[field],field)
    _text(value['objective'],'objective',2000)
    refs=value['references']
    if type(refs) is not list or len(refs)>8:raise ValueError('At most eight reference cards.')
    for ref in refs:
        if type(ref) is not dict or ref.keys()!={'handle','revision','description'}:
            raise ValueError('References require handle, revision and description.')
        for key,limit in [('handle',512),('revision',128),('description',240)]:_text(ref[key],key,limit)
    steps=value['steps']
    if type(steps) is not list or not 1<=len(steps)<=16:raise ValueError('Supply 1..16 fixed steps.')
    for step in steps:
        if type(step) is not dict:raise ValueError('Steps must be objects.')
        if step=={'op':'watch'} or step=={'op':'increment'}:continue
        if step.keys()=={'op','text'} and step['op']=='set_text':
            _text(step['text'],'text',240,empty=True);continue
        raise ValueError('Only watch, increment and set_text are supported; no control/execute escape.')
    limits=value['limits']
    if type(limits) is not dict or limits.keys()!={'max_steps','timeout_seconds','max_receipt_bytes'}:
        raise ValueError('Declare step, time and receipt-byte limits.')
    for key,low,high in [('max_steps',1,16),('max_receipt_bytes',RECEIPT_RESERVATION,262144)]:
        if type(limits[key]) is not int or not low<=limits[key]<=high:raise ValueError('Invalid '+key)
    seconds=limits['timeout_seconds']
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0.05<=seconds<=120:
        raise ValueError('timeout_seconds must be finite, from 0.05 to 120.')
    return value


def job_request_id(job, index):
    """Stable across bindings/restarts: old IDs conflict instead of replaying."""
    return 'job-'+hashlib.sha256(canonical([job['sender_id'],job['job_id'],index])).hexdigest()


class OfflineJob:
    """One explicit in-memory job; caller owns run thread, team owns action ledger.

    Every run starts a dedicated binding and closes only that binding. An object
    can run once. Re-created job IDs still encounter the durable action authority.
    Cancellation cooperates during startup and aborts the owned channel thereafter.
    """
    def __init__(self, team, raw_manifest, raw_job):
        if not isinstance(team,OfflineAgentTeam):raise TypeError('Use the existing OfflineAgentTeam.')
        job=parse_offline_job(raw_job);manifest=parse_agent_manifest(raw_manifest)
        if any(job[key]!=manifest[key] for key in ('agent_id','project_id')):
            raise ValueError('Job agent/project must match the selected manifest.')
        if manifest['billing']!={'provider':'none','route':'offline','credential_ref':None} or manifest['shared_resources']:
            raise ValueError('Offline job requires explicit offline routing and no shared resources.')
        self._team=team;self._manifest=canonical(manifest);self._job=deepcopy(job)
        self._lock=threading.RLock();self._cancel=threading.Event();self._session=None;self._timer=None
        self._run_started=False;self._running=False;self._stop_reason=None
        self._result=dict(schema='aurora.offline-job-result.v1',job=deepcopy(job),job_sha256=hashlib.sha256(canonical(job)).hexdigest(),
            manifest_sha256=hashlib.sha256(self._manifest).hexdigest(),references_verified=False,
            status='queued',phase='queued',terminal=False,queued_at=utc_now(),started_at=None,finished_at=None,
            binding=None,attempted_steps=0,completed_steps=0,receipt_bytes=0,receipts=[],
            reason=None,cancel_requested=False,stop_reason=None,cleanup_complete=True,cleanup_error=None,
            no_automatic_replay=True,scope='fixed offline worker; references/objective are metadata only')

    def summary(self):
        with self._lock:return deepcopy(self._result)

    def _update(self, **values):
        with self._lock:self._result.update(values)

    def _cleanup(self):
        with self._lock:session=self._session
        if session is None:return
        try:
            closed=session.close();state=session.summary()
            self._update(cleanup_complete=closed,cleanup_error=state['cleanup_error'],evidence_error=state['evidence_error'])
        except Exception as error:self._update(cleanup_complete=False,cleanup_error=type(error).__name__)

    def _stop(self, reason):
        with self._lock:
            if self._result['terminal']:return self.summary()
            if self._stop_reason is None:self._stop_reason=reason
            self._cancel.set();self._result['cancel_requested']=True;self._result['stop_reason']=self._stop_reason
            if not self._run_started:
                self._result.update(status='cancelled',phase='finished',terminal=True,reason='cancelled_before_start',finished_at=utc_now())
        self._cleanup()
        return self.summary()

    def cancel(self):
        """Cancel only this job's startup/owned worker; confirmed effects persist."""
        return self._stop('cancelled')

    def close(self):
        self.cancel();self._cleanup()
        timer=self._timer
        if timer is not None and timer.ident is not None and timer is not threading.current_thread():
            timer.join(timeout=3)
            self._update(watchdog_alive=timer.is_alive())
            if timer.is_alive():self._update(cleanup_complete=False,cleanup_error='WatchdogStillDraining')
        return self.summary()

    def _halt_reason(self, deadline):
        if time.monotonic()>=deadline:self._stop('deadline')
        with self._lock:return self._stop_reason

    def run(self):
        with self._lock:
            if self._running:raise RuntimeError('Job is already running; inspect or cancel, never dispatch twice.')
            if self._run_started or self._result['terminal']:return self.summary()
            self._run_started=True;self._running=True
            self._result.update(status='running',phase='starting',started_at=utc_now(),cleanup_complete=False)
        limits=self._job['limits'];deadline=time.monotonic()+limits['timeout_seconds']
        timer=threading.Timer(limits['timeout_seconds'],self._stop,args=('deadline',));timer.daemon=True;self._timer=timer
        status='failed';reason='startup_failed';submitting=False
        try:
            timer.start()
            session=self._team.start(self._manifest,cancel_event=self._cancel)
            with self._lock:self._session=session;self._result['binding']=session.binding()
            for index,step in enumerate(self._job['steps']):
                halt=self._halt_reason(deadline)
                if halt:status='budget_exhausted' if halt=='deadline' else 'cancelled';reason=halt;break
                result=self.summary()
                if index>=limits['max_steps']:
                    status='budget_exhausted';reason='step_limit';break
                if result['receipt_bytes']+RECEIPT_RESERVATION>limits['max_receipt_bytes']:
                    status='budget_exhausted';reason='receipt_budget_before_dispatch';break
                payload=None if step['op']=='watch' else dict(action=step['op'],**({'text':step['text']} if step['op']=='set_text' else {}))
                request=session.envelope('watch' if payload is None else 'act',actor='agent',payload=payload)
                request['request_id']=job_request_id(self._job,index)
                # Fresh envelope per step; never precompute/reuse stale frame coordinates.
                if self._halt_reason(deadline):
                    status='budget_exhausted' if self._stop_reason=='deadline' else 'cancelled';reason=self._stop_reason;break
                self._update(phase='dispatching',attempted_steps=index+1)
                submitting=True;receipt=session.submit(request)
                wire=canonical(receipt)
                if len(wire)>RECEIPT_RESERVATION:
                    self._update(omitted_receipt=dict(request_id=request['request_id'],sha256=hashlib.sha256(wire).hexdigest(),bytes=len(wire)))
                    status='uncertain';reason='receipt_exceeds_reserved_bound';break
                with self._lock:
                    self._result['receipts'].append(deepcopy(receipt));self._result['receipt_bytes']+=len(wire)
                binding=session.binding();correlation=receipt.get('correlation') or {}
                if (receipt.get('request_id')!=request['request_id'] or
                        any(correlation.get(k)!=binding[k] for k in ('agent_id','task_id','environment_id','epoch')) or
                        correlation.get('worker_request_id')!=request['request_id'] or correlation.get('operation')!=request['op']):
                    status='uncertain';reason='uncorrelated_receipt';break
                if receipt.get('current_dispatch') is False or receipt.get('duplicate_suppressed') or receipt.get('observation_is_historical'):
                    status='blocked';reason='historical_or_duplicate_receipt';break
                expected='observed' if step['op']=='watch' else 'applied'
                if receipt.get('status')!=expected or receipt.get('terminal') is not True:
                    status='blocked' if receipt.get('status') in {'rejected','not_dispatched'} else 'uncertain'
                    reason='step_'+str(receipt.get('status','unknown'));break
                state=(receipt.get('worker_evidence') or {}).get('state') or {}
                if any(state.get(k)!=binding[k] for k in ('environment_id','epoch')):
                    status='uncertain';reason='uncorrelated_observation';break
                self._update(completed_steps=index+1)
                submitting=False
            else:
                halt=self._halt_reason(deadline)
                status=('budget_exhausted' if halt=='deadline' else 'cancelled') if halt else 'completed'
                reason=halt or 'all_steps_acknowledged'
        except Exception as error:
            self._update(error_type=type(error).__name__)
            with self._lock:halt=self._stop_reason
            if submitting and not isinstance(error,BindingRejected):status='uncertain';reason='dispatch_exception_no_retry'
            elif halt:status='budget_exhausted' if halt=='deadline' else 'cancelled';reason=halt
            else:status='blocked' if isinstance(error,BindingRejected) else 'failed';reason='not_dispatched_exception'
        finally:
            timer.cancel();self._update(phase='closing');self._cleanup()
            if timer.ident is not None:timer.join(timeout=3)
            with self._lock:
                # A failed startup can retain cleanup in the team; no independent claim of success.
                if self._session is None:
                    self._result['cleanup_complete']=None
                    self._result['cleanup_scope']='startup cleanup belongs to team; inspect team summary'
                self._result.update(status=status,reason=reason,phase='finished',terminal=True,finished_at=utc_now(),
                    watchdog_alive=timer.is_alive())
                if timer.is_alive():self._result.update(cleanup_complete=False,cleanup_error='WatchdogStillDraining')
                self._running=False
        return self.summary()
