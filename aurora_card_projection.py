"""Explicit exact-message request projection; display and stored history are separate.

Hybrid is the new-session default; original and exact-selection paths remain.
No automatic summary, referenced-file reads, history mutation or replay.
"""
import copy
import hashlib
import json
import re

from aurora_message_card_reads import MAX_MESSAGE_BYTES, _field
from aurora_message_card_publication import validate_patch
from aurora_summary_cards import _json
from aurora_message_policy import protected_for, exemption
from aurora_card_evidence import FrozenCompletionReader
from aurora_history_presets import PRESET_MODES,normalize_preset,preset_candidates

LEGACY_CONFIG = '{"mode":"off"}'
DEFAULT_CONFIG = '{"mode":"hybrid"}'
MAX_CONFIG_CHARS = 12000
MAX_ITEMS = 32
MAX_PROJECTED_BYTES = 128*1024


def _unique(pairs):
    result = {}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate projection configuration field.')
        result[key] = value
    return result


def normalize_projection(value):
    """Shared setting authority; syntax only, no history or source access."""
    if not isinstance(value,str) or len(value)>MAX_CONFIG_CHARS:
        raise ValueError('Card projection requires bounded JSON text.')
    try:config=json.loads(value,object_pairs_hook=_unique)
    except (ValueError,RecursionError) as error:raise ValueError('Invalid card projection JSON.') from error
    if not isinstance(config,dict) or config.get('mode') not in ('off','selected',*PRESET_MODES):
        raise ValueError('Choose off, selected, hybrid, summary, description, preferred or original_references.')
    if config.get('responses_policy','reject') not in ('reject','fresh_chain_on_change'):
        raise ValueError('Card Responses policy must be reject or fresh_chain_on_change.')
    if config['mode']=='off':
        if set(config)-{'mode','responses_policy'}:raise ValueError('Off accepts mode and optional responses_policy only.')
        return _json(config,MAX_CONFIG_CHARS).decode('utf-8')
    if config['mode'] in PRESET_MODES:
        return _json(normalize_preset(config),MAX_CONFIG_CHARS).decode('utf-8')
    if (set(config)-{'mode','items','completion_evidence','responses_policy'} or 'items' not in config
            or not isinstance(config['items'],list) or not 1<=len(config['items'])<=MAX_ITEMS):
        raise ValueError('Selected projection requires 1..32 exact items.')
    if config.get('completion_evidence','current_task') not in ('current_task','current_or_frozen'):
        raise ValueError('Completion evidence must be current_task or explicit current_or_frozen.')
    seen=set()
    for item in config['items']:
        if not isinstance(item,dict) or set(item)!={'message_id','revision','view'}:
            raise ValueError('Each projection needs message_id, exact revision and view.')
        if not isinstance(item['message_id'],str) or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}',item['message_id']):
            raise ValueError('Use an exact message ID.')
        if item['message_id'] in seen:raise ValueError('Duplicate projection message ID.')
        seen.add(item['message_id'])
        if not isinstance(item['revision'],str) or not re.fullmatch('[0-9a-f]{64}',item['revision']):
            raise ValueError('Use the exact READ_MESSAGE_CARD/search revision.')
        if item['view'] not in ('description','summary'):
            raise ValueError('Choose description or summary explicitly; remove an item to keep its original.')
    normalized=_json(config,MAX_CONFIG_CHARS).decode('utf-8')
    return normalized


def require_full_history(config, full_context):
    """Compatibility name: selected retained context needs explicit fresh-chain policy."""
    config=json.loads(normalize_projection(config))
    if config['mode']!='off' and not full_context and config.get('responses_policy','reject')!='fresh_chain_on_change':
        raise ValueError('Card projection requires full-history transport or explicit responses_policy=fresh_chain_on_change for adaptive Responses. No fallback.')


def _original(row):
    status,text=_field(row,'original')
    if status not in ('present','empty'):raise ValueError('Card projection requires a text original.')
    return text


