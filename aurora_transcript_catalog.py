"""Metadata-only transcript archive planning; no log reads, writes or compression.

This is the TR1a planning contract, not the durable journal or its executor.
Manifest declarations are not proof that an archive exists or is intact.
"""
from __future__ import annotations

import copy
import datetime as dt
import re

VERSION = 1
MAX_SEGMENTS = 4096
COMPRESSION_DEFAULTS = dict(mode='off', age_days=7, min_bytes=65536, codec='gzip', level=6,
                            minimum_savings_percent=10)
CHUNK_DEFAULTS = dict(target_bytes=2*1024*1024, target_events=1000,
                      hard_bytes=8*1024*1024, hard_events=4000, max_open_hours=24)
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')


def utc_time(value, field='timestamp'):
    """Require an explicit offset; never infer a timezone from the machine."""
    if not isinstance(value, str) or len(value)>64:
        raise ValueError(f'{field}: use an ISO timestamp with timezone')
    try:
        parsed=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    except ValueError as error:
        raise ValueError(f'{field}: invalid ISO timestamp') from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f'{field}: timezone is required')
    try:
        return parsed.astimezone(dt.timezone.utc)
    except (ValueError,OverflowError) as error:
        raise ValueError(f'{field}: timestamp is outside the supported UTC range') from error


def _integer(value, field, minimum, maximum):
    if type(value) is not int or not minimum<=value<=maximum:
        raise ValueError(f'{field}: expected integer {minimum}..{maximum}')
    return value


def _text(value, field, limit, *, required=False):
    if not isinstance(value,str) or len(value)>limit or (required and not value.strip()):
        raise ValueError(f'{field}: expected {"nonempty " if required else ""}text up to {limit} characters')
    return value.strip()


def _identity(value, field):
    if not isinstance(value,str) or not _ID.fullmatch(value):
        raise ValueError(f'{field}: expected stable ASCII identifier, not a title or path')
    return value


def _words(value, field, count, width):
    if not isinstance(value,list) or len(value)>count:
        raise ValueError(f'{field}: expected at most {count} text values')
    return list(dict.fromkeys(_text(word,field,width,required=True) for word in value))


def _fields(value, allowed, required=()):
    if not isinstance(value,dict):raise ValueError('Expected an object')
    unknown=set(value)-set(allowed)
    missing=set(required)-set(value)
    if unknown:raise ValueError('Unsupported fields: '+', '.join(sorted(map(str,unknown))))
    if missing:raise ValueError('Missing fields: '+', '.join(sorted(missing)))


def normalize_compression_policy(value=None):
    """Off by default; automatic storage changes are not implemented."""
    value={} if value is None else value
    _fields(value,COMPRESSION_DEFAULTS)
    policy={**COMPRESSION_DEFAULTS,**value}
    if policy['mode'] not in ('off','sealed_age','on_seal'):raise ValueError('Unknown compression mode')
    if policy['codec']!='gzip':raise ValueError('Only gzip is planned by this version')
    _integer(policy['age_days'],'age_days',0,36500)
    _integer(policy['min_bytes'],'min_bytes',0,2**40)
    _integer(policy['level'],'level',1,9)
    _integer(policy['minimum_savings_percent'],'minimum_savings_percent',0,99)
    return policy


def normalize_chunk_policy(value=None):
    value={} if value is None else value
    _fields(value,CHUNK_DEFAULTS)
    policy={**CHUNK_DEFAULTS,**value}
    for key in ('target_bytes','hard_bytes'):_integer(policy[key],key,1,64*1024*1024)
    for key in ('target_events','hard_events'):_integer(policy[key],key,1,100000)
    _integer(policy['max_open_hours'],'max_open_hours',1,8760)
    if policy['target_bytes']>policy['hard_bytes'] or policy['target_events']>policy['hard_events']:
        raise ValueError('Targets cannot exceed hard segment limits')
    return policy


