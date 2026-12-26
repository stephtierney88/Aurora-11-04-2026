"""Read-only operator console over an explicitly opened Chat catalog.

One volatile presentation session, no persistent store, execution journal, worker
or model authority. Existing catalog/settings/open history/queue owners do reads.
Text and structured requests share the same closed operation schema.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re
import shlex
import threading
import uuid

from aurora_agent_manifest import _unique_object
from aurora_chat_catalog import ChatCatalog
from aurora_execution_history import canonical
from aurora_input_recovery import is_digest
from aurora_runtime_work import WorkCancelled
from aurora_worker_admission import identifier

MAX_REQUEST_BYTES=8192
MAX_RESULT_BYTES=12288
MAX_EXPORT_BYTES=16384
MAX_SESSION_BYTES=262144
MAX_REQUESTS=128
FIELDS=('identity','preferences','route','context','history','queue')
OPS={
    'help':dict(query=''),
    'targets':dict(query='',offset=0,limit=10),
    'select':dict(target=None,expected_revision=None),
    'inspect':dict(targets=None,fields=['identity','preferences'],expected_version=None),
    'history':dict(target=None,after=0,limit=10),
    'read':dict(target=None,event_id=None,event_hash=None,offset=0,limit=1024),
    'draft':dict(text=None,expected_revision=None),
    'export':dict(result_id=None),
}
TARGET=re.compile(r'chat:[0-9a-f]{32}:[0-9a-f]{64}\Z')
RESULT=re.compile(r'console-result-[0-9a-f]{64}\Z')


class ConsoleUnavailable(ValueError):
    """Bounded public reason; never expose raw paths/backend exception strings."""


def _integer(value,low,high):
    if type(value) is not int or not low<=value<=high:raise ValueError('Console page/revision is outside its bounds.')


def _text(value, maximum, *, empty=True):
    if type(value) is not str or not empty and not value:raise ValueError('Console text required.')
    try:size=len(value.encode('utf-8'))
    except UnicodeError as error:raise ValueError('Console text must be valid UTF-8.') from error
    if size>maximum:raise ValueError('Console text is too large.')


def _target(value):
    if type(value) is not str or not TARGET.fullmatch(value):raise ValueError('Use an exact discovered Chat target handle.')


def _text_request(text):
    if any(ord(c)<32 for c in text):raise ValueError('Use one console command line, not a command batch.')
    words=shlex.split(text);op=words[0] if words else ''
    if op=='help':args=dict(query=' '.join(words[1:]))
    elif op=='targets':
        if len(words)>3:raise ValueError('targets [offset] [limit]')
        args=dict(zip(('offset','limit'),(int(x) for x in words[1:])))
    elif op=='inspect' and len(words)==2:args=dict(targets=words[1].split(','))
    elif op=='history' and 2<=len(words)<=4:args=dict(target=words[1],**dict(zip(('after','limit'),(int(x) for x in words[2:]))))
    elif op=='read' and 4<=len(words)<=6:args=dict(target=words[1],event_id=words[2],event_hash=words[3],**dict(zip(('offset','limit'),(int(x) for x in words[4:]))))
    elif op=='export' and len(words)==2:args=dict(result_id=words[1])
    else:raise ValueError('Unknown or malformed console text command; use help. No raw-command forwarding.')
    return dict(operation=op,arguments=args)


def parse_console_request(value):
    """Normalize one bounded text/JSON request; never evaluate or dispatch text."""
    if isinstance(value,str):
        _text(value,MAX_REQUEST_BYTES,empty=False)
        value=json.loads(value,object_pairs_hook=_unique_object) if value.lstrip().startswith('{') else _text_request(value)
    if type(value) is not dict or set(value)!={'operation','arguments'}:raise ValueError('Expected operation and arguments.')
    op=value['operation'];args=value['arguments']
    if type(op) is not str or op not in OPS or type(args) is not dict or not set(args)<=set(OPS[op]):raise ValueError('Unsupported console operation or fields.')
    args=dict(deepcopy(OPS[op]),**deepcopy(args))
    if len(canonical(args))>MAX_REQUEST_BYTES:raise ValueError('Console arguments exceed their byte bound.')
    if op in ('help','targets'):_text(args['query'],80)
    if op=='targets':_integer(args['offset'],0,128);_integer(args['limit'],1,10)
    if op in ('select','history','read'):_target(args['target'])
    if op in ('select','draft'):_integer(args['expected_revision'],0,2**53-1)
    if op=='draft':_text(args['text'],4096)
    if op=='inspect':
        targets=args['targets'];fields=args['fields']
        if type(targets) is not list or not 1<=len(targets)<=4 or len(set(map(str,targets)))!=len(targets):raise ValueError('Select1..4 distinct Chat handles.')
        for target in targets:_target(target)
        if type(fields) is not list or not fields or any(type(f) is not str or f not in FIELDS for f in fields) or len(set(fields))!=len(fields):raise ValueError('Choose distinct supported inspection fields.')
        if args['expected_version'] is not None and not is_digest(args['expected_version']):raise ValueError('Exact observation version required.')
    if op=='history':_integer(args['after'],0,2**31-1);_integer(args['limit'],1,10)
    if op=='read':
        if type(args['event_id']) is not str or not re.fullmatch('h-[0-9a-f]{64}',args['event_id']) or not is_digest(args['event_hash']):raise ValueError('Exact original event ID/hash required.')
        _integer(args['offset'],0,2**31-1);_integer(args['limit'],1,1024)
    if op=='export' and (type(args['result_id']) is not str or not RESULT.fullmatch(args['result_id'])):raise ValueError('Exact retained console result required.')
    result=dict(operation=op,arguments=args)
    if len(canonical(result))>MAX_REQUEST_BYTES:raise ValueError('Console request exceeds its byte bound.')
    return result


def console_capabilities(query=''):
    """Discover this adapter only; the full legacy command catalog is unchanged."""
    _text(query,80)
    descriptions={
        'help':'Discover console operations and bounded argument shapes.',
        'targets':'Find Chat allocation handles without opening slot owners.',
        'select':'Select a local console target; no GUI/runtime Chat switch.',
        'inspect':'Read selected metadata fields for1..4 Chats under the catalog lock.',
        'history':'Page metadata from an already-open history owner.',
        'read':'Read an exact bounded original from an already-open history owner.',
        'draft':'Save a local console draft with a presentation revision check.',
        'export':'Return one exact retained result as context data; no file, send or inclusion.',
    }
    rows=[dict(operation=op,description=descriptions[op],arguments=deepcopy(defaults),
        required=[k for k,v in defaults.items() if v is None and k!='expected_version'],
        effect='presentation_only' if op in ('select','draft') else 'read_only',actor='operator_only') for op,defaults in OPS.items()
        if query.casefold() in (op+' '+descriptions[op]).casefold()]
    return dict(operations=rows,inspection_fields=list(FIELDS),max_targets=4,max_history_rows=10,
        max_original_chars=1024,workspace_execution=False,model_tool=False,
        full_command_reference='aurora_reference_maps/commands/commands.json',
        notice='Discovery is not permission. Existing raw commands/Advanced controls remain separate.')


class ChatReadConsole:
    """Volatile operator presentation owner over existing catalog services.

    Bounded request/result retention preserves uncertain read observations across
    view moves, not process restart. This cache never replaces durable admission.
    """
    def __init__(self,catalog,*,prepare_plan):
        if not isinstance(catalog,ChatCatalog) or not catalog.allow_settings or not callable(prepare_plan):raise TypeError('Use an explicitly opened settings-enabled Chat catalog and trusted plan reader.')
        self.catalog=catalog;self.prepare_plan=prepare_plan;self.console_id=uuid.uuid4().hex
        self._lock=threading.RLock();self.closed=False;self.revision=0;self.draft='';self.selected=None
        self._requests={};self._results={};self._bytes=0;self._reserved=0

    def _available(self):
        if self.closed or self.catalog._closed:raise ConsoleUnavailable('console_closed')

    def close(self):
        with self._lock:
            self.closed=True;self.draft='';self.selected=None;self._requests.clear();self._results.clear();self._bytes=0;self._reserved=0

    def state(self):
        with self._lock:
            self._available()
            return dict(console_id=self.console_id,catalog_id=self.catalog._marker['catalog_id'],revision=self.revision,
                draft=self.draft,selected=self.selected,requests=len(self._requests),retained_bytes=self._bytes,pending_reserved_bytes=self._reserved,
                request_capacity=MAX_REQUESTS,byte_capacity=MAX_SESSION_BYTES,persistent=False,
                results=[{k:r[k] for k in ('result_id','operation','status','observed_at','result_sha256')} for r in list(self._results.values())[-10:]],
                results_omitted=max(0,len(self._results)-10),included_in_model_context=False)

    def result(self,result_id):
        with self._lock:
            self._available()
            if result_id not in self._results:raise ConsoleUnavailable('result_unavailable')
            return dict(console_id=self.console_id,record=deepcopy(self._results[result_id]),retained_snapshot=True,
                        current_source_rechecked=False,included_in_model_context=False)

    def request_status(self,request_id):
        """Look up a volatile request ticket without running or repeating its read.

        Not recorded is only a snapshot: the transport may still deliver a queued
        request. It is never permission to retry under a different request ID.
        """
        identifier(request_id,'console request_id')
        with self._lock:
            self._available();ticket=self._requests.get(request_id)
            status='not_recorded' if ticket is None else ('recorded' if ticket['result_id'] else 'in_progress_or_unresolved')
            return dict(console_id=self.console_id,request_id=request_id,status=status,
                result_id=ticket['result_id'] if ticket else None,executed=False,
                safe_to_retry=False,included_in_model_context=False)

    def _handle(self,row):
        digest=hashlib.sha256(canonical([row['catalog_id'],row['chat_id'],row['status'],row['metadata']])).hexdigest()
        return 'chat:'+row['chat_id'][5:]+':'+digest

    def _row(self,target):
        _target(target);row=self.catalog.inspect('chat-'+target.split(':')[1])
        if self._handle(row)!=target:raise ConsoleUnavailable('target_changed_or_foreign')
        if row['status']!='created':raise ConsoleUnavailable('chat_allocation_unconfirmed')
        return row

    def _history(self,chat):
        history=self.catalog._histories.get(chat)
        if history is None or history.closed:raise ConsoleUnavailable('history_owner_not_open')
        return history

    def _inspect(self,target,fields,check):
        row=self._row(target);chat=row['chat_id'];data={}
        for field in fields:
            check();self._available()
            if field=='identity':data[field]=dict(chat_id=chat,catalog_id=row['catalog_id'],title=row['metadata']['title'],status=row['status'],target=target)
            elif field=='preferences':data[field]=self.catalog.settings.inspect(chat)
            elif field=='route':
                plan=self.prepare_plan(self.catalog,chat);p=plan.to_dict()
                data[field]=dict(route=p['route'],effective={k:v for k,v in p['effective'].items() if k in ('auth.mode','model.text','model.transport')},plan_sha256=plan.sha256,access_checked=False)
            elif field=='queue':
                owner=self.catalog._inputs.get(chat)
                if owner is None or owner.closed:data[field]=dict(status='unavailable',reason='input_owner_not_open')
                else:
                    page=owner.inspect(limit=1)
                    data[field]=dict(total=page['total'],pending_count=page['pending_count'],runtime_activation=page['runtime_activation'],coverage='counts_only')
            else:
                history=self.catalog._histories.get(chat)
                if history is None or history.closed:data[field]=dict(status='unavailable',reason='history_owner_not_open');continue
                if field=='history':
                    page=history.inspect(limit=1);data[field]={k:page[k] for k in ('head_hash','total_events','total_turns','notice')}
                else:
                    view=history.context();config=view['config']
                    data[field]=dict(version=view['version'],revision=view['revision'],reference=view['reference'],
                        instruction_chars=len(config['instructions']),references=[dict(label=r['label'],text_chars=len(r['text'])) for r in config['references']],bodies_included=False)
        return dict(target=target,fields=data)

    def _read(self,request,check):
        op=request['operation'];a=request['arguments']
        if op=='help':return console_capabilities(a['query'])
        if op=='export':
            record=self.result(a['result_id'])['record']
            if record['operation'] in ('export','draft','select'):raise ConsoleUnavailable('result_not_exportable')
            return dict(source_result=record,source_result_id=a['result_id'],historical_snapshot=True,
                        files_written=False,sent=False,included_in_model_context=False)
        if op=='draft':
            if a['expected_revision']!=self.revision:raise ConsoleUnavailable('presentation_revision_changed')
            return dict(draft_chars=len(a['text']),new_revision=self.revision+1)
        with self.catalog._lock:
            self.catalog._refresh();check();self._available()
            if op=='targets':
                page=self.catalog.list_chats(limit=128)
                rows=[r for r in page['entries'] if a['query'].casefold() in ((r.get('metadata') or {}).get('title','')+' '+r['chat_id']).casefold()]
                selected=rows[a['offset']:a['offset']+a['limit']]
                return dict(catalog_id=page['catalog_id'],offset=a['offset'],total=len(rows),omitted_after=max(0,len(rows)-a['offset']-len(selected)),
                    entries=[dict(target=self._handle(r),chat_id=r['chat_id'],title=(r.get('metadata') or {}).get('title',''),status=r['status']) for r in selected],slot_contents_opened=False)
            if op=='select':
                if a['expected_revision']!=self.revision:raise ConsoleUnavailable('presentation_revision_changed')
                self._row(a['target']);return dict(selected=a['target'],new_revision=self.revision+1,runtime_selection_changed=False)
            if op=='inspect':
                observations=[self._inspect(t,a['fields'],check) for t in a['targets']]
                version=hashlib.sha256(canonical(observations)).hexdigest()
                if a['expected_version'] is not None and a['expected_version']!=version:raise ConsoleUnavailable('observation_version_changed')
                return dict(observations=observations,version=version,consistency='one_catalog_owner_lock',includes_bodies=False)
            row=self._row(a['target']);history=self._history(row['chat_id'])
            if op=='history':return history.inspect(after=a['after'],limit=a['limit'])
            return history.read_excerpt(a['event_id'],a['event_hash'],offset=a['offset'],limit=a['limit'])

    def run(self,request_id,request,*,check=lambda:None):
        """Execute only the closed read/presentation vocabulary, retaining one result.

        Same ID/content returns the original snapshot. Capacity exhaustion refuses
        new reads; no eviction can turn an old ID into a fresh operation.
        """
        identifier(request_id,'console request_id');request=parse_console_request(request)
        digest=hashlib.sha256(canonical(request)).hexdigest()
        with self._lock:
            self._available();check()
            prior=self._requests.get(request_id)
            if prior:
                if prior['digest']!=digest:raise ConsoleUnavailable('request_id_conflict')
                if prior['result_id'] is None:raise ConsoleUnavailable('read_in_progress_or_unresolved')
                record=self._results[prior['result_id']]
                return dict(console_id=self.console_id,record=deepcopy(record),duplicate_suppressed=True,
                    current_source_rechecked=False,decision='completed' if record['status']=='ok' else 'rejected')
            if len(self._requests)>=MAX_REQUESTS or self._bytes+self._reserved+MAX_EXPORT_BYTES>MAX_SESSION_BYTES:raise ConsoleUnavailable('console_capacity_reached')
            ticket=dict(digest=digest,result_id=None);self._requests[request_id]=ticket
            self._reserved+=MAX_EXPORT_BYTES
            cancelled=False
            try:
                data=self._read(request,check);check();self._available()
                if request['operation'] in ('draft','select') and request['arguments']['expected_revision']!=self.revision:
                    raise ConsoleUnavailable('presentation_revision_changed')
                status='ok'
            except WorkCancelled:
                data=dict(reason='read_cancelled',replay_attempted=False);status='cancelled';cancelled=True
            except (KeyError,OSError,ValueError,RuntimeError) as error:
                data=dict(reason=str(error) if isinstance(error,ConsoleUnavailable) else 'source_or_request_unavailable',replay_attempted=False);status='unavailable'
            self._available()
            result_id='console-result-'+hashlib.sha256(canonical([self.console_id,request_id,digest])).hexdigest()
            record=dict(result_id=result_id,operation=request['operation'],status=status,observed_at=datetime.now(timezone.utc).isoformat(),
                data=data,included_in_model_context=False,source_is_reference_data=True)
            record['result_sha256']=hashlib.sha256(canonical(record)).hexdigest()
            cap=MAX_EXPORT_BYTES if request['operation']=='export' else MAX_RESULT_BYTES
            if len(canonical(record))>cap:
                record.update(status='unavailable',data=dict(reason='result_byte_bound_exceeded',replay_attempted=False));record.pop('result_sha256')
                record['result_sha256']=hashlib.sha256(canonical(record)).hexdigest()
            if record['status']=='ok' and request['operation'] in ('draft','select'):
                if request['operation']=='draft':self.draft=request['arguments']['text']
                else:self.selected=request['arguments']['target']
                self.revision+=1
            self._results[result_id]=record;ticket['result_id']=result_id;self._bytes+=len(canonical(record));self._reserved-=MAX_EXPORT_BYTES
            if cancelled:raise WorkCancelled('Console read cancelled; inspect retained result, no automatic retry.')
            return dict(console_id=self.console_id,record=deepcopy(record),duplicate_suppressed=False,
                current_source_rechecked=request['operation'] in ('targets','select','inspect','history','read'),
                decision='completed' if record['status']=='ok' else 'rejected')
