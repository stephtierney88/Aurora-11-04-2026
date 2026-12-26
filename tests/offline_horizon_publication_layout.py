"""Production Tk pane with synthetic publication, failure and close/reopen checks."""
import copy
import json
from pathlib import Path
import sys
import time
import tkinter as tk

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from horizon_draft_fixture import DraftFixture
from aurora_horizon_draft_panel import HorizonDraftPane
from aurora_horizon_publication_commands import parse_publication_arguments
from aurora_horizon_publication import publish_horizon_selection
from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_control_plane import mutation_admission_id, mutation_command_digest


class PublicationClient:
    def __init__(self,fixture):
        self.fixture=fixture;self.pending=None;self.result=None;self.sent=[];self.timeout=False;self.raise_after_send=False

    def start(self,command):
        assert not self.pending
        self.sent.append(command)
        identity=dict(client_id='gui-fixture',request_id=str(len(self.sent)),message_id='message-'+str(len(self.sent)))
        self.pending=dict(identity=identity)
        if command.startswith('APPLY_HORIZON_REFRESH('):
            options=parse_publication_arguments(command.split('(',1)[1][:-1].split(','));f=self.fixture
            result=dict(command='APPLY_HORIZON_REFRESH',schema_version=MEMORY_RESULT_SCHEMA,persistence={'saved':False})
            try:
                p=publish_horizon_selection(f.stores,f.ledger,f.projection,f.source,effective_sync='legacy',recording='record',**options)
                result.update(success=True,changed=p['changed'],effect_status='applied' if p['changed'] else 'unchanged',
                    readback=p,before={'version':p['before_snapshot_version']},after={'version':p['after_snapshot_version']})
            except ValueError as error:result.update(success=False,changed=False,effect_status='not_started',reason=str(error))
            self.result=dict(terminal=True,event='command_result',memory_command_results=[result],**identity,
                command_digest=mutation_command_digest(command),mutation_admission_id=mutation_admission_id(identity['client_id'],identity['request_id']))
        else:self.result=dict(self.fixture.execute(command),**identity)
        if self.timeout:self.result=dict(terminal=False,reason='Synthetic timeout; outcome unknown.')
        if self.raise_after_send:raise RuntimeError('Synthetic lost submission acknowledgement')
        return identity

    def poll(self):
        result=self.result;self.result=None;self.pending=None;return result


