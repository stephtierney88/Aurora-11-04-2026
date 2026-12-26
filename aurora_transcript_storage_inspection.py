"""Explicit selected storage inspection; existing authorities verify, never repair/replay."""
from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import guard, identity
from aurora_transcript_metadata import MetadataEditor
from aurora_transcript_navigation_store import NavigationStore
from aurora_transcript_references import RangeReferences
from aurora_transcript_storage import _versions, _snapshot, _declarations, _card
from aurora_transcript_store import canonical

MAX_INSPECTION_BYTES = 128 * 1024


def _pick(value, keys):
    return {key:value[key] for key in keys if key in value}


def _counts(draft):
    return dict(chapters=len(draft['chapters']), collections=len(draft['collections']),
                ranges=sum(len(chapter['ranges']) for chapter in draft['chapters']))


def inspection_availability(card):
    """Shared non-I/O affordance; execution still revalidates exact versions and content."""
    if card.get('entry_type') != 'file':
        return dict(status='unavailable', reason='This entry is missing, unavailable or not an ordinary file.')
    if card.get('conversation_scope') == 'other_named_conversation':
        return dict(status='foreign_selection', reason='Select this entry with its own catalogue explicitly; no foreign content was read.')
    family = card.get('family')
    supported = family in ('catalogue','catalogue_edit','navigation_edit','navigation_head','navigation_revision','reference') or (
        family in ('segment_plain','segment_gzip') and card.get('catalogue_relation') == 'declared_by_selected_catalogue')
    return dict(status='supported' if supported else 'unsupported_inspection',
                reason='Verify explicitly through the existing authority.' if supported else card.get('next_step','No verifier for this entry; preserve it.'))


def _inspect(archive, cid, card, catalog, check):
    """Caller holds a shared gate; nested public readers share that same authority."""
    family = card['family']; handle = card['identity']
    available = inspection_availability(card)
    if available['status'] == 'unavailable':
        return dict(status='unavailable', authority=None, verification_scope='not_performed', event_bodies_read=False,
                    evidence=dict(entry_type=card['entry_type']), omitted_fields=[], publication_status='not_checked')
    if available['status'] == 'foreign_selection':
        return dict(status='foreign_selection', authority=None, verification_scope='not_performed', event_bodies_read=False,
                    evidence=dict(message='Select this entry with its own catalogue explicitly; no foreign content was read.'),
                    omitted_fields=[], publication_status='not_checked')
    publication = 'not_checked'; omitted = []; bodies = False
    if family == 'catalogue_edit':
        authority = 'MetadataEditor.status'; result = MetadataEditor(archive).status(cid, handle)
        evidence = dict(result); publication = result['status']; scope = 'Catalogue edit intent/receipt and current catalogue version.'
    elif family == 'navigation_edit':
        authority = 'NavigationStore.status'; result = NavigationStore(archive).status(cid, handle)
        evidence = dict(result); publication = result['status']; scope = 'Navigation edit/revision/receipt and current pointer evidence.'
    elif family == 'navigation_head':
        authority = 'NavigationStore.current'; result = NavigationStore(archive).current(cid)
        if result.get('status') != 'available' or result.get('draft') is None:
            raise ValueError('Selected navigation head disappeared; refresh inventory.')
        evidence = _pick(result, ('status','navigation_version','revision_id','edit_id','catalog_version','source_catalogue_matches','publication_status','scope'))
        evidence['draft_counts'] = _counts(result['draft']); omitted = ['draft']
        publication = result['publication_status']; scope = 'Current navigation metadata and receipt; no historical activation.'
    elif family == 'navigation_revision':
        authority = 'NavigationStore.revision'; result = NavigationStore(archive).revision(cid, handle); request = result['request']
        evidence = dict(status=result['status'],revision_id=result['revision_id'],
                        request=_pick(request,('conversation_id','catalog_version','parent_version','parent_revision_id')),
                        draft_counts=_counts(request['draft']))
        omitted = ['request.draft']; scope = 'Immutable revision schema/identity/digest only; publication receipt and reachability not checked.'
    elif family == 'reference':
        authority = 'RangeReferences.inspect'; result = RangeReferences(archive).inspect(handle)
        if result['selection']['conversation_id'] != cid: raise ValueError('Reference belongs to another conversation; no evidence admitted.')
        evidence = _pick(result, ('status','reference_id','created_at','selection','reference_verified','source_revalidated','source_freshness','scope'))
        evidence['event_count'] = len(result['record']['payload']['events'])
        omitted = ['record']; bodies = True; scope = 'Saved reference identity/digest and event chain. Original source freshness not checked.'
    elif family in ('segment_plain','segment_gzip') and card.get('catalogue_relation') == 'declared_by_selected_catalogue':
        authority = 'TranscriptArchive.read_segment'
        segment = next(row for row in catalog['segments'] if row['segment_id'] == handle)
        result = archive.read_segment(cid,handle,after=segment['end_seq'],limit=1,max_bytes=1,
                                      representation='gzip' if family=='segment_gzip' else 'plain',check=check)
        # Full bounded integrity verification, with selection after the range: no event bodies collected/returned.
        evidence = {key:value for key,value in result.items() if key not in ('events','next_after')}
        omitted = ['events']; bodies = True; scope = 'Registered sealed representation, complete bounded hash-chain/byte verification. Live source journal not opened.'
    elif family == 'catalogue':
        authority = 'TranscriptArchive._catalog'; evidence = _pick(catalog,('version','conversation_id','title','description','keywords','participants','project_id'))
        evidence['segment_count'] = len(catalog['segments']); omitted = ['segments']
        scope = 'Selected catalogue schema/identity and exact byte version only; linked file contents not checked.'
    else:
        return dict(status='unsupported_inspection',authority=None,verification_scope='not_performed',event_bodies_read=False,
                    evidence=dict(message=card['next_step']),omitted_fields=[],publication_status='not_checked')
    return dict(status='inspected',authority=authority,verification_scope=scope,event_bodies_read=bodies,
                evidence=evidence,omitted_fields=omitted,publication_status=publication)


