"""Bounded historical metadata queries over explicitly selected verified events.

No index writes, active-history claims, source expansion or request inclusion.
Event/row handles identify evidence; candidate revisions are not applied actions.
"""
import copy
import re

from aurora_selective_read import read_archive_portion
from aurora_transcript_catalog import utc_time
from aurora_transcript_projection import mutation_evidence
from aurora_transcript_store import canonical, digest

MAX_ROWS = 4096
MAX_RESULT_BYTES = 256 * 1024
MODES = ('recorded_revision', 'ever_observed', 'at_removal')
EXACT = ('message_id', 'role', 'model', 'exemption', 'actor', 'operation')
FLAGS = ('pinned', 'important')
SCORES = ('importance', 'relevance')
WORDS = ('tags_all', 'keywords_all')
DATES = ('recorded_start', 'recorded_end', 'sent_start', 'sent_end')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')


def normalize_options(options):
    """Require a temporal meaning; never silently interpret historical as current."""
    if not isinstance(options, dict) or set(options)-{'semantics','filters','offset','limit'}:
        raise ValueError('Use semantics, filters, offset and limit only.')
    if options.get('semantics') not in MODES:
        raise ValueError('Choose recorded_revision, ever_observed or at_removal; current state is not established by archives.')
    filters = options.get('filters', {})
    if not isinstance(filters, dict) or set(filters)-set(EXACT+FLAGS+SCORES+WORDS+DATES+('annotation_query',)):
        raise ValueError('Unsupported historical metadata filters.')
    for field, value in filters.items():
        if field in EXACT or field == 'annotation_query':
            if not isinstance(value, str) or not value.strip() or len(value)>256:
                raise ValueError(f'{field}: use nonempty text up to 256 characters.')
        elif field in FLAGS:
            if type(value) is not bool:raise ValueError(f'{field}: use a boolean, not a truthy value.')
        elif field in SCORES:
            if not isinstance(value, dict) or not value or set(value)-{'min','max'}:
                raise ValueError(f'{field}: use min and/or max.')
            if any(type(v) not in (int,float) or not 0<=v<=10 for v in value.values()):
                raise ValueError(f'{field}: bounds must be finite scores from 0 to 10.')
            if value.get('min',0)>value.get('max',10):raise ValueError(f'{field}: reversed bounds.')
        elif field in WORDS:
            if not isinstance(value,list) or not 1<=len(value)<=16 or any(not isinstance(v,str) or not v.strip() or len(v)>80 for v in value):
                raise ValueError(f'{field}: use 1..16 nonempty terms up to 80 characters.')
        else:utc_time(value,field)
    for prefix in ('recorded','sent'):
        start,end=filters.get(prefix+'_start'),filters.get(prefix+'_end')
        if start and end and utc_time(start)>utc_time(end):raise ValueError(f'{prefix}: reversed time range.')
    for field,default,low,high in (('offset',0,0,MAX_ROWS),('limit',20,1,50)):
        value=options.get(field,default)
        if type(value) is not int or not low<=value<=high:raise ValueError(f'{field}: expected integer {low}..{high}.')
    return dict(semantics=options['semantics'], filters=copy.deepcopy(filters),
                offset=options.get('offset',0), limit=options.get('limit',20))


