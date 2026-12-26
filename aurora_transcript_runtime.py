"""Opt-in original-text/metadata journal around explicit runtime history mutations."""
import copy
import hashlib
import os
import re
import uuid

from aurora_transcript_store import TranscriptStore,canonical,digest

SECRET=re.compile(r'(?<![A-Za-z0-9])(?:sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{25,}|github_pat_[A-Za-z0-9_]{30,})')
SECRET_FIELD=re.compile(r'(?i)^(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passcode|authorization)$')
DATA_IMAGE=re.compile(r'data:image/[^;,]+;base64,[A-Za-z0-9+/=\s]+')


def safe_value(value,secrets=()):
    """Retain text with disclosed credential redaction; image bytes become digest pointers."""
    if isinstance(value,str):
        value=DATA_IMAGE.sub(lambda m:'[image payload omitted; sha256='+hashlib.sha256(m[0].encode()).hexdigest()+']',value)
        value=SECRET.sub('[credential redacted]',value)
        value=re.sub(r'(?is)\b(SET_OPERATOR_PASSCODE|AUTHORIZE_OPERATOR)\s*\(.*?\)',r'\1([redacted])',value)
        for secret in secrets:
            if len(secret)>=8:value=value.replace(secret,'[configured credential redacted]')
        return value
    if isinstance(value,(list,tuple)):return [safe_value(v,secrets) for v in value]
    if isinstance(value,dict):
        result={}
        for key,item in value.items():
            if SECRET_FIELD.fullmatch(str(key)):result[key]='[credential field redacted]'
            elif key=='data' and value.get('type') in {'image','input_image'}:
                result['image_payload']=dict(sha256=hashlib.sha256(str(item).encode()).hexdigest(),digest_basis='encoded_payload_utf8',encoded_characters=len(str(item)),pixels_stored=False,availability='not archived')
            else:result[key]=safe_value(item,secrets)
        return result
    return value


def projected_rows(rows,mode,secrets=()):
    return project_clean_rows(safe_value(rows,secrets),mode)


def recorded_message_metadata(row):
    """Copy observed message labels only; never infer protection or promote bodies.

    Caller supplies a sanitized row. Missing fields remain missing, including
    annotations not supported by the originating writer. Policy values are the
    saved request, not proof of their effective mode at that historical moment.
    """
    from aurora_message_policy import DEFAULTS
    fields=('timestamp','timestamp_iso','edited_by','edited_at','policy_modified_by',
            'policy_modified_at','pinned','important','pin_state_explicit','sticky',
            'importance','relevance','decay_minutes','token_count',
            'description','summary','preferred_view','files','sections','card_publication',
            'comment','tags','keywords')
    result={key:copy.deepcopy(row[key]) for key in fields if key in row}
    if isinstance(row.get('context_policy'),dict):
        result['context_policy']={key:copy.deepcopy(value) for key,value in row['context_policy'].items()
                                  if key in DEFAULTS}
    if 'response_origin' in row:
        from aurora_delivery_receipts import validate_response_origin
        try:result['response_origin']=validate_response_origin(row['response_origin'],bound=True)
        except (ValueError,TypeError):result['response_origin_status']='invalid_recorded_origin'
    return result


def project_clean_rows(clean,mode):
    """Project a detached sanitized snapshot without scanning every body twice."""
    if mode=='full_text':return clean
    return [dict(message_id=r['message_id'],role=r.get('role','unknown'),model=r.get('model',''),
        model_source=r.get('model_source','unknown'),Exemption=r.get('Exemption','None'),revision=digest(r),
        serialized_characters=len(canonical(r)),body_stored=False,
        **recorded_message_metadata(r)) for r in clean]