def normalize_catalog(value):
    """Validate a bounded breadcrumb index without opening any referenced payload."""
    required=('version','conversation_id','title','segments')
    _fields(value,(*required,'description','keywords','participants','project_id'),required)
    if type(value['version']) is not int or value['version']!=VERSION:raise ValueError('Unsupported catalog version')
    result=dict(version=VERSION,conversation_id=_identity(value['conversation_id'],'conversation_id'),
                title=_text(value['title'],'title',160,required=True),
                description=_text(value.get('description',''),'description',500),
                keywords=_words(value.get('keywords',[]),'keywords',12,40),
                participants=_words(value.get('participants',[]),'participants',32,80),
                project_id=_text(value.get('project_id',''),'project_id',160))
    if not isinstance(value['segments'],list) or len(value['segments'])>MAX_SEGMENTS:
        raise ValueError(f'segments: expected at most {MAX_SEGMENTS} entries')
    segments=[];identities=set();previous_end=0;previous_ordinal=0;active_seen=False
    for source in value['segments']:
        required=('segment_id','ordinal','start_seq','end_seq','event_count','time_start','time_end',
                  'uncompressed_bytes','sealed_at','codec','storage_state','coverage')
        _fields(source,(*required,'title','description','keywords','participants','sha256','pending_writes','transcript_export'),required)
        segment=copy.deepcopy(source)
        identity=_identity(segment['segment_id'],'segment_id')
        if identity in identities:raise ValueError('Duplicate segment identity')
        identities.add(identity)
        for key in ('ordinal','start_seq','end_seq','event_count'):_integer(segment[key],key,1,2**53-1)
        if segment['end_seq']-segment['start_seq']+1!=segment['event_count']:
            raise ValueError('A segment must describe a contiguous event sequence')
        if segment['ordinal']<=previous_ordinal or segment['start_seq']<=previous_end:
            raise ValueError('Segments must be ordered, nonoverlapping and have increasing ordinals')
        if active_seen:raise ValueError('Only the last segment may be active')
        start=utc_time(segment['time_start'],'time_start');end=utc_time(segment['time_end'],'time_end')
        if start>end:raise ValueError('Event time range is reversed')
        segment['time_start']=start.isoformat();segment['time_end']=end.isoformat()
        if segment['sealed_at'] is not None:
            sealed=utc_time(segment['sealed_at'],'sealed_at')
            if sealed<end:raise ValueError('sealed_at precedes the declared event time range')
            segment['sealed_at']=sealed.isoformat()
        else:active_seen=True
        if segment['codec'] not in ('none','gzip'):raise ValueError('Unsupported segment codec')
        if active_seen and segment['codec']!='none':raise ValueError('An active segment cannot be compressed')
        if segment['storage_state'] not in ('present','missing','corrupt','unknown'):raise ValueError('Unknown storage state')
        if segment['coverage'] not in ('complete','partial','unknown'):raise ValueError('Unknown coverage')
        _integer(segment['uncompressed_bytes'],'uncompressed_bytes',1,2**40)
        segment['pending_writes']=segment.get('pending_writes',False)
        if type(segment['pending_writes']) is not bool:raise ValueError('pending_writes must be Boolean')
        segment['sha256']=segment.get('sha256','')
        if not isinstance(segment['sha256'],str) or (segment['sha256'] and not _DIGEST.fullmatch(segment['sha256'])):
            raise ValueError('sha256: expected lowercase digest or empty unknown value')
        segment['title']=_text(segment.get('title',''),'segment title',160)
        segment['description']=_text(segment.get('description',''),'segment description',500)
        segment['keywords']=_words(segment.get('keywords',[]),'segment keywords',12,40)
        segment['participants']=_words(segment.get('participants',[]),'segment participants',32,80)
        if 'transcript_export' in segment:
            link=segment['transcript_export']
            fields=('format','file_name','previous_hash','end_hash','verified_at','unresolved_intents_at_end','external_outcomes','time_basis')
            _fields(link,(*fields,'gzip_copy'),fields)
            if link['format']!='aurora_transcript_jsonl_v1' or link['file_name']!=identity+'.jsonl':raise ValueError('Invalid sealed transcript locator')
            if link['time_basis']!='recorded_at':raise ValueError('Unsupported transcript time basis')
            for key in ('previous_hash','end_hash'):
                if not isinstance(link[key],str) or not (_DIGEST.fullmatch(link[key]) or key=='previous_hash' and link[key]==''):
                    raise ValueError('Invalid transcript source hash')
            link['verified_at']=utc_time(link['verified_at'],'verified_at').isoformat()
            for key in ('unresolved_intents_at_end','external_outcomes'):_integer(link[key],key,0,1000000)
            if segment['codec']!='none' or segment['sealed_at'] is None:raise ValueError('Linked transcript export must be sealed plain JSONL')
            if 'gzip_copy' in link:
                packed=link['gzip_copy']
                fields=('codec','file_name','sha256','bytes','uncompressed_sha256','uncompressed_bytes',
                        'level','verified_at','original_preserved_at_publication')
                _fields(packed,fields,fields)
                if packed['codec']!='gzip' or packed['file_name']!=identity+'.jsonl.gz':raise ValueError('Invalid gzip copy locator')
                if not isinstance(packed['sha256'],str) or not _DIGEST.fullmatch(packed['sha256']):raise ValueError('Invalid gzip digest')
                _integer(packed['bytes'],'gzip bytes',1,32*1024*1024+65536)
                _integer(packed['uncompressed_bytes'],'decoded bytes',1,32*1024*1024)
                _integer(packed['level'],'gzip level',1,9)
                if packed['uncompressed_sha256']!=segment['sha256'] or not segment['sha256'] or packed['uncompressed_bytes']!=segment['uncompressed_bytes']:
                    raise ValueError('Gzip copy must match original digest/size')
                if packed['original_preserved_at_publication'] is not True:raise ValueError('Original preservation is required')
                packed['verified_at']=utc_time(packed['verified_at'],'gzip verified_at').isoformat()
                if utc_time(packed['verified_at'])<sealed:raise ValueError('Gzip verification precedes seal time')
        segments.append(segment);previous_end=segment['end_seq'];previous_ordinal=segment['ordinal']
    result['segments']=segments
    return result


