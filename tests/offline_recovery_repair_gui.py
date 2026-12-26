"""Actual RecoveryPane, disposable stores and synthetic receipts; no runtime/provider/input imports."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aurora_input_recovery import InputRecovery, RESULT_SCHEMA
from aurora_recovery_panel import RecoveryPane
from aurora_control_plane import control_plane_paths
from aurora_delivery_receipts import TurnDelivery


def run(demo=False):
    checks=[]; calls=[]; errors=[]; observations=[]
    with tempfile.TemporaryDirectory(prefix='.aurora-repair-gui-',dir=ROOT) as directory:
        work=Path(directory); store=InputRecovery(work/'store.json')
        root=tk.Tk(); root.withdraw(); root.title('Aurora · synthetic input Recovery QA 306')
        width=min(1000,root.winfo_screenwidth()-100)
        height=min(760,root.winfo_screenheight()-130)
        root.geometry(f'{width}x{height}+30+30'); root.minsize(500,min(480,height))
        if demo:
            from aurora2_control_panel import AuroraControlPanel
            AuroraControlPanel._build_styles(root)
        root.report_callback_exception=lambda kind,value,trace:errors.append(f'{kind.__name__}: {value}')
        root.after(540000 if demo else 55000,root.destroy)
        root.state_cache=dict(modes=dict(input_recovery='durable'))
        fresh=[True]; fault=[None]
        root._get_control_panel_settings_snapshot=lambda:({'runtime':{'running':True},'state':{'age_seconds':0 if fresh[0] else 30}}, {})
        paths=control_plane_paths(work)
        def admit(index):
            identity=dict(client_id='synthetic',request_id=f'input-{index}',message_id=f'message-{index}')
            store.admit(f'Synthetic example {index}: preparation exited before dispatch. No model was called.',identity)
            store.claim([identity])
            with patch.object(store,'_publish',side_effect=OSError('synthetic failed abandonment')):
                try:store.abandon_claims([identity],undispatched=True)
                except OSError:pass
            return next(r for r in store.snapshot()['entries'] if r['identity']==identity)
        def send(command):
            calls.append(command)
            identity=dict(client_id='synthetic-panel',request_id=f'command-{len(calls)}',message_id=f'control-{len(calls)}')
            name,args=command.rstrip(')').split('(',1); args=args.split(',') if args else []
            result=dict(schema_version=RESULT_SCHEMA,command=name,success=True)
            try:
                if name=='SHOW_INPUT_RECOVERY': result['readback']=store.snapshot(*map(int,args))
                elif name=='PREVIEW_INPUT_RECONCILIATION': result['readback']=store.preview_reconciliation(*args,paths['bridge_log'])
                elif name=='RECONCILE_INPUT_DELIVERY': result.update(store.reconcile_delivery(*args,paths['bridge_log']))
                else:raise AssertionError('Fixture only permits snapshot and explicit reconciliation commands.')
            except Exception as error:result.update(success=False,reason=str(error))
            record=dict(identity,event='command_result',terminal=True,memory_command_results=[result])
            if fault[0]=='timeout':
                fault[0]=None
                return identity
            if fault[0]=='malformed':
                result.pop('readback',None);fault[0]=None
            if fault[0]=='command-text' and name=='PREVIEW_INPUT_RECONCILIATION':
                result['readback']['apply_command']='RETRY_INPUT(untrusted)';fault[0]=None
            def deliver():
                with paths['command_log'].open('a',encoding='utf-8') as target:target.write(json.dumps(record)+'\n')
            root.after(30,deliver)
            return identity
        root.send_raw=send
        pane=RecoveryPane(root,root,work);pane.pack(fill='both',expand=True)
        root.bind('<F6>',lambda e:root.geometry('520x510'))
        root.bind('<F7>',lambda e:root.geometry(f'{width}x{height}'))
        root.bind('<F8>',lambda e:(fresh.__setitem__(0,not fresh[0]),pane.update_controls()))
        def observe():
            state=dict(size=[root.winfo_width(),root.winfo_height()],focus=str(root.tk.call('focus')),
                       status=pane.status.get(),details=pane.details.get('1.0','end')[:1300],
                       selection=list(pane.tree.selection()),fresh=fresh[0],valid=pane.valid,
                       preview=bool(pane._repair),apply_disabled=pane.apply_repair.instate(['disabled']),
                       retry_disabled=pane.retry.instate(['disabled']),viewport=list(pane.viewport.canvas.yview()),
                       commands=len(calls))
            if not observations or observations[-1]!=state:observations.append(state)
            root.after(100,observe)
        def check(name,condition):
            assert condition,name
            checks.append(name)
        def until(predicate):
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                root.update()
                assert not errors,errors
                if predicate():return
                time.sleep(.01)
            raise AssertionError('Fixture wait timed out: '+pane.status.get())
        def refresh(row):
            pane.load();until(lambda:not pane.client.pending)
            pane.tree.selection_set(row['entry_id']);pane.select()
        def preview():
            pane.preview_repair.invoke();until(lambda:not pane.client.pending)
        try:
            one,two=admit(1),admit(2)
            refresh(one);preview()
            check('owner proof shown with restart limit',pane._repair is not None and 'lost on restart' in pane.details.get('1.0','end'))
            check('repair preview does not enable retry',pane.retry.instate(['disabled']) and not pane.apply_repair.instate(['disabled']))
            fresh[0]=False;pane.update_controls()
            check('stale availability erases preview and details',pane._repair is None and pane.apply_repair.instate(['disabled']) and 'REPAIR PREVIEW' not in pane.details.get('1.0','end'))
            fresh[0]=True;refresh(one)
            pane.preview_repair.invoke()
            pane.tree.selection_set(two['entry_id']);pane.select()
            pane.tree.selection_set(one['entry_id']);pane.select()
            until(lambda:not pane.client.pending)
            check('selection changed away and back while pending rejects receipt',pane._repair is None and 'changed during preview' in pane.status.get())
            refresh(one);fault[0]='malformed';preview()
            check('malformed preview stays blocked',pane._repair is None and pane.apply_repair.instate(['disabled']))
            refresh(one);fault[0]='timeout';pane.preview_repair.invoke()
            pane.client.pending['deadline']=0;until(lambda:not pane.client.pending)
            check('preview timeout requires reinspection',not pane.valid and pane._repair is None and 'timed out' in pane.status.get())
            refresh(one);preview()
            store.reconcile_delivery(one['entry_id'],one['version'],pane._repair['evidence_version'],paths['bridge_log'])
            pane.apply_repair.invoke();until(lambda:not pane.client.pending)
            check('stale apply rejection never enables retry',pane._repair is None and 'changed/reloaded' in pane.status.get() and pane.retry.instate(['disabled']))
            refresh(two);fault[0]='command-text';preview();pane.apply_repair.invoke();until(lambda:not pane.client.pending)
            check('apply constructs command instead of trusting returned text',calls[-1].startswith('RECONCILE_INPUT_DELIVERY(') and not any(c.startswith('RETRY_INPUT') for c in calls))
            check('confirmed repair has no unknown attempt label','Confirmed bookkeeping repair' in pane.status.get() and 'attempt unknown' not in pane.status.get())
            check('old details are labeled until refresh','RETAINED SNAPSHOT' in pane.details.get('1.0','end'))
            refresh(two)
            check('repair preserves original identity and text',pane.selected()['phase']=='not_sent' and pane.selected()['attempt']==1 and pane.selected()['identity']==two['identity'] and pane.selected()['text']==two['text'])
            check('retry still requires distinct action',not pane.retry.instate(['disabled']) and pane.apply_repair.instate(['disabled']))
            check('duplicate admission still suppressed',store.admit(two['text'],two['identity']) is False)
            three=admit(3);refresh(three);preview();fault[0]='timeout';pane.apply_repair.invoke()
            pane.client.pending['deadline']=0;until(lambda:not pane.client.pending)
            check('lost apply receipt consumes candidate without resend',pane._repair is None and pane.apply_repair.instate(['disabled']) and 'outcome unknown' in pane.status.get())
            count=len(calls);pane.apply_selected_repair()
            check('repeated click after unknown outcome sends nothing',len(calls)==count)
            refresh(three);check('refresh reveals committed repair',pane.selected()['phase']=='not_sent')
            four=admit(4);refresh(four);preview()
            root.state_cache['modes']['input_recovery']='legacy';pane.update_controls()
            check('legacy switch clears candidate',pane._repair is None and not pane.valid)
            root.state_cache['modes']['input_recovery']='durable';refresh(four)
            identity=dict(client_id='synthetic',request_id='reply-before-snapshot',message_id='message-5')
            store.admit('Synthetic response arrived; its commands have NOT been admitted or executed.',identity)
            store.claim([identity])
            def emit(event, **fields):
                with paths['bridge_log'].open('a',encoding='utf-8') as target:
                    target.write(json.dumps(dict(event=event,**fields))+'\n')
            def guard(delivery,phase):
                store.delivery(delivery.references,phase,delivery.inference_request_id,delivery.sequence+1,
                               delivery.request_started or phase=='submitted')
            delivery=TurnDelivery(emit,[identity],guard=guard)
            for phase in ('preparing','prepared','submitted'):delivery.emit(phase)
            delivery.guard=None;delivery.emit('responded')
            five=next(r for r in store.snapshot()['entries'] if r['identity']==identity)
            refresh(five);preview()
            check('response preview distinguishes delivery from command completion',
                  'submitted → responded' in pane.details.get('1.0','end') and
                  'command completion is not established' in pane.details.get('1.0','end'))
            count=len(calls);version=store.snapshot()['entries'][-1]['version']
            pane.inspect_selected()
            check('inspect sends no command and preserves frozen candidate',len(calls)==count and pane._repair is not None
                  and store.snapshot()['entries'][-1]['version']==version)
            check('details keyboard traversal remains available',bool(pane.details.bind('<Tab>')) and bool(pane.tree.bind('<Return>')))
            pane.apply_repair.invoke();until(lambda:not pane.client.pending)
            check('repair receipt does not claim completed commands','bookkeeping repair' in pane.status.get()
                  and 'or prove action success' in pane.status.get())
            refresh(five)
            check('responded retained input blocks retry and repair',pane.selected()['phase']=='responded'
                  and pane.retry.instate(['disabled']) and pane.preview_repair.instate(['disabled'])
                  and 'command completion is not established' in pane.details.get('1.0','end'))
            check('response repair retains identity text and attempt',pane.selected()['identity']==identity
                  and pane.selected()['text']==five['text'] and pane.selected()['attempt']==five['attempt'])
            check('responded original stays duplicate protected',store.admit(five['text'],identity) is False)
            before=len(calls);pane.act('RETRY_INPUT')
            check('responded retry method sends nothing',len(calls)==before)
            fresh[0]=False;pane.update_controls();before=len(calls);pane.inspect_selected()
            check('stale retained inspection stays read only and labeled',len(calls)==before and
                  'RETAINED SNAPSHOT' in pane.details.get('1.0','end') and pane.apply_repair.instate(['disabled']))
            fresh[0]=True;refresh(four)
            if demo:
                root.deiconify();root.after(100,observe);root.mainloop()
            check('no callback errors',not errors)
        finally:
            try:root.destroy()
            except tk.TclError:pass
            store.close()
        proof=dict(status='passed',checks=checks,check_count=len(checks),commands=calls,pid=os.getpid(),fixture_path=str(work),
                   real_api_calls=0,aurora_native_calls=0,displayed=demo,observations=observations)
    proof['fixture_removed']=not work.exists()
    return proof


if __name__=='__main__':print(json.dumps(run('--demo' in sys.argv),indent=2))
