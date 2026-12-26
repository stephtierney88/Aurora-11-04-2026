"""Reviewed local GUI lifetime over DirectCommands; no provider/model dispatch."""
from copy import deepcopy
import base64
import hashlib
import json
from pathlib import Path
import threading

from aurora_agent_manifest import _root, _overlap
from aurora_direct_commands import DirectCommands, preview_direct_command, _read_contract
from aurora_direct_contract import _canonical, parse_direct_binding
from aurora_execution_history import ordinary
from aurora_worker_admission_owner import WorkerAdmissionOwner, validate_worker_journal


class DirectSessionError(ValueError):
    pass


def _output_page(raw, offset=0, limit=8192):
    if type(offset) is not int or type(limit) is not int or not 0 <= offset <= len(raw) or not 1 <= limit <= 65536:
        raise DirectSessionError('Choose an output offset within the retained bytes and a limit of 1–65536.')
    data=raw[offset:offset+limit]
    page=dict(sha256=hashlib.sha256(raw).hexdigest(),total_bytes=len(raw),offset=offset,
              end=offset+len(data),remaining_bytes=max(0,len(raw)-offset-len(data)),encoding='base64',
              text=base64.b64encode(data).decode('ascii'))
    try:page.update(encoding='utf-8',text=data.decode('utf-8'))
    except UnicodeDecodeError:pass
    return page


