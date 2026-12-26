"""Read-only chapter/collection drafts over catalogue handles; no archive body I/O."""
from aurora_transcript_catalog import normalize_catalog, _fields, _identity, _integer, _text, _words, utc_time
from aurora_transcript_store import canonical, digest

MAX_DRAFT_BYTES = 96 * 1024
MAX_CHAPTERS = 64
MAX_COLLECTIONS = 32
MAX_RANGES = 16
LABEL_FIELDS = {'title', 'description', 'keywords', 'created_at', 'updated_at'}


def _labels(value):
    result = dict(title=_text(value['title'], 'title', 160, required=True),
                  description=_text(value.get('description', ''), 'description', 500),
                  keywords=_words(value.get('keywords', []), 'keywords', 12, 40))
    for key in ('created_at', 'updated_at'):
        result[key] = utc_time(value[key], key).isoformat() if value.get(key) is not None else None
    if result['created_at'] and result['updated_at'] and utc_time(result['updated_at']) < utc_time(result['created_at']):
        raise ValueError('updated_at precedes created_at.')
    return result


def _range(value):
    _fields(value, {'segment_id', 'start_seq', 'end_seq'}, {'segment_id', 'start_seq', 'end_seq'})
    result = dict(segment_id=_identity(value['segment_id'], 'segment_id'),
                  start_seq=_integer(value['start_seq'], 'start_seq', 1, 2**53-1),
                  end_seq=_integer(value['end_seq'], 'end_seq', 1, 2**53-1))
    if result['end_seq'] < result['start_seq']:
        raise ValueError('Reversed inclusive event range.')
    return result


def normalize_navigation(value):
    """Validate a detached draft; stable IDs are separate from editable labels."""
    fields = {'version', 'conversation_id', 'chapters', 'collections'}
    _fields(value, fields, fields)
    if type(value['version']) is not int or value['version'] != 1:
        raise ValueError('Unsupported navigation draft version.')
    result = dict(version=1, conversation_id=_identity(value['conversation_id'], 'conversation_id'),
                  chapters=[], collections=[])
    for kind, cap in (('chapters', MAX_CHAPTERS), ('collections', MAX_COLLECTIONS)):
        rows = value[kind]
        if not isinstance(rows, list) or len(rows) > cap:
            raise ValueError(f'{kind}: expected at most {cap} entries.')
        identity_key, member_key = ('chapter_id', 'ranges') if kind == 'chapters' else ('collection_id', 'chapter_ids')
        seen = set()
        for row in rows:
            _fields(row, LABEL_FIELDS | {identity_key, member_key}, {identity_key, 'title', member_key})
            item_id = _identity(row[identity_key], identity_key)
            if item_id in seen:
                raise ValueError(f'Duplicate {identity_key}.')
            seen.add(item_id)
            members = row[member_key]
            member_cap = MAX_RANGES if kind == 'chapters' else MAX_CHAPTERS
            if not isinstance(members, list) or not 1 <= len(members) <= member_cap:
                raise ValueError(f'{member_key}: expected 1..{member_cap} members.')
            if kind == 'chapters':
                normalized = [_range(member) for member in members]
                ordered = sorted(normalized, key=lambda r: (r['segment_id'], r['start_seq']))
                for a, b in zip(ordered, ordered[1:]):
                    if a['segment_id'] == b['segment_id'] and b['start_seq'] <= a['end_seq']:
                        raise ValueError('Duplicate/overlapping ranges within a chapter; shared ranges across chapters are allowed.')
            else:
                normalized = [_identity(member, 'chapter_id') for member in members]
                if len(set(normalized)) != len(normalized):
                    raise ValueError('Duplicate collection member.')
            result[kind].append(dict(_labels(row), **{identity_key: item_id, member_key: normalized}))
    if len(canonical(result).encode('utf-8')) > MAX_DRAFT_BYTES:
        raise ValueError('Navigation draft exceeds the 96 KiB metadata bound.')
    return result


def _range_card(cid, selection, segments):
    segment = segments.get(selection['segment_id'])
    if segment is None:
        status = 'unregistered_segment'
    elif selection['start_seq'] < segment['start_seq'] or selection['end_seq'] > segment['end_seq']:
        status = 'outside_segment'
    elif segment['sealed_at'] is None:
        status = 'active_segment'
    else:
        status = 'catalogued_range'
    return dict(handle=dict(conversation_id=cid, **selection), link_status=status,
                declared_coverage=segment['coverage'] if segment else 'unknown',
                declared_storage_state=segment['storage_state'] if segment else 'unknown',
                declared_sha256=segment['sha256'] if segment else '',
                time_start=segment['time_start'] if segment else None,
                time_end=segment['time_end'] if segment else None,
                time_scope='containing segment, not exact selected events',
                source_verification='not_performed', presence='not_checked')


