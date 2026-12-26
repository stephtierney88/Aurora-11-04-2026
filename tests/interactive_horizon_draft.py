"""Bounded production draft window with in-memory receipts, no runtime/provider."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import ttk

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora2_control_panel import AuroraControlPanel
from aurora_horizon_draft_panel import HorizonDraftPane
from aurora_panel_layout import FlowBar
from horizon_draft_fixture import DraftFixture,FixtureClient


def run(proof,seconds=600):
    app=tk.Tk();app.title('Aurora Horizon Draft QA 194 — synthetic only');app.geometry('980x850+80+80')
    AuroraControlPanel._build_styles(app);started=time.time();errors=[];events=[]
    # Match production ancestor-wheel routing; a standalone Tk root otherwise
    # omits the Control Panel's shared binding and falsely appears unscrollable.
    app._scroll_ancestor=lambda widget,event:AuroraControlPanel._scroll_ancestor(app,widget,event)
    app.bind_all('<MouseWheel>',lambda event:AuroraControlPanel._on_main_mousewheel(app,event),add='+')
    app.bind_all('<Shift-MouseWheel>',lambda event:AuroraControlPanel._on_main_mousewheel(app,event),add='+')
    app.report_callback_exception=lambda *args:errors.append(str(args))
    app.state_cache={'settings':{'version':1}}
    app._get_control_panel_settings_snapshot=lambda:({'runtime':{'running':True},'state':{'age_seconds':0}}, {})
    app.send_raw=lambda *_:(_ for _ in ()).throw(AssertionError('No real runtime commands allowed'))
    fixture=DraftFixture();before=fixture.snapshot()
    bar=FlowBar(app);bar.pack(fill='x');bar.add(ttk.Label(bar,text='Synthetic fixture controls'))
    def resize(size):app.geometry(size);events.append(dict(event='resize',size=size))
    for label,size in [('Narrow','420x560'),('Wide','980x850')]:bar.add(ttk.Button(bar,text=label,command=lambda size=size:resize(size)))
    def invalidate():app.state_cache['settings']['version']+=1;events.append(dict(event='invalidate'))
    bar.add(ttk.Button(bar,text='Invalidate snapshot',command=invalidate))
    bar.add(ttk.Button(bar,text='Close fixture',command=app.destroy))
    pane=HorizonDraftPane(app,app,'immediate');pane.pack(fill='both',expand=True);pane.client=FixtureClient(fixture);pane.set_active(True)
    app.bind('<Escape>',lambda _e:app.destroy());app.after(max(1,min(seconds,900))*1000,app.destroy)
    proof.parent.mkdir(parents=True,exist_ok=True)
    proof.write_text(json.dumps(dict(pid=os.getpid(),started_at_epoch=started,state='running',title=app.title()),indent=2))
    try:app.mainloop()
    finally:
        try:
            if app.winfo_exists():app.destroy()
        except tk.TclError:pass
        proof.write_text(json.dumps(dict(pid=os.getpid(),started_at_epoch=started,state='closed',events=events,
            synthetic_commands=fixture.events,callback_errors=errors,memory_unchanged=fixture.snapshot()==before,
            runtime_commands_submitted=0,provider_calls=0,aurora_native_input_capture_calls=0,
            observer_stopped=not pane.active and pane._after is None,focus_bindings_detached=pane.scroll.focus_binding is None),indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--proof',type=Path,required=True);parser.add_argument('--seconds',type=int,default=600)
    args=parser.parse_args();run(args.proof,args.seconds)