class ReviewedDirectSession:
    """Caller serializes operations; cancellation/invalidation may run concurrently."""
    def __init__(self, *, reserved_roots=()):
        self.reserved=tuple(str(p) for p in reserved_roots)
        if len(self.reserved)>30:raise ValueError('At most 30 reserved roots.')
        self.lock=threading.RLock();self.cancel=threading.Event()
        self.owner=None;self.commands=None;self.active=None;self.reviewed=None
        self.result=None;self.output=None;self.closed=False;self.busy=False;self.generation=0

    def invalidate(self):
        with self.lock:self.cancel.set();self.reviewed=None;self.generation+=1

    def ticket(self):
        with self.lock:return self.generation

    def request_close(self):
        with self.lock:self.closed=True;self.invalidate()

    def _generation(self, generation):
        if generation is not None and generation!=self.generation:
            raise DirectSessionError('Queued selection was cancelled or changed. Review again.')

    def _begin(self, generation=None):
        with self.lock:
            self._generation(generation)
            if self.closed or self.busy:raise DirectSessionError('Direct session is closed or busy.')
            self.busy=True;self.cancel=threading.Event();return self.cancel

    def _check(self, token):
        if self.closed or token.is_set():raise DirectSessionError('Selection changed or work cancelled. Review again.')

    def _snapshot(self, options, token):
        if type(options) is not dict or options.keys()!= {'binding','request','state_root','disk_only_writes'}:
            raise DirectSessionError('Choose policy, request, admission directory and editor policy explicitly.')
        self._check(token)
        binding_raw=_read_contract(options['binding']);request_raw=_read_contract(options['request'])
        binding=parse_direct_binding(binding_raw)
        preview=preview_direct_command(binding_raw,request_raw,disk_only_writes=options['disk_only_writes'])
        directory=_root(str(options['state_root']))
        for parent in reversed([directory,*directory.parents]):ordinary(parent,directory=True)
        info=ordinary(directory,directory=True)
        for reserved in (*self.reserved,binding['workspace_root']):
            if _overlap(directory,_root(reserved)):
                raise DirectSessionError('Choose a dedicated receipt folder separate from workspace/runtime storage.')
        allowed={'recording.guard','aurora_mutation_admission_log.jsonl'}
        for index,child in enumerate(directory.iterdir()):
            if index>=2 or child.name not in allowed:
                raise DirectSessionError('Receipt folder contains unrelated files. Select a dedicated folder; nothing was removed.')
            ordinary(child)
        validate_worker_journal(directory,allow_direct=True)
        identity=dict(options={**options,'binding':str(Path(options['binding']).absolute()),
                      'request':str(Path(options['request']).absolute()),'state_root':str(directory)},
                      directory_identity=[info.st_dev,info.st_ino],
                      binding_sha256=hashlib.sha256(binding_raw).hexdigest(),
                      request_sha256=hashlib.sha256(request_raw).hexdigest(),review_sha256=preview['review_sha256'])
        self._check(token)
        return dict(identity=identity,selection_sha256=hashlib.sha256(_canonical(identity)).hexdigest(),
                    preview=preview,binding=binding,binding_raw=binding_raw,request_raw=request_raw)

    @staticmethod
    def _scope(snapshot):
        return dict(state_root=snapshot['identity']['options']['state_root'],
                    directory_identity=snapshot['identity']['directory_identity'],
                    binding=snapshot['binding'],disk_only_writes=snapshot['identity']['options']['disk_only_writes'])

    def review(self, options, *, generation=None):
        token=self._begin(generation)
        try:
            snap=self._snapshot(deepcopy(options),token)
            with self.lock:
                self._check(token)
                if self.active is not None and self._scope(snap)!=self.active:
                    raise DirectSessionError('Policy or receipt location differs from the open session. Close it before selecting another.')
                self.reviewed=snap
                return dict(kind='review',selection_sha256=snap['selection_sha256'],
                            selection=snap['identity'],preview=snap['preview'],session=self.state())
        finally:
            with self.lock:self.busy=False

    def _fresh(self, expected, token):
        snap=self.reviewed
        if snap is None or expected!=snap['selection_sha256']:
            raise DirectSessionError('No matching selection review. Review the files again.')
        fresh=self._snapshot(snap['identity']['options'],token)
        if fresh['selection_sha256']!=expected:
            raise DirectSessionError('Selected files or receipt folder changed after review. Review again.')
        return fresh

    def open(self, expected_selection, *, generation=None):
        token=self._begin(generation);created=None
        try:
            if self.owner is not None:raise DirectSessionError('A session is already open.')
            snap=self._fresh(expected_selection,token)
            if snap['binding']['revision']!=1:raise DirectSessionError('A newly opened session requires binding revision 1.')
            created=WorkerAdmissionOwner(snap['identity']['options']['state_root'],allow_direct=True)
            commands=DirectCommands(created,disk_only_writes=snap['identity']['options']['disk_only_writes'])
            change=commands.select_binding(snap['binding_raw'],expected_revision=0)
            with self.lock:
                self._check(token)
                self.owner=created;self.commands=commands;self.active=self._scope(snap);created=None
                return dict(kind='opened',binding_change=change,session=self.state())
        finally:
            if created is not None:created.close()
            with self.lock:self.busy=False

    def run(self, expected_selection, *, generation=None):
        token=self._begin(generation)
        try:
            if self.owner is None:raise DirectSessionError('Open the reviewed session first.')
            snap=self._fresh(expected_selection,token)
            if self._scope(snap)!=self.active:raise DirectSessionError('Selected policy does not match the open session.')
            value=self.commands.execute(snap['request_raw'],expected_review=snap['preview']['review_sha256'],cancel=token)
            with self.lock:
                receipt=deepcopy(value['receipt']);raw=value['output']
                if token.is_set():
                    raw=None;receipt.update(output_deliverable=False,delivery_status='withheld_after_selection_change')
                self.output=raw
                self.result=dict(kind='result',receipt=receipt,output=_output_page(raw) if raw is not None else None)
                if raw is not None and receipt.get('status')=='process_exited':
                    try:
                        streams=json.loads(raw)['streams'];previews={}
                        for name,row in streams.items():
                            data=base64.b64decode(row['prefix_base64'],validate=True)
                            previews[name]=dict(page=_output_page(data),observed_bytes=row['observed_bytes'],
                                                omitted_bytes=row['omitted_bytes'])
                        self.result['streams']=previews
                    except (ValueError,KeyError,TypeError):
                        self.result['preview_warning']='Stream preview unavailable; receipt and exact output pages remain.'
                return deepcopy(self.result)
        finally:
            with self.lock:self.busy=False;self.reviewed=None

    def inspect(self, *, generation=None):
        token=self._begin(generation)
        try:
            if self.commands is None or self.result is None:raise DirectSessionError('Run a reviewed request before inspecting its receipt here.')
            self._check(token)
            request_id=self.result['receipt']['request_id']
            return dict(kind='inspection',request_id=request_id,**self.commands.inspect(request_id))
        finally:
            with self.lock:self.busy=False

    def output_page(self, expected_sha256, offset, limit=8192, *, generation=None):
        with self.lock:
            self._generation(generation)
            if self.output is None or hashlib.sha256(self.output).hexdigest()!=expected_sha256:
                raise DirectSessionError('Output changed or is unavailable; inspect the latest result.')
            return dict(kind='output_page',output=_output_page(self.output,offset,limit))

    def result_view(self, *, generation=None):
        with self.lock:
            self._generation(generation)
            if self.result is None or self.closed:raise DirectSessionError('No retained result in this session.')
            return deepcopy(self.result)

    def state(self):
        with self.lock:
            return dict(open=self.owner is not None,closed=self.closed,
                        policy=deepcopy(self.active),scope='direct_owner_session',source='operator_selection')

    def release(self, *, generation=None):
        with self.lock:
            self._generation(generation)
            if self.busy:raise DirectSessionError('Cancel and wait for the current operation before closing the session.')
            if self.owner is not None and not self.owner.close():raise DirectSessionError('Owned work is still draining; wait before closing.')
            self.owner=None;self.commands=None;self.active=None;self.reviewed=None;self.output=None;self.result=None
            return dict(kind='closed',session=self.state(),historical_receipts_preserved=True)

    def close(self):
        self.request_close()
        return self.release()


