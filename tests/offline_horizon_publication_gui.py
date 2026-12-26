"""Real production pane -> shared inbox -> guarded runtime -> exact receipts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk

from offline_panel_smoke import COPY_FILES, ROOT
from offline_horizon_publication_restart import FIXTURE
sys.path.insert(0,str(ROOT))
from aurora_horizon_draft_panel import HorizonDraftPane
from aurora_control_plane import append_bridge_request, append_jsonl_record, control_plane_paths, journal_offsets, wait_for_command_receipt


def run(evidence_path=None):
    import psutil
    checks=[];errors=[];children=[];ownership={};process=None;app=None;pane=None
    deadline=time.monotonic()+90;started=time.monotonic()
    def check(name,condition):assert condition,name;checks.append(name)
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='.aurora-horizon-gui-') as directory:
        work=Path(directory).resolve();assert work.parent==ROOT.resolve()
        for name in COPY_FILES:shutil.copy2(ROOT/name,work/name)
        (work/'fixture.py').write_text(FIXTURE,encoding='utf-8')
        def read(name):
            try:return json.loads((work/name).read_text(encoding='utf-8-sig'))
            except (OSError,ValueError):return {}
        def until(predicate,label):
            while time.monotonic()<deadline:
                if app is not None:
                    app.state_cache=read('aurora_control_panel_state.json');app.update()
                if errors:raise AssertionError(errors)
                value=predicate()
                if value:return value
                if process.poll() is not None:break
                time.sleep(.04)
            raise AssertionError(label+': '+(work/'runtime.log').read_text(encoding='utf-8',errors='replace')[-3000:])
        def command(text,request_id=None):
            offsets=journal_offsets(work)
            request=append_bridge_request(work,text,raw=True,client_id='horizon_gui198_setup',request_id=request_id)
            receipt=wait_for_command_receipt(work,request['request_id'],client_id=request['client_id'],offsets=offsets,timeout_seconds=10)
            check(text.split('(')[0]+' real receipt',receipt['status']=='processed')
            return receipt
        try:
            env=dict(os.environ,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',AURORA_INPUT_RECOVERY='legacy',
                PYTHONUNBUFFERED='1',AURORA_PYTHON=sys.executable,HORIZON_CASE='completed',HORIZON_PHASE='producer')
            flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip','--no-chat-log-echo',
                '--no-smoke-test','--no-sound','--action-mode','none']
            with (work/'runtime.log').open('w',encoding='utf-8') as log:
                process=subprocess.Popen([sys.executable,str(work/'fixture.py'),*flags],cwd=work,env=env,stdout=log,
                    stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            ownership=dict(pid=process.pid,started_at_epoch=psutil.Process(process.pid).create_time(),fixture_path=str(work))
            until(lambda:read('aurora_control_panel_state.json').get('processes',{}).get('runtime',{}).get('pid')==process.pid,'runtime ready')
            state=read('aurora_control_panel_state.json');check('offline live lock',not state['modes']['live'] and state['locks']['live'])
            command('SET_HORIZON_SYNC(preserve); SET_HORIZON_PROVENANCE(record)')
            command('UPDATE_PINNED_IMMEDIATE("Operator retained; Explicitly removed")','seed')
            command('SHOW_HORIZON_ENTRIES(immediate)');command('SAVE_TASKS(tasks.json)')
            saved_before=(work/'tasks.json').read_bytes()
            app=tk.Tk();app.title('Aurora Horizon Apply — guarded runtime fixture');app.geometry('760x680')
            app.report_callback_exception=lambda *args:errors.append(str(args))
            app.state_cache=read('aurora_control_panel_state.json');sent=[]
            def send(text):
                record=append_bridge_request(work,text,raw=True,client_id='horizon_gui198');sent.append(record);return record
            app.send_raw=send
            app._get_control_panel_settings_snapshot=lambda:({'runtime':{'running':process.poll() is None},
                'state':{'age_seconds':max(0,time.time()-(work/'aurora_control_panel_state.json').stat().st_mtime)}}, {})
            def new_pane():
                p=HorizonDraftPane(app,app,'immediate',root=work);p.pack(fill='both',expand=True);p.set_active(True);return p
            def draft(noop=False):
                pane.load_button.invoke();until(lambda:pane.client.pending is None,'preview receipt')
                check('complete preview through real worker',pane.choices is not None and not pane.stale)
                pane.select_all_button.invoke();pane.keep_button.invoke()
                rows=[str(i) for i,r in enumerate(pane.choices.rows) if (r['kind']=='incoming' if noop else r['text']=='Explicitly removed')]
                pane.tree.selection_set(rows);pane.remove_button.invoke()
                for value in pane.acknowledgements.values():value.set(True)
                pane.changed();pane.limit.set('1');pane.build_button.invoke();until(lambda:pane.client.pending is None,'draft receipt')
                check('reviewed draft ready through real worker',pane.reviewed is not None and not pane.stale)
            pane=new_pane();check('opening does not submit',not sent)
            draft();check('paged draft retains complete selection',pane.page['total']==2 and len(pane.page['entries'])==1)
            pane.apply_button.invoke();original=sent[-1];count=len(sent);pane.apply_button.invoke()
            check('pending GUI blocks duplicate click',len(sent)==count)
            until(lambda:pane.client.pending is None,'apply receipt')
            notice=app.horizon_publication_notice
            check('GUI receives applied in-memory status',notice['state']=='applied' and 'Not saved' in notice['message'])
            command('SHOW_HORIZON_ENTRIES(immediate)');after=read('snapshot.json')['memory']
            check('UI changes actual runtime memory',after['stores']['pinned_immediate_actions']==['Operator retained','Derived incoming'])
            check('UI Apply does not save tasks',(work/'tasks.json').read_bytes()==saved_before)
            offsets=journal_offsets(work);append_jsonl_record(control_plane_paths(work)['inbox'],original)
            duplicate=wait_for_command_receipt(work,original['request_id'],client_id=original['client_id'],offsets=offsets,timeout_seconds=10)
            command('SHOW_HORIZON_ENTRIES(immediate)')
            check('runtime duplicate preserves exact IDs and original evidence',duplicate['duplicate_suppressed']
                and duplicate['memory_command_results']==notice['receipt']['memory_command_results'] and read('snapshot.json')['memory']==after)
            command('SAVE_TASKS(tasks.json)');check('separate save persists v3 result',(work/'tasks.json').read_bytes()!=saved_before
                and read('tasks.json')['state']['horizon_identity']==after['ledger'])
            until(lambda:app.state_cache.get('pinned_immediate_actions')==after['stores']['pinned_immediate_actions'],'fresh horizon export')
            draft(noop=True)
            # Change memory after review without delivering the updated export to Tk.
            command('UPDATE_PINNED_IMMEDIATE("Concurrent writer")')
            pane.apply();until(lambda:pane.client.pending is None,'stale apply receipt')
            check('worker rejects competing writer instead of overwriting',app.horizon_publication_notice['state']=='rejected')
            command('SHOW_HORIZON_ENTRIES(immediate)')
            check('competing memory remains intact',read('snapshot.json')['memory']['stores']['pinned_immediate_actions']==['Concurrent writer'])
            until(lambda:app.state_cache.get('pinned_immediate_actions')==['Concurrent writer'],'concurrent export')
            draft(noop=True);offsets=journal_offsets(work);pane.apply();last=sent[-1];pane.destroy();pane=new_pane()
            check('reopen retains pending uncertainty and exact request',app.horizon_publication_notice['state']=='uncertain'
                and app.horizon_publication_notice['identity']['request_id']==last['request_id'] and pane.reviewed is None)
            completed=wait_for_command_receipt(work,last['request_id'],client_id=last['client_id'],offsets=offsets,timeout_seconds=10)
            check('closing viewer does not cancel real queued command',completed['memory_command_results'][0]['success'])
            check('no guarded input/provider touched',not (work/'forbidden-native-input.txt').exists())
            pane.destroy();check('UI timer and focus observer cleaned',not pane.active and pane._after is None and pane.scroll.focus_binding is None);pane=None
            app.destroy();app=None
            children=[dict(pid=c.pid,started_at_epoch=c.create_time()) for c in psutil.Process(process.pid).children(recursive=True)]
            append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='horizon_gui198_cleanup');process.wait(timeout=12)
            ownership['exit_code']=process.returncode
        finally:
            if pane is not None:pane.destroy()
            if app is not None:app.destroy()
            if process is not None and process.poll() is None:
                p=psutil.Process(process.pid);assert abs(p.create_time()-ownership['started_at_epoch'])<.01
                children=[dict(pid=c.pid,started_at_epoch=c.create_time()) for c in p.children(recursive=True)]
                subprocess.run(['taskkill.exe','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10,check=True)
                process.wait(timeout=5);ownership['exit_code']=process.returncode
            for child in children:
                try:
                    p=psutil.Process(child['pid'])
                    if abs(p.create_time()-child['started_at_epoch'])<.01:p.wait(timeout=5)
                except psutil.NoSuchProcess:pass
            if evidence_path:
                Path(evidence_path).write_text(json.dumps(dict(status='incomplete',checks=checks,
                    ownership=ownership,owned_children=children,callback_errors=errors),indent=2),encoding='utf-8')
        proof=dict(status='passed',checks=checks,count=len(checks),ownership=ownership,owned_children=children,
            callback_errors=errors,real_api_calls=0,native_calls=0,gui_submissions=len(sent),elapsed_seconds=round(time.monotonic()-started,3))
    proof['fixture_removed']=not work.exists();return proof


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--evidence',type=Path);args=parser.parse_args()
    try:proof=run(args.evidence)
    except Exception as error:
        if args.evidence and args.evidence.exists():
            proof=json.loads(args.evidence.read_text());proof.update(status='failed',error=str(error),
                fixture_removed=not Path(proof['ownership']['fixture_path']).exists())
            args.evidence.write_text(json.dumps(proof,indent=2),encoding='utf-8')
        raise
    if args.evidence:args.evidence.write_text(json.dumps(proof,indent=2),encoding='utf-8')
    print(json.dumps(proof,indent=2))
