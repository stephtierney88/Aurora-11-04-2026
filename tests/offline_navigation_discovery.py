"""Opt-in CD0 matched discovery experiment; synthetic files, no model or UI.

This measures deterministic literal candidate discovery, not agent task success.
Gold evidence is used only by the scorer, never by the candidate selector.
Run from the repository: python tests/offline_navigation_discovery.py --output PATH
"""
import argparse
from contextlib import ExitStack
import copy
import hashlib
import itertools
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aurora_context_search import search_workspace
from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_catalog import search_segments
from aurora_transcript_store import TranscriptStore

STRATEGIES = ('manual_metadata', 'legacy_search', 'cards_default',
              'cards_full_metadata', 'search_then_cards')


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def literal_match(row, query):
    """Same all-term substring rule for manual/card selection; no gold/body access."""
    fields = [row.get('title', ''), row.get('description', ''),
              ' '.join(row.get('keywords', []))]
    return all(any(term in value.casefold() for value in fields)
               for term in query.casefold().split())


def score_discovery(required, exposed, candidates, verified):
    required, exposed, candidates, verified = map(set, (required, exposed, candidates, verified))
    if not required:
        raise ValueError('A discovery task needs ground-truth evidence.')
    if not candidates <= exposed or not verified <= candidates:
        raise ValueError('Evidence cannot be credited unless exposed, selected and verified.')
    return dict(required_count=len(required), exposed_required=len(required & exposed),
                discovered_required=len(required & candidates), verified_required=len(required & verified),
                false_candidates=len(candidates-required), candidate_count=len(candidates),
                exposure_complete=required <= exposed, discovery_complete=required <= candidates,
                verified_complete=required <= verified)


