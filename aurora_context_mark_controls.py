"""Contracts and transient receipt evidence for existing context commands.

No mark store, activation state, permission or receipt authority lives here.
Historical event normalization remains separate from validation of new commands.
"""
import math
import copy
import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from aurora_history_controls import HISTORY_RESULT_SCHEMA

_PUBLICATION = ContextVar('aurora_context_mark_publication', default=None)


TYPE_ALIASES = {
    'prompt': 'prompt_pin', 'promptpin': 'prompt_pin', 'prompt_pin': 'prompt_pin',
    'pin': 'operator_pin', 'local_pin': 'operator_pin', 'operator_pin': 'operator_pin',
    'operator/local_pin': 'operator_pin', 'search': 'search_pin', 'search_pin': 'search_pin',
    'retention': 'retention_class', 'retention_class': 'retention_class',
    'importance': 'importance_score', 'importance_score': 'importance_score',
    'retrieval_boost': 'retrieval_relevance_boost', 'retrieval_relevance': 'retrieval_relevance_boost',
    'retrieval_relevance_boost': 'retrieval_relevance_boost', 'drop': 'do_not_include',
    'omit': 'do_not_include', 'do_not_include': 'do_not_include', 'do-not-include': 'do_not_include',
}
APPROVAL_STATES = frozenset({'draft', 'requested', 'approved', 'rejected'})
APPROVAL_ALIASES = {**{v: v for v in APPROVAL_STATES}, **{v: 'approved' for v in ('yes', 'true', 'on', 'approve')}}
BOOL_ALIASES = {**dict.fromkeys(('1', 'true', 'yes', 'on', 'enabled', 'enable'), True),
                **dict.fromkeys(('0', 'false', 'no', 'off', 'disabled', 'disable'), False)}
OPTION_ALIASES = {
    'type': 'mark_type', 'mark': 'mark_type', 'approval_state': 'approval', 'status': 'approval',
    'suggestion_id': 'source_suggestion_id', 'candidate_id': 'pending_candidate_id',
    'command': 'source_command', 'confirmation': 'confirm', 'preview': 'preview_id', 'checklist': 'checklist_id',
}
CREATE_FIELDS = frozenset('mark_type approval value text note reason class score boost source_suggestion_id pending_candidate_id agent_id agent_role command_key source_command provenance_kind provenance_source policy_tags'.split())
FILTER_FIELDS = frozenset({'mark_type'})
APPROVE_FIELDS = frozenset({'mark_type', 'approval', 'note', 'reason'})
ACTIVATE_FIELDS = frozenset('confirm preview_id checklist_id note include_prompt_pins enforce_do_not_include'.split())
MARK_COMMANDS = frozenset({'MARK_CONTEXT', 'MARK_TURN', 'MARK_REPLY'})
COMMANDS = MARK_COMMANDS | frozenset({'CLEAR_CONTEXT_MARK', 'SET_CONTEXT_MARK_APPROVAL',
    'MARK_DO_NOT_INCLUDE', 'CLEAR_DO_NOT_INCLUDE', 'REQUEST_PROMPT_PIN',
    'APPROVE_PROMPT_PIN', 'REJECT_PROMPT_PIN', 'SET_PROMPT_INCLUSION_ACTIVATION'})
SIGNATURES = {
    **{n: n+'(target, mark_type=..., value=..., note=..., approval=draft|requested|approved|rejected)' for n in MARK_COMMANDS},
    'CLEAR_CONTEXT_MARK': 'CLEAR_CONTEXT_MARK(target|all, [mark_type=...])',
    'SET_CONTEXT_MARK_APPROVAL': 'SET_CONTEXT_MARK_APPROVAL(target, approval=..., [mark_type=...], [note=...])',
    'MARK_DO_NOT_INCLUDE': 'MARK_DO_NOT_INCLUDE([target=latest], [approval=approved], [note=...])',
    'CLEAR_DO_NOT_INCLUDE': 'CLEAR_DO_NOT_INCLUDE(target|all)',
    'REQUEST_PROMPT_PIN': 'REQUEST_PROMPT_PIN([target=latest], [approval=requested], [note=...])',
    'APPROVE_PROMPT_PIN': 'APPROVE_PROMPT_PIN(target, [note=...])',
    'REJECT_PROMPT_PIN': 'REJECT_PROMPT_PIN(target, [note=...])',
    'SET_PROMPT_INCLUSION_ACTIVATION': 'SET_PROMPT_INCLUSION_ACTIVATION([on|off], preview_id=..., checklist_id=..., confirm=offline_proof|rollback)',
}


def validate_mark_type(value, *, required=False):
    """Empty optional filter retains legacy any-type semantics; typos never do."""
    if not isinstance(value, str):
        raise ValueError('Context mark type must be text.')
    raw = value.strip().lower().replace(' ', '_')
    if not raw and not required:
        return ''
    if raw not in TYPE_ALIASES:
        raise ValueError('Unknown context mark type; select an existing type or omit the optional filter.')
    return TYPE_ALIASES[raw]