def _resolve(rows, item, *, policy_mode, completion, frozen_completion, evidence_policy):
    found=[row for row in rows if isinstance(row,dict) and row.get('message_id')==item['message_id']]
    if len(found)!=1:raise ValueError('Projection message missing or ambiguous; inspect and select again.')
    row=found[0]
    if hashlib.sha256(_json(row,MAX_MESSAGE_BYTES)).hexdigest()!=item['revision']:
        raise ValueError('Projection source/metadata changed; inspect a fresh revision or turn projection off.')
    if (row.get('role')!='assistant' or exemption(row) in {'Init','Handoff','Special','PinnedInfo','Pinned','Important'}
            or row.get('important') is True or row.get('pinned') is True
            or any(protected_for(row,kind,policy_mode) for kind in ('clear','delete','compaction','eviction'))):
        raise ValueError('Projection preserves user/system/protected messages; select ordinary assistant text only.')
    evidence=dict(source='untracked_message',task_completion='not_established')
    if 'response_origin' in row:
        if completion is None:raise ValueError('Tracked response needs its command-completion authority.')
        state=completion(row)
        evidence=dict(source='current_task',task_completion='not_established')
        if (evidence_policy=='current_or_frozen'
                and state.get('status') in ('not_recorded','not_recorded_in_current_task')):
            if frozen_completion is None:
                raise ValueError('Frozen completion reader is unavailable; keep original context.')
            saved=frozen_completion(row)
            state=saved['completion'];evidence=saved['evidence']
        if (state.get('routing_state')!='closed' or state.get('coverage')!='complete'
                or any(state.get('counts',{}).get(k,0) for k in ('pending','missing','unknown','failed','blocked','cancelled'))
                or any(state.get('proposals',{}).get(k,0) for k in ('held_count','rejected_count','suppressed_count'))):
            raise ValueError('Response commands are unresolved; keep original until completion is known.')
    view=item['view']
    if view=='original':
        _original(row)
        return row,evidence
    if view not in row:raise ValueError('Selected projection field is missing; no fallback summary is invented.')
    validate_patch({view:row[view]})
    if not row[view].strip():raise ValueError('Empty projection would hide the message; keep its original.')
    return row,evidence


