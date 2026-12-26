"""CD0c metadata search within explicit navigation roots; no reads or inclusion."""
import copy
import json

from aurora_context_search import normalize_search, search_workspace
from aurora_execution_history import ordinary
from aurora_navigation_card import _expected, _selection, _text, _version
from aurora_recording_gate import RecordingGate
from aurora_transcript_catalog import search_segments

MAX_RESULT_BYTES = 128 * 1024


def normalize_navigation_query(query, match='all'):
    """Use the existing literal-search grammar; normalize only outside whitespace."""
    normalized = normalize_search(dict(query=query, match=match))
    return dict(query=normalized['query'].strip(), match=normalized['match'])


def _result(source, selected, total_sources, result, candidate_ids, query, ordering, shortening):
    """Keep complete hit/handle evidence, failing explicitly rather than truncating IDs."""
    if len(candidate_ids) != len(set(candidate_ids)) or not set(candidate_ids) <= set(selected):
        raise ValueError('Search returned invalid candidate identities; result discarded.')
    if result.get('next_offset') is not None:
        raise ValueError('Selected-root search unexpectedly requires another page; result discarded.')
    value = dict(schema='aurora_navigation_search_v1', status='searched', source=source,
        query=query['query'], match=query['match'], selection=selected, candidate_ids=candidate_ids,
        hits=result['hits'], search_details={k:v for k,v in result.items() if k != 'hits'},
        ordering=ordering, display_shortening=shortening,
        coverage=dict(selected=len(selected), matched=len(candidate_ids),
            unmatched_ids=[sid for sid in selected if sid not in candidate_ids],
            unselected=total_sources-len(selected), source_bodies_read=0,
            source_bodies_verified=False, descendants='not traversed',
            selected_metadata_complete=True),
        actual_inclusion=False, body_fallback=False,
        next_step='Select candidate IDs explicitly for a version-fenced preview. No matches never means all sources.',
        scope='Literal metadata matching only; full declared metadata can match beyond shortened display fields. '
              'Scores/labels are not truth or confidence. Body availability/freshness is unverified. '
              'No body/image/URL access, attachment, replay, model request or automatic expansion.')
    if len(json.dumps(value, ensure_ascii=True).encode('utf-8')) > MAX_RESULT_BYTES:
        raise ValueError('Navigation search exceeds its output bound; narrow the explicit selection.')
    return value


def search_workspace_candidates(store, source_ids, *, expected_version, query, match='all', check=lambda:None):
    """Fence selected metadata search using the existing non-creating workspace gate."""
    selected = _selection(source_ids, '[0-9a-f]{32}')
    options = normalize_navigation_query(query, match); _version(expected_version)
    check(); ordinary(store.root, directory=True); ordinary(store.root/'index.json')
    with store.lock, RecordingGate(store.root, create=False):
        store._state = None
        snapshot = store.snapshot(); version = _version(snapshot['version'])
        _expected(expected_version, version)
        rows = {}
        for row in snapshot['records']:
            if not isinstance(row, dict) or not isinstance(row.get('id'), str) or row['id'] in rows:
                raise ValueError('Invalid or duplicate workspace index identity.')
            rows[row['id']] = row
        if any(sid not in rows for sid in selected):
            raise ValueError('Selected source is missing from the workspace index.')
        result = search_workspace(store, dict(**options, scope='selected', source_ids=selected,
            fields='metadata', limit=20, expected_version=version), check=check)
        if not result['coverage']['complete'] or result['coverage']['records_read']:
            raise ValueError('Selected metadata search did not retain its read-only complete scope.')
        shortening = []
        for hit in result['hits']:
            check(); row = rows[hit['source_id']]
            original = _text(row.get('description', ''), 'description', 500)
            if len(hit['description']) < len(original):
                shortening.append(dict(source_id=hit['source_id'], field='description',
                    original=len(original), shown=len(hit['description']), unit='characters'))
        value = _result(dict(kind='context_workspace', location=_text(str(store.root/'index.json'), 'index path', 4096),
            version=version), selected, len(rows), result, [hit['source_id'] for hit in result['hits']],
            options, 'Existing workspace search: lexical score, label, exact ID; not semantic confidence.', shortening)
        check(); store._state = None
        if store.snapshot()['version'] != version:
            raise ValueError('Workspace index changed during search; result discarded.')
        return value


def search_archive_candidates(archive, conversation_id, segment_ids, *, expected_version, query, match='all', check=lambda:None):
    """Search only selected catalogue rows; retain catalogue-wide match explanations."""
    selected = _selection(segment_ids, '[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}')
    options = normalize_navigation_query(query, match); _version(expected_version)
    check(); ordinary(archive.root, directory=True)
    with RecordingGate(archive.root, create=False):
        catalog, version = archive._catalog(conversation_id)
        if catalog is None: raise ValueError('Selected catalogue is missing.')
        _version(version); _expected(expected_version, version)
        rows = {row['segment_id']:row for row in catalog['segments']}
        if any(sid not in rows for sid in selected):
            raise ValueError('Selected segment is missing from this catalogue.')
        restricted = copy.deepcopy(catalog)
        restricted['segments'] = []
        for row in catalog['segments']:
            check()
            if row['segment_id'] in selected: restricted['segments'].append(row)
        result = search_segments(restricted, **options, limit=16)
        # Existing gaps now describe the restricted selection, not the whole archive.
        result['sequence_gap_scope'] = 'Selected rows only; other catalogue segments were deliberately excluded.'
        check()
        value = _result(dict(kind='transcript_catalogue',
            location=_text(str(archive.catalog_path(conversation_id)), 'catalogue path', 4096), version=version),
            selected, len(rows), result, [hit['handle']['segment_id'] for hit in result['hits']], options,
            'Existing archive search: catalogue sequence order; not relevance ranking.', [])
        check()
        if archive._catalog(conversation_id)[1] != version:
            raise ValueError('Transcript catalogue changed during search; result discarded.')
        return value
