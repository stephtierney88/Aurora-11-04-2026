"""Optional source-bound summary-card candidates and pure offline previews.

No persistence, runtime mutation, model call, link traversal or request projection.
Read evidence is checked for internal consistency, never treated as authorization
or fresh source verification. Completed-turn publication is a separate future gate.
"""
from copy import deepcopy
import hashlib
import json
import re

from aurora_attachment_views import options_from_read as workspace_read_options
from aurora_transcript_references import options_from_read as archive_read_options
from aurora_transcript_catalog import utc_time

SCHEMA = 'aurora.summary-card.candidate.v1'
VIEWS = ('original', 'description', 'summary')
MAX_READ_BYTES = 256 * 1024
MAX_CARD_BYTES = 128 * 1024
HASH = re.compile(r'[0-9a-f]{64}\Z')


def _json(value, limit):
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (TypeError, ValueError, RecursionError, UnicodeError) as error:
        raise ValueError('Use finite, valid Unicode JSON data.') from error
    if len(encoded) > limit:
        raise ValueError(f'Document exceeds {limit} UTF-8 bytes; nothing was shortened.')
    return encoded


def _digest(value):
    return hashlib.sha256(_json(value, MAX_CARD_BYTES)).hexdigest()


def _fields(value, allowed, required=()):
    if not isinstance(value, dict) or set(value)-set(allowed) or not set(required)<=set(value):
        raise ValueError('Missing or unsupported card fields.')


def _text(value, name, maximum, *, empty=False):
    if not isinstance(value, str) or len(value)>maximum or (not empty and not value.strip()):
        raise ValueError(f'{name} requires text up to {maximum} characters.')
    # Preserve exact supplied text, including deliberately empty fields.
    return value


def _integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum<=value<=maximum:
        raise ValueError(f'{name} requires an integer in {minimum}..{maximum}.')
    return value


def _rows(value, name, maximum):
    if not isinstance(value, list) or len(value)>maximum:
        raise ValueError(f'{name} requires a list of at most {maximum} entries.')
    return value


def source_from_read(read):
    """Detach exact existing read identity; neither read files nor assert freshness."""
    _json(read, MAX_READ_BYTES)
    if not isinstance(read, dict) or read.get('schema')!='aurora_selective_read_v1':
        raise ValueError('Use an exact selective-read result, not an arbitrary message or path.')
    try:
        kind = read['source']['kind']
        if kind == 'context_workspace':
            options = workspace_read_options(read)
            _fields(read['content'], ('text',), ('text',))
            handle = dict(source_id=options['source_id'], uri='aurora-context://'+options['source_id'])
            count = options['length']
            before = options['offset']
        elif kind == 'transcript_catalogue':
            options = archive_read_options(read)
            _fields(read['content'], ('events',), ('events',))
            handle = {key:read['handle'][key] for key in ('conversation_id', 'segment_id')}
            count = options['end_seq']-options['start_seq']+1
            first = _integer(read['handle']['start_seq'], 'segment start', 1, 2**53-1)
            last = _integer(read['handle']['end_seq'], 'segment end', first, 2**53-1)
            before = options['start_seq']-first
        else:
            raise ValueError('Unsupported summary-card source kind.')
        coverage = read['coverage']
        numbers = {key:_integer(coverage[key], key, 0, 2**53-1)
                   for key in ('total', 'returned', 'omitted_before', 'omitted_after')}
        complete = numbers['omitted_before']==numbers['omitted_after']==0
        if (numbers['returned']!=count or numbers['omitted_before']!=before or
                (kind=='transcript_catalogue' and numbers['total']!=last-first+1) or
                numbers['total']!=sum(numbers[k] for k in
                ('returned', 'omitted_before', 'omitted_after')) or
                coverage['complete_source'] is not complete or coverage['complete_selection'] is not True):
            raise ValueError('Read coverage does not match the exact selected range.')
        # Existing handoff validators own source/version/range/content identity.
        return dict(kind=kind, handle=handle, read_evidence=options['read_evidence'],
                    coverage=dict(numbers, complete_source=complete, complete_selection=True),
                    history_coverage='unknown', source_revalidated=False)
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError('Incomplete selective-read evidence.') from error


