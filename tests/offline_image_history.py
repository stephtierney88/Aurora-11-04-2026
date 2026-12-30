"""Guarded imported-runtime image policy/inbox/profile qualification.

No main loop, native input/capture or provider calls. The child uses copied
source and exact disposable journals; the parent persists ownership on failure.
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

FIXTURE = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + r'''
import copy
import json
import queue
import threading
from unittest.mock import patch
from aurora_control_plane import append_bridge_request, journal_offsets, wait_for_command_receipt, MutationAdmissionJournal

runtime.display_message=lambda *a,**k:None
runtime.write_control_panel_state_snapshot=lambda *a,**k:None
runtime.maybe_run_game_focus_recovery=lambda *a,**k:None
runtime.pyautogui.position=lambda:SimpleNamespace(x=0,y=0)
runtime.active_command_queue=queue.Queue()
results,errors,recent=queue.Queue(),queue.Queue(),[]
context=SimpleNamespace(command_result_queue=results,shared_recent_executed_actions=recent,
    drawing_output_queue=queue.Queue(),shared_image_history=[],image_history_queue=queue.Queue())
runtime.active_runtime_context=context
checks=[];receipts=[];counter=0;proof={};worker=None

def check(name,condition):
    checks.append(dict(name=name,passed=bool(condition)))
    assert condition,name

def drain():
    deadline=time.monotonic()+5
    while runtime.active_command_queue.unfinished_tasks and time.monotonic()<deadline:time.sleep(.005)
    assert not runtime.active_command_queue.unfinished_tasks,'command worker timed out'
    runtime.drain_runtime_command_results(context)
    assert errors.empty(),'command worker reported an error'

def bridge(text, expected='processed', request_id=None):
    global counter
    counter+=1; offsets=journal_offsets(Path.cwd())
    request=append_bridge_request(Path.cwd(),text,raw=True,client_id='image-policy319',request_id=request_id or f'policy-{counter}')
    runtime.poll_external_inbox_messages();drain()
    receipt=wait_for_command_receipt(Path.cwd(),request['request_id'],client_id=request['client_id'],offsets=offsets,timeout_seconds=2)
    check('terminal receipt '+request['request_id'],receipt.get('terminal') is True)
    if expected is not None:check('receipt status '+request['request_id'],receipt.get('status')==expected)
    receipts.append(copy.deepcopy(receipt))
    return receipt

def values():
    return dict(max_images_in_history=runtime.MAX_IMAGES_IN_HISTORY,high_detail=runtime.High_Detail,latest_image_detail=runtime.latest_image_detail)

try:
    check('startup offline with live lock',not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES and runtime.RUNTIME_SETTING_LOCKS['live'])
    runtime.set_agent_running(True)
    worker=threading.Thread(target=runtime.command_handler,args=(runtime.active_command_queue,results,recent,errors),name='aurora-image-policy319')
    worker.start()
    valid=[('SET_MAX_IMAGES_IN_HISTORY(0)','max_images_in_history',0),
           ('SET_MAX_IMAGES_IN_HISTORY(4)','max_images_in_history',4),
           ('SET_HIGH_DETAIL(-2)','high_detail',-2),('SET_HIGH_DETAIL(0)','high_detail',0),
           ('SET_HIGH_DETAIL(2)','high_detail',2),
           *[(f'SET_HIGH_DETAIL({v})','high_detail',v) for v in ('true','all','t','a')],
           *[(f'SET_LATEST_IMAGE_DETAIL({v})','latest_image_detail',v) for v in ('low','high','auto','original')],
           ('set_latest_image_detail(" HIGH ")','latest_image_detail','high')]
    for text,field,value in valid:
        before=values(); receipt=bridge(text); result=receipt['history_command_results'][0]
        check('durable policy readback '+text,result['before']['values']==before and result['after']['values']==values() and values()[field]==value)
        check('policy scope '+text,result['result_kind']=='image_history_policy' and result['version_scope']=='image_history_policy')
    for start,target in [('low','high'),('high','low'),('auto','low'),('original','low')]:
        bridge('SET_LATEST_IMAGE_DETAIL('+start+')')
        check('toggle from '+start,bridge('TOGGLE_LATEST_IMAGE_DETAIL()')['history_command_results'][0]['after']['values']['latest_image_detail']==target)

    for text in ['SET_MAX_IMAGES_IN_HISTORY()','SET_MAX_IMAGES_IN_HISTORY(-1)','SET_HIGH_DETAIL(nope)',
                 'SET_HIGH_DETAIL(1,extra)','SET_LATEST_IMAGE_DETAIL(nope)','TOGGLE_LATEST_IMAGE_DETAIL(extra)']:
        before=values(); receipt=bridge('SET_MAX_IMAGES_IN_HISTORY(7); '+text,expected=None)
        check('malformed rejects before earlier mutation '+text,receipt['status']!='processed' and values()==before and not receipt.get('executed_commands'))

    # Save a real profile, then load only its image fields to preserve the live lock.
    bridge('SET_MAX_IMAGES_IN_HISTORY(5); SET_HIGH_DETAIL(-3); SET_LATEST_IMAGE_DETAIL(original)')
    saved=values(); receipt=bridge('SAVE_PERSONAL_DEFAULTS()')
    saved_bytes=Path(runtime.personal_defaults_path).read_bytes()
    document=json.loads(saved_bytes)
    check('saved profile retains all image fields',all(document['advanced'][k]==v for k,v in saved.items()))
    Path(runtime.personal_defaults_path).write_text(json.dumps({'advanced':saved,'fixture_extension':{'retained':True}}),encoding='utf-8')
    bridge('SET_MAX_IMAGES_IN_HISTORY(1); SET_HIGH_DETAIL(all); SET_LATEST_IMAGE_DETAIL(low)')
    applied=bridge('APPLY_PERSONAL_DEFAULTS(changed_only)')['default_profile_results'][0]
    check('partial saved profile uses existing setters',applied['success'] and values()==saved and set(applied['changed_fields'])=={'advanced.'+key for key in saved})
    reapplied=bridge('APPLY_PERSONAL_DEFAULTS()')['default_profile_results'][0]
    check('legacy reapply still works',reapplied['success'] and values()==saved)
    bridge('SAVE_PERSONAL_DEFAULTS()')
    check('unknown saved fields retained',json.loads(Path(runtime.personal_defaults_path).read_text())['fixture_extension']=={'retained':True})

    # Feedback faults occur after assignment; their typed uncertainty must survive disk receipts.
    original_feedback=runtime.append_runtime_feedback
    def fault(text):
        if text.startswith('Global MAX_IMAGES_IN_HISTORY'):raise OSError('owned post-mutation feedback fault319')
        return original_feedback(text)
    with patch.object(runtime,'append_runtime_feedback',fault):
        receipt=bridge('SET_MAX_IMAGES_IN_HISTORY(2); SET_HIGH_DETAIL(999)',expected='failed',request_id='fault319')
    result=receipt['history_command_results'][0]
    check('uncertain mutation retained in receipt',result['effect_status']=='failed_uncertain' and result['changed'] and result['after']['values']['max_images_in_history']==2)
    check('failure stops tail',receipt['blocked_commands']==['SET_HIGH_DETAIL(999)'] and runtime.High_Detail==-3)
    retry=bridge('SET_MAX_IMAGES_IN_HISTORY(2); SET_HIGH_DETAIL(999)',expected=None,request_id='fault319')
    check('failed batch duplicate cannot replay tail',retry['status']!='processed' and runtime.High_Detail==-3)

    def cancel_feedback(text):
        original_feedback(text)
        if text.startswith('Global latest_image_detail'):runtime.COMMAND_WORK.cancel('owned cancellation after policy assignment319')
    with patch.object(runtime,'append_runtime_feedback',cancel_feedback):
        cancelled=bridge('TOGGLE_LATEST_IMAGE_DETAIL(); SET_HIGH_DETAIL(1000)',expected='cancelled')
    row=cancelled['history_command_results'][0]
    check('cancel after assignment retains uncertainty',row['cancelled'] and row['effect_status']=='failed_uncertain' and runtime.High_Detail==-3)

    bridge('SET_LATEST_IMAGE_DETAIL(low)')
    first=bridge('TOGGLE_LATEST_IMAGE_DETAIL()',request_id='toggle319')
    duplicate=bridge('TOGGLE_LATEST_IMAGE_DETAIL()',expected=None,request_id='toggle319')
    check('duplicate toggle returns original outcome without replay',runtime.latest_image_detail=='high'
          and duplicate['history_command_results']==first['history_command_results']
          and duplicate.get('duplicate_suppressed') is True and duplicate.get('admission_status')=='duplicate_terminal')
    conflict=bridge('SET_LATEST_IMAGE_DETAIL(low)',expected=None,request_id='toggle319')
    check('conflicting duplicate unchanged',runtime.latest_image_detail=='high' and conflict['status']!='processed')
    reopened=MutationAdmissionJournal(Path.cwd(),session_id='image-policy319-reopened')
    check('reopened durable admission retains duplicate',reopened.reserve('TOGGLE_LATEST_IMAGE_DETAIL()',client_id='image-policy319',request_id='toggle319')['decision']=='duplicate_terminal')

    # Consumer calls run under their normal history lock using synthetic rows.
    for mode in ('legacy','metadata','full_text'):
        bridge('SET_TRANSCRIPT_RECORDING('+mode+')')
        for detail,expected in [(2,['low','high','high']),(-2,['high','high','low']),('all',['high']*3),(0,['low']*3),(10**100,['high']*3),(-10**100,['high']*3)]:
            bridge('SET_MAX_IMAGES_IN_HISTORY(3); SET_HIGH_DETAIL('+str(detail)+')')
            with runtime.HISTORY_LOCK:
                runtime.publish_chat_history([dict(role='user',timestamp='2026-11-13 00:00:00',content={'type':'image','data':'fixture-'+str(i),'detail':'low'}) for i in range(3)],'fixture_image_seed',actor='fixture')
                runtime.Recent_images_High=0
                runtime.manage_image_history('fixture-2')
                actual=[r['content']['detail'] for r in runtime.get_chat_history_store() if r['content'].get('type')=='image']
            check(mode+' signed/all detail '+str(detail),actual==expected)
        runtime.MESSAGE_POLICY_MODE='explicit'
        with runtime.HISTORY_LOCK:
            protected=copy.deepcopy(list(runtime.get_chat_history_store()))
            for entry in protected:entry['context_policy']={'protect_eviction':True}
            runtime.publish_chat_history(protected,'fixture_protect_images',actor='fixture')
        bridge('SET_MAX_IMAGES_IN_HISTORY(0)')
        with runtime.HISTORY_LOCK:runtime.manage_image_history('fixture-2')
        check(mode+' explicit protected pool exceeds zero cap',sum(r['content'].get('type')=='image' for r in runtime.get_chat_history_store())==3)
        runtime.MESSAGE_POLICY_MODE='legacy'
        with runtime.HISTORY_LOCK:runtime.manage_image_history('fixture-2')
        check(mode+' legacy zero evicts on update',not any(r['content'].get('type')=='image' for r in runtime.get_chat_history_store()))

    state=runtime.build_control_panel_state_snapshot()
    check('panel exports saved image profile',all(state['defaults']['personal_profile']['advanced'][k]==v for k,v in saved.items()))
    check('all native/network guards unused',not Path('forbidden-native-input.txt').exists())
    check('live remains off',not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES and runtime.RUNTIME_SETTING_LOCKS['live'])
    proof['status']='passed'
except BaseException as error:
    proof.update(status='failed',error=repr(error))
    raise
finally:
    runtime.set_agent_running(False)
    if worker is not None:worker.join(3)
    proof.update(checks=checks,check_count=len(checks),receipts=receipts,owned_threads_stopped=worker is None or not worker.is_alive(),
        real_api_calls=0,native_input_capture_calls=0,synthetic_import_captures=len(import_capture_calls),main_loop=False)
    Path('proof.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
    assert worker is None or not worker.is_alive(),'owned command worker still running'
'''


def run_smoke(report_path, *, fixture=FIXTURE, prefix='.aurora-image-policy319-'):
    import psutil
    report_path=Path(report_path).resolve()
    if report_path.exists():raise ValueError('Report already exists')
    report={'status':'starting','ownership':{},'scope':'guarded imported runtime and real command worker/inbox; no main loop'}
    process=None;work=None
    def persist():report_path.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    try:
        with tempfile.TemporaryDirectory(prefix=prefix,dir=ROOT) as directory:
            work=Path(directory).resolve();assert work.parent==ROOT.resolve()
            report['ownership']['fixture_path']=str(work);persist()
            try:
                for name in COPY_FILES:shutil.copy2(ROOT/name,work/name)
                (work/'fixture.py').write_text(fixture,encoding='utf-8')
                flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip',
                    '--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
                env=dict(os.environ,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',PYTHONUNBUFFERED='1')
                with (work/'process.log').open('w',encoding='utf-8') as log:
                    process=subprocess.Popen([sys.executable,str(work/'fixture.py'),*flags],cwd=work,env=env,
                        stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    report['ownership'].update(pid=process.pid,created_at_epoch=psutil.Process(process.pid).create_time());persist()
                    process.wait(timeout=100)
                if (work/'proof.json').exists():report['proof']=json.loads((work/'proof.json').read_text())
                if process.returncode!=0:raise AssertionError((work/'process.log').read_text(errors='replace')[-4500:])
                assert report['proof']['status']=='passed' and report['proof']['owned_threads_stopped']
                report['status']='passed'
            finally:
                if process is not None:
                    if process.poll() is None:
                        process.terminate()
                        try:process.wait(timeout=5)
                        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
                    report['ownership']['exit_code']=process.returncode
                if (work/'proof.json').exists():report['proof']=json.loads((work/'proof.json').read_text())
    except BaseException as error:
        report.update(status='failed',error=repr(error));raise
    finally:
        report['fixture_removed']=work is not None and not work.exists();persist()
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args();result=run_smoke(args.report)
    print(json.dumps(dict(status=result['status'],checks=result['proof']['check_count'],ownership=result['ownership'],fixture_removed=result['fixture_removed'])))
