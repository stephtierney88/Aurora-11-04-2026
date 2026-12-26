"""Explicit offline manifest/worker binding; no provider, desktop or job restore.

The team owns its storage and admission lifetimes. Legacy direct worker APIs are
unchanged. Requested environment labels are team-scoped associations; actual
workers retain unique generated identities and fresh epochs.
"""
from copy import deepcopy
import os
from pathlib import Path
import threading
import uuid

from aurora_agent_manifest import parse_agent_manifest, _root, _inspect_root, _overlap
from aurora_agent_storage import (AgentStorageOwner, _publish_new, _no_owned_ancestor,
    AGENT_MARKER, REGISTRY_MARKER)
from aurora_environment_lab import utc_now
from aurora_environment_worker import EnvironmentWorkerClient, WorkerCancelled
from aurora_execution_history import canonical, ordinary
from aurora_worker_admission import freeze_request
from aurora_worker_admission_owner import WorkerAdmissionOwner


class BindingRejected(RuntimeError):
    """Current binding did not admit/dispatch this call; prior outcome is unknown."""


class OfflineAgentTeam:
    """Own isolated synthetic workers and ONE shared durable admission authority."""
    def __init__(self, registry_root, admission_root, *, reserved_roots=(), max_active=4):
        if type(max_active) is not int or not 1<=max_active<=64:
            raise ValueError('max_active must be from 1 to 64.')
        if type(reserved_roots) not in (tuple,list) or len(reserved_roots)>30:
            raise ValueError('Supply at most 30 additional reserved roots.')
        _, registry = _inspect_root(_root(str(registry_root)),lambda:None,children=False)
        _, admission = _inspect_root(_root(str(admission_root)),lambda:None,children=False)
        if _overlap(registry,admission):raise BindingRejected('Storage registry and command admission must be separate.')
        _no_owned_ancestor(admission)
        if any(os.path.lexists(admission/name) for name in (AGENT_MARKER,REGISTRY_MARKER)):
            raise BindingRejected('Shared admission cannot occupy private agent or registry storage.')
        for value in reserved_roots:
            _, reserved=_inspect_root(_root(value),lambda:None,children=False)
            if _overlap(registry,reserved) or _overlap(admission,reserved):
                raise BindingRejected('Team metadata overlaps a reserved location.')
        ordinary(registry.parent,directory=True);ordinary(admission.parent,directory=True)
        self._lock=threading.RLock();self._closing=False;self._closed=False
        self._sessions={};self._starting={};self._failed_workers={};self._history=[]
        self.max_active=max_active;self._storage=None;self._admission=None
        try:
            self._storage=AgentStorageOwner(registry,reserved_roots=[str(admission),*reserved_roots])
            self._admission=WorkerAdmissionOwner(admission)
        except BaseException:
            if self._admission is not None:self._admission.close()
            if self._storage is not None:self._storage.close()
            self._closed=True;raise

    def _accepting(self):
        if self._closing or self._closed:raise BindingRejected('Team is closing/closed; no new start or dispatch.')
        if not self._admission.summary()['accepting']:
            raise BindingRejected('Shared admission is unavailable; Stop/close remains available.')

    def _event(self, wire, storage, binding_id, phase, **details):
        # Recheck retained ownership before writing, including during shutdown.
        # Corrupt/moved roots must not redirect lifecycle evidence elsewhere.
        self._storage.prepare(wire)
        value=dict(schema='aurora.offline-binding.v1',binding_id=binding_id,phase=phase,recorded_at=utc_now(),
            agent_id=storage['agent_id'],allocation_id=storage['allocation_id'],manifest_sha256=storage['manifest_sha256'],
            notice='Historical lifecycle evidence, never a live lease, task restore or replay instruction.',**details)
        _publish_new(Path(storage['paths']['state'])/(binding_id+'.'+phase+'.json'),value)

    def start(self, raw_manifest, *, max_pending_requests=2, queue_wait_seconds=1.0, cancel_event=None):
        if cancel_event is not None and not isinstance(cancel_event,threading.Event):
            raise TypeError('cancel_event must be a threading.Event or None.')
        manifest=parse_agent_manifest(raw_manifest)
        if manifest['billing']!={'provider':'none','route':'offline','credential_ref':None}:
            raise BindingRejected('This adapter requires explicit offline routing; no API/subscription fallback.')
        if manifest['shared_resources']:
            raise BindingRejected('This fixed offline adapter cannot acquire declared shared resources.')
        wire=canonical(manifest);agent=manifest['agent_id'];label=manifest['environment_id']
        token=cancel_event if cancel_event is not None else threading.Event();binding_id='binding-'+uuid.uuid4().hex
        with self._lock:
            self._accepting()
            if agent in self._sessions or agent in self._starting or agent in self._failed_workers:
                raise BindingRejected('Agent already owns or is draining a binding.')
            labels=[x.requested_environment_id for x in self._sessions.values()]
            labels += [x['environment_id'] for x in self._starting.values()]
            labels += [x['environment_id'] for x in self._failed_workers.values()]
            if label in labels:raise BindingRejected('Requested environment is already bound or draining in this team.')
            if len(self._sessions)+len(self._starting)+len(self._failed_workers)>=self.max_active:
                raise BindingRejected('Active binding limit reached; no existing agent is evicted.')
            self._starting[agent]=dict(environment_id=label,cancel=token)
        worker=None;prepared=None;attempted=False
        def check():
            if token.is_set():raise WorkerCancelled('Binding startup cancelled; no automatic retry.')
            with self._lock:self._accepting()
        try:
            prepared=self._storage.prepare(wire,check=check)
            check();self._event(wire,prepared,binding_id,'starting',requested_environment_id=label);attempted=True
            # Retain even a partially constructed client to inspect/clean owned
            # process handles if its constructor or startup verification fails.
            worker=EnvironmentWorkerClient.__new__(EnvironmentWorkerClient)
            EnvironmentWorkerClient.__init__(worker,backend='synthetic',cancel_event=token,
                working_directory=prepared['paths']['state'],max_pending_requests=max_pending_requests,
                queue_wait_seconds=queue_wait_seconds)
            check();self._storage.prepare(wire,check=check)
            state=deepcopy(worker.state)
            if (state.get('environment_id')!=worker.environment_id or not state.get('epoch')
                    or state.get('kind')!='synthetic' or state.get('billing')!='none'):
                raise BindingRejected('Startup observation does not match the explicit offline worker.')
            session=BoundOfflineAgent(self,manifest,wire,prepared,worker,binding_id)
            self._event(wire,prepared,binding_id,'ready',binding=session.binding())
            with self._lock:
                check();self._sessions[agent]=session
            return session
        except BaseException as error:
            cleanup_error=None
            if worker is not None and hasattr(worker,'process'):
                try:worker.close(force=True)
                except Exception as failure:cleanup_error=type(failure).__name__
                if not getattr(worker,'cleanup_complete',False):
                    with self._lock:self._failed_workers[agent]=dict(worker=worker,environment_id=label)
            failure=dict(agent_id=agent,binding_id=binding_id,phase='start_failed',error_type=type(error).__name__,cleanup_error=cleanup_error)
            if attempted:
                try:self._event(wire,prepared,binding_id,'failed',error_type=type(error).__name__,cleanup_error=cleanup_error)
                except Exception as failure_error:failure['evidence_error']=type(failure_error).__name__
            with self._lock:self._history=(self._history+[failure])[-64:]
            raise
        finally:
            with self._lock:self._starting.pop(agent,None)
            self._release_if_drained()

    def cancel_start(self, agent_id):
        with self._lock:
            current=self._starting.get(agent_id)
            if current is None:return False
            current['cancel'].set();return True

    def _finished(self, session):
        evidence=session.summary()
        with self._lock:
            if self._sessions.get(session.agent_id) is session:self._sessions.pop(session.agent_id)
            self._history=(self._history+[evidence])[-64:]
        self._release_if_drained()

    def _release_if_drained(self):
        with self._lock:
            if self._closing and not self._sessions and not self._starting and not self._failed_workers:
                if self._admission.close():
                    self._storage.close();self._closed=True

    def summary(self):
        with self._lock:
            result=dict(closing=self._closing,closed=self._closed,
                starting=[dict(agent_id=k,requested_environment_id=v['environment_id'],cancelled=v['cancel'].is_set()) for k,v in self._starting.items()],
                active_agents=list(self._sessions),cleanup_pending=list(self._failed_workers),
                history=deepcopy(self._history))
        # Storage preparation can invoke cancellation checks that take _lock.
        # Never hold it while waiting for storage/admission summaries.
        result.update(admission=self._admission.summary(),storage=self._storage.summary())
        return result

    def close(self):
        with self._lock:
            self._closing=True
            for value in self._starting.values():value['cancel'].set()
            sessions=list(self._sessions.values());failed=list(self._failed_workers.items())
        for session in sessions:session.close()
        for agent,row in failed:
            try:row['worker'].close(force=True)
            except Exception:continue
            if row['worker'].cleanup_complete:
                with self._lock:self._failed_workers.pop(agent,None)
        self._release_if_drained()
        return self.summary()

    def __enter__(self):return self
    def __exit__(self,*_):self.close()


