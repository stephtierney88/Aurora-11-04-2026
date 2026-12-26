"""Synthetic Switchboard and execution-inspector QA; no runtime, input or provider."""
import copy
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aurora_panel_layout import FocusViewport, wrap_packed_labels
from aurora_switchboard import Switchboard
from aurora_execution_inspector import ExecutionInspector
from aurora_settings_registry import SETTING_DEFINITIONS
from test_aurora_execution_inspector import fixture_state


def run():
    root = tk.Tk(); root.withdraw()
    errors, checks, samples, windows = [], [], [], []
    root.report_callback_exception = lambda *args: errors.append(str(args))

    def pump(seconds=.1):
        deadline = time.monotonic()+seconds
        while time.monotonic()<deadline:
            root.update(); time.sleep(.005)
        assert not errors, errors

    def check(name, value):
        assert value, name
        checks.append(name)

    def forbidden(*args, **kwargs):
        raise AssertionError('Fixture may not submit work or read/write history')

    def reachable(view, widget):
        view.reveal(widget);pump(.025)
        y=widget.winfo_rooty()-view.canvas.winfo_rooty()
        return -20<=y and y+widget.winfo_height()<=view.canvas.winfo_height()+20

    try:
        app=tk.Toplevel(root);windows.append(app);app.title('Aurora · synthetic Switchboard QA')
        app.settings_transaction_status_var=tk.StringVar(app,value='Synthetic settings receipt')
        app.portal_motion_var=tk.BooleanVar(app,value=False)
        app.settings_transaction_pending=None;app.settings_transaction_last_receipt={};app.settings_transaction_last_rollback_handle=None
        app.state_cache={'models':{'text':'fixture-primary','reasoning':'fixture-review'},'modes':{'live':False},'model_status':{'review_turn_interval':0}}
        app.show_tab=app.send_raw=app._submit_settings_transaction=forbidden
        observed={'runtime':{'running':True},'state':{'age_seconds':0}}
        settings={'settings':[{'key':'capture.screenshot_interval','value':10,'value_status':'effective','source':{'path':'synthetic'}}]}
        app._get_control_panel_settings_snapshot=lambda:(observed,settings)
        page=FocusViewport(app);page.pack(fill='both',expand=True)
        app.page_views={'The Switchboard':page}
        board=Switchboard(page.inner,app,ROOT);board.pack(fill='x');wrap_packed_labels(board)
        board.summary_panel.set_expanded(False);board.commands_section.set_expanded(True)
        app.geometry('520x420');pump(.3);board.update_state();pump()
        check('all registered settings retained',set(board.variables)=={d.key for d in SETTING_DEFINITIONS})
        check('command catalog available',len(board.rows)>400)
        target=next(i for i,row in enumerate(board.rows) if row['command']=='SHOW_RUNTIME')
        board.tree.selection_set(str(target));board.select_command()
        check('selected command details agree with row','SHOW_RUNTIME' in board.command_detail.get())
        check('read-only selection permits offline prepare and fresh run',not board.prepare_selected_button.instate(['disabled']) and not board.run_selected_button.instate(['disabled']))
        board.editor.insert('1.0','KEEP SYNTHETIC DRAFT')
        board.query.set('NO_SYNTHETIC_MATCH_122');pump()
        check('empty search clears stale details',not board.tree.get_children() and 'No commands match' in board.command_detail.get() and 'SHOW_RUNTIME' not in board.command_detail.get())
        check('empty selection disables selected-only actions',board.prepare_selected_button.instate(['disabled']) and board.run_selected_button.instate(['disabled']))
        check('filter preserves independent command draft',board.editor.get('1.0','end-1c')=='KEEP SYNTHETIC DRAFT')
        board.update_state();check('refresh cannot reenable run-selected without selection',board.run_selected_button.instate(['disabled']))
        board.query.set('SHOW_RUNTIME');pump();board.tree.selection_set(str(target));board.select_command()
        check('reselect restores exact command',board.selected()['command']=='SHOW_RUNTIME' and not board.prepare_selected_button.instate(['disabled']))
        observed['state']['age_seconds']=99;board.update_state()
        check('stale state blocks execution but allows preparation',board.run_button.instate(['disabled']) and board.run_selected_button.instate(['disabled']) and not board.prepare_selected_button.instate(['disabled']))
        observed['state']['age_seconds']=0;board.pending='synthetic-pending';board.update_state()
        check('pending receipt blocks both execute paths',board.run_button.instate(['disabled']) and board.run_selected_button.instate(['disabled']))
        board.pending=None;board.variables['capture.screenshot_interval'].set('17.25')
        for n in range(12):
            app.state_cache['models']['text']='fixture-primary-long-name' if n%2 else 'fixture-primary'
            board.update_state();pump(.015)
        check('refresh preserves command and settings drafts',board.editor.get('1.0','end-1c')=='KEEP SYNTHETIC DRAFT' and board.variables['capture.screenshot_interval'].get()=='17.25')
        board.tree.column('command',width=900,stretch=False);board.tree.column('category',width=400,stretch=False)
        for size in ('420x360','520x420','1000x700'):
            app.geometry(size);pump(.25)
            for control in (board.tree,board.editor,board.prepare_selected_button,board.run_selected_button,board.run_button):
                check(f'{size}: command control reachable {control.winfo_class()}',reachable(page,control))
            check(f'{size}: horizontal command table scrolls',bool(board.tree.cget('xscrollcommand')) and board.tree.xview()[1]<1)
            board.tree.xview_moveto(1);check(f'{size}: rightmost columns reachable',board.tree.xview()[1]>=.99)
            board.tree.xview_moveto(0)
            for level in ('Overview','Groups','Functions'):
                board.level.set(level);board.draw_flow(force=True);pump(.025)
                for _tag,box,items in board._flow_boxes:
                    for item in items:
                        bounds=board.graph.bbox(item)
                        check(f'{size} {level}: flow text fits node',bounds[0]>=box[0] and bounds[2]<=box[2] and bounds[1]>=box[1] and bounds[3]<=box[3])
            samples.append({'surface':'switchboard','geometry':app.geometry(),'catalog_count':len(board.rows),'settings_count':len(board.variables),'content_height':page.inner.winfo_height()})
        check('layout never submits or overwrites draft',board.pending is None and board.editor.get('1.0','end-1c')=='KEEP SYNTHETIC DRAFT')
        app.destroy();windows.remove(app)

        root.state_cache=fixture_state()
        # Valid identities stay exact; display shortening is visibly accounted.
        long_receipt='synthetic-receipt-' + 'exact-identity-'*8
        root.state_cache['continuation']['active_task']['progress']['commands'][0]['receipt_id']=long_receipt
        root.state_cache['continuation']['active_task']['progress']['requests'][0]['model']='synthetic-long-model-'*20
        inspector=ExecutionInspector(root);windows.append(inspector)
        # These are explicit I/O actions and must remain uncalled by layout work.
        inspector.start_history=inspector.check_screenshot=inspector.save_history=inspector.open_recordings=forbidden
        inspector.collection.set('commands');inspector.render();pump()
        frozen=copy.deepcopy(inspector.snapshot);selection=inspector.tree.selection()
        evidence=inspector.details.get('1.0','end-1c')
        check('long receipt identity within projection bounds preserved',long_receipt in evidence)
        check('known shortening is visible in inspector summary','Known shortened display fields: 1' in inspector.summary.get())
        check('detail includes original character count',json.loads(evidence)['projection_limits']['shortened_fields']['collections.requests.0.model']==420)
        for history in (False,True):
            inspector.history_area.grid() if history else inspector.history_area.grid_remove()
            if history:inspector.history_status.set('Synthetic long archive status; no file operation. '*30)
            for size in ('360x300','520x420','1100x700'):
                inspector.geometry(size);pump(.25)
                check(f'inspector {size} history={history}: table and details readable',inspector.tree.winfo_ismapped() and inspector.tree.winfo_height()>=100 and inspector.details.winfo_ismapped() and inspector.details.winfo_height()>=100)
                for widget in (inspector.refresh_button,inspector.tree,inspector.details):
                    check(f'inspector {size} history={history}: control reachable {widget.winfo_class()}',reachable(inspector.viewport,widget))
                check(f'inspector {size} history={history}: frozen evidence preserved',inspector.snapshot==frozen and inspector.tree.selection()==selection and inspector.details.get('1.0','end-1c')==evidence)
                check(f'inspector {size} history={history}: no owned I/O jobs',inspector.history_job is None and inspector.artifact_job is None)
                samples.append({'surface':'inspector','history_expanded':history,'geometry':inspector.geometry(),'tree_height':inspector.tree.winfo_height(),'detail_height':inspector.details.winfo_height()})
        view=inspector.viewport;inspector.destroy();windows.remove(inspector)
        check('inspector viewport callbacks cleaned',view.focus_binding is None and view.layout_binding is None)
        return dict(status='passed',count=len(checks),checks=checks,samples=samples,callback_errors=errors,native_input_calls=0,provider_calls=0,commands_submitted=0,geometry_only=True)
    finally:
        for window in reversed(windows):
            if window.winfo_exists():window.destroy()
        root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