def inspect_storage_entry(archive, cid, entry_name, *, expected_catalog, expected_inventory, check=None):
    """Inspect one fenced selection; no automatic content expansion, repair or state writes."""
    identity(cid); _versions(expected_catalog, expected_inventory)
    if expected_catalog is None or expected_inventory is None:
        raise ValueError('Selected inspection requires both exact catalogue and inventory versions.')
    if (not isinstance(entry_name,str) or not 1 <= len(entry_name) <= 255 or entry_name in ('.','..') or
            any(char in entry_name for char in ('/','\\',':','\0'))):
        raise ValueError('Use one exact inventory filename, not a path.')
    check = guard(check); check(); ordinary(archive.root,directory=True); ordinary(archive.root/'recording.guard')
    with RecordingGate(archive.root):
        catalog, version, records, inventory_version = _snapshot(archive,cid,expected_catalog,expected_inventory,check)
        names = {row['name']:row for row in records}; declared = _declarations(catalog)
        record = names.get(entry_name)
        if record is None and entry_name in declared:
            record = dict(name=entry_name,entry_type='missing',bytes=None,modified_at=None,modified_ns=None)
        if record is None: raise ValueError('Entry is not in this inventory or the selected catalogue declarations.')
        card = _card(record,names,declared,cid); check()
        result = _inspect(archive,cid,card,catalog,check); check()
        # Discard an otherwise valid read if an uncooperative writer changed observable source state.
        _snapshot(archive,cid,version,inventory_version,check)
        result.update(conversation_id=cid,entry=card,catalog_version=version,inventory_version=inventory_version,
                      recovery_allowed=False,event_bodies_returned=False,
                      scope='Explicit inspection only. Read completion is not publication success; inspect publication_status and evidence. '
                            'No replay, cleanup, receipt repair, orphan adoption, restoration or attachment. '
                            'Inventory versions cover names/stats, not content; each named authority retains its own integrity limits.')
        if len(canonical(result).encode('utf-8')) > MAX_INSPECTION_BYTES:
            raise ValueError('Selected inspection exceeds its 128 KiB output bound; no truncated evidence returned.')
    return result
