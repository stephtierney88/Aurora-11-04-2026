"""Hidden real Control Panel -> runtime bridge checks for verified excerpt handoff."""
import tkinter as tk
import os
import time
from unittest.mock import patch
from aurora_summary_context import SummaryWorkspace,encode_command


def inspect_handoff(app,work,pump,until,snapshot,command):
    """Bounded visible walkthrough of real controls against the guarded runtime."""
    summary=app.switchboard.summary_panel;app.withdraw();windows=[];observed=[]
    text='Project field notes\nInspect the source, read a portion, then preview before attaching.\nUnicode: 地図 😀\n'
    command(encode_command('CONTEXT_SOURCE',op='create',text=text,label='Synthetic field notes161',
        description='Synthetic saved source for a novice walkthrough. '*8))
    until(lambda:any(r['label']=='Synthetic field notes161' for r in snapshot()['context_workspace']['records']),'visual source')
    app.refresh_now();summary.update_state()
    row=next(r for r in summary.state()['records'] if r['label']=='Synthetic field notes161')
    summary.tree.selection_set(row['id']);parent=summary.navigation_card_dialog();windows.append(parent)
    parent.title('Aurora — Synthetic context walkthrough161');parent.geometry('900x680+80+70')
    deadline=time.monotonic()+600;seen=set()
    try:
        while parent.winfo_exists() and time.monotonic()<deadline:
            pump(.08)
            window=getattr(summary,'attachment_window',None)
            if window is not None and window.winfo_exists():
                if window not in windows:
                    windows.append(window);window.title('Aurora — Synthetic attachment walkthrough161')
                    window.geometry(os.getenv('AURORA_PANEL_SMOKE_ATTACHMENT_GEOMETRY','520x480+120+100'))
                key=(window.pending,window.status.get())
                if key not in seen:
                    seen.add(key);observed.append(dict(pending=window.pending,status=window.status.get(),
                        can_apply=bool(window.preview_result and window.preview_result.get('can_apply')),
                        last_result=window.last_result))
        return dict(status='walkthrough_closed' if not parent.winfo_exists() else 'walkthrough_deadline',
            observed=observed,seconds_limit=600,real_api_calls=0,native_input_capture_calls=0,
            automated_visual_acceptance=False)
    finally:
        for window in reversed(windows):
            if window.winfo_exists():window.destroy()