def segment_card(catalog, segment):
    """Stable handle and editable display metadata; no 'of N' in identity."""
    card=dict(handle=dict(conversation_id=catalog['conversation_id'],segment_id=segment['segment_id'],
                            start_seq=segment['start_seq'],end_seq=segment['end_seq']),
                conversation_title=catalog['title'],project_id=catalog['project_id'],
                title=segment['title'] or f"{catalog['title']} · segment {segment['ordinal']:06d}",
                description=segment['description'],keywords=list(segment['keywords']),
                participants=list(segment['participants']),time_start=segment['time_start'],time_end=segment['time_end'],
                sealed_at=segment['sealed_at'],codec=segment['codec'],coverage=segment['coverage'],storage_state=segment['storage_state'])
    if 'transcript_export' in segment:card['transcript_export']=copy.deepcopy(segment['transcript_export'])
    return card


def sequence_gaps(catalog):
    """Uncovered declared sequence ranges; trailing unrecorded events are unknown."""
    gaps=[];expected=1
    for segment in catalog['segments']:
        if segment['start_seq']>expected:gaps.append(dict(start_seq=expected,end_seq=segment['start_seq']-1))
        expected=segment['end_seq']+1
    return gaps


def compression_preview(catalog, policy=None, *, now):
    """Policy candidates only; an executor must recheck sealed bytes and ownership."""
    catalog=normalize_catalog(catalog);policy=normalize_compression_policy(policy);now=utc_time(now,'now')
    rows=[]
    for segment in catalog['segments']:
        reasons=[]
        if policy['mode']=='off':reasons.append('policy_off')
        if segment['sealed_at'] is None:reasons.append('active_segment')
        else:
            age=(now-utc_time(segment['sealed_at'])).total_seconds()
            if age<0:reasons.append('future_seal_time')
            elif policy['mode']=='sealed_age' and age<policy['age_days']*86400:reasons.append('younger_than_policy')
        if segment['pending_writes']:reasons.append('pending_writes')
        if segment['codec']!='none' or segment.get('transcript_export',{}).get('gzip_copy'):reasons.append('already_compressed')
        if segment['storage_state']!='present':reasons.append('storage_'+segment['storage_state'])
        if not segment['sha256']:reasons.append('digest_unknown')
        if segment['uncompressed_bytes']<policy['min_bytes']:reasons.append('below_minimum_size')
        rows.append(dict(**segment_card(catalog,segment),candidate=not reasons,reasons=reasons,
                         uncompressed_bytes=segment['uncompressed_bytes'],estimated_savings_bytes=None))
    return dict(version=VERSION,policy=policy,read_only=True,execution_ready=False,
                evidence='manifest_declarations_only',uncovered_sequence_ranges=sequence_gaps(catalog),
                candidate_count=sum(row['candidate'] for row in rows),
                candidate_bytes=sum(row['uncompressed_bytes'] for row in rows if row['candidate']),segments=rows,
                required_before_execution=['lock exact sealed segment and revalidate version/digest/size',
                    'write temporary compressed sibling and verify complete lossless round trip',
                    'measure savings against policy; atomically publish locator and codec',
                    'retain original until publication and reader/crash recovery are verified'])


