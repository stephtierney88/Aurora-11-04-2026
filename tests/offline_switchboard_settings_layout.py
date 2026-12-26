"""Registered controls in the production page host; synthetic Tk, no live actions."""
import copy
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import ttk

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aurora2_control_panel import AuroraControlPanel
from aurora_panel_layout import CollapsibleSection, FocusViewport, wrap_packed_labels
from aurora_settings_registry import SETTING_DEFINITIONS
from aurora_switchboard import Switchboard


def run():
    root = tk.Tk(); root.withdraw()
    app = None
    checks, errors, submissions, samples = [], [], [], []
    root.report_callback_exception = lambda *args: errors.append(str(args))
    deadline = time.monotonic() + 55

    def pump(seconds=.02):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            assert time.monotonic() < deadline, 'bounded fixture deadline'
            root.update(); time.sleep(.003)
        assert not errors, errors

    def check(name, value):
        assert value, name
        checks.append(name)

    def forbidden(*args, **kwargs):
        raise AssertionError('Fixture cannot invoke runtime commands or history I/O')

    def visible(page, widget):
        x = widget.winfo_rootx() - page.canvas.winfo_rootx()
        y = widget.winfo_rooty() - page.canvas.winfo_rooty()
        return (widget.winfo_ismapped() and x >= -2 and x + widget.winfo_width() <= page.canvas.winfo_width() + 2
                and y >= -20 and y + widget.winfo_height() <= page.canvas.winfo_height() + 20)

    try:
        app = tk.Toplevel(root); app.title('Aurora · synthetic registered-switch QA')
        app.settings_transaction_status_var = tk.StringVar(app, value='Synthetic settings receipt')
        app.portal_motion_var = tk.BooleanVar(app, value=False)
        app.settings_transaction_pending = None
        app.settings_transaction_last_receipt = {}
        app.settings_transaction_last_rollback_handle = None
        app.state_cache = {}
        app.send_raw = forbidden
        # Capture only the typed payload. Real authority is tested by the guarded panel smoke.
        app._submit_settings_transaction = lambda operation, **kwargs: submissions.append(dict(operation=operation, **copy.deepcopy(kwargs)))
        status = {'runtime': {'running': True}, 'state': {'age_seconds': 0}}
        rows = [dict(key=d.key, value=d.compatibility_default, value_status='effective',
                     source={'path': 'synthetic_source_' + 'long_segment_' * 20}) for d in SETTING_DEFINITIONS]
        by_key = {row['key']: row for row in rows}
        by_key['capture.screenshot_interval']['value'] = 10
        by_key['scheduler.mode']['value'] = 'hybrid'
        by_key['runtime.live']['value'] = False
        by_key['model.text']['value'] = 'fixture-model'
        app._get_control_panel_settings_snapshot = lambda: (status, {'settings': rows})
        app.page_views = {}
        app.notebook = ttk.Notebook(app); app.notebook.pack(fill='both', expand=True)
        body = AuroraControlPanel._new_work_page(app, 'The Switchboard')
        page = app.page_views['The Switchboard']
        app.show_tab = lambda name: app.notebook.select(app.page_views[name])
        board = Switchboard(body, app, ROOT); board.pack(fill='both', expand=True)
        wrap_packed_labels(board)
        app.geometry('680x480'); pump(.3)
        board.update_state(); pump()
        expected = {d.key for d in SETTING_DEFINITIONS}
        check('production Switchboard host is focus-aware', isinstance(page, FocusViewport))
        check('all registry variables and controls retained', set(board.variables) == set(board.setting_controls) == expected)
        key = 'goals.horizon_provenance'
        check('provenance control exposes off and record', tuple(board.setting_controls[key]['values']) == ('off', 'record'))
        check('provenance observed default is off', board.variables[key].get() == 'off')
        board.variables[key].set('record')
        check('provenance change is only a local draft', key in board.dirty and not submissions)
        key = 'goals.horizon_append'
        check('append control exposes legacy and preserve', tuple(board.setting_controls[key]['values']) == ('legacy', 'preserve'))
        check('append observed default is legacy', board.variables[key].get() == 'legacy')
        board.variables[key].set('preserve')
        check('append change is only a local draft', key in board.dirty and not submissions)

        horizon_drafts = {
            'goals.horizon_extension': 'enabled', 'goals.near_capacity': 4,
            'goals.extra_long_capacity': 6, 'goals.horizon_context': 'collapsed',
            'goals.horizon_context_rows': 2, 'goals.horizon_context_chars': 4096,
            'goals.horizon_responses': 'fresh_chain_on_change',
        }
        for key, value in horizon_drafts.items():
            definition = next(d for d in SETTING_DEFINITIONS if d.key == key)
            check(key + ': compatibility value observed', str(board.variables[key].get()) == str(definition.compatibility_default))
            check(key + ': shared Advanced operator control', definition.operator_only and definition.gui_tier == 'advanced')
            help_text = board.setting_help_labels[key].cget('text')
            check(key + ': registry description and scope visible', definition.description in help_text and definition.notes in help_text and 'Operator only.' in help_text)
            board.variables[key].set(str(value))
            check(key + ': edit stays a draft', key in board.dirty and not submissions)
        check('retained horizon policy retains rejection option', tuple(board.setting_controls['goals.horizon_responses']['values']) == ('reject', 'fresh_chain_on_change'))

        # Direct activation changes drafts only; no command is sent by a toggle.
        board.setting_controls['runtime.live'].invoke()
        board.variables['scheduler.mode'].set('event')
        board.variables['capture.screenshot_interval'].set('600')
        board.variables['model.text'].set('fixture-draft-model')
        board.editor.insert('1.0', 'KEEP SYNTHETIC COMMAND DRAFT')
        expected_drafts = {key: board.variables[key].get() for key in board.dirty}
        check('toggle and edits never submit automatically', not submissions)
        check('numeric entry keeps full range beyond dial', board.variables['capture.screenshot_interval'].get() == '600' and board.sliders['capture.screenshot_interval'][0].get() == 60)

        for size in ('420x360', '680x480', '1200x800'):
            app.geometry(size); pump(.2)
            for key in sorted(expected):
                board.focus_setting(key); pump(.008)
                control = board.setting_controls[key]
                label = board.readback_labels[key]
                row = label.master
                check(f'{size} {key}: jump focuses exact input', app.focus_get() is control)
                check(f'{size} {key}: input reachable', visible(page, control))
                check(f'{size} {key}: readback wraps inside row', label.winfo_reqwidth() <= row.winfo_width() + 2)
                check(f'{size} {key}: readback retains full source text', by_key[key]['source']['path'] in label.cget('text'))
                if key in horizon_drafts:
                    check(f'{size} {key}: help wraps inside row', board.setting_help_labels[key].winfo_reqwidth() <= row.winfo_width() + 2)
            samples.append(dict(size=size, canvas_width=page.canvas.winfo_width(), content_height=page.inner.winfo_height(), settings_checked=len(expected)))
            for _ in range(4):
                board.update_state(); pump(.01)
            check(f'{size}: refresh preserves all drafts', all(board.variables[k].get() == v for k, v in expected_drafts.items()))
            check(f'{size}: command composer unchanged', board.editor.get('1.0', 'end-1c') == 'KEEP SYNTHETIC COMMAND DRAFT')

        # Simulate Tk focus traversal without native keyboard injection.
        board.focus_setting('capture.mode'); pump()
        current = board.setting_controls['capture.mode']
        for step in range(12):
            current = current.tk_focusNext(); current.focus_set(); pump(.015)
            check(f'keyboard traversal {step}: focused widget visible', visible(page, current))

        dirty_before = set(board.dirty)
        status['state']['age_seconds'] = 99; board.update_state()
        check('stale readback blocks preview/apply', board.preview_button.instate(['disabled']) and board.apply_button.instate(['disabled']))
        check('every stale control labels historical readback inline', all('Inactive / stale' in board.readbacks[k].get() for k in expected))
        status['runtime']['running'] = False; status['state']['age_seconds'] = 0; board.update_state()
        check('stopped runtime retains values with inline historical warning', all('historical readback' in board.readbacks[k].get() for k in expected) and board.apply_button.instate(['disabled']))
        status['runtime']['running'] = True
        status['state']['age_seconds'] = 0; app.settings_transaction_pending = 'synthetic-pending'; board.update_state()
        check('pending transaction blocks preview/apply', board.preview_button.instate(['disabled']) and board.apply_button.instate(['disabled']))
        app.settings_transaction_pending = None; board.update_state()
        check('fresh state restores explicit transaction controls', not board.apply_button.instate(['disabled']))
        check('fresh readbacks clear historical warning', all('historical readback' not in board.readbacks[k].get() for k in expected))
        get_snapshot = app._get_control_panel_settings_snapshot
        def unavailable(): raise OSError('synthetic unavailable snapshot')
        app._get_control_panel_settings_snapshot = unavailable; board.update_state()
        check('failed refresh labels cached values historical', all('historical readback' in board.readbacks[k].get() for k in expected) and board.apply_button.instate(['disabled']))
        app._get_control_panel_settings_snapshot = get_snapshot; board.update_state()
        check('gates never discard drafts', board.dirty == dirty_before and all(board.variables[k].get() == v for k, v in expected_drafts.items()))
        board.submit_settings('preview', keys={'capture.screenshot_interval'})
        check('preview submits exact typed subset', submissions[-1]['operation'] == 'preview' and submissions[-1]['changes'] == [{'key': 'capture.screenshot_interval', 'value': 600.0}])
        check('preview keeps drafts', board.dirty == dirty_before)
        board.submit_settings('preview', keys={'goals.horizon_provenance'})
        check('provenance preview uses shared typed setting', submissions[-1]['changes'] == [{'key': 'goals.horizon_provenance', 'value': 'record'}])
        board.submit_settings('preview', keys={'goals.horizon_append'})
        check('append preview uses shared typed setting', submissions[-1]['changes'] == [{'key': 'goals.horizon_append', 'value': 'preserve'}])
        board.submit_settings('preview', keys=set(horizon_drafts))
        check('seven horizon controls submit one typed preview', {v['key']:v['value'] for v in submissions[-1]['changes']} == horizon_drafts and submissions[-1]['operation'] == 'preview')
        board.variables['goals.horizon_context_rows'].set('-1')
        before = len(submissions); board.submit_settings('apply', keys={'goals.horizon_context_rows'})
        check('invalid horizon display cap is not silently repaired', len(submissions) == before and board.variables['goals.horizon_context_rows'].get() == '-1')
        board.variables['goals.horizon_context_rows'].set('2')
        board.variables['capture.screenshot_interval'].set('invalid-number')
        before = len(submissions); board.submit_settings('apply', keys={'capture.screenshot_interval'})
        check('invalid draft stays editable without submission', len(submissions) == before and board.variables['capture.screenshot_interval'].get() == 'invalid-number')
        board.variables['capture.screenshot_interval'].set('600')
        board.reload(); pump()
        check('explicit reload restores observed values', not board.dirty and board.variables['capture.screenshot_interval'].get() == '10')
        check('reload preserves independent command draft', board.editor.get('1.0', 'end-1c') == 'KEEP SYNTHETIC COMMAND DRAFT')
        check('reload restores all horizon policy defaults', all(str(board.variables[k].get()) == str(next(d for d in SETTING_DEFINITIONS if d.key == k).compatibility_default) for k in horizon_drafts))

        app.destroy(); app = None
        check('owned focus/layout bindings detached', page.focus_binding is None and page.layout_binding is None)
        return dict(status='passed', count=len(checks), checks=checks, samples=samples, callback_errors=errors,
                    settings_count=len(expected), synthetic_payloads=len(submissions), runtime_commands_submitted=0,
                    provider_calls=0, native_input_calls=0, geometry_only=True, owned_windows_closed=True)
    finally:
        if app is not None: app.destroy()
        root.destroy()


if __name__ == '__main__':
    print(json.dumps(run(), indent=2))