def _observations(events, check):
    """Enumerate observed rows and explicit candidates, pairing outcomes only here."""
    observations=[]; omissions=[]
    def add(event, row, path, kind, evidence=None):
        check()
        if not isinstance(row,dict) or not isinstance(row.get('message_id'),str) or not 1<=len(row['message_id'])<=256:
            omissions.append(dict(event_seq=event['seq'],row_path=path,reason='missing_or_invalid_message_identity'));return
        if len(observations)>=MAX_ROWS:raise ValueError('Selected events exceed 4096 message observations; narrow the range.')
        observations.append(dict(event=event,row=row,path=path,kind=kind,evidence=evidence))
    for event in events:
        check();payload=event.get('payload');kind=event.get('kind')
        if not isinstance(payload,dict):
            omissions.append(dict(event_seq=event['seq'],reason='unrecognized_payload'));continue
        if kind=='baseline' and isinstance(payload.get('entries'),list):
            for i,row in enumerate(payload['entries']):add(event,row,f'entries/{i}','baseline')
        elif kind=='append_suppressed' and isinstance(payload.get('entry'),dict):
            add(event,payload['entry'],'entry','suppressed')
        elif kind=='mutation_intent' and all(isinstance(payload.get(k),list) for k in ('added','removed','edited')):
            evidence=mutation_evidence(event,events)
            for name in ('added','removed'):
                for i,row in enumerate(payload[name]):add(event,row,f'{name}/{i}',name,evidence)
            for i,edit in enumerate(payload['edited']):
                if not isinstance(edit,dict):
                    omissions.append(dict(event_seq=event['seq'],row_path=f'edited/{i}',reason='invalid_edit'));continue
                for side in ('before','after'):add(event,edit.get(side),f'edited/{i}/{side}',side,evidence)
        elif kind not in ('mutation_applied','mutation_aborted','recording_stopped'):
            omissions.append(dict(event_seq=event['seq'],reason='unsupported_event_structure'))
    return observations,omissions


def _eligible(observation, semantics):
    kind=observation['kind'];evidence=observation['evidence'] or {}
    if semantics=='recorded_revision':return True
    if semantics=='at_removal':return kind=='removed' and evidence.get('status')=='applied'
    return kind in ('baseline','before','removed') or (kind in ('added','after') and evidence.get('status')=='applied')


def _score(row, field):
    policy=row.get('context_policy')
    if isinstance(policy,dict) and field in policy:return policy[field],'context_policy.'+field
    return row.get(field),field


def _match(observation, filters):
    """AND predicates with unknown distinct from false; do not coerce old data."""
    row=observation['row'];event=observation['event'];reasons=[];unknown=[];failed=False
    for field,wanted in filters.items():
        source=field;known=True
        if field in EXACT:
            source='Exemption' if field=='exemption' else field
            value=event['payload'].get(field) if field in ('actor','operation') else row.get(source)
            known=isinstance(value,str);matches=known and value==wanted
        elif field in FLAGS:
            value=row.get(field);known=type(value) is bool;matches=known and value is wanted
        elif field in SCORES:
            value,source=_score(row,field);known=type(value) in (int,float) and 0<=value<=10
            matches=known and wanted.get('min',0)<=value<=wanted.get('max',10)
        elif field in WORDS:
            source=field.removesuffix('_all');value=row.get(source)
            known=isinstance(value,list) and all(isinstance(v,str) for v in value)
            matches=known and {v.casefold() for v in wanted}<={v.casefold() for v in value}
        elif field in DATES:
            source='event.recorded_at' if field.startswith('recorded_') else 'timestamp_iso'
            value=event.get('recorded_at') if field.startswith('recorded_') else row.get('timestamp_iso')
            try:actual=utc_time(value);bound=utc_time(wanted)
            except (ValueError,TypeError):known=False
            matches=known and (actual>=bound if field.endswith('_start') else actual<=bound)
        else:
            source='description/comment/tags/keywords'
            values=[row[k] for k in ('description','comment') if isinstance(row.get(k),str)]
            values += [v for k in ('tags','keywords') if isinstance(row.get(k),list) for v in row[k] if isinstance(v,str)]
            known=bool(values);matches=known and any(wanted.casefold() in v.casefold() for v in values)
        if not known:unknown.append(field)
        if matches:reasons.append(dict(filter=field,source=source))
        else:failed=True
    return not failed,reasons,unknown


def _preview(row):
    """Small metadata card; full bodies, summaries, files and code stay behind handles."""
    result={};shortened=[]
    for key in ('role','model','model_source','Exemption','timestamp_iso','description','comment'):
        value=row.get(key)
        if isinstance(value,str):
            result[key]=value[:240]
            if len(value)>240:shortened.append(key)
    for key in FLAGS+SCORES:
        value=row.get(key)
        if type(value) in (bool,int,float) and (type(value) is bool or -1e9<=value<=1e9):result[key]=value
    policy=row.get('context_policy')
    if isinstance(policy,dict):
        result['context_policy']={k:v for k,v in policy.items() if k in SCORES and type(v) in (int,float) and 0<=v<=10}
    for key in ('tags','keywords'):
        if isinstance(row.get(key),list):
            words=[v for v in row[key] if isinstance(v,str)];result[key]=[v[:80] for v in words[:16]]
            if len(words)>16 or any(len(v)>80 for v in words):shortened.append(key)
    return result,shortened


