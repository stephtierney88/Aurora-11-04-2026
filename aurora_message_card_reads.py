"""Explicit bounded current-message field reads, without card publication.

One retained message is not a completed tool turn. Inspection never fills missing
metadata, changes the preferred view or opens referenced files. Existing command
readback policy owns delivery of this data to the model.
"""
from copy import deepcopy
import hashlib
import json
import re

from aurora_summary_cards import _json

COMMAND = 'READ_MESSAGE_CARD'
SIGNATURE = 'READ_MESSAGE_CARD(message_id[, revision, field[, offset[, limit]]])'
FIELDS = ('original', 'description', 'summary', 'preferred_view', 'files', 'sections', 'comment', 'tags', 'keywords')
LIST_FIELDS = ('files', 'sections', 'tags', 'keywords')
SUMMARY = ('Inspect one exact retained message ID to obtain its field-read revision, then read one '
           'field at that revision. Fields: original, description (alias details_short), summary, '
           'preferred_view, files, sections, comment, tags, keywords. Text pages use Unicode characters; list fields use '
           'list entries. Missing metadata stays absent. Not full-turn reconstruction, publication, '
           'search or context replacement. One command per batch; no referenced target is opened.')
MAX_MESSAGE_BYTES = 2*1024*1024
MAX_RESULT_CHARS = 4500


def parse_arguments(args):
    if (not isinstance(args, (list, tuple)) or len(args) not in (1, 3, 4, 5)
            or any(not isinstance(arg, str) for arg in args)
            or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}', args[0])):
        raise ValueError(SIGNATURE)
    result = dict(message_id=args[0], operation='inspect')
    if len(args)==1:
        return result
    revision, field = args[1:3]
    if not re.fullmatch('[0-9a-f]{64}', revision):
        raise ValueError('Use the exact field-read revision returned by READ_MESSAGE_CARD(id).')
    field = 'description' if field=='details_short' else field
    if field not in FIELDS:
        raise ValueError('Choose a documented field; arbitrary expressions are not evaluated.')
    numbers = args[3:]
    if any(not re.fullmatch('[0-9]{1,8}', value) for value in numbers):
        raise ValueError('Offset/limit require unsigned decimal integers.')
    offset = int(numbers[0]) if numbers else 0
    structured = field in LIST_FIELDS
    limit = int(numbers[1]) if len(numbers)>1 else 8 if structured else 1024
    if offset>MAX_MESSAGE_BYTES or not 1<=limit<=(16 if structured else 2048):
        raise ValueError('Use a positive limit up to16 list entries or2048 Unicode characters.')
    return dict(result, operation='read', revision=revision, field=field, offset=offset, limit=limit)


def _field(row, name):
    if name=='original':
        content = row.get('content')
        if isinstance(content, str):
            return 'present' if content else 'empty', content
        if isinstance(content, dict) and content.get('type', 'text')=='text' and isinstance(content.get('text'), str):
            return 'present' if content['text'] else 'empty', content['text']
        return 'non_text_or_unavailable', None
    if name not in row:
        return 'missing', None
    value = row[name]
    expected = list if name in LIST_FIELDS else str
    if not isinstance(value, expected):
        return 'unsupported_stored_type', None
    return 'present' if value else 'empty', value