class TranscriptRecorder:
    def __init__(self,store,mode,*,parent_id='',secrets=()):
        if mode not in {'legacy','metadata','full_text'}:raise ValueError('Unsupported transcript mode.')
        self.store=store;self.mode=mode;self.parent_id=parent_id;self.secrets=secrets
        self.conversation_id=uuid.uuid4().hex;self.last_hash=None;self.last_seq=0;self.error='';self.gaps=0

    def append(self,kind,payload,operation_id=''):
        if self.error:raise RuntimeError('Transcript recorder is faulted; inspect evidence and explicitly disable/re-enable recording.')
        try:
            event=self.store.append(self.conversation_id,kind,payload,operation_id=operation_id)
            self.last_seq=event['seq'];return event
        except Exception as error:
            self.error=type(error).__name__+': '+str(error)[:220]
            raise

    def baseline(self,rows,reason='recording_started'):
        clean=safe_value(rows,self.secrets);version=digest(clean)
        self.append('baseline',dict(mode=self.mode,parent_conversation_id=self.parent_id,reason=reason,
            history_hash=version,entries=project_clean_rows(clean,self.mode),order=[r['message_id'] for r in rows],
            coverage='Retained state observed at recording boundary; earlier history and off-period mutations are unknown.',
            redactions='Known credentials/passcodes and image bytes omitted; unknown secrets may remain. Local private data.'))
        self.last_hash=version

    def begin(self,before,after,operation,actor,correlation):
        old=safe_value(before,self.secrets);new=safe_value(after,self.secrets)
        old_hash=digest(old);new_hash=digest(new)
        if self.last_hash is None:self.baseline(before)
        elif self.last_hash!=old_hash:
            self.gaps+=1;self.baseline(before,reason='unobserved_history_change')
        old_rows={r['message_id']:r for r in project_clean_rows(old,self.mode)}
        new_rows={r['message_id']:r for r in project_clean_rows(new,self.mode)}
        if len(old_rows)!=len(before) or len(new_rows)!=len(after):raise ValueError('Ambiguous message IDs; transcript mutation refused.')
        changed=[key for key in old_rows.keys()&new_rows.keys() if old_rows[key]!=new_rows[key]]
        identity=uuid.uuid4().hex
        event=self.append('mutation_intent',dict(operation=operation,actor=actor or 'unknown',correlation=correlation,
            before_hash=old_hash,after_hash=new_hash,before_order=list(old_rows),after_order=list(new_rows),
            added=[r for key,r in new_rows.items() if key not in old_rows],removed=[r for key,r in old_rows.items() if key not in new_rows],
            edited=[dict(message_id=key,before=old_rows[key],after=new_rows[key]) for key in sorted(changed)],
            outcome='intent only; not evidence of live application'),identity)
        return dict(operation_id=identity,intent_event_id=event['event_id'],before_hash=old_hash,after_hash=new_hash)

    def finish(self,ticket,applied):
        event=self.append('mutation_applied' if applied else 'mutation_aborted',dict(**ticket,applied=applied),ticket['operation_id'])
        self.last_hash=ticket['after_hash'] if applied else ticket['before_hash']
        return dict(conversation_id=self.conversation_id,sequence=event['seq'],operation_id=ticket['operation_id'],status='recorded')

    def snapshot(self):
        return dict(mode=self.mode,conversation_id=self.conversation_id,last_sequence=self.last_seq,
            history_hash=self.last_hash,error=self.error,gaps_observed=self.gaps,
            status='faulted' if self.error else 'recording',scope='Supported retained-history mutations, not the exact provider transcript. Baseline/off-period history is partial; no automatic restore.')


def recorder(runtime):
    current=getattr(runtime,'TRANSCRIPT_RECORDER',None)
    if current is None:
        secrets=tuple(os.getenv(key,'') for key in ('OPENAI_API_KEY','OPENAI_2023_API_KEY','GH_TOKEN','GITHUB_TOKEN'))
        current=runtime.TRANSCRIPT_RECORDER=TranscriptRecorder(TranscriptStore(runtime.script_directory+'/aurora_transcripts'),runtime.TRANSCRIPT_MODE,secrets=secrets)
    return current


def snapshot(runtime):
    current=getattr(runtime,'TRANSCRIPT_RECORDER',None)
    return dict(current.snapshot() if current else dict(status='not_started'),mode=getattr(runtime,'TRANSCRIPT_MODE','legacy'),
        enabled=getattr(runtime,'TRANSCRIPT_MODE','legacy')!='legacy')


