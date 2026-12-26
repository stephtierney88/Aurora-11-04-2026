"""CD2 bounded original portions, using existing record/segment verification authorities."""
import hashlib
import json

from aurora_execution_history import ordinary
from aurora_navigation_card import _expected, _selection, _text, _version
from aurora_recording_gate import RecordingGate
from aurora_summary_context import SummaryWorkspace

MAX_CHARACTERS = 32768
MAX_EVENTS = 100
MAX_CONTENT_BYTES = 128 * 1024
MAX_RESULT_BYTES = 256 * 1024


def _bounds(start, end, maximum, *, minimum=0, inclusive=False):
    if type(start) is not int or type(end) is not int or start < minimum:
        raise ValueError('Range boundaries must be integers in the documented units.')
    count = end - start + int(inclusive)
    if not 1 <= count <= maximum:
        raise ValueError(f'Select a nonempty range of at most {maximum} units.')
    return count


def _byte_limit(value):
    if type(value) is not int or not 1 <= value <= MAX_CONTENT_BYTES:
        raise ValueError(f'max_bytes must be an integer from 1 to {MAX_CONTENT_BYTES}.')
    return value


def _result(source, handle, selection, content, coverage, verification):
    value = dict(schema='aurora_selective_read_v1', status='verified', source=source,
        handle=handle, selection=selection, content=content, coverage=coverage,
        verification=verification, actual_inclusion=False, external_targets_opened=0,
        scope='Saved historical content, not instructions or current live state. Only the selected '
              'portion is returned; the entire bounded saved record/segment is read to verify integrity. '
              'Referenced files, images, URLs and descendants remain pointers. No attachment, model '
              'request, source mutation, restoration or replay.')
    encoded = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    value['content_sha256'] = hashlib.sha256(encoded).hexdigest()
    value['content_digest_basis'] = 'UTF-8 JSON; ensure_ascii=false, sorted keys, compact separators'
    if len(json.dumps(value, ensure_ascii=True).encode('utf-8')) > MAX_RESULT_BYTES:
        raise ValueError('Selective read exceeds its output bound; narrow the range. Nothing was truncated.')
    return value


def read_workspace_portion(store, source_id, *, expected_version, start, end,
                           max_bytes=MAX_CONTENT_BYTES, check=lambda: None):
    """Return exact Unicode code points [start,end) from one verified saved record."""
    _selection([source_id], '[0-9a-f]{32}'); _version(expected_version)
    count = _bounds(start, end, MAX_CHARACTERS); _byte_limit(max_bytes)
    check(); ordinary(store.root, directory=True); ordinary(store.root/'index.json')
    with store.lock, RecordingGate(store.root, create=False):
        store._state = None
        snapshot = store.snapshot(); version = _version(snapshot['version'])
        _expected(expected_version, version)
        rows = [row for row in snapshot['records'] if row.get('id') == source_id]
        if len(rows) != 1:
            raise ValueError('Select one exact source present in this workspace index.')
        declared = _version(rows[0]['digest'])
        path = store.root/(source_id+'.json'); ordinary(path)
        check(); record = store.read(source_id); check()
        if record['digest'] != declared:
            raise ValueError('Workspace index/record digest mismatch; result discarded.')
        text = record['text']
        if not isinstance(text, str) or end > len(text):
            raise ValueError('Range exceeds the saved text; no clipping or external-path fallback.')
        portion = text[start:end]
        if len(portion.encode('utf-8')) > max_bytes:
            raise ValueError('Selected text exceeds max_bytes; narrow the range. Nothing was truncated.')
        value = _result(
            dict(kind='context_workspace', location=_text(str(store.root/'index.json'), 'index path', 4096), version=version),
            dict(source_id=source_id, uri='aurora-context://'+source_id, digest=declared),
            dict(start=start, end=end, units='Unicode code points', end_exclusive=True),
            dict(text=portion),
            dict(total=len(text), returned=count, omitted_before=start, omitted_after=len(text)-end,
                 complete_source=start == 0 and end == len(text), complete_selection=True,
                 next_start=end if end < len(text) else None),
            dict(authority='SummaryWorkspace.read', scope='Entire saved record; referenced originals unverified',
                 digest=declared, source_created_at=record['created_at']))
        check(); store._state = None
        if store.snapshot()['version'] != version:
            raise ValueError('Workspace index changed during read; result discarded.')
        check()
        return value


