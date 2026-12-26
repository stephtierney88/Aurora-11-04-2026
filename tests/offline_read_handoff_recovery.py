"""Model reads, durable receipts and explicit attachments across guarded runtime restarts."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import offline_recovery_restart_smoke as base

ROOT=base.ROOT
FIXTURE=base.FIXTURE.split('fixture_mode = ',1)[0].replace(
    'runtime.process_assistant_response = lambda *args, **kwargs: None\n','')+r'''
import copy
import aurora_execution_evidence as evidence
from aurora_summary_context import SummaryWorkspace
original_mutate=SummaryWorkspace.mutate
def interrupt_after_attachment_commit(self,options,**kwargs):
    result=original_mutate(self,options,**kwargs)
    marker=Path('interrupt-attachment-after-commit')
    if options.get('op')=='apply_attachment' and marker.exists():
        marker.unlink();Path('attachment-committed.json').write_text(json.dumps(result),encoding='utf-8')
        deadline=time.monotonic()+40
        while time.monotonic()<deadline:time.sleep(.02)
        raise AssertionError('Parent did not stop publication-acknowledgement fixture')
    return result
SummaryWorkspace.mutate=interrupt_after_attachment_commit
runtime.ACTIVE_TEXT_MODEL=runtime.ACTIVE_VISION_MODEL=runtime.ACTIVE_REASONING_MODEL='gpt-6.1-sol'
runtime.DEFAULT_REASONING_EFFORT='low';runtime.CONTEXT_ACCOUNTING_MODE='request'
runtime.TASK_CONTINUATION_MODE='bounded';runtime.TASK_MAX_MODEL_TURNS=30;runtime.TASK_MAX_SECONDS=300
runtime.READBACK_SCOPE='reviewed';runtime.READBACK_WAKE_ENABLED=True;runtime.COMMAND_DISCOVERY_CONTEXT=False
runtime.ASSISTANT_POLICY='task_flow';runtime.EXECUTION_MODE='auto';runtime.CAPTURE_MODE='request_only'
runtime.TURN_SCHEDULER_MODE='event';runtime.TURN_SCHEDULER_HEARTBEAT_SECONDS=runtime.TURN_SCHEDULER_MIN_GAP_SECONDS=0
runtime.SELECTED_SOURCE_READS='selected'
fixture_request={}

def fake_provider(packet,token):
    token.check();evidence.instrumented();evidence.attempt(packet['payload'],'chat_completions','api_key')
    with Path('fake-provider-calls.jsonl').open('a',encoding='utf-8') as target:
        target.write(json.dumps(dict(payload=packet['payload'],wake=runtime.runtime_state.get('last_turn_wake_reason')))+'\n')
    if fixture_request.get('mode')=='block':
        Path('provider-entered').write_text('synthetic request in flight')
        deadline=time.monotonic()+40
        while time.monotonic()<deadline:time.sleep(.02)
        raise AssertionError('Parent did not stop bounded fixture')
    data=dict(model='fixture-model',usage=dict(prompt_tokens=1234,completion_tokens=20),
        choices=[dict(message=dict(content=fixture_request.get('reply','Inspected the selected material.')))])
    evidence.response(status=200,body=data)
    return SimpleNamespace(status_code=200,json=lambda:data),'api_key','synthetic'
runtime.perform_model_http_request=fake_provider
original_turn=runtime.maybe_run_due_inference_turn

def controlled_turn():
    global fixture_request
    trigger=Path('turn-trigger')
    if not trigger.exists():return False
    fixture_request=json.loads(trigger.read_text());trigger.unlink()
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    try:return original_turn()
    finally:
        runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
        result=dict(navigation=runtime.runtime_state.get('last_navigation_context'),
            accounting=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot().get('latest'),
            model_status=runtime.runtime_state.get('last_model_turn_status'),
            plan=runtime.get_next_inference_plan_snapshot(),readbacks=runtime.COMMAND_READBACKS.snapshot())
        Path('turn-done.json').write_text(json.dumps(result),encoding='utf-8')
runtime.maybe_run_due_inference_turn=controlled_turn
runtime.main()
'''


def run_smoke():
    sys.path.insert(0,str(ROOT))
    import psutil
    from aurora_control_plane import (append_bridge_request,append_jsonl_record,control_plane_paths,
        journal_offsets,wait_for_command_receipt,read_jsonl_from)
    from aurora_summary_context import SummaryWorkspace,encode_command
    from aurora_navigation_card import preview_workspace_navigation,preview_archive_navigation
    from aurora_navigation_context import configuration_from_preview
    from aurora_attachment_views import options_from_read,source_lineage
    from aurora_transcript_references import options_from_read as archive_options
    from aurora_transcript_store import TranscriptStore
    from aurora_transcript_archive import TranscriptArchive
    from aurora_transcript_explorer import browse
    checks=[];owners=[];children=[];process=None;proof={};started=time.monotonic()
    def check(label,value):
        assert value,label
        checks.append(label)
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='.aurora-read-restart-') as folder:
        work=Path(folder).resolve();assert work.parent==ROOT.resolve()
        for name in base.COPY_FILES:shutil.copy2(ROOT/name,work/name)
        shutil.copytree(ROOT/'aurora_reference_maps/commands',work/'aurora_reference_maps/commands',dirs_exist_ok=True)
        (work/'fixture.py').write_text(FIXTURE,encoding='utf-8')
        paths=control_plane_paths(work);store=SummaryWorkspace(work/'aurora_context')
        text='UNREAD158|SELECTED158|TAIL158';record=store.create(text,'Restart read')
        nav=preview_workspace_navigation(store,[record['id']])
        journal=TranscriptStore(work/'archive158');journal.append('fixture','test',dict(text='EVENT158_SELECTED'))
        journal.append('fixture','test',dict(text='EVENT158_OMITTED'))
        archive=TranscriptArchive(journal.root);segment=archive.seal('fixture')['segment']['handle']['segment_id']
        archived=preview_archive_navigation(archive,'fixture',[segment])
        archive_originals={str(p):p.read_bytes() for p in journal.root.rglob('*') if p.is_file()}
        original=(store.root/(record['id']+'.json')).read_bytes()
        env=dict(os.environ,AURORA_INPUT_RECOVERY='durable',AURORA_CONTEXT_NAVIGATION=configuration_from_preview(nav),
            AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',AURORA_PYTHON=sys.executable,
            PYTHONUNBUFFERED='1',OPENAI_API_KEY='test-fixture-key',OPENAI_2023_API_KEY='test-fixture-key')
        flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip','--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
        def read(path):
            try:return json.loads(path.read_text(encoding='utf-8-sig'))
            except (OSError,ValueError):return {}
        def state():return read(paths['state'])
        def until(predicate,label):
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                if process.poll() is not None:raise AssertionError('Runtime exited: '+str(process.returncode))
                result=predicate()
                if result:return result
                time.sleep(.04)
            raise AssertionError(label)
        def calls():return read_jsonl_from(work/'fake-provider-calls.jsonl')[0]
        def command(text,success=True,request_id=None):
            offsets=journal_offsets(work)
            request=append_bridge_request(work,text,raw=True,client_id='read-restart-operator',request_id=request_id)
            receipt=wait_for_command_receipt(work,request['request_id'],client_id=request['client_id'],offsets=offsets,timeout_seconds=12)
            check(text.split('(')[0]+' expected receipt '+str(success),bool(receipt.get('terminal')) and (receipt.get('status')=='processed') is success)
            return receipt
        def effect(op,success=True,**args):return command(encode_command('CONTEXT_SOURCE',op=op,**args),success)['history_command_results'][0]
        def entries():return command('SHOW_INPUT_RECOVERY(0,20)')['memory_command_results'][0]['readback']['entries']
        def entry(request):return next(r for r in entries() if r['original_identity']['request_id']==request['request_id'])
        def retry(row,allow=False,success=True):return command('RETRY_INPUT('+row['entry_id']+','+row['version']+(',allow_uncertain' if allow else '')+')',success)
        def send(text):
            request=append_bridge_request(work,text,raw=False,client_id='read-restart-input')
            until(lambda:any(r['original_identity']['request_id']==request['request_id'] for r in read(work/'aurora_input_recovery.json').get('rows',{}).values()),'durable input admitted')
            return request
        def trigger(reply='Inspected the selected material.',block=False):
            done=work/'turn-done.json';done.unlink(missing_ok=True)
            (work/'turn-trigger').write_text(json.dumps(dict(reply=reply,mode='block' if block else 'success')),encoding='utf-8')
            return until(lambda:(work/'provider-entered').exists(),'synthetic provider entered') if block else until(lambda:read(done),'controlled turn finished')
        def launch():
            nonlocal process
            with (work/f'runtime-{len(owners)+1}.log').open('w',encoding='utf-8') as output:
                process=subprocess.Popen([sys.executable,str(work/'fixture.py'),*flags],cwd=work,env=env,
                    stdout=output,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            owners.append(dict(pid=process.pid,created_at_epoch=psutil.Process(process.pid).create_time(),path=str(work)))
            until(lambda:state().get('processes',{}).get('runtime',{}).get('pid')==process.pid and state().get('modes',{}).get('input_recovery')=='durable','fresh runtime export')
            check('startup paused without automatic inference',not state().get('modes',{}).get('live'))
        def stop(crash=False):
            if process is None or process.poll() is not None:return
            parent=psutil.Process(process.pid);assert parent.create_time()==owners[-1]['created_at_epoch']
            descendants=[dict(pid=p.pid,created_at_epoch=p.create_time()) for p in parent.children(recursive=True)];children.extend(descendants)
            if crash:subprocess.run(['taskkill.exe','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10,check=True)
            else:append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='read-restart-cleanup')
            process.wait(12);owners[-1].update(exit_code=process.returncode,intentional_crash=crash)
            for row in descendants:
                try:
                    child=psutil.Process(row['pid'])
                    if child.create_time()==row['created_at_epoch']:child.wait(5)
                except psutil.NoSuchProcess:pass
        def read_command(preview,identity,start,end):return f"READ_SELECTED_SOURCE({identity},{preview['source']['version']},{start},{end})"
        def model_read(preview,identity,start,end,label):
            before=len(calls());offset=journal_offsets(work)['command_log'];raw=read_command(preview,identity,start,end)
            trigger('Executed Commands:\n'+raw)
            receipt=until(lambda:next((r for r in read_jsonl_from(paths['command_log'],offset)[0] if
                r.get('event')=='command_result' and r.get('history_command_results') and r['history_command_results'][0].get('command')=='READ_SELECTED_SOURCE'),None),'actual model read receipt')
            result=receipt['history_command_results'][0]
            check(label+' model read executed once',len(calls())==before+1 and result['success'])
            check(label+' actual model origin',receipt.get('source')!='external_operator')
            check(label+' exact saved version',result['readback']['source']==preview['source'])
            return result
        def apply(preview,identity):
            p=preview['attachment_preview'];raw=encode_command('CONTEXT_SOURCE',op='apply_attachment',**p['selector'],
                **{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
            command(raw,request_id=identity)
            return raw
        def duplicate(raw,identity,expected='duplicate_terminal'):
            version=SummaryWorkspace(store.root).snapshot()['version'];offset=journal_offsets(work)['bridge_log']
            append_bridge_request(work,raw,raw=True,client_id='read-restart-operator',request_id=identity)
            result=until(lambda:next((r for r in read_jsonl_from(paths['bridge_log'],offset)[0]
                if r.get('event')=='mutation_duplicate_suppressed' and r.get('request_id')==identity),None),'terminal duplicate suppressed')
            check('persisted duplicate never changes workspace',bool(result) and SummaryWorkspace(store.root).snapshot()['version']==version)
            check('duplicate retains '+expected+' without replay',result['admission_status']==expected and not result['replay_attempted'])
        try:
            launch();first=send('Read the saved workspace excerpt.');saved=model_read(nav,record['id'],10,21,'first workspace')
            saved_options=options_from_read(saved);frozen=json.dumps(saved,sort_keys=True);(work/'saved-read.json').write_text(frozen)
            preview=effect('preview_attachment',**saved_options)
            check('read draft is nonmutating before interruption',not SummaryWorkspace(store.root).attachments() and preview['text'].endswith('SELECTED158'))
            held_request=send('Explicitly retry reading after the restart.');old_held=entry(held_request)
            check('completed input and queued input remain distinct',entry(first)['phase']=='responded' and old_held['phase']=='queued')
            stop(crash=True);store.create('New metadata only','Index changed while stopped');launch()
            held=entry(held_request)
            check('restart holds queued input without replaying read',held['phase']=='held' and len(calls())==1)
            idle=trigger()
            check('session readback queue is not silently restored',len(calls())==1 and idle['readbacks']['retained']==0)
            check('original read receipt stays immutable',(work/'saved-read.json').read_text()==frozen)
            effect('preview_attachment',success=False,**saved_options)
            check('stale saved draft cannot attach',not SummaryWorkspace(store.root).attachments())
            retry(old_held,success=False);command('SET_NEXT_REASONING_EFFORT(high,restart-read)');retry(held)
            stale=trigger()
            check('stale retry blocks provider and preserves queued effort',len(calls())==1 and entry(held_request)['phase']=='not_sent' and stale['plan']['reasoning_effort']=='high')
            store=SummaryWorkspace(store.root);nav=preview_workspace_navigation(store,[record['id']])
            command('SET_NAVIGATION_CONTEXT('+configuration_from_preview(nav)+')');retry(entry(held_request))
            fresh=model_read(nav,record['id'],10,21,'refreshed workspace')
            check('fresh read keeps immutable content but new version',fresh['readback']['content_sha256']==saved['readback']['content_sha256'] and fresh['readback']['source']!=saved['readback']['source'])
            check('explicit fresh read consumes queued high',calls()[-1]['payload']['reasoning_effort']=='high')
            trigger();check('readback continues with low and exact result',len(calls())==3 and calls()[-1]['payload']['reasoning_effort']=='low' and 'SELECTED158' in json.dumps(calls()[-1]) and calls()[-1]['wake']=='command_readback')
            count=len(calls());trigger();check('consumed readback never loops',len(calls())==count)
            preview=effect('preview_attachment',**options_from_read(fresh));applied=apply(preview,'workspace-apply158')
            command('SET_NAVIGATION_CONTEXT({"mode":"off"})')
            uncertain_input=send('Inspect the explicitly attached excerpt.');trigger(block=True);stop(crash=True)
            env['AURORA_CONTEXT_NAVIGATION']='{"mode":"off"}';launch();uncertain=entry(uncertain_input)
            check('submitted attachment turn recovers uncertain without replay',uncertain['phase']=='uncertain' and uncertain['request_started'] and len(calls())==4)
            check('applied exact excerpt survives abrupt restart',SummaryWorkspace(store.root).attachments()[0][1]['text']==preview['text'])
            duplicate(applied,'workspace-apply158');retry(uncertain,success=False)
            count=len(calls());effect('preview_attachment',source_id=record['id'],destination='pinned',mode='full')
            check('inspection cannot acknowledge uncertain delivery',entry(uncertain_input)['phase']=='uncertain' and len(calls())==count)
            retry(entry(uncertain_input),allow=True);done=trigger()
            check('explicit acknowledged retry dispatches once',entry(uncertain_input)['phase']=='responded' and len(calls())==5)
            attached=[r for r in calls()[-1]['payload']['messages'] if str(r.get('content','')).startswith('Explicit pinned source:')]
            check('retry uses saved excerpt without omitted body',len(attached)==1 and attached[0]['content'].endswith('SELECTED158') and 'UNREAD158' not in json.dumps(calls()[-1]) and 'TAIL158' not in json.dumps(calls()[-1]))
            wire=next(r for r in done['accounting']['wire']['rows'] if r.get('source_id')==record['id'])
            check('historical read lineage reaches retry accounting',wire['read_source_version']==fresh['readback']['source']['version'])
            command('SET_NAVIGATION_CONTEXT('+configuration_from_preview(archived)+')');send('Read the selected archived event.')
            event=model_read(archived,segment,1,1,'archive');trigger()
            opts=archive_options(event);request={k:v for k,v in opts.items() if k!='location'}
            draft=browse(archive.root,dict(request,operation='reference_preview'))
            published=browse(archive.root,dict(request,operation='reference_publish',preview_hash=draft['preview_hash']))
            adoption=effect('preview_archive_reference',path=published['reference_file'])['archive_adoption']
            adopt_args={k:adoption[k] for k in ('path','expected_version','reference_digest','preview_hash')}
            adopt_raw=encode_command('CONTEXT_SOURCE',op='adopt_archive_reference',**adopt_args)
            adopted=command(adopt_raw,request_id='archive-adopt158')['history_command_results'][0]
            sid=adopted['source_id'];p=effect('preview_attachment',source_id=sid,destination='handoff',mode='full');archive_apply=apply(p,'archive-apply158')
            command('SET_NAVIGATION_CONTEXT({"mode":"off"})');stop();launch()
            count=len(calls());duplicate(adopt_raw,'archive-adopt158');duplicate(archive_apply,'archive-apply158')
            record_after=SummaryWorkspace(store.root).read(sid);lineage=source_lineage(record_after)
            check('archive read lineage survives clean restart',lineage['archive_reference_id']==published['reference_id'] and lineage['archive_read_content_sha256']==opts['read_evidence']['content_sha256'])
            send('Inspect both explicit attachments.');final=trigger()
            attachments=[r for r in calls()[-1]['payload']['messages'] if str(r.get('content','')).startswith(('Explicit pinned source:','Explicit handoff source:'))]
            check('restart includes both exact projections once',len(calls())==count+1 and len(attachments)==2 and 'EVENT158_SELECTED' in json.dumps(attachments) and 'EVENT158_OMITTED' not in json.dumps(attachments))
            # Publication succeeded, but the worker has not acknowledged the mutation.
            p=effect('preview_attachment',source_id=record['id'],destination='reference',mode='pointer')['attachment_preview']
            lost_raw=encode_command('CONTEXT_SOURCE',op='apply_attachment',**p['selector'],
                **{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
            (work/'interrupt-attachment-after-commit').write_text('one exact synthetic boundary')
            append_bridge_request(work,lost_raw,raw=True,client_id='read-restart-operator',request_id='lost-ack158')
            committed=until(lambda:read(work/'attachment-committed.json'),'attachment committed before acknowledgement')
            check('exact proposed state committed before process loss',committed['version']==p['after_version'])
            stop(crash=True);launch();count=len(calls())
            duplicate(lost_raw,'lost-ack158',expected='duplicate_uncertain')
            command(lost_raw,success=False)  # Fresh identity cannot reuse a stale preview.
            current=effect('preview_attachment',source_id=record['id'],destination='reference',mode='pointer')['attachment_preview']
            check('read-only inspection exposes committed state without replay',current['before_destination']=='reference' and len(calls())==count)
            offsets=journal_offsets(work);changed=encode_command('CONTEXT_SOURCE',op='apply_attachment',**dict(p['selector'],destination='system'),
                **{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
            append_bridge_request(work,changed,raw=True,client_id='read-restart-operator',request_id='lost-ack158')
            conflict=until(lambda:next((r for r in read_jsonl_from(paths['bridge_log'],offsets['bridge_log'])[0]
                if r.get('event')=='mutation_request_conflict' and r.get('request_id')=='lost-ack158'),None),'uncertain identity conflicts with changed payload')
            check('uncertain mutation cannot be repurposed',conflict['admission_status']=='request_conflict' and not conflict['replay_attempted'])
            check('originals survive all handoffs',(store.root/(record['id']+'.json')).read_bytes()==original and all(Path(p).read_bytes()==value for p,value in archive_originals.items()))
            check('native guards unused',not (work/'forbidden-native-input.txt').exists())
            stop();proof['status']='passed'
        except Exception as error:
            proof.update(status='failed',error=str(error))
            logs=sorted(work.glob('runtime-*.log'))
            if logs:proof['failure_log_tail']=logs[-1].read_text(encoding='utf-8',errors='replace')[-6000:]
        finally:
            if process is not None and process.poll() is None:stop(crash=True)
        proof.update(checks=checks,check_count=len(checks),runtime_starts=len(owners),ownership=owners,owned_children=children,
            fake_requests=len(calls()),real_api_calls=0,native_calls=0,elapsed_seconds=round(time.monotonic()-started,3),
            scope='Full guarded runtime; real model-command parsing, scheduler, receipts and persisted handoffs. '
                  'Synthetic provider; no durable provider session or pending-readback replay qualification.')
    proof['fixture_removed']=not work.exists()
    return proof


if __name__=='__main__':
    result=run_smoke();print(json.dumps(result,indent=2));sys.exit(0 if result['status']=='passed' else 1)
