"""Chat-bound admission/recovery over InputRecovery. No model dispatch or history writes.

The canonical recovery text binds scope, identities, original text and preferences.
Explicit v2 inputs also bind an immutable saved context reference; v1 is unchanged.
Explicit v3 inputs bind a reader policy/task; execution remains a separate gate.
Explicit v4 inputs bind a workspace selection; only the explicit workspace entry runs them.
These payloads are deliberately not singleton bridge messages.
"""
from collections import deque
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path

from aurora_agent_manifest import _unique_object
from aurora_agent_storage import _file_id
from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_settings import ChatSettingsPlan, PLAN_SCHEMA, normalized_overrides
from aurora_control_plane import normalize_identifier
from aurora_execution_history import canonical, ordinary
from aurora_input_recovery import InputRecovery, identity_key, is_digest
from aurora_message_routes import message_route_intent, ROUTE_MODES
from aurora_chat_context import context_reference, selected_context
from aurora_chat_reader_policy import reader_task, checked_reader_task, reader_attempt
from aurora_chat_workspace_policy import workspace_task, checked_workspace_task, workspace_attempt
from aurora_runtime_work import WorkToken

INPUT_SCHEMA = 'aurora.chat-input.v1'
CONTEXT_INPUT_SCHEMA = 'aurora.chat-input.v2'
READER_INPUT_SCHEMA = 'aurora.chat-input.v3'
WORKSPACE_INPUT_SCHEMA = 'aurora.chat-input.v4'
EDIT_INPUT_SCHEMA = 'aurora.chat-input.v5'
RECEIPT_SCHEMA = 'aurora.chat-input-receipt.v1'
PLAN_FIELDS = {'schema','catalog_id','chat_id','settings_version','settings_revision','effective',
    'inherited_snapshot','request_overrides','route','runtime_activation','execution_authorized'}


def checked_identity(identity):
    identity_key(identity)
    if any(normalize_identifier(value) != value for value in identity.values()):
        raise ValueError('Chat input identities must survive shared normalization unchanged.')
    return deepcopy(identity)


def checked_plan(value, scope):
    """Validate frozen structure, not current defaults, access or model readiness."""
    if (type(value) is not dict or set(value) != PLAN_FIELDS or value['schema'] != PLAN_SCHEMA
            or value['catalog_id'] != scope['catalog_id'] or value['chat_id'] != scope['chat_id']
            or not is_digest(value['settings_version']) or type(value['settings_revision']) is not int
            or value['settings_revision'] < 0 or value['runtime_activation'] is not False
            or value['execution_authorized'] is not False or type(value['effective']) is not dict):
        raise ValueError('Invalid or foreign frozen Chat settings plan.')
    effective=value['effective'];actual={}
    for key,item in effective.items():
        if type(item) is not dict or set(item) != {'value','source'} or item['source'] not in {'new_chat_default','provided_default','chat_override','request_override'}:
            raise ValueError('Invalid effective preference provenance.')
        actual[key]=item['value']
    if canonical(actual) != canonical(normalized_overrides(actual)) or 'auth.mode' not in actual:
        raise ValueError('Frozen effective settings must be canonical and include auth.')
    inherited=value['inherited_snapshot']
    if type(inherited) is not dict or set(inherited) != {'version','values','verified_current'} or inherited['verified_current'] is not False:
        raise ValueError('Invalid caller-default snapshot.')
    defaults=normalized_overrides(inherited['values']);request=normalized_overrides(value['request_overrides'])
    if canonical(defaults)!=canonical(inherited['values']) or canonical(request)!=canonical(value['request_overrides']):
        raise ValueError('Frozen overrides/defaults are not canonical.')
    if inherited['version'] is None:
        if defaults:raise ValueError('Provided defaults require a version.')
    elif type(inherited['version']) is not str or not 1<=len(inherited['version'])<=160 or any(ord(c)<32 for c in inherited['version']):
        raise ValueError('Invalid defaults version.')
    for key,item in effective.items():
        source=item['source'];item_value=item['value']
        if key in request:
            valid=source=='request_override' and item_value==request[key]
        elif source=='chat_override':valid=True
        elif key in defaults:valid=source=='provided_default' and item_value==defaults[key]
        else:valid=key=='auth.mode' and source=='new_chat_default' and item_value=='openai_chatgpt'
        if not valid:raise ValueError('Inconsistent frozen preference precedence.')
    if not set(request).issubset(effective) or not set(defaults).issubset(effective):raise ValueError('Frozen plan omits supplied settings.')
    auth=effective['auth.mode'];route=value['route']
    if route != dict(mode=auth['value'],source=auth['source'],requires_resolution=auth['value'] not in ROUTE_MODES,
                     access='not_checked',model_support='not_checked'):
        raise ValueError('Frozen route differs from effective preferences.')
    if route['mode'] not in ROUTE_MODES:raise ValueError('Resolve the advanced route before scoped input admission; no fallback.')
    return deepcopy(value)


