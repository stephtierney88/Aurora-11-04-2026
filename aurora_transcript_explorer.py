"""Version-fenced archive browsing and explicit metadata edits; no prompt mutation."""
import json
from pathlib import Path
import sys

from aurora_execution_history import ordinary
from aurora_execution_history_job import HistoryJob
from aurora_transcript_archive import TranscriptArchive, identity
from aurora_transcript_catalog import search_segments
from aurora_transcript_metadata import MetadataEditor,FIELDS
from aurora_transcript_references import RangeReferences
from aurora_transcript_navigation import preview_navigation
from aurora_transcript_navigation_store import NavigationStore
from aurora_transcript_storage import storage_inventory
from aurora_transcript_storage_inspection import inspect_storage_entry
from aurora_navigation_card import preview_archive_navigation
from aurora_navigation_search import search_archive_candidates
from aurora_selective_read import read_archive_portion

PAGE_BYTES=128*1024


class TranscriptJob(HistoryJob):
    WORKER_NAME='aurora_transcript_explorer.py'
    REQUEST_LIMIT=128*1024

    def cancel(self,reason='cancelled'):
        if self.result is not None:return dict(self.result)
        result=super().cancel(reason)
        if self.request.get('operation') in ('metadata_apply','navigation_publish'):
            result.update(status='uncertain',edit_id=self.request.get('edit_id'),replay_allowed=False,
                scope='Inspect this edit ID; cancellation cannot prove whether metadata was published.')
            self.result=result
        elif self.request.get('operation')=='reference_publish':
            result.update(status='uncertain',reference_id=self.request.get('preview_hash'),
                scope='Inspect this exact reference ID; cancellation cannot prove whether it was published.')
            self.result=result
        return dict(result)


def catalog_identity(filename):
    if not isinstance(filename,str) or not filename.startswith('catalog-') or not filename.endswith('.json'):
        raise ValueError('Select a sealed catalog-BOUNDARY_ID.json file.')
    cid=filename[8:-5];identity(cid)
    if filename!='catalog-'+cid+'.json':raise ValueError('Invalid catalogue filename.')
    return cid


def presence(path):
    try:ordinary(path);return 'present_unverified'
    except FileNotFoundError:return 'missing'
    except OSError:return 'unavailable'
    except ValueError:return 'unsafe'


