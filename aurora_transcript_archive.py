"""Explicit verified journal copies and atomic catalogue links; never retire/replay."""
import hashlib
import io
import zlib
import json
import os
from pathlib import Path
import time
import uuid

from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_transcript_catalog import normalize_catalog, segment_card, utc_time
from aurora_transcript_store import TranscriptStore, ID, MAX_EVENT_BYTES, canonical, digest, utc_now, verify_event

FORMAT='aurora_transcript_jsonl_v1'
MAX_BYTES=32*1024*1024
MAX_EVENTS=4000
MAX_CATALOG_BYTES=8*1024*1024
MAX_PREFIX_EVENTS=100000
EVENT_FIELDS={'conversation_id','seq','event_id','kind','operation_id','recorded_at','payload','payload_hash','previous_hash','event_hash'}
HEADER_FIELDS={'format','conversation_id','segment_id','start_seq','end_seq','event_count','previous_hash','end_hash',
    'source_head_seq','source_head_hash','sealed_at','time_start','time_end','time_basis','unresolved_intents_at_end',
    'external_outcomes','history_gaps_in_prefix','coverage','verification_scope'}
CATALOG_METADATA={'title','description','keywords','participants','project_id'}
SEGMENT_METADATA={'segment_title','segment_description','segment_keywords','segment_participants'}


def guard(check=None):
    deadline=time.monotonic()+30
    def verify():
        if check:check()
        if time.monotonic()>deadline:raise TimeoutError('Transcript archive operation exceeded 30 seconds.')
    return verify


def identity(value):
    if not isinstance(value,str) or not ID.fullmatch(value):raise ValueError('Invalid transcript identity.')
    return value


def segment_id(header):
    fields=('conversation_id','start_seq','end_seq','previous_hash','end_hash')
    return 'segment-'+digest(dict(format=FORMAT,**{k:header[k] for k in fields}))[:48]


def source_range(store,cid,start,end=None,*,check=None):
    """Freeze a range and verify its entire source prefix, with explicit bounds."""
    identity(cid);check=guard(check)
    if type(start) is not int or start<1:raise ValueError('start must be a positive sequence.')
    if end is not None and (type(end) is not int or end<start):raise ValueError('Invalid end sequence.')
    with store.connection() as db:
        db.execute('BEGIN')
        head=db.execute('SELECT seq,event_hash FROM events WHERE conversation_id=? ORDER BY seq DESC LIMIT 1',(cid,)).fetchone()
        if not head:raise ValueError('Recording boundary has no events.')
        end=head['seq'] if end is None else end
        if not start<=end<=head['seq']:raise ValueError('Range is outside the frozen source journal.')
        if end>MAX_PREFIX_EVENTS or end-start+1>MAX_EVENTS:raise ValueError('Export exceeds prefix/range event bound.')
        previous='';count=0;lines=[];used=0;pending=set();selected_intents=set();external=0;gaps=0;times=[];anchor=''
        for raw in db.execute('SELECT * FROM events WHERE conversation_id=? AND seq<=? ORDER BY seq',(cid,end)):
            check();event=dict(raw)
            if len(event['payload'].encode('utf-8'))>MAX_EVENT_BYTES:raise ValueError('Source event exceeds byte bound.')
            event['payload']=json.loads(event['payload'])
            previous=verify_event(event,count+1,previous);count+=1
            kind=event['kind'];op=event['operation_id']
            if kind=='mutation_intent':pending.add(op)
            elif kind in ('mutation_applied','mutation_aborted'):pending.discard(op)
            if kind=='baseline' and event['payload'].get('reason')=='unobserved_history_change':gaps+=1
            if event['seq']<start:continue
            if event['seq']==start:anchor=event['previous_hash']
            if kind=='mutation_intent':selected_intents.add(op)
            elif kind in ('mutation_applied','mutation_aborted') and op not in selected_intents:external+=1
            times.append(utc_time(event['recorded_at']))
            line=(canonical(event)+'\n').encode('utf-8');used+=len(line)
            if used>MAX_BYTES-8192:raise ValueError('Export exceeds 32 MiB; choose a smaller range. No truncation.')
            lines.append(line)
        if count!=end or len(lines)!=end-start+1:raise ValueError('Source range contains sequence gaps.')
        sealed=utc_now()
        if utc_time(sealed)<max(times):raise ValueError('Clock anomaly: seal time precedes recorded event time.')
        header=dict(format=FORMAT,conversation_id=cid,start_seq=start,end_seq=end,event_count=len(lines),
            previous_hash=anchor,end_hash=previous,source_head_seq=head['seq'],source_head_hash=head['event_hash'],
            sealed_at=sealed,time_start=min(times).isoformat(),time_end=max(times).isoformat(),time_basis='recorded_at',
            unresolved_intents_at_end=len(pending),external_outcomes=external,history_gaps_in_prefix=gaps,coverage='partial',
            verification_scope='Source prefix through end verified; later head observed only. Retained baseline/off periods remain partial; no replay.')
        header['segment_id']=segment_id(header)
        return header,lines