def decode_input(text, scope):
    if type(text) is not str or not 1<=len(text)<=64000:raise ValueError('Scoped input payload exceeds recovery bounds.')
    value=json.loads(text,object_pairs_hook=_unique_object)
    fields={'schema','scope','message','plan','plan_sha256'}
    if type(value) is dict and value.get('schema')==CONTEXT_INPUT_SCHEMA:fields.add('context_reference')
    if type(value) is dict and value.get('schema')==READER_INPUT_SCHEMA:
        fields.add('reader_task')
        if 'context_reference' in value:fields.add('context_reference')
    if type(value) is dict and value.get('schema') in (WORKSPACE_INPUT_SCHEMA,EDIT_INPUT_SCHEMA):
        fields.add('workspace_task')
        if value['schema']==EDIT_INPUT_SCHEMA:fields.add('workspace_edit_task')
        if 'context_reference' in value:fields.add('context_reference')
    if (type(value) is not dict or set(value) != fields
            or value['schema'] not in (INPUT_SCHEMA,CONTEXT_INPUT_SCHEMA,READER_INPUT_SCHEMA,WORKSPACE_INPUT_SCHEMA,EDIT_INPUT_SCHEMA) or value['scope'] != scope
            or type(value['message']) is not dict or set(value['message']) != {'identity','text'}):
        raise ValueError('Invalid or foreign Chat input payload.')
    if 'context_reference' in value:context_reference(value['context_reference'])
    message=value['message'];checked_identity(message['identity'])
    if type(message['text']) is not str or not message['text'].strip() or len(message['text'])>64000:
        raise ValueError('Chat input text must be nonempty and bounded.')
    checked_plan(value['plan'],scope)
    if 'reader_task' in value:checked_reader_task(value['reader_task'],scope,message['identity'],value['plan'])
    if 'workspace_task' in value:checked_workspace_task(value['workspace_task'],scope,message['identity'],value['plan'])
    if 'workspace_edit_task' in value:
        from aurora_chat_workspace_edit_policy import checked_edit_task
        checked_edit_task(value['workspace_edit_task'],value['workspace_task'])
    if value['plan_sha256'] != hashlib.sha256(canonical(value['plan'])).hexdigest() or canonical(value).decode()!=text:
        raise ValueError('Chat payload or frozen plan digest is inconsistent.')
    return value


def validate_stored_input(row, scope):
    """Check identity, plan and frozen route for both inspection and acquisition."""
    value=decode_input(row['text'],scope)
    if value['message']['identity'] != row['original_identity'] or row['identity']['client_id'] != row['original_identity']['client_id']:
        raise ValueError('Scoped recovery identity differs from its original input.')
    checked_identity(row['identity'])
    if row.get('route_intent') != message_route_intent(value['plan']['route']['mode']):
        raise ValueError('Recovery route differs from its frozen Chat plan.')
    return value


def recorded_attempts(state):
    """Index verified transcript evidence once per observation or admission check."""
    attempts={}
    for turn_id,turn in state.get('turns',{}).items():
        anchor,last=turn['anchor'],turn['last']
        attempts.setdefault(anchor['entry_id'],[]).append((anchor,last['phase'],last['request_started'],turn_id))
    for name in ('reader_lifecycle','workspace_lifecycle'):
        for life in state.get(name,{}).values():
            binding=life['binding']
            outcome=life['terminal']['payload']['outcome'] if life['terminal'] else None
            attempts.setdefault(binding['entry_id'],[]).append((binding,outcome,bool(life['submitted']),None))
    return attempts


