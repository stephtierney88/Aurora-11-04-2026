"""Selected context plus durable input across complete guarded runtime restarts."""
import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import offline_recovery_restart_smoke as restart

ROOT = restart.ROOT
FIXTURE = restart.FIXTURE.split('fixture_mode = ', 1)[0] + r'''
import copy
from unittest.mock import patch
import aurora_execution_evidence as evidence
runtime.ACTIVE_TEXT_MODEL = runtime.ACTIVE_VISION_MODEL = runtime.ACTIVE_REASONING_MODEL = 'gpt-6.1-sol'
runtime.DEFAULT_REASONING_EFFORT = 'low'
runtime.CONTEXT_ACCOUNTING_MODE = 'request'
fixture_mode = 'success'

def fake_provider(packet, token):
    token.check()
    evidence.instrumented();evidence.attempt(packet['payload'],'chat_completions','api_key')
    payload=packet['payload']
    cards=[r for r in payload['messages'] if 'aurora_navigation_card_v1' in str(r.get('content',''))]
    with Path('fake-provider-calls.jsonl').open('a',encoding='utf-8') as target:
        target.write(json.dumps(dict(mode=fixture_mode,cards=cards,effort=payload.get('reasoning_effort'),
            correlation=packet.get('correlation'),private_body_present='PRIVATE_DURABLE_NAV_BODY' in json.dumps(payload)))+'\n')
    if fixture_mode=='block':
        Path('provider-entered').write_text('fake provider entered')
        deadline=time.monotonic()+40
        while time.monotonic()<deadline:time.sleep(.02)
        raise AssertionError('Parent failed to terminate bounded fixture')
    if fixture_mode=='cancel_provider':runtime.MODEL_WORK.cancel('fixture provider cancellation')
    data=dict(model='fixture-model',usage=dict(prompt_tokens=1234,completion_tokens=20),choices=[dict(message=dict(content='Fixture reply.'))])
    evidence.response(status=200,body=data)
    return SimpleNamespace(status_code=200,json=lambda:data),'api_key','fixture'
runtime.perform_model_http_request=fake_provider

def controlled_turn():
    global fixture_mode
    trigger=Path('turn-trigger')
    if not trigger.exists():return False
    fixture_mode=trigger.read_text();trigger.unlink()
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    recovery=runtime.get_input_recovery();publish=recovery._publish
    def fault(rows,**kwargs):
        phase='not_sent' if fixture_mode=='lost_not_sent' else fixture_mode.removeprefix('fail_')
        if any(r['phase']==phase for r in rows.values()):raise OSError('fixture durable phase write failed')
        return publish(rows,**kwargs)
    try:
        if fixture_mode=='cancel_preparation':
            with patch.object(runtime,'prepare_navigation',side_effect=runtime.WorkCancelled('fixture source preparation cancellation')):
                return runtime.handle_queued_input('','')
        if fixture_mode in {'lost_not_sent','fail_preparing','fail_prepared','fail_submitted'}:
            with patch.object(recovery,'_publish',side_effect=fault):return runtime.handle_queued_input('','')
        return runtime.handle_queued_input('','')
    finally:
        runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
        proof=dict(mode=fixture_mode,navigation=copy.deepcopy(runtime.runtime_state.get('last_navigation_context')),
            model_status=runtime.runtime_state.get('last_model_turn_status'),plan=runtime.get_next_inference_plan_snapshot(),
            accounting=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot().get('latest'),
            history_contains_cards=any('aurora_navigation_card_v1' in str(r.get('content','')) for r in runtime.get_chat_history_store()))
        Path('turn-done.json').write_text(json.dumps(proof),encoding='utf-8')
runtime.maybe_run_due_inference_turn=controlled_turn
runtime.main()
'''


