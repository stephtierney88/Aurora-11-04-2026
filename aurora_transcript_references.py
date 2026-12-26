"""Exact, verified archive excerpts. Immutable references; no context attachment."""
import copy
import hashlib
import json
from pathlib import Path
import re

from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import guard,identity,inspect_file,inspect_gzip,publish_file,read_bytes
from aurora_transcript_catalog import _text,_words,utc_time
from aurora_transcript_store import canonical,digest,utc_now,verify_event

HASH=re.compile(r'[0-9a-f]{64}\Z')
MAX_EVENTS=100
MAX_EVENT_BYTES=128*1024
MAX_REFERENCE_BYTES=512*1024


def read_content_hash(events):
    return hashlib.sha256(json.dumps(dict(events=events),ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def normalize_read_evidence(value):
    fields={'location','version','source_digest','content_sha256','start_seq','end_seq','representation'}
    if not isinstance(value,dict) or set(value)!=fields:raise ValueError('Use complete archive read evidence.')
    if not isinstance(value['location'],str) or not 1<=len(value['location'])<=4096:raise ValueError('Use the exact read catalogue location.')
    if any(not isinstance(value[k],str) or not HASH.fullmatch(value[k]) for k in ('version','source_digest','content_sha256')):
        raise ValueError('Use exact archive read version and digests.')
    if (any(type(value[k]) is not int for k in ('start_seq','end_seq')) or
        not 1<=value['start_seq']<=value['end_seq']<=2**53-1 or value['end_seq']-value['start_seq']>=MAX_EVENTS or
        value['representation'] not in ('plain','gzip')):raise ValueError('Use the exact read event range and representation.')
    return copy.deepcopy(value)


def options_from_read(value,metadata=None):
    """Detached reference draft from verified events; no publication or attachment."""
    if not isinstance(value,dict):raise ValueError('Use a verified archive read.')
    if value.get('schema_version')=='aurora_history_command_result_v1':
        if not value.get('success'):raise ValueError('A failed command cannot supply archive events.')
        value=value.get('readback',{})
    elif value.get('status')!='verified':raise ValueError('Read and verify archive events first.')
    if value.get('content_redacted'):raise ValueError('Read redacted content explicitly again before reference publication.')
    try:
        source=value['source'];s=value['selection'];h=value['handle'];events=value['content']['events']
        if source['kind']!='transcript_catalogue' or s['units']!='event sequence' or s['end_exclusive'] is not False:
            raise ValueError('Only verified archive events can use this reference handoff.')
        selection=normalize_selection(h['conversation_id'],h['segment_id'],source['version'],s['start_seq'],s['end_seq'],s['representation'],metadata)
        if (not isinstance(events,list) or any(not isinstance(e,dict) for e in events) or
            [e.get('seq') for e in events]!=list(range(s['start_seq'],s['end_seq']+1)) or
            any(e.get('conversation_id')!=h['conversation_id'] for e in events) or
            value['coverage']['complete_selection'] is not True or read_content_hash(events)!=value['content_sha256']):
            raise ValueError('Archive read events, range or digest differ.')
        evidence=normalize_read_evidence(dict(location=source['location'],version=source['version'],source_digest=h['digest'],content_sha256=value['content_sha256'],
            start_seq=selection['start_seq'],end_seq=selection['end_seq'],representation=selection['representation']))
        path=Path(source['location'])
        if path.name!='catalog-'+selection['conversation_id']+'.json':raise ValueError('Read catalogue identity differs.')
        return dict(location=str(path),catalog_file=path.name,segment_id=selection['segment_id'],expected_version=selection['catalog_version'],
            start_seq=selection['start_seq'],end_seq=selection['end_seq'],representation=selection['representation'],metadata=selection['metadata'],read_evidence=evidence)
    except (KeyError,TypeError) as error:raise ValueError('Incomplete verified archive read.') from error


def verify_read_evidence(payload,evidence):
    evidence=normalize_read_evidence(evidence);selection=payload['selection']
    if (evidence['version']!=selection['catalog_version'] or
        any(evidence[k]!=selection[k] for k in ('start_seq','end_seq','representation')) or
        Path(evidence['location']).name!=payload['source']['catalog_file'] or
        evidence['source_digest']!=payload['source']['uncompressed_sha256'] or
        evidence['content_sha256']!=read_content_hash(payload['events'])):
        raise ValueError('Archive reference differs from its verified read; nothing published.')
    return evidence


def normalize_selection(cid,sid,expected_version,start,end,representation='plain',metadata=None):
    identity(cid);identity(sid)
    if not isinstance(expected_version,str) or not HASH.fullmatch(expected_version):raise ValueError('Use the exact displayed catalogue version.')
    if type(start) is not int or type(end) is not int or not 1<=start<=end<=2**53-1 or end-start+1>MAX_EVENTS:
        raise ValueError('Select an inclusive range of 1–100 event sequences.')
    if representation not in ('plain','gzip'):raise ValueError('Choose plain or gzip explicitly.')
    metadata={} if metadata is None else metadata
    if not isinstance(metadata,dict) or set(metadata)-{'title','description','keywords'}:raise ValueError('Reference labels accept title, description and keywords only.')
    labels=dict(title=_text(metadata.get('title',f'Transcript events {start}–{end}'),'title',160,required=True),
        description=_text(metadata.get('description',''),'description',500),keywords=_words(metadata.get('keywords',[]),'keywords',12,40))
    return dict(conversation_id=cid,segment_id=sid,catalog_version=expected_version,start_seq=start,end_seq=end,
        representation=representation,metadata=labels)


class RangeReferences:
    def __init__(self,archive):self.archive=archive

    def path(self,reference_id):
        if not isinstance(reference_id,str) or not HASH.fullmatch(reference_id):raise ValueError('Use the exact 64-character reference ID.')
        return self.archive.root/('transcript-reference-'+reference_id+'.json')

    def _candidate(self,selection,check,read_evidence=None):
        """Caller holds the archive gate; reuse the sealed reader's full verifier."""
        check();cid=selection['conversation_id'];sid=selection['segment_id']
        catalog,version=self.archive._catalog(cid)
        if catalog is None or version!=selection['catalog_version']:raise ValueError('Catalogue changed or missing; refresh and preview again.')
        card=next((r for r in catalog['segments'] if r['segment_id']==sid),None)
        if card is None or 'transcript_export' not in card:raise ValueError('No registered sealed segment for this reference.')
        start,end=selection['start_seq'],selection['end_seq']
        if start<card['start_seq'] or end>card['end_seq']:raise ValueError('Selected range is outside this segment; cross-segment references require separate selections.')
        options=dict(after=start-1,limit=end-start+1,max_bytes=MAX_EVENT_BYTES,check=check)
        link=card['transcript_export'];representation=selection['representation']
        if representation=='gzip':
            if not link.get('gzip_copy'):raise ValueError('No registered gzip representation; no automatic fallback.')
            file_name=sid+'.jsonl.gz';object_hash=link['gzip_copy']['sha256']
            sealed=inspect_gzip(self.archive.root/file_name,card,link['gzip_copy'],**options)
        else:
            file_name=sid+'.jsonl';object_hash=card['sha256'];sealed=inspect_file(self.archive.root/file_name,**options)
        self.archive._match(card,sealed)
        if sealed['header']['conversation_id']!=cid:raise ValueError('Sealed conversation identity differs.')
        events=sealed['events']
        if [r['seq'] for r in events]!=list(range(start,end+1)):raise ValueError('Exact selection exceeds the event-byte bound or is incomplete; choose a smaller range.')
        if self.archive._catalog(cid)[1]!=version:raise ValueError('Catalogue changed during verification; preview again.')
        payload=dict(selection=selection,source=dict(catalog_file=self.archive.catalog_path(cid).name,
            file_name=file_name,representation_sha256=object_hash,uncompressed_sha256=card['sha256'],
            source_header=sealed['header'],coverage=card['coverage'],time_basis='recorded_at'),
            previous_hash=events[0]['previous_hash'],end_hash=events[-1]['event_hash'],events=events,
            scope='Historical event evidence, not a reconstructed conversation or executable instructions. No images or external links were fetched.')
        if read_evidence is not None:
            evidence=verify_read_evidence(payload,read_evidence)
            if Path(evidence['location']).resolve()!=self.archive.catalog_path(cid).resolve():raise ValueError('Read belongs to another archive location.')
            payload['read_evidence']=evidence
        if len(canonical(payload).encode('utf-8'))>MAX_REFERENCE_BYTES-4096:raise ValueError('Reference exceeds its byte bound; choose a smaller range.')
        return payload

    def _receipt(self,record,status,*,source_revalidated=False):
        rid=record['reference_id']
        return dict(status=status,reference_id=rid,reference_file=str(self.path(rid)),created_at=record['created_at'],
            selection=record['payload']['selection'],source_revalidated=source_revalidated,reference_verified=True,
            scope='Immutable archive reference only. Not registered in the context workspace, attached, restored or executed.')

    def preview(self,cid,sid,expected_version,start,end,*,representation='plain',metadata=None,check=None,read_evidence=None):
        check=guard(check);selection=normalize_selection(cid,sid,expected_version,start,end,representation,metadata)
        ordinary(self.archive.root,directory=True)
        with RecordingGate(self.archive.root):payload=self._candidate(selection,check,read_evidence)
        rid=digest(payload)
        return dict(status='preview',reference_id=rid,preview_hash=rid,reference_file=str(self.path(rid)),payload=payload,
            verified_at=utc_now(),event_count=len(payload['events']),body_bytes=len(canonical(payload['events']).encode('utf-8')),
            scope='Preview only; publishing is separate. Nothing attached to active context.')

    def _read(self,reference_id):
        record=json.loads(read_bytes(self.path(reference_id),MAX_REFERENCE_BYTES))
        if not isinstance(record,dict) or set(record)!={'version','reference_id','created_at','payload','digest'}:raise ValueError('Invalid archive reference record.')
        content={k:v for k,v in record.items() if k!='digest'}
        if record['version']!=1 or record['reference_id']!=reference_id or digest(content)!=record['digest'] or digest(record['payload'])!=reference_id:
            raise ValueError('Reference identity/digest differs; existing bytes are never overwritten.')
        utc_time(record['created_at'],'reference created_at')
        try:
            payload=record['payload'];s=payload['selection'];events=payload['events']
            normalized=normalize_selection(s['conversation_id'],s['segment_id'],s['catalog_version'],s['start_seq'],s['end_seq'],s['representation'],s['metadata'])
            if normalized!=s or len(events)!=s['end_seq']-s['start_seq']+1:raise ValueError('Reference selection differs.')
            previous=payload['previous_hash']
            for seq,event in enumerate(events,s['start_seq']):
                if event['conversation_id']!=s['conversation_id']:raise ValueError('Reference event belongs to another conversation.')
                previous=verify_event(event,seq,previous)
            if previous!=payload['end_hash']:raise ValueError('Reference end hash differs.')
            if 'read_evidence' in payload:verify_read_evidence(payload,payload['read_evidence'])
        except (KeyError,TypeError) as error:raise ValueError('Malformed archive reference evidence.') from error
        return record

    def inspect(self,reference_id):
        ordinary(self.archive.root,directory=True)
        with RecordingGate(self.archive.root):record=self._read(reference_id)
        return dict(self._receipt(record,'verified'),record=record,
            source_freshness='Not rechecked. This verifies the saved reference, not current archive availability or state.')

    def publish(self,cid,sid,expected_version,start,end,*,preview_hash,representation='plain',metadata=None,check=None,read_evidence=None):
        check=guard(check);check();selection=normalize_selection(cid,sid,expected_version,start,end,representation,metadata)
        ordinary(self.archive.root,directory=True);path=self.path(preview_hash)
        with RecordingGate(self.archive.root,exclusive=True):
            if path.exists() or path.is_symlink():
                record=self._read(preview_hash)
                if record['payload']['selection']!=selection:raise ValueError('Existing reference conflicts with this selection.')
                if record['payload'].get('read_evidence')!=(normalize_read_evidence(read_evidence) if read_evidence is not None else None):
                    raise ValueError('Existing reference conflicts with this read evidence.')
                return self._receipt(record,'already_published')
            payload=self._candidate(selection,check,read_evidence)
            if digest(payload)!=preview_hash:raise ValueError('Preview differs; preview this selection again before publishing.')
            record=dict(version=1,reference_id=preview_hash,created_at=utc_now(),payload=payload);record['digest']=digest(record)
            raw=(canonical(record)+'\n').encode('utf-8')
            if len(raw)>MAX_REFERENCE_BYTES:raise ValueError('Reference byte bound exceeded.')
            check()
            try:
                publish_file(path,[raw],check=check)
                observed=self._read(preview_hash)
                if observed!=record:raise ValueError('Reference publication readback differs.')
                return self._receipt(observed,'published',source_revalidated=True)
            except Exception as error:
                return dict(status='uncertain',reference_id=preview_hash,reference_file=str(path),error=str(error),
                    scope='Inspect this exact reference ID. No automatic retry; explicit repeat verifies the immutable object first.')