def delivery_disagreement(state, attempts, entry, row):
    """A restored queue cannot erase an original, later attempt or successful terminal."""
    original=state.get('inputs',{}).get(entry)
    if original and canonical(original['payload']['input']).decode()!=row['text']:
        return 'different_original'
    observed=attempts.get(entry,())
    if any(binding['attempt']>row['attempt'] for binding,_,_,_ in observed):return 'later_attempt'
    spent=None
    for binding,outcome,started,turn_id in observed:
        current=binding['attempt']==row['attempt']
        if outcome in ('accepted','proposed') and (not current or row['phase']!='responded'):
            return 'completed_attempt'
        # Ordinary delivery writes history before mirroring the terminal to
        # recovery. An exact submitted attempt may therefore be uncertain even
        # with an answer on disk. A deliberate later attempt supersedes it.
        if not current:continue
        if binding['identity']!=row['identity']:return 'different_attempt_identity'
        if outcome=='responded' and row['phase']!='responded':
            if (row['request_started'] and row['turn_id']==turn_id
                    and row['phase'] in ('submitted','uncertain','cancelled','failed')):
                return 'response_unacknowledged'
            return 'completed_attempt'
        if started and not row['request_started'] and (outcome not in ('cancelled','failed')
                or row['phase'] in ('held','queued','not_sent')):
            spent='submission_gap'
        elif row['phase'] in ('held','queued'):
            spent='attempt_already_recorded'
    return spent


def _check_token(token):
    """Use only the caller's pinned generation at the last pre-publication check."""
    if token is not None:
        if not isinstance(token,WorkToken):raise TypeError('Expected the originating work token.')
        token.check()


