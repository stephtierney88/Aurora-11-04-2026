"""Bounded production-pane choices, receipts, geometry, focus and cleanup QA."""
import json
from pathlib import Path
import sys
import time
import tkinter as tk

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_horizon_draft_panel import HorizonDraftPane
from horizon_draft_fixture import DraftFixture,FixtureClient


def run():
    root=tk.Tk();root.withdraw();window=None;checks=[];errors=[];samples=[]
    deadline=time.monotonic()+60
    root.report_callback_exception=lambda *args:errors.append(str(args))
    def check(name,value):assert value,name;checks.append(name)
    def pump(seconds=.03):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            assert time.monotonic()<deadline,'fixture deadline'
            root.update();time.sleep(.003)
        assert not errors,errors
    try:
        window=tk.Toplevel(root);window.title('Aurora synthetic Horizon draft geometry')
        window.horizon_review_layout='Stacked'  # Preserve all original stacked reachability assertions.
        window.state_cache={'settings':{'version':1}};window.send_raw=lambda *_:(_ for _ in ()).throw(AssertionError('No real commands'))
        status={'runtime':{'running':True},'state':{'age_seconds':0}}
        window._get_control_panel_settings_snapshot=lambda:(status,{})
        fixture=DraftFixture();before=fixture.snapshot()
        pane=HorizonDraftPane(window,window,'immediate');pane.pack(fill='both',expand=True);pane.client=FixtureClient(fixture)
        pane.set_active(True);window.geometry('680x480');pump(.15)
        check('opening sends nothing',not fixture.events)
        pane.load();pane.load();check('pending prevents repeat load',len(fixture.events)==1)
        pump(1.1);check('complete scope loaded with all choices unset',pane.choices is not None and pane.choices.actions==[None]*3)
        check('build disabled until explicit choices and review',str(pane.build_button['state'])=='disabled')
        pane.select_all();pane.choose(True)
        check('selection alone never queues a command',len(fixture.events)==1)
        check('conflict acknowledgement remains unchecked',not any(v.get() for v in pane.acknowledgements.values()))
        for value in pane.acknowledgements.values():value.set(True)
        pane.changed();pane.build();pump(1.1)
        check('capacity failure preserves choices without apply',pane.page is None and pane.stale and pane.choices.actions==['retain','retain','include'])
        check('capacity failure explains recovery','cap' in pane.status.get().lower() and 'Reload' in pane.status.get())
        pane.load();pump(1.1);check('same exact snapshot preserves explicit choices',pane.choices.actions==['retain','retain','include'])
        pane.tree.selection_set('0');pane.choose(False);pane.limit.set('1');pane.changed();pane.build();pump(1.1)
        check('read only draft renders with omissions',pane.page is not None and pane.page['total']==2 and pane.page['omitted_after']==1)
        check('draft distinguishes snapshot from submission outcome','Draft snapshot' in pane.output.get('1.0','end')
            and 'Check Last Apply' in pane.output.get('1.0','end') and 'nothing applied or saved' not in pane.output.get('1.0','end'))
        digest=pane.page['draft_digest'];pane.page_step(1);pump(1.1)
        check('next page binds digest',pane.page['offset']==1 and pane.page['draft_digest']==digest)
        pane.page_step(-1);check('previous page also binds digest',pane.request[-1]==digest);pump(1.1)
        for size in ('360x360','680x480','1100x760'):
            window.geometry(size);pump(.15)
            widgets=[('scope',pane.scope_box),('load',pane.load_button),('rows',pane.tree),('keep',pane.keep_button),
                ('remove',pane.remove_button),('detail',pane.detail),('reasons',pane.reasons),('ack',pane.ack_widgets[0]),
                ('build',pane.build_button),('previous',pane.previous),('next',pane.next),('output',pane.output),('copy',pane.copy_button)]
            for name,widget in widgets:
                widget.focus_set();pane.scroll.reveal(widget);pump()
                x=widget.winfo_rootx()-pane.scroll.canvas.winfo_rootx();y=widget.winfo_rooty()-pane.scroll.canvas.winfo_rooty()
                check(f'{size} {name} fits horizontally',x>=-2 and x+widget.winfo_width()<=pane.scroll.canvas.winfo_width()+2)
                check(f'{size} {name} focus reaches viewport',y>=-20 and y<pane.scroll.canvas.winfo_height())
            check(f'{size} table horizontal scrolling retained',bool(pane.tree.cget('xscrollcommand')))
            samples.append(dict(size=size,canvas_width=pane.scroll.canvas.winfo_width(),content_height=pane.scroll.inner.winfo_height()))
        window.state_cache['settings']['version']=2;pump(1.1)
        check('export changes mark historical result stale',pane.stale and str(pane.build_button['state'])=='disabled')
        sent=len(fixture.events);pane.build();check('stale build does not send',len(fixture.events)==sent)
        pane.limit.set('5');pane.changed();check('changing page size cannot hide stale recovery','Reload' in pane.status.get())
        fixture.source='sha256:'+'b'*64;pane.load();pump(1.1)
        check('new source resets choices and acknowledgements',pane.choices.actions==[None]*3 and not any(v.get() for v in pane.acknowledgements.values()))
        pane.client.fail=True;pane.load();pump(1.1)
        check('timeout is explicit and preserves historical rows','timeout' in pane.status.get() and pane.choices is not None)
        sent=len(fixture.events);pump(1.1);check('observer never retries',len(fixture.events)==sent)
        pane.client.fail=False;pane.load();pane.set_active(False)
        check('deactivation cleans local waiting and timer',pane.client.pending is None and pane._after is None)
        # Only fixture source was deliberately changed; all memory identities/content remain.
        check('all drafts preserve memory and projection',fixture.snapshot()[:3]==before[:3])
        window.destroy();window=None
        check('close detaches focus observer',pane.scroll.focus_binding is None and not pane.active)
        return dict(status='passed',count=len(checks),checks=checks,samples=samples,callback_errors=errors,
            synthetic_submissions=len(fixture.events),runtime_commands_submitted=0,provider_calls=0,aurora_native_input_capture_calls=0,
            geometry_only=True,owned_windows_closed=True)
    finally:
        if window is not None:window.destroy()
        root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
