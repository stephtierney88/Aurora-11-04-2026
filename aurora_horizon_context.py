"""Bounded horizon previews and optional request projections; stored memory is retained.

The source is one validated bundle. Native identity survives display mapping;
row caps and character budget omit whole rows, never truncate retained text.
"""
from __future__ import annotations

import hashlib
import json
import copy
import re

from aurora_horizon_bundle import (NATIVE_HORIZONS, EXTENDED_HORIZONS,
    COLLAPSED_HORIZONS, project_bundle, validate_bundle)
from aurora_context_accounting import inspect_payload


def pinned_horizon_span(text, start, end):
    """Record the exact generator-owned range, without changing legacy text."""
    if not isinstance(text, str) or type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(text):
        raise ValueError('Invalid generated horizon range.')
    return dict(schema='aurora_pinned_horizon_span_v1', start=start, end=end,
                text_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest())


def project_pinned_horizons(entries):
    """Remove only a proven generated range from detached request copies.

    Older/edited/unproven PinnedInfo rejects; no header guessing or text dedupe.
    Other pinned messages and unrelated generated sections are preserved.
    """
    projected, evidence = [], []
    for entry in entries:
        if entry.get('Exemption') != 'PinnedInfo':
            projected.append(entry)
            continue
        proof = entry.get('horizon_span')
        content = entry.get('content')
        text = content.get('text') if isinstance(content, dict) else None
        if (entry.get('message_id') != 'runtime:pinned-information' or not isinstance(proof, dict)
                or proof.get('schema') != 'aurora_pinned_horizon_span_v1'
                or not isinstance(content, dict) or content.get('type') != 'text'):
            raise ValueError('PinnedInfo lacks generated horizon evidence. Wait for its runtime refresh or select legacy horizon context.')
        expected = pinned_horizon_span(text, proof.get('start'), proof.get('end'))
        if proof != expected:
            raise ValueError('PinnedInfo changed after generation; refresh it or select legacy horizon context. No text was guessed away.')
        value = copy.deepcopy(entry)
        value['content']['text'] = text[:proof['start']] + text[proof['end']:]
        value['token_count'] = None
        projected.append(value)
        evidence.append(dict(message_id=entry['message_id'], source_digest=proof['text_sha256'],
            projected_digest=hashlib.sha256(value['content']['text'].encode('utf-8')).hexdigest(),
            removed_chars=proof['end']-proof['start']))
    return projected, evidence


def prepare_horizon_request(runtime, mode, rows_per_bucket, max_chars, *, full_context, responses_policy='reject', check_cancel=lambda: None):
    """Freeze optional context under existing locks; no new writer or provider."""
    if responses_policy not in ('reject', 'fresh_chain_on_change'):
        raise ValueError('Unknown horizon Responses policy.')
    if mode == 'legacy':
        return dict(messages=[], audit=dict(mode=mode, status='legacy', reason='legacy_dual_source', assembled=False,
            responses_policy=responses_policy))
    validate_context_options(view=mode, rows_per_bucket=rows_per_bucket, max_chars=max_chars)
    if not full_context and responses_policy != 'fresh_chain_on_change':
        raise ValueError('Selected horizon context requires full history or explicit fresh_chain_on_change for API Responses; no fallback.')
    check_cancel()
    with runtime.SETTINGS_TRANSACTION_LOCK, runtime.GOAL_LOCK:
        state = runtime.agent_state.horizon_extension
        extension = state.export() if state is not None else None
        from aurora_horizon_bundle import from_task_document
        bundle = from_task_document(runtime.build_horizon_extension_source(), extension=extension)
        candidate = preview_horizon_context(bundle, extension_enabled=runtime.HORIZON_EXTENSION == 'enabled',
            view=mode, rows_per_bucket=rows_per_bucket, max_chars=max_chars, check_cancel=check_cancel)
    audit = {key: copy.deepcopy(candidate[key]) for key in ('source_version', 'options', 'extension_enabled',
        'coverage', 'native_counts', 'shown_by_native', 'omitted_by_disabled', 'omitted_by_cap',
        'omitted_by_budget', 'shown_count', 'omitted_count', 'text_chars', 'text_sha256')}
    audit.update(mode=mode, status='prepared', reason='frozen_horizon_source', assembled=False,
        scope='Request-local projection; originals retained. Counts describe prepared content, not provider use.',
        pinned_projections=[], responses_policy=responses_policy)
    return dict(messages=[dict(role='system', content=candidate['text'])], audit=audit)


