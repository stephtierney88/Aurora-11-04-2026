"""Synthetic read-viewer workflow and optional bounded visible novice inspection."""
import argparse
from contextlib import ExitStack
import copy
import json
from pathlib import Path
from types import SimpleNamespace, MethodType
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_catalog import segment_card
from aurora_navigation_card_panel import NavigationCardDialog
from aurora_workspace_navigation_panel import WorkspaceNavigationDialog


def fixture(root,work,kind):
    owner=ttk.Frame(root);owner.app=root;owner.panel=SimpleNamespace(app=root)
    owner.tree=ttk.Treeview(owner);owner.job=None;owner.offset=0
    if kind=='workspace':
        store=SummaryWorkspace(work/'aurora_context')
        record=store.create(('Project field notes\n\nA saved snapshot helps us find what changed. '
            'This is synthetic text for checking the reader.\n\nNext steps\n• Inspect the exact source.\n'
            '• Read the useful portion.\n• Keep links to the rest.\n\nUnicode check: 地図 😀 e\u0301\n\n')*20,
            'Project field notes',description='Reader demonstration',keywords=['reader'])
        store.create('Separate saved source','Another notebook',keywords=['reader'])
        owner.board=SimpleNamespace(root=store.root.parent);owner.state=lambda:dict(version=owner.version)
        def refresh():
            snapshot=store.snapshot();owner.version=snapshot['version']
            owner.rows={r['id']:dict(r,kind='record') for r in snapshot['records']}
    else:
        journal=TranscriptStore(work/'journal');store=TranscriptArchive(journal.root)
        for n in range(18):journal.append('fixture','observation',dict(text=f'Synthetic event {n+1}: the agent inspected a local fixture.',verified=True))
        store.seal('fixture',1,9,metadata=dict(segment_title='First observations',segment_keywords=['reader']))
        store.seal('fixture',10,18,metadata=dict(segment_title='Following observations',segment_keywords=['reader']))
        owner.path=store.catalog_path('fixture')
        def refresh():
            snapshot=store.catalog('fixture');owner.version=snapshot['version']
            owner.rows={r['segment_id']:segment_card(snapshot['catalog'],r) for r in snapshot['catalog']['segments']}
    def reload():
        refresh();owner.tree.delete(*owner.tree.get_children())
        for key in owner.rows:owner.tree.insert('','end',iid=key)
        owner.tree.selection_set(next(iter(owner.rows)))
    reload();owner.reload_metadata=reload
    owner.tree.selection_set(list(owner.rows))
    preview=WorkspaceNavigationDialog(owner) if kind=='workspace' else NavigationCardDialog(owner)
    preview.tree.selection_set(next(iter(preview.rows)));preview.changed()
    return owner,preview,store


