"""Readable historical results and exact, portable evidence links; no attachment."""
import copy
import json
import re

from aurora_historical_search_commands import normalize_request
from aurora_selective_read import read_archive_portion
from aurora_transcript_message_search import search_archive_messages
from aurora_transcript_projection import message_text
from aurora_transcript_store import canonical, digest

LINK_SCHEMA = 'aurora_historical_evidence_link_v1'
VIEW_SCHEMA = 'aurora_historical_search_view_v1'
EVIDENCE_SCHEMA = 'aurora_historical_message_evidence_v1'
MAX_LINK_BYTES = 16384
MAX_VIEW_BYTES = 512 * 1024
MEANINGS = {
    'recorded_revision': 'Recorded revisions (includes unapplied candidates)',
    'ever_observed': 'Retained-state witnesses within this selected range',
    'at_removal': 'Confirmed removals within this selected range',
}
SCOPE = ('Historical evidence only; current state is unknown. An empty result is not proof of global absence. '
         'Reading does not attach context, restore messages, follow files or replay actions.')


def _bounded(value, maximum, label):
    if len(canonical(value).encode('utf-8')) > maximum:
        raise ValueError(label + ' exceeds its byte bound; narrow the selection. Nothing was truncated.')
    return value


def _literal(value):
    """Escape terminal controls/newlines in saved labels, while retaining readable Unicode."""
    return json.dumps(value, ensure_ascii=False)


def evidence_link(result, index):
    """Build a path-free reference to one exact query hit, without reading anything."""
    if result.get('schema') != 'aurora_historical_message_search_v1' or result.get('status') != 'verified':
        raise ValueError('Use a successful verified historical search result.')
    hits = result.get('hits')
    if not isinstance(hits, list) or type(index) is not int or not 0 <= index < len(hits):
        raise ValueError('Select an existing result index.')
    hit = hits[index]; handle = hit['handle']; selection = result['selection']
    query = normalize_request(dict(segment_id=handle['segment_id'], expected_version=handle['catalog_version'],
        start_seq=selection['start_seq'], end_seq=selection['end_seq'],
        representation=selection['representation'], semantics=result['options']['semantics'],
        filters=result['options']['filters'], offset=result['options']['offset'] + index, limit=1,
        expected_query_version=result['query_version']))
    return _bounded(dict(schema=LINK_SCHEMA, query=query, handle=copy.deepcopy(handle), hit_sha256=digest(hit)),
                    MAX_LINK_BYTES, 'Evidence link')


def normalize_link(link):
    """Links name evidence, never files, access grants or commands to execute."""
    _bounded(link, MAX_LINK_BYTES, 'Evidence link')
    if not isinstance(link, dict) or set(link) != {'schema','query','handle','hit_sha256'} or link['schema'] != LINK_SCHEMA:
        raise ValueError('Unsupported historical evidence link.')
    if not isinstance(link['handle'], dict) or not isinstance(link['hit_sha256'], str) or not re.fullmatch('[0-9a-f]{64}',link['hit_sha256']):
        raise ValueError('Evidence link requires an exact recorded handle and hit digest.')
    query = normalize_request(link['query'])
    if query['expected_query_version'] is None or query['limit'] != 1:
        raise ValueError('Evidence links require an exact query identity and one result.')
    return dict(schema=LINK_SCHEMA, query=query, handle=copy.deepcopy(link['handle']), hit_sha256=link['hit_sha256'])


def load_link(raw):
    """Strict bounded JSON input for copied evidence links."""
    if not isinstance(raw, (str, bytes)) or len(raw.encode('utf-8') if isinstance(raw,str) else raw) > MAX_LINK_BYTES:
        raise ValueError('Evidence link exceeds 16384 bytes.')
    def unique(pairs):
        value = {}
        for key,item in pairs:
            if key in value:raise ValueError('Duplicate evidence-link field: '+key)
            value[key] = item
        return value
    try:return normalize_link(json.loads(raw, object_pairs_hook=unique))
    except (UnicodeError, RecursionError) as error:raise ValueError('Invalid evidence-link JSON.') from error