def format_horizon_request(audit):
    """Concise source/omission explanation for the existing accounting inspector."""
    lines=['HORIZON CONTEXT — '+audit.get('status','unknown'), 'Mode: '+audit.get('mode','unknown')]
    lines.append('Retained Responses policy: '+audit.get('responses_policy','reject'))
    transition=audit.get('responses_transition') or {}
    if transition:
        lines.append('Horizon transition: '+transition.get('horizon_action','unknown')+
            ('; fresh chain' if transition.get('fresh_chain') else '; continuing chain'))
    if audit.get('source_version'):
        lines.extend(['Source: '+audit['source_version'],
            f"Shown {audit['shown_count']} · omitted {audit['omitted_count']} · text characters {audit['text_chars']}"])
        for reason in ('disabled', 'cap', 'budget'):
            counts=audit.get('omitted_by_'+reason,{})
            lines.append('Omitted by '+reason+': '+', '.join(f'{name}={count}' for name,count in counts.items() if count) if any(counts.values()) else 'Omitted by '+reason+': none')
        lines.append('Generated PinnedInfo horizon characters replaced: '+str(sum(x['removed_chars'] for x in audit.get('pinned_projections',[]))))
    lines.append(audit.get('scope','Legacy snapshot/PinnedInfo behavior remains selected.'))
    return '\n'.join(lines)


def horizon_request_identity(prepared):
    """Bind a prepared horizon component for the optional retained-chain adapter.

    No policy is enabled here. Request IDs, accounting and mutable display evidence
    do not change identity; exact source, options and model-visible text do.
    """
    if not isinstance(prepared, dict) or not isinstance(prepared.get('audit'), dict):
        raise ValueError('A prepared horizon component and its audit are required.')
    audit = prepared['audit']; messages = prepared.get('messages')
    mode = audit.get('mode')
    if mode == 'legacy':
        if messages != []:
            raise ValueError('Legacy horizon identity cannot conceal selected content.')
        return ''
    options = audit.get('options')
    if not isinstance(options, dict) or set(options) != {'view','rows_per_bucket','max_chars'}:
        raise ValueError('Exact horizon options are required.')
    validate_context_options(**options)
    if mode != options['view'] or type(audit.get('extension_enabled')) is not bool:
        raise ValueError('Horizon mode and eligibility must match the prepared component.')
    if not isinstance(audit.get('source_version'),str) or not re.fullmatch(r'[0-9a-f]{64}',audit['source_version']):
        raise ValueError('An exact horizon source version is required.')
    if (not isinstance(messages,list) or len(messages)!=1 or not isinstance(messages[0],dict)
            or set(messages[0])!={'role','content'} or messages[0]['role']!='system'
            or not isinstance(messages[0]['content'],str)):
        raise ValueError('One exact system horizon component is required.')
    text = messages[0]['content']
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
    if digest != audit.get('text_sha256') or len(text)>options['max_chars']:
        raise ValueError('Horizon text changed after preparation or exceeds its bound.')
    identity = dict(schema='aurora_horizon_request_identity_v1',mode=mode,options=options,
        source_version=audit['source_version'],extension_enabled=audit['extension_enabled'],text_sha256=digest)
    return hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def validate_context_options(*, view='full', rows_per_bucket=5, max_chars=8000):
    """Closed selectors and integer bounds; not storage caps or request settings."""
    if view not in ('full', 'collapsed'):
        raise ValueError('Context view must be full or collapsed.')
    if type(rows_per_bucket) is not int or not 0 <= rows_per_bucket <= 32:
        raise ValueError('Context rows per display bucket must be 0..32.')
    if type(max_chars) is not int or not 512 <= max_chars <= 64000:
        raise ValueError('Context text budget must be 512..64000 characters.')
    return dict(view=view, rows_per_bucket=rows_per_bucket, max_chars=max_chars)