def status_text(state):
    if not state.get('enabled'):return 'Transcript: legacy logs; durable recording off.'
    return ('Transcript: '+state.get('mode','unknown')+' / '+state.get('status','not_started')+
        ' / event '+str(state.get('last_sequence',0))+' / observed gaps '+str(state.get('gaps_observed',0))+
        ('. Recording fault: '+state['error'] if state.get('error') else '. Recording starts from its baseline; earlier history is unknown.'))


def observe_suppressed(runtime,role,content,*,reason,model_name='',provider_model='',image_path=None,response_origin=None):
    """Preserve append attempts excluded by retention switches, without injecting them."""
    if getattr(runtime,'TRANSCRIPT_MODE','legacy')=='legacy':return
    with runtime.HISTORY_LOCK:
        current=recorder(runtime)
        if current.last_hash is None:
            rows=runtime.get_chat_history_store();runtime.ensure_message_ids(rows);current.baseline(rows)
        row=dict(message_id=uuid.uuid4().hex,role=role,content=content,model=provider_model or model_name,
            model_source='provider_reported' if provider_model else 'requested' if model_name else 'unknown',image_path=image_path or '')
        if response_origin is not None:
            from aurora_delivery_receipts import bind_response_origin
            row=bind_response_origin([row],response_origin)[0]
        current.append('append_suppressed',dict(reason=reason,entry=projected_rows([row],current.mode,current.secrets)[0],
            retained=False,scope='Observed update_chat_history submission; not admitted to active context. Image path only, no file opened.'))


def change_mode(runtime,value):
    if value not in {'legacy','metadata','full_text'}:raise ValueError('Unsupported transcript mode.')
    with runtime.HISTORY_LOCK:
        if value==runtime.TRANSCRIPT_MODE:return
        prior=getattr(runtime,'TRANSCRIPT_RECORDER',None)
        if value=='legacy':
            if prior and not prior.error:
                try:prior.append('recording_stopped',dict(reason='explicit legacy mode; following events not recorded'))
                except Exception:pass  # Explicit disable remains possible after storage failure.
            runtime.TRANSCRIPT_MODE=value;return
        new=TranscriptRecorder(TranscriptStore(runtime.script_directory+'/aurora_transcripts'),value,
            parent_id=prior.conversation_id if prior else '',secrets=recorder(runtime).secrets)
        rows=runtime.get_chat_history_store();runtime.ensure_message_ids(rows)
        new.baseline(rows,reason='explicit_recording_mode_change')
        runtime.TRANSCRIPT_RECORDER=new;runtime.TRANSCRIPT_MODE=value


def publish(runtime,proposed,operation,*,actor='unknown',check=None):
    """Write intent, mutate once, write outcome. Caller owns the history lock."""
    history=runtime.get_chat_history_store()
    if check:check()
    if getattr(runtime,'TRANSCRIPT_MODE','legacy')=='legacy':
        history[:]=proposed;return dict(mode='legacy',status='not_recorded')
    runtime.ensure_message_ids(history);runtime.ensure_message_ids(proposed)
    if proposed==list(history):return dict(mode=runtime.TRANSCRIPT_MODE,status='unchanged')
    from aurora_task_continuation import current_command_task
    from aurora_delivery_receipts import current_delivery
    correlation={k:v for k,v in current_command_task().items() if k in ('task_id','inference_request_id','command_batch_id')}
    delivery=current_delivery()
    if delivery:correlation['inference_request_id']=delivery.inference_request_id
    current=recorder(runtime)
    actor=actor if actor!='unknown' else runtime.current_history_actor()
    ticket=current.begin(list(history),proposed,operation,actor,correlation)
    try:
        if check:check()
        history[:]=proposed
    except BaseException:
        try:current.finish(ticket,False)
        except Exception:pass  # Unresolved intent remains explicit durable evidence.
        raise
    try:result=current.finish(ticket,True)
    except Exception as error:
        result=dict(status='applied_recording_uncertain',conversation_id=current.conversation_id,
            operation_id=ticket['operation_id'],error=type(error).__name__,warning='History changed; durable completion failed. Do not replay.')
    runtime.runtime_state['last_transcript_mutation']=result
    return result