def validate_mark_approval(value, *, default='draft'):
    if not isinstance(value, str):
        raise ValueError('Context mark approval must be text.')
    raw = value.strip().lower()
    if not raw and default is not None:
        return default
    if raw not in APPROVAL_ALIASES:
        raise ValueError('Approval must be draft, requested, approved or rejected.')
    return APPROVAL_ALIASES[raw]


def parse_inclusion_boolean(value, *, default):
    if not isinstance(value, str):
        raise ValueError('Prompt Inclusion flag must be a boolean spelling.')
    raw = value.strip().lower()
    if not raw:
        return bool(default)
    if raw not in BOOL_ALIASES:
        raise ValueError('Prompt Inclusion flag must be on/off or another supported boolean spelling.')
    return BOOL_ALIASES[raw]


def review_timestamp_fresh(snapshot, *, now, max_age_seconds):
    """Finite, nonfuture timestamp within an explicit age; never consult a clock."""
    if not isinstance(snapshot, dict):
        return False
    values = (snapshot.get('generated_at_epoch'), now, max_age_seconds)
    if any(isinstance(v, bool) for v in values):
        return False
    try:
        generated, current, maximum = map(float, values)
    except (TypeError, ValueError, OverflowError):
        return False
    return all(map(math.isfinite, (generated, current, maximum))) and generated > 0 and 0 <= current-generated <= maximum


def _segments(text):
    """Legacy semicolon/newline option groups, with exact quotes/nesting."""
    parts, current, stack = [], [], []
    quote, escaped = '', False
    for i, char in enumerate(text):
        if quote:
            current.append(char)
            if escaped: escaped = False
            elif char == '\\': escaped = True
            elif char == quote: quote = ''
            continue
        word_apostrophe = char == "'" and i > 0 and i+1 < len(text) and text[i-1].isalnum() and text[i+1].isalnum()
        if char in '\"\'' and not word_apostrophe: quote = char
        elif char in '([{': stack.append(char)
        elif char in ')]}':
            if not stack or stack.pop() != {')':'(', ']':'[', '}':'{'}[char]:
                raise ValueError('Unbalanced context option brackets.')
        elif char in ';\r\n' and not stack:
            if ''.join(current).strip(): parts.append(''.join(current).strip())
            current = []
            continue
        current.append(char)
    if quote or stack:
        raise ValueError('Incomplete quoted or bracketed context option.')
    if ''.join(current).strip(): parts.append(''.join(current).strip())
    return parts


def _options(args, allowed):
    options, seen = {}, set()
    for segment in _segments('; '.join(args)):
        separators = [i for i, char in enumerate(segment) if char in '=:']
        if not separators:
            raise ValueError('Context options require a named key=value pair.')
        first = min(separators)
        key, value = segment[:first], segment[first+1:]
        key = key.strip().lower().replace(' ', '_')
        canonical = OPTION_ALIASES.get(key, key)
        if key in seen: raise ValueError('Repeated context option: '+key)
        seen.add(key)
        if canonical not in allowed: raise ValueError('Unknown context option: '+key)
        value = value.strip()
        if len(value) >= 2 and value[0] in '\"\'' and value[-1] == value[0]: value = value[1:-1]
        if canonical == 'mark_type': value = validate_mark_type(value)
        elif canonical == 'approval' and value: value = validate_mark_approval(value)
        elif canonical in ('include_prompt_pins', 'enforce_do_not_include') and value:
            value = 'on' if parse_inclusion_boolean(value, default=True) else 'off'
        elif canonical == 'confirm': value = value.lower()
        if canonical in options and options[canonical] != value:
            raise ValueError('Conflicting aliases for context option: '+canonical)
        options[canonical] = value
    return options


