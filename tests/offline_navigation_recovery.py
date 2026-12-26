"""Matched manual/recovery GUI comparisons over synthetic workspace/archive metadata."""
import argparse
from contextlib import ExitStack
from copy import deepcopy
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
from aurora_navigation_card import DEFAULTS
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive


def run():
    root=tk.Tk();root.withdraw();checks=[];comparisons=[];errors=[];jobs=[];parents=[];folder=None;start=time.monotonic()
    root.report_callback_exception=lambda *args:errors.append(str(args))
    proof=dict(status='failed',provider_calls=0,native_input_capture_calls=0,geometry_only=True)
    def check(name,value):checks.append(dict(name=name,passed=bool(value)))
    def pump(seconds=.03):
        end=time.monotonic()+seconds
        while time.monotonic()<end:root.update();time.sleep(.005)
    def wait(window):
        end=time.monotonic()+15
        while window.job is not None and time.monotonic()<end:pump()
        assert window.job is None,'owned worker timeout';pump()
    def preview(window):
        window.preview();wait(window);assert window.result is not None,window.status.get();return window.result
    def inputs(window,selected,options):
        window.tree.selection_set(selected)
        for key,value in options.items():window.variables[key].set(str(value))
        window.changed();pump()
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
            folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-nav-recovery-',dir=ROOT))
            assert ROOT.resolve() in Path(folder).resolve().parents
            stack.enter_context(patch.object(tk.Toplevel,'deiconify',transparent))
            stack.enter_context(patch.object(archive_ui,'TranscriptJob',track(archive_ui.TranscriptJob)))
            stack.enter_context(patch.object(workspace_ui,'WorkspaceNavigationJob',track(workspace_ui.WorkspaceNavigationJob)))
            stack.callback(close)
            for domain in ('workspace','archive'):
                for order in ((0,1,2),(2,1,0)):
                    prefix=domain+' '+''.join(map(str,order))+' '
                    owner=ttk.Frame(root);owner.app=root;owner.panel=SimpleNamespace(app=root);owner.job=None;owner.offset=0
                    owner.tree=ttk.Treeview(owner);path=Path(folder)/domain/''.join(map(str,order));ids=[]
                    descriptions={i:('Earlier details. '*16+'wayfinding '+str(i)) for i in order}
                    labels={i:'Notebook '+str(i)+' with a longer descriptive title' for i in order}
                    keywords=['tag'+str(i) for i in range(8)]
                    if domain=='workspace':
                        store=SummaryWorkspace(path/'aurora_context')
                        records=[store.create('PRIVATE_BODY_'+str(i),labels[i],description=descriptions[i],keywords=keywords) for i in order]
                        owner.board=SimpleNamespace(root=store.root.parent);owner.version=store.snapshot()['version'];owner.state=lambda:dict(version=owner.version)
                        owner.rows={r['id']:dict(kind='record',id=r['id'],label=r['label']) for r in records};ids=list(owner.rows)
                    else:
                        store=TranscriptStore(path);archive=TranscriptArchive(store.root)
                        for seq,i in enumerate(order,1):
                            store.append('fixture','synthetic',dict(text='PRIVATE_BODY_'+str(i)))
                            ids.append(archive.seal('fixture',seq,seq,metadata=dict(title='Synthetic archive',segment_title=labels[i],
                                segment_description=descriptions[i],segment_keywords=keywords))['segment']['handle']['segment_id'])
                        owner.path=archive.catalog_path('fixture');snapshot=archive.catalog('fixture');owner.version=snapshot['version']
                        owner.rows={r['segment_id']:dict(title=r['title']) for r in snapshot['catalog']['segments']}
                    for sid in ids:owner.tree.insert('','end',iid=sid)
                    owner.tree.selection_set(ids)
                    parent=workspace_ui.WorkspaceNavigationDialog(owner) if domain=='workspace' else archive_ui.NavigationCardDialog(owner)
                    parents.append(parent);pump();before=files()
                    search=parent.open_search();search.query.set('wayfinding');search.search();wait(search);search_evidence=deepcopy(search.result)
                    check(prefix+'full metadata search finds all explicit roots',set(search.rows)==set(ids))
                    generous=dict(DEFAULTS,max_chars=32768,max_tokens=8192)
                    inputs(parent,ids,generous);full=preview(parent)
                    for action in archive_ui.RECOVERY_LABELS:
                        options=dict(generous)
                        if action in ('omitted','cards'):options['max_cards']=1
                        elif action=='header':options.update(max_chars=128,max_tokens=1)
                        elif action=='double':options.update(max_chars=(full['usage']['characters']+1)//2,max_tokens=(full['usage']['estimated_tokens']+1)//2)
                        else:options.update(label_chars=1,description_chars=2,max_keywords=0)
                        inputs(parent,ids,options);baseline=preview(parent)
                        # Independent manual changes: deliberately do not call the recovery planner.
                        expected_options=dict(options);expected_ids=sorted(ids)
                        if action=='omitted':expected_ids=[r['source_id'] for r in baseline['coverage']['omissions']]
                        elif action=='header':expected_options.update(max_chars=baseline['usage']['minimum_header_characters'],max_tokens=baseline['usage']['minimum_header_estimated_tokens'])
                        elif action=='double':expected_options.update(max_chars=options['max_chars']*2,max_tokens=options['max_tokens']*2)
                        elif action=='cards':expected_options['max_cards']=len(ids)
                        else:expected_options.update(label_chars=max(map(len,labels.values())),description_chars=max(map(len,descriptions.values())),max_keywords=len(keywords))
                        inputs(parent,expected_ids,expected_options);manual=preview(parent)
                        inputs(parent,ids,options);repeated=preview(parent)
                        check(prefix+action+' baseline repeat exact',repeated==baseline)
                        count=len(jobs);parent.recovery_menu.invoke(list(archive_ui.RECOVERY_LABELS).index(action));pump()
                        check(prefix+action+' action performs no worker or attachment',parent.result is None and parent.job is None and len(jobs)==count)
                        check(prefix+action+' exact controls and scope',sorted(parent.tree.selection())==expected_ids and {k:int(v.get()) for k,v in parent.variables.items()}==expected_options)
                        check(prefix+action+' retains query roots version evidence',search.result==search_evidence and search.query.get()=='wayfinding' and set(search.selected)==set(ids))
                        actual=preview(parent)
                        parity=actual==manual
                        check(prefix+action+' matches manual full result',parity)
                        check(prefix+action+' original bytes preserved',files()==before)
                        comparisons.append(dict(domain=domain,insertion_order=order,action=action,parity=parity,
                            before=dict(status=baseline['status'],included=baseline['coverage']['included'],omitted=baseline['coverage']['omitted']),
                            after=dict(status=actual['status'],included=actual['coverage']['included'],omitted=actual['coverage']['omitted']),
                            options_before=options,options_after=expected_options,selected_before=len(ids),selected_after=len(expected_ids)))
                        if action=='header':check(prefix+'header is not sufficient for cards',actual['status']=='preview' and actual['coverage']['included']==0)
                        if action=='fields':check(prefix+'expanded metadata is unshortened',all(not c.get('display_shortening') for c in actual['cards']))
                        if action in ('double','cards'):check(prefix+action+' all selected cards now fit',actual['coverage']['included']==len(ids))
                    # Same-signature responses from another source/selection/options must never enable recovery/copies.
                    frozen=deepcopy(parent.result)
                    for key in ('source','selection','options'):
                        foreign=deepcopy(frozen)
                        if key=='source':foreign[key]['location']+='-foreign'
                        elif key=='selection':foreign[key]=[]
                        else:foreign[key]['max_chars']=999
                        parent.finish(foreign);signature=parent.signature();parent.recover('double')
                        check(prefix+key+' foreign reply cannot change controls',parent.result is None and parent.signature()==signature)
                    inputs(parent,ids,generous);parent.preview();owned=parent.job;parent.recover('double')
                    check(prefix+'busy recovery cannot modify inputs',parent.job is owned and int(parent.variables['max_chars'].get())==32768)
                    parent.cancel();pump();signature=parent.signature();parent.recover('double')
                    check(prefix+'cancel removes recovery authority',owned.process.poll() is not None and parent.signature()==signature and parent.result is None)
                    # Changing only selected rows retains old search scope. Version refresh blocks applying it.
                    owner.version='f'*64;parent.load_choices();pump();search.tree.selection_set(ids[0]);search.use_matches()
                    check(prefix+'refreshed parent rejects old search',parent.version=='f'*64 and 'no selection changed' in search.status.get())
                    owner.version=frozen['source']['version'];parent.load_choices();pump()
                    check(prefix+'return to exact source keeps search draft',search.query.get()=='wayfinding' and search.result==search_evidence)
                    search.destroy();new_search=parent.open_search();pump()
                    check(prefix+'explicit close and reopen starts empty',new_search is not search and new_search.result is None and not new_search.query.get())
                    for size in ('360x400','520x420','1100x800'):
                        parent.geometry(size);pump(.10);parent.viewport.canvas.yview_moveto(1);pump()
                        check(prefix+size+' scrollable bounded width',parent.viewport.inner.winfo_width()<=parent.viewport.canvas.winfo_width()+3 and bool(parent.viewport.canvas.cget('scrollregion')))
                    new_search.query.set('wayfinding');new_search.search();owned=new_search.job;parent.destroy();pump()
                    check(prefix+'parent closes nested pending search',not new_search.winfo_exists() and owned.process.poll() is not None)
                    check(prefix+'whole workflow preserves bytes',files()==before);owner.destroy()
            check('zero Tk callback errors',not errors)
            proof['status']='passed' if all(c['passed'] for c in checks) else 'failed'
    except Exception as error:proof['error']=repr(error)
    finally:
        close();root.destroy()
        proof.update(checks=checks,comparisons=comparisons,callback_errors=errors,seconds=round(time.monotonic()-start,2),fixture=folder,
            fixture_removed=bool(folder and not Path(folder).exists()),jobs=[dict(pid=j.process.pid if j.process else None,
            started_at_epoch=j.started_at_epoch,exit_code=j.process.poll() if j.process else None,
            closed=bool(j.result and j.result.get('owned_resources_closed'))) for j in jobs])
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args();proof=run()
    args.output.write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in proof.items() if k not in ('checks','jobs','comparisons')},indent=2))
    print(json.dumps([c for c in proof['checks'] if not c['passed']],indent=2))
    raise SystemExit(0 if proof['status']=='passed' else 1)
