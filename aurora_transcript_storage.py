"""Bounded archive storage inventory; names/presence are evidence, never recovery permission."""
from collections import Counter
from datetime import datetime, timezone
import os
import re
import stat

from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import guard, identity
from aurora_transcript_store import digest

MAX_ENTRIES = 4096
MAX_ROWS = MAX_ENTRIES + 8192  # selected catalogue may declare 4096 plain/gzip pairs
FAMILIES = ('all', 'staging', 'catalogue', 'catalogue_edit', 'navigation_edit', 'navigation_head',
            'navigation_revision', 'segment_plain', 'segment_gzip', 'reference', 'guard', 'unrecognized')
HASH = re.compile(r'[0-9a-f]{64}\Z')
PATTERNS = (
    ('staging', re.compile(r'\.([0-9a-f]{32})\.pending\Z')),
    ('catalogue_edit', re.compile(r'catalog-edit-([0-9a-f]{32})\.(intent|receipt)\.json\Z')),
    ('navigation_edit', re.compile(r'navigation-edit-([0-9a-f]{32})\.(intent|receipt)\.json\Z')),
    ('navigation_head', re.compile(r'navigation-head-([a-zA-Z0-9_-]{1,80})\.json\Z')),
    ('navigation_revision', re.compile(r'navigation-revision-([0-9a-f]{64})\.json\Z')),
    ('reference', re.compile(r'transcript-reference-([0-9a-f]{64})\.json\Z')),
    ('catalogue', re.compile(r'catalog-([a-zA-Z0-9_-]{1,80})\.json\Z')),
    ('segment_plain', re.compile(r'(segment-[0-9a-f]{48})\.jsonl\Z')),
    ('segment_gzip', re.compile(r'(segment-[0-9a-f]{48})\.jsonl\.gz\Z')),
)


def classify_name(name):
    """Filename conventions only. Never read or infer an operation's outcome."""
    if name == 'recording.guard': return dict(family='guard', identity=None, record_kind=None)
    for family, pattern in PATTERNS:
        match = pattern.fullmatch(name)
        if match:
            return dict(family=family, identity=match[1], record_kind=match[2] if family.endswith('_edit') else None)
    return dict(family='unrecognized', identity=None, record_kind=None)


def entry_metadata(entry):
    """lstat only; symlinks/reparse points and directories are never followed."""
    try:
        info = entry.stat(follow_symlinks=False)
    except OSError as error:
        return dict(name=entry.name, entry_type='unavailable', bytes=None, modified_at=None,
                    modified_ns=None, error_type=type(error).__name__)
    unsafe = stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)
    kind = 'unsafe_link' if unsafe else 'file' if stat.S_ISREG(info.st_mode) else 'directory' if stat.S_ISDIR(info.st_mode) else 'special'
    try: timestamp = datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat().replace('+00:00', 'Z')
    except (ValueError, OverflowError, OSError): timestamp = None
    return dict(name=entry.name, entry_type=kind, bytes=info.st_size, modified_at=timestamp, modified_ns=info.st_mtime_ns)


def _scan(root, check):
    records = []
    with os.scandir(root) as entries:
        for index, entry in enumerate(entries):
            check()
            if index >= MAX_ENTRIES:
                raise ValueError('Storage inventory exceeds 4096 directory entries; no partial absence/orphan conclusions are returned.')
            records.append(entry_metadata(entry))
    return sorted(records, key=lambda row: row['name'])


def _declarations(catalog):
    """Locators fixed by the archive protocol, not arbitrary paths from metadata."""
    result = {}
    for segment in catalog['segments']:
        if not segment.get('transcript_export'): continue
        sid = segment['segment_id']
        result[sid+'.jsonl'] = dict(segment_id=sid, representation='plain')
        if segment['transcript_export'].get('gzip_copy'):
            result[sid+'.jsonl.gz'] = dict(segment_id=sid, representation='gzip')
    return result


def _card(record, names, declared, cid):
    card = dict(record, **classify_name(record['name']), content_verified=False, attention=[])
    family = card['family']; name = card['name']
    card['conversation_scope'] = 'selected' if family in ('catalogue', 'navigation_head') and card['identity'] == cid else (
        'other_named_conversation' if family in ('catalogue', 'navigation_head') else
        'declared_by_selected_catalogue' if name in declared else 'unknown_without_content_inspection')
    if card['entry_type'] != 'file' and card['entry_type'] != 'directory': card['attention'].append(card['entry_type'])
    if card['entry_type'] == 'directory' and (family != 'unrecognized' or name in declared):
        card['attention'].append('directory_instead_of_file')
    if family == 'staging':
        card['attention'].append('staging_candidate')
        card['next_step'] = 'Retain. Owner, target and completion are unknown; neither age nor filename authorizes deletion.'
    elif family.endswith('_edit'):
        partner_kind = 'receipt' if card['record_kind'] == 'intent' else 'intent'
        partner = name.replace('.'+card['record_kind']+'.json', '.'+partner_kind+'.json')
        card['counterpart'] = dict(name=partner, presence=names[partner]['entry_type'] if partner in names else 'not_present_at_inventory')
        if partner not in names: card['attention'].append(partner_kind+'_not_present')
        elif names[partner]['entry_type'] != 'file': card['attention'].append('counterpart_unusable')
        card['next_step'] = 'Inspect the exact edit ID with the existing metadata/navigation status service and explicit conversation. Presence is not a verified receipt.'
    elif family in ('segment_plain', 'segment_gzip') or name in declared:
        card['catalogue_relation'] = 'declared_by_selected_catalogue' if name in declared else 'not_in_selected_catalogue'
        if name not in declared: card['attention'].append('not_in_selected_catalogue')
        card['next_step'] = ('Use an explicit verified segment read; catalogue membership does not verify bytes.' if name in declared else
                             'May belong to another catalogue or be unlinked. Verify ownership/source before any separate adoption; do not delete.')
    elif family == 'navigation_revision':
        card['next_step'] = 'Inspect this exact revision ID. Reachability is not checked; this may be retained history, not an orphan.'
    elif family == 'reference':
        card['next_step'] = 'Inspect this exact reference ID separately. No reference body or original source has been read here.'
    else:
        card['next_step'] = 'Metadata inventory only; preserve this entry. No cleanup or activation is offered.'
    card['publication_status'] = 'not_checked'
    return card