def parse_context_mark_arguments(name, args):
    """Pure preflight; returns detached canonical options also used by handlers."""
    if not isinstance(name, str): raise ValueError('Context command name must be text.')
    name = name.upper()
    if name not in COMMANDS: raise ValueError('Unknown Context Marks command.')
    if not isinstance(args, (list, tuple)) or any(not isinstance(v, str) for v in args):
        raise ValueError('Context command arguments must be text.')
    if name == 'SET_PROMPT_INCLUSION_ACTIVATION':
        if not args: return dict(operation='query', target='', options={})
        action = args[0].strip().lower()
        if action not in {'on','true','1','enable','enabled','off','false','0','disable','disabled'}:
            raise ValueError('Prompt Inclusion activation requires on/off.')
        options = _options(args[1:], ACTIVATE_FIELDS)
        on = action in {'on','true','1','enable','enabled'}
        if on:
            if options.get('confirm') != 'offline_proof' or not options.get('preview_id') or not options.get('checklist_id'):
                raise ValueError('Activation needs preview_id, checklist_id and confirm=offline_proof.')
            if not any(parse_inclusion_boolean(options.get(k, ''), default=True) for k in ('include_prompt_pins','enforce_do_not_include')):
                raise ValueError('Activation must select at least one effect.')
        elif options.get('confirm') and options['confirm'] not in {'rollback','off','disable','disabled','yes','confirmed'}:
            raise ValueError('Deactivation confirmation must be rollback/off/yes or a supported alias.')
        return dict(operation='on' if on else 'off', target='', options=options)
    default_target = name in {'REQUEST_PROMPT_PIN','MARK_DO_NOT_INCLUDE'}
    target = args[0].strip() if args else 'latest' if default_target else ''
    if not target: raise ValueError('Context command requires a target.')
    allowed = CREATE_FIELDS if name in MARK_COMMANDS or default_target else APPROVE_FIELDS if name == 'SET_CONTEXT_MARK_APPROVAL' else FILTER_FIELDS if name in {'CLEAR_CONTEXT_MARK','CLEAR_DO_NOT_INCLUDE'} else frozenset({'note','reason'})
    options = _options(args[1:], allowed)
    if name in MARK_COMMANDS:
        options['mark_type'] = validate_mark_type(options.get('mark_type', ''), required=True)
    if name == 'SET_CONTEXT_MARK_APPROVAL':
        if target.lower() == 'all': raise ValueError('Approval updates require a specific mark id or target; refusing all.')
        options['approval'] = validate_mark_approval(options.get('approval', ''), default=None)
    if name in {'APPROVE_PROMPT_PIN','REJECT_PROMPT_PIN'} and target.lower() == 'all':
        raise ValueError('Approval updates require a specific mark id or target; refusing all.')
    forced = 'prompt_pin' if name == 'REQUEST_PROMPT_PIN' else 'do_not_include' if name in {'MARK_DO_NOT_INCLUDE','CLEAR_DO_NOT_INCLUDE'} else ''
    if forced and options.get('mark_type') and options['mark_type'] != forced:
        raise ValueError('Mark type conflicts with the selected command.')
    return dict(operation='mark' if name in MARK_COMMANDS or default_target else 'clear' if name.startswith('CLEAR_') else 'approval', target=target, options=options)


def describe_context_mark_contract(name):
    name = name.upper()
    allowed = (ACTIVATE_FIELDS if name == 'SET_PROMPT_INCLUSION_ACTIVATION' else
               CREATE_FIELDS if name in MARK_COMMANDS or name in {'REQUEST_PROMPT_PIN','MARK_DO_NOT_INCLUDE'} else
               APPROVE_FIELDS if name == 'SET_CONTEXT_MARK_APPROVAL' else
               FILTER_FIELDS if name in {'CLEAR_CONTEXT_MARK','CLEAR_DO_NOT_INCLUDE'} else frozenset({'note','reason'}))
    first = (dict(name='action', type='enum', required=False, omitted='read_current_value',
                  values=['on','true','1','enable','enabled','off','false','0','disable','disabled'])
             if name == 'SET_PROMPT_INCLUSION_ACTIVATION' else
             dict(name='target', type='string', required=name not in {'REQUEST_PROMPT_PIN','MARK_DO_NOT_INCLUDE'},
                  omitted='latest' if name in {'REQUEST_PROMPT_PIN','MARK_DO_NOT_INCLUDE'} else 'rejected'))
    return dict(parameter_validation='pre_dispatch', argument_style='target_and_named_options',
        parameters=[first, dict(name='options', type='named_options', fields=sorted(allowed),
            semantics='key=value or key:value, separated by command commas or unquoted semicolons/newlines; quoted/nested values retained; repeated keys and conflicting aliases reject.')],
        effects='context_mark_metadata_or_explicit_prompt_inclusion', scope='existing_context_mark_store_and_runtime_session',
        option_fields=sorted(allowed),
        aliases=dict(option_names={k:v for k,v in OPTION_ALIASES.items() if v in allowed},
                     mark_types=dict(TYPE_ALIASES) if 'mark_type' in allowed else {},
                     approval=dict(APPROVAL_ALIASES) if 'approval' in allowed else {},
                     boolean=dict(BOOL_ALIASES) if allowed == ACTIVATE_FIELDS else {}),
        semantics='Exact command-specific option validation; preserve metadata-only defaults, explicit activation and legacy stored events. Invalid syntax rejects the whole batch. Handler failures stop dependent commands.',
        result=dict(protocol=HISTORY_RESULT_SCHEMA, receipt_field='history_command_results',
                    result_kind='prompt_inclusion' if name=='SET_PROMPT_INCLUSION_ACTIVATION' else 'context_marks',
                    failure_policy='Typed bounded before/after evidence and publication phases; partial/unverified effects remain uncertain. Failed or cancelled work stops the tail; never rollback or replay implicitly.',
                    verification='Observed mark-event append or runtime activation assignment and bounded readback; not full history, power-loss durability, request inclusion or model consumption.'))


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _event_bytes(event):
    return (json.dumps(event, ensure_ascii=True, sort_keys=True, allow_nan=False)+'\n').encode('utf-8')


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


