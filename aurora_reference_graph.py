"""Bounded projections of immutable source references; no external resolution."""
from collections import deque
import hashlib
import re
from aurora_recording_gate import RecordingGate

GRAPH_FIELDS = {'source_ids', 'depth', 'max_nodes', 'max_edges', 'include_lineage', 'expected_version'}
MAX_READS = 64
MAX_BYTES = 8_000_000


def normalize_graph(options):
    if options.keys() - GRAPH_FIELDS - {'op'}:
        raise ValueError('Unsupported reference-tree options.')
    result = dict(source_ids=[], depth=3, max_nodes=128, max_edges=256,
                  include_lineage=True, expected_version='')
    result.update({key: value for key, value in options.items() if key != 'op'})
    ids = result['source_ids']
    if (not isinstance(ids, list) or len(ids) > 16 or len(set(str(i) for i in ids)) != len(ids)
            or any(not isinstance(i, str) or not re.fullmatch('[0-9a-f]{32}', i) for i in ids)):
        raise ValueError('Choose up to 16 unique exact source IDs, or none for the workspace.')
    for key, minimum, maximum in [('depth', 0, 8), ('max_nodes', 1, 256), ('max_edges', 1, 512)]:
        if type(result[key]) is not int or not minimum <= result[key] <= maximum:
            raise ValueError(f'{key} must be an integer from {minimum} to {maximum}.')
    if type(result['include_lineage']) is not bool:
        raise ValueError('include_lineage must be Boolean.')
    if not isinstance(result['expected_version'], str) or (result['expected_version'] and not re.fullmatch('[0-9a-f]{64}', result['expected_version'])):
        raise ValueError('Use the exact workspace version or leave expected_version empty.')
    return result


def reference_edges(record, *, include_lineage=False):
    """One edge vocabulary shared by tree discovery and search; existing inventory is authority."""
    edges = [dict(ref, relation='reference', reference_index=index)
             for index, ref in enumerate(record.get('references', {}).get('items', []))]
    if include_lineage and record.get('original_id'):
        edges.append(dict(relation='derived_from', source_id=record['original_id'],
                          target='aurora-context://' + record['original_id'], label='Original / predecessor'))
    return edges


def build_reference_graph(store, options, *, check=lambda: None):
    """Use one catalogue snapshot; concurrent writers cannot publish halfway through a tree."""
    options = normalize_graph(options)
    check()
    with store.lock:
        store._state = None
        if not (store.root / 'index.json').exists():
            return _build_reference_graph(store, options, check=check)
        with RecordingGate(store.root, exclusive=False):
            return _build_reference_graph(store, options, check=check)


def _build_reference_graph(store, options, *, check):
    """Read verified source records within explicit budgets; return metadata and typed edges only."""
    options = normalize_graph(options)
    check()
    snapshot = store.snapshot()
    version = snapshot['version']
    if options['expected_version'] and options['expected_version'] != version:
        raise ValueError('Context workspace changed; refresh the reference tree.')
    catalogue = {row['id']: row for row in snapshot['records']}
    if any(identity not in catalogue for identity in options['source_ids']):
        raise ValueError('Selected source is missing from this workspace.')
    requested = options['source_ids'] or list(catalogue)
    nodes, edges, roots, issues, visited = {}, [], [], [], set()
    reads = byte_count = depth_boundaries = dropped_edges = 0

    def source_node(identity):
        if identity not in nodes and len(nodes) < options['max_nodes']:
            row = catalogue.get(identity, {})
            nodes[identity] = dict(id=identity, source_id=identity,
                label=row.get('label', 'Missing source'), kind=row.get('kind', 'missing'),
                description=row.get('description', '')[:500], keywords=row.get('keywords', []),
                created_at=row.get('created_at', ''), destination=row.get('destination', 'reference'),
                original_path=row.get('original_path', ''),
                digest=row.get('digest', ''), target='aurora-context://' + identity,
                status='catalogued; not expanded' if row else 'missing', expanded=False)
        return identity in nodes

    for identity in requested:
        if source_node(identity): roots.append(identity)
    queue = deque((identity, 0) for identity in roots)
    while queue:
        check()
        identity, depth = queue.popleft()
        if identity in visited or identity not in catalogue:
            continue
        visited.add(identity)
        node = nodes[identity]
        try:
            size = (store.root / (identity + '.json')).stat().st_size
            if reads >= MAX_READS or byte_count + size > MAX_BYTES:
                node['status'] = 'read budget reached'
                issues.append(dict(source_id=identity, reason='read_budget'))
                continue
            reads += 1
            byte_count += size
            record = store.read(identity)
            check()
            if record['digest'] != catalogue[identity]['digest']:
                raise ValueError('Record differs from catalogued version.')
        except (OSError, ValueError, TypeError, KeyError) as error:
            node['status'] = 'unreadable / unverified'
            issues.append(dict(source_id=identity, reason='unreadable_record', error=type(error).__name__))
            continue
        node.update(status='verified record', expanded=True)
        inventory = record.get('references', {})
        if inventory.get('omitted', 0):
            issues.append(dict(source_id=identity, reason='inventory_truncated', count=inventory['omitted']))
        for index, ref in enumerate(reference_edges(record, include_lineage=options['include_lineage'])):
            check()
            if len(edges) >= options['max_edges']:
                dropped_edges += 1
                continue
            child = ref.get('source_id')
            target = ref.get('target', '')
            if child:
                if not source_node(child):
                    dropped_edges += 1
                    continue
                target_id = child
                if child not in catalogue:
                    issues.append(dict(source_id=identity, target_id=child, reason='missing_reference'))
                elif depth < options['depth']:
                    queue.append((child, depth + 1))
                else:
                    depth_boundaries += 1
            else:
                target_id = 'external:' + hashlib.sha256(target.encode()).hexdigest()[:32]
                if target_id not in nodes:
                    if len(nodes) >= options['max_nodes']:
                        dropped_edges += 1
                        continue
                    nodes[target_id] = dict(id=target_id, label=ref.get('label') or ref.get('kind', 'External pointer'),
                        kind=ref.get('kind', 'external'), source_id='', target=target,
                        status='external; not opened', expanded=False)
            edges.append(dict(id=identity + ':' + str(index), parent=identity, child=target_id,
                relation=ref['relation'], label=ref.get('label', ''),
                character_offset=ref.get('character_offset'), json_pointer=ref.get('json_pointer', ''),
                reference_index=ref.get('reference_index')))
    check()
    changed = store.snapshot()['version'] != version
    if changed: issues.append(dict(reason='workspace_changed_during_read'))
    roots_omitted = len(requested) - len(roots)
    return dict(schema='aurora_reference_graph_v1', version=version, roots=roots,
        nodes=list(nodes.values()), edges=edges, options=options,
        coverage=dict(complete=not (issues or roots_omitted or dropped_edges),
            roots_omitted=roots_omitted, dropped_edges=dropped_edges, depth_boundaries=depth_boundaries,
            records_read=reads, bytes_read=byte_count, issue_count=len(issues), issues=issues[:16],
            issues_omitted=max(0, len(issues)-16), max_reads=MAX_READS, max_bytes=MAX_BYTES),
        scope='Current workspace references within requested depth/budgets. Shared children and cycles are links, not copies. '
              'External files/images/URLs are not opened; catalogue presence does not prove prompt inclusion. '
              'Verified means archive integrity, not factual accuracy. Source text is read locally for integrity '
              'verification but not returned or injected. Refresh to see new sources.')