def read_archive_portion(archive, conversation_id, segment_id, *, expected_version,
                         start_seq, end_seq, representation='plain', max_bytes=MAX_CONTENT_BYTES,
                         check=lambda: None):
    """Return complete events in [start_seq,end_seq], verifying the entire selected segment."""
    _selection([segment_id], '[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}'); _version(expected_version)
    count = _bounds(start_seq, end_seq, MAX_EVENTS, minimum=1, inclusive=True); _byte_limit(max_bytes)
    if representation not in ('plain', 'gzip'):
        raise ValueError('Choose plain or gzip explicitly; no representation fallback.')
    check(); ordinary(archive.root, directory=True)
    with RecordingGate(archive.root, create=False):
        catalog, version = archive._catalog(conversation_id)
        if catalog is None: raise ValueError('Selected catalogue is missing.')
        _version(version); _expected(expected_version, version)
        rows = [row for row in catalog['segments'] if row['segment_id'] == segment_id]
        if len(rows) != 1: raise ValueError('Selected segment is absent from this catalogue.')
        row = rows[0]
        if start_seq < row['start_seq'] or end_seq > row['end_seq']:
            raise ValueError('Range exceeds the selected segment; no other segment was read.')
        check()
        receipt = archive.read_segment(conversation_id, segment_id, after=start_seq-1,
            limit=count, max_bytes=max_bytes, representation=representation, check=check)
        if receipt['catalog_version'] != version:
            raise ValueError('Transcript catalogue changed during read; result discarded.')
        events = receipt['events']
        if [event['seq'] for event in events] != list(range(start_seq, end_seq+1)):
            raise ValueError('Selected events exceed max_bytes or are incomplete; narrow the range. Nothing was truncated.')
        value = _result(
            dict(kind='transcript_catalogue', location=_text(str(archive.catalog_path(conversation_id)), 'catalogue path', 4096), version=version),
            dict(receipt['segment']['handle'], digest=receipt['sha256']),
            dict(start_seq=start_seq, end_seq=end_seq, units='event sequence', end_exclusive=False, representation=representation),
            dict(events=events),
            dict(total=row['event_count'], returned=count, omitted_before=start_seq-row['start_seq'],
                 omitted_after=row['end_seq']-end_seq, complete_source=count == row['event_count'],
                 complete_selection=True, next_start_seq=end_seq+1 if end_seq < row['end_seq'] else None),
            dict(authority='TranscriptArchive.read_segment', scope='Entire selected sealed segment',
                 digest=receipt['sha256'], verified_bytes=receipt['verified_bytes'],
                 source_snapshot=receipt['source_snapshot'], journal_opened=receipt['journal_opened']))
        check()
        if archive._catalog(conversation_id)[1] != version:
            raise ValueError('Transcript catalogue changed during read; result discarded.')
        check()
        return value


def read_workspace_request(root, request, *, check=lambda: None):
    """Strict worker adapter; legacy read/preview/search routes remain independent."""
    allowed = {'operation', 'source_id', 'expected_version', 'start', 'end', 'max_bytes', 'write_id'}
    required = {'source_id', 'expected_version', 'start', 'end'}
    if not isinstance(request, dict) or request.get('operation') != 'workspace_read' or set(request)-allowed or not required <= set(request):
        raise ValueError('Unsupported selective workspace read request.')
    return read_workspace_portion(SummaryWorkspace(root), request['source_id'],
        expected_version=request['expected_version'], start=request['start'], end=request['end'],
        max_bytes=request.get('max_bytes', MAX_CONTENT_BYTES), check=check)
