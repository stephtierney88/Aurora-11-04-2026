"""Production receipt widgets with synthetic evidence; no runtime or file readers."""
import copy
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import ttk
from types import MethodType
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import aurora2_control_panel as panel
from aurora_panel_layout import wrap_packed_labels
from aurora_switchboard import Switchboard, receipt_text_page


def run(demo=False):
    root = tk.Tk(); root.withdraw()
    app = None
    errors, checks = [], []
    root.report_callback_exception = lambda *args: errors.append(str(args))
    deadline = time.monotonic() + (600 if demo else 55)

    def pump(seconds=.03):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            assert time.monotonic() < deadline, 'bounded fixture deadline'
            root.update(); time.sleep(.003)
        assert not errors, errors

    def check(label, condition):
        assert condition, label
        checks.append(label)

    def forbidden(*args, **kwargs):
        raise AssertionError('No commands, provider calls or file reads in receipt fixture')

    try:
        app = tk.Toplevel(root); app.title('Aurora · synthetic receipt QA')
        if demo:
            panel.AuroraControlPanel._build_styles(app)
            app._scroll_ancestor=MethodType(panel.AuroraControlPanel._scroll_ancestor,app)
            app.bind_all('<MouseWheel>',MethodType(panel.AuroraControlPanel._on_main_mousewheel,app),add='+')
        app.page_views = {}; app.notebook = ttk.Notebook(app); app.notebook.pack(fill='both', expand=True)
        app.state_cache = {}
        app.settings_transaction_status_var = tk.StringVar(app, value='Synthetic status')
        app.portal_motion_var = tk.BooleanVar(app, value=False)
        app.settings_transaction_pending = None; app.settings_transaction_last_receipt = {}; app.settings_transaction_last_rollback_handle = None
        app.send_raw = app._submit_settings_transaction = app.toggle_dashboard_popout = app.open_execution_inspector = forbidden
        app.show_tab = lambda name: (app.notebook.select(app.page_views[name]) or True)
        status = {'runtime': {'running': True}, 'state': {'age_seconds': 0}}
        app._get_control_panel_settings_snapshot = lambda: (status, {'settings': []})
        for name in ('_new_work_page', '_dashboard_detail_widget', '_layout_dashboard_cards', '_update_dashboard_wrap',
                     '_write_text', '_show_dashboard_receipt', 'open_dashboard_receipt', 'refresh_dashboard'):
            setattr(app, name, MethodType(getattr(panel.AuroraControlPanel, name), app))
        app._is_dashboard_popout_open = lambda: False
        app.dashboard_summary_vars = {}; app._dashboard_events_by_iid = {}; app._last_dashboard_event_signature = None
        app.dashboard_popout_text = app.dashboard_receipt_window = None
        app.dashboard_wrap_var = tk.BooleanVar(app, value=True)
        app.dashboard_status_var = tk.StringVar(app, value='')
        app.dashboard_popout_summary_var = tk.StringVar(app, value='')

        board = Switchboard(app._new_work_page('The Switchboard'), app, ROOT); board.pack(fill='both', expand=True)
        wrap_packed_labels(board)
        board.commands_section.set_expanded(True); board.output.master.master.set_expanded(True)
        panel.AuroraControlPanel._build_dashboard_tab(app)
        app.geometry('680x480'); pump(.3); board.update_state()
        board.editor.insert('1.0', 'UNSENT SYNTHETIC DRAFT')
        receipt = {'request_id': 'synthetic-receipt-125', 'status': 'uncertain', 'terminal': False,
                   'reason': 'No terminal result; do not replay.', 'details': ('synthetic metadata α\n' * 5000),
                   'late_error': 'TAIL_FAILURE_EVIDENCE'}
        original = copy.deepcopy(receipt)
        serialized = json.dumps(receipt, indent=2, ensure_ascii=False)
        before = dict(source='previous inline formatter [:32000]', received_characters=len(serialized),
                      displayed_characters=len(serialized[:32000]), late_error_visible='TAIL_FAILURE_EVIDENCE' in serialized[:32000])
        board.pending = receipt['request_id']; board.receipts.put(receipt); board.update_state(); pump()
        check('uncertain receipt displayed without retry', board.pending is None and 'uncertain' in board.command_status.get())
        check('receipt pagination explicitly labels other pages', 'other pages' in board.receipt_page_status.get())
        check('received receipt not mutated', receipt == original)
        collected = []
        pages = receipt_text_page(serialized)['pages']
        for index in range(pages):
            check(f'page {index}: exact index', board._receipt_page == index)
            text = board.output.get('1.0', 'end-1c'); collected.append(text)
            check(f'page {index}: bounded read-only widget', len(text) <= 32000 and str(board.output.cget('state')) == 'disabled')
            if index + 1 < pages: board.receipt_next.invoke(); pump(.01)
        check('all received text reconstructed exactly', ''.join(collected) == serialized)
        check('late error is reachable', 'TAIL_FAILURE_EVIDENCE' in collected[-1])
        check('last page cannot advance', board.receipt_next.instate(['disabled']))
        board.output.tag_add('sel', '1.0', '1.10'); board.output.yview_moveto(.4); pump()
        selected = tuple(map(str, board.output.tag_ranges('sel'))); scroll = board.output.yview()
        for _ in range(6): board.update_state(); pump(.01)
        board.receipts.put(copy.deepcopy(receipt)); board.update_state(); pump()
        check('identical refresh and duplicate receipt preserve page', board._receipt_page == pages - 1)
        check('identical receipt preserves selection/scroll', tuple(map(str, board.output.tag_ranges('sel'))) == selected and board.output.yview() == scroll)
        for size in ('420x360', '680x480', '1100x700'):
            app.geometry(size); pump(.15)
            page = app.page_views['The Switchboard']
            for widget in (board.receipt_previous, board.receipt_next, board.output):
                page.reveal(widget); pump(.01)
                y = widget.winfo_rooty() - page.canvas.winfo_rooty()
                check(f'{size}: receipt control reachable {widget.winfo_class()}', widget.winfo_ismapped() and -20 <= y and y + widget.winfo_height() <= page.canvas.winfo_height() + 20)
            check(f'{size}: page preserved on resize', board._receipt_page == pages - 1)
        board.receipt_previous.invoke(); pump()
        check('previous page navigates without replay', board._receipt_page == pages - 2)
        board.output.focus_set(); pump(); board.output.event_generate('<Tab>'); pump()
        check('read-only receipt permits Tab navigation', app.focus_get() is not board.output)
        app.settings_transaction_last_receipt = {'status': 'rejected', 'request_id': 'settings-rejection', 'reason': 'Synthetic locked setting'}
        board.update_state(); pump()
        check('new settings receipt resets old page and selection', board._receipt_page == 0 and not board.output.tag_ranges('sel') and 'settings-rejection' in board.output.get('1.0', 'end-1c'))
        check('single page is labeled complete as received', 'Entire received receipt' in board.receipt_page_status.get() and board.receipt_previous.instate(['disabled']) and board.receipt_next.instate(['disabled']))
        status['state']['age_seconds'] = 99; board.update_state()
        check('stale state blocks command execution while keeping receipt', board.run_button.instate(['disabled']) and 'settings-rejection' in board.output.get('1.0', 'end-1c'))
        check('command draft survives all receipt updates', board.editor.get('1.0', 'end-1c') == 'UNSENT SYNTHETIC DRAFT')

        # Activity is the production Dashboard view; only its data reader is replaced.
        row = dict(kind='command_receipt', timestamp='2026-11-10T00:00:00Z', command_name='SYNTHETIC_COMMAND',
                   request_id='request-' + 'exact-' * 35, client_id='synthetic', status='uncertain',
                   terminal=False, delivery_status='delivered', detail='Synthetic sanitized detail. ' * 2000)
        fixture = dict(observed_at='fixture', summary={'state_freshness': 'stale', 'runtime_status': 'inactive'},
                       events={'rows': [row]}, models={}, runtime={}, settings={})
        with patch.object(panel, 'build_operator_dashboard', side_effect=lambda *_a, **_k: copy.deepcopy(fixture)):
            app.show_tab('Dashboard'); app.refresh_dashboard(); pump()
            tree = app.dashboard_events_tree; iid = tree.get_children()[0]
            tree.selection_set(iid); app._show_dashboard_receipt(); pump()
            check('Activity shows stale state explicitly', 'Last observed (stale)' in app.dashboard_summary_vars['operation'].get())
            check('Activity selected detail keeps full received metadata', json.loads(app.dashboard_receipt_text.get('1.0', 'end-1c')) == row)
            app.open_dashboard_receipt(); pump()
            window = app.dashboard_receipt_window
            pending = [window]; texts = []
            while pending:
                widget = pending.pop(); pending.extend(widget.winfo_children())
                if isinstance(widget, tk.Text): texts.append(widget)
            detail = texts[0]; frozen = detail.get('1.0', 'end-1c')
            for index in range(12):
                row['status'] = 'completed' if index % 2 else 'uncertain'
                fixture['observed_at'] = str(index); app.refresh_dashboard(); pump(.01)
                check(f'Activity refresh {index}: selected identity retained', tree.selection() == (iid,))
                check(f'Activity refresh {index}: popout remains frozen', detail.get('1.0', 'end-1c') == frozen)
            for size in ('320x240', '520x420', '860x480'):
                window.geometry(size); pump(.1)
                check(f'Activity snapshot {size}: detail remains readable', detail.winfo_ismapped() and detail.winfo_height() >= 80)
            detail.focus_set(); pump(); detail.event_generate('<Tab>'); pump()
            check('Activity snapshot permits Tab navigation', app.focus_get() is not detail)
            window.destroy()
            fixture['events']['rows'] = []; app.refresh_dashboard(); pump()
            check('removed receipt clears selection and detail', not tree.selection() and 'Select a receipt' in app.dashboard_receipt_text.get('1.0', 'end-1c'))
        with patch.object(panel, 'build_operator_dashboard', side_effect=OSError('synthetic reader failure')):
            app.refresh_dashboard()
            check('Activity read error is explicit', 'synthetic reader failure' in app.dashboard_status_var.get())

        demo_observations=[]
        if demo:
            # Entirely in-memory exported state and uncertain acknowledgement. No file reader,
            # provider, queue, input/capture backend or mutation command is enabled.
            sid='a'*32;request_id='synthetic-attachment-162'
            source=dict(id=sid,label='Synthetic saved attachment',kind='file',destination='pinned',characters=101,
                        description='Saved state is visible; completion of the request is still unconfirmed.',
                        keywords=['synthetic'],preview='Synthetic excerpt',attachment_view=dict(mode='excerpt'))
            app.state_cache={'context_workspace':dict(version='e'*64,records=[source])}
            summary=board.summary_panel;summary.update_state()
            host=app._new_work_page('Context');summary.set_workspace_mode(True,host)
            from aurora_attachment_panel import AttachmentDialog
            evidence=dict(location='synthetic-only',version='b'*64,source_digest='c'*64,content_sha256='d'*64,start=0,end=101)
            options=dict(source_id=sid,mode='excerpt',destination='pinned',offset=0,length=101,read_evidence=evidence)
            attachment=summary.attachment_window=AttachmentDialog(summary,read_options=options)
            attachment.title('Aurora — Synthetic uncertain attachment162');attachment.geometry('360x360+100+100')
            attachment.pending=request_id;attachment.operation='apply_attachment'
            receipt=dict(request_id=request_id,status='uncertain',terminal=False,reason='Synthetic saved-before-ack interruption',
                         history_command_results=[dict(command='CONTEXT_SOURCE',success=True,effect_status='saved',source_id=sid)])
            attachment.receive_receipt(receipt)
            frozen=copy.deepcopy(attachment.options());frozen_receipt=attachment.evidence.get('1.0','end-1c')
            fixture['events']['rows']=[dict(kind='command_receipt',request_id=request_id,status='uncertain',terminal=False,
                command_name='CONTEXT_SOURCE',detail='Synthetic saved attachment. No terminal acknowledgement; no replay.',timestamp='2026-11-10T00:00:00Z')]
            app.title('Aurora — Synthetic recovery162');app.geometry('680x480+60+40')
            bar=ttk.Frame(app);bar.pack(fill='x',before=app.notebook)
            ttk.Label(bar,text='SYNTHETIC recovery · no live actions').pack(side='left')
            ttk.Button(bar,text='Return to frozen draft',command=lambda:(attachment.deiconify(),attachment.lift())).pack(side='right')
            done=[];app.protocol('WM_DELETE_WINDOW',lambda:done.append(True))
            with patch.object(panel,'build_operator_dashboard',side_effect=lambda *_a,**_k:copy.deepcopy(fixture)):
                app.refresh_dashboard()
                attachment.activity_button.invoke();pump(.1)
                selected=app.dashboard_events_tree.selection()
                check('inspection route selects exact Activity request on real page',bool(selected) and app._dashboard_events_by_iid[selected[0]]['request_id']==request_id)
                attachment.sources_button.invoke();pump(.1)
                check('inspection route selects source on real Context page',summary.tree.selection()==(sid,) and app.notebook.tab(app.notebook.select(),'text')=='Context')
                attachment.lift();pump(.1)
                previous=None
                while not done and time.monotonic()<deadline-1:
                    if not attachment.winfo_exists():break
                    observed=dict(view=app.notebook.tab(app.notebook.select(),'text'),status=attachment.status.get(),
                        pending=attachment.pending,preview_enabled=not attachment.preview_button.instate(['disabled']),
                        apply_enabled=not attachment.apply_button.instate(['disabled']))
                    if observed!=previous:demo_observations.append(observed);previous=observed
                    pump(.08)
                if attachment.winfo_exists():
                    check('native inspection retained exact frozen options',attachment.options()==frozen)
                    check('native inspection retained original uncertain receipt',attachment.evidence.get('1.0','end-1c')==frozen_receipt)
                    check('native inspection retained pending identity',attachment.pending==request_id)
                    check('native inspection cannot enable repeat submission',attachment.preview_button.instate(['disabled']) and attachment.apply_button.instate(['disabled']))
                    attachment.destroy()

        app.destroy(); app = None
        return dict(status='passed', count=len(checks), checks=checks, before=before, receipt_pages=pages,
                    callback_errors=errors, native_input_calls=0, provider_calls=0, runtime_commands_submitted=0,
                    owned_windows_closed=True, geometry_only=not demo, demo_observations=demo_observations,
                    demo_synthetic=demo, automated_visual_acceptance=False)
    finally:
        if app is not None: app.destroy()
        root.destroy()


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--demo',action='store_true');args=parser.parse_args()
    print(json.dumps(run(demo=args.demo), indent=2))