def search_archive_messages(archive, conversation_id, segment_id, *, expected_version,
                            start_seq, end_seq, options, representation='plain', check=lambda:None):
    """Search at most100 selected events; verify the entire segment through the existing reader."""
    options=normalize_options(options);check()
    portion=read_archive_portion(archive,conversation_id,segment_id,expected_version=expected_version,
        start_seq=start_seq,end_seq=end_seq,representation=representation,check=check)
    events=portion['content']['events'];observations,omissions=_observations(events,check)
    hits=[];seen=set();unknown={};excluded=0;uncertain=0;omitted_witnesses=0
    for observation in observations:
        check();evidence=observation['evidence']
        if evidence and evidence['status']=='unknown':uncertain+=1
        if not _eligible(observation,options['semantics']):excluded+=1;continue
        matches,reasons,missing=_match(observation,options['filters'])
        for field in missing:unknown[field]=unknown.get(field,0)+1
        if not matches:continue
        row=observation['row'];message_id=row['message_id']
        if options['semantics']=='ever_observed' and message_id in seen:
            omitted_witnesses+=1;continue
        seen.add(message_id)
        event=observation['event'];preview,shortened=_preview(row)
        recorded_revision=row.get('revision')
        revision=recorded_revision if isinstance(recorded_revision,str) and DIGEST.fullmatch(recorded_revision) else (digest(row) if row.get('body_stored') is not False else None)
        hits.append(dict(handle=dict(portion['handle'],catalog_version=expected_version,
            event_id=event['event_id'],event_hash=event['event_hash'],event_seq=event['seq'],
            row_path=observation['path'],message_id=message_id,row_sha256=digest(row),revision=revision),
            observation=observation['kind'],outcome=copy.deepcopy(evidence),recorded_at=event['recorded_at'],
            metadata=preview,shortened_fields=shortened,match_reasons=reasons,
            body_available_in_record='content' in row and row.get('body_stored') is not False))
    offset=options['offset'];limit=options['limit'];page=hits[offset:offset+limit]
    result=dict(schema='aurora_historical_message_search_v1',status='verified',source=portion['source'],
        selection=portion['selection'],verification=portion['verification'],options=options,
        query_version=digest(dict(handle=portion['handle'],catalog_version=expected_version,
            start_seq=start_seq,end_seq=end_seq,semantics=options['semantics'],filters=options['filters'])),
        hits=page,matched=len(hits),returned=len(page),next_offset=offset+len(page) if offset+len(page)<len(hits) else None,
        coverage=dict(portion['coverage'],complete_history=False,current_state_established=False,
            observations=len(observations),excluded_by_semantics=excluded,unknown_outcome_observations=uncertain,
            unknown_filter_fields=unknown,additional_matching_witnesses=omitted_witnesses,
            omitted_matches_before=min(offset,len(hits)),omitted_matches_after=max(0,len(hits)-offset-len(page)),
            unrecognized=omissions[:100],unrecognized_omitted=max(0,len(omissions)-100)),
        actual_inclusion=False,external_targets_opened=0,
        scope='Historical metadata in this selected range only. No hit is not proof of global absence. '
              'recorded_revision includes unapplied candidates; ever_observed returns the first matching '
              'retained-state witness per message in this range, not current state; at_removal requires '
              'an exact applied outcome within this range. Sent times use timestamp_iso only. '
              'No body search, source expansion, writes, restoration, inclusion or execution.')
    if len(canonical(result).encode('utf-8'))>MAX_RESULT_BYTES:raise ValueError('Search result exceeds256KiB; lower limit. No result was truncated.')
    check()
    if archive.catalog(conversation_id)['version']!=expected_version:raise ValueError('Catalogue changed during metadata search; refresh before retrying.')
    check();return result
