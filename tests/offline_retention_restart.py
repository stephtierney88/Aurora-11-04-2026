"""Real-main retention policy lifecycle and separately guarded model payload checks.

Only copied synthetic state, exact owned processes and a fake provider are used.
No pending readback/task/provider restoration or provider consumption is implied.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from offline_panel_smoke import COPY_FILES, ROOT
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE

MAIN_FIXTURE = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + r'''
import json
import os
runtime.pyautogui.position=lambda:SimpleNamespace(x=0,y=0)
runtime.display_message=lambda *a,**k:None
runtime.maybe_run_game_focus_recovery=lambda *a,**k:None
case,phase=os.environ['RETENTION_CASE'],os.environ['RETENTION_PHASE']
original_execute=runtime.execute_command_entry

def write_json(name,value):
    path=Path(name);temporary=path.with_suffix('.temporary')
    with temporary.open('w',encoding='utf-8') as f:
        json.dump(value,f);f.flush();os.fsync(f.fileno())
    os.replace(temporary,path)

def values():
    return {key:getattr(runtime,key) for key in (
        'enable_unimportant_messages','enable_important_messages','ADD_UMSGS_TO_HISTORY',
        'ADD_IMSGS_TO_HISTORY','CHECK_UMSGS_DECAY','CHECK_IMSGS_DECAY')}

def barrier(entry,result=None):
    write_json('boundary.json',dict(pid=os.getpid(),entry=entry,result=result,values=values()))
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        if entry['request_id']=='queued-policy' and Path('release-queue').exists():return
        time.sleep(.02)
    raise AssertionError('Owned parent missed barrier')

def execute(entry):
    target=entry.get('request_id')=='publication' and phase=='producer'
    if entry.get('request_id')=='queued-policy':barrier(entry)
    if entry.get('request_id')=='publication':
        with Path('dispatches.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps(dict(pid=os.getpid(),request_id=entry['request_id']))+'\n')
    result=original_execute(entry)
    if target and case=='effect_before_receipt':barrier(entry,result)
    write_json('snapshot.json',dict(request_id=entry.get('request_id'),values=values(),
        readbacks=runtime.COMMAND_READBACKS.snapshot(),task=runtime.TASK_CONTINUATION.snapshot()))
    return result

runtime.execute_command_entry=execute
runtime.main()
'''


def run_restart(report_path):
    import psutil
    sys.path.insert(0,str(ROOT))
    from aurora_control_plane import (append_bridge_request,append_jsonl_record,
        control_plane_paths,journal_offsets,read_jsonl_from,wait_for_command_receipt)
    report_path=Path(report_path).resolve()
    if report_path.exists():raise ValueError('Report already exists')
    proof=dict(status='starting',checks=[],ownership=[],owned_children=[],cases=[],receipts=[],real_api_calls=0,native_calls=0)
    started=time.monotonic();deadline=started+240;process=None;root=None
    def persist():report_path.write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    def check(name,condition):
        assert condition,name
        proof['checks'].append(name)
    try:
        with tempfile.TemporaryDirectory(dir=ROOT,prefix='.aurora-retention-restart324-') as directory:
            root=Path(directory).resolve();assert root.parent==ROOT.resolve()
            proof['fixture_path']=str(root);persist()
            for case in ('completed','effect_before_receipt'):
                work=root/case;work.mkdir();process=None;counter=0;client='retention-restart324'
                for name in COPY_FILES:shutil.copy2(ROOT/name,work/name)
                (work/'fixture.py').write_text(MAIN_FIXTURE,encoding='utf-8')
                paths=control_plane_paths(work)

                def read(name):
                    try:return json.loads((work/name).read_text(encoding='utf-8-sig'))
                    except (OSError,ValueError):return {}

                def until(predicate,label,seconds=20):
                    stop_at=min(deadline,time.monotonic()+seconds)
                    while time.monotonic()<stop_at:
                        value=predicate()
                        if value:return value
                        if process.poll() is not None:break
                        time.sleep(.03)
                    log=(work/'process.log').read_text(encoding='utf-8',errors='replace')
                    raise AssertionError(case+': '+label+': '+log[-4500:])

                def receipt(request,offsets,status='processed'):
                    result=wait_for_command_receipt(work,request['request_id'],client_id=client,offsets=offsets,timeout_seconds=12)
                    check(case+': terminal '+request['request_id'],result.get('terminal') and result.get('status')==status)
                    proof['receipts'].append(result)
                    return result

                def command(text,request_id=None,status='processed'):
                    nonlocal counter
                    counter+=1;offsets=journal_offsets(work)
                    request=append_bridge_request(work,text,raw=True,client_id=client,request_id=request_id or f'{case}-{counter}')
                    result=receipt(request,offsets,status)
                    until(lambda:read('snapshot.json').get('request_id')==request['request_id'],'exact snapshot')
                    return result

                def snapshot():
                    command('SHOW_RUNTIME()')
                    return read('snapshot.json')

                def launch(phase):
                    nonlocal process
                    (work/'snapshot.json').unlink(missing_ok=True)
                    env=dict(os.environ,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',
                        AURORA_INPUT_RECOVERY='legacy',PYTHONUNBUFFERED='1',AURORA_PYTHON=sys.executable,
                        RETENTION_CASE=case,RETENTION_PHASE=phase)
                    flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip',
                        '--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
                    with (work/'process.log').open('w',encoding='utf-8') as log:
                        process=subprocess.Popen([sys.executable,str(work/'fixture.py'),*flags],cwd=work,env=env,
                            stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    proof['ownership'].append(dict(case=case,phase=phase,pid=process.pid,
                        created_at_epoch=psutil.Process(process.pid).create_time(),fixture_path=str(work)));persist()
                    state=until(lambda:read('aurora_control_panel_state.json') if
                        read('aurora_control_panel_state.json').get('processes',{}).get('runtime',{}).get('pid')==process.pid else None,'main startup')
                    check(case+': '+phase+' offline/live locked',not state['modes']['live'] and state['locks']['live'])
                    return snapshot()

                def stop(crash=False):
                    if process is None:return
                    if process.poll() is None:
                        parent=psutil.Process(process.pid)
                        assert abs(parent.create_time()-proof['ownership'][-1]['created_at_epoch'])<.01
                        owned=[dict(pid=p.pid,created_at_epoch=p.create_time()) for p in parent.children(recursive=True)]
                        proof['owned_children'].extend(owned);persist()
                        if crash:subprocess.run(['taskkill.exe','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10,check=True)
                        else:append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='retention-cleanup324')
                        process.wait(timeout=12)
                        for child in owned:
                            try:
                                p=psutil.Process(child['pid'])
                                if abs(p.create_time()-child['created_at_epoch'])<.01:p.wait(timeout=5)
                            except psutil.NoSuchProcess:pass
                        proof['ownership'][-1]['intentional_crash']=crash
                    proof['ownership'][-1]['exit_code']=process.returncode;persist()

                try:
                    initial=launch('producer')['values']
                    command('SET_UNIMPORTANT_MESSAGES(on); SET_IMPORTANT_MESSAGES(off); SET_ADD_UMSGS_TO_HISTORY(off); SET_ADD_IMSGS_TO_HISTORY(on); SET_UMSGS_DECAY_CHECK(off); SET_IMSGS_DECAY_CHECK(on)')
                    saved=snapshot()['values']
                    command('SAVE_PERSONAL_DEFAULTS()')
                    profile=work/'aurora_personal_defaults.json'
                    # Keep the saved retention fields alone, avoiding unrelated live-mode profile values.
                    check(case+': profile location exists',profile.exists())
                    profile.write_text(json.dumps({'advanced':{key.lower():value for key,value in saved.items()},'fixture_extension':{'preserved':True}}),encoding='utf-8')
                    profile_bytes=profile.read_bytes()
                    if case=='completed':
                        offsets=journal_offsets(work)
                        queued=append_bridge_request(work,'TOGGLE_UMSGS(); SET_IMPORTANT_MESSAGES(on)',raw=True,client_id=client,request_id='queued-policy')
                        boundary=until(lambda:read('boundary.json'),'queued barrier')
                        check('queued policy has no early effect',boundary['values']==saved)
                        command('CANCEL_ACTIVE_WORK()')
                        (work/'release-queue').write_text('release',encoding='utf-8')
                        cancelled=receipt(queued,offsets,'cancelled')
                        check('cancelled queue has no execution or policy publication',not cancelled.get('executed_commands') and not cancelled.get('history_command_results'))
                        check('queued cancellation preserves values',snapshot()['values']==saved)
                        (work/'boundary.json').unlink()
                    offsets=journal_offsets(work)
                    request=append_bridge_request(work,'TOGGLE_UMSGS()',raw=True,client_id=client,request_id='publication')
                    if case=='completed':
                        published=receipt(request,offsets)
                        observed=snapshot()['values']
                        check('completed typed policy readback exact',published['history_command_results'][0]['before']['values']==saved and published['history_command_results'][0]['after']['values']==observed)
                        stop()
                    else:
                        boundary=until(lambda:read('boundary.json'),'effect before terminal receipt')
                        observed=boundary['values']
                        check('pre-receipt effect and typed result preserved',boundary['result']['history_command_results'][0]['after']['values']==observed)
                        stop(crash=True)
                    check(case+': toggle took one effect',observed==dict(saved,enable_unimportant_messages=False))
                    dispatches=(work/'dispatches.jsonl').read_bytes()
                    restarted=launch('consumer')
                    check(case+': unsaved effect not implicitly restored',restarted['values']==initial)
                    check(case+': session-only pending readbacks not restored',not restarted['readbacks']['records'])
                    check(case+': saved profile original retained',profile.read_bytes()==profile_bytes)
                    command('APPLY_PERSONAL_DEFAULTS()')
                    check(case+': explicit saved policy restored',snapshot()['values']==saved)
                    check(case+': unknown profile fields preserved',profile.read_bytes()==profile_bytes)
                    offsets=journal_offsets(work);append_jsonl_record(paths['inbox'],request)
                    suppressed=until(lambda:next((r for r in read_jsonl_from(paths['bridge_log'],offsets['bridge_log'])[0]
                        if r.get('event')=='mutation_duplicate_suppressed' and r.get('request_id')=='publication'),None),'restart duplicate')
                    expected='duplicate_terminal' if case=='completed' else 'duplicate_uncertain'
                    check(case+': duplicate classification',suppressed['admission_status']==expected)
                    duplicate=wait_for_command_receipt(work,'publication',client_id=client,offsets=offsets,timeout_seconds=8)
                    proof['receipts'].append(duplicate)
                    check(case+': duplicate no replay',snapshot()['values']==saved and (work/'dispatches.jsonl').read_bytes()==dispatches)
                    if case=='completed':
                        check('duplicate retains original outcome and identity',duplicate['history_command_results']==published['history_command_results'] and duplicate['mutation_admission_id']==published['mutation_admission_id'])
                    offsets=journal_offsets(work)
                    conflict=append_bridge_request(work,'SET_IMPORTANT_MESSAGES(on)',raw=True,client_id=client,request_id='publication')
                    receipt(conflict,offsets,'request_conflict')
                    check(case+': conflicting payload has no effect',snapshot()['values']==saved)
                    check(case+': no forbidden native/network call',not (work/'forbidden-native-input.txt').exists())
                    stop();proof['cases'].append(dict(case=case,duplicate=expected,initial=initial,saved=saved,observed=observed))
                finally:stop(crash=True)
        proof.update(status='passed',check_count=len(proof['checks']),runtime_starts=len(proof['ownership']),
            intentional_crashes=sum(p.get('intentional_crash',False) for p in proof['ownership']))
    except BaseException as error:
        proof.update(status='failed',error=repr(error));raise
    finally:
        proof.update(fixture_removed=root is not None and not root.exists(),elapsed_seconds=round(time.monotonic()-started,3));persist()
    return proof


def readback_fixture():
    from offline_continuation_smoke import SCENARIOS
    setup=SCENARIOS.split('proof = {}',1)[0]
    return CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0] + setup + r'''
manifests=[];proof={};base_provider=provider
def inspect_provider(packet,token):
    for message in packet['payload']['messages']:
        content=message.get('content')
        if isinstance(content,str) and content.startswith('Command execution readbacks'):
            manifests.append(json.loads(content.split('\n',1)[1]))
    return base_provider(packet,token)
runtime.perform_model_http_request=inspect_provider
try:
    check('reviewed path enabled by shared commands',operator('SET_TASK_CONTINUATION(bounded); SET_TASK_MAX_MODEL_TURNS(20); SET_TASK_MAX_SECONDS(240); SET_READBACK_SCOPE(reviewed); SET_READBACK_WAKE(on)')['success'])
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    from aurora_retention_controls import RETENTION_SETS, RETENTION_TOGGLES
    commands=[name+'(on)' for name in RETENTION_SETS]+[name+'()' for name in RETENTION_SETS]+[name+'()' for name in RETENTION_TOGGLES]
    for text in commands:
        reply[0]='Executed Commands:\n'+text
        check('model-origin response '+text,bool(input_turn('Review the synthetic retention policy: '+text)))
        # Honor real policy admission, including review when required.
        pending=operator('SHOW_PENDING()')['pending_command_results'][0]
        held=next((row for row in pending['entries'] if row['command']==text),None)
        if held:
            check('held command explicit approval '+text,operator('APPROVE_PENDING(id:'+held['pending_id']+',version:'+pending['after_version']+')')['success'])
        task_id=runtime.TASK_CONTINUATION.snapshot()['task_id']
        rows=[r for r in runtime.COMMAND_READBACKS.snapshot()['records'] if r['task_id']==task_id and r['phase']=='pending' and 'history_command_results' in r['families']]
        check('retention receipt task correlation '+text,len(rows)==1 and rows[0]['origin_inference_request_id'] and rows[0]['receipt_id'] and rows[0]['phase']=='pending')
        row=rows[0]
        check('policy evidence remains exact and bounded '+text,not row['payload_truncated'] and row['results']['history_command_results'][0]['result_kind']=='retention_policy')
        reply[0]='Fixture acknowledged the local policy receipt.'
        count=len(manifests)
        check('follow-up request '+text,bool(runtime.maybe_run_due_inference_turn()))
        drain()
        check('one actual prepared payload '+text,len(manifests)==count+1)
        manifest=manifests[-1]
        selected=next(r for r in manifest['records'] if r['record_id']==row['record_id'])
        check('same exact evidence in request '+text,selected['results']==row['results'] and manifest==runtime.runtime_state['last_prompt_diagnostics']['command_readbacks'])
        check('no images or pending replay '+text,not calls[-1]['image_attached'] and not runtime.COMMAND_READBACKS.pending(task_id) and not runtime.maybe_run_due_inference_turn())
        result=next(r for r in reversed(recent) if r.get('command_batch_id')==row['command_batch_id'])
        before=runtime.COMMAND_READBACKS.snapshot()
        runtime.ingest_command_result(result)
        check('duplicate ingestion leaves queue unchanged '+text,runtime.COMMAND_READBACKS.snapshot()==before)
    check('legacy discovery path remains selectable',operator('SET_READBACK_SCOPE(discovery)')['success'])
    reply[0]='Executed Commands:\nSET_UNIMPORTANT_MESSAGES(off)'
    check('legacy model response dispatches',bool(input_turn('Use the old discovery scope.')))
    pending=operator('SHOW_PENDING()')['pending_command_results'][0]
    held=next((r for r in pending['entries'] if r['command']=='SET_UNIMPORTANT_MESSAGES(off)'),None)
    if held:
        check('legacy explicit review remains available',operator('APPROVE_PENDING(id:'+held['pending_id']+',version:'+pending['after_version']+')')['success'])
    check('legacy policy still executes',runtime.enable_unimportant_messages is False)
    task_id=runtime.TASK_CONTINUATION.snapshot()['task_id']
    check('legacy scope does not publish reviewed results',not runtime.COMMAND_READBACKS.pending(task_id))
    check('guards untouched',not Path('forbidden-native-input.txt').exists())
    proof['status']='passed'
except BaseException as error:
    proof.update(status='failed',error=repr(error));raise
finally:
    runtime.set_agent_running(False);worker.join(3)
    proof.update(checks=checks,check_count=len(checks),manifests=manifests,requests=calls,
        owned_threads_stopped=not worker.is_alive(),main_loop=False,real_api_calls=0,native_input_capture_calls=0)
    Path('proof.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
    assert not worker.is_alive(),'owned worker remains'
'''


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--readbacks',action='store_true')
    args=parser.parse_args()
    if args.readbacks:
        from offline_image_history import run_smoke
        result=run_smoke(args.report,fixture=readback_fixture(),prefix='.aurora-retention-readback324-')
    else:result=run_restart(args.report)
    print(json.dumps(dict(status=result['status'],checks=result.get('check_count',result.get('proof',{}).get('check_count')),fixture_removed=result['fixture_removed'])))
