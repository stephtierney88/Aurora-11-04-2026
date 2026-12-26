"""Bounded synthetic horizon inspector geometry/focus/error checks; no runtime I/O."""
import json
from pathlib import Path
import sys
import time
import tkinter as tk

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aurora_horizon_preview_panel import HorizonPreviewPane
from test_horizon_preview_panel import sample


def run():
    root=tk.Tk();root.withdraw();window=None
    checks=[];errors=[];sent=[];samples=[]
    deadline=time.monotonic()+50
    root.report_callback_exception=lambda *args:errors.append(str(args))
    def check(name,value):
        assert value,name
        checks.append(name)
    def pump(seconds=.03):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            assert time.monotonic()<deadline,'fixture deadline'
            root.update();time.sleep(.003)
        assert not errors,errors
    class Client:
        pending=None
        result=None
        def start(self,text):sent.append(text);self.pending=True
        def poll(self):
            result=self.result
            if result is not None:self.result=None;self.pending=None
            return result
    try:
        window=tk.Toplevel(root);window.title('Aurora · synthetic horizon preview QA')
        window.state_cache={}
        window.send_raw=lambda *_:(_ for _ in ()).throw(AssertionError('No real commands allowed'))
        status={'runtime':{'running':True},'state':{'age_seconds':0}}
        window._get_control_panel_settings_snapshot=lambda:(status,{})
        pane=HorizonPreviewPane(window,window);pane.pack(fill='both',expand=True);pane.client=Client()
        pane.set_active(True);window.geometry('680x480');pump(.2)
        check('opening inspector sends no command',not sent)
        pane.refresh();check('pending disables scope and repeated refresh',str(pane.scope['state'])=='disabled' and str(pane.refresh_button['state'])=='disabled')
        pane.refresh();check('repeated refresh does not duplicate request',len(sent)==1)
        pane.client.result=sample();pump(1.1)
        check('synthetic receipt rendered with historical status',pane.page is not None and 'Historical snapshot' in pane.status.get())
        check('long text omission is explicit','shortened: True' in pane.detail.get('1.0','end'))
        for size in ('360x360','680x480','1100x760'):
            window.geometry(size);pump(.15)
            for name,widget in [('scope',pane.scope),('refresh',pane.refresh_button),('summary',pane.summary),('rows',pane.tree),('detail',pane.detail),('copy',pane.copy_button)]:
                widget.focus_set();pane.scroll.reveal(widget);pump()
                x=widget.winfo_rootx()-pane.scroll.canvas.winfo_rootx()
                y=widget.winfo_rooty()-pane.scroll.canvas.winfo_rooty()
                check(f'{size} {name} fits horizontal viewport',x>=-2 and x+widget.winfo_width()<=pane.scroll.canvas.winfo_width()+2)
                check(f'{size} {name} reachable by focus',y>=-20 and y< pane.scroll.canvas.winfo_height())
            samples.append(dict(size=size,canvas_width=pane.scroll.canvas.winfo_width(),content_height=pane.scroll.inner.winfo_height()))
            check(f'{size} table retains horizontal scroll path',bool(pane.tree.cget('xscrollcommand')))
        pane.refresh();pane.client.result=dict(terminal=False,reason='Receipt timed out; no automatic retry.');pump(1.1)
        check('timeout is visible and does not erase previous snapshot','timed out' in pane.status.get() and pane.page is not None)
        pump(1.1);check('observer does not overwrite failure reason','timed out' in pane.status.get())
        status['state']['age_seconds']=50;before=len(sent);pane.refresh()
        check('stale runtime blocks queuing new read',len(sent)==before and 'No request queued' in pane.status.get())
        status['state']['age_seconds']=0;pane.refresh();pane.set_active(False)
        check('hide abandons only local waiting and cleans timer',pane._after is None and pane.client.pending is None)
        pane.set_active(True);pump(.1);check('reopen never resends automatically',len(sent)==before+1)
        window.destroy();window=None
        check('destroy detaches observer and focus bindings',pane._after is None and pane.scroll.focus_binding is None and pane.scroll.layout_binding is None)
        return dict(status='passed',count=len(checks),checks=checks,samples=samples,callback_errors=errors,
            synthetic_submissions=len(sent),runtime_commands_submitted=0,provider_calls=0,native_input_calls=0,
            geometry_only=True,owned_windows_closed=True)
    finally:
        if window is not None:window.destroy()
        root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
