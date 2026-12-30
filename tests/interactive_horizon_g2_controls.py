"""Owned, bounded G2 walkthrough using production Switchboard/accounting widgets.

Fixture shortcuts only navigate or change synthetic freshness/geometry. All
transactions are captured in memory; there is no runtime/provider connection.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aurora2_control_panel import AuroraControlPanel
from aurora_context_accounting import RequestAccounting, inspect_payload
from aurora_horizon_bundle import HorizonExtensionState, create_extension, new_extension_entry
from aurora_horizon_context import prepare_horizon_request
from aurora_panel_layout import FlowBar, wrap_packed_labels
from aurora_settings_registry import SETTING_DEFINITIONS
from aurora_switchboard import Switchboard


def accounting_fixture():
    runtime = SimpleNamespace(
        SETTINGS_TRANSACTION_LOCK=threading.RLock(), GOAL_LOCK=threading.RLock(),
        HORIZON_EXTENSION='off', agent_state=SimpleNamespace(horizon_extension=
            HorizonExtensionState(create_extension(near=[new_extension_entry('Synthetic near row')]))),
        build_horizon_extension_source=lambda: dict(goals_list=[],
            pinned_immediate_actions=['Inspect synthetic evidence.', 'Second row omitted by display cap.'],
            pinned_short_term_actions=['Long synthetic row. ' * 150],
            mid_term_context=['Keep this constraint.']))
    prepared = prepare_horizon_request(runtime, 'collapsed', 1, 1400,
        full_context=False, responses_policy='fresh_chain_on_change')
    payload = dict(model='synthetic-no-provider', messages=prepared['messages'])
    assembled = inspect_payload(payload)
    audit = prepared['audit']
    audit.update(assembled=True, status='assembled',
        responses_transition=dict(horizon_action='replace', fresh_chain=True))
    assembled['horizon_context'] = audit
    accounting = RequestAccounting(payload, request_id='synthetic-g2-316',
        purpose='synthetic fixture; no request sent', assembled=assembled)
    return dict(mode='request', latest=accounting.snapshot())


def run(proof, seconds=600):
    snapshot = accounting_fixture()
    app = tk.Tk()
    app.title('Aurora G2 QA 316 — synthetic only')
    app.geometry('960x760+60+60')
    AuroraControlPanel._build_styles(app)
    events, errors, submissions = [], [], []
    started = time.time()
    app.report_callback_exception = lambda *args: errors.append(str(args))
    app.settings_transaction_status_var = tk.StringVar(app, value='Synthetic settings receipt — no runtime')
    app.portal_motion_var = tk.BooleanVar(app, value=False)
    app.settings_transaction_pending = None
    app.settings_transaction_last_receipt = {}
    app.settings_transaction_last_rollback_handle = None
    app.state_cache = dict(context_accounting=snapshot)
    status = {'runtime': {'running': True}, 'state': {'age_seconds': 0}}
    rows = [dict(key=d.key, value=d.compatibility_default, value_status='synthetic effective',
                 source={'path': 'synthetic.settings.' + d.key}) for d in SETTING_DEFINITIONS]
    app._get_control_panel_settings_snapshot = lambda: (status, {'settings': rows})

    def forbidden(*args, **kwargs):
        errors.append('Forbidden real runtime command')
        raise AssertionError(errors[-1])

    def submit(operation, **kwargs):
        submissions.append(dict(operation=operation, **copy.deepcopy(kwargs)))
        app.settings_transaction_status_var.set('Synthetic ' + operation + ' captured; no runtime change')
        record('transaction')

    app.send_raw = forbidden
    app._submit_settings_transaction = submit
    bar = FlowBar(app)
    bar.pack(fill='x')
    bar.add(ttk.Label(bar, text='Fixture controls — no runtime'))
    app.page_views = {}
    app.notebook = ttk.Notebook(app)
    app.notebook.pack(fill='both', expand=True)
    body = AuroraControlPanel._new_work_page(app, 'The Switchboard')
    page = app.page_views['The Switchboard']
    app.show_tab = lambda name: app.notebook.select(app.page_views[name])
    board = Switchboard(body, app, ROOT)
    board.pack(fill='both', expand=True)
    wrap_packed_labels(board)

    def record(kind, **values):
        events.append(dict(event=kind, time=time.time(), **values))
        proof.write_text(json.dumps(dict(pid=os.getpid(), started_at_epoch=started,
            state='running', events=events, submissions=submissions), indent=2), encoding='utf-8')

    def resize(size):
        app.geometry(size)
        window = getattr(board.summary_panel, 'accounting_window', None)
        if window is not None and window.winfo_exists():
            window.geometry(size)
        record('resize', size=size)

    def freshness(mode):
        status['runtime']['running'] = mode != 'Stopped'
        status['state']['age_seconds'] = 90 if mode == 'Stale' else 0
        board.update_state()
        record('freshness', mode=mode, hint=board.hint.get(),
               drafts={k: board.variables[k].get() for k in board.dirty},
               preview_enabled='disabled' not in board.preview_button.state(),
               apply_enabled='disabled' not in board.apply_button.state())

    for label, size in [('Narrow', '420x560'), ('Wide', '960x760')]:
        bar.add(ttk.Button(bar, text=label, command=lambda s=size: resize(s)))
    for mode in ('Fresh', 'Stale', 'Stopped'):
        bar.add(ttk.Button(bar, text=mode, command=lambda m=mode: freshness(m)))
    for label, key in [('Storage controls', 'goals.horizon_extension'),
                       ('Request controls', 'goals.horizon_context')]:
        bar.add(ttk.Button(bar, text=label, command=lambda k=key: board.focus_setting(k)))
    bar.add(ttk.Button(bar, text='Accounting', command=board.summary_panel.accounting_dialog))
    bar.add(ttk.Button(bar, text='Close fixture', command=app.destroy))
    app.bind('<Escape>', lambda _e: app.destroy())
    proof.parent.mkdir(parents=True, exist_ok=True)
    record('opened', title=app.title(), scaling=app.tk.call('tk', 'scaling'))
    board.update_state()
    app.after(max(1, min(seconds, 900)) * 1000, app.destroy)
    try:
        app.mainloop()
    finally:
        try:
            final_drafts = {k: board.variables[k].get() for k in board.dirty}
            if app.winfo_exists():
                app.destroy()
        except tk.TclError:
            final_drafts = {}
        proof.write_text(json.dumps(dict(pid=os.getpid(), started_at_epoch=started,
            state='closed', events=events, submissions=submissions, callback_errors=errors,
            final_drafts=final_drafts, runtime_commands_submitted=0, provider_calls=0,
            aurora_native_input_capture_calls=0,
            focus_bindings_detached=page.focus_binding is None), indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--proof', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=600)
    args = parser.parse_args()
    run(args.proof, args.seconds)
