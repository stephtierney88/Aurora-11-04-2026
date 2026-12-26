"""Workspace/stacked parity and pending-state checks, isolated synthetic receipts."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from offline_horizon_activity_keyboard import Fixture, panel_module
from aurora_horizon_draft_panel import HorizonDraftPane


def run():
    checks=[];errors=[];app=None;started=time.monotonic()
    def check(name,value):assert value,name;checks.append(name)
    with tempfile.TemporaryDirectory(prefix='.aurora-horizon-200-',dir=Path(__file__).resolve().parents[1]) as work:
        with patch.object(panel_module,'ROOT',Path(work)):
            app=Fixture(Path(work));p=app.pane
            p.set_active(False);p.active=True  # Poll deterministically for pending-layout assertions.
            def pump():
                assert time.monotonic()-started<60
                app.update();time.sleep(.025);app.update();assert not app.errors,app.errors
            def poll():
                p.tick()
                if p._after is not None:p.after_cancel(p._after);p._after=None
                pump()
            def select(name):p.show_evidence(name);pump()
            def layout(name):p.layout_mode.set(name);p.arrange_layout();pump()
            try:
                pump();check('workspace default, no submit',p.layout_mode.get()=='Workspace' and not app.client.sent)
                p.review_button.invoke();pump()
                check('conflict navigation unavailable before Load',str(p.review_button['state'])=='disabled' and not app.client.sent)
                check('one initial evidence pane visible',p.detail.master.winfo_ismapped() and sum(w.master.winfo_ismapped() for w in p.evidence_widgets.values())==1)
                p.load();poll();check('load opens conflicts and acknowledgement',p.evidence_view.get()=='Conflicts' and p.ack_holder.winfo_ismapped())
                check('pending acknowledgement count exposed',p.review_button['text']=='Review conflicts (1 pending)')
                initial=copy.deepcopy(p.choices.actions);sent=len(app.client.sent)
                p.tree.focus_force();p.tree.event_generate('<Return>');pump()
                check('Enter opens focused plan without choosing',p.evidence_view.get()=='Plan details' and p.choices.actions==initial)
                p.review_button.invoke();pump()
                check('review opens full reasons and focus',p.evidence_view.get()=='Conflicts' and app.focus_get() is p.reasons)
                check('review never chooses acknowledges or submits',p.choices.actions==initial and not any(v.get() for v in p.acknowledgements.values()) and len(app.client.sent)==sent)
                select('Conflicts');height_workspace=p.scroll.inner.winfo_reqheight();layout('Stacked');height_stacked=p.scroll.inner.winfo_reqheight()
                check('workspace meaningfully reduces stacked height',height_workspace<height_stacked*.85)
                check('stacked retains all evidence and acknowledgements',all(w.master.winfo_ismapped() for w in p.evidence_widgets.values()) and p.ack_holder.winfo_ismapped())
                check('stacked original text heights retained',[int(w['height']) for w in p.evidence_widgets.values()]==[4,4,8,5])
                layout('Workspace');p.select_all();p.choose(True);p.tree.selection_set('0');p.choose(False)
                check('all choices still blocked by explicit review',str(p.build_button['state'])=='disabled' and '0 rows' in p.status.get() and '1 horizon(s)' in p.status.get())
                select('Draft');p.review_button.invoke();pump()
                check('review from Draft cannot authorize Build',p.evidence_view.get()=='Conflicts' and str(p.build_button['state'])=='disabled')
                for value in p.acknowledgements.values():value.set(True)
                p.changed();check('explicit acknowledgement clears review count',p.review_button['text']=='Review conflicts' and str(p.build_button['state'])=='normal')
                p.build();pending=copy.deepcopy(p.request);submits=len(app.client.sent)
                check('Build explicitly opens Draft',p.evidence_view.get()=='Draft')
                p.review_button.invoke();pump()
                check('pending review navigation does not cancel or resend',p.request==pending and len(app.client.sent)==submits and p.client.pending and all(v.get() for v in p.acknowledgements.values()))
                layout('Stacked');layout('Workspace');select('Plan details')
                check('view changes preserve pending request and no resend',p.request==pending and len(app.client.sent)==submits and p.client.pending)
                poll();candidate=copy.deepcopy(p.reviewed);choices=list(p.choices.actions);texts={k:w.get('1.0','end-1c') for k,w in p.evidence_widgets.items()}
                check('receipt does not hijack user selected view',p.evidence_view.get()=='Plan details' and candidate is not None)
                for name in p.evidence_widgets:
                    select(name);check(name+' full view available',p.evidence_widgets[name].master.winfo_ismapped())
                layout('Stacked');layout('Workspace')
                check('switching preserves exact candidate choices and full evidence',p.reviewed==candidate and p.choices.actions==choices and texts=={k:w.get('1.0','end-1c') for k,w in p.evidence_widgets.items()})
                check('switching alone sends nothing',len(app.client.sent)==submits)
                select('Conflicts');check('required acknowledgement remains retained',all(v.get() for v in p.acknowledgements.values()))
                p.apply();check('Apply opens Last Apply immediately',p.evidence_view.get()=='Last Apply');submits=len(app.client.sent)
                layout('Stacked');layout('Workspace');p.apply();check('pending layout toggle cannot double apply',len(app.client.sent)==submits)
                poll();notice=copy.deepcopy(app.horizon_publication_notice)
                check('completed Apply is visible and not saved',notice['state']=='applied' and 'Not saved' in p.apply_output.get('1.0','end'))
                layout('Stacked');layout('Workspace');select('Draft')
                check('historical draft viewing cannot rearm Apply',p.reviewed is None and str(p.apply_button['state'])=='disabled' and app.horizon_publication_notice==notice)
                check('retained draft cannot contradict successful Apply',
                    'Check Last Apply' in p.output.get('1.0','end') and 'nothing applied or saved' not in p.output.get('1.0','end')
                    and app.horizon_publication_notice['state']=='applied')
                p.review_button.invoke();pump()
                check('historical review stays read only',p.stale and str(p.build_button['state'])=='disabled' and str(p.apply_button['state'])=='disabled' and len(app.client.sent)==submits)
                for size in ('360x360','680x480','1100x760'):
                    app.geometry(size);pump();pump()  # Settle wrapped FlowBar geometry before navigation.
                    p.review_button.focus_set();p.scroll.reveal(p.review_button);pump()
                    y=p.review_button.winfo_rooty()-p.scroll.canvas.winfo_rooty()
                    check(size+' Review conflicts reachable',0<=y and y+p.review_button.winfo_height()<=p.scroll.canvas.winfo_height()+2)
                    for name in p.evidence_widgets:
                        select(name);w=p.evidence_widgets[name];w.focus_set();p.scroll.reveal(w);pump()
                        x=w.winfo_rootx()-p.scroll.canvas.winfo_rootx();y=w.winfo_rooty()-p.scroll.canvas.winfo_rooty()
                        check(size+' '+name+' reachable',-2<=x and x+w.winfo_width()<=p.scroll.canvas.winfo_width()+2 and -20<=y<p.scroll.canvas.winfo_height())
                layout('Stacked');p.destroy();pump()
                holder=app.pages['Horizon plans'];p=HorizonDraftPane(holder,app,'immediate',root=Path(work));p.pack(fill='both',expand=True);p.client=app.client;pump()
                check('session reopen retains selected layout and notice',p.layout_mode.get()=='Stacked' and app.horizon_publication_notice==notice and p.reviewed is None)
                check('session reopen never resends',len(app.client.sent)==submits)
                errors=list(app.errors)
                result=dict(status='passed',count=len(checks),checks=checks,callback_errors=errors,
                    workspace_height=height_workspace,stacked_height=height_stacked,synthetic_submissions=len(app.client.sent),
                    runtime_commands=0,provider_calls=0,aurora_native_calls=0)
            finally:
                p.destroy();app.destroy()
    result['fixture_removed']=not Path(work).exists();return result


if __name__=='__main__':print(json.dumps(run(),indent=2))
