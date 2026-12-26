"""Bounded production widgets with synthetic receipts; no runtime/provider/native worker."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from types import MethodType,SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import aurora2_control_panel as panel
from aurora_input_recovery import InputRecovery,RESULT_SCHEMA
from aurora_recovery_panel import RecoveryPane,ARCHIVE_APPLY,ARCHIVE_PREVIEW


def run(*,demo=False,geometry=None,timeout=300):
    started=time.time();root=tk.Tk();root.withdraw();app=None;window=None
    checks=[];observations=[];errors=[];commands=[]
    root.report_callback_exception=lambda *args:errors.append(str(args))
    deadline=time.monotonic()+(min(timeout,600) if demo else 35)
    def check(name,condition):assert condition,name;checks.append(name)
    def pump(seconds=.04):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            assert time.monotonic()<deadline,'bounded walkthrough deadline'
            root.update();time.sleep(.005)
        assert not errors,errors
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='.aurora-archive-walkthrough-') as directory:
        work=Path(directory).resolve();store=InputRecovery(work/'synthetic.json',allow_archives=True)
        try:
            for n in range(3):
                store.admit('Synthetic private fixture '+str(n),dict(client_id='synthetic',request_id=str(n),message_id=str(n)))
                row=store.snapshot()['entries'][-1];store.act(row['entry_id'],row['version'])
            p=store.compaction_preview(0,100);store.compact(0,100,p['version']);original=store.path.read_bytes()
            app=tk.Toplevel(root);app.withdraw();panel.AuroraControlPanel._build_styles(app)
            app._scroll_ancestor=MethodType(panel.AuroraControlPanel._scroll_ancestor,app)
            app.bind_all('<MouseWheel>',MethodType(panel.AuroraControlPanel._on_main_mousewheel,app),add='+')
            status=dict(runtime=dict(running=True,pid='synthetic174'),state=dict(age_seconds=0))
            readiness=dict(schema_version='aurora_input_recovery_readiness_v1',effective_mode='durable',startup_mode='durable',
                startup_source='synthetic fixture',store_state='open',records_available=True,
                archive_support=dict(effective_mode='verified',startup_mode='off',store_enabled=True,activation_available=True))
            app.state_cache=dict(modes=dict(input_recovery='durable'),conversation_io=dict(input_recovery_readiness=readiness))
            app._get_control_panel_settings_snapshot=lambda:(copy.deepcopy(status),{})
            app.switchboard=SimpleNamespace(focus_setting=lambda key:commands.append('NAVIGATE:'+key))
            app.deiconify=lambda:None;app.lift=lambda:None
            def forbidden(*args,**kwargs):raise AssertionError('No runtime command or settings navigation in this synthetic fixture')
            app.send_raw=forbidden
            owner=RecoveryPane(app,app,work)
            window=owner.open_archives();window.title('Aurora · SYNTHETIC archive walkthrough174')
            if geometry:window.geometry(geometry)
            window.status.set('SYNTHETIC FIXTURE · no live runtime. Preview is read-only; Apply simulates an UNKNOWN receipt.')
            class Client:
                pending=None
                def start(self,command):
                    if self.pending:raise ValueError('Pending synthetic request')
                    commands.append(command);name,args=command.split('(',1);args=args[:-1].split(',')
                    result=dict(schema_version=RESULT_SCHEMA,command=name,success=True,changed=False,effect_status='observed')
                    if name==ARCHIVE_PREVIEW:
                        preview=store.archive_activation_preview(int(args[0]));preview['required_acknowledgement']='activate_v3'
                        result['readback']=preview
                    elif name==ARCHIVE_APPLY:
                        result.update(success=False,effect_status='failed_uncertain',activation_state='unknown',reason='Synthetic lost acknowledgement; store untouched.')
                    elif name=='SHOW_INPUT_RECOVERY_STATUS':result['readback']=copy.deepcopy(readiness)
                    elif name=='PREVIEW_INPUT_RECOVERY_ARCHIVE':result['readback']=store.archive_preview()
                    else:raise AssertionError('Unsupported synthetic request')
                    self.pending=dict(terminal=True,memory_command_results=[result]);return {}
                def poll(self):
                    result=self.pending;self.pending=None;return result
            window.client=Client()
            pump(.2)
            def snapshot():
                return dict(status=window.status.get(),candidate=bool(window.candidate),uncertain=window.uncertain,
                    apply_enabled=not window.apply_button.instate(['disabled']),preview_enabled=not window.preview_button.instate(['disabled']),
                    focus=str(root.focus_get()),size=[window.winfo_width(),window.winfo_height()],
                    details_height=window.details.winfo_height(),details_view=list(window.details.yview()),
                    form_view=list(window.viewport.canvas.yview()))
            if demo:
                while window.winfo_exists() and time.monotonic()<deadline-1:
                    observation=snapshot()
                    if not observations or observation!=observations[-1]:observations.append(observation)
                    pump(.08)
            else:
                window.geometry('440x320+30+30');pump(.2)
                check('dark background fills window gutters',window.cget('background')=='#0b1220')
                check('compact form overflows into a scrollable viewport',window.viewport.canvas.yview()[1]<1)
                check('receipt keeps a readable minimum height',window.details.winfo_height()>=100)
                window.preview_button.invoke();pump(.25)
                check('synthetic preview remains unarmed',window.candidate is not None and window.apply_button.instate(['disabled']))
                observations.append(snapshot())
                window.details.yview_moveto(1);pump()
                check('long original and version descriptors remain scrollable',window.details.yview()[1]==1)
                window.ack.focus_force();pump()
                canvas=window.viewport.canvas
                check('focus reveals acknowledgement below the fold',window.ack.winfo_rooty()>=canvas.winfo_rooty()
                      and window.ack.winfo_rooty()+window.ack.winfo_height()<=canvas.winfo_rooty()+canvas.winfo_height())
                window.preview_button.focus_set();pump()
                check('focus returns to preview controls above the fold',window.preview_button.winfo_rooty()>=canvas.winfo_rooty()
                      and window.preview_button.winfo_rooty()+window.preview_button.winfo_height()<=canvas.winfo_rooty()+canvas.winfo_height())
                window.limit.set('2');pump()
                check('layout interactions retain stale preview rejection',window.candidate is None and not window.acknowledge.get())
                window.preview_button.invoke();pump(.25)
                window.ack.invoke();window.apply_button.invoke();pump(.25)
                check('synthetic unknown receipt freezes apply',window.uncertain and window.apply_button.instate(['disabled']))
                window.viewport.reveal(window.status_label);pump()
                check('unknown outcome remains reachable by scrolling',window.status_label.winfo_rooty()>=canvas.winfo_rooty()
                      and window.status_label.winfo_rooty()+window.status_label.winfo_height()<=canvas.winfo_rooty()+canvas.winfo_height())
                window.status_button.invoke();pump(.25)
                check('status does not release uncertainty',window.uncertain)
                check('status read retains visible unknown explanation','UNKNOWN' in window.summary.get()
                      and window.details.get('1.0','end').startswith('Prior activation outcome remains UNKNOWN'))
                for size in ('840x620+30+30','440x320+30+30'):
                    window.geometry(size);pump(.2)
                    check('resize preserves frozen result '+size,window.uncertain and window.apply_button.instate(['disabled']))
                observations.append(snapshot())
            check('synthetic store unchanged by all interactions',store.path.read_bytes()==original)
            check('no archive files were created',not store.path.with_name(store.path.name+'.archives').exists())
            if window.winfo_exists():window.destroy()
            check('owned polling timer cleaned',window._after is None)
            check('owned viewport bindings cleaned',window.viewport.focus_binding is None and window.viewport.layout_binding is None)
        finally:
            if window is not None and window.winfo_exists():window.destroy()
            if app is not None:app.destroy()
            root.destroy();store.close()
    return dict(status='passed',checks=checks,check_count=len(checks),observations=observations,
        synthetic_commands=commands,real_runtime_commands=0,real_api_calls=0,aurora_native_calls=0,
        demo=demo,callback_errors=errors,ownership=dict(pid=os.getpid(),started_at_epoch=started,fixture_path=str(work)),
        fixture_removed=not work.exists(),owned_windows_closed=True)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--demo',action='store_true')
    parser.add_argument('--geometry');parser.add_argument('--timeout',type=int,default=300)
    parser.add_argument('--output',type=Path);args=parser.parse_args()
    proof=run(demo=args.demo,geometry=args.geometry,timeout=args.timeout)
    if args.output:args.output.write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in proof.items() if k not in ('observations','synthetic_commands')},indent=2))
