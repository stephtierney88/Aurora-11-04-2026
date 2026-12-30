"""Revisioned Chat preferences and inert route plans; no runtime setters/dispatch.

The catalog's existing exclusive lifetime and mutation journal own publication.
The settings registry owns keys/coercion; these saved preferences are not a new
scope accepted by the runtime-session transaction executor.
"""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json

from aurora_chat_catalog import ChatCatalogBlocked, ID, _request_id, MAX_SETTINGS_WRITES
from aurora_agent_storage import _read, _publish_new
from aurora_environment_lab import utc_now
from aurora_execution_history import canonical
from aurora_message_routes import ROUTE_MODES
from aurora_settings_registry import resolve_setting_definition, coerce_setting_value

SCHEMA = 'aurora.chat-settings.v1'
RECEIPT_SCHEMA = 'aurora.chat-settings-receipt.v1'
PLAN_SCHEMA = 'aurora.chat-settings-plan.v1'
KEYS = frozenset({'auth.mode','auth.subscription_policy','model.text','model.vision',
    'model.reasoning','model.transport','inference.service_tier','inference.reasoning_effort',
    'inference.verbosity','inference.temperature'})


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def normalized_overrides(values):
    """Strict sparse preferences using the existing registry's canonical values."""
    if type(values) is not dict or len(values) > len(KEYS):raise ValueError('Supply a bounded settings object.')
    result = {}
    for key, value in values.items():
        if type(key) is not str or len(key) > 128:raise ValueError('Setting keys must be bounded strings.')
        if isinstance(value,str) and len(value) > 1024:raise ValueError('Chat preference text exceeds 1024 characters.')
        name = resolve_setting_definition(key).key
        if name not in KEYS:raise ValueError('Setting is not supported for inert Chat preferences: '+name)
        if name in result:raise ValueError('Repeated setting through an alias: '+name)
        result[name] = coerce_setting_value(name, value)
    if len(canonical(result)) > 8192:raise ValueError('Chat preferences exceed the bounded record size.')
    return result


def validate_new_effort(effective):
    """Check new requests only. Existing stored envelopes remain decodable."""
    from aurora_responses_reasoning import ASTRA_63, ASTRA_EFFORTS
    if effective.get("model.text",{}).get("value") == ASTRA_63:
        effort = effective.get("inference.reasoning_effort",{}).get("value")
        if effort not in (None, "", *ASTRA_EFFORTS):
            raise ValueError("GPT-6.3 Astra uses low, medium, high, xhigh or max. Choose a fixed effort.")


def state_version(catalog_id, chat_id, revision, overrides):
    return digest(dict(schema=SCHEMA,catalog_id=catalog_id,chat_id=chat_id,revision=revision,overrides=overrides))


def validate_settings_receipt(event, row, catalog_id):
    """Validate correlation before the shared journal reloads optional evidence."""
    receipt = event.get('receipt');admission = row['admission']
    fields = {'schema','status','terminal','client_id','request_id','mutation_admission_id',
        'command_digest','catalog_id','chat_id','before_version','after_version','record_sha256',
        'revision','changed','runtime_activation','replay_attempted','recorded_at'}
    if (row['receipt'] is not None or type(receipt) is not dict or set(receipt) != fields
            or event.get('command_digest') != admission['command_digest']
            or receipt['schema'] != RECEIPT_SCHEMA or receipt['status'] != 'settings_saved'
            or receipt['terminal'] is not True or receipt['runtime_activation'] is not False
            or receipt['replay_attempted'] is not False or type(receipt['changed']) is not bool
            or type(receipt['revision']) is not int or receipt['revision'] < 1
            or receipt['catalog_id'] != catalog_id or receipt['chat_id'] != admission['message_id']
            or receipt['client_id'] != admission['client_id'] or receipt['request_id'] != admission['request_id']
            or receipt['mutation_admission_id'] != admission['admission_id']
            or receipt['command_digest'] != admission['command_digest']):
        raise ChatCatalogBlocked('Uncorrelated Chat settings receipt.')
    for name in ('before_version','after_version','record_sha256'):
        if type(receipt[name]) is not str or len(receipt[name]) != 64 or any(c not in '0123456789abcdef' for c in receipt[name]):
            raise ChatCatalogBlocked('Invalid Chat settings receipt digest.')