def project_request(messages, labels, rows, config, *, policy_mode='legacy', full_context=True,
                    completion=None, frozen_completion=None, check=lambda:None):
    """Project only emitted history occurrences; caller holds HISTORY_LOCK.

Source revisions, role and actual emitted original must all agree. Work on
detached copies; failures cannot partially change caller data or source history.
"""
    canonical=normalize_projection(config)
    require_full_history(canonical,full_context)
    options=json.loads(canonical)
    audit=dict(mode=options['mode'],configuration_sha256=hashlib.sha256(canonical.encode()).hexdigest(),
        selected=0,projected_occurrences=0,rows=[],source_mutated=False,
        responses_policy=options.get('responses_policy','reject'),responses_identity='',
        completion_evidence_policy=options.get('completion_evidence','current_task'),
        provider_use='unknown',scope='Explicit retained assistant-message projection, not full-turn compaction.')
    if options['mode']=='off':return messages,labels,audit
    automatic=options['mode'] in PRESET_MODES
    if automatic:
        options['items'],audit['preset']=preset_candidates(rows,labels,options,check=check)
        audit['scope']='Bounded retained-message history preset; not full-turn reconstruction.'
    check()
    output=copy.deepcopy(messages);sources=copy.deepcopy(labels)
    used=0
    for item in options['items']:
        check()
        try:
            row,evidence=_resolve(rows,item,policy_mode=policy_mode,completion=completion,
                frozen_completion=frozen_completion,evidence_policy=audit['completion_evidence_policy'])
            original=_original(row)
        except (ValueError,OSError):
            if not automatic:raise
            reasons=audit['preset']['retained_reasons'];reasons['protected_missing_stale_or_unverified']=reasons.get('protected_missing_stale_or_unverified',0)+1
            continue
        view=item['view'];identity=item['message_id'];revision=item['revision']
        # Exact field pointers avoid ingesting large mutable file targets/labels.
        fields=['original','files','sections']
        if view=='description' and isinstance(row.get('summary'),str):fields.insert(0,'summary')
        pointers='\n'.join(f'READ_MESSAGE_CARD({identity},{revision},{field},0,{8 if field in ("files","sections") else 1024})' for field in fields)
        text=(f'[Aurora {view} of retained assistant message {identity}; original preserved. '
              'Metadata is not independent verification of task success.]\n'+(original if view=='original' else row[view])+
              '\n[Optional exact field reads; referenced files are not included.]\n'+pointers)
        size=len(text.encode('utf-8'))
        positions=[index for index,label in labels.items() if label.get('message_id')==identity
                   and label.get('component') in ('history','history_prefix')]
        reason=None
        if automatic and view!='original' and size>=len(original.encode('utf-8')):reason='no_byte_reduction'
        if used+size*len(positions)>MAX_PROJECTED_BYTES:
            if not automatic:raise ValueError('Projected request text exceeds 128KiB; narrow the explicit selection.')
            reason='projection_budget'
        if automatic and any(output[index].get('role')!='assistant' or output[index].get('content')!=original for index in positions):reason='emitted_source_changed'
        if reason:
            reasons=audit['preset']['retained_reasons'];reasons[reason]=reasons.get(reason,0)+1
            continue
        used+=size*len(positions)
        for index in positions:
            if output[index].get('role')!='assistant' or output[index].get('content')!=original:
                raise ValueError('Emitted history differs from the selected original; no projection applied.')
            output[index]['content']=text
            sources[index].update(card_source_revision=revision,card_projection_view=view,
                                  card_projection_digest=hashlib.sha256(text.encode()).hexdigest(),
                                  card_completion_source=evidence['source'])
        audit['rows'].append(dict(message_id=identity,revision=revision,view=view,
            status='projected' if positions else 'not_selected_by_history',occurrences=len(positions),
            emitted_text_digest=hashlib.sha256(text.encode()).hexdigest(),
            completion_evidence=evidence,original_chars=len(original),projected_chars=len(text),
            character_delta=(len(text)-len(original))*len(positions)))
    check()
    audit.update(selected=len(options['items']),projected_occurrences=sum(r['occurrences'] for r in audit['rows']))
    retained=[{k:r[k] for k in ('message_id','revision','view','occurrences','emitted_text_digest')}
              for r in audit['rows'] if r['occurrences']]
    if retained:audit['responses_identity']=hashlib.sha256(_json(retained,MAX_PROJECTED_BYTES)).hexdigest()
    return output,sources,audit


def response_completion(runtime,row):
    from aurora_delivery_receipts import response_origin_readback
    origin=response_origin_readback(row)
    if origin.get('content_matches_recorded') is not True:
        raise ValueError('Tracked response content no longer agrees with its origin.')
    identity=origin['origin']
    return runtime.TASK_CONTINUATION.response_command_completion(identity.get('task_id',''),identity['inference_request_id'])


def incremental_messages(messages, labels, retained_components):
    """Linked card requests inherit history; never resend unprojected prefix rows."""
    excluded=set(retained_components)|{'history','history_prefix'}
    return [copy.deepcopy(message) for index,message in enumerate(messages)
            if labels.get(index,{}).get('component') not in excluded]


def format_projection(audit):
    lines=[f"CARD REQUEST PROJECTION — {audit.get('mode','unknown')}",
        f"Selected {audit.get('selected',0)} · emitted occurrences {audit.get('projected_occurrences',0)} · originals preserved"]
    for row in audit.get('rows',[]):
        lines.append(f"{row['message_id']}: {row['view']} · {row['status']} · {row['original_chars']} → {row['projected_chars']} chars per occurrence · evidence {(row.get('completion_evidence') or {}).get('source','unknown')}")
    if audit.get('preset'):
        lines.append('Originals retained by preset: '+json.dumps(audit['preset']['retained_reasons'],sort_keys=True))
    if audit.get('responses_transition'):
        transition=audit['responses_transition']
        lines.append('Responses: '+transition['card_action']+' · inherits previous='+str(transition['inherits_previous_response'])+
                     ' · remote history deleted=False')
    lines.append('Actual projected text and reference overhead enter request token estimates; character savings are not exact token savings.')
    return '\n'.join(lines)
