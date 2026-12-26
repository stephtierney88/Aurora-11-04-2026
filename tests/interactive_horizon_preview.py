"""Bounded, provider-free native inspection of the production horizon pane.

Only in-memory synthetic receipts are supplied. No real runtime is started.
Fixture controls resize/invalidate synthetic state; they are not product controls.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import ttk

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aurora2_control_panel import AuroraControlPanel
from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_horizon_identity import HORIZON_FIELDS,HorizonIdentityLedger,parse_identity_arguments
from aurora_horizon_preview import build_horizon_refresh_preview
from aurora_horizon_preview_panel import HorizonPreviewPane,COMMAND
from aurora_horizon_provenance import make_write_evidence,updated_provenance
from aurora_panel_layout import FlowBar


def run(proof,seconds=600):
    app=tk.Tk();app.title('Aurora Horizon QA 190 — synthetic only');app.geometry('920x760+80+80')
    AuroraControlPanel._build_styles(app)
    started=time.time();events=[];errors=[];deadline=None
    app.report_callback_exception=lambda *args:errors.append(str(args))
    app.state_cache={'settings':{'version':'synthetic-v1'}}
    status={'runtime':{'running':True},'state':{'age_seconds':0}}
    app._get_control_panel_settings_snapshot=lambda:(status,{})
    def forbidden(*args):raise AssertionError('No real runtime commands allowed')
    app.send_raw=forbidden
    stores={f:[] for f in HORIZON_FIELDS.values()}
    field=HORIZON_FIELDS['immediate']
    stores[field]=['Reach the next doorway after verifying the current screenshot.',
                   'Keep this explicit correction: take the north path, not the blocked south exit.',
                   'Wait for the dialogue to finish before pressing A.',
                   'Older plan without recorded authorship: check whether the parcel was delivered.']
    stores[HORIZON_FIELDS['short']]=['Inspect inventory and confirm the next objective.']
    ledger=HorizonIdentityLedger(stores)
    source='sha256:'+'a'*64
    derived=make_write_evidence('hierarchy','hierarchy_sync',source_id='hierarchical_tasks',source_version=source)
    explicit=make_write_evidence('explicit','edit',actor='synthetic operator')
    for row,event in zip(ledger.rows[field],[derived,derived,make_write_evidence('explicit','replace',actor='synthetic operator'),None]):
        if event:row['provenance']=updated_provenance(None,event,content_changed=True,created=True)
    ledger.rows[field][1]['provenance']=updated_provenance(ledger.rows[field][1]['provenance'],explicit,content_changed=True)
    ledger.schema='aurora_horizon_identity_v2'
    projection={'candidates':{f:[] for f in stores},'caps':{f:3 for f in stores},'omitted_by_cap':{f:0 for f in stores}}
    projection['candidates'][field]=[stores[field][1],'Choose a route only after checking the new screen.']
    projection['omitted_by_cap'][field]=2
    class Client:
        pending=None
        result=None
        fail=False
        def start(self,command):
            options=parse_identity_arguments(COMMAND,command.split('(',1)[1][:-1].split(','))
            events.append({'event':'synthetic_read','command':command,'time':time.time()})
            self.pending=True
            page=build_horizon_refresh_preview(stores,ledger,projection,source,effective_sync='legacy',recording='record',**options)
            self.result=({'terminal':False,'reason':'Synthetic timeout: no automatic retry.'} if self.fail else dict(terminal=True,
                memory_command_results=[dict(command=COMMAND,schema_version=MEMORY_RESULT_SCHEMA,success=True,changed=False,effect_status='unchanged',readback=page)]))
        def poll(self):
            result=self.result;self.result=None;self.pending=None;return result
    bar=FlowBar(app);bar.pack(fill='x')
    bar.add(ttk.Label(bar,text='Synthetic fixture controls'))
    def resize(size):app.geometry(size);events.append({'event':'resize','size':size})
    for label,size in [('Narrow','420x560'),('Wide','920x760')]:bar.add(ttk.Button(bar,text=label,command=lambda size=size:resize(size)))
    def changed():
        app.state_cache['settings']['version']+='x';events.append({'event':'invalidate'})
    bar.add(ttk.Button(bar,text='Invalidate snapshot',command=changed))
    pane=HorizonPreviewPane(app,app);pane.pack(fill='both',expand=True);pane.client=Client()
    def failing():pane.client.fail=not pane.client.fail;events.append({'event':'failure_mode','enabled':pane.client.fail})
    bar.add(ttk.Button(bar,text='Toggle timeout',command=failing))
    bar.add(ttk.Button(bar,text='Close fixture',command=app.destroy))
    app.bind('<Escape>',lambda _e:app.destroy())
    pane.set_active(True)
    deadline=app.after(max(1,min(seconds,900))*1000,app.destroy)
    proof.parent.mkdir(parents=True,exist_ok=True)
    proof.write_text(json.dumps({'pid':os.getpid(),'started_at_epoch':started,'state':'running','title':app.title()},indent=2))
    try:app.mainloop()
    finally:
        try:
            if app.winfo_exists():app.destroy()
        except tk.TclError:pass
        proof.write_text(json.dumps({'pid':os.getpid(),'started_at_epoch':started,'state':'closed','events':events,'callback_errors':errors,
            'runtime_commands_submitted':0,'provider_calls':0,'aurora_native_input_capture_calls':0,
            'observer_stopped':not pane.active and pane._after is None,'focus_bindings_detached':pane.scroll.focus_binding is None},indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--proof',type=Path,required=True);parser.add_argument('--seconds',type=int,default=600)
    args=parser.parse_args();run(args.proof,args.seconds)
