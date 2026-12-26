"""Bounded retained-message search; matching, display and prompt inclusion differ.

No archive, referenced file, provider or live action is opened. Pagination binds
an exact retained prefix and normalized options, not just returned hits. Later
appends are explicitly outside that page set; edits/deletion invalidate it.
"""
import base64
import hashlib
import json
import re

from aurora_conversation_cards import card_preview, export_card
from aurora_message_card_reads import MAX_MESSAGE_BYTES, MAX_RESULT_CHARS, _field
from aurora_summary_cards import _json

COMMAND = 'SEARCH_MESSAGE_CARDS'
SIGNATURE = 'SEARCH_MESSAGE_CARDS(options_json_base64url)'
SUMMARY = ('Search retained messages by literal case-insensitive text in original/description/summary. '
           'Matching is independent of preferred/original/description/summary display. Optional roles '
           'and message_ids filters; empty query lists filtered rows. Exact IDs/revisions permit '
           'READ_MESSAGE_CARD expansion. Offset pages require expected_version and source_rows. Not historical, '
           'semantic, wildcard, Boolean or full-turn search. One command per batch; no context replacement.')
FIELDS = ('original', 'description', 'summary')
VIEWS = dict(preferred='Saved preference', original='Original', description='Description', summary='Summary')
MAX_ROWS = 5000
MAX_SOURCE_BYTES = 16*1024*1024
MAX_OPTIONS_BYTES = 8192


def normalize_options(options):
    """Reject unsupported search syntax/options instead of guessing their intent."""
    allowed = {'query', 'fields', 'view', 'roles', 'message_ids', 'offset', 'limit',
               'text_chars', 'max_links', 'expected_version', 'source_rows', 'missing_view'}
    _json(options, MAX_OPTIONS_BYTES)
    if not isinstance(options, dict) or set(options)-allowed:
        raise ValueError('Unsupported search options; use the documented retained-message contract.')
    result = dict(query='', fields=['original'], view='preferred', roles=[], message_ids=[],
                  offset=0, limit=2, text_chars=256, max_links=2, expected_version=None, source_rows=None,missing_view='next_available')
    result.update(options)
    if result['missing_view'] not in ('next_available','original','empty'):
        raise ValueError('missing_view must be next_available, original or empty.')
    if not isinstance(result['query'], str) or len(result['query'])>256:
        raise ValueError('query requires literal text up to256 Unicode characters.')
    if not isinstance(result['view'], str) or result['view'] not in VIEWS:
        raise ValueError('view must be preferred, original, description or summary; no full-turn reconstruction.')
    for key, maximum in (('fields',3), ('roles',4), ('message_ids',32)):
        values = result[key]
        if (not isinstance(values,list) or len(values)>maximum or
                any(not isinstance(value,str) for value in values) or len(set(values))!=len(values)):
            raise ValueError(f'{key} needs a unique bounded list of strings.')
    if not result['fields'] or set(result['fields'])-set(FIELDS):
        raise ValueError('fields must select original, description and/or summary.')
    if set(result['roles'])-{'user','assistant','system','tool'}:
        raise ValueError('Unsupported role filter.')
    if any(not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}', value) for value in result['message_ids']):
        raise ValueError('message_ids require exact retained IDs, not timestamps or expressions.')
    for key, low, high in (('offset',0,MAX_ROWS), ('limit',1,10), ('text_chars',1,2048), ('max_links',0,8)):
        if type(result[key]) is not int or not low<=result[key]<=high:
            raise ValueError(f'{key} requires an integer in {low}..{high}.')
    version = result['expected_version']
    if version is not None and (not isinstance(version,str) or not re.fullmatch('[0-9a-f]{64}',version)):
        raise ValueError('expected_version requires the exact search-page version.')
    if result['offset'] and version is None:
        raise ValueError('Nonzero offset requires expected_version from the previous search.')
    count = result['source_rows']
    if (version is None)!=(count is None) or (count is not None and (type(count) is not int or not 0<=count<=MAX_ROWS)):
        raise ValueError('Supply expected_version and its exact source_rows together for stable pagination.')
    return result


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate search option key.')
        result[key] = value
    return result


