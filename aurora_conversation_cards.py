"""Bounded, presentation-only views of retained message-card metadata.

Original text, history editor revisions and request selection stay independent.
Reference availability describes a recorded claim; this module opens no targets.
"""
from copy import deepcopy
import hashlib
import re

from aurora_message_card_publication import FIELDS, validate_patch
from aurora_summary_cards import _json
from aurora_message_card_reads import MAX_MESSAGE_BYTES, LIST_FIELDS

CARD_VIEW_BYTES = 128 * 1024
CARD_ROW_BYTES = 32 * 1024
CARD_VIEWS = ('Original', 'Saved preference', 'Description', 'Summary')
MISSING_VIEWS = {'Next available':'next_available','Original only':'original','Show unavailable':'empty'}


def export_card(entry, *, remaining=CARD_VIEW_BYTES):
    """Export whole fields or explicit omissions; never silently shorten metadata."""
    patch = {key: entry[key] for key in FIELDS if key in entry}
    result = dict(revision=None, fields={}, status='available')
    try:
        result['revision'] = hashlib.sha256(_json(entry, MAX_MESSAGE_BYTES)).hexdigest()
    except (ValueError, TypeError):
        result['status'] = 'source_exceeds_limit_or_unsupported'
    used = 0
    for key in FIELDS:
        if key not in patch:
            result['fields'][key] = dict(status='missing')
            continue
        try:
            validate_patch({key: patch[key]})
            raw = _json(patch[key], 128*1024)
        except (ValueError, TypeError):
            result['fields'][key] = dict(status='unsupported_stored_value')
            continue
        size = len(raw)
        field = dict(status='present' if patch[key] else 'empty', total=len(patch[key]))
        if size > min(CARD_ROW_BYTES, remaining)-used:
            field['status'] = 'omitted_export_budget'
        else:
            field['value'] = deepcopy(patch[key])
            used += size
        result['fields'][key] = field
    return result, used


def card_preview(row, view='Saved preference', *, max_chars=16000, max_links=42, missing_view='next_available'):
    """Describe a detached exported row. Empty, absent and omitted remain distinct."""
    if view not in CARD_VIEWS or not 1 <= max_chars <= 32000 or not 0 <= max_links <= 42 or missing_view not in MISSING_VIEWS.values():
        raise ValueError('Use a documented card view and bounded preview.')
    fields = (row.get('card') or {}).get('fields', {})
    saved = fields.get('preferred_view', {}).get('value', 'original')
    requested = saved if view == 'Saved preference' else view.lower()
    if requested not in ('original', 'description', 'summary'):
        requested = 'original'
    effective, notices = requested, []
    field = fields.get(requested, {})
    if requested != 'original' and field.get('status') not in ('present', 'empty'):
        effective = 'unavailable' if missing_view=='empty' else 'original'
        summary=fields.get('summary',{})
        if requested=='description' and missing_view=='next_available' and summary.get('status')=='present' and summary.get('value'):
            effective='summary'
        suffix='no substitute selected' if effective=='unavailable' else f'showing {effective} preview'
        notices.append(f"{requested.title()}: {field.get('status', 'missing')}; {suffix}.")
    text = row.get('text') if effective == 'original' else '[Requested field unavailable]' if effective=='unavailable' else fields[effective]['value']
    if not isinstance(text, str):
        text = '[Text unavailable]'
        notices.append('Original text unavailable in this snapshot; inspect the exact source before expanding.')
    if effective == 'original' and row.get('shortened'):
        notices.append('Original export is shortened; this is not the full transcript.')
    if effective not in ('original','unavailable') and text == '':
        notices.append(f'{effective.title()} is explicitly empty.')
    if len(text) > max_chars:
        notices.append('Text shortened for this preview; stored text is unchanged.')
    links = []
    if effective == 'description' and fields.get('summary', {}).get('status') in ('present', 'empty'):
        links.append(dict(kind='field', field='Summary', label='Summary'))
    if effective != 'original':
        links.append(dict(kind='field', field='Original', label='Original message'))
    for name, kind in (('sections', 'section'), ('files', 'file')):
        field = fields.get(name, {})
        if field.get('status') in ('present', 'empty'):
            links.extend(dict(kind=kind, **deepcopy(item)) for item in field['value'])
        elif field.get('status') not in (None, 'missing'):
            notices.append(f'{name.title()}: {field["status"]}; inspect with READ_MESSAGE_CARD.')
    return dict(requested=requested, effective=effective, saved=saved, text=text[:max_chars],
                notices=notices, links=links[:max_links], omitted_links=max(0,len(links)-max_links),
                source_revision=(row.get('card') or {}).get('revision'), missing_view=missing_view, request_projection='unchanged')


def card_text(row, view, *, missing_view='next_available'):
    """Inline narrative with bounded reference labels; inspector supplies full pointers."""
    result = card_preview(row, view, max_chars=32000, max_links=4,missing_view=missing_view)
    # Preserve the old display exactly for ordinary rows and explicit Original.
    if view == 'Original':
        return row.get('text', '')
    parts = [result['text']]
    if result['effective'] != 'original' or result['notices']:
        parts.insert(0, f"[{result['effective'].title()} view · model input unchanged]")
    parts.extend('['+notice+']' for notice in result['notices'])
    if result['links']:
        labels = [str(item['label'])[:120].replace('\n',' ') for item in result['links']]
        parts.append('References: '+ ' · '.join(labels) + ' — Card / references…')
    if result['omitted_links']:
        parts.append(f"[{result['omitted_links']} further references in card inspector]")
    return '\n'.join(parts)


def field_read_command(row, field='original'):
    """Copyable bounded read for a source omitted from the GUI; never executes it."""
    identity = row.get('message_id', '')
    revision = (row.get('card') or {}).get('revision', '')
    if not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}', identity) or not isinstance(revision,str) or not re.fullmatch('[0-9a-f]{64}', revision):
        return None
    if field not in ('original', *FIELDS):
        raise ValueError('Unsupported field')
    return f'READ_MESSAGE_CARD({identity},{revision},{field},0,{8 if field in LIST_FIELDS else 2048})'