def check_handoff(app,work,pump,until,snapshot,command):
    checks=[];windows=[];summary=app.switchboard.summary_panel
    def check(name,condition):
        assert condition,name
        checks.append(name)
    def wait_dialog(window,label):until(lambda:window.pending is None,label)
    show=tk.Toplevel.deiconify
    def hidden(window):window.attributes('-alpha',0);return show(window)
    with patch.object(tk.Toplevel,'deiconify',hidden):
        try:
            command('SET_TIME_LOGGING(on)');until(lambda:snapshot()['modes']['time_logging'],'raw UI toggle')
            check('raw UI command changes effective runtime state',snapshot()['modes']['time_logging'])
            command('SET_TIME_LOGGING(off)')
            text='OMITTED_GUI_PREFIX|Selected GUI 地図 😀|OMITTED_GUI_SUFFIX'
            command(encode_command('CONTEXT_SOURCE',op='create',text=text,label='Read attachment155'))
            until(lambda:any(r['label']=='Read attachment155' for r in snapshot()['context_workspace']['records']),'new source')
            app.refresh_now();summary.update_state()
            row=next(r for r in summary.state()['records'] if r['label']=='Read attachment155');sid=row['id']
            store=SummaryWorkspace(work/'aurora_context');original=store.read(sid)
            summary.tree.selection_set(sid);parent=summary.navigation_card_dialog();windows.append(parent)
            reader=parent.open_read()
            check('handoff disabled before a verified read',str(reader.attachment_button['state'])=='disabled' and reader.result is None)
            start=text.index('Selected');end=text.index('|OMITTED_GUI_SUFFIX')
            reader.variables['start'].set(str(start));reader.variables['end'].set(str(end));reader.read()
            until(lambda:reader.job is None,'selected GUI read')
            check('read returns exact chosen content',reader.result is not None and reader.result['content']['text']==text[start:end])
            evidence=reader.result['content_sha256'];version=reader.result['source']['version']
            check('verified read enables explicit handoff',str(reader.attachment_button['state'])=='normal')
            reader.attachment_button.invoke();window=summary.attachment_window;windows.append(window)
            check('handoff opens without submitting anything',window.pending is None and window.preview_result is None and not store.attachments())
            check('frozen identity and range populate existing dialog',window.options()['read_evidence']['content_sha256']==evidence and window.offset.get()==str(start) and window.length.get()==str(end-start))
            check('read selector controls frozen but destination selectable',all(str(w['state'])=='disabled' for w in (window.source_box,window.mode_box,window.start_entry,window.length_entry)) and str(window.dest_box['state'])=='readonly')
            reader.variables['start'].set('0')
            check('reader edits do not mutate detached attachment draft',reader.result is None and window.options()['offset']==start)
            window.preview();request=window.pending
            check('preview uses normal runtime command bridge',bool(request))
            try:summary.attachment_dialog(read_options=window.options())
            except ValueError:pass
            else:raise AssertionError('Pending attachment draft must not be replaced')
            check('pending draft retains exact receipt identity',window.pending==request)
            window.receive_receipt({'request_id':'foreign'})
            check('foreign receipt is ignored',window.pending==request)
            wait_dialog(window,'verified excerpt preview')
            check('preview shows only selected body and source identity',window.preview_result is not None and window.last_result['text'].endswith(text[start:end]) and 'OMITTED_GUI_PREFIX' not in window.last_result['text'] and version in window.last_result['text'])
            check('preview leaves source unbound',not SummaryWorkspace(work/'aurora_context').attachments())
            window.destination.set('handoff')
            check('destination edit invalidates preview',window.preview_result is None and str(window.apply_button['state'])=='disabled')
            window.preview();wait_dialog(window,'changed destination preview');window.apply();request=window.pending;window.apply()
            check('double apply cannot queue a second request',window.pending==request)
            wait_dialog(window,'verified excerpt apply')
            check('apply returns exact successful receipt',window.last_result['success'] and 'Verified excerpt attached successfully' in window.text.get('1.0','end'))
            until(lambda:any(r['id']==sid and r['destination']=='handoff' for r in snapshot()['context_workspace']['records']),'attachment export')
            attached=SummaryWorkspace(work/'aurora_context').attachments()
            check('runtime saved only selected projection',len([r for d,r in attached if r['id']==sid])==1 and next(r for d,r in attached if r['id']==sid)['text'].endswith(text[start:end]))
            check('immutable original retained',SummaryWorkspace(work/'aurora_context').read(sid)==original)
            window.preview();wait_dialog(window,'stale frozen handoff')
            check('stale frozen read refuses automatic refresh',not window.last_result['success'] and window.preview_result is None and str(window.apply_button['state'])=='disabled')
            app.refresh_now();summary.update_state();legacy=summary.attachment_dialog(sid)
            check('existing ordinary editor remains available',legacy is window and window.read_evidence is None and str(window.mode_box['state'])=='readonly')
            window.mode.set('full');window.destination.set('pinned');window.preview();wait_dialog(window,'legacy full preview')
            check('legacy full preview still contains original body',window.preview_result is not None and text in window.last_result['text'])
            window.destination.set('reference');window.mode.set('pointer');window.preview();wait_dialog(window,'detach preview');window.apply();wait_dialog(window,'detach apply')
            check('old reference action removes context without deleting original',window.last_result['success'] and not any(r['id']==sid for d,r in SummaryWorkspace(work/'aurora_context').attachments()))
            app.refresh_now();check('panel refresh stays healthy',app._last_refresh_perf.get('consecutive_errors',0)==0)
            return dict(status='passed',checks=checks,count=len(checks),real_api_calls=0,native_input_capture_calls=0,hidden_fixture=True)
        finally:
            for window in reversed(windows):
                if window.winfo_exists():window.destroy()