def read_bytes(path,bound):
    before=ordinary(path)
    if before.st_size>bound:raise ValueError('Archive metadata exceeds byte bound.')
    with path.open('rb') as source:
        opened=os.fstat(source.fileno())
        if (opened.st_dev,opened.st_ino)!=(before.st_dev,before.st_ino):raise ValueError('Archive path changed while opening.')
        raw=source.read(bound+1)
        final=os.fstat(source.fileno())
        if (final.st_size,final.st_mtime_ns)!=(before.st_size,before.st_mtime_ns):raise ValueError('Archive file changed during read.')
    if len(raw)>bound:raise ValueError('Archive metadata exceeds byte bound.')
    return raw


def validate_header(header):
    if not isinstance(header,dict) or set(header)!=HEADER_FIELDS or header['format']!=FORMAT:raise ValueError('Unsupported transcript export header.')
    identity(header['conversation_id']);identity(header['segment_id'])
    for key in ('start_seq','end_seq','event_count'):
        if type(header[key]) is not int or not 1<=header[key]<=MAX_PREFIX_EVENTS:raise ValueError('Invalid export sequence.')
    if type(header['source_head_seq']) is not int or not 1<=header['source_head_seq']<=2**53-1:raise ValueError('Invalid observed source head.')
    if header['event_count']!=header['end_seq']-header['start_seq']+1 or header['event_count']>MAX_EVENTS or header['end_seq']>header['source_head_seq']:
        raise ValueError('Invalid export range.')
    if segment_id(header)!=header['segment_id']:raise ValueError('Export identity does not match source range.')
    for key in ('unresolved_intents_at_end','external_outcomes','history_gaps_in_prefix'):
        if type(header[key]) is not int or not 0<=header[key]<=MAX_PREFIX_EVENTS:raise ValueError('Invalid export coverage count.')
    if header['coverage']!='partial' or header['time_basis']!='recorded_at':raise ValueError('Unsupported export coverage/time basis.')
    if not utc_time(header['time_start'])<=utc_time(header['time_end'])<=utc_time(header['sealed_at']):raise ValueError('Invalid export timestamps.')


def inspect_file(path,*,check=None,after=0,limit=0,max_bytes=MAX_EVENT_BYTES+4096):
    """Verify the entire bounded sealed file before returning any selected body rows."""
    check=guard(check);before=ordinary(path)
    if before.st_size>MAX_BYTES:raise ValueError('Sealed transcript exceeds byte bound.')
    with path.open('rb') as source:
        opened=os.fstat(source.fileno())
        if (opened.st_dev,opened.st_ino)!=(before.st_dev,before.st_ino):raise ValueError('Sealed transcript path changed.')
        result=inspect_stream(source,check=check,after=after,limit=limit,max_bytes=max_bytes)
        final=os.fstat(source.fileno())
        if (final.st_size,final.st_mtime_ns)!=(before.st_size,before.st_mtime_ns):raise ValueError('Sealed file changed during verification.')
    return result