def inspect_or_read(rows, args):
    """Read a detached bounded field; exact revision includes all saved metadata."""
    options = parse_arguments(args)
    found = [row for row in rows if isinstance(row, dict) and row.get('message_id')==options['message_id']]
    if len(found)!=1:
        raise ValueError('Message ID is missing or ambiguous in retained history; no latest/timestamp/archive fallback.')
    row = found[0]
    revision = hashlib.sha256(_json(row, MAX_MESSAGE_BYTES)).hexdigest()
    result = dict(message_id=options['message_id'], revision=revision,
                  revision_scope='Exact retained row including metadata; not the legacy editor revision.',
                  scope='One retained message, not a complete turn or durable original transcript.',
                  source_mutated=False, context_replacement=False, external_targets_opened=0)
    if options['operation']=='inspect':
        from aurora_delivery_receipts import response_origin_readback
        result['response_origin'] = response_origin_readback(row)
        result['fields'] = {name:dict(status=_field(row,name)[0],
            units='list entries' if name in LIST_FIELDS else 'Unicode characters',
            length=len(value) if (value:=_field(row,name)[1]) is not None else None) for name in FIELDS}
        result['metadata_publication'] = 'explicit_freeze_then_publish'
        result['card_publication'] = deepcopy(row.get('card_publication'))
        return result
    if revision!=options['revision']:
        raise ValueError('Message or metadata changed; inspect its new revision before reading. No automatic retry.')
    field, offset, limit = options['field'], options['offset'], options['limit']
    status, value = _field(row, field)
    result.update(field=field, field_status=status,
                  units='list entries' if field in LIST_FIELDS else 'Unicode characters')
    if value is None:
        if offset:
            raise ValueError('An unavailable field has no nonzero offset.')
        return dict(result, value=None, coverage=None)
    if offset>len(value):
        raise ValueError('Offset exceeds this exact field; no silent reset.')
    end = min(offset+limit, len(value))
    return dict(result, value=deepcopy(value[offset:end]),
                coverage=dict(total=len(value), returned=end-offset, omitted_before=offset,
                              omitted_after=len(value)-end, complete_field=offset==0 and end==len(value),
                              next_offset=end if end<len(value) else None))


def contract():
    return dict(parameter_validation='pre_dispatch', min_arguments=1, max_arguments=5,
        effects=SUMMARY, argument_style='positional',
        parameters=[dict(name='message_id',type='string',required=True),
                    dict(name='revision',type='sha256',required=False),
                    dict(name='field',type='string',required=False,enum=list(FIELDS)+['details_short']),
                    dict(name='offset',type='integer',required=False,default=0,minimum=0),
                    dict(name='limit',type='integer',required=False,minimum=1,maximum=2048)],
        result=dict(protocol='aurora_history_command_result_v1',
            failure_policy='Reject stale/ambiguous/oversized/cancelled reads; preserve missing fields and all source data.',
            verification='Exact retained-row digest under HISTORY_LOCK; no completed-turn, source-file or summary-quality claim.'))


def execute(runtime, args, is_user):
    result = dict(schema_version='aurora_history_command_result_v1', command=COMMAND,
                  success=False, effect_status='not_applied', removed_count=0, added_count=0)
    token = runtime.COMMAND_WORK.current()
    try:
        parse_arguments(args)
        token.check()
        with runtime.HISTORY_LOCK:
            readback = inspect_or_read(runtime.get_chat_history_store(), args)
            before_redaction = _json(readback, MAX_MESSAGE_BYTES)
            readback = runtime.sanitize_sensitive_payload(readback)
            readback['content_redacted'] = before_redaction!=_json(readback, MAX_MESSAGE_BYTES)
            if readback['content_redacted']:
                readback['coverage_basis'] = 'Stored-field units before redaction; rendered length may differ.'
            token.check()
        origin = readback.get('response_origin', {}).get('origin', {})
        controller = getattr(runtime, 'TASK_CONTINUATION', None)
        if origin and controller is not None:
            readback['command_completion'] = controller.response_command_completion(
                origin.get('task_id', ''), origin['inference_request_id'])
        result.update(success=True, effect_status='observed', readback=readback,
            scope='Data only; existing readback settings own model delivery. No publication, replacement or replay.')
        cap = min(MAX_RESULT_CHARS, runtime.COMMAND_READBACKS.record_chars-1024)
        if len(json.dumps(result, ensure_ascii=True))>cap:
            raise ValueError('Read exceeds command readback capacity; request a smaller page. Nothing was silently truncated.')
        token.check()
    except runtime.WorkCancelled:
        raise
    except (ValueError, TypeError) as error:
        result.update(success=False, effect_status='not_applied', reason=str(error))
        result.pop('readback', None)
    runtime.display_message('system' if result['success'] else 'error', json.dumps(result, ensure_ascii=False))
    if not is_user and not (runtime.READBACK_SCOPE=='reviewed' and runtime.TASK_CONTINUATION_MODE=='bounded'):
        runtime.publish_command_discovery(False, json.dumps(result, ensure_ascii=False))
    return result
