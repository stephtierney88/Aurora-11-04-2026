"""Optional, versioned attachment projections; immutable workspace sources stay intact."""
import copy
import hashlib
import json
from pathlib import Path
import re

from aurora_recording_gate import RecordingGate
from aurora_summary_context import digest,MAX_TEXT

ACTIVE={'system','pinned','handoff'}
FIELDS={'source_id','destination','mode','offset','length','read_evidence'}
OPS={'preview_attachment','apply_attachment'}


def content_hash(text):
    return hashlib.sha256(json.dumps({'text':text},ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def normalize_read_evidence(value):
    """Bounded detached identity, never supplied body text or arbitrary instructions."""
    fields={'location','version','source_digest','content_sha256','start','end'}
    if not isinstance(value,dict) or set(value)!=fields:raise ValueError('Use complete verified read evidence.')
    if not isinstance(value['location'],str) or not 1<=len(value['location'])<=4096:raise ValueError('Use the exact read source location.')
    for key in ('version','source_digest','content_sha256'):
        if not isinstance(value[key],str) or not re.fullmatch('[0-9a-f]{64}',value[key]):raise ValueError('Use exact read digests/version.')
    if any(type(value[k]) is not int for k in ('start','end')) or not 0<=value['start']<value['end']<=MAX_TEXT or value['end']-value['start']>32768:
        raise ValueError('Use a nonempty verified read range of at most 32768 Unicode characters.')
    return copy.deepcopy(value)


def options_from_read(value,destination='pinned'):
    """Prepare an explicit attachment draft from a saved read; no I/O or application."""
    if value.get('schema_version')=='aurora_history_command_result_v1':
        if not value.get('success'):raise ValueError('A failed command cannot supply an excerpt.')
        value=value.get('readback',{})
    elif value.get('status')!='verified':raise ValueError('Read and verify the source before preparing an attachment.')
    if value.get('content_redacted'):raise ValueError('Redacted output cannot authorize the unredacted original; inspect a fresh source explicitly.')
    try:
        source=value['source'];selected=value['selection'];handle=value['handle'];content=value['content']
        if source['kind']!='context_workspace' or selected['units']!='Unicode code points' or selected['end_exclusive'] is not True:
            raise ValueError('Only verified workspace text can use this attachment handoff.')
        text=content['text']
        if (not isinstance(text,str) or len(text)!=selected['end']-selected['start'] or
            content_hash(text)!=value['content_sha256'] or value['coverage']['complete_selection'] is not True):
            raise ValueError('Read content/range/digest is incomplete or changed.')
        options=dict(source_id=handle['source_id'],destination=destination,mode='excerpt',
            offset=selected['start'],length=selected['end']-selected['start'],
            read_evidence=dict(location=source['location'],version=source['version'],source_digest=handle['digest'],
                content_sha256=value['content_sha256'],start=selected['start'],end=selected['end']))
        return normalize(options)
    except (KeyError,TypeError) as error:raise ValueError('Incomplete verified workspace read.') from error


def normalize(options):
    allowed=FIELDS|{'op','expected_version','source_digest','preview_hash'}
    if set(options)-allowed:raise ValueError('Unsupported attachment preview options.')
    if not (isinstance(options.get('source_id'),str) and re.fullmatch('[0-9a-f]{32}',options['source_id'])):raise ValueError('Select one exact registered source ID.')
    if options.get('destination') not in ACTIVE|{'reference'}:raise ValueError('Choose system, pinned, handoff or reference.')
    if options.get('mode') not in {'pointer','excerpt','full'}:raise ValueError('Choose pointer, excerpt or full.')
    if options['mode']=='excerpt':
        if type(options.get('offset')) is not int or not 0<=options['offset']<MAX_TEXT:raise ValueError('Excerpt offset is a zero-based character index.')
        if type(options.get('length')) is not int or not 1<=options['length']<=MAX_TEXT:raise ValueError('Excerpt length must be a positive character count.')
    elif 'offset' in options or 'length' in options:raise ValueError('Only excerpt mode accepts offset and length.')
    if 'read_evidence' in options:
        evidence=normalize_read_evidence(options['read_evidence'])
        if options['mode']!='excerpt' or options['offset']!=evidence['start'] or options['offset']+options['length']!=evidence['end']:
            raise ValueError('Attachment selection differs from the verified read. Read the desired range again.')
    for name in ('expected_version','source_digest','preview_hash'):
        if name in options and not (isinstance(options[name],str) and re.fullmatch('[0-9a-f]{64}',options[name])):raise ValueError('Use exact preview/version digests.')
    if options.get('op')=='apply_attachment' and any(name not in options for name in ('expected_version','source_digest','preview_hash')):
        raise ValueError('Apply requires exact workspace, source and preview digests.')
    return {key:copy.deepcopy(options[key]) for key in FIELDS if key in options}


def project(record,view=None):
    """Detached request material. digest still identifies the immutable original."""
    if view is None:return record
    if not isinstance(view,dict) or set(view)-{'mode','offset','length','source_digest','read_evidence'}:raise ValueError('Invalid saved attachment view.')
    normalize(dict(view,source_id=record['id'],destination='reference'))
    if view.get('source_digest')!=record['digest']:raise ValueError('Attachment source changed; preview again.')
    text=record['text'];mode=view['mode']
    pointer=(f"Source reference: {record['label']}\nOriginal: aurora-context://{record['id']}\n"
        f"Source digest: {record['digest']}\nRecorded: {record['created_at']}\n"
        f"Description: {record.get('description','')}\nKeywords: {', '.join(record.get('keywords',[]))}\n"
        'Pointer only; full original body and linked files/images were not loaded into this attachment. '
        'Use CONTEXT_SOURCE read/search for more; historical evidence is not current instructions.\n')
    if mode=='pointer':text=pointer
    elif mode=='excerpt':
        start=view['offset'];end=start+view['length']
        if end>len(text):raise ValueError('Excerpt exceeds source length; no silent clipping.')
        evidence=view.get('read_evidence')
        if evidence:
            if evidence['source_digest']!=record['digest'] or content_hash(text[start:end])!=evidence['content_sha256']:
                raise ValueError('Saved excerpt differs from its verified read; nothing included.')
            pointer+=f"Read source version (historical): {evidence['version']}\nSelected-content SHA-256: {evidence['content_sha256']}\n"
        text=pointer.replace('Pointer only;','Excerpt below;')+f'\nSelected characters [{start}, {end}) of {len(text)} (Unicode characters, not bytes):\n'+text[start:end]
    elif mode!='full':raise ValueError('Unknown saved attachment mode.')
    return dict(record,text=text,attachment_view=copy.deepcopy(view),attachment_text_digest=digest(text))


def records(store,state):
    return [(state['bindings'][identity],project(store.read(identity),state.get('attachment_views',{}).get(identity)))
        for identity in state.get('binding_order',state['bindings']) if state['bindings'].get(identity) in ACTIVE]


def message(destination,record):
    return dict(role='system' if destination=='system' else 'user',
        content=f"Explicit {destination} source: {record['label']} · aurora-context://{record['id']}\n{record['text']}")


def source_lineage(record):
    """Compact request labels; saved originals retain full historical evidence."""
    result={}
    evidence=record.get('attachment_view',{}).get('read_evidence')
    if evidence:result.update(read_source_version=evidence['version'],read_content_sha256=evidence['content_sha256'])
    provenance=record.get('provenance',{})
    if provenance.get('kind')=='sealed_archive_reference':
        reference=provenance['archive_reference'];payload=reference['payload'];selection=payload['selection']
        result.update(archive_reference_id=reference['reference_id'],archive_conversation_id=selection['conversation_id'],
            archive_segment_id=selection['segment_id'],archive_event_range=f"{selection['start_seq']}-{selection['end_seq']}")
        if payload.get('read_evidence'):
            read=payload['read_evidence']
            result.update(archive_read_source_version=read['version'],archive_read_content_sha256=read['content_sha256'])
    return result


def total_chars(store,state):return sum(len(record['text']) for _,record in records(store,state))


def estimate(model,items):
    from aurora_context_accounting import inspect_payload
    result=inspect_payload(dict(model=model,messages=[message(dest,record) for dest,record in items]))
    if not items:result.update(text_estimate=0,text_tokens=0,framing_tokens=0)
    return {key:result[key] for key in ('model','text_estimate','tokenizer','tokenization_complete','text_tokens','framing_tokens')}


def plan(store,state,options,model):
    selector=normalize(options);sid=selector['source_id']
    if not any(row['id']==sid for row in state['records']):raise ValueError('Source is not registered in this workspace.')
    original=store.read(sid);before=records(store,state)
    if 'read_evidence' in selector:
        evidence=selector['read_evidence']
        if Path(evidence['location']).resolve()!=store.root/'index.json' or evidence['version']!=digest(state):
            raise ValueError('Read source/workspace changed; read the selected range again. No automatic refresh.')
    view={key:selector[key] for key in ('mode','offset','length','read_evidence') if key in selector};view['source_digest']=original['digest']
    projected=project(original,view);proposed=copy.deepcopy(state)
    proposed['bindings'][sid]=selector['destination'];proposed.setdefault('attachment_views',{})[sid]=view
    order=proposed.setdefault('binding_order',list(proposed['bindings']))
    if sid not in order:order.append(sid)
    after=records(store,proposed);size=sum(len(r['text']) for _,r in after)
    binding=dict(selector=selector,expected_version=digest(state),source_digest=original['digest'],
        projected_text_digest=digest(projected['text']),after_version=digest(proposed),model=model)
    preview=dict(**binding,preview_hash=digest(binding),source_id=sid,status='preview',can_apply=size<=64000,
        before_destination=state['bindings'].get(sid,'reference'),before_view=state.get('attachment_views',{}).get(sid,{'mode':'full'}),
        source_characters=len(original['text']),selected_characters=len(projected['text']),selected_utf8_bytes=len(projected['text'].encode('utf-8')),
        attached_characters_before=sum(len(r['text']) for _,r in before),attached_characters_after=size,attachment_character_limit=64000,
        accounting_before=estimate(model,before),accounting_after=estimate(model,after),
        preview_text_characters=min(8000,len(projected['text'])),preview_text_omitted=max(0,len(projected['text'])-8000),
        scope='Attachment-component estimate only, not whole-request fullness or provider usage. Full source remains immutable; no file/image fetch. Reference destination does not inject text.')
    if options.get('op')=='apply_attachment':
        if any(options[key]!=preview[key] for key in ('expected_version','source_digest','preview_hash')):raise ValueError('Attachment preview is stale or differs; preview again.')
        if not preview['can_apply']:raise ValueError('Attached source text exceeds 64,000 characters; no partial attachment.')
    return preview,proposed,projected['text'][:8000]


def preview(store,options,model,check=lambda:None):
    with store.lock,RecordingGate(store.root):
        store._state=None;check();result,_,text=plan(store,store._load(),options,model);check()
        return result,text