def project_reference_tree(graph, max_rows=512):
    """Bounded explorer rows over a graph: shared/cyclic edges remain visible once per occurrence."""
    nodes = {node['id']: node for node in graph['nodes']}
    outgoing = {}
    for edge in graph['edges']:
        outgoing.setdefault(edge['parent'], []).append(edge)
    rows, seen = [], set()
    stack = [(identity, '', (), None) for identity in reversed(graph['roots'])]
    while stack and len(rows) < max_rows:
        identity, parent, ancestors, edge = stack.pop()
        node = nodes[identity]
        marker = 'cycle' if identity in ancestors else 'shared' if identity in seen else ''
        key = 'row-' + str(len(rows))
        rows.append(dict(key=key, parent=parent, node_id=identity, marker=marker,
                         relation=edge['relation'] if edge else 'root', edge=edge))
        if marker:
            continue
        seen.add(identity)
        for child_edge in reversed(outgoing.get(identity, [])):
            stack.append((child_edge['child'], key, ancestors + (identity,), child_edge))
    return dict(rows=rows, truncated=bool(stack))


def context_status_text(state):
    """Retained-history size alongside frozen request evidence; legacy remains available."""
    size = (state.get('context_workspace') or {}).get('history_size') or {}
    chars = size.get('text_chars')
    estimate = ('~' + format((chars + 3) // 4, ',') + ' text tokens (chars/4)'
                if type(chars) is int and chars >= 0 else 'text size unknown')
    prefix=f"History: {size.get('messages', '?')} retained / {size.get('protected_messages', '?')} protected · {estimate}. "
    accounting=state.get('context_accounting') or {}
    transcript=state.get('transcript') or {}
    suffix=''
    if transcript.get('enabled'):
        from aurora_transcript_runtime import status_text
        suffix='\n'+status_text(transcript)
    if accounting.get('mode')=='request':
        from aurora_context_accounting import format_accounting_status
        return prefix+'\n'+format_accounting_status(accounting)+suffix
    return prefix+'Model fill: unknown · Auto-compaction: off; no threshold. Text estimate excludes full request/image costs.'+suffix


def retained_text_characters(rows):
    """Text parts only, without serializing image dictionaries or inline image bytes."""
    count = 0
    for row in rows:
        content = row.get('content', '')
        for part in content if isinstance(content, list) else [content]:
            text = (part if isinstance(part, str) else part.get('text', '')
                    if isinstance(part, dict) and part.get('type', 'text') in {'text', 'input_text', 'output_text'} else '')
            if isinstance(text, str):
                count += len(re.sub(r'data:image/[^\s;,]+;base64,[A-Za-z0-9+/=]+', '', text))
    return count