def _relation(selection, segment_id, start, end):
    if selection['segment_id'] != segment_id:
        return None
    if start is None:
        return 'same_segment'
    a, b = selection['start_seq'], selection['end_seq']
    if b < start or a > end:
        return None
    if (a, b) == (start, end):
        return 'exact_range'
    if a <= start and b >= end:
        return 'contains_target'
    if a >= start and b <= end:
        return 'within_target'
    return 'overlaps_target'


def preview_navigation(catalog, draft, *, kind='chapters', query='', match='all',
                       item_id=None, segment_id=None, start_seq=None, end_seq=None, offset=0, limit=20):
    """Page literal metadata matches/backlinks; never infer verified or complete history."""
    catalog = normalize_catalog(catalog)
    draft = normalize_navigation(draft)
    cid = catalog['conversation_id']
    if draft['conversation_id'] != cid:
        raise ValueError('Navigation draft belongs to another conversation.')
    if kind not in ('chapters', 'collections') or match not in ('all', 'any', 'phrase'):
        raise ValueError('Choose chapters/collections and literal all/any/phrase matching.')
    query = _text(query, 'query', 200).casefold()
    _integer(offset, 'offset', 0, MAX_CHAPTERS)
    _integer(limit, 'limit', 1, 25)
    if item_id is not None:
        _identity(item_id, 'item_id')
    if segment_id is not None:
        _identity(segment_id, 'segment_id')
    if start_seq is not None or end_seq is not None:
        if segment_id is None or start_seq is None or end_seq is None:
            raise ValueError('Range backlinks require segment_id and both inclusive sequence bounds.')
        _range(dict(segment_id=segment_id, start_seq=start_seq, end_seq=end_seq))
    segments = {s['segment_id']: s for s in catalog['segments']}
    chapters = {c['chapter_id']: c for c in draft['chapters']}
    hits = []
    for row in draft[kind]:
        identity_key = 'chapter_id' if kind == 'chapters' else 'collection_id'
        if item_id is not None and row[identity_key] != item_id:
            continue
        haystack = ' '.join([row['title'], row['description'], *row['keywords']]).casefold()
        terms = query.split()
        matched = not query or (query in haystack if match == 'phrase' else
                               (all(t in haystack for t in terms) if match == 'all' else any(t in haystack for t in terms)))
        if not matched:
            continue
        ids = [row['chapter_id']] if kind == 'chapters' else row['chapter_ids']
        members, backlinks = [], []
        for chapter_id in ids:
            chapter = chapters.get(chapter_id)
            selections = chapter['ranges'] if chapter else []
            # Collections expose chapter handles/counts, not an unbounded expansion of every member.
            members.append(dict(chapter_id=chapter_id, status='in_draft' if chapter else 'missing_from_draft',
                                range_count=len(selections) if chapter else None))
            if segment_id is not None:
                for selection in selections:
                    relation = _relation(selection, segment_id, start_seq, end_seq)
                    if relation:
                        backlinks.append(dict(chapter_id=chapter_id, relation=relation, **selection))
        if segment_id is not None and not backlinks:
            continue
        card = dict(handle=dict(conversation_id=cid, **{identity_key: row[identity_key]}),
                    **{key: row[key] for key in LABEL_FIELDS})
        if kind == 'chapters':
            card['ranges'] = [_range_card(cid, s, segments) for s in row['ranges']]
        else:
            card['members'] = members
        # At most 64*16 matches per collection; count before a bounded preview, never hide omission.
        card.update(backlinks=backlinks[:32], backlink_count=len(backlinks), backlinks_omitted=max(0, len(backlinks)-32))
        hits.append(card)
    total = len(hits)
    page = hits[offset:offset+limit]
    return dict(status='preview', draft_hash=digest(draft), kind=kind, hits=page, total=total,
                next_offset=offset+len(page) if offset+len(page) < total else None,
                catalogued_segments=len(segments), chapter_count=len(chapters), collection_count=len(draft['collections']),
                body_searched=False, source_verification='not_performed', published=False, attached=False,
                scope='Draft metadata only. Range links are not verified evidence; labels are not instructions. '
                      'No body, image or external link was loaded. No catalogue or archive was changed.')
