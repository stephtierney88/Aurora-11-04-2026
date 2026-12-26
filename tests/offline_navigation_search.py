"""Guarded source-bound GUI discovery flow; transparent Tk, synthetic metadata only."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import aurora_navigation_card_panel as archive_ui
import aurora_workspace_navigation_panel as workspace_ui
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive


def run():
    root=tk.Tk();root.withdraw();checks=[];errors=[];jobs=[];parents=[];folder=None;start=time.monotonic()
    root.report_callback_exception=lambda *args:errors.append(str(args))
    proof=dict(status='failed',provider_calls=0,native_input_capture_calls=0,geometry_only=True)
    def check(name,value):checks.append(dict(name=name,passed=bool(value)))
    def pump(seconds=.04):
        end=time.monotonic()+seconds
        while time.monotonic()<end:root.update();time.sleep(.005)
    def wait(window):
        end=time.monotonic()+15
        while window.job is not None and time.monotonic()<end:pump()
        assert window.job is None,'owned search worker timeout';pump()
    def track(factory):
        def launch(*args,**kwargs):
            job=factory(*args,**kwargs);jobs.append(job);return job
        return launch
    original_show=tk.Toplevel.deiconify
    def transparent(window):window.attributes('-alpha',0);return original_show(window)
    def files():return {str(p):p.read_bytes() for p in Path(folder).rglob('*') if p.is_file()}
    def close():
        for parent in parents:
            if parent.winfo_exists():parent.destroy()
        for job in jobs:
            if job.process is not None and job.process.poll() is None:job.cancel()
    try:
        with ExitStack() as stack:
            folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-search-gui-',dir=ROOT))
            assert ROOT.resolve() in Path(folder).resolve().parents
            stack.enter_context(patch.object(tk.Toplevel,'deiconify',transparent))
            stack.enter_context(patch.object(archive_ui,'TranscriptJob',track(archive_ui.TranscriptJob)))
            stack.enter_context(patch.object(workspace_ui,'WorkspaceNavigationJob',track(workspace_ui.WorkspaceNavigationJob)))
            stack.callback(close)
            for domain in ('workspace','archive'):
                owner=ttk.Frame(root);owner.app=root;owner.panel=SimpleNamespace(app=root);owner.job=None;owner.offset=0
                owner.tree=ttk.Treeview(owner);ids=[];descriptions=['Other notes','Ordinary prose. '*15+'wayfinding','Wayfinding beyond selection']
                if domain=='workspace':
                    store=SummaryWorkspace(Path(folder)/domain/'aurora_context')
                    records=[store.create('PRIVATE_BODY_'+str(i),'Notebook '+str(i),description=d) for i,d in enumerate(descriptions)]
                    owner.board=SimpleNamespace(root=store.root.parent);owner.version=store.snapshot()['version'];owner.state=lambda:dict(version=owner.version)
                    owner.rows={r['id']:dict(kind='record',id=r['id'],label=r['label']) for r in records};ids=list(owner.rows)
                else:
                    store=TranscriptStore(Path(folder)/domain);archive=TranscriptArchive(store.root)
                    for i,d in enumerate(descriptions,1):
                        store.append('fixture','synthetic',dict(text='PRIVATE_BODY_'+str(i)))
                        ids.append(archive.seal('fixture',i,i,metadata=dict(title='Synthetic archive',segment_title='Notebook '+str(i-1),segment_description=d))['segment']['handle']['segment_id'])
                    owner.path=archive.catalog_path('fixture');snapshot=archive.catalog('fixture');owner.version=snapshot['version']
                    owner.rows={r['segment_id']:dict(title=r['title']) for r in snapshot['catalog']['segments']}
                for sid in ids:owner.tree.insert('','end',iid=sid)
                owner.tree.selection_set(ids[:2])
                parent=workspace_ui.WorkspaceNavigationDialog(owner) if domain=='workspace' else archive_ui.NavigationCardDialog(owner)
                parents.append(parent);pump();before=files();prefix=domain+' '
                search=parent.open_search();pump()
                check(prefix+'open performs no worker/read/write',search.job is None and search.result is None and files()==before)
                check(prefix+'same frozen scope reuses window',parent.open_search() is search)
                check(prefix+'scope is explicit',len(search.selected)==2 and '2 frozen roots' in search.notice.get())
                search.query.set('wayfinding');search.search();wait(search)
                check(prefix+'metadata beyond preview truncation found',search.result and search.result['candidate_ids']==[ids[1]])
                check(prefix+'outside root not searched',ids[2] not in search.rows)
                check(prefix+'search does not select/apply automatically',not search.tree.selection() and parent.tree.selection()==tuple(ids[:2]) and parent.result is None)
                text=search.detail.text.get('1.0','end')
                check(prefix+'match evidence readable',all(w in text for w in ('Matched fields: description','Frozen search roots:','not attached','not semantic' if domain=='workspace' else 'not relevance')))
                check(prefix+'body text absent','PRIVATE_BODY_' not in json.dumps(search.result))
                search.tree.selection_set(ids[1]);pump();search.use_button.invoke();pump()
                check(prefix+'explicit use changes only preview selection',parent.tree.selection()==(ids[1],) and parent.result is None and search.result is not None)
                copied=[]
                with patch.object(search,'clipboard_clear'),patch.object(search,'clipboard_append',side_effect=copied.append):search.copy_button.invoke()
                check(prefix+'copy exact frozen selected handles',copied and json.loads(copied[0])['selected_candidate_ids']==[ids[1]] and json.loads(copied[0])['source']['version']==owner.version)
                search.detail.mode.set('Raw JSON');search.detail.render()
                check(prefix+'raw evidence preserved',json.loads(search.detail.text.get('1.0','end'))==search.result)
                search.detail.mode.set('Readable');search.detail.render()
                parent.variables['max_tokens'].set('1');parent.preview();wait(parent)
                check(prefix+'too-small preview retains search evidence',parent.result['status']=='budget_too_small' and search.result['candidate_ids']==[ids[1]])
                parent.variables['max_tokens'].set('1500')
                search.query.set('absent');check(prefix+'query invalidates results',search.result is None and not search.rows)
                search.search();wait(search)
                check(prefix+'zero matches does not broaden',search.result['candidate_ids']==[] and 'Nothing expanded' in search.status.get() and str(search.use_button.cget('state'))=='disabled' and parent.tree.selection()==(ids[1],))
                search.query.set('wayfinding');search.search();owned=search.job;search.cancel();pump()
                check(prefix+'cancel closes worker and keeps query/scope',owned.process.poll() is not None and search.query.get()=='wayfinding' and len(search.selected)==2 and search.result is None)
                search.search();owned=search.job;search.query.set('changed while pending');pump()
                check(prefix+'changed query cancels pending worker',owned.process.poll() is not None and search.job is None and search.result is None)
                search.query.set('wayfinding');search.search();wait(search);frozen=search.result
                search.query.set('new query');search.finish(frozen)
                check(prefix+'late result rejected',search.result is None and 'discarded' in search.status.get())
                with patch.object(parent,'launch_job',side_effect=RuntimeError('synthetic launch error')):search.search()
                check(prefix+'startup failure recoverable','synthetic launch error' in search.status.get() and str(search.search_button.cget('state'))=='normal')
                search.query.set('wayfinding');search.search();wait(search);search.tree.selection_set(ids[1]);pump()
                owner.version='f'*64;parent.load_choices();pump()
                check(prefix+'changed parent disables apply with notice','Parent choices/version changed' in search.notice.get() and str(search.use_button.cget('state'))=='disabled')
                selection=parent.tree.selection();search.use_matches()
                check(prefix+'stale parent is not overwritten',parent.tree.selection()==selection and 'no selection changed' in search.status.get())
                check(prefix+'frozen copy still available',str(search.copy_button.cget('state'))=='normal')
                for size in ('360x400','520x420','1100x800'):
                    search.geometry(size);pump(.12);search.viewport.canvas.yview_moveto(1);pump()
                    check(prefix+size+' width bounded',search.viewport.inner.winfo_width()<=search.viewport.canvas.winfo_width()+3)
                    check(prefix+size+' vertical/horizontal access',bool(search.viewport.canvas.cget('scrollregion')) and str(search.detail.text.cget('wrap'))=='word' and bool(search.tree.cget('xscrollcommand')))
                check(prefix+'detail keyboard traversal',search.detail._advance_focus(False)=='break')
                check(prefix+'all read/cancel paths preserve originals',files()==before)
                search.search();owned=search.job;parent.destroy();pump()
                check(prefix+'parent closes child and worker',not search.winfo_exists() and owned.process.poll() is not None and not parent.search_windows)
                owner.destroy()
            check('zero Tk callbacks',not errors)
            proof['status']='passed' if all(c['passed'] for c in checks) else 'failed'
    except Exception as error:proof['error']=repr(error)
    finally:
        close();root.destroy()
        proof.update(checks=checks,callback_errors=errors,seconds=round(time.monotonic()-start,2),fixture=folder,
            fixture_removed=bool(folder and not Path(folder).exists()),jobs=[dict(pid=j.process.pid if j.process else None,
            started_at_epoch=j.started_at_epoch,exit_code=j.process.poll() if j.process else None,
            closed=bool(j.result and j.result.get('owned_resources_closed'))) for j in jobs])
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args();proof=run()
    args.output.write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in proof.items() if k not in ('checks','jobs')},indent=2))
    print(json.dumps([c for c in proof['checks'] if not c['passed']],indent=2))
    raise SystemExit(0 if proof['status']=='passed' else 1)