class ChatInputs:
    """One catalog-owned local queue; reopening restores evidence as held, not work.

    Explicit FIFO claims and cancel/retry use InputRecovery's existing state/
    version authority; this service never calls a provider. Closing drops volatile
    queue order and releases the owned lease; it does not erase durable input.
    """
    def __init__(self, catalog, chat_id, *, _permit=None):
        from aurora_chat_catalog import ChatCatalog
        if not isinstance(catalog,ChatCatalog) or not catalog.allow_settings:
            raise TypeError('Use a ChatCatalog with settings plans enabled.')
        self.catalog=catalog;self.chat_id=chat_id;self.closed=False;self.faulted=False
        self._pending=deque();self._recovery=None;self._active_claim=None
        with catalog._lock:
            existing=catalog._inputs.get(chat_id)
            if existing is not None and not existing.closed:raise ChatCatalogBlocked('Use the existing Chat input owner.')
            row=catalog.inspect(chat_id)
            if row['status']!='created':raise ChatCatalogBlocked('Chat allocation is not confirmed.')
            self.scope=dict(catalog_id=row['catalog_id'],chat_id=chat_id)
            self.root=Path(row['metadata']['slots']['queue']['path'])
            self.path=self.root/'chat-input-recovery.json'
            if chat_id in catalog._managed and not (self.path.exists() and self.path.with_suffix('.lock').exists()):
                catalog._authorize_chat(chat_id, 'init_queue', _permit)
            for path in (self.path,self.path.with_suffix('.lock')):
                if os.path.lexists(path):ordinary(path)
            try:
                self._recovery=InputRecovery(self.path,binding_id=hashlib.sha256(canonical(self.scope)).hexdigest(),entry_validator=self._validate_row)
                self._guard_id=_file_id(self.path.with_suffix('.lock'),directory=False)
                catalog._inputs[chat_id]=self
            except BaseException:
                self.close()
                raise

    def _validate_row(self, row):
        validate_stored_input(row,self.scope)

    def _ensure(self):
        if self.closed or self.faulted:raise ChatCatalogBlocked('Chat input owner is closed/faulted; reopen to inspect.')
        self.catalog._refresh()
        self._check_lease()

    def _check_lease(self):
        if _file_id(self.path.with_suffix('.lock'),directory=False)!=self._guard_id:
            raise ChatCatalogBlocked('Chat input lease changed.')
        if os.path.lexists(self.path):ordinary(self.path)
        self._recovery.require_open()
        if self.chat_id in self.catalog._managed and self._recovery.rows:
            # A managed task may never roll back to an earlier dispatchable envelope.
            from aurora_input_recovery import decode_recovery_document, MAX_BYTES, SCHEMA
            with self.path.open('rb') as stream:
                saved = decode_recovery_document(stream.read(MAX_BYTES + 1))
            expected = dict(schema_version=SCHEMA, binding_id=self._recovery.binding_id, rows=self._recovery.rows)
            if canonical(saved) != canonical(expected):
                raise ChatCatalogBlocked('Reviewer recovery evidence changed outside its owner.')

    def _row(self, entry_id, version=None):
        self._ensure()
        return self._lookup(entry_id,version)

    def _row_after_history(self, history, entry_id, version):
        """Immediately after this Chat's verified read, still under its catalog lock."""
        if (self.closed or self.faulted or history.closed or history.faulted
                or history.catalog is not self.catalog or history.scope!=self.scope
                or self.catalog._inputs.get(self.chat_id) is not self):
            raise ChatCatalogBlocked('Workspace history and input owners differ or closed.')
        self._check_lease()
        return self._lookup(entry_id,version)

    def _lookup(self, entry_id, version):
        row=self._recovery.rows.get(entry_id)
        if row is None:raise KeyError(entry_id)
        if version is not None and self._recovery.version(entry_id,row)!=version:
            raise ValueError('Input changed or owner restarted; inspect again.')
        return row

    def _receipt(self, entry_id, row, action):
        value=decode_input(row['text'],self.scope)
        workspace=value.get('workspace_task');selection=workspace['selection'] if workspace else None
        return dict(schema=RECEIPT_SCHEMA,scope=deepcopy(self.scope),action=action,entry_id=entry_id,
            version=self._recovery.version(entry_id,row),original_identity=deepcopy(row['original_identity']),
            identity=deepcopy(row['identity']),phase=row['phase'],attempt=row['attempt'],text_chars=len(value['message']['text']),
            plan_sha256=value['plan_sha256'],route_intent=deepcopy(row['route_intent']),
            request_started=row['request_started'],turn_id=row['turn_id'],sequence=row['sequence'],
            in_session_queue=entry_id in self._pending,replay_attempted=False,execution_authorized=False,
            note='Recovery-state evidence only; not a model response or remote-cancellation confirmation.',
            **({'context_reference':deepcopy(value['context_reference'])} if 'context_reference' in value else {}),
            **(dict(reader_task=deepcopy(value['reader_task']),
                    reader_attempt=reader_attempt(self.scope,value,row,self._recovery.epoch),
                    reader_execution='explicit_run_reader_required') if 'reader_task' in value else {}),
            **(dict(workspace_task=dict(schema=workspace['schema'],task_id=workspace['task_id'],
                    selection_sha256=workspace['selection_sha256'],selection_revision=selection['revision'],
                    source_count=len(selection['manifest']['entries']),policy=deepcopy(selection['policy']),verification=selection['verification']),
                    workspace_attempt=workspace_attempt(self.scope,value,row,self._recovery.epoch),
                    workspace_execution='explicit_run_edit_proposal_only' if 'workspace_edit_task' in value else 'explicit_run_workspace_only') if workspace else {}),
            **(dict(workspace_edit_task=deepcopy(value['workspace_edit_task']),edit_application='not_enabled') if 'workspace_edit_task' in value else {}))

    def confirmed_response_turns(self, history_state):
        """Confirm reducer-verified ordinary history against this recovery owner.

        Read-only projection evidence, never a retry or execution grant. Compact
        receipts retain attempt/content/route identity; absent evidence stays absent.
        """
        from aurora_message_routes import message_route_digest
        with self.catalog._lock:
            self._ensure()
            with self._recovery.lock:
                accepted=set();archived=None
                for turn_id,turn in history_state['turns'].items():
                    if turn['last']['phase']!='responded':continue
                    anchor=turn['anchor'];entry=anchor['entry_id']
                    value=history_state['inputs'][entry]['payload']['input']
                    if value['scope']!=self.scope or identity_key(value['message']['identity'])!=entry:
                        raise ValueError('Foreign response projection input.')
                    text=canonical(value).decode();route=message_route_intent(value['plan']['route']['mode'])
                    row=self._recovery.rows.get(entry)
                    if row is not None:
                        if (row['phase']=='responded' and row['attempt']==anchor['attempt']
                                and row['identity']==anchor['identity'] and row['turn_id']==turn_id
                                and row['sequence']==turn['last']['sequence'] and row['request_started']
                                and row['text']==text and row.get('route_intent')==route):
                            accepted.add(turn_id)
                        continue
                    receipt=self._recovery.tombstones.get(entry)
                    if receipt is None:
                        if archived is None:archived=self._recovery._verified_archive_index()
                        receipt=archived.get(entry)
                    if (receipt is not None and receipt['phase']=='responded'
                            and receipt['attempt']==anchor['attempt'] and receipt['text_chars']==len(text)
                            and receipt['text_sha256']==hashlib.sha256(text.encode('utf-8')).hexdigest()
                            and receipt.get('route_sha256')==message_route_digest(route)):
                        accepted.add(turn_id)
                return accepted

    def enqueue(self, text, *, identity, plan, context=None, reader_policy=None, workspace_selection=None, workspace_edit_selection=None, check=lambda:None, _permit=None, work_token=None):
        if type(plan) is not ChatSettingsPlan:raise TypeError('Use a frozen ChatSettingsPlan.')
        if reader_policy is not None and workspace_selection is not None:raise ValueError('Choose one explicit reader profile; profiles are not merged.')
        if workspace_edit_selection is not None and workspace_selection is None:raise ValueError('Edit requires an exact workspace read selection.')
        identity=checked_identity(identity);view=checked_plan(plan.to_dict(),self.scope)
        from aurora_chat_settings import validate_new_effort
        validate_new_effort(view['effective'])
        if canonical(view) != plan._encoded:raise ValueError('Plan encoding is not canonical.')
        value=dict(schema=INPUT_SCHEMA,scope=deepcopy(self.scope),message=dict(identity=identity,text=text),
                   plan=view,plan_sha256=plan.sha256)
        if context is not None:value.update(schema=CONTEXT_INPUT_SCHEMA,context_reference=context_reference(context))
        if reader_policy is not None:
            value.update(schema=READER_INPUT_SCHEMA,reader_task=reader_task(self.scope,identity,reader_policy))
        if workspace_selection is not None:
            value.update(schema=WORKSPACE_INPUT_SCHEMA,workspace_task=workspace_task(self.scope,identity,workspace_selection))
        if workspace_edit_selection is not None:
            from aurora_chat_workspace_edit_policy import edit_task
            value.update(schema=EDIT_INPUT_SCHEMA,workspace_edit_task=edit_task(value['workspace_task'],workspace_edit_selection))
        if type(text) is not str or not text.strip() or len(text)>64000:raise ValueError('Nonempty bounded Chat text required.')
        wire=canonical(value).decode();decode_input(wire,self.scope)
        key=identity_key(identity);route=message_route_intent(view['route']['mode'])
        with self.catalog._lock:
            self._ensure()
            self.catalog._authorize_chat(self.chat_id, 'enqueue', _permit)
            duplicate=key in self._recovery.rows or key in self._recovery.tombstones
            if not duplicate:
                def verify_plan(*,admitting=False):
                    inherited=view['inherited_snapshot']
                    current=self.catalog.settings.plan(self.chat_id,
                        inherited_values=inherited['values'] if inherited['version'] is not None else None,
                        inherited_version=inherited['version'],request_overrides=view['request_overrides'])
                    if current._encoded!=plan._encoded:raise ValueError('Chat preferences changed; prepare a fresh input plan.')
                    if admitting and self.chat_id not in self.catalog._managed:
                        # An incomplete restore can drop a row or a compact receipt.
                        # A retained original still reserves its exact input identity.
                        from aurora_chat_history import existing_history_state
                        _,state=existing_history_state(self.catalog,self.chat_id)
                        if state and key in state['inputs'] and key not in self._recovery.rows and key not in self._recovery.tombstones:
                            raise ChatCatalogBlocked('Input original retained without its queue receipt. Inspect the original. No readmission.')
                        if context is not None:
                            if not state:raise ValueError('Selected Chat context is unavailable.')
                            selected_context(state,value['context_reference'])
                    elif context is not None:self.catalog.open_history(self.chat_id).read_context(value['context_reference'])
                verify_plan();check();self._ensure();verify_plan(admitting=True)
            _check_token(work_token)
            if duplicate:
                admitted=self._recovery.admit(wire,identity,route_intent=route)
            else:
                try:
                    admitted=self._recovery.admit(wire,identity,route_intent=route)
                    if admitted:self._pending.append(key)
                except BaseException:
                    self.faulted=True
                    raise
            row=self._recovery.rows.get(key)
            receipt=self._receipt(key,row,'admitted' if admitted else 'duplicate') if row else dict(
                schema=RECEIPT_SCHEMA,scope=deepcopy(self.scope),entry_id=key,action='duplicate_compacted',
                body_available=False,replay_attempted=False,execution_authorized=False)
            return dict(queued_now=admitted,duplicate_suppressed=not admitted,receipt=receipt)

    def inspect(self, *, offset=0, limit=30):
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:raise ValueError('Use nonnegative offset and limit1..100.')
        with self.catalog._lock:
            self._ensure();items=list(self._recovery.rows.items());selected=items[offset:offset+limit]
            return dict(scope=deepcopy(self.scope),total=len(items),offset=offset,omitted_after=max(0,len(items)-offset-limit),
                entries=[self._receipt(key,row,'inspect') for key,row in selected],pending_count=len(self._pending),runtime_activation=self._active_claim is not None)

    def pending(self, *, limit=30):
        if type(limit) is not int or not 1<=limit<=100:raise ValueError('Use limit1..100.')
        with self.catalog._lock:
            self._ensure();keys=list(self._pending)
            return dict(scope=deepcopy(self.scope),total=len(keys),omitted_after=max(0,len(keys)-limit),
                entries=[self._receipt(key,self._row(key),'pending') for key in keys[:limit]])

    def read(self, entry_id, version):
        if not is_digest(version):raise ValueError('Exact observed recovery entry version required.')
        with self.catalog._lock:
            row=self._row(entry_id,version)
            return deepcopy(decode_input(row['text'],self.scope))

    def reader_binding(self, entry_id, version):
        """Inspect one exact reader attempt; no claim, task restoration or execution."""
        with self.catalog._lock:
            value=self.read(entry_id,version);row=self._row(entry_id,version)
            if 'reader_task' not in value:raise ValueError('Plain text input has no reader task.')
            return reader_attempt(self.scope,value,row,self._recovery.epoch)

    def workspace_binding(self, entry_id, version):
        """Inspect one exact workspace attempt; not a claim or dispatch grant."""
        with self.catalog._lock:
            value=self.read(entry_id,version);row=self._row(entry_id,version)
            if 'workspace_task' not in value or 'workspace_edit_task' in value:raise ValueError('Input has no read-only workspace task.')
            return workspace_attempt(self.scope,value,row,self._recovery.epoch)

    def workspace_edit_binding(self, entry_id, version):
        """Exact edit-generation claim identity; no write or runtime activation."""
        with self.catalog._lock:
            value=self.read(entry_id,version);row=self._row(entry_id,version)
            if 'workspace_edit_task' not in value:raise ValueError('Explicit edit input required.')
            return workspace_attempt(self.scope,value,row,self._recovery.epoch)

    def _guard_repeat(self,entry_id,version,*,retry=False,allow_uncertain=False):
        """Refuse rollback before changing the queue. Managed reviewers own a stricter journal."""
        if self.chat_id in self.catalog._managed:return
        from aurora_chat_history import existing_history_state
        _,state=existing_history_state(self.catalog,self.chat_id)
        row=self._row(entry_id,version)
        if state is None:return
        issue=delivery_disagreement(state,recorded_attempts(state),entry_id,row)
        if not issue:return
        if retry and issue=='attempt_already_recorded':return
        if retry and issue in ('submission_gap','response_unacknowledged'):
            if allow_uncertain:return
            raise ValueError('Prior submission evidence requires explicit allow_uncertain. Inspect the original first.')
        raise ChatCatalogBlocked('Queue and Chat history disagree ('+issue+'). Inspect the original. No repeat delivery.')

    def claim(self, entry_id, version, *, reader_binding=None, workspace_binding=None, workspace_edit_binding=None, _permit=None, work_token=None):
        """Consume only the exact current FIFO head after durable claim publication."""
        if not is_digest(version):raise ValueError('Exact observed recovery entry version required.')
        with self.catalog._lock:
            row=self._row(entry_id,version)
            value=decode_input(row['text'],self.scope)
            selected_workspace=(workspace_attempt(self.scope,value,row,self._recovery.epoch) if 'workspace_task' in value else None)
            editing='workspace_edit_task' in value
            supplied=workspace_edit_binding if editing else workspace_binding
            if (editing and workspace_binding is not None) or (not editing and workspace_edit_binding is not None):raise ValueError('Read and edit claims are separate.')
            if selected_workspace is not None and supplied is None:
                raise ChatCatalogBlocked('Workspace inputs require their exact explicit claim binding; ordinary Run is unavailable.')
            if canonical(supplied)!=canonical(selected_workspace):raise ValueError('Exact workspace attempt binding required.')
            expected=(reader_attempt(self.scope,value,row,self._recovery.epoch) if 'reader_task' in value else None)
            if canonical(reader_binding)!=canonical(expected):
                raise ValueError('Exact reader attempt binding required; plain claims cannot consume reader tasks.')
            if self._active_claim is not None or not self._pending or self._pending[0]!=entry_id or row['phase']!='queued':
                raise ChatCatalogBlocked('Select the queued FIFO head with no active Chat claim.')
            self.catalog._authorize_chat(self.chat_id, 'claim', _permit)
            self._guard_repeat(entry_id,version)
            _check_token(work_token)
            claim=ChatInputClaim(self,entry_id,deepcopy(row['identity']),row['attempt'],reader_binding=expected,workspace_binding=selected_workspace)
            try:
                accepted=self._recovery.claim([claim.identity])
                if accepted!={identity_key(claim.identity)}:raise ChatCatalogBlocked('Input was not claimed.')
            except BaseException:
                self.faulted=True
                raise
            claim.workspace_edit=editing
            claim._workspace_edit_task=canonical(value.get('workspace_edit_task'))
            self._pending.popleft();self._active_claim=claim
            return claim

    def cancel(self, entry_id, version, *, work_token=None):
        return self._act(entry_id,version,retry=False,allow_uncertain=False,work_token=work_token)

    def retry(self, entry_id, version, *, allow_uncertain=False, work_token=None):
        return self._act(entry_id,version,retry=True,allow_uncertain=allow_uncertain,work_token=work_token)

    def _act(self, entry_id, version, *, retry, allow_uncertain, _permit=None, work_token=None):
        if not is_digest(version):raise ValueError('Exact observed recovery entry version required.')
        if type(allow_uncertain) is not bool:raise ValueError('Uncertain retry acknowledgement must be Boolean.')
        with self.catalog._lock:
            row=self._row(entry_id,version)
            self.catalog._authorize_chat(self.chat_id, 'requeue' if retry else 'cancel', _permit)
            if retry and row['phase'] in ('held','uncertain','cancelled','failed','not_sent'):
                self._guard_repeat(entry_id,version,retry=True,allow_uncertain=allow_uncertain)
            _check_token(work_token)
            try:
                row=self._recovery.act(entry_id,version,retry=retry,allow_uncertain=allow_uncertain,route_intent_supported=True)
                self._pending=deque(k for k in self._pending if k!=entry_id)
                if retry:self._pending.append(entry_id)
            except ValueError:raise
            except BaseException:
                self.faulted=True
                raise
            return self._receipt(entry_id,row,'retried' if retry else 'cancelled')

    def close(self):
        with self.catalog._lock:
            self.closed=True;self._pending.clear()
            if self._recovery is not None:self._recovery.close();self._recovery=None