def _reference(value):
    _fields(value, ('uri', 'revision', 'availability'), ('uri', 'revision', 'availability'))
    uri = _text(value['uri'], 'reference URI or path', 4096)
    revision = value['revision']
    if revision is not None and (not isinstance(revision, str) or not HASH.fullmatch(revision)):
        raise ValueError('Reference revision must be an exact SHA-256 or null for unknown.')
    if value['availability'] not in ('unknown', 'missing', 'recorded'):
        raise ValueError('Reference availability is unknown, missing or recorded; never current/verified here.')
    return dict(uri=uri, revision=revision, availability=value['availability'])


def _metadata(value):
    allowed = ('description', 'summary', 'preferred_view', 'author', 'created_at', 'files', 'sections')
    _fields(value, allowed, ('author', 'created_at'))
    author = value['author']
    _fields(author, ('kind', 'name', 'model'), ('kind', 'name'))
    if author['kind'] not in ('human', 'working_model', 'separate_model'):
        raise ValueError('Choose explicit card authorship; it is a declaration, not provider proof.')
    result = dict(author=dict(kind=author['kind'], name=_text(author['name'], 'author name', 200)),
                  created_at=utc_time(value['created_at'], 'created_at').isoformat(),
                  preferred_view=value.get('preferred_view', 'original'))
    if result['preferred_view'] not in VIEWS:
        raise ValueError('Unsupported preferred view; use original, description or summary.')
    if 'model' in author:
        result['author']['model'] = _text(author['model'], 'declared model', 200)
    for key, maximum in (('description', 1000), ('summary', 16000)):
        if key in value:
            result[key] = _text(value[key], key, maximum, empty=True)
    result['files'] = []
    for item in _rows(value.get('files', []), 'files', 24):
        _fields(item, ('label', 'roles', 'reference', 'evidence', 'receipt'),
                ('label', 'roles', 'reference', 'evidence'))
        roles = _rows(item['roles'], 'file roles', 4)
        if not roles or any(role not in ('read', 'created', 'changed', 'referenced') for role in roles) or len(set(roles))!=len(roles):
            raise ValueError('Use unique read/created/changed/referenced roles.')
        evidence = item['evidence']
        if evidence not in ('claimed', 'receipt_linked') or ('receipt' in item)!=(evidence=='receipt_linked'):
            raise ValueError('Receipt-linked claims require a receipt pointer; linked is not verified.')
        row = dict(label=_text(item['label'], 'file label', 240), roles=list(roles),
                   reference=_reference(item['reference']), evidence=evidence)
        if 'receipt' in item:
            row['receipt'] = _reference(item['receipt'])
        result['files'].append(row)
    result['sections'] = []
    ids = set()
    for item in _rows(value.get('sections', []), 'sections', 16):
        _fields(item, ('id', 'label', 'description', 'reference'), ('id', 'label', 'reference'))
        identity = _text(item['id'], 'section ID', 80)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]*', identity) or identity in ids:
            raise ValueError('Section IDs must be unique stable identifiers.')
        ids.add(identity)
        row = dict(id=identity, label=_text(item['label'], 'section label', 240),
                   reference=_reference(item['reference']))
        if 'description' in item:
            row['description'] = _text(item['description'], 'section description', 1000, empty=True)
        result['sections'].append(row)
    _json(result, MAX_CARD_BYTES)
    return result