def browse(root,request):
    """Explicit catalogue metadata or one verified page; every page retains its version."""
    if not isinstance(request,dict):raise ValueError('Expected a request object.')
    common={'operation','catalog_file','expected_version','write_id'}
    operation=request.get('operation')
    options={'catalog':{'query','match','start','end','offset','limit'},'read':{'segment_id','representation','after','limit'},
        'selective_read':{'segment_id','start_seq','end_seq','representation','max_bytes'},
        'message_search':{'options'},'message_evidence':{'evidence_link'},
        'discovery_preview':{'segment_ids','options'},
        'discovery_search':{'segment_ids','query','match'},
        'storage_inventory':{'expected_inventory_version','family','attention_only','offset','limit'},
        'storage_inspect':{'expected_inventory_version','entry_name'},
        'metadata_preview':{'segment_id','changes'},'metadata_apply':{'segment_id','changes','edit_id','preview_hash'},'metadata_status':{'edit_id'},
        'reference_preview':{'segment_id','start_seq','end_seq','representation','metadata','read_evidence'},
        'reference_publish':{'segment_id','start_seq','end_seq','representation','metadata','preview_hash','read_evidence'},'reference_inspect':{'reference_id'},
        'navigation_preview':{'draft','kind','item_id','query','match','segment_id','start_seq','end_seq','offset','limit'},
        'navigation_current':set(),'navigation_revision':{'revision_id'},'navigation_status':{'edit_id'},
        'navigation_browse':{'revision_id','kind','item_id','query','match','segment_id','start_seq','end_seq','offset','limit'},
        'navigation_publish_preview':{'draft','expected_navigation_version'},
        'navigation_publish':{'draft','expected_navigation_version','edit_id','preview_hash'}}
    if operation not in options or set(request)-(common|options[operation]):raise ValueError('Unsupported archive browse operation/options.')
    if operation=='reference_inspect' and 'expected_version' in request:
        raise ValueError('Saved-reference inspection does not revalidate the current catalogue; omit expected_version.')
    cid=catalog_identity(request.get('catalog_file'));root=Path(root).absolute();ordinary(root,directory=True)
    archive=TranscriptArchive(root.parent,root)
    if operation in ('message_search','message_evidence'):
        from aurora_historical_search_commands import normalize_request
        from aurora_historical_search_views import normalize_link, search_view, inspect_evidence
        from aurora_transcript_message_search import search_archive_messages
        link=normalize_link(request.get('evidence_link')) if operation=='message_evidence' else None
        query=link['query'] if link else normalize_request(request.get('options'))
        if query['expected_version']!=request.get('expected_version'):
            raise ValueError('Historical search/evidence must match the displayed catalogue version.')
        if link:return dict(inspect_evidence(archive,cid,link),operation=operation)
        result=search_archive_messages(archive,cid,query['segment_id'],expected_version=query['expected_version'],
            start_seq=query['start_seq'],end_seq=query['end_seq'],representation=query['representation'],
            options={k:query[k] for k in ('semantics','filters','offset','limit')})
        if query['expected_query_version'] is not None and query['expected_query_version']!=result['query_version']:
            raise ValueError('Historical search query changed; restart explicitly at offset 0.')
        return dict(search_view(result),operation=operation,raw_result=result)
    if operation=='selective_read':
        required={'expected_version','segment_id','start_seq','end_seq'}
        if not required <= set(request):raise ValueError('Selective reads require source/version and exact range.')
        return dict(read_archive_portion(archive,cid,request['segment_id'],expected_version=request['expected_version'],
            **{key:request[key] for key in options[operation]-{'segment_id'} if key in request}),operation=operation)
    if operation=='discovery_search':
        if request.get('expected_version') is None:raise ValueError('Navigation search requires the displayed catalogue version.')
        return dict(search_archive_candidates(archive,cid,request.get('segment_ids'),
            expected_version=request['expected_version'],query=request.get('query'),match=request.get('match','all')),operation=operation)
    if operation=='discovery_preview':
        if request.get('expected_version') is None:raise ValueError('Navigation cards require the displayed catalogue version.')
        return dict(preview_archive_navigation(archive,cid,request.get('segment_ids'),
            expected_version=request['expected_version'],options=request.get('options')),operation=operation)
    if operation=='storage_inspect':
        result=inspect_storage_entry(archive,cid,request.get('entry_name'),expected_catalog=request.get('expected_version'),
            expected_inventory=request.get('expected_inventory_version'))
        return dict(result,operation=operation)
    if operation=='storage_inventory':
        result=storage_inventory(archive,cid,expected_catalog=request.get('expected_version'),
            expected_inventory=request.get('expected_inventory_version'),
            **{key:request[key] for key in ('family','attention_only','offset','limit') if key in request})
        return dict(result,operation=operation)
    if operation.startswith('navigation_') and operation!='navigation_preview':
        store=NavigationStore(archive)
        if operation=='navigation_browse':
            result=store.browse(cid,expected_catalog=request.get('expected_version'),
                **{key:request[key] for key in options[operation] if key in request})
        elif operation in ('navigation_current','navigation_revision','navigation_status'):
            if 'expected_version' in request:raise ValueError('Navigation inspection does not fence the catalogue; omit expected_version.')
            if operation=='navigation_current':result=store.current(cid)
            elif operation=='navigation_revision':result=store.revision(cid,request.get('revision_id'))
            else:result=store.status(cid,request.get('edit_id'))
        else:
            if 'expected_navigation_version' not in request:raise ValueError('Supply expected_navigation_version explicitly; null means no current navigation.')
            args={};method=store.preview
            if operation=='navigation_publish':
                method=store.publish;args=dict(edit_id=request.get('edit_id'),preview_hash=request.get('preview_hash'))
            result=method(cid,request.get('expected_version'),request['expected_navigation_version'],request.get('draft'),**args)
        return dict(result,operation=operation,conversation_id=cid)
    if operation.startswith('reference_'):
        references=RangeReferences(archive)
        if operation=='reference_inspect':
            result=references.inspect(request.get('reference_id'))
            if result['selection']['conversation_id']!=cid:raise ValueError('Reference belongs to another catalogue.')
        else:
            args=dict(representation=request.get('representation','plain'),metadata=request.get('metadata'))
            if 'read_evidence' in request:args['read_evidence']=request['read_evidence']
            method=references.preview
            if operation=='reference_publish':method=references.publish;args['preview_hash']=request.get('preview_hash')
            result=method(cid,request.get('segment_id'),request.get('expected_version'),request.get('start_seq'),request.get('end_seq'),**args)
        return dict(result,operation=operation)
    if operation.startswith('metadata_'):
        editor=MetadataEditor(archive)
        if operation=='metadata_status':result=editor.status(cid,request.get('edit_id'))
        else:
            args=dict(segment_id=request.get('segment_id'))
            method=editor.preview
            if operation=='metadata_apply':
                method=editor.apply;args.update(edit_id=request.get('edit_id'),preview_hash=request.get('preview_hash'))
            result=method(cid,request.get('expected_version'),request.get('changes'),**args)
        return dict(result,operation=operation)
    snapshot=archive.catalog(cid);version=snapshot['version'];expected=request.get('expected_version')
    if expected is not None and expected!=version:raise ValueError('Catalogue changed. Refresh metadata and select the segment again.')
    if operation=='navigation_preview':
        if expected is None:raise ValueError('Navigation preview requires the displayed catalogue version.')
        result=preview_navigation(snapshot['catalog'],request.get('draft'),
            **{key:request[key] for key in options[operation]-{'draft'} if key in request})
        return dict(result,operation=operation,catalog_version=version,conversation_id=cid)
    if operation=='catalog':
        result=search_segments(snapshot['catalog'],request.get('query',''),match=request.get('match','all'),
            start=request.get('start'),end=request.get('end'),offset=request.get('offset',0),limit=request.get('limit',20))
        segments={s['segment_id']:s for s in snapshot['catalog']['segments']}
        for card in result['hits']:
            link=card.get('transcript_export');sid=card['handle']['segment_id']
            card['editable_metadata']={k:segments[sid][k] for k in FIELDS}
            card['presence']={'plain':presence(root/(sid+'.jsonl')) if link else 'not_registered',
                              'gzip':presence(root/(sid+'.jsonl.gz')) if link and link.get('gzip_copy') else 'not_registered'}
        return dict(status='ok',operation=operation,catalog_version=version,conversation_id=cid,
            title=snapshot['catalog']['title'],editable_metadata={k:snapshot['catalog'][k] for k in (*FIELDS,'project_id')},**result)
    if expected is None:raise ValueError('Verified reads require the displayed catalogue version.')
    result=archive.read_segment(cid,request.get('segment_id'),after=request.get('after',0),limit=request.get('limit',20),
        max_bytes=PAGE_BYTES,representation=request.get('representation','plain'))
    if result['catalog_version']!=expected:raise ValueError('Catalogue changed during read. Refresh metadata before retrying.')
    return dict(result,status='ok',operation=operation,body_page_bytes_limit=PAGE_BYTES,
                scope='Verified historical events only; no prompt attachment, restoration or execution.')


def worker(root):
    request=None
    try:
        raw=sys.stdin.buffer.read(TranscriptJob.REQUEST_LIMIT+1)
        if len(raw)>TranscriptJob.REQUEST_LIMIT:raise ValueError('Archive request exceeds byte bound.')
        request=json.loads(raw);result=browse(root,request)
    except (OSError,ValueError,TimeoutError,RecursionError) as error:
        result=dict(status='error',error=str(error),scope='Operation rejected. Active history and sealed bodies are unchanged.')
        if isinstance(request,dict) and request.get('operation') in ('metadata_apply','navigation_publish'):
            result.update(status='uncertain',edit_id=request.get('edit_id'),replay_allowed=False,
                scope='Apply did not return a verified receipt. Inspect the edit ID and current metadata before any new edit.')
        elif isinstance(request,dict) and request.get('operation')=='reference_publish':
            result.update(status='uncertain',reference_id=request.get('preview_hash'),
                scope='Inspect this exact reference ID before an explicit retry. Nothing was attached to active context.')
    print(json.dumps(result,ensure_ascii=True))


if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='--worker':raise SystemExit('Use the Control Panel archive browser or explicit archive CLI.')
    worker(sys.argv[2])