def direct_session_text(value):
    if not value:return 'Choose a policy file, a dedicated receipt folder and a request file. Review does not execute anything.'
    kind=value.get('kind')
    if kind=='review':
        preview=value['preview'];intent=preview['intent'];policy=preview['policy']
        return '\n'.join(['REVIEW — nothing executed',f"Agent: {policy['agent_id']} · mode: {policy['mode']}",
            f"Workspace: {policy['workspace_root']}",f"Operation: {intent['operation']} · target: {intent['target']}",
            'Executables: '+', '.join(p['id']+' = '+p['path'] for p in policy['executables']),
            'Limits: '+json.dumps(policy['limits']),f"Editor policy: {preview['editor_policy']}",
            'Receipt folder: '+value['selection']['options']['state_root'],
            'Selection SHA-256: '+value['selection_sha256'],
            'Open session selects this policy. Run remains a separate action.'])
    if kind=='result':
        receipt=value['receipt'];lines=[f"RESULT · {receipt.get('status','unknown')}",
            'Request: '+receipt['request_id'],f"Durable completion: {receipt.get('durable_completion',False)} · delivery: {receipt.get('delivery_status','unknown')}",
            'Task success: not established by this receipt.']
        if value.get('streams'):
            for name,row in value['streams'].items():
                page=row['page'];lines.extend([f"{name} · observed {row['observed_bytes']} bytes · omitted at capture {row['omitted_bytes']} bytes",
                    page['text'],f"Preview omits {page['remaining_bytes']} retained bytes; use output pages for full retained data."])
        elif value.get('output'):lines.extend(_page_text(value['output']))
        else:lines.append('No output delivered. Historical or uncertain results are never replayed automatically.')
        return '\n'.join(lines)
    if kind=='output_page':return '\n'.join(_page_text(value['output']))
    if kind=='opened':
        policy=value['session']['policy'];binding=policy['binding']
        return '\n'.join(['SESSION OPEN — no request executed',
            f"Agent: {binding['agent_id']} · binding: {binding['binding_id']} revision {binding['revision']}",
            'Workspace: '+binding['workspace_root'],
            'Allowed operations: '+', '.join(binding['capabilities']),
            'Receipt folder: '+policy['state_root'],
            'Policy selected by operator; applies only to this open direct-tool session.',
            'Before: no binding. After: reviewed policy active. Model access remains unconnected.',
            'Run reviewed request performs the selected operation; Close session releases ownership.',
            'Choose Raw JSON for the full before/after policy.'])
    if kind=='closed':return 'SESSION CLOSED\nHistorical receipts remain. Held output is released. Reopening requires an explicit review; it never replays a request.'
    if kind=='inspection':
        record=value.get('record')
        if not record:return 'HISTORICAL RECEIPT\nNo record available. No replay attempted.'
        terminal=record.get('terminal_receipt') or {}
        return '\n'.join(['HISTORICAL RECEIPT — no replay or output restoration',
            'Request: '+str(value.get('request_id','unknown')),
            'Terminal status: '+str(terminal.get('status','no terminal receipt; outstanding or uncertain')),
            'Progress records: '+str(len(record.get('progress',[]))),
            'Choose Raw JSON for exact correlation, progress and receipt details.',
            'Historical evidence does not prove current task success or restore delivered output.'])
    return json.dumps(value,ensure_ascii=True,indent=2)


def _page_text(page):
    return [f"Output bytes {page['offset']}–{page['end']} of {page['total_bytes']} · {page['encoding']}",
            page['text'],f"Remaining retained bytes: {page['remaining_bytes']}"]