@dataclass(frozen=True)
class ChatSettingsPlan:
    """Detached immutable bytes; a plan is never proof of permission/readiness."""
    _encoded: bytes

    @property
    def sha256(self):return hashlib.sha256(self._encoded).hexdigest()

    def to_dict(self):return json.loads(self._encoded)


class ChatSettings:
    def __init__(self, owner):
        from aurora_chat_catalog import ChatCatalog
        if not isinstance(owner, ChatCatalog) or not owner.allow_settings:
            raise TypeError('Use the explicitly enabled ChatCatalog settings service.')
        self.owner = owner

    def _base(self, chat_id):
        owner = self.owner;owner._refresh()
        if type(chat_id) is not str or not ID.fullmatch(chat_id):raise ValueError('Exact Chat ID required.')
        row = owner._rows.get(chat_id)
        if row is None or row['status'] != 'created':raise ChatCatalogBlocked('Chat allocation is not confirmed.')
        return row

    def _path(self, row, request_id):
        from pathlib import Path
        return Path(row['metadata']['slots']['context']['path']) / ('chat-settings-'+hashlib.sha256(request_id.encode()).hexdigest()+'.json')

    def _state(self, chat_id):
        row = self._base(chat_id);catalog_id = row['catalog_id']
        current = dict(catalog_id=catalog_id,chat_id=chat_id,revision=0,overrides={},
                       version=state_version(catalog_id,chat_id,0,{}),status='confirmed',pending=[])
        history = {current['version']:deepcopy(current)}
        for request, mutation in self.owner._journal_rows().items():
            admission = mutation['admission']
            if admission['command_name'] != 'SAVE_CHAT_SETTINGS' or admission['message_id'] != chat_id:continue
            receipt = mutation['receipt']
            if receipt is None:
                current['status']='uncertain';current['pending'].append(request);continue
            if current['pending']:raise ChatCatalogBlocked('Settings publication follows an unresolved prior write.')
            record = _read(self._path(row, request))
            if (set(record) != {'schema','intent','revision','before_version','after_version','overrides','recorded_at'}
                    or record['schema'] != SCHEMA or digest(record) != receipt['record_sha256']):
                raise ChatCatalogBlocked('Chat preferences no longer match their receipt.')
            intent = record['intent']
            if (type(intent) is not dict or set(intent) != {'schema','catalog_id','chat_id','expected_version','overrides','restores_version'}
                    or intent['schema'] != SCHEMA or intent['catalog_id'] != catalog_id or intent['chat_id'] != chat_id
                    or digest(intent) != admission['command_digest'] or intent['expected_version'] != current['version']
                    or record['before_version'] != current['version'] or receipt['before_version'] != current['version']
                    or type(record['revision']) is not int or record['revision'] != current['revision'] + 1
                    or receipt['revision'] != record['revision']
                    or record['overrides'] != normalized_overrides(intent['overrides'])):
                raise ChatCatalogBlocked('Chat preferences revision chain is invalid.')
            if (canonical(record['overrides']) != canonical(normalized_overrides(record['overrides']))
                    or canonical(intent['overrides']) != canonical(normalized_overrides(intent['overrides']))):
                raise ChatCatalogBlocked('Stored Chat preferences are not canonical registered values.')
            restored = intent['restores_version']
            if restored is not None and (type(restored) is not str or restored not in history or history[restored]['overrides'] != record['overrides']):
                raise ChatCatalogBlocked('Invalid settings restore provenance.')
            after = state_version(catalog_id,chat_id,record['revision'],record['overrides'])
            if (after != record['after_version'] or after != receipt['after_version']
                    or receipt['changed'] != (current['overrides'] != record['overrides'])):
                raise ChatCatalogBlocked('Chat preferences result differs from its receipt.')
            current.update(revision=record['revision'],version=after,overrides=record['overrides'])
            history[after] = deepcopy(current)
        return row,current,history

    def inspect(self, chat_id):
        with self.owner._lock:
            return deepcopy(self._state(chat_id)[1])

    def inspect_save(self, chat_id, overrides, *, expected_version, request_id):
        """Resolve one exact save intent without admission, publication or retry."""
        values=normalized_overrides(overrides);request_id=_request_id(request_id)
        with self.owner._lock:
            row,_,_=self._state(chat_id)
            from aurora_chat_catalog import CLIENT_ID
            saved=self.owner._journal.inspect_entry(client_id=CLIENT_ID,request_id=request_id)
            intent=dict(schema=SCHEMA,catalog_id=row['catalog_id'],chat_id=chat_id,
                        expected_version=expected_version,overrides=values,restores_version=None)
            status='not_admitted';receipt=None
            if saved is not None:
                admission=saved['admission']
                if (admission['command_name']!='SAVE_CHAT_SETTINGS' or admission['message_id']!=chat_id
                        or admission['command_digest']!=digest(intent)):
                    status='different_intent'
                else:
                    receipt=saved['terminal_receipt'];status='confirmed' if receipt else 'pending'
            return deepcopy(dict(catalog_id=row['catalog_id'],chat_id=chat_id,request_id=request_id,
                save_status=status,receipt=receipt,read_only=True,runtime_activation=False))

    def preview(self, chat_id, overrides, *, expected_version):
        values = normalized_overrides(overrides)
        with self.owner._lock:
            _,before,_ = self._state(chat_id)
            if before['status'] != 'confirmed' or before['version'] != expected_version:
                raise ChatCatalogBlocked('Chat settings are stale or uncertain; refresh before saving.')
            return dict(before=deepcopy(before),overrides=values,changed=values != before['overrides'],
                        runtime_activation=False,read_only=True)

    def save(self, chat_id, overrides, *, expected_version, request_id, check=lambda: None):
        """Replace the complete sparse override set under CAS; {} means Inherit."""
        return self._save(chat_id,overrides,expected_version=expected_version,request_id=request_id,check=check)

    def restore(self, chat_id, version, *, expected_version, request_id, check=lambda: None):
        """Publish historical preferences as a new revision, preserving all evidence."""
        with self.owner._lock:
            _,_,history = self._state(chat_id)
            if type(version) is not str or version not in history:raise ValueError('Select a verified historical settings version.')
            return self._save(chat_id,history[version]['overrides'],expected_version=expected_version,
                request_id=request_id,check=check,restores_version=version)

    def _save(self, chat_id, overrides, *, expected_version, request_id, check, restores_version=None):
        values=normalized_overrides(overrides);request_id=_request_id(request_id);owner=self.owner
        if type(expected_version) is not str or len(expected_version) != 64 or any(c not in '0123456789abcdef' for c in expected_version):
            raise ValueError('Exact observed Chat settings version required.')
        def guard():check();owner._refresh()
        with owner._lock:
            row=self._base(chat_id);guard()
            owner._authorize_chat(chat_id, 'settings')
            intent=dict(schema=SCHEMA,catalog_id=row['catalog_id'],chat_id=chat_id,
                expected_version=expected_version,overrides=values,restores_version=restores_version)
            command=canonical(intent).decode('utf-8')
            from aurora_chat_catalog import CLIENT_ID
            if owner._journal.inspect_entry(client_id=CLIENT_ID,request_id=request_id) is not None:
                return deepcopy(owner._journal.reserve(command,client_id=CLIENT_ID,request_id=request_id,
                    message_id=chat_id,command_name='SAVE_CHAT_SETTINGS'))
            _,before,_=self._state(chat_id)
            if before['status'] != 'confirmed' or before['version'] != expected_version:
                raise ChatCatalogBlocked('Chat settings are stale or uncertain; no new publication admitted.')
            count=sum(r['admission']['command_name']=='SAVE_CHAT_SETTINGS' for r in owner._journal_rows().values())
            if count >= MAX_SETTINGS_WRITES:raise ChatCatalogBlocked('Settings evidence capacity reached; nothing is evicted.')
            try:
                decision=owner._journal.reserve(command,client_id=CLIENT_ID,request_id=request_id,
                    message_id=chat_id,command_name='SAVE_CHAT_SETTINGS')
                if decision['decision'] != 'admitted':return deepcopy(decision)
                revision=before['revision']+1;after=state_version(row['catalog_id'],chat_id,revision,values)
                record=dict(schema=SCHEMA,intent=intent,revision=revision,before_version=before['version'],
                    after_version=after,overrides=values,recorded_at=utc_now())
                path=self._path(row,request_id);guard();_publish_new(path,record)
                guard()
                if _read(path) != record:raise ChatCatalogBlocked('Settings publication is unverified.')
                receipt=dict(schema=RECEIPT_SCHEMA,status='settings_saved',terminal=True,client_id=CLIENT_ID,
                    request_id=request_id,mutation_admission_id=decision['admission_id'],command_digest=decision['command_digest'],
                    catalog_id=row['catalog_id'],chat_id=chat_id,before_version=before['version'],after_version=after,
                    record_sha256=digest(record),revision=revision,changed=values != before['overrides'],
                    runtime_activation=False,replay_attempted=False,recorded_at=utc_now())
                if not owner._journal.record_terminal(receipt):raise ChatCatalogBlocked('Settings receipt unconfirmed.')
                state=self._state(chat_id)[1]
                return deepcopy(dict(decision='settings_saved',receipt=receipt,state=state))
            except BaseException:
                owner._faulted=True
                raise

    def plan(self, chat_id, *, inherited_values=None, inherited_version=None, request_overrides=None):
        """Freeze effective preferences/source; never verify credentials or dispatch."""
        with self.owner._lock:
            state=self._state(chat_id)[1]
            return self._plan(state, inherited_values, inherited_version, request_overrides)

    @staticmethod
    def initial_plan(catalog_id, chat_id, *, inherited_values, inherited_version, request_overrides):
        """Use the real plan builder for a preview of a not-yet-allocated empty Chat."""
        state = dict(catalog_id=catalog_id, chat_id=chat_id, status='confirmed', revision=0,
                     overrides={}, version=state_version(catalog_id, chat_id, 0, {}))
        return ChatSettings._plan(state, inherited_values, inherited_version, request_overrides)

    @staticmethod
    def _plan(state, inherited_values, inherited_version, request_overrides):
        chat_id = state['chat_id']
        if state['status'] != 'confirmed':raise ChatCatalogBlocked('Uncertain preferences cannot produce an effective route plan.')
        inherited=normalized_overrides({} if inherited_values is None else inherited_values)
        if inherited_values is not None and (type(inherited_version) is not str or not 1 <= len(inherited_version) <= 160 or any(ord(c)<32 for c in inherited_version)):
            raise ValueError('Provided defaults need an explicit bounded snapshot version.')
        if inherited_values is None and inherited_version is not None:raise ValueError('A defaults version requires provided values.')
        request=normalized_overrides({} if request_overrides is None else request_overrides)
        effective={'auth.mode':dict(value='openai_chatgpt',source='new_chat_default')}
        for source,values in [('provided_default',inherited),('chat_override',state['overrides']),('request_override',request)]:
            for key,value in values.items():effective[key]=dict(value=value,source=source)
        auth=effective['auth.mode']
        value=dict(schema=PLAN_SCHEMA,catalog_id=state['catalog_id'],chat_id=chat_id,
            settings_version=state['version'],settings_revision=state['revision'],effective=effective,
            inherited_snapshot=dict(version=inherited_version,values=inherited,verified_current=False),
            request_overrides=request,route=dict(mode=auth['value'],source=auth['source'],
                requires_resolution=auth['value'] not in ROUTE_MODES,access='not_checked',model_support='not_checked'),
            runtime_activation=False,execution_authorized=False)
        return ChatSettingsPlan(canonical(value))
