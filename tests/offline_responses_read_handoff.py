"""New model reads and explicit handoffs through a simulated retained provider."""
import json
import offline_responses_navigation_smoke as baseline

SCENARIOS=r'''
from aurora_attachment_views import options_from_read as workspace_options
from aurora_transcript_references import options_from_read as archive_options
from aurora_transcript_explorer import browse
from aurora_summary_context import encode_command
import aurora_selected_source_commands as selected_reads

runtime.TASK_CONTINUATION_MODE='bounded';runtime.TASK_MAX_MODEL_TURNS=100;runtime.TASK_MAX_SECONDS=300
runtime.READBACK_SCOPE='reviewed';runtime.READBACK_WAKE_ENABLED=True;runtime.COMMAND_DISCOVERY_CONTEXT=False
runtime.SELECTED_SOURCE_READS='selected'
OFF='{"mode":"off","responses_policy":"fresh_chain_on_change"}'

def effect(op,**options):return operator(encode_command('CONTEXT_SOURCE',op=op,**options))['history_command_results'][0]

def read_command(nav,sid,start,end):return f"READ_SELECTED_SOURCE({sid},{nav['source']['version']},{start},{end})"

def model_read(nav,sid,start,end,sentinel):
    setting(configured(nav));reply[0]='Executed Commands:\n'+read_command(nav,sid,start,end)
    count=len(packets);input_turn('Inspect this selected historical source.')
    result=recent[-1]['history_command_results'][0]
    check('model read has verified typed result',result['success'] and sentinel in json.dumps(result,ensure_ascii=False))
    chain=runtime.RESPONSES_REASONING.snapshot()['previous_response_id']
    task=runtime.TASK_CONTINUATION.snapshot()['task_id']
    reply[0]='Inspected the saved evidence.'
    check('readback continues without heartbeat screenshot',runtime.maybe_run_due_inference_turn());drain()
    readbacks=[m for m in packets[-1]['input'] if 'Command execution readbacks' in str(m.get('content',''))]
    check('linked wire carries one exact readback',len(packets)==count+2 and packets[-1]['previous_response_id']==chain and len(readbacks)==1 and sentinel in str(readbacks[0]))
    check('readback neither pins nor stays pending',not runtime.COMMAND_READBACKS.pending(task) and not any(sentinel in str(r) for r in runtime.get_chat_history_store()))
    check('readback consumed once without idle loop',not runtime.maybe_run_due_inference_turn())
    return result

def attachment_rows(messages):
    return [m for m in messages if str(m.get('content','')).startswith('Explicit pinned source:')]

def attach(options,request_id):
    p=effect('preview_attachment',**options)
    check('attachment preview succeeds without invalidating chain',p['success'] and runtime.RESPONSES_REASONING.snapshot()['status']=='ready')
    preview=p['attachment_preview'];args=dict(preview['selector'],**{k:preview[k] for k in ('expected_version','source_digest','preview_hash')})
    raw=encode_command('CONTEXT_SOURCE',op='apply_attachment',**args)
    append_bridge_request(Path.cwd(),raw,raw=True,client_id='responses-handoff157',request_id=request_id);runtime.poll_external_inbox_messages();drain()
    receipt=recent[-1]
    check('apply invalidates inherited session without reset',receipt['success'] and runtime.RESPONSES_REASONING.snapshot()['status']=='blocked')
    version=store.snapshot()['version'];before=runtime.RESPONSES_REASONING.snapshot()
    append_bridge_request(Path.cwd(),raw,raw=True,client_id='responses-handoff157',request_id=request_id);runtime.poll_external_inbox_messages();drain()
    journal=runtime.get_mutation_admission_journal()
    check('exact apply is terminal duplicate',journal.reserve(raw,client_id='responses-handoff157',request_id=request_id)['decision']=='duplicate_terminal' and store.snapshot()['version']==version and runtime.RESPONSES_REASONING.snapshot()==before)
    changed=encode_command('CONTEXT_SOURCE',op='apply_attachment',**dict(args,destination='reference'))
    check('changed apply under same identity conflicts',journal.reserve(changed,client_id='responses-handoff157',request_id=request_id)['decision']=='request_conflict')
    return p['text']

proof={}
try:
    store=workspace(runtime);source=store.create('UNREAD157|SELECTED157|TAIL157','Workspace handoff')
    nav=preview_workspace_navigation(store,[source['id']]);sid=source['id']
    receipt=model_read(nav,sid,10,21,'SELECTED157')
    options=workspace_options(receipt);before=copy.deepcopy(runtime.RESPONSES_REASONING.snapshot());count=len(packets)
    operator('SET_NEXT_REASONING_EFFORT(high,blocked-handoff)');queued=runtime.get_next_inference_plan_snapshot()
    with patch.object(selected_reads,'read_workspace_portion',side_effect=runtime.WorkCancelled('cancelled read')):
        operator(read_command(nav,sid,10,21))
    check('cancelled read preserves chain and queued effort',runtime.RESPONSES_REASONING.snapshot()==before and runtime.get_next_inference_plan_snapshot()==queued and len(packets)==count)
    check('invalid read preserves plan and session',not operator(read_command(nav,sid,0,999))['success'] and runtime.RESPONSES_REASONING.snapshot()==before and runtime.get_next_inference_plan_snapshot()==queued)
    body=attach(options,'workspace');setting(OFF);count=len(packets);input_turn('Blocked attachment must not spend queued effort.')
    check('blocked post-apply turn preserves one-turn override',len(packets)==count and runtime.get_next_inference_plan_snapshot()['reasoning_effort']=='high')
    operator('RESET_RESPONSES_SESSION()');reply[0]='Continue using the attached evidence.'
    send(None,'Workspace explicit reset',effort='high')
    check('initial chain gets exact excerpt once',len(attachment_rows(effective_contexts[-1]))==1 and attachment_rows(effective_contexts[-1])[0]['content'].endswith('SELECTED157') and 'UNREAD157' not in json.dumps(packets[-1]) and 'TAIL157' not in json.dumps(packets[-1]))
    send(None,'Workspace low continuation',linked=True)
    check('unchanged retained attachment is not appended twice',len(attachment_rows(effective_contexts[-1]))==1 and not attachment_rows(packets[-1]['input']))
    check('linked accounting leaves inherited body unknown','attached_pinned' not in runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['wire']['components'] and runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['wire']['inherited_context_unknown'])
    # Explicitly replace the workspace attachment with an exact archived event.
    journal_store=TranscriptStore(Path.cwd()/'handoff157-archive')
    journal_store.append('fixture','test',dict(text='ARCHIVE157_SELECTED'));journal_store.append('fixture','test',dict(text='ARCHIVE157_OMITTED'))
    archive=TranscriptArchive(journal_store.root);segment=archive.seal('fixture')['segment']['handle']['segment_id']
    archived=preview_archive_navigation(archive,'fixture',[segment]);read=model_read(archived,segment,1,1,'ARCHIVE157_SELECTED')
    args=archive_options(read);request={k:v for k,v in args.items() if k!='location'}
    before=runtime.RESPONSES_REASONING.snapshot();count=len(packets)
    rp=browse(archive.root,dict(request,operation='reference_preview'));saved=browse(archive.root,dict(request,operation='reference_publish',preview_hash=rp['preview_hash']))
    ap=effect('preview_archive_reference',path=saved['reference_file'])['archive_adoption']
    adopted=effect('adopt_archive_reference',**{k:ap[k] for k in ('path','expected_version','reference_digest','preview_hash')})
    check('publish and reference-only adoption preserve provider session',adopted['success'] and runtime.RESPONSES_REASONING.snapshot()==before and len(packets)==count)
    old=effect('preview_attachment',source_id=sid,destination='reference',mode='pointer')['attachment_preview']
    effect('apply_attachment',**old['selector'],**{k:old[k] for k in ('expected_version','source_digest','preview_hash')})
    check('detaching invalidates but does not delete provider history',runtime.RESPONSES_REASONING.snapshot()['status']=='blocked' and bool(retained))
    # The session is already blocked; prepare/apply are still operator controls.
    p=effect('preview_attachment',source_id=adopted['source_id'],destination='pinned',mode='full')['attachment_preview']
    effect('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    setting(OFF);operator('RESET_RESPONSES_SESSION()');send(None,'Archive replacement reset')
    attachments=attachment_rows(effective_contexts[-1])
    check('new chain includes archive without previous workspace source',len(attachments)==1 and 'ARCHIVE157_SELECTED' in attachments[0]['content'] and 'ARCHIVE157_OMITTED' not in json.dumps(packets[-1]) and 'SELECTED157' not in attachments[0]['content'])
    row=next(r for r in runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['wire']['rows'] if r.get('source_id')==adopted['source_id'])
    check('archive lineage reaches new-chain accounting',row['archive_reference_id']==saved['reference_id'] and row['archive_read_content_sha256']==args['read_evidence']['content_sha256'])
    send(None,'Archive continuation',linked=True)
    check('archive attachment inherited once',len(attachment_rows(effective_contexts[-1]))==1 and not attachment_rows(packets[-1]['input']))
    # Request uncertainty cannot be cleared by another handoff or by setting Off.
    before=runtime.RESPONSES_REASONING.snapshot();provider_mode[0]='cancel';reply[0]='Executed Commands:\nUPDATE_CONTEXT(LATE157)';input_turn('Cancel linked model request')
    check('cancelled model completion retains committed identity and uncertainty',runtime.RESPONSES_REASONING.snapshot()['completion_uncertain'] and runtime.RESPONSES_REASONING.snapshot()['navigation_identity']==before['navigation_identity'])
    check('cancelled completion cannot execute late command',not any('LATE157' in str(r) for r in recent))
    provider_mode[0]='success';reply[0]='No further work.';p=effect('preview_attachment',source_id=adopted['source_id'],destination='reference',mode='pointer')['attachment_preview']
    effect('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    count=len(packets);input_turn('Removal cannot clear uncertain request')
    check('attachment removal never resets uncertainty',len(packets)==count and runtime.RESPONSES_REASONING.snapshot()['completion_uncertain'])
    operator('RESET_RESPONSES_SESSION()');send(None,'Final explicit removal reset')
    check('removed attachments absent on fresh chain',not attachment_rows(effective_contexts[-1]))
    # Legacy rejection policy retains its previously available append behavior.
    setting('{"mode":"off"}');operator('RESET_RESPONSES_SESSION()')
    p=effect('preview_attachment',source_id=sid,destination='pinned',mode='full')['attachment_preview']
    effect('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    send(None,'Legacy initial attachment');send(None,'Legacy repeated attachment',linked=True)
    check('legacy repeated material remains available',len(attachment_rows(effective_contexts[-1]))==2)
    for destination in ('system','handoff'):
        extra=store.create('EXTRA157_'+destination,destination+' attachment')
        p=effect('preview_attachment',source_id=extra['id'],destination=destination,mode='full')['attachment_preview']
        effect('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    setting(OFF);operator('RESET_RESPONSES_SESSION()');send(None,'All destinations reset')
    send(None,'All destinations inherited',linked=True)
    for destination in ('system','pinned','handoff'):
        prefix='Explicit '+destination+' source:'
        check(destination+' attachment inherited exactly once',sum(str(m.get('content','')).startswith(prefix) for m in effective_contexts[-1])==1 and not any(str(m.get('content','')).startswith(prefix) for m in packets[-1]['input']))
    setting('{"mode":"off"}');count=len(packets);operator('SET_NEXT_REASONING_EFFORT(high,legacy-policy-transition)')
    input_turn('Legacy policy cannot silently reappend inherited sources')
    check('leaving optional policy requires deliberate reset or restoration',len(packets)==count and runtime.get_next_inference_plan_snapshot()['reasoning_effort']=='high')
    setting(OFF);send(None,'Restore optional policy',linked=True,effort='high');send(None,'Restore low',linked=True)
    check('native guards unused',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',checks=checks,check_count=len(checks),fake_requests=len(packets),real_api_calls=0,native_calls=0,
        wire_chain_links=[p.get('previous_response_id') for p in packets],scope='Same-process simulated retained Responses; no live provider or process-restart qualification.')
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False;runtime.set_agent_running(False)
    worker.join(2);assert not worker.is_alive();assert not runtime.MODEL_IO.busy
Path('proof.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
'''


def build_fixture():
    head=baseline.SCENARIOS.split('proof={}',1)[0]
    head=head.replace("effective=[];provider_mode", "effective=[];effective_contexts=[];provider_mode")
    head=head.replace("    effective.append(cards)","    effective.append(cards);effective_contexts.append(combined)")
    head=head.replace("'Fixture complete without commands.'","reply[0]")
    return baseline.CONTRACT_IMPORT_GUARD+baseline.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+baseline.lifecycle.SETUP+head+SCENARIOS


def run_smoke():
    old=baseline.harness.FIXTURE
    try:
        baseline.harness.FIXTURE=build_fixture();return baseline.harness.run_smoke()
    finally:baseline.harness.FIXTURE=old


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