def chunk_preview(active, policy=None, *, next_event_bytes, at_turn_boundary, now):
    """Recommend where to seal; never split an event or duplicate overlapping bytes."""
    required=('event_count','uncompressed_bytes','opened_at')
    _fields(active,required,required)
    policy=normalize_chunk_policy(policy)
    count=_integer(active['event_count'],'event_count',0,2**53-1)
    size=_integer(active['uncompressed_bytes'],'uncompressed_bytes',0,2**40)
    if bool(count)!=bool(size):raise ValueError('Empty segment count and size must agree')
    incoming=_integer(next_event_bytes,'next_event_bytes',1,2**40)
    if type(at_turn_boundary) is not bool:raise ValueError('at_turn_boundary must be Boolean')
    age=(utc_time(now,'now')-utc_time(active['opened_at'],'opened_at')).total_seconds()
    if age<0:raise ValueError('Segment opening time is in the future')
    decision='keep';reason='within_targets';cross_turn=False
    if incoming>policy['hard_bytes']:
        decision='oversized_event';reason='use a verified external artifact; do not truncate the event'
    elif count:
        hard=size+incoming>policy['hard_bytes'] or count+1>policy['hard_events']
        soft=size+incoming>policy['target_bytes'] or count+1>policy['target_events'] or age>=policy['max_open_hours']*3600
        if hard or (soft and at_turn_boundary):
            decision='seal_before_next_event';reason='hard_limit' if hard else 'target_at_turn_boundary'
            cross_turn=not at_turn_boundary
        elif soft:reason='await_next_turn_boundary'
    return dict(decision=decision,reason=reason,policy=policy,read_only=True,splits_event=False,
                cross_segment_turn_links_required=cross_turn)


def search_segments(catalog, query='', *, match='all', start=None, end=None, offset=0, limit=20):
    """Literal metadata search, closed-start/open-end time ranges, sequence ordering."""
    catalog=normalize_catalog(catalog);query=_text(query,'query',500)
    if match not in ('all','any','phrase'):raise ValueError('match must be all, any or phrase')
    _integer(offset,'offset',0,MAX_SEGMENTS);_integer(limit,'limit',1,100)
    begin=utc_time(start,'start') if start is not None else None
    finish=utc_time(end,'end') if end is not None else None
    if begin is not None and finish is not None and begin>=finish:raise ValueError('start must precede end')
    terms=[query.casefold()] if match=='phrase' else query.casefold().split()
    hits=[]
    for segment in catalog['segments']:
        # A segment includes its final event; query end itself is exclusive.
        if begin is not None and utc_time(segment['time_end'])<begin:continue
        if finish is not None and utc_time(segment['time_start'])>=finish:continue
        fields=dict(title=segment['title'],description=segment['description'],keywords=' '.join(segment['keywords']),
                    participants=' '.join(segment['participants']),conversation_title=catalog['title'],
                    conversation_description=catalog['description'],conversation_keywords=' '.join(catalog['keywords']),
                    project_id=catalog['project_id'],conversation_participants=' '.join(catalog['participants']))
        matched={name:[term for term in terms if term in text.casefold()] for name,text in fields.items()}
        found={term for values in matched.values() for term in values}
        if terms and ((match=='any' and not found) or (match!='any' and not all(term in found for term in terms))):continue
        hits.append(dict(**segment_card(catalog,segment),matched_fields=[name for name,terms in matched.items() if terms]))
    page=hits[offset:offset+limit]
    return dict(hits=page,total=len(hits),next_offset=offset+len(page) if offset+len(page)<len(hits) else None,
                scope='manifest_metadata_only',body_searched=False,archive_opened=False,
                coverage='listed_segments_only',evidence='manifest_declarations_only',
                uncovered_sequence_ranges=sequence_gaps(catalog),time_bounds='start inclusive, end exclusive')
