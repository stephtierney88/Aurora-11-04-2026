"""Owned full-panel/main/inbox context preview fixture; optional bounded visible walkthrough."""
import argparse,hashlib,json,os,shutil,subprocess,sys,tempfile,time
from pathlib import Path
import psutil
from offline_panel_smoke import ROOT,COPY_FILES
from offline_chat_context_preview import MAIN as FIXTURE
sys.path.insert(0,str(ROOT))
from aurora_chat_operator import encode_request
from aurora_chat_workspace_policy import workspace_policy
from aurora_control_plane import append_bridge_request,journal_offsets,wait_for_command_receipt


from support_gui_fixture import worker


def run(report,interactive=False):
    report=Path(report).resolve()
    if report.exists():raise ValueError('Use a fresh report path.')
    evidence=dict(status='running',checks=[],processes=[],real_provider_calls=0,native_input_capture_calls=0)
    children=[];root=None;serial=0
    def save():report.write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    def same(row):
        try:return abs(psutil.Process(row['pid']).create_time()-row['created'])<.01
        except psutil.NoSuchProcess:return False
    try:
        with tempfile.TemporaryDirectory(prefix='.aurora-support-gui386-',dir=ROOT) as folder:
            root=Path(folder).resolve();assert root.parent==ROOT.resolve();work=root/'runtime';work.mkdir()
            evidence['root']=str(root);save()
            for name in COPY_FILES:shutil.copy2(ROOT/name,work/name)
            (work/'fixture.py').write_text(FIXTURE,encoding='utf-8')
            def spawn(args,label):
                with (work/(label+'.log')).open('wb') as out:
                    p=subprocess.Popen([sys.executable,'-E','-X','utf8',*args],cwd=work,stdout=out,stderr=subprocess.STDOUT,
                        env=dict(os.environ,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',AURORA_PYTHON=sys.executable,PYTHONUNBUFFERED='1'),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                row=dict(pid=p.pid,created=psutil.Process(p.pid).create_time(),label=label);children.append((p,row));evidence['processes'].append(row);save();return p
            def call(action,**fields):
                nonlocal serial
                serial+=1;offsets=journal_offsets(work);req=append_bridge_request(work,encode_request(action,**fields),raw=True,client_id='fixture386',request_id='req-'+str(serial))
                receipt=wait_for_command_receipt(work,req['request_id'],client_id=req['client_id'],offsets=offsets,timeout_seconds=60)
                rows=[x for x in receipt.get('memory_command_results',[]) if x.get('command')=='CHAT_WORKSPACE'];assert len(rows)==1 and rows[0]['success'],receipt
                return rows[0]['readback']
            try:
                runtime=spawn([str(work/'fixture.py'),'--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip','--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none'],'runtime')
                deadline=time.monotonic()+30
                while not (work/'aurora_control_panel_state.json').exists() and time.monotonic()<deadline:
                    assert runtime.poll() is None;time.sleep(.05)
                state=call('status');state=call('open',session_id=state['session_id'],root=str(root/'catalog'));owner={k:state[k] for k in ('session_id','owner_id')}
                chat=call('create',**owner,title='Owned support fixture',request_id='create')['chat']['chat_id']
                other=call('create',**owner,title='Other isolated Chat',request_id='other')['chat']['chat_id'];scope=dict(owner,chat_id=chat)
                ctx=call('context',**scope)
                call('save_context',**scope,config=dict(instructions='CONTEXT_386',references=[]),version=ctx['version'],request_id='ctx')
                (work/'seed.json').write_text(json.dumps(dict(chat=chat,other=other)))
                args=[str(Path(__file__).resolve()),'--worker',str(work)]+(['--interactive'] if interactive else [])
                gui=spawn(args,'panel');print(json.dumps(dict(work=str(work),panel_pid=gui.pid,report=str(report))),flush=True)
                gui.wait(timeout=750 if interactive else 240)
                assert gui.returncode==0,(work/'panel.log').read_text(errors='replace')[-4000:]
                evidence['checks'].append('actual support panel and existing Queue/Run completed')
                gui2=spawn([str(Path(__file__).resolve()),'--worker',str(work),'--resume'],'panel-reopen');gui2.wait(timeout=90)
                assert gui2.returncode==0,(work/'panel-reopen.log').read_text(errors='replace')[-3500:]
                count=len((work/'synthetic-requests.jsonl').read_text().splitlines());assert count==1
                evidence.update(synthetic_transport_calls=count,status='passed')
                evidence['checks'].append('only explicit Run reached synthetic transport')
                append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='fixture386-stop');runtime.wait(timeout=25);assert runtime.returncode==0
            finally:
                for p,row in reversed(children):
                    descendants=[dict(pid=q.pid,created=q.create_time()) for q in psutil.Process(row['pid']).children(recursive=True)] if same(row) else []
                    row['descendants']=descendants
                    if p.poll() is None and same(row):
                        if row['label']=='runtime':
                            append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='fixture386-cleanup')
                            try:p.wait(timeout=15)
                            except subprocess.TimeoutExpired:pass
                        if p.poll() is None:
                            for child in reversed(descendants):
                                if same(child):psutil.Process(child['pid']).terminate()
                            if same(row):p.terminate();p.wait(timeout=8)
                    row.update(stopped=not same(row),exit_code=p.returncode)
                    for child in descendants:
                        if same(child):psutil.Process(child['pid']).wait(timeout=5)
                        child['stopped']=not same(child)
                for name in ('panel-proof','panel-reopen'):
                    p=work/(name+'.json')
                    if p.exists():evidence[name]=json.loads(p.read_text())
                evidence['logs']={p.name:p.read_text(errors='replace')[-4000:] for p in work.glob('*.log')};save()
    except BaseException as error:evidence.update(status='failed',error=str(error));raise
    finally:evidence['fixture_removed']=root is not None and not root.exists();save()
    return evidence


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--worker',type=Path);p.add_argument('--report',type=Path);p.add_argument('--interactive',action='store_true');p.add_argument('--resume',action='store_true');a=p.parse_args()
    if a.worker:worker(a.worker,a.interactive,a.resume)
    else:
        r=run(a.report,a.interactive);print(json.dumps(dict(status=r['status'],checks=len(r['checks']),fixture_removed=r['fixture_removed'])))
