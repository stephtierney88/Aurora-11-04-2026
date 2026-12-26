"""Reviewed, explicitly selected offline starts; synchronous service, no Tk I/O."""
from copy import deepcopy
import hashlib
import threading

from aurora_agent_binding import OfflineAgentTeam, BindingRejected
from aurora_agent_manifest import _root, _inspect_root, preview_agent_manifest
from aurora_agent_manifest_files import load_agent_manifest_file
from aurora_environment_lab import utc_now
from aurora_environment_worker import WorkerCancelled
from aurora_execution_history import ordinary


class ReviewedOfflineBinding:
    """One optional reviewed binding; the existing team owns leases/receipts."""
    def __init__(self, *, reserved_roots=()):
        self.reserved=tuple(str(p) for p in reserved_roots)
        if len(self.reserved)>30:raise ValueError('At most 30 reserved locations.')
        self.lock=threading.RLock();self.cancel=threading.Event();self.closing=False
        self.review=None;self.team=None;self.session=None;self.last={};self.busy=False

    def invalidate(self):
        with self.lock:self.cancel.set();self.review=None

    def _check(self, token):
        if token.is_set() or self.closing:raise WorkerCancelled('Selection cancelled/closed; review again.')

    def inspect(self, path, parent):
        with self.lock:
            if self.closing or self.busy or self.team is not None:raise BindingRejected('Stop the current binding before setup.')
            self.busy=True;self.review=None;self.cancel=threading.Event();token=self.cancel
        try:
            check=lambda:self._check(token)
            file=load_agent_manifest_file(path,check=check);manifest=file['manifest']
            if manifest['billing']!={'provider':'none','route':'offline','credential_ref':None} or manifest['shared_resources']:
                raise BindingRejected('Select an offline manifest without shared resources. No billing fallback.')
            exists,folder=_inspect_root(_root(str(parent)),check,children=False)
            if not exists:raise ValueError('Choose an existing metadata parent folder.')
            registry=folder/'agent-registry';admission=folder/'worker-admission'
            parent_info=ordinary(folder,directory=True)
            result=preview_agent_manifest(file['raw'],reserved_roots=[*self.reserved,str(registry),str(admission)],check=check)
            if result['conflicts']:raise BindingRejected('Private storage conflicts with a reserved location. Review paths.')
            # Include exact revision, not just a semantic manifest digest.
            value=dict(source=dict(path=file['path'],sha256=hashlib.sha256(file['raw']).hexdigest(),
                identity=list(file['identity']),bytes=file['bytes']),manifest=manifest,paths=result['paths'],
                registry=str(registry),admission=str(admission),reserved_roots=list(self.reserved),
                metadata_parent=dict(path=str(folder),identity=[parent_info.st_dev,parent_info.st_ino]),
                checked_at=utc_now(),warnings=result['warnings'],scope='fixed synthetic worker; no model, website or desktop input',
                notice='Review only. Start will verify again, create/reopen owned storage and launch one offline process.')
            check()
            with self.lock:
                check();self.review=deepcopy(value)
            return deepcopy(value)
        finally:
            with self.lock:self.busy=False

    def start(self):
        with self.lock:
            if self.closing or self.busy or self.team is not None or self.review is None:
                raise BindingRejected('A current setup review is required; no binding started.')
            self.busy=True;review=deepcopy(self.review);token=self.cancel;self.review=None
        try:
            check=lambda:self._check(token)
            file=load_agent_manifest_file(review['source']['path'],check=check)
            now=dict(path=file['path'],sha256=hashlib.sha256(file['raw']).hexdigest(),identity=list(file['identity']),bytes=file['bytes'])
            if now!=review['source']:raise BindingRejected('Manifest changed after review. Review setup again; no startup.')
            present,parent=_inspect_root(_root(review['metadata_parent']['path']),check,children=False)
            parent_info=ordinary(parent,directory=True)
            if not present or [parent_info.st_dev,parent_info.st_ino]!=review['metadata_parent']['identity']:
                raise BindingRejected('Metadata parent changed after review. Review setup again.')
            check()
            team=OfflineAgentTeam(review['registry'],review['admission'],reserved_roots=self.reserved,max_active=1)
            with self.lock:self.team=team
            check()
            session=team.start(file['raw'])
            with self.lock:self.session=session
            check();return self.snapshot()
        except BaseException:
            self.stop();raise
        finally:
            with self.lock:self.busy=False
            if token.is_set() or self.closing:self.stop()

    def action(self, op, *, actor='human', payload=None):
        with self.lock:
            if self.closing or self.busy or self.session is None or self.cancel.is_set():
                raise BindingRejected('No active binding available for this action.')
            self.busy=True;session=self.session
        try:
            receipt=session.request(op,actor=actor,payload=payload)
            return self.snapshot(receipt=receipt)
        finally:
            with self.lock:self.busy=False
            if self.cancel.is_set() or self.closing:self.stop()

    def snapshot(self, *, receipt=None):
        with self.lock:team=self.team;session=self.session;last=deepcopy(self.last)
        value=dict(team=team.summary() if team else None,binding=session.summary() if session else None,
                   receipt=deepcopy(receipt),closed=team is None,prior=last if team is None else None)
        return value

    def stop(self):
        self.invalidate()
        with self.lock:team=self.team;session=self.session
        if team is None:return self.snapshot()
        summary=team.close()
        value=dict(team=summary,binding=session.summary() if session else None,receipt=None,closed=summary['closed'])
        with self.lock:
            self.last=deepcopy(value)
            if summary['closed'] and self.team is team:self.team=None;self.session=None
        return value

    def close(self):
        with self.lock:self.closing=True
        return self.stop()


