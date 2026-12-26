"""Bounded, read-only discovery of context sources before deliberate retrieval."""
from collections import deque
import copy
import json
import re
from aurora_reference_graph import reference_edges

SEARCH_FIELDS = {'query', 'scope', 'source_ids', 'fields', 'match', 'depth',
                 'offset', 'limit', 'expected_version'}
MAX_READS = 64
MAX_BYTES = 8_000_000


def model_search_page(result):
    """Keep handles, coverage and paging intact inside ordinary receipt budgets."""
    page = copy.deepcopy(result)
    page['semantics'] = 'Literal search; inspect coverage. Read source IDs explicitly; no attachment or external fetch.'
    page['query_omitted_chars'] = max(0, len(page['query']) - 64)
    page['query'] = page['query'][:64]
    coverage = page['coverage']
    coverage['issues_omitted'] += max(0, len(coverage['issues']) - 3)
    coverage['issues'] = coverage['issues'][:3]
    for hit in page['hits']:
        hit.pop('keywords', None)
        hit.pop('description', None)
        hit.pop('created_at', None)
        for key, limit in (('label', 60), ('excerpt', 80), ('target', 120)):
            if key in hit:
                hit[key + '_omitted_chars'] = max(0, len(hit[key]) - limit)
                hit[key] = hit[key][:limit]
    while len(page['hits']) > 1 and len(json.dumps(page, ensure_ascii=True)) > 3300:
        page['hits'].pop()
    if len(page['hits']) < len(result['hits']) and coverage['complete']:
        page['next_offset'] = page['offset'] + len(page['hits'])
    page['presentation'] = 'Compact model page; labels/excerpts may be shortened. Exact source IDs are retained.'
    return page


