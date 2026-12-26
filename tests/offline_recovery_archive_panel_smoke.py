"""Hidden Tk archive controls -> real inbox/runtime; synthetic data, no native/API."""
import json
from pathlib import Path
import sys
import offline_recovery_panel_smoke as base


def archive_checks(app,recovery,work,check,until,raw):
    from aurora_recovery_panel import ARCHIVE_APPLY
    from aurora_input_recovery import ARCHIVE_SCHEMA,read_recovery_original
    window=recovery.open_archives();window.withdraw()
    check('archive entry reuses one owned window',recovery.open_archives() is window)
    window.withdraw();window.update_controls()
    check('support off explains prerequisites without changing settings',window.preview_button.instate(['disabled'])
          and not window.inspect_button.instate(['disabled']) and 'startup: off' in window.summary.get())
    source=work/'aurora_input_recovery.json';before=source.read_bytes()
    window.inspect_button.invoke();until(lambda:not window.client.pending,'legacy candidate receipt')
    check('old candidate remains readonly and cannot arm apply','READ-ONLY RESULT' in window.details.get('1.0','end')
          and window.candidate is None and window.apply_button.instate(['disabled']) and source.read_bytes()==before)
    deiconify=app.deiconify;app.deiconify=lambda:None
    try:window.settings()
    finally:app.deiconify=deiconify
    check('support settings navigation changes no runtime value',app._get_active_tab_name()=='The Switchboard'
          and (app.state_cache.get('modes') or {}).get('input_recovery_archives')=='off' and source.read_bytes()==before)
    raw('SET_INPUT_RECOVERY_ARCHIVES(verified)')
    until(lambda:(recovery.readiness().get('archive_support') or {}).get('activation_available') is True,'support exported')
    window.update_controls();window.limit.set('1');window.preview_button.invoke()
    until(lambda:not window.client.pending,'exact activation preview')
    check('preview shows exact identity original privacy startup and counts',window.candidate is not None
          and window.candidate['version'] in window.details.get('1.0','end')
          and 'private message text' in window.details.get('1.0','end')
          and 'AURORA_INPUT_RECOVERY_ARCHIVES=verified' in window.details.get('1.0','end') and source.read_bytes()==before)
    check('explicit acknowledgement required for apply',window.apply_button.instate(['disabled']) and not window.ack.instate(['disabled']))
    window.ack.invoke();check('acknowledgement arms only current preview',not window.apply_button.instate(['disabled']))
    window.limit.set('2');window.limit.set('1')
    check('limit edit invalidates even after restoring old value',window.candidate is None and not window.acknowledge.get() and window.apply_button.instate(['disabled']))
    window.limit.set('0');window.preview_button.invoke()
    check('invalid limit produces actionable error without submit','1..10000' in window.status.get() and not window.client.pending)
    window.limit.set('01');window.preview_button.invoke();until(lambda:not window.client.pending,'normalized limit preview')
    check('valid numeric limit normalized without losing preview',window.limit.get()=='1' and window.candidate is not None)
    window.preview_button.invoke()
    original=app._get_control_panel_settings_snapshot
    app._get_control_panel_settings_snapshot=lambda:({'runtime':{'running':True},'state':{'age_seconds':30}}, {})
    window.update_controls();app._get_control_panel_settings_snapshot=original
    until(lambda:not window.client.pending,'stale in-flight preview')
    check('recovered connection does not revive in-flight preview',window.candidate is None and 'changed while waiting' in window.status.get())
    window.preview_button.invoke();until(lambda:not window.client.pending,'fresh preview after stale flight')
    # An exact-byte change outside the owner invalidates the frozen source despite unchanged logical content.
    source.write_text(json.dumps(json.loads(source.read_bytes()),indent=2),encoding='utf-8')
    window.ack.invoke();window.apply_button.invoke()
    check('submitting apply consumes the preview immediately',window.candidate is None and window.apply_button.instate(['disabled']))
    until(lambda:not window.client.pending,'stale activation receipt')
    check('stale apply has clear error and never retries','changed/reloaded' in window.status.get() and not window.uncertain
          and json.loads(source.read_bytes())['schema_version']!='aurora_input_recovery_v3')
    window.preview_button.invoke();until(lambda:not window.client.pending,'fresh after conflict')
    original=app._get_control_panel_settings_snapshot
    app._get_control_panel_settings_snapshot=lambda:({'runtime':{'running':True},'state':{'age_seconds':30}}, {})
    window.update_controls()
    check('stale runtime clears candidate and marks details historical',window.candidate is None
          and window.preview_button.instate(['disabled']) and 'Historical' in window.summary.get())
    app._get_control_panel_settings_snapshot=original;window.update_controls()
    window.preview_button.invoke();until(lambda:not window.client.pending,'preview before apply')
    expected=window.candidate;before=source.read_bytes()
    # Returned command text is deliberately unusable: UI must build the reviewed command from validated fields.
    window.candidate['apply_command']='NOT_A_COMMAND()'
    window.ack.invoke();window.apply_button.invoke();until(lambda:not window.client.pending,'activation commit receipt')
    check('GUI apply commits through runtime with preserved original',not window.uncertain and 'Activation committed' in window.status.get()
          and json.loads(source.read_bytes())['schema_version']==ARCHIVE_SCHEMA
          and read_recovery_original(source.with_name(source.name+'.originals'),expected['original'])==before)
    check('committed view cannot repeat without fresh preview',window.candidate is None and window.apply_button.instate(['disabled'])
          and 'COMMITTED' in window.details.get('1.0','end'))
    check('details keyboard exits are bound',bool(window.details.bind('<Tab>')) and bool(window.details.bind('<Shift-Tab>')))
    # UI-only delivery fault; actual uncertain disk transitions were qualified in172.
    window.operation=ARCHIVE_APPLY
    window.accept_receipt(dict(terminal=False,reason='Synthetic receipt timeout'))
    check('unknown receipt freezes activation but leaves status inspection',window.uncertain and window.preview_button.instate(['disabled'])
          and window.apply_button.instate(['disabled']) and not window.status_button.instate(['disabled']))
    window.status_button.invoke();until(lambda:not window.client.pending,'unknown status inspection')
    check('status read does not silently release uncertainty',window.uncertain and window.preview_button.instate(['disabled'])
          and 'UNKNOWN' in window.summary.get() and window.details.get('1.0','end').startswith('Prior activation outcome remains UNKNOWN'))
    window.destroy();check('closing archive window removes owned timer',window._after is None and recovery.archive_window is None)
    reopened=recovery.open_archives();reopened.withdraw()
    check('reopening retains no armed mutation',reopened.candidate is None and reopened.apply_button.instate(['disabled']))
    reopened.destroy()


def run_smoke():return base.run_smoke(worker_script=__file__,worker_timeout=145)


if __name__=='__main__':
    if '--worker' in sys.argv:base.check_panel(Path(sys.argv[sys.argv.index('--worker')+1]),archive_checks=archive_checks)
    else:print(json.dumps(run_smoke(),indent=2))