class ChatInputClaim:
    """Session-only queue capability; no provider call or automatic replay."""
    def __init__(self, owner, entry_id, identity, attempt, *, reader_binding=None, workspace_binding=None):
        self.owner=owner;self.entry_id=entry_id;self.identity=identity;self.attempt=attempt;self.closed=False
        self._reader_binding=canonical(reader_binding)
        self._workspace_binding=canonical(workspace_binding)
        self.workspace_edit=False
        self._workspace_edit_task=canonical(None)

    @property
    def reader_binding(self):
        return json.loads(self._reader_binding)

    @property
    def workspace_binding(self):
        return json.loads(self._workspace_binding)

    def check(self, *, expected_version=None):
        with self.owner.catalog._lock:
            row=self.owner._row(self.entry_id,expected_version)
            self._validate_claim(row)
            return row

    def _validate_claim(self, row):
        """Validate an exact, version-checked row under this claim owner's lock."""
        if (self.closed or self.owner._active_claim is not self or row['identity']!=self.identity
                or row['attempt']!=self.attempt):
            raise ChatCatalogBlocked('Chat claim expired or changed.')
        value=decode_input(row['text'],self.owner.scope)
        if self.workspace_edit!=('workspace_edit_task' in value) or self._workspace_edit_task!=canonical(value.get('workspace_edit_task')):
            raise ChatCatalogBlocked('Claim edit selection/profile changed.')
        expected=(reader_attempt(self.owner.scope,value,row,self.owner._recovery.epoch) if 'reader_task' in value else None)
        if canonical(expected)!=self._reader_binding:raise ChatCatalogBlocked('Reader claim scope/owner changed.')
        expected_workspace=(workspace_attempt(self.owner.scope,value,row,self.owner._recovery.epoch) if 'workspace_task' in value else None)
        if canonical(expected_workspace)!=self._workspace_binding:raise ChatCatalogBlocked('Workspace claim scope/owner changed.')

    def delivery(self, references, phase, turn_id, sequence, request_started):
        with self.owner.catalog._lock:
            self.check()
            if references!=[self.identity]:raise ValueError('Foreign claim delivery identity.')
            if self.reader_binding is not None or self.workspace_binding is not None:
                raise ChatCatalogBlocked('Reader task delivery requires its own result lifecycle; text delivery is disabled.')
            try:
                self.owner._recovery.delivery(references,phase,turn_id,sequence,request_started)
                row=self.check()
                if (row['phase'],row['turn_id'],row['sequence'],row['request_started'])!=(phase,turn_id,sequence,request_started):
                    raise ChatCatalogBlocked('Delivery did not publish to the exact current claim.')
            except BaseException:
                self.owner.faulted=True
                raise

    def close(self):
        with self.owner.catalog._lock:
            if self.closed:return
            try:
                if not self.owner.closed and not self.owner.faulted:
                    self.check()
                    self.owner._recovery.abandon_claims([self.identity])
            except BaseException:
                self.owner.faulted=True
                raise
            finally:
                self.closed=True
                if self.owner._active_claim is self:self.owner._active_claim=None

    def _reader_progress(self,phase,turn_id,sequence,request_started):
        """Mirror a reader lifecycle boundary; ordinary text delivery stays separate."""
        with self.owner.catalog._lock:
            row=self.check()
            if (self.reader_binding is None or phase not in {'preparing','prepared','submitted','responded','failed','cancelled','not_sent'}
                    or type(sequence) is not int or sequence<=row['sequence'] or type(request_started) is not bool
                    or (row['request_started'] and not request_started)):
                raise ValueError('Invalid reader recovery progression.')
            try:
                self.owner._recovery.delivery([self.identity],phase,turn_id,sequence,request_started)
                observed=self.check()
                if (observed['phase'],observed['turn_id'],observed['sequence'],observed['request_started'])!=(phase,turn_id,sequence,request_started):
                    raise ChatCatalogBlocked('Reader recovery publication is not confirmed for this claim.')
            except BaseException:self.owner.faulted=True;raise

    def _workspace_progress(self,phase,turn_id,sequence,request_started,*,expected_version):
        """Publish one exact claim-owned transition and return its verified version."""
        with self.owner.catalog._lock:
            row=self.check();self.owner._row(self.entry_id,expected_version)
            if (self.workspace_binding is None or self.reader_binding is not None
                    or phase not in {'preparing','prepared','submitted','responded','failed','cancelled','not_sent'}
                    or type(sequence) is not int or sequence<=row['sequence'] or type(request_started) is not bool
                    or row['request_started'] and not request_started):
                raise ValueError('Invalid workspace recovery progression.')
            try:
                self.owner._recovery.delivery([self.identity],phase,turn_id,sequence,request_started)
                observed=self.check()
                if (observed['phase'],observed['turn_id'],observed['sequence'],observed['request_started'])!=(phase,turn_id,sequence,request_started):
                    raise ChatCatalogBlocked('Workspace recovery publication unconfirmed.')
                return self.owner._receipt(self.entry_id,observed,'workspace_progress')
            except BaseException:self.owner.faulted=True;raise
