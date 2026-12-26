"""Owned actual panel/main proof; synthetic support URL never opens a browser."""
import json,os,sys,time
from unittest.mock import patch


def worker(work,interactive=False,resume=False):
    from offline_runtime_smoke import CONTRACT_IMPORT_GUARD
    os.chdir(work);sys.path.insert(0,str(work));exec(CONTRACT_IMPORT_GUARD,globals())
    import aurora2_control_panel as panel
    import aurora_support_panel as support_ui
    from aurora_support import SupportStore,startup_decision
    profiles = dict(schema='aurora.public-support.v1', url='https://venmo.com/u/example',
                    alternatives=['https://cash.app/$Example'], credit='@Example')
    (work/'aurora_support.json').write_text(json.dumps(profiles))
    os.environ['AURORA_SUPPORT_DISABLED']='1'  # All state and deterministic startup are explicit below.
    store=SupportStore(work/'support-local');clicked=[]
    support_ui.webbrowser.open=lambda url,**kw:clicked.append(url)
    with patch.object(support_ui,'SupportStore',return_value=store):app=panel.AuroraControlPanel()
    assert app.title() == panel.release_info()['panel_title']
    app.title('Aurora 388 — isolated support reminder fixture')
    if not interactive:app.withdraw()
    pane=app.open_workspace.chats;c=pane.composer;s=app.support_panel
    seed=json.loads((work/'seed.json').read_text());checks=[];errors=[]
    app.report_callback_exception=lambda k,e,t:errors.append(str(e))
    report=work/('panel-reopen.json' if resume else 'panel-proof.json')
    def save():report.write_text(json.dumps(dict(checks=checks,errors=errors,interactive=interactive,status=pane.status.get(),browser_calls=clicked),indent=2))
    def check(label,value):assert value,label;checks.append(label);save()
    def wait(predicate,label,seconds=60):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            app.update();assert not errors,errors
            if predicate():return
            time.sleep(.025)
        raise AssertionError(label+' | '+pane.status.get())
    def drain():wait(lambda:not pane.pending,'receipt timeout')
    def calls():return len((work/'synthetic-requests.jsonl').read_text().splitlines()) if (work/'synthetic-requests.jsonl').exists() else 0
    try:
        app.refresh_now();wait(pane.available,'fresh state');app.open_workspace.set_layout('open');app.show_tab('Chats');pane.refresh();drain()
        pane.tree.selection_set(seed['chat']);pane.select_tree();app.update()
        if resume:
            check('reopen reads persistent opt-out',not s.saved['enabled'] and not s.vars['enabled'].get())
            with patch.object(app,'winfo_viewable',return_value=True):s.startup()
            check('reopen cannot show disabled reminder',s.banner is None and store.read()['days']==1)
            check('reopen adds no request or browser navigation',calls()==1 and not clicked)
            app.on_close();return
        check('managed startup arms no reminder timer',s.timer is None and not store.root.exists())
        check('state refresh remains available',pane.available() and calls()==0)
        c.editor.insert('1.0','SUPPORT_GUI_386');app.update();oldfocus=app.focus_get()
        with patch.object(app,'winfo_viewable',return_value=True),patch.object(store,'startup',side_effect=lambda:store.transaction(lambda state:startup_decision(state,now=time.time(),draw=lambda:0))):s.startup()
        check('forced synthetic selection displays one in-app banner',s.banner is not None and s.style=='accent')
        check('no modal or focus capture',app.grab_current() is None and app.focus_get()==oldfocus)
        check('prompt leaves model and browser idle',calls()==0 and not clicked)
        if interactive:
            app.geometry('960x680');app.deiconify();app.update()
            bar = next(child for child in s.banner.winfo_children() if isinstance(child, support_ui.FlowBar))
            buttons = {str(button['text']): button for button in bar.items}
            check('all support actions fit the visible banner', len(buttons) == 5 and all(
                w.winfo_ismapped() and w.winfo_x() + w.winfo_width() <= bar.winfo_width()
                and w.winfo_y() + w.winfo_height() <= bar.winfo_height() for w in bar.items))
            # Start the keyboard walkthrough one Tab before the intended action.
            buttons['Cash App'].focus_set()
            app.update()
            (work/'interactive-ready.json').write_text(json.dumps(dict(pid=os.getpid(),title=app.title(),phase='snooze')))
            wait(lambda:s.banner is None,'native banner snooze',seconds=240)
        else:s.snooze()
        check('snooze persists and preserves unsent composer',store.read()['snooze_until']>time.time() and c.editor.get('1.0','end-1c')=='SUPPORT_GUI_386')
        s.disable();check('permanent opt-out saves immediately',not store.read()['enabled'])
        check('dismissal never opens a browser',not clicked)
        s.open_link()
        s.open_link(s.alternatives[0])
        check('both explicit choices reach the correct browser adapter',clicked==[profiles['url'], *profiles['alternatives']])
        c.send(False);c.send(False);drain();row=next(iter(c.chat_state()['rows'].values()));c.queue.selection_set(row['entry_id']);app.update()
        check('old Queue duplicate protection retained',len(c.chat_state()['rows'])==1 and calls()==0)
        c.run_selected();drain();check('only deliberate Run calls synthetic provider',calls()==1)
        check('support text absent from provider payload','support' not in (work/'synthetic-requests.jsonl').read_text().lower().replace('support_gui_386','fixture'))
        app.on_close();check('support-owned callbacks cancelled on close',s.closed and s.timer is None and s.pulse_timer is None)
    finally:
        try:app.destroy()
        except Exception:pass