def binding_status_text(value):
    """Small current outcome first; identities remain in the detailed readback."""
    current=value.get('binding') or (value.get('prior') or {}).get('binding') or {}
    state=current.get('last_observed') or {}
    label='Stopped / historical' if value.get('closed') else 'Offline binding active'
    parts=[label,'Owner: '+str(state.get('owner','unknown')),'Counter: '+str(state.get('counter','unknown'))]
    receipt=value.get('receipt')
    if receipt:
        reason=(receipt.get('worker_evidence') or {}).get('reason')
        parts.append('Receipt: '+str(receipt.get('status','unknown'))+(' · '+str(reason) if reason else ''))
        if not receipt.get('terminal'):parts.append('Outcome unresolved; no automatic retry')
    return ' | '.join(parts)


def binding_review_text(value):
    if not value:return 'Choose a manifest and metadata parent folder, then Review setup. Nothing starts automatically.'
    if 'source' in value:
        m=value['manifest']
        lines=['REVIEW ONLY · OFFLINE',value['notice'],'','Agent: '+m['agent_id'],'Project: '+m['project_id'],
            'Requested environment: '+m['environment_id'],'Actual environment: assigned only after explicit Start',
            'Route: none / offline','Shared resources: none','Source: '+value['source']['path'],
            'SHA-256: '+value['source']['sha256'],'Reviewed: '+value['checked_at'],
            'Registry: '+value['registry'],'Shared receipts: '+value['admission']]
        lines += [name.title()+': '+path for name,path in value['paths'].items()]
        return '\n'.join(lines+['','Ownership is checked at Start. Existing unowned folders are never adopted.',
            'Warnings: '+str(len(value['warnings'])),'Scope: '+value['scope']])
    current=value.get('binding') or (value.get('prior') or {}).get('binding')
    lines=['CLOSED / HISTORICAL' if value.get('closed') else 'OFFLINE BINDING',binding_status_text(value)]
    receipt=value.get('receipt')
    if receipt:lines += ['Terminal: '+str(receipt.get('terminal')),'Request: '+str(receipt.get('request_id'))]
    if current:
        b=current['binding'];state=current.get('last_observed') or {}
        lines += ['Text: '+str(state.get('text','')),'Observation historical: '+str(current['observation_is_historical']),
            'Cleanup error: '+str(current['cleanup_error']),'Evidence error: '+str(current['evidence_error']),
            '','No automatic task restoration or action replay.','',
            *[key.replace('_',' ').title()+': '+str(b[key]) for key in
            ('agent_id','project_id','requested_environment_id','environment_id','epoch','task_id','binding_id','pid','working_directory')]]
    team=value.get('team') or (value.get('prior') or {}).get('team')
    if team:lines += ['','Ownership closed: '+str(team['closed']),'Cleanup pending: '+str(team['cleanup_pending']),
        'Receipt ledger: '+str(team['admission']['root'])]
    return '\n'.join(lines)
