"""Explicit direct backends under the existing admission/owner lifetime.

No runtime command, model tool, shell fallback, second ledger or automatic retry.
Bindings/editor callbacks are trusted operator inputs, never model authority.
"""
from copy import deepcopy
import base64
import hashlib
import json
import threading

from aurora_agent_routes import _CallSignal
from aurora_control_plane import MutationAdmissionJournal, build_mutation_decision_receipt
from aurora_direct_contract import _canonical, _parse, parse_direct_binding, prepare_direct_request
from aurora_direct_evidence import direct_evidence_identity, evaluate_direct_evidence, _process_identity
from aurora_direct_files import read_direct_file, DirectReadGuard
from aurora_direct_write import write_direct_file, DirectWriteError
from aurora_direct_process import run_direct_process, DirectProcessError
from aurora_environment_lab import utc_now
from aurora_runtime_work import WorkCancelled

CLIENT_ID = 'aurora-direct-tools-v1'


class DirectRoutes:
    """Borrow one admission journal; operator bindings remain session-only."""
    def __init__(self, journal):
        if not isinstance(journal, MutationAdmissionJournal):
            raise TypeError('Inject the existing owner journal.')
        self.journal = journal
        self._lock = threading.RLock()
        self._bindings = {}
        self._pending = {}
        self._closed = False
        self.faulted = False

    def configure(self, raw_binding, *, expected_revision):
        """Explicit CAS binding; changed policy cancels its existing call."""
        value = parse_direct_binding(raw_binding)
        agent = value['agent_id']
        with self._lock:
            self._available()
            current = self._bindings.get(agent)
            revision = current['revision'] if current else 0
            if type(expected_revision) is not int or expected_revision != revision or value['revision'] != revision+1:
                raise ValueError('Stale direct binding revision.')
            if current is None and len(self._bindings) >= 32:
                raise ValueError('Direct binding capacity reached.')
            if agent in self._pending:self._pending[agent].set()
            self._bindings[agent] = value
            return deepcopy(value)

    def _available(self):
        if self._closed or self.faulted:
            raise RuntimeError('Direct owner closed/faulted; inspect before new work.')

    def cancel(self, agent_id):
        with self._lock:
            signal = self._pending.get(agent_id)
            if signal:signal.set()
            return signal is not None

    def close(self):
        with self._lock:
            self._closed = True
            for signal in self._pending.values():signal.set()

    def inspect(self, request_id):
        """Historical metadata only; never resumes, replays or returns old output."""
        return self.journal.inspect_entry(client_id=CLIENT_ID, request_id=request_id)

    def binding(self, agent_id):
        """Detached selected policy; reading it never activates or changes a route."""
        with self._lock:
            return deepcopy(self._bindings.get(agent_id))

    def _progress(self, receipt, stage, payload):
        with self._lock:
            self._available()
            value = {k:receipt[k] for k in ('client_id','request_id','mutation_admission_id','command_digest')}
            value.update(progress_id=stage, payload=payload)
            try:
                if not self.journal.record_progress(value):raise RuntimeError('Progress not accepted.')
            except Exception:
                self.faulted = True
                raise

    def submit(self, raw_request, *, cancel=None, editor_state=None, read_guard=None, write_guard=None):
        """Reserve once, execute once and deliver only after current terminal commit.

        Per-agent exclusion is local to this owner. Binding/current checks are
        cooperative, not filesystem confinement or a universal execution lease.
        """
        request = _parse(raw_request)
        if read_guard is not None and (not isinstance(read_guard,DirectReadGuard) or request.get('operation')!='read_file'):
            raise TypeError('Scoped read guards are trusted read-file hooks only.')
        if cancel is not None and not isinstance(cancel, threading.Event):
            raise TypeError('Cancellation requires an Event.')
        if editor_state is not None and not callable(editor_state):raise TypeError('Trusted editor callback required.')
        if write_guard is not None:
            from aurora_direct_write_guard import DirectWriteGuard
            if type(write_guard) is not DirectWriteGuard or read_guard is not None:raise TypeError('Separate trusted write guard required.')
            if write_guard.check() is not None:raise ValueError('Invalid scoped write check.')
        with self._lock:
            self._available()
            binding = deepcopy(self._bindings.get(request.get('agent_id')))
            if binding is None:raise ValueError('Select an operator direct binding first.')
            plan = prepare_direct_request(raw_request, binding_raw=_canonical(binding))
            if write_guard is not None:
                from aurora_direct_write_guard import write_blockers
                key=write_guard.validate(plan)
                write_blockers(self.journal,key,request_id=request['request_id'])
            agent = binding['agent_id']
            if agent in self._pending:raise RuntimeError('Agent already has direct work; no admission.')
            timeout = request['payload'].get('timeout_seconds', binding['limits']['timeout_seconds'])
            signal = _CallSignal(cancel, timeout)
            try:
                decision = self.journal.reserve(plan.admission_text(), client_id=CLIENT_ID,
                    request_id=request['request_id'], message_id=request['job_id'],
                    command_name='DIRECT_'+request['operation'].upper())
            except Exception:
                self.faulted = True
                raise
            if decision['decision'] != 'admitted':
                receipt = build_mutation_decision_receipt(decision, command='DIRECT_'+request['operation'].upper(),
                    source='direct_routes', message_id=request['job_id'])
                receipt.update(current_dispatch=False, observation_is_historical=True, output_deliverable=False)
                if decision['decision']=='duplicate_terminal':
                    receipt['prior_direct_evidence']=deepcopy(decision['terminal_receipt'].get('direct_evidence'))
                return dict(receipt=receipt, output=None)
            self._pending[agent] = signal
        try:
            if write_guard is not None:return self._execute(plan,binding,decision,signal,editor_state,write_guard=write_guard)
            if read_guard is not None:return self._execute(plan,binding,decision,signal,editor_state,read_guard)
            return self._execute(plan, binding, decision, signal, editor_state)
        finally:
            with self._lock:
                if self._pending.get(agent) is signal:del self._pending[agent]

    def _execute(self, plan, binding, decision, signal, editor_state, read_guard=None, write_guard=None):
        value = json.loads(plan.wire);request=value['request'];agent=binding['agent_id']
        identity = direct_evidence_identity(plan)
        receipt = dict(receipt_schema_version='aurora_direct_receipt_v1',
            receipt_id='direct-receipt-'+decision['admission_id'], client_id=CLIENT_ID,
            request_id=request['request_id'], message_id=request['job_id'],
            mutation_admission_id=decision['admission_id'], command_digest=decision['command_digest'],
            source='direct_routes', recorded_at=utc_now(), direct_intent=plan.review(),
            status='uncertain', terminal=False, durable_completion=False, current_dispatch=False,
            output_deliverable=False, duplicate_suppressed=False, replay_attempted=False,
            delivery_status='uncertain', task_success=None)
        process = None
        output = None
        observation = None
        dispatch = 'not_sent'
        def current():
            with self._lock:return _canonical(self._bindings[agent])
        def check():
            with self._lock:
                self._available();signal.check()
                if current()!=_canonical(binding):raise WorkCancelled('Direct binding changed.')
        def register_process(row):
            nonlocal process
            row = dict(_process_identity(row))
            if process is not None:raise ValueError('Repeated process registration.')
            check()
            self._progress(receipt,'direct_process_registered',dict(identity=identity,process=row))
            process = row
        def register_artifact(row):
            check()
            # The backend describes a not-yet-created backup; never mark verified.
            self._progress(receipt,'direct_artifact_registered',dict(identity=identity,artifact=deepcopy(row)))
        raw_evidence = _canonical(dict(**identity,kind='not_started',details=dict(reason='cancelled'),output=None))
        try:
            if write_guard is not None:
                self._progress(receipt,'scoped_write_target',dict(target=write_guard.validate(plan)))
                if write_guard.check() is not None or write_guard.before_dispatch(deepcopy(decision)) is not None:
                    raise ValueError('Invalid scoped application publication.')
            try:
                check()
            except WorkCancelled:
                pass
            else:
                with self._lock:
                    check()
                    self._progress(receipt,'direct_dispatch_entered',dict(identity=identity))
                    # Persisted intent-to-enter is conservative after any crash.
                    dispatch='sent';receipt['current_dispatch']=True
                operation=request['operation']
                if operation=='read_file':
                    if read_guard is None:result=read_direct_file(plan,current_binding=current,check=check)
                    else:
                        def scoped_check():
                            check()
                            if read_guard.check() is not None:raise ValueError('Invalid association check.')
                        result=read_direct_file(plan,current_binding=current,check=scoped_check,
                            expected_workspace_identity=read_guard.workspace_identity())
                    output=result.content
                elif operation=='write_file':
                    if write_guard is None:
                        result=write_direct_file(plan,current_binding=current,check=check,
                            editor_state=editor_state or (lambda _: 'unknown'),retain_artifact=register_artifact)
                    else:
                        def scoped_write_check():
                            check()
                            if write_guard.check() is not None:raise ValueError('Invalid write association check.')
                        result=write_direct_file(plan,current_binding=current,check=scoped_write_check,
                            editor_state=editor_state or (lambda _: 'unknown'),retain_artifact=register_artifact,write_guard=write_guard)
                else:
                    result=run_direct_process(plan,current_binding=current,check=check,register_process=register_process)
                    output=result.output
                raw_evidence=result.evidence;observation=json.loads(result.observation)
        except DirectProcessError as error:
            raw_evidence=error.result.evidence;observation=json.loads(error.result.observation)
        except DirectWriteError as error:
            raw_evidence=error.evidence;observation=json.loads(error.observation)
        except Exception as error:
            raw_evidence=_canonical(dict(**identity,kind='unknown',details=dict(reason='adapter_error'),output=None))
            receipt['error_type']=type(error).__name__
        try:
            association_current=True
            if write_guard is not None:
                try:
                    if write_guard.check() is not None:raise ValueError('Invalid publication association.')
                except Exception:association_current=False
            with self._lock:
                cancelled='cancelled' if signal.is_set() or self._closed else None
                review=evaluate_direct_evidence(plan,raw_evidence,current_binding_raw=current(),
                    dispatch_state=dispatch,cancellation=cancelled,owned_process=process)
                receipt['direct_evidence']=review
                output_meta=self._verify_output(request,raw_evidence,output) if review['terminal_eligible'] else None
                if not self.faulted:
                    # Preserve observed effects even when late cancellation withholds output.
                    self._progress(receipt,'direct_result_observed',dict(identity=identity,evidence=review,
                        observation=observation,output=output_meta,**(dict(scoped_owner_current=association_current) if write_guard is not None else {})))
                if not review['terminal_eligible'] or self.faulted or not association_current:return dict(receipt=deepcopy(receipt),output=None)
                # Owner close after a proven pre-dispatch cancellation may retain
                # uncertainty; do not publish through a closing/faulted service.
                self._available()
                if dispatch=='sent':check()
                receipt.update(status=review['status'],terminal=True,durable_completion=True,
                    delivery_status='completed',output_metadata=output_meta)
                try:
                    if not self.journal.record_terminal(deepcopy(receipt)):raise RuntimeError('Terminal not accepted.')
                except Exception:
                    self.faulted=True
                    receipt.update(status='uncertain',terminal=False,durable_completion=False,
                        delivery_status='recording_uncertain')
                    return dict(receipt=deepcopy(receipt),output=None)
                if signal.is_set() or self._closed or current()!=_canonical(binding):
                    receipt['delivery_status']='withheld_after_commit'
                    return dict(receipt=deepcopy(receipt),output=None)
                receipt['output_deliverable']=output is not None
                return dict(receipt=deepcopy(receipt),output=output)
        except Exception as error:
            receipt.update(error_type=type(error).__name__,status='uncertain',terminal=False,
                durable_completion=False,output_deliverable=False)
            return dict(receipt=deepcopy(receipt),output=None)

    @staticmethod
    def _verify_output(request, raw_evidence, output):
        """Validate retained bytes; store only size/hash, never bodies in receipts."""
        operation=request['operation'];evidence=json.loads(raw_evidence)
        if evidence['kind']=='not_started' or operation=='write_file':
            if output is not None:raise ValueError('Unexpected output.')
            return None
        if type(output) is not bytes:raise ValueError('Missing exact output bytes.')
        if operation=='read_file':
            details=evidence['details']
            if len(output)!=details['read_bytes'] or hashlib.sha256(output).hexdigest()!=details['content_sha256']:
                raise ValueError('Read bytes disagree with evidence.')
        else:
            snapshot=json.loads(output)
            if snapshot['limit']!=request['payload']['max_output_bytes']:raise ValueError('Output limit mismatch.')
            if set(snapshot['streams'])!={'stdout','stderr'}:raise ValueError('Unexpected stream.')
            for name,row in snapshot['streams'].items():
                data=base64.b64decode(row['prefix_base64'],validate=True)
                if len(data)!=row['retained_bytes']:raise ValueError('Output size mismatch.')
                if any(row[k]!=v for k,v in evidence['output']['streams'][name].items()):
                    raise ValueError('Output evidence mismatch.')
                if not row['omitted_bytes'] and hashlib.sha256(data).hexdigest()!=row['observed_sha256']:
                    raise ValueError('Output hash mismatch.')
        return dict(bytes=len(output),sha256=hashlib.sha256(output).hexdigest(),storage='delivery_only')
