"""Mixed export/gzip/reference interruption and inventory invalidation qualification.

Uses only an owned synthetic journal/archive and hidden bounded child processes.
No GUI, provider, input, capture, source retirement or automatic recovery.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from offline_transcript_recovery_soak import Children, fingerprint, archive_at, CRASH_EXIT
from aurora_transcript_archive import TranscriptArchive, publish_file
from aurora_transcript_metadata import MetadataEditor
from aurora_transcript_references import RangeReferences
from aurora_transcript_store import TranscriptStore, canonical
from aurora_transcript_storage import storage_inventory
import aurora_transcript_storage_inspection as inspection

CID='publication-soak'


def invoke(archive, request):
    family=request['family']
    if family=='seal':return archive.seal(CID,request['start'],request['end'])
    if family=='gzip':return archive.compress_segment(CID,request['sid'],publish=True,minimum_savings_percent=0)
    return RangeReferences(archive).publish(CID,request['sid'],request['version'],request['start'],request['end'],
        metadata=request['metadata'],preview_hash=request['reference_id'])


def deny_write(*_a,**_kw):raise AssertionError('Duplicate archive publication attempted a write.')


def worker(request):
    import aurora_transcript_archive as exports
    import aurora_transcript_references as references
    archive=archive_at(request['root']);mode=request['mode']
    if mode=='invoke':return invoke(archive,request)
    if mode=='metadata':
        editor=MetadataEditor(archive);version=archive.catalog(CID)['version']
        changes=dict(title=request['title']);plan=editor.preview(CID,version,changes)
        import uuid
        return editor.apply(CID,version,changes,edit_id=uuid.uuid4().hex,preview_hash=plan['request_hash'])
    if mode=='external_catalogue':
        # Deliberately ignores RecordingGate, inside this owned fixture only.
        catalog=archive.catalog_path(CID);value=json.loads(catalog.read_bytes());value['title']=request['title']
        publish_file(catalog,[(canonical(value)+'\n').encode('utf-8')],replace=True)
        return dict(status='external_change')
    if mode=='duplicates':
        exports.publish_file=references.publish_file=deny_write
        rows=[]
        for item in request['history']:
            result=invoke(archive,item)
            assert result['status']=='already_published',result
            rows.append(dict(family=item['family'],status=result['status']))
        return dict(status='audited',rows=rows)
    if mode=='crash':
        module=references if request['family']=='reference' else exports
        original=module.publish_file;point=request['point'];object_name=request['object_name']
        def crash_publish(path,*a,**kw):
            target=path.name==object_name
            if target and point=='staged':
                fsync=exports.os.fsync
                def after_fsync(fd):fsync(fd);os._exit(CRASH_EXIT)
                exports.os.fsync=after_fsync
            if target and point=='linked':
                link=exports.os.link
                def after_link(source,destination,*args,**kwargs):
                    result=link(source,destination,*args,**kwargs);os._exit(CRASH_EXIT)
                    return result
                exports.os.link=after_link
            result=original(path,*a,**kw)
            if (target and point=='object') or (path==archive.catalog_path(CID) and point=='catalogue'):os._exit(CRASH_EXIT)
            return result
        module.publish_file=crash_publish
        invoke(archive,request)
        raise AssertionError('Publication failpoint not reached.')
    raise ValueError('Unknown synthetic worker operation.')


def run(rounds=3,events_per_segment=64):
    if type(rounds) is not int or not 1<=rounds<=6:raise ValueError('Use 1..6 rounds.')
    if type(events_per_segment) is not int or not 32<=events_per_segment<=128:raise ValueError('Use 32..128 events per segment.')
    started=time.monotonic();children=Children(__file__);checks=[];history=[];cases=[]
    temp=tempfile.TemporaryDirectory(prefix='.aurora-publication-soak-',dir=ROOT);scratch=Path(temp.name).resolve()
    assert ROOT.resolve() in scratch.parents
    proof=dict(status='failed',fixture_path=str(scratch),provider_calls=0,native_input_capture_calls=0)
    def check(name,condition):
        assert condition,name
        checks.append(name)
    def rejects_stale(archive,snapshot,*,inspect_name=None):
        try:
            if inspect_name:
                inspection.inspect_storage_entry(archive,CID,inspect_name,expected_catalog=snapshot['catalog_version'],expected_inventory=snapshot['inventory_version'])
            else:
                storage_inventory(archive,CID,offset=2,limit=2,expected_catalog=snapshot['catalog_version'],expected_inventory=snapshot['inventory_version'])
        except ValueError as error:check('stale operation gives changed-version error','changed' in str(error).lower())
        else:raise AssertionError('Stale inventory/selection admitted.')
    try:
        total_events=8+rounds*4*events_per_segment
        store=TranscriptStore(scratch/'journal');archive=TranscriptArchive(store.root)
        for n in range(total_events):store.append(CID,'test',dict(text=('synthetic event '+str(n)+' ')*20))
        baseline=archive.seal(CID,1,8)['segment']['handle']['segment_id']
        journal_before=fingerprint(store.root);base=dict(root=str(archive.root));expected_pending=0
        originals={}
        def remember_originals():
            for p in archive.root.iterdir():
                if p.name.endswith(('.jsonl','.jsonl.gz','.pending')) or p.name.startswith('transcript-reference-'):
                    originals.setdefault(p.name,p.read_bytes())
        def check_originals():
            check('prior immutable and staged bytes preserved',all((archive.root/name).read_bytes()==raw for name,raw in originals.items()))
        remember_originals()
        for cycle in range(rounds):
            for index,point in enumerate(('staged','linked','object','catalogue')):
                if time.monotonic()-started>240:raise TimeoutError('Publication qualification exceeded 240 seconds.')
                start=9+(cycle*4+index)*events_per_segment;end=start+events_per_segment-1
                sid=archive.preview(CID,start,end)['header']['segment_id']
                requests=[dict(**base,family='seal',start=start,end=end,sid=sid,object_name=sid+'.jsonl'),
                          dict(**base,family='gzip',sid=sid,object_name=sid+'.jsonl.gz')]
                for family_index in range(3):
                    if family_index==2:
                        version=archive.catalog(CID)['version'];labels=dict(title=f'cycle {cycle} {point}')
                        candidate=RangeReferences(archive).preview(CID,sid,version,start,start+3,metadata=labels)
                        request=dict(**base,family='reference',sid=sid,version=version,start=start,end=start+3,
                            metadata=labels,reference_id=candidate['reference_id'],object_name=Path(candidate['reference_file']).name)
                        failure_point='object' if point=='catalogue' else point
                    else:request=requests[family_index];failure_point=point
                    snapshot=storage_inventory(archive,CID,limit=2);before=fingerprint(archive.root)
                    children.run(dict(request,mode='crash',point=failure_point),CRASH_EXIT)
                    object_path=archive.root/request['object_name'];object_exists=object_path.exists()
                    check('object presence matches crash boundary',object_exists==(failure_point!='staged'))
                    new_pending=set(p.name for p in archive.root.glob('*.pending'))-set(before)
                    pending_expected=failure_point in ('staged','linked');expected_pending+=int(pending_expected)
                    check('only expected staging remains',len(new_pending)==int(pending_expected))
                    if failure_point=='linked':
                        check('linked staging and immutable object share exact file identity',os.path.samefile(object_path,archive.root/next(iter(new_pending))))
                    check_originals();rejects_stale(archive,snapshot)
                    current=storage_inventory(archive,CID,limit=100)
                    row=next((r for r in current['hits'] if r['name']==request['object_name']),None)
                    # Lookup by a fresh filtered page once later generations exceed100 rows.
                    if object_exists and row is None:
                        family='reference' if request['family']=='reference' else 'segment_plain' if request['family']=='seal' else 'segment_gzip'
                        rows=storage_inventory(archive,CID,family=family,limit=100)['hits']
                        row=next(r for r in rows if r['name']==request['object_name'])
                    if request['family']!='reference' and object_exists:
                        expected_relation='declared_by_selected_catalogue' if failure_point=='catalogue' else 'not_in_selected_catalogue'
                        check('object existence does not imply catalogue linkage',row['catalogue_relation']==expected_relation)
                        result=inspection.inspect_storage_entry(archive,CID,request['object_name'],expected_catalog=current['catalog_version'],expected_inventory=current['inventory_version'])
                        check('unlisted object is not promoted to verified catalogue content',result['status']==('inspected' if failure_point=='catalogue' else 'unsupported_inspection'))
                    if request['family']=='reference' and object_exists:
                        result=RangeReferences(archive).inspect(request['reference_id'])
                        check('completed reference verifies independently of return receipt',result['status']=='verified' and result['reference_verified'])
                    frozen=object_path.read_bytes() if object_exists else None
                    pending_before={name:(archive.root/name).read_bytes() for name in new_pending}
                    recovered=children.run(dict(request,mode='invoke'))
                    expected=('already_published' if object_exists else 'published') if request['family']=='reference' else (
                        'published' if failure_point=='staged' else 'already_published' if failure_point=='catalogue' else 'linked_existing_object')
                    check('explicit repeat uses existing verified-object contract',recovered['status']==expected)
                    check('repeat preserves existing complete object',frozen is None or object_path.read_bytes()==frozen)
                    check('repeat never sweeps preexisting staging',all((archive.root/name).read_bytes()==raw for name,raw in pending_before.items()))
                    history.append(request);remember_originals()
                    cases.append(dict(cycle=cycle+1,family=request['family'],point=failure_point,result=recovered['status']))
                plain=archive.read_segment(CID,sid,after=end,limit=1,max_bytes=1,representation='plain')
                compressed=archive.read_segment(CID,sid,after=end,limit=1,max_bytes=1,representation='gzip')
                check('both representations verify same full source range',plain['sha256']==compressed['sha256'] and plain['source_snapshot']['event_count']==events_per_segment and not plain['events'] and not compressed['events'])
            before=fingerprint(archive.root);audited=children.run(dict(**base,mode='duplicates',history=history))
            check('fresh historical duplicates cannot rewrite published objects',len(audited['rows'])==len(history) and before==fingerprint(archive.root))
            check_originals()
        # Separate real writers invalidate both kinds of version fence.
        snapshot=storage_inventory(archive,CID,limit=2)
        children.run(dict(**base,mode='metadata',title='cooperating writer update'))
        rejects_stale(archive,snapshot);rejects_stale(archive,snapshot,inspect_name=baseline+'.jsonl')
        snapshot=storage_inventory(archive,CID,limit=2);version=snapshot['catalog_version']
        labels=dict(title='directory-only version change');candidate=RangeReferences(archive).preview(CID,baseline,version,1,2,metadata=labels)
        children.run(dict(**base,mode='invoke',family='reference',sid=baseline,version=version,start=1,end=2,
            metadata=labels,reference_id=candidate['reference_id']))
        check('reference publication leaves catalogue version unchanged',archive.catalog(CID)['version']==version)
        rejects_stale(archive,snapshot);rejects_stale(archive,snapshot,inspect_name=baseline+'.jsonl')
        # A fixture writer ignores the gate during a selected verification; post-read fence rejects.
        snapshot=storage_inventory(archive,CID);original_inspect=inspection._inspect
        def change_during_inspection(*a,**kw):
            result=original_inspect(*a,**kw)
            children.run(dict(**base,mode='external_catalogue',title='uncooperative writer during inspection'))
            return result
        with patch.object(inspection,'_inspect',change_during_inspection):
            rejects_stale(archive,snapshot,inspect_name=baseline+'.jsonl')
        check('external catalogue edit preserved',archive.catalog(CID)['catalog']['title']=='uncooperative writer during inspection')
        check_originals();check('source journal bytes unchanged',journal_before==fingerprint(store.root))
        staging=storage_inventory(archive,CID,family='staging',limit=100)
        check('all pending ownership remains unknown',staging['total']==expected_pending and all(r['conversation_scope']=='unknown_without_content_inspection' for r in staging['hits']))
        proof.update(status='passed',rounds=rounds,source_events=total_events,events_per_segment=events_per_segment,
            interrupted_publications=len(cases),cases=cases,retained_staging_candidates=expected_pending,
            preserved_objects=len(originals),preserved_bytes=sum(map(len,originals.values())),check_count=len(checks),checks=checks,
            limitations=['Controlled process-loss boundaries and specific observable external changes; not power-loss proof.',
                'Stat manifests are not content hashes or general protection against uncooperative writers.',
                'Explicit verified-object repeats tested; no automatic repair/replay/source retirement.'])
    except BaseException as error:
        proof.update(error_type=type(error).__name__,error=str(error),check_count=len(checks),checks=checks)
        raise
    finally:
        children.close();proof['children']=children.evidence();temp.cleanup()
        proof.update(duration_seconds=time.monotonic()-started,all_owned_children_exited=all(r['exit_code'] is not None for r in proof['children']),
            fixture_removed=not scratch.exists(),retained_resources=[])
        run.last_proof=proof
    return proof


if __name__=='__main__':
    if '--worker' in sys.argv:print(json.dumps(worker(json.load(sys.stdin))))
    else:
        parser=argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--rounds',type=int,default=3);parser.add_argument('--events-per-segment',type=int,default=64)
        parser.add_argument('--output',type=Path);args=parser.parse_args()
        try:result=run(args.rounds,args.events_per_segment)
        finally:
            if args.output and hasattr(run,'last_proof'):args.output.write_text(json.dumps(run.last_proof,indent=2),encoding='utf-8')
        print(json.dumps({k:result[k] for k in ('status','rounds','source_events','interrupted_publications','check_count','duration_seconds','all_owned_children_exited','fixture_removed')}))
