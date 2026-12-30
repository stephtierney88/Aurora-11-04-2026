"""Session-only Responses ownership for one verified Chat history.

Reuses the existing Responses protocol owner. No provider IDs are restored from
disk, no singleton session is borrowed, and reset never retries an input.
"""
from copy import deepcopy
import hashlib
import uuid

from aurora_execution_history import canonical
from aurora_responses_reasoning import ResponsesReasoningSession, ResponsesReasoningError


class ChatResponses:
    def __init__(self, history):
        self.history=history
        self.owner_id=uuid.uuid4().hex
        self.session=ResponsesReasoningSession(max_output_tokens=1937, max_request_bytes=512*1024)
        self.binding=None
        self.sources=[]
        self.closed=False
        self.uncertain=False

    def _ensure(self):
        if self.closed:raise ResponsesReasoningError('Chat Responses owner is closed.')
        self.history._ensure()

    def snapshot(self):
        """Detached inspectable metadata; never includes credentials or prompt text."""
        with self.history.catalog._lock:
            self._ensure();self.history._load()
            state=self.session.snapshot()
            state['completion_uncertain']=state['completion_uncertain'] or self.uncertain
            state['provider_history']='Session-owned continuation; receipt snapshots may retain IDs as evidence, never for restoration.'
            body=dict(schema='aurora.chat-responses.v1',scope=deepcopy(self.history.scope),
                owner_id=self.owner_id,session=state,accepted_source_count=len(self.sources),
                policy='explicit_reset_on_change',restored=False,remote_history_deleted=False)
            body['version']=hashlib.sha256(canonical(body)).hexdigest()
            return body

    def prepare(self, payload, context, value, credential):
        """Reserve a request only on the same route, context and accepted prefix."""
        self._ensure()
        self.history.catalog._authorize_chat(self.history.chat_id, 'responses')
        effective={key:item['value'] for key,item in value['plan']['effective'].items()}
        if effective['auth.mode']!='api_key':
            raise ValueError('Scoped retained Responses requires explicit API auth; subscription stays on Chat Completions. No fallback.')
        binding=(effective['auth.mode'],effective['auth.subscription_policy'],effective['model.text'],
                 deepcopy(value.get('context_reference')),credential)
        if self.binding is not None and (binding!=self.binding or context['sources']!=self.sources):
            raise ResponsesReasoningError('Chat route, credentials, selected context or accepted history changed; inspect and reset this Chat Responses session.')
        request=self.session.prepare(payload,base_effort=effective.get('inference.reasoning_effort') or 'high',
            current_messages=[deepcopy(payload['messages'][-1])])
        self.binding=binding
        return request

    def complete(self, request, data):
        self._ensure()
        if data.get('id')==self.session.snapshot()['previous_response_id']:
            raise ResponsesReasoningError('Provider reused the previous response identity.')
        return self.session.complete(request,data)

    def accepted(self, sources):
        """Advance the local prefix only after both durable receipt owners accept."""
        self._ensure();self.sources=deepcopy(sources)

    def fail(self, request):
        self.uncertain=True
        self.session.fail(request,'Scoped turn failed; inspect original receipts and explicitly reset before continuing.')
        self.session.invalidate('Scoped turn was not fully accepted; explicit Chat Responses reset required.')

    def reset(self, expected_version, *, acknowledge_uncertain=False, check=None):
        """CAS reset of this live owner only; never dispatch, unblock or retry input."""
        if type(acknowledge_uncertain) is not bool:raise ValueError('Use a Boolean uncertainty acknowledgement.')
        with self.history.catalog._lock:
            if check:check()
            before=self.snapshot()
            self.history.catalog._authorize_chat(self.history.chat_id, 'responses')
            if before['version']!=expected_version:raise ValueError('Chat Responses changed; inspect its current version.')
            if before['session']['status']=='in_flight':raise ResponsesReasoningError('Cancel and wait for the active turn before reset.')
            if before['session']['completion_uncertain'] and not acknowledge_uncertain:
                raise ResponsesReasoningError('Acknowledge the uncertain remote outcome before reset; this does not authorize retry.')
            self.session.reset('explicit_chat_reset');self.binding=None;self.sources=[];self.uncertain=False
            return dict(before=before,after=self.snapshot(),input_retried=False,remote_history_deleted=False)

    def close(self):
        self.session.invalidate('Chat history owner closed; continuation is not restored.')
        self.binding=None;self.sources=[];self.closed=True
