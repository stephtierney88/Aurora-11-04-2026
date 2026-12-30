"""Chat-bound originals and first-turn evidence over the existing TranscriptStore.

Explicit recording only: no history injection, provider dispatch, queue mutation or
completion of commands. Stable event IDs give duplicate readback after lost acks.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import re

from aurora_agent_storage import _file_id, _publish_new, _read
from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_inputs import checked_identity, decode_input
from aurora_delivery_receipts import (TURN_PHASES, TERMINAL_PHASES, bind_response_origin,
    validate_response_origin, response_content_digest)
from aurora_execution_history import canonical
from aurora_input_recovery import identity_key, is_digest
from aurora_message_routes import message_route_intent
from aurora_provider_failures import failure_snapshot
from aurora_chat_context import (normalize_context, context_version, checked_context_version,
    context_view, selected_context)
from aurora_transcript_store import TranscriptStore, digest, verify_event

SCHEMA = 'aurora.chat-history.v1'
MARKER = '.aurora-chat-history.json'
MAX_EVENTS = 512
MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 64000
NOTICE = 'Explicit historical evidence; no context restoration, dispatch or command-completion claim.'
DELIVERY_FIELDS = {'delivery_schema','inference_request_id','sequence','phase','requested_model',
    'provider_model','request_started','remote_cancellation_confirmed','reason','route_intent','resolved_auth_mode'}
EVENT_TAGS = {'chat_history_scope':'scope','chat_input_original':'input','chat_turn_delivery':'delivery',
    'chat_response_original':'response','chat_context_revision':'context',
    'chat_reader_response':'reader_response','chat_reader_call':'reader_call','chat_reader_result':'reader_result',
    'chat_reader_request':'reader_request','chat_reader_submitted':'reader_submitted',
    'chat_reader_final':'reader_final','chat_reader_terminal':'reader_terminal',
    'chat_workspace_response':'workspace_response','chat_workspace_call':'workspace_call','chat_workspace_result':'workspace_result',
    'chat_workspace_request':'workspace_request','chat_workspace_submitted':'workspace_submitted',
    'chat_workspace_final':'workspace_final','chat_workspace_terminal':'workspace_terminal',
    'chat_workspace_edit_candidate':'workspace_edit_candidate',
    'chat_workspace_edit_application':'workspace_edit_application',
    'chat_workspace_edit_application_result':'workspace_edit_application_result'}


def event_identity(scope, kind, key):
    return 'h-' + digest([scope,kind,key])


def context_revision_payload(scope, before, config, request_id, reference_copy=None):
    """Build the exact next immutable revision for size review and publication."""
    revision=before['revision']+1
    payload=dict(schema=SCHEMA,scope=deepcopy(scope),request_id=request_id,
        expected_version=before['version'],revision=revision,
        version=context_version(scope,revision,config),config=config)
    if reference_copy is not None:payload['reference_copy']=deepcopy(reference_copy)
    return payload


def delivery_evidence(value):
    if (type(value) is not dict or set(value) not in (DELIVERY_FIELDS,DELIVERY_FIELDS|{'provider_failure'})
            or type(value['delivery_schema']) is not int or value['delivery_schema'] != 1
            or type(value['inference_request_id']) is not str
            or not re.fullmatch(r'turn-[0-9a-f]{32}',value['inference_request_id'])
            or type(value['sequence']) is not int or value['sequence']<1
            or value['phase'] not in TURN_PHASES or type(value['request_started']) is not bool
            or value['remote_cancellation_confirmed'] is not False):
        raise ValueError('Invalid scoped delivery evidence.')
    for key,limit in (('reason',500),('requested_model',256),('provider_model',256),('resolved_auth_mode',40)):
        if type(value[key]) is not str or len(value[key])>limit:raise ValueError('Unbounded delivery metadata.')
    if 'provider_failure' in value and (not value['provider_failure'] or failure_snapshot(value['provider_failure'])!=value['provider_failure']):
        raise ValueError('Invalid typed provider failure.')
    return deepcopy(value)


def existing_history_state(catalog,chat_id):
    """One locked observation of an ordinary Chat. Never initialize missing history."""
    with catalog._lock:
        catalog.require_ordinary(chat_id)
        row=catalog._rows.get(chat_id)
        if not catalog.allow_settings or not row or row['status']!='created':
            raise ChatCatalogBlocked('Choose a confirmed ordinary Chat in this catalog.')
        root=Path(row['metadata']['slots']['history']['path'])
        scope=dict(catalog_id=row['catalog_id'],chat_id=chat_id)
        if not os.path.lexists(root/MARKER):
            existing=catalog._histories.get(chat_id)
            if (existing is not None and not existing.closed) or any(root.iterdir()):
                raise ChatCatalogBlocked('Incomplete history ownership. Inspect existing evidence.')
            return scope,None
        return scope,catalog.open_history(chat_id,_existing_only=True)._load()


class ChatHistory:
    """One catalog-owned, bounded immutable transcript; no live history owner switch."""
    def __init__(self, catalog, chat_id, *, _permit=None, _existing_only=False):
        from aurora_chat_catalog import ChatCatalog
        if not isinstance(catalog,ChatCatalog) or not catalog.allow_settings:
            raise TypeError('Use a ChatCatalog with scoped settings/input enabled.')
        self.catalog=catalog;self.chat_id=chat_id;self.closed=False;self.faulted=False;self._responses=None
        with catalog._lock:
            existing=catalog._histories.get(chat_id)
            if existing is not None and not existing.closed:raise ChatCatalogBlocked('Use the existing history owner.')
            row=catalog.inspect(chat_id)
            if row['status']!='created':raise ChatCatalogBlocked('Chat allocation is not confirmed.')
            self.scope=dict(catalog_id=row['catalog_id'],chat_id=chat_id)
            self.root=Path(row['metadata']['slots']['history']['path'])
            self._store=TranscriptStore(self.root);self.marker=self.root/MARKER
            header=dict(schema=SCHEMA,scope=self.scope,coverage='explicit_records_only')
            try:
                if not os.path.lexists(self.marker):
                    if _existing_only:raise ChatCatalogBlocked('History marker changed during inspection.')
                    catalog._authorize_chat(chat_id, 'init_history', _permit)
                    if any(os.path.lexists(Path(str(self._store.path)+suffix)) for suffix in ('','-wal','-shm','-journal')):
                        raise ChatCatalogBlocked('History initialization is unconfirmed; preserve existing files.')
                    self._store.append(chat_id,'chat_history_scope',header,event_id=event_identity(self.scope,'scope',''),expected_head='')
                    self._marker=dict(schema=SCHEMA,scope=self.scope,database_id=_file_id(self._store.path,directory=False))
                    _publish_new(self.marker,self._marker)
                else:self._marker=_read(self.marker)
                if (set(self._marker)!={'schema','scope','database_id'} or self._marker['schema']!=SCHEMA
                        or self._marker['scope']!=self.scope):raise ChatCatalogBlocked('Foreign history binding.')
                self._load()
                catalog._histories[chat_id]=self
            except BaseException:
                self.close();raise

    def _ensure(self):
        if self.closed or self.faulted:raise ChatCatalogBlocked('History owner closed/faulted; reopen and inspect.')
        self.catalog._refresh()
        if (_read(self.marker)!=self._marker
                or _file_id(self._store.path,directory=False)!=self._marker['database_id']):
            raise ChatCatalogBlocked('History binding or physical database changed.')

    def _apply(self, state, event):
        """Validate each event in order, also used before publishing a candidate."""
        kind=event['kind'];p=event['payload'];scope=self.scope
        if type(p) is not dict or p.get('schema')!=SCHEMA or p.get('scope')!=scope:
            raise ValueError('Foreign or invalid history payload.')
        if kind=='chat_history_scope':
            if state['events'] or p!=dict(schema=SCHEMA,scope=scope,coverage='explicit_records_only'):
                raise ValueError('Invalid history scope header.')
            key='';operation=''
        elif kind=='chat_input_original':
            if set(p)!={'schema','scope','entry_id','input'}:raise ValueError('Invalid input original fields.')
            original=decode_input(canonical(p['input']).decode(),scope)
            key=identity_key(original['message']['identity']);operation=key
            if p['entry_id']!=key or key in state['inputs']:raise ValueError('Ambiguous input original.')
            if 'context_reference' in original:selected_context(state,original['context_reference'])
            state['inputs'][key]=event
        elif kind=='chat_context_revision':
            from aurora_chat_catalog import _request_id
            fields={'schema','scope','request_id','expected_version','revision','version','config'}
            if set(p) not in (fields,fields|{'reference_copy'}):
                raise ValueError('Invalid context revision fields.')
            key=_request_id(p['request_id']);operation=key
            previous=state['context_latest']
            before=previous['payload'] if previous else context_view(scope)
            if (type(p['revision']) is not int or p['revision']!=before['revision']+1
                    or p['expected_version']!=before['version']
                    or p['version']!=checked_context_version(scope,p['revision'],p['config'])
                    or key in state['context_requests']):
                raise ValueError('Context revision has stale lineage or repeated identity.')
            if 'reference_copy' in p:
                from aurora_chat_context_sharing import validate_copy_record
                validate_copy_record(scope,before['config'],p,catalog=self.catalog)
            state['context_latest']=event;state['contexts'][event['event_id']]=event
            state['context_requests'][key]=event
        elif kind in ('chat_turn_delivery','chat_response_original'):
            field='evidence' if kind=='chat_turn_delivery' else 'row'
            if set(p)!={'schema','scope','entry_id','input_event_id','identity','attempt',field}:
                raise ValueError('Invalid turn original fields.')
            original=state['inputs'].get(p['entry_id'])
            if original is None or p['input_event_id']!=original['event_id']:raise ValueError('Missing exact input original.')
            checked_identity(p['identity']);source=original['payload']['input']
            if 'workspace_task' in source:raise ValueError('Workspace tasks cannot publish legacy text-turn completion.')
            if 'reader_task' in source:raise ValueError('Reader tasks cannot publish legacy text-turn completion.')
            if (type(p['attempt']) is not int or p['attempt']<1
                    or p['identity']['client_id']!=source['message']['identity']['client_id']
                    or (p['attempt']==1 and p['identity']!=source['message']['identity'])):
                raise ValueError('Invalid recorded attempt identity.')
            anchor={k:p[k] for k in ('entry_id','input_event_id','identity','attempt')}
            if kind=='chat_turn_delivery':
                evidence=delivery_evidence(p[field]);turn=evidence['inference_request_id'];sequence=evidence['sequence']
                route=message_route_intent(source['plan']['route']['mode'])
                if evidence['route_intent']!=route or evidence['resolved_auth_mode'] not in ('',route['mode']):
                    raise ValueError('Delivery route differs from frozen input plan.')
                old=state['turns'].get(turn);phase=evidence['phase']
                if old is None:
                    attempt_key=identity_key(p['identity'])
                    if sequence!=1 or phase!='preparing' or attempt_key in state['attempts']:
                        raise ValueError('First-turn evidence must start once at preparing/sequence1.')
                    state['attempts'][attempt_key]=turn
                elif old['anchor']!=anchor or old['last']['phase'] in TERMINAL_PHASES or sequence!=old['last']['sequence']+1:
                    raise ValueError('Turn evidence changed identity, ended or skipped a sequence.')
                started=phase=='submitted' or bool(old and old['last']['request_started'])
                order={'preparing':0,'prepared':1,'submitted':2}
                if (evidence['request_started']!=started or (phase=='responded' and not started)
                        or (phase=='not_sent' and started) or (old and phase in order
                        and order[phase]<order.get(old['last']['phase'],0))):
                    raise ValueError('Inconsistent delivery progression.')
                state['turns'][turn]=dict(anchor=anchor,last=evidence)
                key=[turn,sequence];operation=turn
            else:
                row=p[field]
                if type(row) is not dict or set(row)!={'role','content','response_origin'} or row['role']!='assistant':
                    raise ValueError('Expected an exact assistant text original.')
                if type(row['content']) is not str or not row['content'] or len(canonical(row))>MAX_TEXT:
                    raise ValueError('Response text exceeds bound or is empty.')
                origin=validate_response_origin(row['response_origin'],bound=True);turn=origin['inference_request_id']
                prior=state['turns'].get(turn)
                if (origin['content_sha256']!=response_content_digest(row['content']) or origin['request_started'] is not True
                        or prior is None or prior['anchor']!=anchor or prior['last']['phase'] not in ('submitted','responded')
                        or (origin['request_phase']=='responded' and prior['last']['phase']!='responded') or turn in state['responses']):
                    raise ValueError('Response has no matching submitted turn or exact content binding.')
                state['responses'][turn]=event;key=turn;operation=turn
        elif kind in ('chat_reader_response','chat_reader_call','chat_reader_result'):
            from aurora_chat_reader import apply_reader_event
            key,operation=apply_reader_event(state,event,scope)
        elif kind in ('chat_reader_request','chat_reader_submitted','chat_reader_final','chat_reader_terminal'):
            from aurora_chat_reader_lifecycle import apply_reader_lifecycle
            key,operation=apply_reader_lifecycle(state,event,scope)
        elif kind in ('chat_workspace_edit_application','chat_workspace_edit_application_result'):
            from aurora_chat_edit_application_history import apply_application_event
            key,operation=apply_application_event(state,event,scope)
        elif kind in ('chat_workspace_response','chat_workspace_call','chat_workspace_result'):
            from aurora_chat_workspace_results import apply_workspace_event
            key,operation=apply_workspace_event(state,event,scope)
        elif kind in ('chat_workspace_request','chat_workspace_submitted','chat_workspace_final','chat_workspace_terminal','chat_workspace_edit_candidate'):
            from aurora_chat_workspace_lifecycle import apply_workspace_lifecycle
            key,operation=apply_workspace_lifecycle(state,event,scope)
        else:raise ValueError('Unsupported scoped history event.')
        tag=EVENT_TAGS[kind]
        if event['event_id']!=event_identity(scope,tag,key) or event['operation_id']!=operation:
            raise ValueError('History event identity differs from its content binding.')
        state['events'].append(event)

    def _read_chain(self, state=None, *, absent_event_id=None):
        """Verify every row in one fresh transaction. Only a full load builds state."""
        self._ensure()
        with self._store.connection() as db:
            db.execute('BEGIN')
            # UTF-8 databases can count stored bytes directly. Preserve the text
            # preflight for other encodings and enforce UTF-8 bytes on every row.
            if db.execute('PRAGMA encoding').fetchone()[0]=='UTF-8':
                total,size=db.execute('SELECT count(*),coalesce(sum(length(CAST(payload AS BLOB))),0) FROM events').fetchone()
            else:
                total,size=db.execute('SELECT count(*),coalesce(sum(length(payload)),0) FROM events').fetchone()
            if not 1<=total<=MAX_EVENTS or size>MAX_BYTES:raise ValueError('Scoped history is missing or exceeds its verification bound.')
            previous='';used=0
            # The existing primary key spans (conversation_id,seq). Keep the
            # unfiltered scan so even a single foreign row still blocks use.
            for sequence,stored in enumerate(db.execute('SELECT * FROM events ORDER BY conversation_id,seq'),1):
                event=dict(stored)
                if event['conversation_id']!=self.chat_id:raise ValueError('Foreign conversation in Chat history.')
                used+=len(event['payload'].encode('utf-8'))
                if used>MAX_BYTES:raise ValueError('Scoped history byte bound exceeded.')
                event['payload']=json.loads(event['payload'])
                previous=verify_event(event,sequence,previous)
                if sequence==1 and event['kind']!='chat_history_scope':raise ValueError('History scope header missing.')
                if state is not None:
                    self._apply(state,event)
                elif type(event['payload']) is not dict or event['payload'].get('scope')!=self.scope:
                    raise ValueError('Foreign history scope.')
                if absent_event_id is not None and event['event_id']==absent_event_id:
                    raise ChatCatalogBlocked('Workspace turn already terminal.')
        return previous,used

    def _load(self):
        state=dict(events=[],inputs={},turns={},responses={},attempts={},contexts={},context_latest=None,context_requests={})
        state['head_hash'],state['bytes']=self._read_chain(state)
        self._verified_head=state['head_hash']
        return state

    def _matches_head(self, expected, *, absent_event_id=None):
        """Guard an already verified snapshot under the catalog lock, never load from it.

        Only the last fully reduced digest stays on this owner. Check the marker,
        database identity, bounds, payloads, headers and links again on every poll.
        No caller-supplied digest can establish a new trusted head. A state consumer
        (including publication and readback) always uses _load.
        """
        if expected!=self._verified_head:
            state=self._load()
            return (state['head_hash']==expected and
                    all(e['event_id']!=absent_event_id for e in state['events']))
        head,_=self._read_chain(absent_event_id=absent_event_id)
        return head==expected

    def _receipt(self, event, *, duplicate=False):
        payload=event['payload']
        links={key:deepcopy(payload[key]) for key in ('entry_id','input_event_id','attempt') if key in payload}
        if event['kind']=='chat_turn_delivery':
            links.update(inference_request_id=payload['evidence']['inference_request_id'],phase=payload['evidence']['phase'])
        elif event['kind']=='chat_response_original':
            links['inference_request_id']=payload['row']['response_origin']['inference_request_id']
        elif event['kind']=='chat_context_revision':
            links.update(context_version=payload['version'],context_revision=payload['revision'])
        elif event['kind'].startswith('chat_reader_'):
            links['inference_request_id']=event['operation_id']
            if event['kind'] in ('chat_reader_request','chat_reader_submitted','chat_reader_final','chat_reader_terminal'):
                links.pop('inference_request_id')
                links['task_turn_id']=event['operation_id']
                links.update({key:deepcopy(payload[key]) for key in ('request_reference','response_reference','final_reference') if key in payload})
            if 'request_id' in payload:links['inference_request_id']=payload['request_id']
            if 'outcome' in payload:links['outcome']=payload['outcome']
            links.update({key:deepcopy(payload[key]) for key in ('response_event_id','call_event_id') if key in payload})
            if 'binding' in payload:
                links.update({key:deepcopy(payload['binding'][key]) for key in ('task_id','entry_id','attempt','owner_epoch')})
        elif event['kind'] in ('chat_workspace_edit_application','chat_workspace_edit_application_result'):
            links.update(application_id=payload['application_id'],candidate_reference=deepcopy(payload['candidate_reference']))
            if 'outcome' in payload:links['outcome']=payload['outcome']
        elif event['kind'].startswith('chat_workspace_'):
            links['inference_request_id']=event['operation_id']
            if event['kind'] in ('chat_workspace_request','chat_workspace_submitted','chat_workspace_final','chat_workspace_terminal','chat_workspace_edit_candidate'):
                links.pop('inference_request_id');links['task_turn_id']=event['operation_id']
            if 'request_id' in payload:links['inference_request_id']=payload['request_id']
            if 'outcome' in payload:links['outcome']=payload['outcome']
            links.update({key:deepcopy(payload[key]) for key in ('request_reference','response_reference','call_reference','final_reference') if key in payload})
            if 'binding' in payload:
                links.update({key:deepcopy(payload['binding'][key]) for key in ('task_id','entry_id','attempt','owner_epoch')})
        return dict(scope=deepcopy(self.scope),event_id=event['event_id'],event_hash=event['event_hash'],
            sequence=event['seq'],kind=event['kind'],duplicate=duplicate,replay_attempted=False,
            runtime_activation=False,notice=NOTICE,**links)

    def _publish_event(self, state, kind, payload, key, operation):
        """Consume this operation's fresh snapshot while the catalog lock is held.

        Private synchronous helper only: never retain state across a callback,
        write, later operation or owner lifetime. Writes still reverify readback.
        """
        tag=EVENT_TAGS[kind]
        event_id=event_identity(self.scope,tag,key)
        prior=next((e for e in state['events'] if e['event_id']==event_id),None)
        if prior:
            if prior['kind']!=kind or prior['payload']!=payload or prior['operation_id']!=operation:
                raise ValueError('History event identity reused with different content.')
            return self._receipt(prior,duplicate=True)
        if len(state['events'])>=MAX_EVENTS or state['bytes']+len(canonical(payload))>MAX_BYTES:
            raise ValueError('History capacity reached; no originals or duplicate evidence evicted.')
        candidate=dict(kind=kind,payload=payload,event_id=event_id,operation_id=operation)
        self._apply(state,candidate)
        if self.chat_id in self.catalog._managed and kind.startswith('chat_reader_'):
            control = self.catalog._worker_control
            run = control.active if control else None
            # Calls/results bind through the validated response/call in _apply.
            if not run or not run.owns(self, payload.get('binding')):
                raise ChatCatalogBlocked('Only the current reviewer attempt may publish child evidence.')
            if kind != 'chat_reader_terminal' or payload['outcome'] == 'accepted':
                run.check()
        try:
            saved=self._store.append(self.chat_id,kind,payload,event_id=event_id,operation_id=operation,
                                     expected_head=state['head_hash'])
            observed=self._load()['events'][-1]
            if (observed['event_id']!=event_id or observed['payload']!=payload
                    or observed['previous_hash']!=state['head_hash']):
                raise ValueError('History write readback differs.')
            return self._receipt(observed,duplicate=bool(saved.get('duplicate')))
        except BaseException:
            self.faulted=True;raise

    def _append(self, kind, payload, key, operation, *, check=None, expected_head=None):
        with self.catalog._lock:
            state=self._load()
            if check is not None:
                check();state=self._load()
            if expected_head is not None and state['head_hash']!=expected_head:
                raise ChatCatalogBlocked('Chat history changed before delivery publication.')
            return self._publish_event(state,kind,payload,key,operation)

    def _capture(self, entry_id, version):
        channel=self.catalog.open_inputs(self.chat_id)
        value=channel.read(entry_id,version);row=channel._row(entry_id,version)
        anchor=dict(entry_id=entry_id,input_event_id=event_identity(self.scope,'input',entry_id),
            identity=deepcopy(row['identity']),attempt=row['attempt'])
        return channel,value,anchor

    def record_input(self, entry_id, version, *, check=None, _reader_claim=None):
        with self.catalog._lock:
            self._ensure();channel,value,_=self._capture(entry_id,version)
            if self.chat_id in self.catalog._managed:
                if (_reader_claim is None or _reader_claim is not channel._active_claim
                        or _reader_claim.entry_id != entry_id or not _reader_claim.reader_binding):
                    raise ChatCatalogBlocked('A managed original requires the active reviewer claim.')
                _reader_claim.check()
            payload=dict(schema=SCHEMA,scope=deepcopy(self.scope),entry_id=entry_id,input=value)
            return self._append('chat_input_original',payload,entry_id,entry_id,check=check)

    def delivery_writer(self, entry_id, version):
        """Freeze one queued attempt for TurnDelivery; merely records supplied evidence."""
        with self.catalog._lock:
            self._ensure();channel,value,anchor=self._capture(entry_id,version)
            if 'workspace_task' in value:raise ValueError('Workspace task requires its own claim-owned lifecycle.')
            if 'reader_task' in value:raise ValueError('Reader task requires its own delivery lifecycle.')
            if channel._row(entry_id,version)['phase']!='queued' or entry_id not in channel._pending:
                raise ValueError('Only an explicitly queued current attempt can acquire a delivery writer.')
            self.record_input(entry_id,version)
        def write(event, *, _expected_head=None, **fields):
            if event!='message_model_delivery':raise ValueError('Unsupported delivery event.')
            identity={k:fields.pop(k,None) for k in ('client_id','request_id','message_id')}
            if identity!=anchor['identity']:raise ValueError('Delivery writer identity changed.')
            evidence=delivery_evidence(fields)
            payload=dict(schema=SCHEMA,scope=deepcopy(self.scope),**deepcopy(anchor),evidence=evidence)
            return self._append('chat_turn_delivery',payload,[evidence['inference_request_id'],evidence['sequence']],
                                evidence['inference_request_id'],expected_head=_expected_head)
        return write

    def record_response(self, content, origin, *, check=None, _expected_head=None):
        """Record one exact text response; command results/completion remain separate."""
        origin=validate_response_origin(origin);turn=origin['inference_request_id']
        if type(content) is not str or not content or len(content)>MAX_TEXT:raise ValueError('Nonempty bounded response text required.')
        row=bind_response_origin([dict(role='assistant',content=content)],origin)[0]
        if len(canonical(row))>MAX_TEXT:raise ValueError('Encoded response exceeds bound.')
        with self.catalog._lock:
            state=self._load();prior=state['turns'].get(turn)
            if prior is None:raise ValueError('No matching Chat turn evidence.')
            payload=dict(schema=SCHEMA,scope=deepcopy(self.scope),**deepcopy(prior['anchor']),row=row)
            if check is not None:
                check();state=self._load()
            if _expected_head is not None and state['head_hash']!=_expected_head:
                raise ChatCatalogBlocked('Chat history changed before response publication.')
            return self._publish_event(state,'chat_response_original',payload,turn,turn)

    def inspect(self, *, after=0, limit=30):
        if type(after) is not int or after<0 or type(limit) is not int or not 1<=limit<=100:raise ValueError('Use nonnegative sequence and limit1..100.')
        with self.catalog._lock:
            state=self._load();events=state['events'];page=events[after:after+limit]
            return dict(scope=deepcopy(self.scope),head_hash=state['head_hash'],total_events=len(events),
                next_after=page[-1]['seq'] if page and page[-1]['seq']<len(events) else None,
                entries=[self._receipt(e) for e in page],turns=[dict(inference_request_id=k,
                    **{key:deepcopy(v['anchor'][key]) for key in ('entry_id','input_event_id','attempt')},
                    phase=v['last']['phase'],outcome=v['last']['phase'] if v['last']['phase'] in TERMINAL_PHASES else 'unresolved',
                    response_recorded=k in state['responses'],command_completion='not_established') for k,v in list(state['turns'].items())[-limit:]],
                total_turns=len(state['turns']),turns_omitted=max(0,len(state['turns'])-limit),notice=NOTICE)

    def read(self, event_id, event_hash):
        if not is_digest(event_hash):raise ValueError('Exact observed event hash required.')
        with self.catalog._lock:
            state=self._load();event=next((e for e in state['events'] if e['event_id']==event_id),None)
            if event is None:raise KeyError(event_id)
            if event['event_hash']!=event_hash:raise ValueError('Event version differs.')
            return deepcopy(event)

    def read_excerpt(self, event_id, event_hash, *, offset=0, limit=2048):
        """Shared bounded original text projection; no inclusion or activation."""
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=2048:
            raise ValueError('Use nonnegative offset and limit1..2048.')
        event=self.read(event_id,event_hash);payload=event['payload']
        text=(payload['input']['message']['text'] if event['kind']=='chat_input_original' else
              payload['row']['content'] if event['kind']=='chat_response_original' else
              payload['answer'] if event['kind'] in ('chat_reader_final','chat_workspace_final') else canonical(event).decode())
        end=offset+limit
        if offset>len(text):raise ValueError('Offset is past the selected original.')
        return dict(scope=deepcopy(self.scope),event_id=event['event_id'],event_hash=event['event_hash'],
            offset=offset,total_chars=len(text),text=text[offset:end],omitted_before=offset,
            omitted_after=max(0,len(text)-end),included_in_model_context=False)

    def context(self):
        """Inspect the current saved context; inspection never selects it for input."""
        with self.catalog._lock:return context_view(self.scope,self._load()['context_latest'])

    def read_context(self, reference):
        """Resolve one exact immutable revision in this Chat, including older ones."""
        with self.catalog._lock:return context_view(self.scope,selected_context(self._load(),reference))

    def inspect_context_save(self, config, *, expected_version, request_id):
        """Read one exact context operation without append or replay."""
        from aurora_chat_catalog import _request_id
        config=normalize_context(config);request_id=_request_id(request_id)
        if not is_digest(expected_version):raise ValueError('Exact context version required.')
        with self.catalog._lock:
            prior=self._load()['context_requests'].get(request_id)
            status='not_recorded';receipt=None;view=None
            if prior:
                if ('reference_copy' in prior['payload'] or prior['payload']['config']!=config
                        or prior['payload']['expected_version']!=expected_version):
                    status='different_intent'
                else:
                    status='confirmed';receipt=self._receipt(prior);view=context_view(self.scope,prior)
            return dict(scope=deepcopy(self.scope),request_id=request_id,expected_version=expected_version,
                save_status=status,receipt=receipt,context=view,read_only=True,runtime_activation=False)

    def save_context(self, config, *, expected_version, request_id, check=None, _permit=None):
        """CAS append in the existing transcript; exact duplicates never reapply."""
        from aurora_chat_catalog import _request_id
        config=normalize_context(config);request_id=_request_id(request_id)
        if not is_digest(expected_version):raise ValueError('Exact current context version required.')
        with self.catalog._lock:
            state=self._load()
            self.catalog._authorize_chat(self.chat_id, 'context', _permit)
            if check is not None:check();state=self._load()
            return self._save_context_revision(state,config,expected_version=expected_version,request_id=request_id)

    def _save_context_revision(self,state,config,*,expected_version,request_id,reference_copy=None):
        """One publication boundary for ordinary saves and reviewed reference copies.

        Call under this catalog lock immediately after scope and intent checks.
        """
        prior=state['context_requests'].get(request_id)
        if prior:
            if (prior['payload'].get('reference_copy')!=reference_copy
                    or prior['payload']['config']!=config or prior['payload']['expected_version']!=expected_version):
                raise ValueError('Context request ID reused with different intent.')
            return dict(receipt=self._receipt(prior,duplicate=True),context=context_view(self.scope,prior))
        before=context_view(self.scope,state['context_latest'])
        if before['version']!=expected_version:raise ValueError('Context changed; inspect before saving.')
        payload=context_revision_payload(self.scope,before,config,request_id,reference_copy)
        receipt=self._publish_event(state,'chat_context_revision',payload,request_id,request_id)
        # _publish_event already verified the exact appended payload/hash.
        event=dict(payload=payload,event_id=receipt['event_id'],event_hash=receipt['event_hash'])
        return dict(receipt=receipt,context=context_view(self.scope,event))

    def responses_owner(self):
        """One transient provider owner for this history; originals never restore it."""
        with self.catalog._lock:
            self._ensure()
            if self._responses is None:
                from aurora_chat_responses import ChatResponses
                self._responses=ChatResponses(self)
            return self._responses

    def close(self):
        with self.catalog._lock:
            if self._responses is not None:self._responses.close()
            self.closed=True