def parse_arguments(args):
    if (not isinstance(args,(list,tuple)) or len(args)!=1 or not isinstance(args[0],str)
            or not 1<=len(args[0])<=MAX_OPTIONS_BYTES*2
            or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}',args[0])):
        raise ValueError(SIGNATURE)
    try:
        raw = base64.b64decode(args[0]+'='*(-len(args[0])%4), altchars=b'-_', validate=True)
        if len(raw)>MAX_OPTIONS_BYTES:
            raise ValueError('Search options exceed the byte limit.')
        options = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise ValueError('Use bounded UTF-8 JSON encoded as base64url; duplicate keys are invalid.') from error
    return normalize_options(options)


def encode_search_command(options):
    """Create a copyable command, with no dispatch or side effects."""
    normalize_options(options)
    encoded = base64.urlsafe_b64encode(_json(options, MAX_OPTIONS_BYTES)).decode('ascii').rstrip('=')
    return f'{COMMAND}({encoded})'


def _excerpt(text, query):
    """Locate a casefold match without treating folded offsets as original offsets."""
    folded_offset = text.casefold().find(query.casefold())
    cursor = 0
    start = 0
    for index, character in enumerate(text):
        if cursor+len(character.casefold())>folded_offset:
            start = max(0,index-24)
            break
        cursor += len(character.casefold())
    end = min(len(text), start+96)
    return dict(text=text[start:end], offset=start, omitted_before=start, omitted_after=len(text)-end)


def search(rows, options, *, check=lambda:None):
    """Return detached bounded hits. Caller locks history for a coherent snapshot."""
    options = normalize_options(options)
    if not isinstance(rows,(list,tuple)):
        raise ValueError('Unsupported retained source shape.')
    count = options['source_rows'] if options['source_rows'] is not None else len(rows)
    if count>MAX_ROWS or count>len(rows):
        raise ValueError(f'Retained source exceeds {MAX_ROWS} rows or has an unsupported shape; no partial search.')
    digest = hashlib.sha256(_json({k:v for k,v in options.items() if k not in ('offset','expected_version','source_rows')},MAX_OPTIONS_BYTES))
    matches, seen, omitted, unavailable, size = [], set(), 0, 0, 0
    for row in rows[:count]:
        check()
        raw = _json(row,MAX_MESSAGE_BYTES)
        size += len(raw)
        if size>MAX_SOURCE_BYTES:
            raise ValueError('Retained source exceeds16MiB; no partial search or false complete result.')
        digest.update(len(raw).to_bytes(8,'big')); digest.update(raw)
        identity = row.get('message_id') if isinstance(row,dict) else None
        if not isinstance(identity,str) or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}',identity):
            omitted += 1
            continue
        if identity in seen:
            raise ValueError('Ambiguous duplicate message IDs in retained history; no search result selected.')
        seen.add(identity)
        if options['message_ids'] and identity not in options['message_ids']:
            continue
        if options['roles'] and row.get('role') not in options['roles']:
            continue
        values = {field:_field(row,field)[1] for field in options['fields']}
        valid = {field:value for field,value in values.items() if isinstance(value,str)}
        unavailable += len(values)-len(valid)
        matched = [field for field,value in valid.items() if options['query'].casefold() in value.casefold()]
        if not options['query'] or matched:
            matches.append((row,hashlib.sha256(raw).hexdigest(),matched,valid))
    version = digest.hexdigest()
    if options['expected_version'] is not None and version!=options['expected_version']:
        raise ValueError('Search source/options changed; restart at offset0 without expected_version. No automatic retry.')
    offset = options['offset']
    if offset>len(matches):
        raise ValueError('Offset exceeds this exact result set; no silent reset.')
    hits = []
    for row, revision, matched, valid in matches[offset:offset+options['limit']]:
        check()
        original_status, original = _field(row,'original')
        card, _ = export_card(row)
        shown = card_preview(dict(text=original if original is not None else '[Non-text original unavailable]',card=card),
                             VIEWS[options['view']],max_chars=options['text_chars'],max_links=options['max_links'],missing_view=options['missing_view'])
        timestamp = row.get('timestamp_iso')
        role = row.get('role')
        hits.append(dict(message_id=row['message_id'], revision=revision, original_status=original_status,
            role=role if isinstance(role,str) and len(role)<=32 else None,
            recorded_timestamp=timestamp if isinstance(timestamp,str) and len(timestamp)<=80 else None,
            matched_fields=matched, match_excerpt=_excerpt(valid[matched[0]],options['query']) if matched else None,
            view=shown['effective'], requested_view=shown['requested'], text=shown['text'], notices=shown['notices'],
            references=shown['links'], omitted_references=shown['omitted_links']))
    end = offset+len(hits)
    check()
    return dict(schema='aurora.message-card-search.v1', version=version,
        scope='Retained rows only; original transcript/archive/person search and full turns are not covered.',
        match=dict(query=options['query'],fields=options['fields'],method='literal casefold substring',
                   filter_only=not options['query'],display_independent=True),
        coverage=dict(source_rows=count,later_rows_not_searched=len(rows)-count,omitted_without_exact_id=omitted,
            unavailable_selected_fields=unavailable,missing_selected_ids=sorted(set(options['message_ids'])-seen),
            total_matches=len(matches),returned=len(hits),omitted_before=offset,omitted_after=len(matches)-end,
            next_offset=end if end<len(matches) else None),
        expansion='READ_MESSAGE_CARD(message_id,revision,field,offset,limit)',hits=hits,
        source_mutated=False,context_replacement=False,external_targets_opened=0)


