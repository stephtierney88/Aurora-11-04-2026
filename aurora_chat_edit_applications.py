"""Operator Preview/Apply over immutable candidates and the existing direct owner."""
from collections import OrderedDict
from copy import deepcopy
import difflib
import hashlib
import json
import time
import uuid

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_edit_application_history import (completed_candidate,admission_identity,verified_outcome,INTENT,RESULT)
from aurora_chat_workspace_runtime import prepare_workspace_selection,check_workspace_association,_selected_service
from aurora_direct_edit_scope import inspect_record
from aurora_direct_files import ScopedChecks
from aurora_direct_write_guard import target_key
from aurora_execution_history import canonical


def _ref(value):return {k:value[k] for k in ('event_id','event_hash')}
def _sha(value):return hashlib.sha256(canonical(value)).hexdigest()


def preview_diff(before,after):
    """Readable LF-delimited diff; raw before/after remain the exact source texts."""
    def lines(text):
        parts=text.split('\n')
        return [p+'\n' for p in parts[:-1]]+([parts[-1]] if parts[-1] else [])
    return ''.join(line if line.endswith('\n') else line+'\n\\ No newline at end of file\n'
        for line in difflib.unified_diff(lines(before),lines(after),fromfile='before',tofile='proposed',n=3))


class ChatEditApplications:
    """One bounded controller/catalog view owner; tickets do not survive close/restart."""
    def __init__(self,runtime,catalog,*,clock=time.monotonic):
        self.runtime=runtime;self.catalog=catalog;self.clock=clock;self.previews=OrderedDict();self.closed=False

    def close(self):
        with self.catalog._lock:
            self.closed=True
            self.previews.clear()

    def _operator(self,execute):
        if self.closed or not self.runtime.is_operator_authorized():raise ValueError('Current operator/catalog owner required.')
        if execute:self.runtime.require_runtime_setting_unlocked('execution','Edit Preview/Apply')

    def _permission(self,execute=False):
        self._operator(execute)
        with self.catalog._lock:
            self.catalog._refresh()

    def _capture(self,chat,reference):
        self._permission()
        with self.catalog._lock:
            self.catalog._authorize_chat(chat, 'edit')
            history=self.catalog.open_history(chat);state=history._load()
            event,selection,plan=completed_candidate(state,history.scope,reference)
            return history,deepcopy(event),deepcopy(selection),plan,state['head_hash']

    def _check_owner(self,ticket):
        self._operator(True)
        if ticket['history'].catalog is not self.catalog:
            raise ChatCatalogBlocked('Review history owner changed.')
        if ticket['history'].closed or ticket['history'].faulted:
            raise ChatCatalogBlocked('Review history owner closed/faulted.')
        if not ticket['used'] and self.clock()>=ticket['expires']:raise ValueError('Preview expired; review again.')
        service=ticket['service']
        check_workspace_association(self.runtime,self.catalog,service,ticket['selection'])
        if service.disk_only!=ticket['effective_disk_only'] or service.commands is not None and service.commands.disk_only_writes!=ticket['effective_disk_only']:
            raise ValueError('Effective editor policy changed; review again.')

    def _check(self,ticket):
        self._check_owner(ticket)
        # History always refreshes this exact catalog under lock.
        with self.catalog._lock:
            if not ticket['history']._matches_head(ticket['head']):
                raise ChatCatalogBlocked('History changed since this review; no late application.')

    def _checks(self,ticket,check,token):
        def current():
            token.check();check();self._check(ticket);token.check()
        def ancestor():
            token.check();check();self._check_owner(ticket);token.check()
        return ScopedChecks(current,ancestor)

    def _ticket(self,preview_id,review_sha256=None):
        with self.catalog._lock:
            now=self.clock()
            ticket=self.previews.get(preview_id)
            if self.closed or ticket is None or now>=ticket['expires']:
                raise ValueError('Preview unavailable or expired; no permission restored.')
            if review_sha256 is not None and ticket['view']['review_sha256']!=review_sha256:
                raise ValueError('Exact preview digest required.')
            return ticket

    def preview(self,chat,reference,*,editor_policy,check=lambda:None):
        token=self.runtime.COMMAND_WORK.current()
        self._permission(True);check();token.check()
        if editor_policy not in ('unknown','disk_only_authorized'):raise ValueError('Choose unknown or explicit disk-only policy.')
        history,event,old,plan,head=self._capture(chat,reference);candidate=event['payload']['candidate'];service=_selected_service(self.runtime)
        # Inspect before any target read: repeats after commit never reread or mutate.
        record=inspect_record(service,old,candidate)
        if record is not None:return dict(self.status(chat,reference),preview_available=False,reason='application_already_reserved')
        prepared=prepare_workspace_selection(self.runtime,self.catalog,chat,sources=old['manifest']['entries'],policy=old['policy'],revision=old['revision'],check=check)['selection']
        for field in ('direct_binding','workspace_identity','receipt_root','receipt_identity'):
            if canonical(prepared[field])!=canonical(old[field]):raise ValueError('Selected policy/root changed; no silent proposal rebind.')
        ticket=dict(history=history,event=event,original_selection=old,selection=prepared,plan=plan,service=service,head=head,
            expires=self.clock()+300,effective_disk_only=service.disk_only,editor_policy=editor_policy,used=False)
        current=self._checks(ticket,check,token)
        token.check()
        observed=service.run_scoped_edit(canonical(candidate['direct_request']),token,
            selection=prepared,target_identity=candidate['target_identity'],source_bytes=candidate['before_bytes'],check_association=current,
            service_control=self.runtime.service_runtime_control_during_model_wait)
        current();before=observed['before'];after=candidate['proposal']['replacement_text']
        diff=preview_diff(before,after)
        if len(diff.encode('utf-8'))>49152:raise ValueError('Diff exceeds bounded preview capacity; no truncated review.')
        preview_id=uuid.uuid4().hex
        view=dict(preview_id=preview_id,scope=history.scope,candidate_reference=deepcopy(reference),application_id=candidate['application_id'],
            target=json.loads(plan.wire)['target'],target_identity=deepcopy(candidate['target_identity']),
            before_sha256=candidate['before_sha256'],before_bytes=candidate['before_bytes'],after_sha256=candidate['after_sha256'],after_bytes=candidate['after_bytes'],
            selection_sha256=_sha(prepared),intent_sha256=candidate['intent_sha256'],editor_policy=editor_policy,effective_disk_only=service.disk_only,
            editor_choice_source='explicit_operator_preview',effective_policy_source='selected_direct_service',
            application_reason='no_change' if candidate['status']=='no_change' else 'choose_disk_only_for_this_review' if editor_policy=='unknown' else 'effective_direct_disk_only_required' if not service.disk_only else 'ready',
            expires_after_seconds=300,single_use=True,atomic_replace=False,backup='verified original before overwrite; retained on failure',
            no_change=candidate['status']=='no_change',application_available=editor_policy=='disk_only_authorized' and service.disk_only and candidate['status']!='no_change',
            preview_available=True,write_dispatched=False)
        view['review_sha256']=_sha(view);ticket.update(view=view,sections=dict(before=before,after=after,diff=diff))
        with self.catalog._lock:
            now=self.clock()
            token.check()
            if self.closed or now>=ticket['expires']:
                raise ValueError('Review closed or expired during preview; review again.')
            for key in list(self.previews):
                if now>=self.previews[key]['expires']:del self.previews[key]
            while len(self.previews)>=16:self.previews.popitem(last=False)
            self.previews[preview_id]=ticket
        return deepcopy(view)

    def read_preview(self,preview_id,section,offset,limit):
        self._permission();ticket=self._ticket(preview_id)
        if section not in ('before','after','diff') or type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=2048:
            raise ValueError('Choose bounded before/after/diff characters.')
        text=ticket['sections'][section]
        return dict(preview_id=preview_id,section=section,text=text[offset:offset+limit],offset=offset,total_chars=len(text),
            omitted_after=max(0,len(text)-offset-limit),text_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),
            review_sha256=ticket['view']['review_sha256'],historical_preview=True,use_time_recheck_required=True,reread_source=False,write_dispatched=False)

    def discard(self,preview_id):
        self._permission()
        with self.catalog._lock:
            self.previews.pop(preview_id,None)
        return dict(preview_id=preview_id,discarded=True,write_dispatched=False)

    def status(self,chat,reference):
        history,event,selection,plan,head=self._capture(chat,reference);candidate=event['payload']['candidate'];service=_selected_service(self.runtime)
        record=inspect_record(service,selection,candidate);key=target_key(plan,selection['workspace_identity'],candidate['target_identity'])
        outcome=verified_outcome(record,plan,key)
        with self.catalog._lock:
            saved=history._load().get('edit_applications',{}).get(candidate['application_id'])
        backup=next((p['payload']['observation'].get('backup') for p in (record or {}).get('progress',[])
            if p['progress_id']=='direct_result_observed' and p['payload'].get('observation')),None)
        return dict(scope=history.scope,application_id=candidate['application_id'],candidate_reference=deepcopy(reference),status=outcome,
            application_reference=_ref(saved['intent']) if saved else None,result_reference=_ref(saved['result']) if saved and saved['result'] else None,
            chat_publication_gap=outcome in ('applied','not_dispatched') and not (saved and saved['result']),
            direct_admission=admission_identity(plan) if record else None,backup=deepcopy(backup),
            replay_attempted=False,application_available=False,historical_direct_evidence=True)

    def sync(self,chat,reference):
        """Explicit metadata publication only; never reconstruct source bytes or execute."""
        self._permission(True)
        history,event,selection,plan,head=self._capture(chat,reference);candidate=event['payload']['candidate']
        record=inspect_record(_selected_service(self.runtime),selection,candidate)
        key=target_key(plan,selection['workspace_identity'],candidate['target_identity']);outcome=verified_outcome(record,plan,key)
        if outcome not in ('applied','not_dispatched'):return self.status(chat,reference)
        from aurora_chat_history import SCHEMA
        with self.catalog._lock:
            state=history._load();saved=state.get('edit_applications',{}).get(candidate['application_id'])
            if not saved:raise ValueError('Application link missing; inspect direct evidence without inventing a history intent.')
            if saved['result'] is None:
                history._publish_event(state,RESULT,dict(schema=SCHEMA,scope=history.scope,application_id=candidate['application_id'],
                    candidate_reference=deepcopy(reference),application_reference=_ref(saved['intent']),direct_record=record,outcome=outcome),
                    candidate['application_id'],candidate['application_id'])
        return self.status(chat,reference)
    def _consume(self, ticket, preview_id, review_sha256, token):
        """Consume one live review under the registry's existing catalog lock.

        Owner checks can yield and capacity checks can take time. At the point
        of use, require the same unexpired ticket, digest, history and first use.
        Never retain this lock across dispatch or duplicate receipt inspection.
        """
        from aurora_chat_history import MAX_EVENTS,MAX_BYTES
        if ticket['used']:return False
        self._check_owner(ticket)
        with self.catalog._lock:
            if ticket['used']:return False
            if not ticket['view']['application_available']:
                raise ValueError('Explicit reviewed effective disk-only policy required; no-change proposals are not writes.')
            state=ticket['history']._load()
            if state['head_hash']!=ticket['head']:
                raise ChatCatalogBlocked('History changed since this review; no late application.')
            if len(state['events'])+2>MAX_EVENTS or state['bytes']+49152>MAX_BYTES:
                raise ValueError('Reserve application history capacity before direct admission.')
            if self._ticket(preview_id,review_sha256) is not ticket:
                raise ValueError('This preview was replaced; review again.')
            token.check()
            if ticket['used']:return False
            ticket['used']=True
            return True

    def apply(self,preview_id,review_sha256,*,check=lambda:None):
        from aurora_chat_history import SCHEMA
        # A long capacity scan can straddle a cancellation and the next
        # generation. The original token owns this handoff all the way to I/O.
        token=self.runtime.COMMAND_WORK.current()
        self._permission(True);check();token.check()
        if type(review_sha256) is not str:raise ValueError('Exact preview digest required.')
        ticket=self._ticket(preview_id,review_sha256)
        event=ticket['event'];candidate=event['payload']['candidate'];reference=_ref(event);chat=ticket['history'].chat_id
        if not self._consume(ticket,preview_id,review_sha256,token):
            return dict(self.status(chat,reference),duplicate_suppressed=True)
        current=self._checks(ticket,check,token)
        def admitted(decision):
            current();expected=admission_identity(ticket['plan'])
            if any(decision.get(k)!=v for k,v in expected.items()):raise ValueError('Direct admission differs from reviewed candidate.')
            with self.catalog._lock:
                current();state=ticket['history']._load()
                ticket['history']._publish_event(state,INTENT,dict(schema=SCHEMA,scope=ticket['history'].scope,
                    application_id=candidate['application_id'],candidate_reference=reference,
                    target=target_key(ticket['plan'],ticket['selection']['workspace_identity'],candidate['target_identity']),
                    direct_admission=expected,review_sha256=review_sha256,editor_policy=ticket['editor_policy'],source_head=state['head_hash']),
                    candidate['application_id'],candidate['application_id'])
                ticket['head']=ticket['history']._load()['head_hash']
        try:
            ticket['service'].run_scoped_edit(canonical(candidate['direct_request']),token,
                selection=ticket['selection'],target_identity=candidate['target_identity'],source_bytes=candidate['before_bytes'],
                check_association=current,service_control=self.runtime.service_runtime_control_during_model_wait,
                write=True,before_dispatch=admitted)
        except Exception as error:
            from aurora_runtime_work import WorkCancelled
            if isinstance(error,WorkCancelled):raise
            # Inspect exact durable facts only. Do not repair a faulted owner or
            # turn lost delivery into a retry; missing Chat publication stays a gap.
            return dict(self.status(chat,reference),execution_return_uncertain=True,error_type=type(error).__name__)
        result=self.sync(chat,reference)
        # Keep the used ticket usable for duplicate inspection, not another effect.
        with self.catalog._lock:ticket['head']=ticket['history']._load()['head_hash']
        return dict(result,duplicate_suppressed=False)