def run():
    root=tk.Tk();root.withdraw();window=tk.Toplevel(root);window.title('Aurora synthetic publication QA')
    root.report_callback_exception=lambda *args:errors.append(str(args))
    checks=[];errors=[];deadline=time.monotonic()+60
    window.state_cache={'settings':{'version':1}}
    window.horizon_review_layout='Stacked'  # Retained presentation path; workspace has separate checks.
    window.send_raw=lambda *_:(_ for _ in ()).throw(AssertionError('No real commands'))
    window._get_control_panel_settings_snapshot=lambda:({'runtime':{'running':True},'state':{'age_seconds':0}}, {})
    f=DraftFixture();client=PublicationClient(f)
    def check(name,value):assert value,name;checks.append(name)
    def pump():
        assert time.monotonic()<deadline
        root.update();time.sleep(.02);root.update();assert not errors,errors
    def pane_new():
        p=HorizonDraftPane(window,window,'immediate');p.pack(fill='both',expand=True);p.client=client
        p.active=True;pump();return p
    def poll():
        pane.tick()
        if pane._after is not None:pane.after_cancel(pane._after);pane._after=None
        pump()
    def draft(remove=True):
        pane.load();poll();pane.select_all();pane.choose(True)
        if remove:pane.tree.selection_set('0');pane.choose(False)
        else:
            incoming=[str(i) for i,r in enumerate(pane.choices.rows) if r['kind']=='incoming']
            pane.tree.selection_set(incoming);pane.choose(False)
        for value in pane.acknowledgements.values():value.set(True)
        pane.changed();pane.build();poll();check('review enables Apply only after validated draft',bool(pane.reviewed) and str(pane.apply_button['state'])=='normal')
    pane=None
    try:
        pane=pane_new();before=f.snapshot();check('opening and inspection do not submit',not client.sent)
        draft();check('review leaves full memory unchanged',f.snapshot()==before)
        pane.apply_button.invoke();sent=len(client.sent);pane.apply()
        check('double Apply blocked while pending',len(client.sent)==sent and pane.reviewed is None)
        window.state_cache['settings']['version']=2;poll()
        check('own state change cannot hide successful receipt',window.horizon_publication_notice['state']=='applied'
            and 'Not saved' in pane.apply_output.get('1.0','end') and pane.stale)
        check('retained plus incoming published',f.stores['pinned_immediate_actions']==[
            'Keep the manual objective: check inventory before leaving.','New route candidate: inspect the north doorway after observing the screen.'])
        check('completed Apply is consumed',str(pane.apply_button['state'])=='disabled')
        pane.clear_choices();check('changing choices retains last receipt',window.horizon_publication_notice['state']=='applied')
        draft(remove=False);before=f.snapshot();pane.apply();poll()
        check('noop is explicit with no save or new identities',window.horizon_publication_notice['state']=='unchanged' and f.snapshot()==before)
        draft(remove=False);sent=len(client.sent);window.state_cache['settings']['version']=3;pane.apply()
        check('click rechecks exported state before timer catches up',len(client.sent)==sent and pane.stale)
        draft(remove=False);f.source='sha256:'+'b'*64;pane.apply();poll()
        check('unexported source change rejects at service',window.horizon_publication_notice['state']=='rejected' and pane.stale)
        draft(remove=False);pane.tree.selection_set('0');pane.choose(False)
        check('edited choices invalidate ready Apply',pane.reviewed is None and str(pane.apply_button['state'])=='disabled')
        draft(remove=False);client.timeout=True;pane.apply();poll();client.timeout=False
        check('lost receipt is uncertain without retry',window.horizon_publication_notice['state']=='uncertain' and pane.reviewed is None)
        sent=len(client.sent);poll();check('polling never resends Apply',len(client.sent)==sent)
        draft(remove=False);client.raise_after_send=True;pane.apply();client.raise_after_send=False
        check('lost send acknowledgement remains uncertain',window.horizon_publication_notice['state']=='uncertain' and client.pending is None and pane.stale)
        draft(remove=False);pane.apply();sent=len(client.sent);identity=copy.deepcopy(pane.apply_identity);pane.destroy();pump()
        check('close stops local observer without claiming cancellation',not pane.active and pane._after is None
            and pane.scroll.focus_binding is None and window.horizon_publication_notice['state']=='uncertain')
        pane=pane_new();check('reopen shows original identity and no retry',window.horizon_publication_notice['identity']==identity
            and len(client.sent)==sent and pane.reviewed is None)
        draft(remove=False)
        for size in ('360x360','680x480','1100x760'):
            window.geometry(size);pump()
            for name,widget in [('apply',pane.apply_button),('copy',pane.copy_apply_button),('evidence',pane.apply_output)]:
                widget.focus_set();pane.scroll.reveal(widget);pump()
                x=widget.winfo_rootx()-pane.scroll.canvas.winfo_rootx();y=widget.winfo_rooty()-pane.scroll.canvas.winfo_rooty()
                check(size+' '+name+' reachable',x>=-2 and x+widget.winfo_width()<=pane.scroll.canvas.winfo_width()+2
                    and y>=-20 and y<pane.scroll.canvas.winfo_height())
        pane.apply_notice('uncertain','Synthetic oversized evidence',{'reason':'x'*30000})
        check('long receipt display is bounded while full copy evidence survives',
            len(pane.apply_output.get('1.0','end'))<25000 and 'Display shortened' in pane.apply_output.get('1.0','end')
            and len(window.horizon_publication_notice['receipt']['reason'])==30000)
        pane.destroy();pane=None;pump()
        return dict(status='passed',checks=checks,count=len(checks),callback_errors=errors,
            synthetic_submissions=len(client.sent),runtime_commands_submitted=0,provider_calls=0,
            aurora_native_input_capture_calls=0,geometry_only=True,owned_windows_closed=True)
    finally:
        if pane is not None:pane.destroy()
        window.destroy();root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
