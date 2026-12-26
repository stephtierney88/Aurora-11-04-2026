"""Strict historical-metadata command and offline adapter; shared selected-read gate."""
import base64
import binascii
import json
from pathlib import Path
import re

from aurora_selected_source_commands import selected_read_scope
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_message_search import normalize_options as normalize_query, search_archive_messages
from aurora_transcript_store import canonical, digest

COMMAND = 'SEARCH_ARCHIVED_MESSAGES'
SIGNATURE = COMMAND + '(options_json_base64url)'
SUMMARY = ('Search historical message metadata in one operator-selected archive segment/version and '
           'inclusive event range. Requires the existing context.selected_source_reads=selected gate '
           'and selected archive navigation. Explicit recorded_revision/ever_observed/at_removal semantics; '
           'no current-state claims, body search, source expansion or attachment. One command per batch.')
MAX_OPTIONS_BYTES = 8192
MAX_RESULT_CHARS = 4500


def normalize_request(value):
    """Source/range and query meanings are explicit; request text never supplies a path."""
    if len(canonical(value).encode('utf-8'))>MAX_OPTIONS_BYTES:raise ValueError('Historical search options exceed 8192 bytes.')
    required={'segment_id','expected_version','start_seq','end_seq','semantics'}
    allowed=required|{'filters','limit','offset','representation','expected_query_version'}
    if not isinstance(value,dict) or not required<=set(value) or set(value)-allowed:
        raise ValueError('Supply exact segment_id, expected_version, start_seq, end_seq and semantics; unsupported options reject.')
    if not isinstance(value['segment_id'],str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',value['segment_id']):
        raise ValueError('Use the exact segment ID from selected archive navigation.')
    for field in ('expected_version','expected_query_version'):
        candidate=value.get(field)
        if field=='expected_query_version' and candidate is None:continue
        if not isinstance(candidate,str) or not re.fullmatch('[0-9a-f]{64}',candidate):raise ValueError(field+' requires an exact SHA-256.')
    start,end=value['start_seq'],value['end_seq']
    if type(start) is not int or type(end) is not int or not 1<=start<=end<=100000 or end-start>=100:
        raise ValueError('Select 1..100 inclusive event sequences within 1..100000.')
    representation=value.get('representation','plain')
    if representation not in ('plain','gzip'):raise ValueError('Choose plain or gzip; no fallback.')
    query=normalize_query({k:value[k] for k in ('semantics','filters','offset','limit') if k in value} | {'limit':value.get('limit',1)})
    if query['offset'] and value.get('expected_query_version') is None:
        raise ValueError('Nonzero offset requires expected_query_version from the prior result.')
    return dict(segment_id=value['segment_id'],expected_version=value['expected_version'],start_seq=start,end_seq=end,
                representation=representation,expected_query_version=value.get('expected_query_version'),**query)


def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('Duplicate JSON key: '+key)
        result[key]=value
    return result


def load_request(raw):
    if not isinstance(raw,(str,bytes)) or len(raw.encode('utf-8') if isinstance(raw,str) else raw)>MAX_OPTIONS_BYTES:
        raise ValueError('Historical search options exceed 8192 bytes.')
    try:return normalize_request(json.loads(raw,object_pairs_hook=_unique))
    except (UnicodeError,RecursionError) as error:raise ValueError('Invalid historical-search JSON.') from error


def parse_arguments(args):
    if not isinstance(args,(list,tuple)) or len(args)!=1 or not isinstance(args[0],str):raise ValueError(SIGNATURE)
    value=args[0]
    if len(value)>11000 or not re.fullmatch('[A-Za-z0-9_-]+',value):raise ValueError('Use the documented base64url JSON encoder.')
    try:return load_request(base64.b64decode(value+'='*(-len(value)%4),altchars=b'-_',validate=True))
    except (binascii.Error,UnicodeError) as error:raise ValueError('Invalid base64url JSON options.') from error


def encode_search_command(options):
    """Create a command without opening a source or dispatching it."""
    request=normalize_request(options)
    return COMMAND+'('+base64.urlsafe_b64encode(canonical(request).encode('utf-8')).decode('ascii').rstrip('=')+')'


def search_catalog(catalog, options, *, check=lambda:None):
    """Offline explicit-catalogue adapter; the runtime supplies only its selected path."""
    from aurora_transcript_explorer import catalog_identity
    request=normalize_request(options);path=Path(catalog).absolute();cid=catalog_identity(path.name)
    check()
    result=search_archive_messages(TranscriptArchive(path.parent.parent,path.parent),cid,request['segment_id'],
        expected_version=request['expected_version'],start_seq=request['start_seq'],end_seq=request['end_seq'],
        representation=request['representation'],options={k:request[k] for k in ('semantics','filters','offset','limit')},check=check)
    expected=request['expected_query_version']
    if expected is not None and expected!=result['query_version']:raise ValueError('Search meaning or source changed; restart at offset 0. No automatic retry.')
    check();return result


def contract():
    return dict(parameter_validation='pre_dispatch',min_arguments=1,max_arguments=1,
        effects=SUMMARY,argument_style='positional',parameters=[dict(name='options_json_base64url',type='string',required=True)],
        options=dict(segment_id='exact selected archive segment',expected_version='selected catalogue SHA-256',
            start_seq='inclusive integer >=1',end_seq='inclusive integer; at most 100 selected events',
            semantics=['recorded_revision','ever_observed','at_removal'],filters='AND-combined metadata filters; see filter_options',
            limit='1..50; default 1; result must fit existing readback cap',offset='0..4096',
            expected_query_version='required for later pages; use prior query_version',representation=['plain','gzip']),
        filter_options=dict(exact_strings=['message_id','role','model','exemption','actor','operation'],
            boolean_flags=['pinned','important'],score_ranges={'importance':'min/max 0..10','relevance':'min/max 0..10'},
            all_terms=['tags_all','keywords_all'],annotation_query='literal substring of description/comment/tags/keywords, not message bodies',
            iso_dates_with_timezone=['recorded_start','recorded_end','sent_start','sent_end'],
            missing_values='unknown, not false; historical flags/classes/scores are separate'),
        encoder='aurora_historical_search_commands.encode_search_command(options)',
        result=dict(protocol='aurora_history_command_result_v1',failure_policy='Reject off/unselected/stale/oversized/cancelled requests. No partial readback, source expansion or replay.',
            verification='Existing catalogue/segment verifier; exact historical row/event handles and query identity. Historical facts do not establish current state.'))


def execute(runtime, args, is_user):
    result=dict(schema_version='aurora_history_command_result_v1',command=COMMAND,success=False,
                effect_status='not_applied',removed_count=0,added_count=0)
    token=runtime.COMMAND_WORK.current()
    try:
        options=parse_arguments(args)
        source,check=selected_read_scope(runtime,options['segment_id'],options['expected_version'],token)
        if source['kind']!='transcript_catalogue':raise ValueError('Select archive navigation; workspace sources are not historical transcripts.')
        read=search_catalog(source['location'],options,check=check)
        # Keep exact search/coverage/handle data; verbose service scope is stated once below.
        read.pop('scope',None)
        original_digest=digest(read);read=runtime.sanitize_sensitive_payload(read)
        delivered_digest=digest(read)
        read.update(source_result_sha256=original_digest,delivered_result_sha256=delivered_digest,
                    content_redacted=original_digest!=delivered_digest)
        result.update(success=True,effect_status='observed',readback=read,
            scope='Historical metadata in the selected range only; not current state or global absence. No attachment, action replay or provider call. Delivery follows existing readback settings.')
        if len(json.dumps(result,ensure_ascii=True))>min(MAX_RESULT_CHARS,runtime.COMMAND_READBACKS.record_chars-1024):
            raise ValueError('Search exceeds command readback capacity; reduce limit/filter size, or use the explicit-catalogue offline CLI. No silent truncation.')
        check()
    except runtime.WorkCancelled:raise
    except (OSError,ValueError,TypeError,RecursionError) as error:
        result=dict(schema_version='aurora_history_command_result_v1',command=COMMAND,success=False,
            effect_status='not_applied',removed_count=0,added_count=0,reason=str(error))
    if not result['success']:result=runtime.sanitize_sensitive_payload(result)
    runtime.display_message('system' if result['success'] else 'error',json.dumps(result,ensure_ascii=False))
    if not is_user and not (runtime.READBACK_SCOPE=='reviewed' and runtime.TASK_CONTINUATION_MODE=='bounded'):
        runtime.publish_command_discovery(False,json.dumps(result,ensure_ascii=False))
    return result
