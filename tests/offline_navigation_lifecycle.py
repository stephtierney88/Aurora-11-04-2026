"""Bounded full-history navigation sessions and fresh-process restarts; no native/API I/O."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import offline_continuation_smoke as continuation

ROOT = Path(__file__).resolve().parents[1]
SETUP = continuation.SCENARIOS.split('proof = {}', 1)[0].replace(
    'runtime.AURORA_REFERENCE_ROOT / "commands")',
    'runtime.AURORA_REFERENCE_ROOT / "commands", dirs_exist_ok=True)')
SCENARIOS = r'''
import os
import copy
from unittest.mock import patch
import aurora_execution_evidence as evidence
from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
from aurora_navigation_context import configuration_from_preview, DEFAULT_CONFIG
from aurora_summary_runtime import workspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_control_plane import append_bridge_request

stage = os.environ['NAVIGATION_STAGE']
startup_config = runtime.CONTEXT_NAVIGATION
startup_paused = not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES and runtime.RUNTIME_SETTING_LOCKS['live']
packets = []
runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = True
runtime.RUNTIME_SETTING_LOCKS['execution'] = runtime.RUNTIME_SETTING_LOCKS['live'] = False
runtime.CONTEXT_ACCOUNTING_MODE = 'request'
runtime.DEFAULT_REASONING_EFFORT = 'low'
runtime.TASK_CONTINUATION_MODE = 'bounded'
runtime.TASK_MAX_MODEL_TURNS = 100
runtime.TASK_MAX_SECONDS = 300
runtime.init_prompt = unique_init
runtime.INIT_DELIVERY_MODE = 'system_once'
store = workspace(runtime)
archive = TranscriptArchive(Path.cwd()/'synthetic-journal')
manifest_path = Path('lifecycle-manifest.json')
proof = {}

def measured_provider(packet, token):
    token.check()
    evidence.instrumented()
    evidence.attempt(packet['payload'], 'chat_completions', 'api_key')
    packets.append(copy.deepcopy(packet['payload']))
    if provider_mode[0] == 'crash':
        Path('crash-entered').write_text('fake provider entered; no real provider call')
        while True: time.sleep(.05)
    if provider_mode[0] == 'cancel':
        runtime.MODEL_WORK.cancel('fixture cancellation while fake provider owns request')
        return SimpleNamespace(status_code=200, json=lambda:dict(choices=[dict(message=dict(content='Executed Commands:\nUPDATE_CONTEXT(LATE_NAVIGATION_EFFECT)'))])), 'api_key', 'fixture'
    if provider_mode[0] == 'error':
        evidence.response(status=503, body={})
        return SimpleNamespace(status_code=503, text='fixture unavailable'), 'api_key', 'fixture'
    body = dict(model='fixture-provider', usage=dict(prompt_tokens=1234, completion_tokens=20), choices=[dict(message=dict(content='Fixture complete.'))])
    evidence.response(status=200, body=body)
    return SimpleNamespace(status_code=200, json=lambda:body), 'api_key', 'guarded fixture'

runtime.perform_model_http_request = measured_provider

def setting(value):
    check('shared setting accepted', operator('SET_NAVIGATION_CONTEXT('+value+')')['success'])

def bridge_setting(value, request_id):
    text='SET_NAVIGATION_CONTEXT('+value+')'
    append_bridge_request(Path.cwd(),text,raw=True,client_id='navigation-lifecycle',request_id=request_id)
    runtime.poll_external_inbox_messages();drain()
    return runtime.get_mutation_admission_journal().reserve(text,client_id='navigation-lifecycle',request_id=request_id)

def preview(kind, offset=0):
    if kind == 'workspace': return preview_workspace_navigation(store, [manifest['workspace_ids'][offset]])
    return preview_archive_navigation(archive, 'lifecycle', [manifest['archive_ids'][offset]])

def turn(expected, label):
    before = len(packets)
    input_turn(label)
    check(label+' one successful dispatch', len(packets)==before+1 and runtime.runtime_state['last_model_turn_status']=='success')
    payload = packets[-1]
    latest = runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']
    nav = latest['assembled']['navigation_context']
    card_rows = [row for row in payload['messages'] if 'aurora_navigation_card_v1' in str(row.get('content',''))]
    if expected is None:
        check(label+' no residual cards', not card_rows and nav['status']=='off')
    else:
        check(label+' exactly current frozen card', len(card_rows)==1 and card_rows[0]==dict(role='user',content=expected['text']))
        check(label+' exact accounted version', nav['source']==expected['source'] and nav['text_sha256']==expected['text_sha256'] and nav['assembled'])
    check(label+' bodies not ingested', 'PRIVATE_NAVIGATION_BODY' not in json.dumps(payload))
    check(label+' card does not accumulate in history', not any('aurora_navigation_card_v1' in str(row.get('content','')) for row in runtime.get_chat_history_store()))
    return latest

try:
    check('startup inference was locked by parsed flags', startup_paused)
    if not manifest_path.exists():
        entries = [store.create('PRIVATE_NAVIGATION_BODY workspace '+str(i), 'Workspace map '+str(i), description='Selected source '+str(i)) for i in range(2)]
        journal = TranscriptStore(archive.store.root)
        segments = []
        for i in range(2):
            journal.append('lifecycle','fixture',dict(text='PRIVATE_NAVIGATION_BODY archive '+str(i)))
            segments.append(archive.seal('lifecycle',start=i+1)['segment']['handle']['segment_id'])
        manifest = dict(workspace_ids=[r['id'] for r in entries],archive_ids=segments)
        manifest_path.write_text(json.dumps(manifest))
    else: manifest = json.loads(manifest_path.read_text())
    originals = {str(p):p.read_bytes() for root in (store.root,archive.store.root) for p in root.rglob('*') if p.is_file()}
    if stage == 'session':
        check('default restart starts off', startup_config==DEFAULT_CONFIG)
        for cycle in range(6):
            for kind,offset in [('workspace',0),('archive',0),('workspace',1),('archive',1)]:
                selected=preview(kind,offset); setting(configuration_from_preview(selected)); turn(selected,f'cycle {cycle} {kind} {offset}')
            retained=json.loads(runtime.CONTEXT_NAVIGATION);retained['mode']='off'
            setting(json.dumps(retained));turn(None,f'cycle {cycle} off retained')
            setting(DEFAULT_CONFIG);turn(None,f'cycle {cycle} off cleared')
        check('repeated selection leaves originals exact', originals=={str(p):p.read_bytes() for root in (store.root,archive.store.root) for p in root.rglob('*') if p.is_file()})
        selected=preview('workspace');setting(configuration_from_preview(selected));turn(selected,'before cancelled preparation')
        prior=copy.deepcopy(runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest'])
        prior_id=runtime.runtime_state['last_navigation_context']['inference_request_id']
        operator('SET_NEXT_REASONING_EFFORT(high,lifecycle)')
        pending=copy.deepcopy(runtime.agent_state.next_inference_plan);before=len(packets)
        with patch.object(runtime,'prepare_navigation',side_effect=runtime.WorkCancelled('fixture preparation cancellation')):
            input_turn('Cancel selected-context preparation.')
        check('cancelled preparation sends nothing',len(packets)==before and runtime.runtime_state['last_model_turn_status']=='cancelled')
        check('cancelled preparation preserves one-turn plan',runtime.agent_state.next_inference_plan==pending)
        check('cancelled preparation has its own current evidence',runtime.runtime_state['last_navigation_context']['status']=='cancelled' and runtime.runtime_state['last_navigation_context']['inference_request_id']!=prior_id)
        check('cancelled preparation preserves old accounted request',runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']==prior)
        cancelled_id=runtime.runtime_state['last_navigation_context']['inference_request_id']
        with patch.object(runtime,'prepare_navigation',side_effect=RuntimeError('fixture unexpected preparation failure')):
            try:input_turn('Fail during preparation.')
            except RuntimeError:pass
            else:raise AssertionError('Unexpected preparation error must propagate')
        failed=runtime.runtime_state['last_navigation_context']
        check('unexpected failure has fresh nonassembled evidence',failed['status']=='failed' and failed['error_type']=='RuntimeError' and not failed['assembled'] and failed['inference_request_id']!=cancelled_id)
        check('unexpected failure preserves ledger and one-turn plan',runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']==prior and runtime.agent_state.next_inference_plan==pending and len(packets)==before)
        turn(selected,'explicit retry after cancellation')
        check('one-turn high used once',packets[-1].get('reasoning_effort')=='high' and runtime.agent_state.next_inference_plan==runtime.create_empty_next_inference_plan())
        turn(selected,'restored reasoning');check('reasoning restored',packets[-1].get('reasoning_effort')=='low')
        store.create('PRIVATE_NAVIGATION_BODY new','Explicit source refresh required')
        originals = {str(p):p.read_bytes() for root in (store.root,archive.store.root) for p in root.rglob('*') if p.is_file()}
        operator('SET_NEXT_REASONING_EFFORT(high,stale-source)');pending=copy.deepcopy(runtime.agent_state.next_inference_plan)
        before=len(packets);prior=copy.deepcopy(runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest'])
        input_turn('Old source version must reject.')
        check('stale source preserves plan and old ledger',len(packets)==before and runtime.agent_state.next_inference_plan==pending and runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']==prior)
        check('stale source never auto retries',not runtime.maybe_run_due_inference_turn() and len(packets)==before)
        selected=preview('workspace');setting(configuration_from_preview(selected));turn(selected,'deliberate refresh and retry')
        check('refreshed retry consumes high once',packets[-1].get('reasoning_effort')=='high')
        original_prepare=runtime.prepare_navigation
        def change_setting_after_freeze(*args,**kwargs):
            check('in-progress evidence belongs to new request',runtime.runtime_state['last_navigation_context']['status']=='preparing')
            result=original_prepare(*args,**kwargs);setting(DEFAULT_CONFIG);return result
        with patch.object(runtime,'prepare_navigation',side_effect=change_setting_after_freeze):turn(selected,'setting change after freeze')
        turn(None,'next request observes changed setting')
        setting(configuration_from_preview(selected));provider_mode[0]='cancel';before=len(packets)
        input_turn('Cancel the admitted fake provider request.')
        check('late provider response is discarded',len(packets)==before+1 and runtime.runtime_state['last_model_turn_status']=='cancelled' and not any('LATE_NAVIGATION_EFFECT' in str(row) for row in runtime.get_chat_history_store()))
        provider_mode[0]='error';input_turn('Explicit retry receives fake failure.');before=len(packets)
        check('provider failure has no automatic replay',not runtime.maybe_run_due_inference_turn() and len(packets)==before)
        provider_mode[0]='normal';turn(selected,'explicit retry after provider failure')
        Path('saved-navigation.json').write_text(runtime.CONTEXT_NAVIGATION)
        decision=bridge_setting(runtime.CONTEXT_NAVIGATION,'navigation-setting-once')
        check('real inbox setting has durable terminal identity',decision['decision']=='duplicate_terminal' and decision['terminal_receipt']['status']=='processed')
    elif stage == 'default_restart':
        check('session setting does not silently survive restart',startup_config==DEFAULT_CONFIG)
        check('startup has no previous in-memory accounting',not runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot().get('latest'))
        decision=bridge_setting(Path('saved-navigation.json').read_text(),'navigation-setting-once')
        check('terminal duplicate cannot enable setting after restart',decision['decision']=='duplicate_terminal' and runtime.CONTEXT_NAVIGATION==DEFAULT_CONFIG)
        conflict=runtime.get_mutation_admission_journal().reserve('SET_NAVIGATION_CONTEXT('+DEFAULT_CONFIG+')',client_id='navigation-lifecycle',request_id='navigation-setting-once')
        check('changed payload retains conflict protection after restart',conflict['decision']=='request_conflict')
        turn(None,'fresh process without explicit configuration')
        setting(Path('saved-navigation.json').read_text());turn(preview('workspace'),'deliberate configuration reload')
    elif stage == 'configured_restart':
        check('explicit startup configuration retained',startup_config==Path('saved-navigation.json').read_text())
        turn(preview('workspace'),'fresh process explicit saved configuration')
    elif stage == 'crash':
        check('crash stage has explicit selected configuration',startup_config==Path('saved-navigation.json').read_text())
        reserved=runtime.get_mutation_admission_journal().reserve('SET_NAVIGATION_CONTEXT('+startup_config+')',client_id='navigation-lifecycle',request_id='navigation-setting-uncertain')
        check('uncertain identity reserved before interruption',reserved['decision']=='admitted')
        provider_mode[0]='crash';input_turn('Interrupted fake model request.')
        raise AssertionError('Parent should interrupt this fixture')
    elif stage == 'after_crash':
        check('crash restart remains default off',startup_config==DEFAULT_CONFIG)
        check('crash restart does not replay request',not runtime.maybe_run_due_inference_turn() and not packets)
        decision=bridge_setting(Path('saved-navigation.json').read_text(),'navigation-setting-uncertain')
        check('uncertain setting identity survives process interruption without replay',decision['decision']=='duplicate_uncertain' and runtime.CONTEXT_NAVIGATION==DEFAULT_CONFIG and not packets)
        setting(Path('saved-navigation.json').read_text());turn(preview('workspace'),'explicit retry after process interruption')
    else:raise AssertionError(stage)
    check('native/network guards never fired',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',stage=stage,checks=checks,check_count=len(checks),requests=len(packets),source_bytes_unchanged=originals=={str(p):p.read_bytes() for root in (store.root,archive.store.root) for p in root.rglob('*') if p.is_file()},real_api_calls=0,native_input_calls=0,real_capture_calls=0)
except Exception as error:
    Path('proof-'+stage+'.json').write_text(json.dumps(dict(status='failed',stage=stage,checks=checks,check_count=len(checks),requests=len(packets),error=str(error)),indent=2))
    raise
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
    runtime.set_agent_running(False);worker.join(2)
    assert not worker.is_alive(), 'Owned command worker did not stop'
    assert not runtime.MODEL_IO.busy, 'Owned transport did not stop'
Path('proof-'+stage+'.json').write_text(json.dumps(dict(proof,owned_threads_stopped=True),indent=2))
'''


def run_lifecycle():
    started=time.monotonic();proof=dict(status='running',stages=[],ownership=[])
    with tempfile.TemporaryDirectory(prefix='.aurora-nav-lifecycle-',dir=ROOT) as directory:
        work=Path(directory).resolve();assert work.parent==ROOT.resolve()
        for name in continuation.harness.COPY_FILES:shutil.copy2(ROOT/name,work/name)
        fixture=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+SETUP+SCENARIOS
        (work/'fixture.py').write_text(fixture,encoding='utf-8')
        try:
            for stage in ('session','default_restart','configured_restart','crash','after_crash'):
                env=dict(os.environ,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',NAVIGATION_STAGE=stage,PYTHONUNBUFFERED='1',OPENAI_API_KEY='test-fixture-key',OPENAI_2023_API_KEY='test-fixture-key')
                env['AURORA_CONTEXT_NAVIGATION']=(work/'saved-navigation.json').read_text() if stage in ('configured_restart','crash') else '{"mode":"off"}'
                flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip','--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
                with (work/('process-'+stage+'.log')).open('w',encoding='utf-8') as log:
                    process=subprocess.Popen([sys.executable,str(work/'fixture.py'),*flags],cwd=work,env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    owner=dict(stage=stage,pid=process.pid,started_at_epoch=time.time(),fixture_path=str(work));proof['ownership'].append(owner)
                    try:
                        if stage=='crash':
                            deadline=time.monotonic()+45
                            while not (work/'crash-entered').exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.05)
                            assert (work/'crash-entered').exists(),'Crash marker was not reached'
                            process.terminate();process.wait(timeout=5)
                            proof['stages'].append(dict(stage=stage,status='interrupted_at_fake_provider',real_api_calls=0))
                        else:
                            code=process.wait(timeout=110)
                            if code!=0:
                                if (work/('proof-'+stage+'.json')).exists():proof['stages'].append(json.loads((work/('proof-'+stage+'.json')).read_text()))
                                raise AssertionError((work/('process-'+stage+'.log')).read_text(encoding='utf-8',errors='replace')[-6500:])
                            proof['stages'].append(json.loads((work/('proof-'+stage+'.json')).read_text()))
                    finally:
                        if process.poll() is None:process.terminate();process.wait(timeout=5)
                        owner['exit_code']=process.returncode
            proof['status']='passed'
        except Exception as error:proof.update(status='failed',error=str(error))
    proof.update(fixture_removed=not work.exists(),elapsed_seconds=round(time.monotonic()-started,3),scope='Guarded full-history fake provider; repeated sessions and process interruption, not wall-clock endurance, live provider, power loss or native input.')
    return proof


if __name__=='__main__':
    result=run_lifecycle();print(json.dumps(result,indent=2));sys.exit(0 if result['status']=='passed' else 1)
