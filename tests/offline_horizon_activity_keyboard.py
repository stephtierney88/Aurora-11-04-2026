"""Guarded Horizon keyboard/Activity workflow; --interactive enables scoped native QA.

Production widgets and shared dashboard projection read a disposable synthetic journal.
No runtime, provider, capture or desktop-input backend is started.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import aurora2_control_panel as panel_module
from aurora2_control_panel import AuroraControlPanel
from aurora_control_plane import control_plane_paths
from aurora_horizon_draft_panel import HorizonDraftPane
from aurora_panel_layout import FocusViewport, FlowBar
from horizon_draft_fixture import DraftFixture
from offline_horizon_publication_layout import PublicationClient


class JournalClient(PublicationClient):
    def __init__(self,fixture,root):
        super().__init__(fixture);self.root=root

    def start(self,command):
        identity=super().start(command)
        if command.startswith('APPLY_HORIZON_REFRESH('):
            row=dict(self.result,command=command,timestamp='2026-11-11T17:00:00+00:00',status='completed')
            with control_plane_paths(self.root)['command_log'].open('a',encoding='utf-8') as handle:
                handle.write(json.dumps(row)+'\n')
        return identity


class Fixture(tk.Tk):
    """Only production presentation methods; no Control Panel process constructor."""
    for _name in ('_build_styles','_build_dashboard_tab','_dashboard_detail_widget','_layout_dashboard_cards',
                  '_update_dashboard_wrap','_write_text','_show_dashboard_receipt','open_dashboard_receipt',
                  'show_activity_request','refresh_dashboard','toggle_dashboard_popout','open_dashboard_popout',
                  'close_dashboard_popout','_is_dashboard_popout_open','_scroll_ancestor','_on_main_mousewheel'):
        locals()[_name]=getattr(AuroraControlPanel,_name)

    def __init__(self,root):
        super().__init__();self.title('Aurora Horizon Apply QA 199 — synthetic only');self.geometry('980x850+80+80')
        self.errors=[];self.events=[];self.report_callback_exception=lambda *args:self.errors.append(str(args))
        self._build_styles();self.state_cache={'settings':{'version':1}}
        self._get_control_panel_settings_snapshot=lambda:({'runtime':{'running':True},'state':{'age_seconds':0}}, {})
        self.send_raw=self.open_execution_inspector=lambda *_:(_ for _ in ()).throw(AssertionError('Live work forbidden'))
        self.bind_all('<MouseWheel>',self._on_main_mousewheel,add='+')
        self.bind_all('<Shift-MouseWheel>',self._on_main_mousewheel,add='+')
        self.dashboard_popout_window=self.dashboard_receipt_window=None
        self.dashboard_popout_text=self.dashboard_text=self.dashboard_receipt_text=None
        self.dashboard_wrap_var=tk.BooleanVar(value=True);self.dashboard_status_var=tk.StringVar()
        self.dashboard_popout_summary_var=tk.StringVar();self.dashboard_summary_vars={}
        self._last_dashboard_event_signature=None;self._dashboard_events_by_iid={}
        bar=FlowBar(self);bar.pack(fill='x')
        bar.add(ttk.Label(bar,text='Synthetic fixture controls'))
        for text,size in [('Narrow','420x560'),('Wide','980x850')]:
            bar.add(ttk.Button(bar,text=text,command=lambda size=size:self.geometry(size)))
        bar.add(ttk.Button(bar,text='Horizon plans',command=lambda:self.show_tab('Horizon plans')))
        bar.add(ttk.Button(bar,text='Close fixture',command=self.destroy))
        self.notebook=ttk.Notebook(self);self.notebook.pack(fill='both',expand=True);self.pages={}
        self._build_dashboard_tab()
        holder=ttk.Frame(self.notebook);self.notebook.add(holder,text='Horizon plans');self.pages['Horizon plans']=holder
        self.fixture=DraftFixture();self.client=JournalClient(self.fixture,root)
        self.pane=HorizonDraftPane(holder,self,'immediate',root=root);self.pane.pack(fill='both',expand=True)
        self.pane.client=self.client;self.pane.set_active(True);self.show_tab('Horizon plans')
        self.pane.tree.bind('<<TreeviewSelect>>',lambda _e:self.events.append(dict(event='selection',
            rows=self.pane.tree.selection(),focus=self.pane.tree.focus())),add='+')
        self.bind('<Escape>',lambda _e:self.destroy())

    def _new_work_page(self,name):
        view=FocusViewport(self.notebook);self.notebook.add(view,text=name);self.pages[name]=view
        return view.inner

    def show_tab(self,name):
        if name not in self.pages:return False
        self.notebook.select(self.pages[name]);self.events.append(dict(event='view',name=name));return True


def run(proof=None,interactive=False,seconds=600,geometry=None):
    checks=[];started=time.time();app=None;result={}
    with tempfile.TemporaryDirectory(prefix='.aurora-horizon-199-',dir=Path(__file__).resolve().parents[1]) as work:
        work=Path(work)
        with patch.object(panel_module,'ROOT',work):
            app=Fixture(work)
            if geometry:app.geometry(geometry)
            def save(state):
                result.update(pid=os.getpid(),started_at_epoch=started,fixture_path=str(work),state=state,
                    checks=checks,count=len(checks),callback_errors=app.errors,events=app.events,
                    synthetic_commands=app.client.sent,last_notice=getattr(app,'horizon_publication_notice',None),
                    real_runtime_commands=0,provider_calls=0,aurora_native_input_capture_calls=0)
                if proof:proof.write_text(json.dumps(result,indent=2),encoding='utf-8')
            def pump():
                app.update();time.sleep(.02);app.update();assert not app.errors,app.errors
            def check(name,value):assert value,name;checks.append(name)
            def poll():
                p.tick()
                if p._after is not None:p.after_cancel(p._after);p._after=None
                pump()
            p=app.pane
            try:
                save('running')
                if interactive:
                    app.after(max(1,min(seconds,900))*1000,app.destroy);app.mainloop()
                else:
                    pump();p.load();poll();sent=len(app.client.sent);before=app.fixture.snapshot()
                    p.tree.focus_force();pump()
                    def key(event):p.tree.event_generate(event);pump()
                    check('initial comparison focus is first row',p.tree.focus()=='0')
                    key('<Shift-Down>');check('Shift Down extends',p.tree.selection()==('0','1'))
                    check('detail follows focused end',p.choices.rows[1]['text'] in p.detail.get('1.0','end'))
                    key('<Shift-End>');check('Shift End extends to final row',len(p.tree.selection())==3)
                    key('<Shift-Up>');check('reversing shrinks range',p.tree.selection()==('0','1'))
                    key('<End>');key('<Shift-Home>');check('reverse range works',len(p.tree.selection())==3)
                    key('<Up>');key('<Up>');check('boundary stable and plain key resets range',p.tree.selection()==('0',))
                    key('<Control-a>');check('Ctrl A retained',len(p.tree.selection())==3)
                    check('selection does not choose or submit',len(app.client.sent)==sent and all(x is None for x in p.choices.actions) and before==app.fixture.snapshot())
                    p.choose(True);p.tree.selection_set('0');p.choose(False)
                    for value in p.acknowledgements.values():value.set(True)
                    p.changed();p.build();poll();check('draft review enables Apply',bool(p.reviewed))
                    p.apply();poll();notice=copy.deepcopy(app.horizon_publication_notice);sent=len(app.client.sent)
                    check('new Activity action enabled after identity',str(p.activity_button['state'])=='normal')
                    p.open_activity();pump()
                    check('matching request uses shared Activity',app.dashboard_receipt_window.winfo_exists() and 'gui-fixture' in app.dashboard_receipt_text.get('1.0','end'))
                    check('inspection never resends or resolves notice',len(app.client.sent)==sent and app.horizon_publication_notice==notice)
                    app.dashboard_receipt_window.destroy()
                    app.open_dashboard_popout();pump();check('Dashboard popout shares projection',
                        app.dashboard_popout_text.get('1.0','end-1c')==panel_module.format_operator_dashboard(app.dashboard_snapshot));app.close_dashboard_popout()
                    identity=notice['identity']
                    for field in ('client_id','request_id'):
                        wrong=dict(identity);wrong[field]+='-different'
                        r=app.show_activity_request(wrong);pump()
                        check('no prefix or wrong '+field+' match',r['status']=='not_retained' and not app.dashboard_events_tree.selection())
                    with patch.object(panel_module,'build_operator_dashboard',side_effect=OSError('synthetic contention')):
                        r=app.show_activity_request(identity);check('failed refresh cannot claim stale match',r['status']=='unavailable' and not app.dashboard_events_tree.selection())
                    check('missing identity refuses navigation',app.show_activity_request({})['status']=='unavailable')
                    app.horizon_publication_notice['identity']=None;p.controls();check('unknown identity disables shortcut',str(p.activity_button['state'])=='disabled')
                    app.horizon_publication_notice=notice;p.controls();app.show_tab('Horizon plans')
                    for size in ('420x560','980x850'):
                        app.geometry(size);pump();p.activity_button.focus_set();p.scroll.reveal(p.activity_button);pump()
                        x=p.activity_button.winfo_rootx()-p.scroll.canvas.winfo_rootx();y=p.activity_button.winfo_rooty()-p.scroll.canvas.winfo_rooty()
                        check(size+' Activity control reachable',x>=-2 and x+p.activity_button.winfo_width()<=p.scroll.canvas.winfo_width()+2 and -20<=y<p.scroll.canvas.winfo_height())
                    check('legacy command and receipt authority unchanged',len(app.client.sent)==sent and app.horizon_publication_notice==notice)
            finally:
                try:
                    if app.winfo_exists():app.destroy()
                except tk.TclError:pass
                save('closed');result['observer_stopped']=not p.active and p._after is None
    result['fixture_removed']=not work.exists()
    if proof:proof.write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--proof',type=Path);parser.add_argument('--interactive',action='store_true');parser.add_argument('--seconds',type=int,default=600)
    parser.add_argument('--geometry',choices=('420x560','680x580','980x850'))
    args=parser.parse_args();print(json.dumps(run(args.proof,args.interactive,args.seconds,args.geometry),indent=2))
