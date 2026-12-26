"""Bounded synthetic recording soak and abrupt restart matrix; no native/model I/O."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from offline_panel_smoke import COPY_FILES
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+r'''
import copy
import json
import os
import queue
import statistics
import threading
from aurora_transcript_store import TranscriptStore
from aurora_transcript_runtime import projected_rows

phase=os.environ['AURORA_TRANSCRIPT_PROBE_PHASE']
runtime.display_message=lambda *a,**k:None
runtime.write_control_panel_state_snapshot=lambda *a,**k:None
runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
runtime.CHECK_UMSGS_DECAY=runtime.CHECK_IMSGS_DECAY=False
runtime.active_command_queue=queue.Queue()
results,errors,recent=queue.Queue(),queue.Queue(),[]
runtime.set_agent_running(True)
worker=threading.Thread(target=runtime.command_handler,args=(runtime.active_command_queue,results,recent,errors),name='transcript-endurance-command-worker')
worker.start()
checks=[]
proof=dict(phase=phase,checks=checks)
def check(name,condition):
    assert condition,name
    checks.append(name)
def save():
    with Path(phase+'.json').open('w',encoding='utf-8') as f:
        json.dump(proof,f,indent=2);f.flush();os.fsync(f.fileno())
def operator(text):
    prior=recent[-1] if recent else None
    runtime.enqueue_or_execute_command(text,is_user=True,source='transcript_endurance')
    deadline=time.monotonic()+8
    while runtime.active_command_queue.unfinished_tasks and time.monotonic()<deadline:time.sleep(.005)
    assert not runtime.active_command_queue.unfinished_tasks,'worker deadline'
    assert recent and recent[-1] is not prior and errors.empty(),'worker result/error'
    return recent[-1]
def has(text):return any(text in str(row.get('content')) for row in runtime.get_chat_history_store())
def all_events(store,cid):
    events=[];after=0
    while True:
        page=store.read(cid,after=after,limit=73)
        events.extend(page['events'])
        if page['next_after'] is None:return events
        after=page['next_after']
def materialize(events):
    rows={};order=[];pending={}
    for event in events:
        p=event['payload']
        if event['kind']=='baseline':rows={r['message_id']:r for r in p['entries']};order=p['order']
        elif event['kind']=='mutation_intent':pending[event['operation_id']]=p
        elif event['kind']=='mutation_applied':
            change=pending.pop(event['operation_id'])
            assert change['before_order']==order
            for row in change['removed']:assert rows.pop(row['message_id'])==row
            for edit in change['edited']:
                assert rows[edit['message_id']]==edit['before'];rows[edit['message_id']]=edit['after']
            for row in change['added']:assert row['message_id'] not in rows;rows[row['message_id']]=row
            order=change['after_order']
        elif event['kind']=='mutation_aborted':pending.pop(event['operation_id'])
    assert not pending
    return [rows[key] for key in order]

try:
    check('native/model actions disabled',not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES)
    if phase=='soak':
        check('legacy starts without recorder',runtime.TRANSCRIPT_MODE=='legacy' and not Path('aurora_transcripts').exists())
        proof['profiles']=[]
        deadline=time.monotonic()+180
        for mode in ('full_text','metadata'):
            check(mode+' setting admitted',operator('SET_TRANSCRIPT_RECORDING('+mode+')')['success'])
            rec=runtime.TRANSCRIPT_RECORDER;latencies=[];windows=[]
            runtime.publish_chat_history([dict(message_id=mode+'-seed-'+str(n),role='user',model='synthetic-probe',
                Exemption='None',content={'type':'text','text':'SOAK_ORIGINAL_seed '+('context fixture '*64)}) for n in range(64)],'probe_window_seed',actor='fixture')
            for i in range(1200):
                assert time.monotonic()<deadline,'soak deadline'
                started=time.perf_counter()
                with runtime.HISTORY_LOCK:
                    rows=copy.deepcopy(list(runtime.get_chat_history_store()))
                    if i%4==0 or not rows:
                        rows.append(dict(message_id=mode+'-'+str(i),role='user' if i%8==0 else 'assistant',
                            model='synthetic-probe',Exemption='None',content={'type':'text','text':'SOAK_ORIGINAL_'+str(i)+' '+('context fixture '*64)}))
                    elif i%4==1:
                        row=next((r for r in reversed(rows) if r.get('model')=='synthetic-probe'),None)
                        if row:row['content']['text']+=' edited';row['pinned']=bool(i%3)
                    elif i%4==2:
                        rows=list(reversed(rows))
                    else:
                        row=next((r for r in rows if r.get('model')=='synthetic-probe'),None)
                        if row:rows.remove(row)
                    # Keep a representative, bounded active window while journal length grows.
                    if len(rows)>96:rows=rows[-96:]
                    runtime.publish_chat_history(rows,'synthetic_long_session',actor='fixture')
                if i%60==0:
                    check(mode+' worker pin '+str(i),operator('PIN(worker checkpoint '+mode+' '+str(i)+')')['success'])
                latencies.append((time.perf_counter()-started)*1000)
                if (i+1)%300==0:
                    timings=latencies[-300:];windows.append(dict(mutations=i+1,median_ms=round(statistics.median(timings),3),
                        p95_ms=round(sorted(timings)[int(len(timings)*.95)-1],3),db_bytes=rec.store.path.stat().st_size))
            started=time.perf_counter();verified=rec.store.verify(rec.conversation_id);verify_ms=(time.perf_counter()-started)*1000
            events=all_events(rec.store,rec.conversation_id)
            check(mode+' recorded history reconstructs exactly',materialize(events)==projected_rows(runtime.get_chat_history_store(),mode,rec.secrets))
            check(mode+' no unresolved outcomes',verified['unresolved_intents']==0)
            check(mode+' no unexplained gaps',rec.gaps==0)
            if mode=='metadata':check('metadata omits original bodies','SOAK_ORIGINAL_' not in json.dumps(events))
            proof['profiles'].append(dict(mode=mode,mutations=1200,events=verified['verified_events'],verify_ms=round(verify_ms,3),
                median_ms=round(statistics.median(latencies),3),p95_ms=round(sorted(latencies)[int(len(latencies)*.95)-1],3),
                maximum_ms=round(max(latencies),3),windows=windows,conversation_id=rec.conversation_id))
        check('legacy restored after soak',operator('SET_TRANSCRIPT_RECORDING(legacy)')['success'])
    elif phase.startswith('crash_'):
        check('enabled before crash',operator('SET_TRANSCRIPT_RECORDING(full_text)')['success'])
        rec=runtime.TRANSCRIPT_RECORDER;append=rec.store.append
        sentinel='PROBE_'+phase
        proof.update(conversation_id=rec.conversation_id,sentinel=sentinel)
        def interrupted(cid,kind,payload,**kwargs):
            if phase=='crash_before_outcome' and kind=='mutation_applied':
                proof.update(crash_point='live assignment before outcome',live_change_observed=has(sentinel));save();os._exit(52)
            event=append(cid,kind,payload,**kwargs)
            if phase=='crash_after_intent' and kind=='mutation_intent':
                proof.update(crash_point='intent before live assignment',live_change_observed=has(sentinel));save();os._exit(51)
            if phase=='crash_after_outcome' and kind=='mutation_applied':
                proof.update(crash_point='outcome committed before caller receipt',live_change_observed=has(sentinel));save();os._exit(53)
            return event
        rec.store.append=interrupted
        operator('PIN('+sentinel+')')
        raise AssertionError('Crash point was not reached')
    elif phase.startswith('restart_'):
        earlier=json.loads(Path(phase.replace('restart_','crash_')+'.json').read_text(encoding='utf-8'))
        store=TranscriptStore('aurora_transcripts');before=store.verify(earlier['conversation_id'])
        expected=0 if phase=='restart_after_outcome' else 1
        check('prior journal has expected uncertainty',before['unresolved_intents']==expected)
        check('startup did not replay old history',not has(earlier['sentinel']))
        check('recording mode is explicit on restart',runtime.TRANSCRIPT_MODE=='legacy')
        check('new recording boundary enabled',operator('SET_TRANSCRIPT_RECORDING(full_text)')['success'])
        rec=runtime.TRANSCRIPT_RECORDER
        check('restart uses a different recording identity',rec.conversation_id!=earlier['conversation_id'])
        check('new baseline does not invent predecessor',rec.store.read(rec.conversation_id)['events'][0]['payload']['parent_conversation_id']=='')
        check('restart leaves prior journal unchanged',store.verify(earlier['conversation_id'])==before)
        proof.update(previous_boundary=earlier['conversation_id'],current_boundary=rec.conversation_id,prior=before)
    elif phase=='contention':
        check('enable contention profile',operator('SET_TRANSCRIPT_RECORDING(full_text)')['success'])
        rec=runtime.TRANSCRIPT_RECORDER
        with rec.store.connection(write=True) as db:
            db.execute('BEGIN IMMEDIATE');started=time.monotonic()
            failed=operator('PIN(blocked by actual writer lock)')
            proof['blocked_command_ms']=round((time.monotonic()-started)*1000,3)
            check('intent contention blocks mutation',not failed['success'] and not has('blocked by actual writer lock'))
            db.execute('ROLLBACK')
        check('recorder remains faulted after contention',runtime.transcript_runtime.snapshot(runtime)['status']=='faulted')
        check('no silent retry after unlock',not operator('PIN(no silent retry)')['success'] and not has('no silent retry'))
        check('operator can disable faulted recording',operator('SET_TRANSCRIPT_RECORDING(legacy)')['success'])
        check('legacy still works',operator('PIN(legacy after contention)')['success'])
        check('fresh metadata boundary after fault',operator('SET_TRANSCRIPT_RECORDING(metadata)')['success'])
        rec=runtime.TRANSCRIPT_RECORDER;append=rec.store.append
        intent_ready,locked,release=threading.Event(),threading.Event(),threading.Event()
        lock_errors=[]
        def completion_locker():
            try:
                assert intent_ready.wait(8),'intent lock trigger'
                with rec.store.connection(write=True) as db:
                    db.execute('BEGIN IMMEDIATE');locked.set()
                    assert release.wait(8),'completion lock release'
                    db.execute('ROLLBACK')
            except BaseException as e:lock_errors.append(str(e));locked.set()
        locker=threading.Thread(target=completion_locker,name='transcript-completion-locker');locker.start()
        def hold_after_intent(cid,kind,payload,**kwargs):
            event=append(cid,kind,payload,**kwargs)
            if kind=='mutation_intent' and not intent_ready.is_set():
                intent_ready.set();assert locked.wait(8) and not lock_errors,'completion writer lock'
            return event
        rec.store.append=hold_after_intent
        try:
            result=operator('PIN(applied before completion contention)')
            item=result['history_command_results'][0]
            check('completion contention reports uncertainty',item['transcript']['status']=='applied_recording_uncertain')
            check('applied mutation was not rolled back',has('applied before completion contention'))
        finally:
            release.set();locker.join(3)
            assert not locker.is_alive() and not lock_errors,'completion locker cleanup'
            rec.store.append=append
        check('unresolved intent survives reopen',TranscriptStore(rec.store.root).verify(rec.conversation_id)['unresolved_intents']==1)
        check('legacy escape after uncertain completion',operator('SET_TRANSCRIPT_RECORDING(legacy)')['success'])
        check('new boundary for cancellation',operator('SET_TRANSCRIPT_RECORDING(full_text)')['success'])
        rec=runtime.TRANSCRIPT_RECORDER;append=rec.store.append
        def cancel_after_intent(cid,kind,payload,**kwargs):
            event=append(cid,kind,payload,**kwargs)
            if kind=='mutation_intent':runtime.COMMAND_WORK.cancel('fixture cancelled after durable intent')
            return event
        rec.store.append=cancel_after_intent
        try:
            result=operator('PIN(cancelled durable command)')
            check('cancelled worker mutation does not apply',not result['success'] and not has('cancelled durable command'))
        finally:rec.store.append=append
        check('cancellation records abort not pending intent',rec.store.verify(rec.conversation_id)['unresolved_intents']==0 and
            any(e['kind']=='mutation_aborted' for e in all_events(rec.store,rec.conversation_id)))
        check('legacy escape after cancellation',operator('SET_TRANSCRIPT_RECORDING(legacy)')['success'])
    elif phase=='startup_enabled':
        check('environment opt-in retained',runtime.TRANSCRIPT_MODE=='full_text')
        runtime.update_chat_history('user','startup opted-in text')
        rec=runtime.TRANSCRIPT_RECORDER
        check('startup opt-in records without setter',rec and rec.store.verify(rec.conversation_id)['verified_events']>=3)
        check('startup records its current baseline only',not has('PROBE_crash_after_intent'))
    check('native/network guards never fired',not Path('forbidden-native-input.txt').exists())
    proof['status']='passed'
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
    runtime.set_agent_running(False);worker.join(3)
    assert not worker.is_alive(),'command worker did not stop'
    assert not runtime.MODEL_IO.busy,'model worker unexpectedly active'
proof['owned_threads_stopped']=True
save()
'''


def run_probe(*,report_progress=True):
    started=time.monotonic();results=[];ownership=[]
    phases=[('soak',0),('crash_after_intent',51),('restart_after_intent',0),('crash_before_outcome',52),
            ('restart_before_outcome',0),('crash_after_outcome',53),('restart_after_outcome',0),('contention',0),('startup_enabled',0)]
    with tempfile.TemporaryDirectory(prefix='.aurora-transcript-endurance-',dir=ROOT) as directory:
        work=Path(directory).resolve();assert work.parent==ROOT.resolve()
        for name in COPY_FILES:shutil.copy2(ROOT/name,work/name)
        (work/'fixture.py').write_text(FIXTURE,encoding='utf-8')
        flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip','--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
        for phase,expected in phases:
            env=dict(os.environ,AURORA_TRANSCRIPT_PROBE_PHASE=phase,AURORA_TRANSCRIPT_RECORDING='full_text' if phase=='startup_enabled' else 'legacy',
                AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',PYTHONUNBUFFERED='1')
            with (work/(phase+'.log')).open('w',encoding='utf-8') as log:
                process=subprocess.Popen([sys.executable,'fixture.py',*flags],cwd=work,env=env,stdout=log,stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                ownership.append(dict(phase=phase,pid=process.pid,started_at_epoch=time.time(),fixture_path=str(work)))
                try:code=process.wait(timeout=210 if phase=='soak' else 40)
                finally:
                    if process.poll() is None:process.terminate();process.wait(timeout=5)
            if code!=expected:raise AssertionError(phase+' exit '+str(code)+'\n'+(work/(phase+'.log')).read_text(encoding='utf-8',errors='replace')[-4500:])
            result=json.loads((work/(phase+'.json')).read_text(encoding='utf-8'));result['exit_code']=code;results.append(result)
            if report_progress:print(json.dumps(dict(phase=phase,status='expected crash' if expected else 'passed',checks=len(result['checks']))),flush=True)
        proof=dict(status='passed',scope='Accelerated synthetic mutations and restarted production command workers; not native/background-main acceptance',
            phases=results,ownership=ownership,real_api_calls=0,elapsed_seconds=round(time.monotonic()-started,3))
    proof['fixture_removed']=not work.exists();return proof


if __name__=='__main__':print(json.dumps(run_probe(),indent=2))