def inspect_stream(source,*,check=None,after=0,limit=0,max_bytes=MAX_EVENT_BYTES+4096):
    """One JSONL verifier for plain files and bounded decoded gzip copies."""
    check=guard(check)
    sha=hashlib.sha256();used=0;rows=[];body_bytes=0;page_full=False;last=None;times=[]
    raw=source.readline(8193)
    if len(raw)>8192 or not raw.endswith(b'\n'):raise ValueError('Invalid bounded export header.')
    sha.update(raw);used+=len(raw);header=json.loads(raw);validate_header(header)
    previous=header['previous_hash'];count=0
    while True:
        check();raw=source.readline(MAX_EVENT_BYTES+4097)
        if not raw:break
        used+=len(raw)
        if used>MAX_BYTES or len(raw)>MAX_EVENT_BYTES+4096 or not raw.endswith(b'\n'):raise ValueError('Oversize or incomplete sealed event.')
        sha.update(raw);event=json.loads(raw)
        if not isinstance(event,dict) or set(event)!=EVENT_FIELDS or event['conversation_id']!=header['conversation_id']:raise ValueError('Invalid sealed event fields/identity.')
        previous=verify_event(event,header['start_seq']+count,previous);count+=1
        if count>header['event_count']:raise ValueError('Extra sealed events.')
        times.append(utc_time(event['recorded_at']))
        if limit and event['seq']>after and not page_full:
            if len(rows)==limit or body_bytes+len(raw)>max_bytes:
                if not rows:raise ValueError('First event exceeds page byte bound; no truncation.')
                page_full=True
            else:rows.append(event);body_bytes+=len(raw);last=event['seq']
    if count!=header['event_count'] or previous!=header['end_hash']:raise ValueError('Incomplete or corrupt sealed range.')
    if min(times)!=utc_time(header['time_start']) or max(times)!=utc_time(header['time_end']):raise ValueError('Sealed time range mismatch.')
    if header['end_seq']==header['source_head_seq'] and previous!=header['source_head_hash']:raise ValueError('Sealed source head mismatch.')
    return dict(header=header,sha256=sha.hexdigest(),bytes=used,events=rows,next_after=last if page_full else None)


def publish_file(path,body,*,replace=False,check=None):
    """Fsync staging; publish immutable bytes once or atomically replace the index."""
    temporary=path.parent/('.'+uuid.uuid4().hex+'.pending');owns=False
    try:
        if check:check()
        with temporary.open('xb') as target:
            owns=True
            for part in body:
                if check:check()
                target.write(part)
            target.flush();os.fsync(target.fileno())
        if check:check()
        if replace:os.replace(temporary,path)
        else:os.link(temporary,path)
    finally:
        if owns:temporary.unlink(missing_ok=True)


def gzip_bytes(plain,level,check):
    """Deterministic single-member gzip; bounded input/output and cancellation."""
    if len(plain)>MAX_BYTES:raise ValueError('Plain transcript exceeds byte bound.')
    encoder=zlib.compressobj(level,zlib.DEFLATED,31);parts=[]
    for offset in range(0,len(plain),65536):
        check();parts.append(encoder.compress(plain[offset:offset+65536]))
    parts.append(encoder.flush());result=b''.join(parts)
    if len(result)>MAX_BYTES+65536:raise ValueError('Gzip copy exceeds byte bound.')
    return result


def decode_gzip(raw,expected_bytes,check):
    """Reject bombs, incomplete streams, extra members and trailing bytes."""
    if not 1<=expected_bytes<=MAX_BYTES or len(raw)>MAX_BYTES+65536:raise ValueError('Gzip byte bound exceeded.')
    decoder=zlib.decompressobj(31);result=bytearray()
    try:
        for offset in range(0,len(raw),65536):
            pending=raw[offset:offset+65536]
            while pending:
                check()
                result.extend(decoder.decompress(pending,min(65536,expected_bytes-len(result)+1)))
                if len(result)>expected_bytes:raise ValueError('Gzip decoded byte bound exceeded.')
                if decoder.unused_data:raise ValueError('Gzip has trailing bytes or multiple members.')
                pending=decoder.unconsumed_tail
        if not decoder.eof or len(result)!=expected_bytes:raise ValueError('Incomplete gzip stream or decoded size mismatch.')
    except zlib.error as error:
        raise ValueError('Corrupt gzip stream/checksum.') from error
    return bytes(result)


def inspect_gzip(path,card,link,*,check=None,after=0,limit=0,max_bytes=MAX_EVENT_BYTES+4096):
    """Verify compressed bytes, full decode, JSONL chain and original byte digest."""
    check=guard(check);check();raw=read_bytes(path,MAX_BYTES+65536)
    if len(raw)!=link['bytes'] or hashlib.sha256(raw).hexdigest()!=link['sha256']:raise ValueError('Gzip copy integrity mismatch.')
    plain=decode_gzip(raw,card['uncompressed_bytes'],check)
    if hashlib.sha256(plain).hexdigest()!=card['sha256']:raise ValueError('Decoded gzip differs from original digest.')
    return inspect_stream(io.BytesIO(plain),check=check,after=after,limit=limit,max_bytes=max_bytes)