def preview_horizon_context(bundle, *, extension_enabled=False, view='full',
                            rows_per_bucket=5, max_chars=8000, check_cancel=lambda: None):
    """Prepare one complete candidate and detached omission/accounting evidence.

    Disabled extension rows cannot consume a collapsed bucket's quota. A too-big
    row is omitted whole; later smaller rows may fit. Goal status is read from
    exact links, never guessed from matching text. Digests are not edit tokens.
    """
    options = validate_context_options(view=view, rows_per_bucket=rows_per_bucket, max_chars=max_chars)
    if type(extension_enabled) is not bool:
        raise ValueError('Extension enabled must be a boolean.')
    check_cancel()
    frozen = validate_bundle(bundle)
    source = project_bundle(frozen, view=view, limit=1)
    # Preserve the original source version/counts/coverage even when extension
    # rows are deliberately ineligible for this candidate.
    candidate = validate_bundle(frozen)
    disabled = dict.fromkeys(NATIVE_HORIZONS, 0)
    if not extension_enabled:
        for native in EXTENDED_HORIZONS:
            disabled[native] = len(candidate['extension']['rows'][native])
            candidate['extension']['rows'][native] = []
    buckets = NATIVE_HORIZONS if view == 'full' else COLLAPSED_HORIZONS
    page = project_bundle(candidate, view=view,
                          limits={name: rows_per_bucket for name in buckets}, limit=200)
    # At most 6 * 32 eligible rows; no undisclosed pagination omission.
    assert page['omitted_after'] == 0
    task = frozen['task'].get('state', frozen['task'])
    goals = {}
    pending = list(task.get('goals_list', []))
    while pending:
        goal = pending.pop()
        if goal.get('uid'):
            goals[goal['uid']] = goal.get('status')
        pending.extend(goal.get('sub_goals', []))
    header = ('Horizon memory (reference data; no action is executed by this view).\n'
              'Source bundle: ' + source['source_version'] + '\n'
              'View: ' + view + '. Omitted rows remain in their native stores; use SHOW_EXTENDED_HORIZONS to inspect.\n')
    # Fixed-width counters reserve their entire overhead before row selection.
    footer_template = '\nShown: {:06d}; omitted: {:06d}. Unlinked/missing links are not completion evidence.\n'
    reserved = len(header) + len(footer_template.format(0, 0))
    used = reserved
    budget_omitted = dict.fromkeys(NATIVE_HORIZONS, 0)
    shown = dict.fromkeys(NATIVE_HORIZONS, 0)
    entries, lines = [], []
    for row in page['entries']:
        check_cancel()
        record = {key: row[key] for key in ('native_horizon', 'display_horizon',
            'source_index', 'entry_id', 'revision', 'goal_uid', 'link_state', 'text')}
        record['goal_status'] = goals.get(row['goal_uid']) if row['goal_uid'] else None
        # JSON escaping keeps literal multiline/command-like text on one data row.
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n'
        if used + len(line) > max_chars:
            budget_omitted[row['native_horizon']] += 1
            continue
        used += len(line)
        shown[row['native_horizon']] += 1
        entries.append({key: row[key] for key in ('native_horizon', 'display_horizon',
            'source_index', 'entry_id', 'revision', 'record_digest', 'identity', 'link_state')})
        lines.append(line)
    total = sum(source['native_counts'].values())
    text = header + ''.join(lines) + footer_template.format(len(entries), total-len(entries))
    if len(text) > max_chars:
        raise ValueError('Context budget cannot hold its source/coverage envelope.')
    check_cancel()
    accounting = inspect_payload({'messages': [{'role': 'system', 'content': text}]})
    check_cancel()
    return dict(schema_version='aurora_horizon_context_preview_v1', preview_only=True,
        mutation=False, prompt_inclusion=False, source_version=source['source_version'],
        options=options, extension_enabled=extension_enabled, coverage=source['coverage'],
        native_counts=source['native_counts'], shown_by_native=shown,
        omitted_by_disabled=disabled, omitted_by_cap=page['omitted_by_cap'],
        omitted_by_budget=budget_omitted, shown_count=len(entries), omitted_count=total-len(entries),
        text=text, text_chars=len(text), text_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),
        entries=entries, candidate_accounting=accounting,
        scope='Candidate text only, not the current/next whole request. Preview receipt overhead is additional. '
              'Legacy snapshot/PinnedInfo and stored memory are unchanged; no provider call or automatic scheduling.')