def build_summary_card(read, metadata):
    """Build a deterministic detached candidate, not a published completed-turn record."""
    _json(metadata, MAX_CARD_BYTES)
    body = dict(schema=SCHEMA, source=source_from_read(read), metadata=_metadata(metadata),
                stage='candidate', turn_completion='not_verified', request_projection='unchanged',
                authorship_evidence='declared', external_targets_opened=0)
    result = dict(body, revision=_digest(body))
    _json(result, MAX_CARD_BYTES)
    return result


def preview_summary_card(card, read, *, view=None, max_characters=2400,
                         max_original_bytes=8192, link_offset=0, max_links=12):
    """Bounded presentation only; preserve preferred view, originals and model input.

    Supplied read evidence must match exactly. Callers must freshly re-read through
    the source authority before future publication/inclusion; this pure preview
    cannot establish current availability, completion or summary faithfulness.
    """
    _json(card, MAX_CARD_BYTES)
    if not isinstance(card, dict):
        raise ValueError('Use a summary-card candidate.')
    rebuilt = build_summary_card(read, card.get('metadata'))
    if _json(card, MAX_CARD_BYTES) != _json(rebuilt, MAX_CARD_BYTES):
        raise ValueError('Card or source revision changed; rebuild the candidate from the exact read.')
    _integer(max_characters, 'max_characters', 1, 32768)
    _integer(max_original_bytes, 'max_original_bytes', 1, 128*1024)
    _integer(link_offset, 'link_offset', 0, 64)
    _integer(max_links, 'max_links', 1, 64)
    metadata = rebuilt['metadata']
    requested = metadata['preferred_view'] if view is None else view
    if requested not in VIEWS:
        raise ValueError('Unsupported preview view; use original, description or summary.')
    effective = requested
    field_state = 'not_requested'
    notices = []
    if requested != 'original':
        field_state = 'missing' if requested not in metadata else ('empty' if metadata[requested]=='' else 'present')
        if field_state == 'missing':
            effective = 'original'
            notices.append(f'{requested} is absent; displaying the original selection when its preview budget permits.')
    narrative = None
    content = None
    if effective != 'original':
        text = metadata[effective]
        narrative = dict(field=effective, text=text[:max_characters], characters_total=len(text),
                         characters_returned=min(len(text), max_characters), shortened=len(text)>max_characters)
        if narrative['shortened']:
            notices.append('Narrative shortened for preview only; saved candidate text is unchanged.')
    else:
        original_bytes = len(_json(read['content'], MAX_READ_BYTES))
        if original_bytes <= max_original_bytes:
            content = deepcopy(read['content'])
        else:
            notices.append('Original selection exceeds preview budget; inspect a narrower range or raise the explicit limit. No partial original is labeled full.')
    links = []
    if effective == 'description' and 'summary' in metadata:
        links.append(dict(kind='field', field='summary', card_revision=rebuilt['revision']))
    links.append(dict(kind='original', source=deepcopy(rebuilt['source'])))
    links.extend(dict(kind='section', **deepcopy(row)) for row in metadata['sections'])
    links.extend(dict(kind='file', **deepcopy(row)) for row in metadata['files'])
    if link_offset > len(links):
        raise ValueError('Link offset exceeds this exact card; no silent pagination reset.')
    end = min(link_offset+max_links, len(links))
    result = dict(schema='aurora.summary-card.preview.v1', status='preview', card_revision=rebuilt['revision'],
                requested_view=requested, effective_view=effective, field_state=field_state,
                narrative=narrative, original_content=content, links=links[link_offset:end],
                links_total=len(links), links_omitted_before=link_offset, links_omitted_after=len(links)-end,
                next_link_offset=end if end<len(links) else None, notices=notices,
                source=deepcopy(rebuilt['source']), author=deepcopy(metadata['author']),
                created_at=metadata['created_at'], request_projection='unchanged',
                actual_inclusion=False, external_targets_opened=0, source_revalidated=False,
                turn_completion='not_verified', summary_quality='not_verified')
    _json(result, MAX_READ_BYTES)
    return result