@contextmanager
def context_publication_scope(check=lambda: None):
    """Collect only this command's effects; no persistence or admission authority."""
    state = dict(check=check, entries=[])
    marker = _PUBLICATION.set(state)
    try:
        yield state['entries']
    finally:
        _PUBLICATION.reset(marker)


def context_publication_started(kind, value, *, mark_id=''):
    """Called immediately before the existing write/assignment can begin."""
    state = _PUBLICATION.get()
    if state is None:
        return None
    state['check']()
    if kind not in ('mark_event', 'activation_state'):
        raise ValueError('Unknown context publication kind.')
    raw = _event_bytes(value) if kind == 'mark_event' else _canonical(value)
    entry = dict(kind=kind, sha256=_digest(raw), logical_bytes=len(raw), completed=False,
                 digest_basis='sorted_ascii_event_json_lf' if kind=='mark_event' else 'canonical_activation_json')
    if mark_id:
        entry['mark_id'] = str(mark_id)[:128]
    state['entries'].append(entry)
    return entry


def context_publication_completed(entry):
    """Write/close or setter returned. Completion is not a power-loss guarantee."""
    if entry is not None:
        entry['completed'] = True


def context_state_evidence(store, activation, *, event_limit=1000, active_limit=200):
    """Body-free, bounded projection of one strict-window read and activation state."""
    active, recent, summary = store['active_marks'], store['recent_events'], store['summary']
    if not isinstance(active, list) or not isinstance(recent, list) or not isinstance(summary, dict):
        raise ValueError('Invalid context mark snapshot.')
    marks_version = _digest(_canonical(store))
    activation_version = _digest(_canonical(activation))
    mark_ids = [str(row.get('mark_id', ''))[:128] for row in active[:32]]
    return dict(version=_digest(_canonical([marks_version, activation_version])),
        marks=dict(version=marks_version, active_count=len(active), event_count_scanned=summary['event_count_scanned'],
            active_ids=mark_ids, active_ids_omitted=max(0,len(active)-len(mark_ids)),
            recent_event_sha256s=[_digest(_event_bytes(row)) for row in recent[-12:]],
            event_window_limit=event_limit, active_window_limit=active_limit,
            event_window_may_be_capped=summary['event_count_scanned']>=event_limit,
            active_window_may_be_capped=len(active)>=active_limit),
        activation=dict(version=activation_version, **{key:activation[key] for key in
            ('enabled','status','include_prompt_pins','enforce_do_not_include','offline_proof_status','live_model_payload_mutation_allowed')}),
        bodies_saved=False, scope='strict_retained_mark_window_and_runtime_activation',
        notice='Observed bounded state; not the full event log, payload inclusion, power-loss durability or model consumption.')


def finish_context_result(result, publications, handler_succeeded):
    """Classify evidence independently of a handler's Boolean response."""
    value = copy.deepcopy(result)
    entries = copy.deepcopy(publications)
    before, after = value.get('before'), value.get('after')
    confirmed = bool(entries) and after is not None and all(
        row['completed'] and (row['sha256'] in after['marks']['recent_event_sha256s']
            if row['kind']=='mark_event' else row['sha256']==after['activation']['version']) for row in entries)
    missing_effect = handler_succeeded and value.get('operation')!='query' and not entries
    observed_change = before['version']!=after['version'] if before is not None and after is not None else None
    untracked_change = observed_change is True and not entries and value.get('operation')!='query'
    uncertain = (bool(entries) and not confirmed) or missing_effect or untracked_change
    success = bool(handler_succeeded and not value.get('error_type') and not value.get('cancelled') and after is not None and not uncertain)
    value.update(success=success, publications=entries, publication_attempted=bool(entries), publication_confirmed=confirmed,
        observed_change=observed_change, changed=None if uncertain else observed_change,
        before_version=before['version'] if before else '', after_version=after['version'] if after else '',
        effect_status='failed_uncertain' if uncertain else 'applied' if entries else 'queried' if success else 'not_applied',
        no_automatic_replay=True, rollback_attempted=False)
    if missing_effect:
        value['reason'] = 'Handler reported success without the expected publication evidence.'
    elif untracked_change:
        value['reason'] = (value.get('reason','')+' Observed state changed without correlated publication evidence.').strip()
    if not success and not value.get('reason'):
        value['reason'] = 'Context command failed; inspect publication evidence before any new action.'
    return value