def contract():
    return dict(parameter_validation='pre_dispatch',min_arguments=1,max_arguments=1,
        effects=SUMMARY,argument_style='positional',
        parameters=[dict(name='options_json_base64url',type='string',required=True)],
        options=dict(query='literal text <=256 chars; empty = filter-only',fields=list(FIELDS),
            view=list(VIEWS),missing_view=['next_available','original','empty'],roles=['user','assistant','system','tool'],message_ids='up to32 exact IDs',
            offset='0..5000; nonzero requires expected_version and source_rows',limit='1..10, default2',
            text_chars='1..2048, default256',max_links='0..8, default2',expected_version='exact page SHA-256',
            source_rows='exact coverage.source_rows; later appends excluded, edits/deletion reject'),
        encoder='aurora_message_card_search.encode_search_command(options)',
        result=dict(protocol='aurora_history_command_result_v1',
            failure_policy='Reject stale/ambiguous/oversized/cancelled searches; never silently truncate a receipt.',
            verification='Retained snapshot and search options; no source-file access, projection or task-success claim.'))


def execute(runtime, args, is_user):
    result = dict(schema_version='aurora_history_command_result_v1',command=COMMAND,
                  success=False,effect_status='not_applied',removed_count=0,added_count=0)
    token = runtime.COMMAND_WORK.current()
    try:
        options = parse_arguments(args)
        token.check()
        with runtime.HISTORY_LOCK:
            readback = search(runtime.get_chat_history_store(),options,check=token.check)
            before = _json(readback,MAX_SOURCE_BYTES)
            readback = runtime.sanitize_sensitive_payload(readback)
            readback['content_redacted'] = before!=_json(readback,MAX_SOURCE_BYTES)
            if readback['content_redacted']:
                readback['coverage_basis'] = 'Stored values before redaction; displayed lengths may differ.'
            token.check()
        result.update(success=True,effect_status='observed',readback=readback)
        if len(json.dumps(result,ensure_ascii=True))>min(MAX_RESULT_CHARS,runtime.COMMAND_READBACKS.record_chars-1024):
            raise ValueError('Search exceeds readback capacity; reduce limit/text_chars/max_links. No silent truncation.')
        token.check()
    except runtime.WorkCancelled:
        raise
    except (ValueError,TypeError) as error:
        result.update(success=False,effect_status='not_applied',reason=str(error))
        result.pop('readback',None)
    runtime.display_message('system' if result['success'] else 'error',json.dumps(result,ensure_ascii=False))
    if not is_user and not (runtime.READBACK_SCOPE=='reviewed' and runtime.TASK_CONTINUATION_MODE=='bounded'):
        runtime.publish_command_discovery(False,json.dumps(result,ensure_ascii=False))
    return result