def check_full_panel(app,work,pump,until,snapshot,command):
    """Focused real panel/runtime bridge check, separate from the growing omnibus."""
    from aurora_summary_context import encode_command
    checks=[];windows=[]
    def check(name,condition):
        assert condition,name
        checks.append(name)
    original_show=tk.Toplevel.deiconify
    def transparent(window):window.attributes('-alpha',0);return original_show(window)
    summary=app.switchboard.summary_panel
    with patch.object(tk.Toplevel,'deiconify',transparent):
        try:
            raw=command('SET_TIME_LOGGING(on)')
            until(lambda:snapshot()['modes']['time_logging'] is True,'raw command state')
            app.refresh_now()
            check('raw UI command changes exported and rendered state',app.state_cache['modes']['time_logging'] is True)
            command('SET_TIME_LOGGING(off)')
            until(lambda:snapshot()['modes']['time_logging'] is False,'raw command restoration')
            text='Synthetic integrated source. Unicode 地図 😀. '*30
            command(encode_command('CONTEXT_SOURCE',op='create',text=text,label='Selective read integration'))
            until(lambda:any(r['label']=='Selective read integration' for r in snapshot()['context_workspace']['records']),'source export')
            app.refresh_now();summary.update_state()
            row=next(r for r in snapshot()['context_workspace']['records'] if r['label']=='Selective read integration')
            summary.tree.selection_set(row['id'])
            preview=summary.navigation_card_dialog();windows.append(preview)
            d=preview.open_read();check('real Context opens a nonreading viewer',d.job is None and d.result is None)
            d.read();until(lambda:d.job is None,'integrated saved text')
            check('real exported metadata matches verified text',d.result is not None and d.result['content']['text']==text)
            app.refresh_now();summary.update_state()
            check('ordinary panel refresh retains exact read evidence',d.result is not None and d.parent_valid())
            search=preview.open_search();search.query.set('integration');search.search();until(lambda:search.job is None,'integrated search')
            search.tree.selection_set(row['id']);search.controls()
            check('real search opens the same source version',search.open_read() is d)
            journal=TranscriptStore(work/'selective-read-journal')
            for n in range(4):journal.append('fixture','observation',dict(text=f'Synthetic integrated event {n+1}'))
            archive=TranscriptArchive(journal.root);archive.seal('fixture')
            browser=summary.transcript_dialog();windows.append(browser)
            browser.load_catalog(archive.catalog_path('fixture'));until(lambda:browser.job is None,'integrated archive metadata')
            sid=next(iter(browser.rows));browser.tree.selection_set(sid);browser.select()
            archived=browser.open_discovery();windows.append(archived)
            event_view=archived.open_read();event_view.read();until(lambda:event_view.job is None,'integrated event read')
            check('real archive opens exact verified event range',event_view.result is not None and len(event_view.result['content']['events'])==4)
            check('both sources remain unincluded',not d.result['actual_inclusion'] and not event_view.result['actual_inclusion'])
            preview.destroy();archived.destroy()
            check('real preview closure closes both child readers',not d.winfo_exists() and not event_view.winfo_exists())
            app.refresh_now()
            check('panel remains healthy after readers close',app._last_refresh_perf.get('consecutive_errors',0)==0)
            return dict(checks=checks,count=len(checks),raw_command=raw,provider_calls=0,aurora_native_input_capture_calls=0)
        finally:
            for window in reversed(windows):
                if window.winfo_exists():window.destroy()