class TranscriptArchive:
    def __init__(self,store_root,archive_root=None):
        self.store=TranscriptStore(store_root)
        self.root=Path(archive_root).absolute() if archive_root is not None else self.store.root/'exports'

    def catalog_path(self,cid):return self.root/('catalog-'+identity(cid)+'.json')

    def _catalog(self,cid):
        path=self.catalog_path(cid)
        if not path.exists() and not path.is_symlink():return None,None
        raw=read_bytes(path,MAX_CATALOG_BYTES);catalog=normalize_catalog(json.loads(raw))
        if catalog['conversation_id']!=cid:raise ValueError('Catalogue identity mismatch.')
        return catalog,hashlib.sha256(raw).hexdigest()

    def catalog(self,cid):
        ordinary(self.root,directory=True)
        with RecordingGate(self.root):
            catalog,version=self._catalog(cid)
            if catalog is None:raise ValueError('Catalogue is missing.')
            return dict(catalog=catalog,version=version,evidence='Metadata only; use read_segment to reverify linked bytes.')

    def preview(self,cid,start=1,end=None,*,check=None):
        header,lines=source_range(self.store,cid,start,end,check=check)
        return dict(status='preview',header=header,estimated_bytes=len((canonical(header)+'\n').encode())+sum(map(len,lines)),
            creates_archive_files=False,journal_changed=False,scope='Verified frozen source range only; publication/overlap not admitted yet.')

    def seal(self,cid,start=1,end=None,*,metadata=None,check=None):
        check=guard(check);metadata={} if metadata is None else metadata
        if not isinstance(metadata,dict) or set(metadata)-CATALOG_METADATA-SEGMENT_METADATA:raise ValueError('Unsupported export metadata.')
        header,lines=source_range(self.store,cid,start,end,check=check)
        self.root.mkdir(parents=True,exist_ok=True);ordinary(self.root,directory=True)
        with RecordingGate(self.root,exclusive=True):
            check();catalog,version=self._catalog(cid)
            if catalog is None:catalog=dict(version=1,conversation_id=cid,title=metadata.get('title',cid),segments=[],
                **{k:v for k,v in metadata.items() if k in CATALOG_METADATA and k!='title'})
            elif any(k in metadata and catalog.get(k)!=metadata[k] for k in CATALOG_METADATA):
                raise ValueError('Existing catalogue metadata differs; edit it explicitly instead of changing it through export.')
            sid=header['segment_id'];same=None
            for row in catalog['segments']:
                if row['segment_id']==sid:same=row
                elif row['start_seq']<=header['end_seq'] and header['start_seq']<=row['end_seq']:
                    raise ValueError('Export overlaps an existing catalogue range.')
            path=self.root/(sid+'.jsonl')
            # Validate metadata before publishing even the unlinked immutable object.
            candidate=self._card(header,1,'0'*64,metadata)
            normalize_catalog(dict(catalog,segments=[candidate]))
            existed=path.exists() or path.is_symlink()
            if not existed:
                publish_file(path,[(canonical(header)+'\n').encode('utf-8'),*lines],check=check)
            sealed=inspect_file(path,check=check);saved=sealed['header']
            for key in HEADER_FIELDS-{'sealed_at','source_head_seq','source_head_hash'}:
                if saved[key]!=header[key]:raise ValueError('Existing sealed object conflicts with source range.')
            if saved['source_head_seq']>header['source_head_seq']:raise ValueError('Sealed object claims a later source head.')
            with self.store.connection() as db:
                observed=db.execute('SELECT event_hash FROM events WHERE conversation_id=? AND seq=?',(cid,saved['source_head_seq'])).fetchone()
                if not observed or observed['event_hash']!=saved['source_head_hash']:raise ValueError('Sealed object source-head evidence conflicts.')
            if same:
                self._match(same,sealed)
                if any(k in metadata and same[k.removeprefix('segment_')]!=metadata[k] for k in SEGMENT_METADATA):
                    raise ValueError('Existing segment metadata differs; edit it explicitly instead of re-exporting.')
                return self._receipt(catalog,same,version,'already_published')
            card=self._card(saved,sealed['bytes'],sealed['sha256'],metadata)
            catalog['segments'].append(card);catalog['segments'].sort(key=lambda row:row['start_seq'])
            for ordinal,row in enumerate(catalog['segments'],1):row['ordinal']=ordinal
            catalog=normalize_catalog(catalog);raw=(canonical(catalog)+'\n').encode('utf-8')
            if len(raw)>MAX_CATALOG_BYTES:raise ValueError('Catalogue exceeds byte bound; verified object remains unlinked.')
            if self._catalog(cid)[1]!=version:raise ValueError('Catalogue changed during export; object remains unlinked.')
            check();publish_file(self.catalog_path(cid),[raw],replace=True,check=check)
            actual,actual_version=self._catalog(cid)
            if actual!=catalog:raise ValueError('Catalogue publication readback differs; inspect before retrying.')
            published=next(row for row in actual['segments'] if row['segment_id']==sid)
            return self._receipt(actual,published,actual_version,'linked_existing_object' if existed else 'published')

    def _card(self,header,size,sha,metadata):
        return dict(segment_id=header['segment_id'],ordinal=1,start_seq=header['start_seq'],end_seq=header['end_seq'],
            event_count=header['event_count'],time_start=header['time_start'],time_end=header['time_end'],sealed_at=header['sealed_at'],
            uncompressed_bytes=size,sha256=sha,codec='none',storage_state='present',coverage='partial',pending_writes=False,
            **{k.removeprefix('segment_'):v for k,v in metadata.items() if k in SEGMENT_METADATA},
            transcript_export=dict(format=FORMAT,file_name=header['segment_id']+'.jsonl',previous_hash=header['previous_hash'],
                end_hash=header['end_hash'],verified_at=utc_now(),unresolved_intents_at_end=header['unresolved_intents_at_end'],
                external_outcomes=header['external_outcomes'],time_basis='recorded_at'))

    def _match(self,card,sealed):
        header=sealed['header'];link=card.get('transcript_export')
        if not link or card['sha256']!=sealed['sha256'] or card['uncompressed_bytes']!=sealed['bytes']:raise ValueError('Catalogue/body integrity mismatch.')
        for key in ('segment_id','start_seq','end_seq','event_count','time_start','time_end','sealed_at','coverage'):
            if card[key]!=header[key]:raise ValueError('Catalogue/source range mismatch.')
        for key in ('previous_hash','end_hash','unresolved_intents_at_end','external_outcomes','time_basis'):
            if link[key]!=header[key]:raise ValueError('Catalogue/export lineage mismatch.')

    def _receipt(self,catalog,card,version,status):
        return dict(status=status,catalog_path=str(self.catalog_path(catalog['conversation_id'])),catalog_version=version,
            segment=segment_card(catalog,card),sha256=card['sha256'],verified_bytes=card['uncompressed_bytes'],
            scope='Sealed historical copy; source journal and mutation duplicate guards unchanged. No restore/replay/compression/deletion.')

    def compress_segment(self,cid,sid,*,publish=False,level=6,minimum_savings_percent=10,check=None):
        """Explicit verified gzip sibling; preview by default, originals never retired."""
        identity(cid);identity(sid);check=guard(check);check()
        if type(publish) is not bool or type(level) is not int or not 1<=level<=9:
            raise ValueError('Use Boolean publish and gzip level 1..9.')
        if type(minimum_savings_percent) is not int or not 0<=minimum_savings_percent<=99:
            raise ValueError('minimum_savings_percent must be an integer 0..99.')
        ordinary(self.root,directory=True)
        with RecordingGate(self.root,exclusive=publish):
            catalog,version=self._catalog(cid)
            if catalog is None:raise ValueError('Catalogue is missing.')
            card=next((r for r in catalog['segments'] if r['segment_id']==sid),None)
            if card is None or 'transcript_export' not in card:raise ValueError('Segment has no registered transcript export.')
            if card['pending_writes'] or card['storage_state']!='present':raise ValueError('Segment is not sealed and available for compression.')
            original=self.root/(sid+'.jsonl');plain=read_bytes(original,MAX_BYTES)
            sealed=inspect_stream(io.BytesIO(plain),check=check);self._match(card,sealed)
            if sealed['header']['conversation_id']!=cid:raise ValueError('Sealed recording boundary mismatch.')
            path=self.root/(sid+'.jsonl.gz');registered=card['transcript_export'].get('gzip_copy')
            existed=path.exists() or path.is_symlink()
            if registered:
                if registered['level']!=level:raise ValueError('Existing gzip level differs; immutable copy is not overwritten.')
                self._match(card,inspect_gzip(path,card,registered,check=check));packed_size=registered['bytes']
                link=registered
            else:
                packed=gzip_bytes(plain,level,check);packed_size=len(packed)
                if decode_gzip(packed,len(plain),check)!=plain:raise ValueError('Gzip round trip differs from original bytes.')
                link=dict(codec='gzip',file_name=sid+'.jsonl.gz',sha256=hashlib.sha256(packed).hexdigest(),bytes=packed_size,
                    uncompressed_sha256=sealed['sha256'],uncompressed_bytes=len(plain),level=level,verified_at=utc_now(),
                    original_preserved_at_publication=True)
                if existed:
                    # Explicit retry may adopt only the exact candidate, never overwrite a conflicting object.
                    self._match(card,inspect_gzip(path,card,link,check=check))
            savings=len(plain)-packed_size;eligible=savings*100>=len(plain)*minimum_savings_percent
            receipt=dict(status='preview',conversation_id=cid,segment_id=sid,catalog_version=version,
                original_bytes=len(plain),compressed_bytes=packed_size,savings_bytes=savings,
                savings_percent=round(100*savings/len(plain),3),minimum_savings_percent=minimum_savings_percent,
                eligible=eligible,already_registered=bool(registered),unlinked_copy_present=existed and not bool(registered),
                gzip_copy=link,original_preserved=True,journal_opened=False,
                scope='Lossless copy only; no deletion, context compaction, restore, replay or billing.')
            if not publish:return receipt
            if registered:return dict(receipt,status='already_published')
            if not eligible:return dict(receipt,status='skipped_insufficient_savings')
            card['transcript_export']['gzip_copy']=link
            catalog=normalize_catalog(catalog);raw=(canonical(catalog)+'\n').encode('utf-8')
            if len(raw)>MAX_CATALOG_BYTES:raise ValueError('Catalogue exceeds byte bound.')
            if not existed:publish_file(path,(packed[i:i+65536] for i in range(0,len(packed),65536)),check=check)
            self._match(card,inspect_gzip(path,card,link,check=check))
            # Recheck the retained original and index immediately before publishing the locator.
            self._match(card,inspect_file(original,check=check))
            if self._catalog(cid)[1]!=version:raise ValueError('Catalogue changed during compression; gzip copy remains unlinked.')
            check();publish_file(self.catalog_path(cid),[raw],replace=True,check=check)
            actual,actual_version=self._catalog(cid)
            if actual!=catalog:raise ValueError('Compression catalogue readback differs; inspect before retrying.')
            return dict(receipt,status='linked_existing_object' if existed else 'published',catalog_version=actual_version)

    def read_segment(self,cid,sid,*,after=0,limit=100,max_bytes=MAX_EVENT_BYTES+4096,check=None,representation='plain'):
        identity(cid);identity(sid)
        if representation not in ('plain','gzip'):raise ValueError('Unknown transcript representation.')
        if type(after) is not int or after<0 or type(limit) is not int or not 1<=limit<=1000 or type(max_bytes) is not int or not 1<=max_bytes<=MAX_EVENT_BYTES+4096:
            raise ValueError('Invalid archive page bounds.')
        ordinary(self.root,directory=True)
        with RecordingGate(self.root):
            catalog,version=self._catalog(cid)
            if catalog is None:raise ValueError('Catalogue is missing.')
            card=next((r for r in catalog['segments'] if r['segment_id']==sid),None)
            if card is None or 'transcript_export' not in card:raise ValueError('Segment has no registered transcript export.')
            if representation=='plain':
                sealed=inspect_file(self.root/(sid+'.jsonl'),after=after,limit=limit,max_bytes=max_bytes,check=check)
            else:
                link=card['transcript_export'].get('gzip_copy')
                if not link:raise ValueError('Segment has no registered gzip copy.')
                sealed=inspect_gzip(self.root/(sid+'.jsonl.gz'),card,link,check=check,after=after,limit=limit,max_bytes=max_bytes)
            if sealed['header']['conversation_id']!=cid:raise ValueError('Sealed recording boundary mismatch.')
            self._match(card,sealed)
            return dict(**self._receipt(catalog,card,version,'verified'),events=sealed['events'],next_after=sealed['next_after'],
                source_snapshot=sealed['header'],journal_opened=False,representation=representation)
