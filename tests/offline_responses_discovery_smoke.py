"""Compose discovery/selective reads with the existing retained-Responses contract.

The original chain-transition fixture remains unchanged. This extension inserts
real metadata discovery/read stages before its selections and additional read
failure/cancellation boundaries; it does not contact a provider or resume a GUI.
"""
import json

import offline_responses_navigation_smoke as baseline

DISCOVERY = r'''
from aurora_navigation_search import search_workspace_candidates,search_archive_candidates
from aurora_selective_read import read_workspace_portion,read_archive_portion

manual_workspace_preview=preview_workspace_navigation
manual_archive_preview=preview_archive_navigation
discovery_reads=[]

def record_read(kind,manual,discovered,read):
    check(kind+' discovered and manual preview identical',manual==discovered)
    check(kind+' exact read source and version',read['source']==discovered['source'])
    check(kind+' read content is never automatically included',not read['actual_inclusion'] and read['external_targets_opened']==0)
    discovery_reads.append(dict(kind=kind,source=read['source'],handle=read['handle'],selection=read['selection'],
        content_sha256=read['content_sha256'],coverage=read['coverage'],navigation_sha256=discovered['text_sha256']))
    return discovered

def preview_workspace_navigation(store,ids,**kwargs):
    manual=manual_workspace_preview(store,ids,**kwargs);version=manual['source']['version']
    found=search_workspace_candidates(store,ids,expected_version=version,query='navigation')
    check('workspace exact search candidate set',set(found['candidate_ids'])==set(ids))
    discovered=manual_workspace_preview(store,found['candidate_ids'],expected_version=version)
    read=read_workspace_portion(store,ids[0],expected_version=version,start=3,end=17)
    check('workspace selective body matches legacy slice',read['content']['text']==store.read(ids[0])['text'][3:17])
    return record_read('workspace',manual,discovered,read)

def preview_archive_navigation(archive,cid,ids,**kwargs):
    manual=manual_archive_preview(archive,cid,ids,**kwargs);version=manual['source']['version']
    found=search_archive_candidates(archive,cid,ids,expected_version=version,query='navigation')
    check('archive exact search candidate set',set(found['candidate_ids'])==set(ids))
    discovered=manual_archive_preview(archive,cid,found['candidate_ids'],expected_version=version)
    handle=discovered['cards'][0]['handle'];first=handle['start_seq']
    read=read_archive_portion(archive,cid,ids[0],expected_version=version,start_seq=first,end_seq=first)
    check('archive selective body matches legacy page',read['content']['events']==archive.read_segment(cid,ids[0],after=first-1,limit=1)['events'])
    return record_read('archive',manual,discovered,read)
'''

READ_FAILURES = r'''
    # Reads are operator inspection. A failed/cancelled read cannot consume a
    # queued one-turn effort, reset inherited history, or invoke the provider.
    chain=copy.deepcopy(runtime.RESPONSES_REASONING.snapshot());count=len(packets)
    operator('SET_NEXT_REASONING_EFFORT(high,read-boundary)')
    plan=copy.deepcopy(runtime.get_next_inference_plan_snapshot())
    try:read_workspace_portion(store,a['id'],expected_version=pa['source']['version'],start=0,end=20,max_bytes=1)
    except ValueError:pass
    else:raise AssertionError('Too-small read bound must reject')
    def cancel_read():raise runtime.WorkCancelled('cancelled selected read')
    try:read_workspace_portion(store,a['id'],expected_version=pa['source']['version'],start=0,end=20,check=cancel_read)
    except runtime.WorkCancelled:pass
    else:raise AssertionError('Read cancellation must propagate')
    check('read failures preserve provider chain and queued effort',runtime.RESPONSES_REASONING.snapshot()==chain and runtime.get_next_inference_plan_snapshot()==plan and len(packets)==count)
    check('read failures preserve originals',files()==originals)
    send(pa,'Continue after read failure',linked=True,effort='high')
    send(pa,'Restore low after read failure',linked=True)
'''


def replace_once(text,old,new):
    if text.count(old)!=1:raise AssertionError('Baseline fixture changed; review the extension seam: '+old)
    return text.replace(old,new,1)


def build_fixture():
    scenario=replace_once(baseline.SCENARIOS,'proof={}\ntry:',DISCOVERY+'\nproof={}\ntry:')
    scenario=replace_once(scenario,"archive.seal('fixture')","archive.seal('fixture',metadata=dict(segment_title='Navigation archive'))")
    marker="    setting(configured(pa));send(pa,'Re-enable selected navigation')\n"
    scenario=replace_once(scenario,marker,marker+READ_FAILURES)
    scenario=replace_once(scenario,"proof=dict(status='passed',check_count=len(checks),checks=checks,fake_requests=len(packets),",
        "proof=dict(status='passed',check_count=len(checks),checks=checks,fake_requests=len(packets),discovery_reads=discovery_reads,")
    return baseline.CONTRACT_IMPORT_GUARD+baseline.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+baseline.lifecycle.SETUP+scenario


def run_smoke():
    original=baseline.harness.FIXTURE
    try:
        baseline.harness.FIXTURE=build_fixture()
        return baseline.harness.run_smoke()
    finally:baseline.harness.FIXTURE=original


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