def text_cost(text, tokenizer):
    result = dict(characters=len(text), utf8_bytes=len(text.encode('utf-8')),
                  heuristic_tokens=(len(text.encode('utf-8'))+3)//4, local_tokens=None)
    if tokenizer is not None:
        result['local_tokens'] = len(tokenizer.encode(text, disallowed_special=()))
    return result


def cases():
    def base(name, query='wayfinding', count=6):
        rows = [dict(key=f'item-{i}', title=f'Operations notebook {i}',
                     description='Synthetic project notes.', keywords=['fixture'],
                     text=f'Ordinary record {i}; no requested evidence.') for i in range(count)]
        return dict(name=name, query=query, rows=rows, required=['item-3'], excluded=[], options={})

    result = []
    case = base('long_roadmap')
    case['rows'][3].update(title='Wayfinding roadmap', text='Roadmap section. '*4500+' wayfinding EVIDENCE:item-3')
    result.append(case)
    case = base('similar_titles')
    for row in case['rows']:
        row.update(title='Wayfinding roadmap', description='Same broad description.', keywords=['wayfinding'])
    case['rows'][3]['text'] = 'wayfinding EVIDENCE:item-3; this is the applicable route.'
    result.append(case)
    case = base('description_tail')
    case['rows'][3].update(description='Routine catalogue description. '*7+'wayfinding', text='wayfinding EVIDENCE:item-3')
    result.append(case)
    case = base('keyword_tail')
    case['rows'][3].update(keywords=[f'tag-{i}' for i in range(8)]+['wayfinding'], text='wayfinding EVIDENCE:item-3')
    result.append(case)
    case = base('weak_metadata')
    case['rows'][3]['text'] = 'wayfinding EVIDENCE:item-3; absent from metadata.'
    result.append(case)
    case = base('multi_source', count=8)
    case['required'] = ['item-3', 'item-7']
    for i in (3, 7):
        case['rows'][i].update(title=f'Wayfinding part {i}', text=f'wayfinding EVIDENCE:item-{i}')
    result.append(case)
    case = base('one_card_budget', count=8)
    case['options'] = dict(max_cards=1)
    case['rows'][3].update(title='Wayfinding instructions', text='wayfinding EVIDENCE:item-3')
    result.append(case)
    case = base('outside_selection')
    case['excluded'] = ['item-3']
    case['rows'][3].update(title='Wayfinding instructions', text='wayfinding EVIDENCE:item-3')
    result.append(case)
    for failure in ('missing', 'corrupt'):
        case = base(failure+'_body')
        case['failure'] = failure
        case['rows'][3].update(title='Wayfinding instructions', text='wayfinding EVIDENCE:item-3')
        result.append(case)
    case = base('unicode_metadata', query='道順')
    case['rows'][3].update(title='道順の確認', description='進む前に確認。'*15, keywords=['道順', '地図'],
                           text='道順 EVIDENCE:item-3')
    result.append(case)
    case = base('header_exceeds_budget')
    case['options'] = dict(max_chars=128, max_tokens=1)
    case['rows'][3].update(title='Wayfinding instructions', text='wayfinding EVIDENCE:item-3')
    result.append(case)
    return result


class Fixture:
    """Use production create/seal/search/read authorities, within an owned root."""
    def __init__(self, root, domain, case, ordering):
        self.root, self.domain, self.case = root, domain, case
        self.cid = 'synthetic-discovery'
        rows = list(case['rows'])
        if ordering == 'reverse': rows.reverse()
        elif ordering == 'rotate': rows = rows[3:]+rows[:3]
        self.ids, self.keys = {}, {}
        if domain == 'workspace':
            self.store = SummaryWorkspace(root/'workspace')
            # IDs change with insertion order, without modifying production ID behavior.
            serial = itertools.count(1)
            fake_uuid = SimpleNamespace(uuid4=lambda: SimpleNamespace(hex=f'{next(serial):032x}'))
            with patch('aurora_summary_context.uuid', fake_uuid):
                for row in rows:
                    record = self.store.create(row['text'], row['title'],
                                               description=row['description'], keywords=row['keywords'])
                    self.ids[row['key']] = record['id']
            self.version = self.store.snapshot()['version']
        else:
            self.store = TranscriptStore(root/'journal')
            self.archive = TranscriptArchive(self.store.root)
            for i, row in enumerate(rows, 1):
                with patch('aurora_transcript_store.utc_now', return_value='2026-01-01T00:00:00+00:00'):
                    self.store.append(self.cid, 'synthetic', dict(text=row['text']), event_id=row['key'])
                receipt = self.archive.seal(self.cid, i, i, metadata=dict(title='Synthetic discovery',
                    segment_title=row['title'], segment_description=row['description'], segment_keywords=row['keywords']))
                self.ids[row['key']] = receipt['segment']['handle']['segment_id']
            snapshot = self.archive.catalog(self.cid)
            self.catalog, self.version = snapshot['catalog'], snapshot['version']
        self.keys = {value: key for key, value in self.ids.items()}
        self.selected = [sid for key, sid in self.ids.items() if key not in case['excluded']]
        if case.get('failure'):
            path = self.body_path(self.ids['item-3'])
            if case['failure'] == 'missing': path.unlink()
            else: path.write_bytes(b'{corrupt synthetic source')

    def body_path(self, sid):
        return (self.store.root/(sid+'.json') if self.domain == 'workspace'
                else self.archive.root/(sid+'.jsonl'))

    def metadata(self):
        if self.domain == 'workspace':
            return [dict(title=r['label'], description=r['description'], keywords=r['keywords'],
                         handle=dict(source_id=r['id'], declared_digest=r['digest']))
                    for r in self.store.snapshot()['records'] if r['id'] in self.selected]
        return [dict(title=r['title'], description=r['description'], keywords=r['keywords'],
                     handle=dict(conversation_id=self.cid, segment_id=r['segment_id'],
                                 start_seq=r['start_seq'], end_seq=r['end_seq'], declared_digest=r['sha256']))
                for r in self.catalog['segments'] if r['segment_id'] in self.selected]

    def preview(self, selected=None, options=None, expected=None):
        selected = self.selected if selected is None else selected
        kwargs = dict(expected_version=expected or self.version, options=options)
        if self.domain == 'workspace': return preview_workspace_navigation(self.store, selected, **kwargs)
        return preview_archive_navigation(self.archive, self.cid, selected, **kwargs)

    def search(self):
        if self.domain == 'workspace':
            result = search_workspace(self.store, dict(query=self.case['query'], scope='selected',
                source_ids=self.selected, fields='metadata', match='all', limit=20, expected_version=self.version))
            return result, [row['source_id'] for row in result['hits']]
        catalog = copy.deepcopy(self.catalog)
        catalog['segments'] = [row for row in catalog['segments'] if row['segment_id'] in self.selected]
        result = search_segments(catalog, self.case['query'], match='all', limit=100)
        return result, [row['handle']['segment_id'] for row in result['hits']]

    def identity(self, row):
        return row['handle']['source_id' if self.domain == 'workspace' else 'segment_id']

    def follow(self, handle):
        """Read full originals explicitly after metadata discovery; never replay events."""
        sid = handle['source_id' if self.domain == 'workspace' else 'segment_id']
        declared = handle.get('declared_digest')
        if self.domain == 'workspace':
            if handle.get('uri', 'aurora-context://'+sid) != 'aurora-context://'+sid:
                raise ValueError('Source URI mismatch')
            if self.store.snapshot()['version'] != self.version: raise ValueError('Stale fixture version')
            record = self.store.read(sid)
            if record['digest'] != declared: raise ValueError('Declared digest mismatch')
            body, verified_bytes = record['text'], self.body_path(sid).stat().st_size
        else:
            if handle['conversation_id'] != self.cid: raise ValueError('Conversation identity mismatch')
            result = self.archive.read_segment(handle['conversation_id'], sid, limit=100)
            if result['catalog_version'] != self.version or (declared is not None and result['sha256'] != declared):
                raise ValueError('Declared version/digest mismatch')
            if any(result['segment']['handle'][key] != handle[key] for key in ('start_seq', 'end_seq')):
                raise ValueError('Selected range mismatch')
            body, verified_bytes = encode(result['events']), result['verified_bytes']
        return body, verified_bytes

    def fingerprint(self):
        return {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob('*') if p.is_file()}


def compare(fixture, strategy, tokenizer=None):
    case = fixture.case
    rows = fixture.metadata()
    by_id = {fixture.identity(row): row for row in rows}
    texts, preview, search_result, handles = [], None, None, {}
    if strategy == 'manual_metadata':
        # Explicit simulated manual index export, not a claim about a human/UI.
        text = encode(dict(source_version=fixture.version, records=rows,
                           unselected=len(fixture.ids)-len(fixture.selected)))
        texts.append(text)
        exposed = list(by_id)
        visible = json.loads(text)['records']
        handles = {fixture.identity(row): row['handle'] for row in visible}
        candidates = [fixture.identity(row) for row in visible if literal_match(row, case['query'])]
    elif strategy in ('legacy_search', 'search_then_cards'):
        search_result, hits = fixture.search()
        texts.append(encode(search_result))
        for row in search_result['hits']:
            handle = (dict(source_id=row['source_id'], uri=row['uri'], declared_digest=row['digest'])
                      if fixture.domain == 'workspace' else row['handle'])
            handles[handle['source_id' if fixture.domain == 'workspace' else 'segment_id']] = handle
        if strategy == 'search_then_cards' and hits:
            preview = fixture.preview(hits, case['options'])
            texts.append(preview['text'])
            visible = json.loads(preview['text'])['cards'] if preview['text'] else []
            handles = {fixture.identity(row): row['handle'] for row in visible}
            candidates = [fixture.identity(row) for row in visible]
            exposed = list(dict.fromkeys(hits+candidates))
        else:
            exposed = candidates = hits
    else:
        options = case['options']
        if strategy == 'cards_full_metadata':
            options = dict(max_chars=32768, max_tokens=8192, label_chars=160,
                           description_chars=500, max_keywords=12, max_cards=16)
        preview = fixture.preview(options=options)
        texts.append(preview['text'])
        # Only the exact proposed text is visible to this selector, not the envelope.
        visible = json.loads(preview['text'])['cards'] if preview['text'] else []
        handles = {fixture.identity(row): row['handle'] for row in visible}
        exposed = [fixture.identity(row) for row in visible]
        candidates = [fixture.identity(row) for row in visible if literal_match(row, case['query'])]
    candidates = list(dict.fromkeys(candidates))
    verified, errors, read_bytes, resolved = [], [], 0, []
    for sid in candidates:
        try:
            body, size = fixture.follow(handles[sid])
            read_bytes += size
            resolved.append(fixture.keys[sid])
            # Marker checking is evidence scoring only; it never determines what to read.
            if 'EVIDENCE:'+fixture.keys[sid] in body: verified.append(sid)
        except (ValueError, OSError) as exc:
            errors.append(dict(source_id=sid, kind=type(exc).__name__, error=str(exc)))
    required = [fixture.ids[key] for key in case['required']]
    result = score_discovery(required, exposed, candidates, verified)
    costs = [text_cost(text, tokenizer) for text in texts]
    coverage = preview['coverage'] if preview else None
    result.update(strategy=strategy, exposed_keys=[fixture.keys[sid] for sid in exposed],
        candidate_keys=[fixture.keys[sid] for sid in candidates], resolved_keys=resolved,
        verification_errors=errors, body_read_attempts=len(candidates), verified_body_bytes=read_bytes,
        metadata_body_reads=0, costs=costs,
        total_characters=sum(c['characters'] for c in costs),
        total_heuristic_tokens=sum(c['heuristic_tokens'] for c in costs),
        total_local_tokens=sum(c['local_tokens'] for c in costs) if tokenizer else None,
        unselected_required=[fixture.keys[sid] for sid in required if sid not in fixture.selected],
        preview_status=preview['status'] if preview else None,
        preview_coverage=coverage,
        text_omitted_count=json.loads(preview['text'])['coverage']['omitted'] if preview and preview['text'] else None,
        omitted_required=[fixture.keys[r['source_id']] for r in coverage['omissions'] if r['source_id'] in required] if coverage else [],
        omitted_id_visibility='diagnostic envelope only; proposed text has count, not omitted IDs' if preview else None,
        source_version=fixture.version,
        attempted_handles=[dict(handles[sid]) for sid in candidates],
        search_body_searched=False if search_result is not None else None)
    return result


def explicit_body_fallback(fixture):
    """Separate full-source scan, intentionally not credited as metadata discovery."""
    verified, errors, total = [], [], 0
    rows = {fixture.identity(row): row for row in fixture.metadata()}
    for sid in fixture.selected:
        try:
            body, size = fixture.follow(rows[sid]['handle'])
            total += size
            if fixture.case['query'].casefold() in body.casefold() and 'EVIDENCE:'+fixture.keys[sid] in body:
                verified.append(sid)
        except (OSError, ValueError) as exc:
            errors.append(type(exc).__name__)
    return dict(kind='explicit all-selected-body scan; no automatic fallback',
                attempts=len(fixture.selected), verified_bytes=total, errors=errors,
                verified_required=sum(fixture.ids[k] in verified for k in fixture.case['required']))


def stale_probe(fixture):
    old = fixture.version
    if fixture.domain == 'workspace': fixture.store.create('New evidence.', 'New source')
    else:
        seq = len(fixture.ids)+1
        fixture.store.append(fixture.cid, 'synthetic', dict(text='New evidence.'))
        fixture.archive.seal(fixture.cid, seq, seq)
    try: fixture.preview(expected=old)
    except ValueError as exc:
        if 'changed' not in str(exc): raise
        return dict(rejected=True, message=str(exc))
    raise AssertionError('Stale preview accepted')


def run(output):
    start = time.monotonic()
    evidence = dict(schema='aurora_navigation_discovery_comparison_v1',
        scope='offline synthetic literal lookup; not model/human task success or provider usage',
        policy='all query terms across visible title/description/keywords; no gold-guided ranking',
        body_policy='read every returned matched handle using existing authority; verify returned digest when present, version/range, then score marker',
        cost_scope='metadata presentation only, summed across stages; original-body readback, request wrappers and provider usage excluded',
        manual_baseline='minimal title/description/keywords/handle export; simulated literal operator, not an existing UI or human test',
        search_then_cards='search receipts remain exposed/costed; final candidates must fit cards, with no implicit fallback',
        bounds='12 cases × 2 domains × 3 insertion orders × 5 strategies; at most 8 selected bodies each',
        strategies=list(STRATEGIES), results=[], stale_checks=[], defaults_changed=False,
        live_calls=0, child_processes_started=0, fixtures=[])
    with ExitStack() as guard:
        for target in ('socket.socket.connect', 'socket.socket.connect_ex', 'socket.create_connection', 'subprocess.Popen'):
            guard.enter_context(patch(target, side_effect=RuntimeError('Offline comparison forbids network/child processes')))
        tokenizer = None
        try:
            import tiktoken
            tokenizer = tiktoken.get_encoding('cl100k_base')
            evidence['tokenizer'] = dict(available=True, encoding='cl100k_base',
                evidence='local cached encoding; not a target-model tokenizer or provider usage')
        except Exception as exc:
            evidence['tokenizer'] = dict(available=False, reason=type(exc).__name__,
                evidence='No download allowed; local token count stays unknown')
        for case in cases():
            for domain in ('workspace', 'archive'):
                for ordering in ('forward', 'reverse', 'rotate'):
                    with tempfile.TemporaryDirectory(prefix='.aurora-discovery-', dir=ROOT) as path:
                        evidence['fixtures'].append(path)
                        fixture = Fixture(Path(path), domain, case, ordering)
                        before = fixture.fingerprint()
                        # Every metadata method must avoid source-body readers.
                        target = fixture.store if domain == 'workspace' else fixture.archive
                        method = 'read' if domain == 'workspace' else 'read_segment'
                        for strategy in STRATEGIES:
                            row = compare(fixture, strategy, tokenizer)
                            row.update(case=case['name'], domain=domain, order=ordering)
                            evidence['results'].append(row)
                        if case['name'] == 'weak_metadata':
                            evidence.setdefault('explicit_body_fallback', []).append(dict(
                                domain=domain, order=ordering, **explicit_body_fallback(fixture)))
                        if fixture.fingerprint() != before:
                            raise AssertionError('Read-only comparisons changed fixture bytes')
                        # Dedicated forbidden-read probe verifies all metadata implementations.
                        with patch.object(target, method, side_effect=AssertionError('Unexpected metadata body read')):
                            fixture.metadata(); fixture.search(); fixture.preview()
                        if case['name'] == 'long_roadmap':
                            evidence['stale_checks'].append(dict(domain=domain, order=ordering, **stale_probe(fixture)))
    evidence['fixture_bytes_preserved'] = True
    evidence['all_fixtures_removed'] = all(not Path(path).exists() for path in evidence['fixtures'])
    if not evidence['all_fixtures_removed']: raise AssertionError('Owned fixture remains')
    evidence['seconds'] = round(time.monotonic()-start, 3)
    evidence['summary'] = {}
    for strategy in STRATEGIES:
        rows = [r for r in evidence['results'] if r['strategy'] == strategy]
        evidence['summary'][strategy] = dict(tasks=len(rows),
            discovery_complete=sum(r['discovery_complete'] for r in rows),
            verified_complete=sum(r['verified_complete'] for r in rows),
            false_candidates=sum(r['false_candidates'] for r in rows),
            body_read_attempts=sum(r['body_read_attempts'] for r in rows),
            mean_heuristic_tokens=round(sum(r['total_heuristic_tokens'] for r in rows)/len(rows), 1),
            mean_local_tokens=round(sum(r['total_local_tokens'] for r in rows)/len(rows), 1) if tokenizer else None)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(encode(dict(status='passed_offline', cases=len(evidence['results']), seconds=evidence['seconds'],
                      summary=evidence['summary'], all_fixtures_removed=evidence['all_fixtures_removed'])))
    return evidence


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args().output)