def normalize_search(options):
    unknown = options.keys() - SEARCH_FIELDS - {'op'}
    if unknown:
        raise ValueError('Unsupported search options: ' + ', '.join(sorted(unknown)))
    result = dict(query='', scope='project', source_ids=[], fields='metadata',
                  match='all', depth=1, offset=0, limit=10, expected_version='')
    result.update({key: value for key, value in options.items() if key != 'op'})
    query = result['query']
    if not isinstance(query, str) or not query.strip() or len(query) > 256:
        raise ValueError('Search needs 1–256 characters of literal query text.')
    if len(query.split()) > 12:
        raise ValueError('Use at most 12 query terms, or shorten the phrase.')
    for key, choices in dict(scope={'project', 'workspace', 'selected', 'references'},
                             fields={'metadata', 'text', 'both'}, match={'all', 'any', 'phrase'}).items():
        if not isinstance(result[key], str) or result[key] not in choices:
            raise ValueError(key + ' must be one of: ' + ', '.join(sorted(choices)))
    ids = result['source_ids']
    if not isinstance(ids, list) or len(ids) > 16 or any(not isinstance(i, str) or not re.fullmatch('[0-9a-f]{32}', i) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('Use up to 16 unique exact source IDs.')
    if (result['scope'] in {'selected', 'references'}) != bool(ids):
        raise ValueError('Selected/reference scope requires source_ids; project/workspace scope cannot take them.')
    for key, maximum in (('depth', 3), ('offset', 40000), ('limit', 20)):
        if type(result[key]) is not int or not 0 <= result[key] <= maximum:
            raise ValueError(f'{key} must be an integer from 0 to {maximum}.')
    if not result['limit']:
        raise ValueError('Search limit must be positive.')
    if 'depth' in options and result['scope'] != 'references':
        raise ValueError('depth applies only to reference-tree searches.')
    if not isinstance(result['expected_version'], str) or len(result['expected_version']) > 64:
        raise ValueError('expected_version must be a context version string.')
    if result['offset'] and not result['expected_version']:
        raise ValueError('Pagination requires expected_version from the preceding search.')
    return result


def _match(fields, options):
    terms = ([options['query'].strip().casefold()] if options['match'] == 'phrase'
             else list(dict.fromkeys(options['query'].casefold().split())))
    found = {name: [term for term in terms if term in value.casefold()]
             for name, value in fields.items()}
    hits = set(term for values in found.values() for term in values)
    qualifies = bool(hits) if options['match'] == 'any' else len(hits) == len(terms)
    if not qualifies:
        return None
    weights = {'label': 4, 'keywords': 3, 'description': 2, 'text': 1}
    score = sum(len(values) * weights.get(name, 1) for name, values in found.items())
    names = [name for name, values in found.items() if values]
    # Use original-text indices: Unicode case folding can change string length.
    text = fields.get('text', '')
    index = next((m.start() for term in terms
                  if (m := re.search(re.escape(term), text, re.IGNORECASE))), None)
    excerpt = text[max(0, index - 40):max(0, index - 40) + 160] if index is not None else ''
    return dict(score=score, matched_fields=names, excerpt=excerpt,
                excerpt_offset=max(0, index - 40) if index is not None else None)


def search_workspace(store, options, *, check=lambda: None):
    """Flat metadata search reads only the index; text/tree expansion is explicit."""
    options = normalize_search(options)
    check()
    snapshot = store.snapshot()
    version = snapshot['version']
    if options['expected_version'] and options['expected_version'] != version:
        raise ValueError('Context catalogue changed; restart search before paging.')
    rows = {row['id']: row for row in snapshot['records']}
    selected = options['source_ids']
    if any(identity not in rows for identity in selected):
        raise ValueError('Selected source is absent from this context workspace.')
    roots = selected or [identity for identity, row in rows.items()
        if options['scope'] == 'workspace' or row.get('kind') not in {'history', 'message'}
        or row.get('destination') in {'system', 'pinned', 'handoff'}]
    queue = deque((identity, [identity], 0) for identity in roots)
    visited = set()
    matches = []
    issues = []
    reads = byte_count = depth_boundaries = pointers = 0
    metadata = options['fields'] != 'text'
    text = options['fields'] != 'metadata'
    tree = options['scope'] == 'references'
    while queue:
        check()
        identity, breadcrumb, depth = queue.popleft()
        if identity in visited:
            continue
        visited.add(identity)
        row = rows[identity]
        fields = ({'label': row.get('label', ''), 'description': row.get('description', ''),
                   'keywords': ' '.join(row.get('keywords', [])), 'kind': row.get('kind', ''),
                   'original_path': row.get('original_path', '')} if metadata else {})
        record = None
        if text or tree:
            try:
                size = (store.root / (identity + '.json')).stat().st_size
                if reads >= MAX_READS or byte_count + size > MAX_BYTES:
                    issues.append(dict(source_id=identity, reason='read_budget'))
                else:
                    reads += 1
                    byte_count += size
                    record = store.read(identity)  # Existing identity/hash/path validation.
                    check()
                    if text:
                        fields['text'] = record['text']
            except (OSError, ValueError) as error:
                issues.append(dict(source_id=identity, reason='unreadable_record', error=type(error).__name__))
        hit = _match(fields, options)
        if hit:
            matches.append(dict(hit, kind='source', source_id=identity, label=row['label'],
                description=row.get('description', '')[:160], keywords=row.get('keywords', []),
                created_at=row.get('created_at', ''), uri='aurora-context://' + identity,
                breadcrumb=breadcrumb, digest=row.get('digest', ''), destination=row.get('destination', 'reference')))
        if not tree or record is None:
            continue
        inventory = record.get('references', {})
        if inventory.get('omitted', 0):
            issues.append(dict(source_id=identity, reason='reference_inventory_truncated', count=inventory['omitted']))
        for ref in reference_edges(record):
            index = ref['reference_index']
            check()
            pointers += 1
            if metadata:
                hit = _match({'label': ref.get('label', ''), 'target': ref.get('target', '')}, options)
                if hit:
                    matches.append(dict(hit, kind='reference', source_id=identity, reference_index=index,
                        label=ref.get('label', '')[:200], target=ref.get('target', '')[:1024],
                        linked_source_id=ref.get('source_id', ''), verified=False, breadcrumb=breadcrumb))
            child = ref.get('source_id')
            if not child:
                continue  # External file/image/URL pointers are never opened.
            if child not in rows:
                issues.append(dict(source_id=identity, target_id=child, reason='missing_reference'))
            elif depth < options['depth']:
                queue.append((child, breadcrumb + [child], depth + 1))
            else:
                depth_boundaries += 1
    check()
    if issues and options['offset']:
        raise ValueError('Search coverage is partial; restart at offset zero or narrow the scope before paging.')
    matches.sort(key=lambda hit: (-hit['score'], hit.get('label', '').casefold(), hit['source_id'], hit.get('reference_index', -1)))
    offset, limit = options['offset'], options['limit']
    return dict(query=options['query'], scope=options['scope'], fields=options['fields'], match=options['match'],
        depth=options['depth'] if tree else None, version=version,
        hits=matches[offset:offset + limit], total_matches=len(matches), offset=offset,
        next_offset=offset + limit if not issues and offset + limit < len(matches) else None,
        coverage=dict(complete=not issues, sources_considered=len(visited), records_read=reads,
                      bytes_read=byte_count, pointers_inspected=pointers, depth_boundaries=depth_boundaries,
                      issue_count=len(issues), issues=issues[:16], issues_omitted=max(0, len(issues)-16),
                      max_reads=MAX_READS, max_bytes=MAX_BYTES),
        semantics='Literal case-insensitive catalogue search; all/any words or exact phrase. '
                  'Scores are field-weighted lexical matches, not semantic confidence. '
                  'Counts cover the inspected scope/depth only; partial coverage is explicit. '
                  'No external paths, URLs, images, prompt attachments or model calls are resolved.')
