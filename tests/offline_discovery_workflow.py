"""Matched discovery/read/inclusion/accounting paths through a guarded real runtime."""
import json
import offline_continuation_smoke as continuation

SETUP=continuation.SCENARIOS.split('proof = {}',1)[0]
SCENARIOS=r'''
import copy
from unittest.mock import patch
import aurora_execution_evidence as evidence
from aurora_navigation_search import search_workspace_candidates, search_archive_candidates
from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
from aurora_navigation_context import configuration_from_preview, DEFAULT_CONFIG
from aurora_selective_read import read_workspace_portion, read_archive_portion
from aurora_summary_runtime import workspace
from aurora_summary_context import encode_command
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_control_plane import append_bridge_request
from aurora_context_accounting import inspect_payload

packets=[];comparisons=[];proof={}
def measured_provider(packet,token):
    token.check();evidence.instrumented();evidence.attempt(packet['payload'],'chat_completions','api_key')
    packets.append(copy.deepcopy(packet['payload']))
    body=dict(model='fixture-provider',usage=dict(prompt_tokens=1234,completion_tokens=20),choices=[dict(message=dict(content='Fixture complete.'))])
    evidence.response(status=200,body=body)
    return SimpleNamespace(status_code=200,json=lambda:body),'api_key','guarded fixture'

runtime.perform_model_http_request=measured_provider
runtime.RUNTIME_SETTING_LOCKS['execution']=runtime.RUNTIME_SETTING_LOCKS['live']=False
runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
runtime.CONTEXT_ACCOUNTING_MODE='request';runtime.INIT_DELIVERY_MODE='system_once';runtime.init_prompt=unique_init
runtime.TASK_CONTINUATION_MODE='bounded';runtime.TASK_MAX_MODEL_TURNS=100;runtime.TASK_MAX_SECONDS=300
store=workspace(runtime);journal=TranscriptStore(Path.cwd()/'workflow-journal');archive=TranscriptArchive(journal.root)

def setting(config):
    receipt=operator('SET_NAVIGATION_CONTEXT('+config+')')
    check('shared navigation setting accepted',receipt['success'])

def turn(preview,label,body=None):
    before=len(packets);input_turn(label)
    check(label+' dispatched once',len(packets)==before+1 and runtime.runtime_state['last_model_turn_status']=='success')
    payload=packets[-1];record=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest'];wire=record['wire']
    nav=record['assembled']['navigation_context']
    rows=[m for m in payload['messages'] if 'aurora_navigation_card_v1' in str(m.get('content',''))]
    check(label+' exact single navigation block' if preview else label+' no navigation block',
          rows==[dict(role='user',content=preview['text'])] if preview else not rows)
    if preview:
        check(label+' exact source and digest accounted',nav['source']==preview['source'] and nav['text_sha256']==preview['text_sha256'] and nav['assembled'])
        check(label+' read content is not a card','BODY_ONLY_' not in preview['text'])
    check(label+' accounting sees every wire message',wire['messages']==len(payload['messages']))
    measured=inspect_payload(payload)
    check(label+' whole payload estimate independently agrees',wire['text_tokens']==measured['text_tokens'])
    if body is None:check(label+' reading did not attach bodies','BODY_ONLY_' not in json.dumps(payload))
    else:check(label+' full legacy attachment once',sum(body in str(m.get('content','')) for m in payload['messages'])==1 and 'attached_pinned' in wire['components'])
    check(label+' cards not accumulated in retained history',not any('aurora_navigation_card_v1' in str(m.get('content','')) for m in runtime.get_chat_history_store()))
    check(label+' provider usage separate from local estimate',record['usage']['input_tokens']==1234 and nav['provider_use']=='unknown')
    return copy.deepcopy(record)

try:
    records=[store.create('BODY_ONLY_'+str(n)+' 地図 😀 e\u0301 '+('saved text '*5000 if n==0 else 'Other body'),
                         'Matched target' if n==0 else 'Distractor',keywords=['needle'] if n==0 else ['other']) for n in range(2)]
    segments=[]
    for n in range(2):
        for i in range(4):journal.append('fixture','observation',dict(text='BODY_ONLY_ARCHIVE_'+str(n)+' '+str(i)))
        segments.append(archive.seal('fixture',n*4+1,n*4+4,metadata=dict(segment_title='Matched target' if n==0 else 'Distractor',segment_keywords=['needle'] if n==0 else ['other']))['segment']['handle']['segment_id'])
    setting(DEFAULT_CONFIG);turn(None,'baseline off')
    original={str(p):p.read_bytes() for root in (store.root,journal.root) for p in root.rglob('*') if p.is_file()}
    for kind in ('workspace','archive'):
        ids=[r['id'] for r in records] if kind=='workspace' else segments
        version=store.snapshot()['version'] if kind=='workspace' else archive.catalog('fixture')['version']
        found=(search_workspace_candidates(store,ids,expected_version=version,query='needle') if kind=='workspace' else
               search_archive_candidates(archive,'fixture',ids,expected_version=version,query='needle'))
        check(kind+' discovery picks exact known metadata candidate',found['candidate_ids']==[ids[0]] and not found['actual_inclusion'] and found['coverage']['source_bodies_read']==0)
        manual=(preview_workspace_navigation(store,[ids[0]],expected_version=version) if kind=='workspace' else preview_archive_navigation(archive,'fixture',[ids[0]],expected_version=version))
        selected=(preview_workspace_navigation(store,found['candidate_ids'],expected_version=found['source']['version']) if kind=='workspace' else
                  preview_archive_navigation(archive,'fixture',found['candidate_ids'],expected_version=found['source']['version']))
        check(kind+' discovered preview equals explicit manual preview',selected==manual)
        configurations=[configuration_from_preview(p) for p in (manual,selected)]
        check(kind+' identical setting contract',configurations[0]==configurations[1])
        setting(configurations[0]);baseline=turn(manual,kind+' manual selection')
        if kind=='workspace':
            read=read_workspace_portion(store,ids[0],expected_version=version,start=5,end=100)
            expected=store.read(ids[0])['text'][5:100]
            check('workspace read equals legacy exact Unicode slice',read['content']['text']==expected and not read['coverage']['complete_source'])
        else:
            read=read_archive_portion(archive,'fixture',ids[0],expected_version=version,start_seq=2,end_seq=3)
            expected=archive.read_segment('fixture',ids[0],after=1,limit=2)['events']
            check('archive read equals legacy event page',read['content']['events']==expected and not read['coverage']['complete_source'])
        check(kind+' read retains source and cannot activate context',read['source']==selected['source'] and not read['actual_inclusion'] and runtime.CONTEXT_NAVIGATION==configurations[0])
        setting(configurations[1]);observed=turn(selected,kind+' discovered and read')
        check(kind+' matched navigation accounting',baseline['wire']['components']['navigation_card']==observed['wire']['components']['navigation_card'])
        comparisons.append(dict(kind=kind,source=read['source'],selection=read['selection'],content_sha256=read['content_sha256'],
                                navigation_sha256=selected['text_sha256'],component=observed['wire']['components']['navigation_card'],matched=True))
        # Inspector reads do not modify mutation identity, scheduler or settings.
        text='SET_NAVIGATION_CONTEXT('+configurations[1]+')';rid='workflow-'+kind
        append_bridge_request(Path.cwd(),text,raw=True,client_id='workflow',request_id=rid);runtime.poll_external_inbox_messages();drain()
        append_bridge_request(Path.cwd(),text,raw=True,client_id='workflow',request_id=rid);runtime.poll_external_inbox_messages();drain()
        decision=runtime.get_mutation_admission_journal().reserve(text,client_id='workflow',request_id=rid)
        check(kind+' original envelope duplicate remains terminal',decision['decision']=='duplicate_terminal')
        conflict=runtime.get_mutation_admission_journal().reserve('SET_NAVIGATION_CONTEXT('+DEFAULT_CONFIG+')',client_id='workflow',request_id=rid)
        check(kind+' changed payload remains conflict',conflict['decision']=='request_conflict' and runtime.CONTEXT_NAVIGATION==configurations[1])
        frozen=copy.deepcopy(runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']);before=len(packets)
        with patch.object(runtime,'prepare_navigation',side_effect=runtime.WorkCancelled('workflow cancellation')):input_turn('Cancel before inclusion')
        check(kind+' cancellation preserves prior evidence',len(packets)==before and runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']==frozen)
        turn(selected,kind+' explicit retry')
        retained=json.loads(configurations[1]);retained['mode']='off';setting(json.dumps(retained));turn(None,kind+' off retains configuration')
        check(kind+' off keeps the chosen identity',json.loads(runtime.CONTEXT_NAVIGATION)['selection']==[ids[0]])
        setting(DEFAULT_CONFIG)
    check('all discovery and read paths preserve originals',original=={str(p):p.read_bytes() for root in (store.root,journal.root) for p in root.rglob('*') if p.is_file()})
    # The existing explicit attachment path includes the full saved source, never an implicit read excerpt.
    sid=records[0]['id'];old_preview=preview_workspace_navigation(store,[sid]);setting(configuration_from_preview(old_preview))
    receipt=operator(encode_command('CONTEXT_SOURCE',op='attach',source_id=sid,destination='pinned',expected_version=store.snapshot()['version']))
    check('existing full-source attachment command succeeds',receipt['success'])
    before=len(packets);prior=copy.deepcopy(runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']);input_turn('Attachment changed index; stale navigation must stop.')
    check('attachment version change blocks stale card inclusion',len(packets)==before and runtime.runtime_state['last_navigation_context']['reason']=='source_unavailable_or_changed' and runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']==prior)
    full=store.read(sid)['text'];refreshed=preview_workspace_navigation(store,[sid]);setting(configuration_from_preview(refreshed));turn(refreshed,'explicit refresh plus full attachment',body=full)
    setting(DEFAULT_CONFIG);turn(None,'legacy attachment without navigation',body=full)
    check('native/network guards unused',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',checks=checks,comparisons=comparisons,request_count=len(packets),real_api_calls=0,native_input_capture_calls=0,
               scope='Matched selected components and full-request accounting; histories/timestamps may differ between turns. Reading never attaches an excerpt. Existing attachment includes full saved text.')
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False;runtime.set_agent_running(False);worker.join(2)
    assert not worker.is_alive() and not runtime.MODEL_IO.busy,'Owned workers did not stop'
Path('proof.json').write_text(json.dumps(dict(proof,owned_threads_stopped=True),indent=2),encoding='utf-8')
'''


def run_smoke():
    previous=continuation.harness.FIXTURE
    try:
        continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+SETUP+SCENARIOS
        return continuation.harness.run_smoke()
    finally:continuation.harness.FIXTURE=previous


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