def run_smoke(*, observer=None):
    sys.path.insert(0,str(ROOT))
    import psutil
    from aurora_control_plane import append_bridge_request, append_jsonl_record, control_plane_paths, journal_offsets, wait_for_command_receipt, read_jsonl_from
    from aurora_summary_context import SummaryWorkspace
    from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
    from aurora_navigation_context import configuration_from_preview
    from aurora_transcript_store import TranscriptStore
    from aurora_transcript_archive import TranscriptArchive
    checks=[];ownership=[];children=[];process=None;started=time.monotonic();proof={}
    def check(label,condition):
        assert condition,label
        checks.append(label)
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='.aurora-nav-durable-') as directory:
        work=Path(directory).resolve();assert work.parent==ROOT.resolve()
        for name in restart.COPY_FILES:shutil.copy2(ROOT/name,work/name)
        (work/'fixture.py').write_text(FIXTURE,encoding='utf-8')
        paths=control_plane_paths(work)
        workspace=SummaryWorkspace(work/'selected-context')
        record=workspace.create('PRIVATE_DURABLE_NAV_BODY workspace','Recovery navigation',description='Synthetic source metadata')
        selected=preview_workspace_navigation(workspace,[record['id']]);config=configuration_from_preview(selected)
        journal=TranscriptStore(work/'synthetic-transcript');journal.append('recovery','fixture',dict(text='PRIVATE_DURABLE_NAV_BODY archive'))
        archive=TranscriptArchive(journal.root);sid=archive.seal('recovery')['segment']['handle']['segment_id']
        archive_preview=preview_archive_navigation(archive,'recovery',[sid]);archive_config=configuration_from_preview(archive_preview)
        def source_bytes():
            return {str(p.relative_to(work)):hashlib.sha256(p.read_bytes()).hexdigest()
                for root in (workspace.root,journal.root) for p in root.rglob('*') if p.is_file()}
        env=dict(os.environ,AURORA_INPUT_RECOVERY='durable',AURORA_CONTEXT_NAVIGATION=config,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',PYTHONUNBUFFERED='1',AURORA_PYTHON=sys.executable,OPENAI_API_KEY='test-fixture-key',OPENAI_2023_API_KEY='test-fixture-key')
        flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip','--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
        def read(path):
            try:return json.loads(path.read_text(encoding='utf-8-sig'))
            except (OSError,ValueError):return {}
        def state():return read(work/'aurora_control_panel_state.json')
        def until(predicate,label):
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                if process.poll() is not None:raise AssertionError((work/f'runtime-{len(ownership)}.log').read_text(encoding='utf-8',errors='replace')[-4000:])
                value=predicate()
                if value:return value
                time.sleep(.04)
            raise AssertionError(label)
        def command(text,success=True):
            offsets=journal_offsets(work);request=append_bridge_request(work,text,raw=True,client_id='navigation-durable-operator')
            result=wait_for_command_receipt(work,request['request_id'],client_id=request['client_id'],offsets=offsets,timeout_seconds=12)
            check(text.split('(')[0]+' expected receipt '+str(success),bool(result.get('terminal')) and (result.get('status')=='processed') is success)
            return result
        def rows():return command('SHOW_INPUT_RECOVERY(0,20)')['memory_command_results'][0]['readback']['entries']
        def row(original):return next(r for r in rows() if r['original_identity']['request_id']==original['request_id'])
        def act(name,value,suffix='',success=True):return command(name+'('+value['entry_id']+','+value['version']+suffix+')',success)
        def calls():return read_jsonl_from(work/'fake-provider-calls.jsonl')[0]
        def send(text):
            original=append_bridge_request(work,text,raw=False,client_id='navigation-durable-input')
            until(lambda:any(r['original_identity']['request_id']==original['request_id'] for r in read(work/'aurora_input_recovery.json').get('rows',{}).values()),'durable admission')
            return original
        def trigger(mode):
            done=work/'turn-done.json'
            if done.exists():done.unlink()
            (work/'turn-trigger').write_text(mode)
            value=until(lambda:read(done),'controlled turn completion')
            check('turn '+mode+' retains request-local cards',not value['history_contains_cards'])
            return value
        def launch():
            nonlocal process
            with (work/f'runtime-{len(ownership)+1}.log').open('w',encoding='utf-8') as log:
                process=subprocess.Popen([sys.executable,str(work/'fixture.py'),*flags],cwd=work,env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            ownership.append(dict(pid=process.pid,started_at_epoch=psutil.Process(process.pid).create_time(),fixture_path=str(work)))
            until(lambda:state().get('processes',{}).get('runtime',{}).get('pid')==process.pid and state().get('modes',{}).get('input_recovery')=='durable','fresh runtime export')
            check('complete guarded runtime starts paused',not state().get('modes',{}).get('live'))
        def stop(crash=False):
            if process is None or process.poll() is not None:return
            owned=[dict(pid=p.pid,started_at_epoch=p.create_time()) for p in psutil.Process(process.pid).children(recursive=True)];children.extend(owned)
            if crash:subprocess.run(['taskkill.exe','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10,check=True)
            else:append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='navigation-durable-cleanup')
            process.wait(timeout=12);ownership[-1].update(exit_code=process.returncode,intentional_crash=crash)
            for item in owned:
                try:
                    child=psutil.Process(item['pid'])
                    if abs(child.create_time()-item['started_at_epoch'])<.01:child.wait(timeout=5)
                except psutil.NoSuchProcess:pass
        def observe(event, **detail):
            # Optional comparison hook; the ordinary recovery fixture keeps its old path.
            if observer is not None:
                observer(event, dict(work=work, workspace=workspace, archive=archive,
                    record=record, segment_id=sid, selected=selected,
                    archive_preview=archive_preview, provider_calls=len(calls()), **detail))
        try:
            observe('prepared')
            launch()
            first=send('First durable selected-context input');second=send('Second coalesced selected-context input')
            check('paused durable messages do not dispatch',not calls() and row(first)['phase']=='queued' and row(second)['phase']=='queued')
            workspace.create('PRIVATE_DURABLE_NAV_BODY new','Changed source version')
            baseline=source_bytes()
            command('SET_NEXT_REASONING_EFFORT(high,durable-navigation)')
            stale=trigger('success')
            check('stale selected source sends neither coalesced input',not calls() and stale['navigation']['status']=='rejected' and all(r['phase']=='not_sent' and not r['request_started'] for r in rows()))
            check('stale source preserves queued high reasoning',stale['plan']['reasoning_effort']=='high')
            observe('stale_rejected')
            first_row=row(first);second_row=row(second)
            check('coalesced failure has one exact turn identity',first_row['turn_id']==second_row['turn_id']==stale['navigation']['inference_request_id'])
            act('CANCEL_QUEUED_INPUT',second_row);act('RETRY_INPUT',first_row)
            check('retry alone neither sends nor refreshes source',not calls() and row(first)['phase']=='queued')
            again=trigger('lost_not_sent');unresolved=row(first)
            check('lost terminal durability remains unresolved without provider',unresolved['phase']=='preparing' and not unresolved['request_started'] and not calls())
            act('RETRY_INPUT',unresolved,success=False)
            evidence=command('PREVIEW_INPUT_RECONCILIATION('+unresolved['entry_id']+','+unresolved['version']+')')['memory_command_results'][0]['readback']
            check('exact not-sent receipt can reconcile without navigation refresh',evidence['after']['phase']=='not_sent' and not evidence['after']['request_started'])
            command(evidence['apply_command'])
            check('reconciliation changes bookkeeping only',row(first)['phase']=='not_sent' and not calls())
            selected=preview_workspace_navigation(workspace,[record['id']]);config=configuration_from_preview(selected)
            observe('refreshed')
            command('SET_NAVIGATION_CONTEXT('+config+')');act('RETRY_INPUT',row(first))
            cancelled=trigger('cancel_preparation');cancelled_row=row(first)
            check('early cancellation remains explicitly unsent',cancelled_row['phase']=='cancelled' and not cancelled_row['request_started'] and cancelled['navigation']['status']=='cancelled' and not calls())
            check('early cancellation preserves high reasoning',cancelled['plan']['reasoning_effort']=='high')
            act('RETRY_INPUT',cancelled_row);done=trigger('success')
            check('explicit retry sends exact refreshed source once',len(calls())==1 and calls()[0]['cards']==[dict(role='user',content=selected['text'])] and calls()[0]['effort']=='high')
            check('only retried input is responded',row(first)['phase']=='responded' and row(second)['phase']=='cancelled')
            act('RETRY_INPUT',row(first),',allow_uncertain',False)
            third=send('Durability failure before provider');disk=trigger('fail_prepared')
            check('prepared write fault blocks provider with retained input',len(calls())==1 and row(third)['phase']=='failed' and not row(third)['request_started'] and disk['model_status']=='input_recovery_blocked')
            for phase in ('preparing','submitted'):
                act('RETRY_INPUT',row(third));disk=trigger('fail_'+phase)
                check(phase+' write fault keeps runtime available without submission',len(calls())==1 and row(third)['phase']=='failed' and not row(third)['request_started'] and disk['model_status']=='input_recovery_blocked')
            act('RETRY_INPUT',row(third));trigger('success')
            check('next successful request restores low',len(calls())==2 and calls()[-1]['effort']=='low')
            check('source bytes preserved through failed and successful turns',source_bytes()==baseline)
            held_input=send('Survive a queued process interruption');old=row(held_input)
            stop(crash=True)
            # Keep old selected configuration deliberately: normal request validation must reject it.
            env['AURORA_CONTEXT_NAVIGATION']=configuration_from_preview(preview_workspace_navigation(workspace,[record['id']]))
            workspace.create('PRIVATE_DURABLE_NAV_BODY restart','Changed while stopped')
            baseline=source_bytes()
            observe('changed_while_stopped')
            launch();held=row(held_input)
            check('queued restart is held with no automatic replay',held['phase']=='held' and len(calls())==2)
            act('RETRY_INPUT',old,success=False);act('RETRY_INPUT',held)
            retry_stale=trigger('success')
            check('restart retry still checks configured source version',row(held_input)['phase']=='not_sent' and len(calls())==2 and retry_stale['navigation']['reason']=='source_unavailable_or_changed')
            observe('restart_stale_rejected', entry=row(held_input))
            command('SET_NAVIGATION_CONTEXT('+archive_config+')');act('RETRY_INPUT',row(held_input))
            (work/'turn-trigger').write_text('block');until(lambda:(work/'provider-entered').exists(),'fake provider entered')
            stop(crash=True)
            env['AURORA_CONTEXT_NAVIGATION']='{"mode":"off"}'
            launch();uncertain=row(held_input)
            check('submitted restart retains uncertainty and attempt identity',uncertain['phase']=='uncertain' and uncertain['request_started'] and len(calls())==3)
            observe('uncertain_restart', entry=uncertain)
            act('RETRY_INPUT',uncertain,success=False);act('RETRY_INPUT',uncertain,',allow_uncertain')
            final=trigger('success');responded=row(held_input)
            check('acknowledged retry uses current off configuration not inherited cards',responded['phase']=='responded' and len(calls())==4 and calls()[-1]['cards']==[] and final['navigation']['status']=='off')
            check('retry rotates identity but retains original',responded['identity']!=uncertain['identity'] and responded['original_identity']==held['original_identity'])
            offsets=journal_offsets(work);append_jsonl_record(paths['inbox'],held_input)
            duplicate=until(lambda:next((r for r in read_jsonl_from(paths['bridge_log'],offsets['bridge_log'])[0] if r.get('event')=='message_ingested' and r.get('request_id')==held_input['request_id']),None),'original-envelope duplicate')
            check('original envelope remains suppressed after all attempts',duplicate['delivery_status']=='recovery_retained' and len(calls())==4)
            trigger('success');check('duplicate cannot create another provider attempt',len(calls())==4)
            check('no selected bodies enter fake payloads',not any(c['private_body_present'] for c in calls()))
            check('archive selection occurred before interrupted request',calls()[2]['cards']==[dict(role='user',content=archive_preview['text'])])
            check('source bytes preserved across restarts and explicit retries',source_bytes()==baseline)
            observe('completed', entry=responded)
            check('native guards unused',not (work/'forbidden-native-input.txt').exists())
            stop();proof['status']='passed'
        except Exception as error:
            proof.update(status='failed',error=str(error))
            logs=sorted(work.glob('runtime-*.log'))
            if logs:proof['failure_log_tail']=logs[-1].read_text(encoding='utf-8',errors='replace')[-5000:]
        finally:
            if process is not None and process.poll() is None:stop(crash=True)
        proof.update(checks=checks,check_count=len(checks),runtime_starts=len(ownership),fake_provider_calls=len(calls()),ownership=ownership,owned_children=children,
            real_api_calls=0,native_calls=0,elapsed_seconds=round(time.monotonic()-started,3),scope='Complete main loops with guarded idle capture/input and controlled fake inference triggers; not native/provider acceptance or wall-clock endurance.')
    proof['fixture_removed']=not work.exists()
    return proof


if __name__=='__main__':
    result=run_smoke();print(json.dumps(result,indent=2));sys.exit(0 if result['status']=='passed' else 1)