def _versions(expected_catalog, expected_inventory):
    for version in (expected_catalog, expected_inventory):
        if version is not None and (not isinstance(version, str) or not HASH.fullmatch(version)):
            raise ValueError('Expected versions must be exact lowercase SHA-256 strings.')


def _snapshot(archive, cid, expected_catalog, expected_inventory, check):
    """Caller holds the archive gate. Shared snapshot/fence for inventory and inspection."""
    catalog, catalog_version = archive._catalog(cid); check()
    if catalog is None: raise ValueError('Selected catalogue is missing.')
    if expected_catalog is not None and catalog_version != expected_catalog:
        raise ValueError('Catalogue changed; restart inventory explicitly.')
    records = _scan(archive.root, check)
    inventory_version = digest(dict(catalog_version=catalog_version, entries=records))
    if expected_inventory is not None and inventory_version != expected_inventory:
        raise ValueError('Storage inventory changed; restart at the first page.')
    if archive._catalog(cid)[1] != catalog_version:
        raise ValueError('Catalogue changed during inventory; no results admitted.')
    return catalog, catalog_version, records, inventory_version


def storage_inventory(archive, cid, *, expected_catalog=None, expected_inventory=None,
                      family='all', attention_only=False, offset=0, limit=25, check=None):
    """Explicit, nonrecursive metadata scan; bounded pages with a stat-manifest fence."""
    identity(cid); check = guard(check); check()
    if family not in FAMILIES: raise ValueError('Unsupported storage family.')
    if type(attention_only) is not bool: raise ValueError('attention_only must be Boolean.')
    if type(offset) is not int or not 0 <= offset <= MAX_ROWS: raise ValueError('Invalid storage offset.')
    if type(limit) is not int or not 1 <= limit <= 100: raise ValueError('Storage page limit must be 1..100.')
    _versions(expected_catalog, expected_inventory)
    if offset and expected_inventory is None:
        raise ValueError('Later inventory pages require expected_inventory_version from the first page.')
    ordinary(archive.root, directory=True)
    # Existing archives have this permanent gate. Inspection never creates a new archive/gate.
    ordinary(archive.root/'recording.guard')
    with RecordingGate(archive.root):
        catalog, catalog_version, records, inventory_version = _snapshot(archive, cid, expected_catalog, expected_inventory, check)
        names = {row['name']: row for row in records}; declared = _declarations(catalog)
        rows = [_card(row, names, declared, cid) for row in records]
        for name, declaration in declared.items():
            check()
            if name not in names:
                row = _card(dict(name=name, entry_type='missing', bytes=None, modified_at=None, modified_ns=None), names, declared, cid)
                row['declared_locator'] = declaration
                row['next_step'] = 'Declared file not present at inventory time. Inspect source/export evidence; no automatic reconstruction or replay.'
                rows.append(row)
        counts = dict(Counter(row['family'] for row in rows))
        attention_count = sum(bool(row['attention']) for row in rows)
        selected = [row for row in rows if (family == 'all' or row['family'] == family) and (not attention_only or row['attention'])]
        selected.sort(key=lambda row: row['name']); page = selected[offset:offset+limit]; check()
    return dict(status='inventory', conversation_id=cid, catalog_version=catalog_version, inventory_version=inventory_version,
                entries_scanned=len(records), directory_enumeration_complete=True, families=counts, attention_count=attention_count,
                hits=page, total=len(selected), next_offset=offset+len(page) if offset+len(page)<len(selected) else None,
                offset=offset, limit=limit, metadata_only=True, content_verified=False, recovery_allowed=False,
                scope='Nonrecursive directory names/lstat plus one selected catalogue. No bodies, intents or receipts read; publication outcomes remain unverified. '
                      'Other conversations may share this folder. The stat-manifest version is not a content hash. Shared gate coordinates cooperating writers only. '
                      'No cleanup, replay, restoration, attachment or automatic orphan adoption.')