class BoundOfflineAgent:
    """One explicit task binding. Cancellation never releases another agent."""
    def __init__(self, team, manifest, wire, prepared, worker, binding_id):
        self._team=team;self._wire=wire;self._prepared=deepcopy(prepared);self._worker=worker
        self._lock=threading.RLock();self._active=0;self._closing=False;self._closed=False
        self._cleanup_error=None;self._evidence_error=None
        self.agent_id=manifest['agent_id'];self.requested_environment_id=manifest['environment_id']
        self.binding_id=binding_id;self.task_id='task-'+uuid.uuid4().hex
        self._binding=dict(binding_id=binding_id,task_id=self.task_id,agent_id=self.agent_id,project_id=manifest['project_id'],
            requested_environment_id=self.requested_environment_id,environment_id=worker.state['environment_id'],epoch=worker.state['epoch'],
            allocation_id=prepared['allocation_id'],paths=deepcopy(prepared['paths']),working_directory=str(worker.working_directory),
            pid=worker.pid,started_at=worker.started_at,billing_route='offline',backend='synthetic',
            scope='fixed offline fixture only; no provider, general Python execution or desktop input')

    def binding(self):return deepcopy(self._binding)

    def envelope(self, op, *, actor='human', payload=None):
        with self._lock:
            if self._closing or self._closed:raise BindingRejected('Binding is closing/closed.')
            return self._worker.envelope(op,actor=actor,payload=payload)

    def submit(self, request):
        frozen,_,_=freeze_request(request,self.agent_id,self.task_id)
        with self._lock:
            if self._closing or self._closed:raise BindingRejected('Binding is closing/closed; current call not admitted.')
            if any(frozen[k]!=self._binding[k] for k in ('environment_id','epoch')):
                raise BindingRejected('Foreign/stale binding; current call not admitted, prior outcome not checked.')
            with self._team._lock:self._team._accepting()
            self._active+=1
        try:
            # No registry lock is held across worker I/O. Stop/cancel remains an
            # independent cleanup path even if ownership evidence becomes invalid.
            self._team._storage.prepare(self._wire)
            with self._lock:
                if self._closing:raise BindingRejected('Binding cancelled before admission; current call not admitted.')
            receipt=self._team._admission.submit(self._worker,frozen,agent_id=self.agent_id,task_id=self.task_id)
            if frozen['op']=='stop' and receipt.get('status')=='applied':self.close()
            return receipt
        finally:
            with self._lock:self._active-=1
            self._finish_if_drained()

    def request(self, op, *, actor='human', payload=None):
        return self.submit(self.envelope(op,actor=actor,payload=payload))

    def summary(self):
        with self._lock:
            return dict(binding=self.binding(),closing=self._closing,closed=self._closed,active_calls=self._active,
                cleanup_error=self._cleanup_error,evidence_error=self._evidence_error,
                last_observed=deepcopy(self._worker.state),observation_is_historical=self._closing or self._worker.closed)

    def close(self):
        with self._lock:
            self._closing=True
            if self._closed:return True
        try:self._worker.abort();self._cleanup_error=None
        except Exception as error:self._cleanup_error=type(error).__name__
        self._finish_if_drained()
        return self._closed

    def _finish_if_drained(self):
        with self._lock:
            if (not self._closing or self._closed or self._active or not self._worker.cleanup_complete
                    or self._worker.process.poll() is None or self._worker.reader.is_alive()):return
            try:self._team._event(self._wire,self._prepared,self.binding_id,'closed',binding=self.binding(),process_exit=self._worker.process.poll())
            except Exception as error:self._evidence_error=type(error).__name__
            self._closed=True
        self._team._finished(self)

    def __enter__(self):return self
    def __exit__(self,*_):self.close()