def run(demo=False, *, geometry='1000x760+80+70', stale_demo=False, keyboard_demo=False):
    root=tk.Tk();root.withdraw()
    from aurora2_control_panel import AuroraControlPanel
    AuroraControlPanel._build_styles(root)
    root._scroll_ancestor=MethodType(AuroraControlPanel._scroll_ancestor,root)
    root.bind_all('<MouseWheel>',MethodType(AuroraControlPanel._on_main_mousewheel,root),add='+')
    checks=[];errors=[];jobs=[];owners=[];previews=[];folder=None;started=time.monotonic()
    root.report_callback_exception=lambda *args:errors.append(str(args))
    proof=dict(status='failed',provider_calls=0,aurora_native_input_capture_calls=0,demo=demo)
    def check(name,value):
        checks.append(dict(name=name,passed=bool(value)))
        if not value:raise AssertionError(name)
    def pump(seconds=.04):
        until=time.monotonic()+seconds
        while time.monotonic()<until:root.update();time.sleep(.005)
    def wait(window):
        until=time.monotonic()+22
        while window.job is not None and time.monotonic()<until:pump()
        check('worker finished before deadline',window.job is None);pump()
    def files():return {str(p):p.read_bytes() for p in Path(folder).rglob('*') if p.is_file()}
    def close():
        for p in previews:
            if p.winfo_exists():p.destroy()
        for job in jobs:
            if job.process is not None and job.process.poll() is None:job.cancel()
    original_show=tk.Toplevel.deiconify
    def transparent(window):window.attributes('-alpha',0);return original_show(window)
    try:
        with ExitStack() as stack:
            folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-read-gui-',dir=ROOT))
            if not demo:stack.enter_context(patch.object(tk.Toplevel,'deiconify',transparent))
            stack.callback(close)
            for kind in (('workspace',) if demo else ('workspace','archive')):
                owner,p,store=fixture(root,Path(folder)/kind,kind);owners.append(owner);previews.append(p);pump()
                launch=p.launch_job
                def tracked(request,launch=launch):
                    job=launch(request);jobs.append(job);return job
                p.launch_job=tracked
                before=files();d=p.open_read();pump()
                if demo:
                    p.withdraw();d.title('Aurora — Read saved context · synthetic keyboard180' if keyboard_demo else 'Aurora — Read saved context · synthetic check179');d.geometry(geometry)
                    if stale_demo or keyboard_demo:
                        d.read();wait(d)
                    if stale_demo:
                        store.create('Synthetic change outside the selected source','New fixture note')
                        owner.reload_metadata();p.load_choices();pump()
                    if keyboard_demo:
                        from reader_keyboard_probe import observe_reader_keyboard
                        proof['keyboard']=observe_reader_keyboard(d)
                    observations=[]
                    def observed(_event=None):
                        focus=root.focus_get()
                        observations.append(dict(focused=str(focus),widget_class=focus.winfo_class() if focus else None,
                            status=d.status.get(),parent_visible=bool(p.winfo_viewable()),
                            parent_version=p.version,reader_version=d.version))
                    d.bind('<FocusIn>',observed,add='+');p.bind('<FocusIn>',observed,add='+')
                    d.bind('<Destroy>',lambda e:root.quit() if e.widget is d else None,add='+')
                    root.after(600000,root.quit)
                    print(json.dumps(dict(demo_ready=True,fixture=folder,deadline_seconds=600)),flush=True)
                    root.mainloop();proof['status']='demo_closed';proof['observations']=observations;break
                check(kind+' opening is nonreading and preserves files',d.job is None and d.result is None and before==files())
                check(kind+' same source/version reuses viewer',p.open_read() is d)
                p.tree.selection_set(list(p.rows));p.changed()
                check(kind+' multiple selection does not open another read',p.open_read() is None)
                p.tree.selection_set(next(iter(p.rows)));p.changed()
                d.read();wait(d);saved=copy.deepcopy(d.result)
                check(kind+' exact saved portion shown',saved and d.detail.mode.get()=='Content' and 'synthetic' in d.detail.text.get('1.0','end').lower())
                check(kind+' explicit coverage and no attachment','omitted before' in d.status.get() and not saved['actual_inclusion'])
                copied=[]
                with patch.object(d,'clipboard_clear'),patch.object(d,'clipboard_append',side_effect=copied.append):d.copy(False);d.copy(True)
                check(kind+' copies preserve content and evidence',copied and json.loads(copied[1])==saved)
                d.detail.mode.set('Evidence');d.detail.render()
                check(kind+' evidence carries source version and scope',d.version in d.detail.text.get('1.0','end') and 'entire bounded' in d.detail.text.get('1.0','end'))
                d.detail.mode.set('Raw JSON');d.detail.render();check(kind+' raw result remains available',json.loads(d.detail.text.get('1.0','end'))==saved)
                d.detail.mode.set('Content');d.detail.render()
                if kind=='archive':d.variables['end'].set('3');d.read();wait(d)
                end=int(d.variables['end'].get());d.next_range()
                check(kind+' next only prepares, clears earlier content',d.result is None and d.job is None and 'nothing read yet' in d.status.get())
                check(kind+' next is adjacent',int(d.variables['start'].get())==end+(0 if kind=='workspace' else 1))
                d.read();wait(d)
                d.variables['max_bytes'].set('1');d.read();wait(d)
                check(kind+' insufficient bytes are visible, not success',d.result is None and 'bound' in d.status.get() or d.result is None and 'max_bytes' in d.status.get())
                d.variables['max_bytes'].set('131072');d.halve_range()
                check(kind+' smaller range never auto-reads',d.job is None and 'nothing read yet' in d.status.get())
                d.variables['start'].set('oops');d.read();check(kind+' invalid numeric field explains problem','whole number' in d.status.get())
                d.set_range(d.descriptor['initial_start'],d.descriptor['initial_end'],'Reset range.')
                d.read();owned=d.job;d.cancel();pump()
                check(kind+' cancel closes owned process',owned.process.poll() is not None and owned.result['owned_resources_closed'] and d.result is None)
                d.read();owned=d.job;d.variables['end'].set(str(int(d.variables['end'].get())-1));pump()
                check(kind+' edits cancel pending request',d.job is None and owned.process.poll() is not None and d.result is None)
                d.finish(saved);check(kind+' late mismatched result discarded',d.result is None and 'discarded' in d.status.get())
                d.set_range(d.descriptor['initial_start'],d.descriptor['initial_end'],'Reset range.');d.read();wait(d)
                foreign=copy.deepcopy(d.result);foreign['source']['location']='foreign';d.finish(foreign)
                check(kind+' foreign result rejected',d.result is None and 'differs' in d.status.get())
                with patch.object(p,'launch_job',side_effect=RuntimeError('fixture launch failure')):d.read()
                check(kind+' launch failure recovers','fixture launch failure' in d.status.get() and str(d.read_button.cget('state'))=='normal')
                # Search-to-read keeps the exact matched source without applying or attaching it.
                search=p.open_search();search.query.set('reader');search.search();wait(search)
                match=next(iter(search.rows));search.tree.selection_set(match);search.controls()
                opened=search.open_read();check(kind+' search match opens same source viewer',opened is d)
                for size in ('360x400','520x420','1100x800'):
                    d.geometry(size);pump(.1);d.viewport.canvas.yview_moveto(1);pump()
                    check(kind+size+' viewport width bounded',d.viewport.inner.winfo_width()<=d.viewport.canvas.winfo_width()+3)
                    check(kind+size+' scrolling and wrapping available',bool(d.viewport.canvas.cget('scrollregion')) and str(d.detail.text.cget('wrap'))=='word')
                check(kind+' Tab leaves content',d.detail._advance_focus(False)=='break')
                check(kind+' reading and interactions preserve all originals',files()==before)
                if kind=='workspace':store.create('New saved source','New source')
                else:
                    path=store.catalog_path('fixture');data=json.loads(path.read_text());data['title']='Changed fixture';path.write_text(json.dumps(data),encoding='utf-8')
                changed=files();d.read();wait(d)
                check(kind+' stale disk version rejects','changed' in d.status.get() and d.result is None)
                owner.reload_metadata();p.load_choices();pump()
                check(kind+' parent reload marks old view frozen','Source choices changed' in d.notice.get() and str(d.read_button.cget('state'))=='disabled')
                fresh=p.open_read();check(kind+' new metadata opens fresh viewer',fresh is not d and fresh.version!=d.version)
                fresh.read();wait(fresh);check(kind+' explicit refresh recovers',fresh.result is not None)
                check(kind+' refreshed reads preserve fixture edit',files()==changed)
                fresh.read();owned=fresh.job;p.destroy();pump()
                check(kind+' parent close removes viewers and pending child',not d.winfo_exists() and not fresh.winfo_exists() and owned.process.poll() is not None)
            if not demo:
                check('no callback errors',not errors);proof['status']='passed'
    except Exception as error:proof['error']=repr(error)
    finally:
        close();root.destroy()
        proof.update(checks=checks,callback_errors=errors,seconds=round(time.monotonic()-started,2),fixture=folder,
            fixture_removed=bool(folder and not Path(folder).exists()),jobs=[dict(pid=j.process.pid if j.process else None,
                started_at_epoch=j.started_at_epoch,exit_code=j.process.poll() if j.process else None,
                closed=bool(j.result and j.result.get('owned_resources_closed'))) for j in jobs])
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path);parser.add_argument('--demo',action='store_true')
    parser.add_argument('--geometry',default='1000x760+80+70');parser.add_argument('--stale-demo',action='store_true')
    parser.add_argument('--keyboard-demo',action='store_true');args=parser.parse_args()
    if args.stale_demo and not args.demo:parser.error('--stale-demo requires --demo')
    if args.keyboard_demo and not args.demo:parser.error('--keyboard-demo requires --demo')
    result=run(args.demo,geometry=args.geometry,stale_demo=args.stale_demo,keyboard_demo=args.keyboard_demo)
    if args.output:args.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('checks','jobs')},indent=2))
    print(json.dumps([c for c in result['checks'] if not c['passed']]))
    raise SystemExit(0 if result['status'] in ('passed','demo_closed') else 1)