def search_view(result):
    """Prepare bounded readable cards and inspect targets, retaining raw-result access."""
    if result.get('schema') != 'aurora_historical_message_search_v1' or result.get('status') != 'verified':
        raise ValueError('Use a successful verified historical search result.')
    _bounded(result, 256 * 1024, 'Search result')
    rows = []
    for index, hit in enumerate(result['hits']):
        meta = hit['metadata']; handle = hit['handle']
        outcome = hit.get('outcome')
        lines = [f"Message {_literal(handle['message_id'])} · {_literal(meta.get('role','unknown role'))}",
                 f"Recorded: {hit['recorded_at']} · event {handle['event_seq']} · {handle['row_path']}",
                 'Observation: '+hit['observation']+' · outcome: '+(outcome['status'] if outcome else 'not a mutation outcome'),
                 'Sent: '+_literal(meta.get('timestamp_iso','unknown'))+' · model: '+_literal(meta.get('model',meta.get('model_source','unknown')))]
        for key in ('Exemption','pinned','important','context_policy','importance','relevance','tags','keywords','description','comment'):
            if key in meta:lines.append(key+': '+_literal(meta[key]))
        lines.append('Matched: '+(', '.join(r['filter']+' from '+r['source'] for r in hit['match_reasons']) or 'no metadata filters'))
        lines.append('Body: '+('recorded; inspect explicitly' if hit['body_available_in_record'] else 'not available in this recorded row'))
        if hit['shortened_fields']:lines.append('Shortened preview fields: '+', '.join(hit['shortened_fields']))
        rows.append(dict(number=result['options']['offset']+index+1,text='\n'.join(lines),
                         inspect_label='Inspect original recorded row', evidence_link=evidence_link(result,index)))
    return _bounded(dict(schema=VIEW_SCHEMA,status='verified',heading=MEANINGS[result['options']['semantics']],
        source=copy.deepcopy(result['source']),selection=copy.deepcopy(result['selection']),
        matched=result['matched'],returned=result['returned'],next_offset=result['next_offset'],
        query_version=result['query_version'],coverage=copy.deepcopy(result['coverage']),rows=rows,
        raw_result_available=True,scope=SCOPE,actual_inclusion=False),MAX_VIEW_BYTES,'Readable result')


def readable_search(result):
    view = search_view(result) if result.get('schema') != VIEW_SCHEMA else result
    lines = [view['heading'], SCOPE,
        f"Matches in selection: {view['matched']} · showing {view['returned']} · next offset: {view['next_offset']}",
        'Selected events: '+str(view['selection']['start_seq'])+'–'+str(view['selection']['end_seq']),
        'Coverage (unknowns and omissions): '+_literal(view['coverage'])]
    if not view['rows']:lines.append('No matching recorded metadata in this selection.')
    for local_index,row in enumerate(view['rows'],1):
        lines.extend(['',f"[{row['number']}] "+row['text'],
                      f"Inspect this page's original evidence: --inspect-hit {local_index}; portable link is available in --format view."])
    return '\n'.join(lines)


def inspect_evidence(archive, conversation_id, link, *, check=lambda:None):
    """Recheck exact query/hit and recorded row; never substitute a newer message."""
    check();link=normalize_link(link);query=link['query']
    result=search_archive_messages(archive,conversation_id,query['segment_id'],expected_version=query['expected_version'],
        start_seq=query['start_seq'],end_seq=query['end_seq'],representation=query['representation'],
        options={k:query[k] for k in ('semantics','filters','offset','limit')},check=check)
    if result['query_version']!=query['expected_query_version'] or len(result['hits'])!=1:
        raise ValueError('Evidence query no longer matches this link; search again explicitly. No fallback.')
    hit=result['hits'][0]
    if hit['handle']!=link['handle'] or digest(hit)!=link['hit_sha256']:
        raise ValueError('Recorded evidence does not match the selected hit. No newer or sibling row was substituted.')
    handle=hit['handle'];seq=handle['event_seq']
    portion=read_archive_portion(archive,conversation_id,query['segment_id'],expected_version=query['expected_version'],
        start_seq=seq,end_seq=seq,representation=query['representation'],check=check)
    event=portion['content']['events'][0]
    if event['event_id']!=handle['event_id'] or event['event_hash']!=handle['event_hash'] or portion['handle']['digest']!=handle['digest']:
        raise ValueError('Event identity changed during evidence inspection.')
    row=event['payload']
    for part in handle['row_path'].split('/'):
        row=row[int(part)] if isinstance(row,list) else row[part]
    if digest(row)!=handle['row_sha256']:
        raise ValueError('Recorded row digest changed during evidence inspection.')
    value=_bounded(dict(schema=EVIDENCE_SCHEMA,status='verified',evidence_link=link,
        source=portion['source'],handle=handle,recorded_at=hit['recorded_at'],observation=hit['observation'],
        outcome=hit['outcome'],saved_row=copy.deepcopy(row),body_available_in_record=hit['body_available_in_record'],
        event={k:copy.deepcopy(v) for k,v in event.items() if k!='payload'},
        query_coverage=result['coverage'],row_read_coverage=portion['coverage'],verification=portion['verification'],
        scope='Exact saved row, not a provider-wire transcript. '+SCOPE,actual_inclusion=False,external_targets_opened=0),
        256*1024,'Evidence result')
    check()
    if archive.catalog(conversation_id)['version']!=query['expected_version']:
        raise ValueError('Catalogue changed during evidence inspection; result discarded.')
    check();return value


def readable_evidence(result):
    if result.get('schema')!=EVIDENCE_SCHEMA or result.get('status')!='verified':
        raise ValueError('Use verified original evidence.')
    return '\n'.join(['Original recorded evidence',result['scope'],
        'Event '+str(result['handle']['event_seq'])+' · '+result['handle']['row_path'],
        'Observation: '+result['observation'],
        'Outcome: '+_literal(result['outcome']),
        'Body available in record: '+str(result['body_available_in_record']),
        # Preserve multiline evidence while preventing terminal escape controls.
        ''.join(c if c in '\n\t' or (ord(c)>=32 and ord(c)!=127) else '\\u%04x'%ord(c)
                for c in message_text(result['saved_row'])),
        'Query coverage: '+_literal(result['query_coverage'])])
