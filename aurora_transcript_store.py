"""Local append-only transcript events. No compression, restoration or action replay."""
from contextlib import contextmanager
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

from aurora_execution_history import ordinary

SCHEMA=1
APPLICATION_ID=0x41555452
MAX_EVENT_BYTES=8*1024*1024
MAX_STORE_BYTES=512*1024*1024
ID=re.compile(r'[a-zA-Z0-9_-]{1,80}\Z')


def canonical(value):
    return json.dumps(value,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def verify_event(event,sequence,previous):
    """Shared integrity check for journal verification and sealed range readers."""
    if event['seq']!=sequence or event['previous_hash']!=previous or digest(event['payload'])!=event['payload_hash']:
        raise ValueError('Transcript sequence/payload chain mismatch.')
    header={k:event[k] for k in ('conversation_id','seq','event_id','kind','operation_id','recorded_at','payload_hash','previous_hash')}
    if digest(header)!=event['event_hash']:raise ValueError('Transcript event hash mismatch.')
    return event['event_hash']


class TranscriptStore:
    """Short SQLite transactions, FULL sync, bounded contention, immutable event rows."""
    def __init__(self,root,*,max_bytes=MAX_STORE_BYTES):
        self.root=Path(root).absolute()
        self.path=self.root/'transcript.sqlite3'
        self.max_bytes=max_bytes

    @contextmanager
    def connection(self,*,write=False):
        if write:self.root.mkdir(parents=True,exist_ok=True)
        ordinary(self.root,directory=True)
        for path in (self.path,Path(str(self.path)+'-wal'),Path(str(self.path)+'-shm'),Path(str(self.path)+'-journal')):
            if path.exists() or path.is_symlink():ordinary(path)
        uri=self.path.as_uri()+('?mode=rwc' if write else '?mode=ro')
        db=sqlite3.connect(uri,uri=True,timeout=.25,isolation_level=None)
        try:
            db.row_factory=sqlite3.Row
            # Identity and first schema publication must share one transaction.
            # Otherwise concurrent openers can observe half of another opener's
            # app/version/table checks and misclassify a valid new database.
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            app=db.execute('PRAGMA application_id').fetchone()[0]
            version=db.execute('PRAGMA user_version').fetchone()[0]
            if (app,version) not in ((APPLICATION_ID,SCHEMA),(0,0)):
                raise ValueError('Unsupported transcript database identity/version.')
            if (app,version)==(0,0):
                if not write or db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]:
                    raise ValueError('Not an Aurora transcript store.')
                db.execute('''CREATE TABLE events (
                        conversation_id TEXT NOT NULL, seq INTEGER NOT NULL,
                        event_id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
                        operation_id TEXT NOT NULL, recorded_at TEXT NOT NULL,
                        payload TEXT NOT NULL, payload_hash TEXT NOT NULL,
                        previous_hash TEXT NOT NULL, event_hash TEXT NOT NULL,
                        PRIMARY KEY(conversation_id,seq))''')
                db.execute('CREATE INDEX operations ON events(conversation_id,operation_id,kind)')
                db.execute("CREATE TRIGGER immutable_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'Transcript events are immutable'); END")
                db.execute("CREATE TRIGGER immutable_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'Transcript events are immutable'); END")
                db.execute('PRAGMA application_id='+str(APPLICATION_ID))
                db.execute('PRAGMA user_version='+str(SCHEMA))
            db.execute('COMMIT')
            if write:
                db.execute('PRAGMA synchronous=FULL')
                # Concurrent first writers can collide upgrading the journal mode.
                # SQLite may report BUSY immediately for this lock upgrade.
                deadline = time.monotonic() + .25
                while True:
                    try:
                        db.execute('PRAGMA journal_mode=WAL').fetchone()
                        break
                    except sqlite3.OperationalError as error:
                        if getattr(error, 'sqlite_errorcode', 0) & 255 != sqlite3.SQLITE_BUSY or time.monotonic() >= deadline:
                            raise
                        time.sleep(.01)
                page_size=db.execute('PRAGMA page_size').fetchone()[0]
                db.execute('PRAGMA max_page_count='+str(max(16,self.max_bytes//page_size)))
            yield db
        finally:db.close()

    def append(self,conversation_id,kind,payload,*,event_id=None,operation_id='',expected_head=None):
        """Optionally require the observed head before inserting. Exact duplicates stay read-only."""
        if expected_head is not None and (type(expected_head) is not str or
                expected_head and not re.fullmatch('[0-9a-f]{64}',expected_head)):
            raise ValueError('Expected an empty or exact transcript head.')
        event_id=event_id or uuid.uuid4().hex
        if not all(isinstance(v,str) and ID.fullmatch(v) for v in (conversation_id,event_id,kind)):
            raise ValueError('Use bounded stable transcript identifiers.')
        if operation_id and not ID.fullmatch(operation_id):raise ValueError('Invalid operation ID.')
        encoded=canonical(payload)
        if len(encoded.encode('utf-8'))>MAX_EVENT_BYTES:raise ValueError('Transcript event exceeds 8 MiB; no truncation or mutation.')
        payload_hash=digest(payload)
        with self.connection(write=True) as db:
            db.execute('BEGIN IMMEDIATE')
            prior=db.execute('SELECT * FROM events WHERE event_id=?',(event_id,)).fetchone()
            if prior:
                if (prior['conversation_id'],prior['kind'],prior['operation_id'],prior['payload_hash'])!=(conversation_id,kind,operation_id,payload_hash):
                    raise ValueError('Transcript event ID reused with different content.')
                db.execute('COMMIT');return dict(prior,duplicate=True)
            tail=db.execute('SELECT seq,event_hash FROM events WHERE conversation_id=? ORDER BY seq DESC LIMIT 1',(conversation_id,)).fetchone()
            seq=tail['seq']+1 if tail else 1;previous=tail['event_hash'] if tail else ''
            if expected_head is not None and previous!=expected_head:
                raise ValueError('Transcript changed before append. No event was inserted.')
            recorded_at=utc_now()
            event_hash=digest(dict(conversation_id=conversation_id,seq=seq,event_id=event_id,kind=kind,operation_id=operation_id,
                recorded_at=recorded_at,payload_hash=payload_hash,previous_hash=previous))
            db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)',
                (conversation_id,seq,event_id,kind,operation_id,recorded_at,encoded,payload_hash,previous,event_hash))
            db.execute('COMMIT')
        return dict(conversation_id=conversation_id,seq=seq,event_id=event_id,event_hash=event_hash,duplicate=False)

    def read(self,conversation_id,*,after=0,limit=100,max_bytes=MAX_EVENT_BYTES):
        """Bounded read-only page. Oversized first event rejects; never silently clips text."""
        if not isinstance(conversation_id,str) or not ID.fullmatch(conversation_id) or type(after) is not int or after<0 or type(limit) is not int or not 1<=limit<=1000:
            raise ValueError('Invalid transcript page.')
        if type(max_bytes) is not int or not 1<=max_bytes<=MAX_EVENT_BYTES:raise ValueError('Invalid transcript byte bound.')
        with self.connection() as db:
            db.execute('BEGIN')  # Page, counts and unresolved outcomes describe one view.
            rows=[];used=0
            for row in db.execute('SELECT * FROM events WHERE conversation_id=? AND seq>? ORDER BY seq LIMIT ?', (conversation_id,after,limit+1)):
                size=len(row['payload'].encode('utf-8'))
                if len(rows)==limit or used+size>max_bytes:
                    if not rows:raise ValueError('First event exceeds requested page byte bound.')
                    break
                value=dict(row);value['payload']=json.loads(value['payload']);rows.append(value);used+=size
            total=db.execute('SELECT count(*) FROM events WHERE conversation_id=?',(conversation_id,)).fetchone()[0]
            unresolved=db.execute("SELECT count(*) FROM events i WHERE i.conversation_id=? AND i.kind='mutation_intent' AND NOT EXISTS (SELECT 1 FROM events f WHERE f.conversation_id=i.conversation_id AND f.operation_id=i.operation_id AND f.kind IN ('mutation_applied','mutation_aborted'))",(conversation_id,)).fetchone()[0]
        cursor=rows[-1]['seq'] if rows else after
        return dict(conversation_id=conversation_id,events=rows,total_events=total,next_after=cursor if cursor<total else None,
            unresolved_intents=unresolved,scope='Historical evidence only; unresolved intent does not establish whether live mutation occurred. No restore/replay.')

    def verify(self,conversation_id,*,max_events=100000):
        """Verify one frozen database view with bounded work/memory; no repair."""
        if not isinstance(conversation_id,str) or not ID.fullmatch(conversation_id):raise ValueError('Invalid transcript identity.')
        if type(max_events) is not int or not 1<=max_events<=1000000:raise ValueError('Invalid verification bound.')
        previous='';count=0
        with self.connection() as db:
            db.execute('BEGIN')
            total=db.execute('SELECT count(*) FROM events WHERE conversation_id=?',(conversation_id,)).fetchone()[0]
            if total>max_events:raise ValueError('Transcript exceeds verification event bound; explicitly select a larger bound.')
            for row in db.execute('SELECT * FROM events WHERE conversation_id=? ORDER BY seq',(conversation_id,)):
                event=dict(row)
                if len(event['payload'].encode('utf-8'))>MAX_EVENT_BYTES:raise ValueError('Stored transcript event exceeds byte bound.')
                event['payload']=json.loads(event['payload'])
                previous=verify_event(event,count+1,previous);count+=1
            unresolved=db.execute("SELECT count(*) FROM events i WHERE i.conversation_id=? AND i.kind='mutation_intent' AND NOT EXISTS (SELECT 1 FROM events f WHERE f.conversation_id=i.conversation_id AND f.operation_id=i.operation_id AND f.kind IN ('mutation_applied','mutation_aborted'))",(conversation_id,)).fetchone()[0]
        return dict(verified_events=count,head_hash=previous,unresolved_intents=unresolved,scope='Frozen read-only database view; no restore/replay.')
