"""Guarded Context navigation-preview workflow; synthetic data, no native input."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from aurora_summary_context import SummaryWorkspace
from aurora_summary_panel import SummaryPanel
import aurora_workspace_navigation_panel as module
from aurora_navigation_card import DEFAULTS


def run():
    root=tk.Tk();root.withdraw();root.state_cache={};board=ttk.Frame(root);board.app=root
    summary=None;folder=None;jobs=[];checks=[];errors=[];samples=[];started=time.monotonic()
    root.report_callback_exception=lambda *args:errors.append(str(args))
    proof=dict(status='failed',provider_calls=0,native_input_capture_calls=0,geometry_only=True)
    def check(name,value):checks.append(dict(name=name,passed=bool(value)))
    def pump(seconds=.04):
        until=time.monotonic()+seconds
        while time.monotonic()<until:root.update();time.sleep(.005)
    def wait(window):
        until=time.monotonic()+15
        while window.job is not None and time.monotonic()<until:pump()
        assert window.job is None,'owned workspace worker timeout';pump()
    def tracked(*args,**kwargs):
        job=original_job(*args,**kwargs);jobs.append(job);return job
    original_job=module.WorkspaceNavigationJob;original_show=tk.Toplevel.deiconify
    def transparent(window):window.attributes('-alpha',0);return original_show(window)
    def close():
        if summary is not None and summary.winfo_exists():summary.destroy()
        for job in jobs:
            if job.process is not None and job.process.poll() is None:job.cancel()
    def fingerprint():return {str(p):p.read_bytes() for p in Path(folder).rglob('*') if p.is_file()}
    def export(store):
        board.root=store.root.parent
        root.state_cache=dict(context_workspace=store.snapshot(),init_context={'text':'GENERATED_INIT_SENTINEL'},conversation={'current':{'rows':[dict(message_id='live',text='LIVE_MESSAGE_SENTINEL',pinned=True)]}})
        if summary is not None:summary.update_state();pump()
    def select(ids):summary.tree.selection_set(ids);summary.show_details();pump()
    try:
        with ExitStack() as stack:
            folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-workspace-nav-',dir=ROOT))
            assert ROOT.resolve() in Path(folder).resolve().parents
            stack.enter_context(patch.object(tk.Toplevel,'deiconify',transparent));stack.enter_context(patch.object(module,'WorkspaceNavigationJob',tracked))
            # Drag/drop extension loading is irrelevant to this direct-Tk fixture.
            stack.enter_context(patch.dict(sys.modules,{'tkinterdnd2':None}));stack.callback(close)
            a=SummaryWorkspace(Path(folder)/'a'/'aurora_context');b=SummaryWorkspace(Path(folder)/'b'/'aurora_context')
            records=[a.create('PRIVATE_BODY_'+str(i),'Map '+str(i),description='Synthetic map',keywords=['map']) for i in range(18)]
            other=b.create('OTHER_PRIVATE_BODY','Other workspace')
            export(a);summary=SummaryPanel(board,board);summary.project_only.set(False);summary.update_state();pump()
            before=fingerprint()
            select([]);check('empty selection does not open inspector',summary.navigation_card_dialog() is None and '1–16' in summary.status.get())
            select(['init']);check('generated Init cannot masquerade as saved source',summary.navigation_card_dialog() is None and 'saved source records only' in summary.status.get())
            select([records[0]['id'],'message:live']);check('mixed live and saved selection rejects without silent omission',summary.navigation_card_dialog() is None and 'nothing was silently omitted' in summary.status.get())
            select([row['id'] for row in records[:17]]);check('more than 16 selections reject without clipping',summary.navigation_card_dialog() is None and '1–16' in summary.status.get())
            select([row['id'] for row in records[:2]]);d=summary.navigation_card_dialog();pump()
            check('opening only uses explicit selected records',d.job is None and d.result is None and set(d.rows)=={row['id'] for row in records[:2]})
            check('opening and rejection paths do not read or mutate files',before==fingerprint())
            check('reopening reuses source-bound window',summary.navigation_card_dialog() is d)
            check('fixed workspace and exported version are visible',str(a.root/'index.json') in d.source_notice.get() and d.version in d.choices_note.get())
            d.variables['max_cards'].set('1');d.preview();wait(d);result=d.result
            check('shared service reports omission and no inclusion',result and result['coverage']['selected']==2 and result['coverage']['omitted']==1 and not result['placement']['actual_inclusion'])
            text=d.detail.text.get('1.0','end')
            check('readable workspace metadata has creation semantics',all(word in text for word in ('Record created:','not underlying event time','Declared binding:','OMITTED','heuristic')) and 'Time range:' not in text)
            check('neither saved nor generated bodies appear',all(word not in json.dumps(result) for word in ('PRIVATE_BODY','GENERATED_INIT_SENTINEL','LIVE_MESSAGE_SENTINEL')))
            copied=[]
            with patch.object(d,'clipboard_clear'),patch.object(d,'clipboard_append',side_effect=copied.append):d.copy('text');d.copy('handles')
            check('copy preserves exact text and selected handle versions',copied[0]==result['text'] and json.loads(copied[1])['source']['version']==d.version)
            d.detail.mode.set('Proposed text');d.detail.render();check('exact text view unchanged',d.detail.text.get('1.0','end-1c')==result['text'])
            d.detail.mode.set('Raw JSON');d.detail.render();check('raw detail preserves full service result',json.loads(d.detail.text.get('1.0','end'))==result)
            select([records[2]['id']]);check('main selection change does not silently rebind existing choices',set(d.rows)=={row['id'] for row in records[:2]} and d.result==result)
            d.load_choices();check('explicit selection reload clears old preview',list(d.rows)==[records[2]['id']] and d.result is None)
            select(['init']);d.load_choices();check('invalid reload preserves existing draft',list(d.rows)==[records[2]['id']] and 'saved source records only' in d.status.get())
            d.preview();owned=d.job;d.cancel();pump();check('cancel stops owned worker and preserves selection',owned.process.poll() is not None and owned.result['owned_resources_closed'] and d.tree.selection()==(records[2]['id'],))
            d.preview();owned=d.job;d.variables['max_chars'].set('5999');pump();check('changed limit cancels pending preview',d.job is None and owned.process.poll() is not None and d.result is None)
            with patch.object(module,'WorkspaceNavigationJob',side_effect=RuntimeError('fixture startup failure')):d.preview()
            check('startup failure retains recovery controls','fixture startup failure' in d.status.get() and str(d.preview_button.cget('state'))=='normal')
            check('all preview and cancellation paths preserve files',before==fingerprint())
            a.create('EXTERNAL_PRIVATE','External new source');after=fingerprint()
            d.preview();wait(d);check('disk version change rejects stale exported selection',d.result is None and 'changed' in d.status.get())
            export(a);check('exported version change is visible without overwriting draft','version differs' in d.source_notice.get() and list(d.rows)==[records[2]['id']])
            select([records[2]['id']]);d.load_choices();d.preview();wait(d)
            check('explicit exported-state reload recovers',d.result and d.result['source']['version']==a.snapshot()['version'])
            export(b);select([other['id']]);e=summary.navigation_card_dialog();pump()
            check('different workspace owns separate inspector',e is not d and e.path==b.root/'index.json' and d.winfo_exists())
            check('old source mismatch is visible','different workspace' in d.source_notice.get())
            old=d.version;d.load_choices();check('cross-workspace reload refuses without discarding draft',d.version==old and 'fixed workspace' in d.status.get())
            d.preview();wait(d);check('old inspector reads only original workspace',d.result and d.result['source']['location']==str(a.root/'index.json'))
            export(a);check('return to original source reuses inspector',summary.navigation_card_dialog() is d)
            check('all source-switch paths preserve originals',fingerprint()==after)
            for size in ('360x400','520x420','1100x800'):
                d.geometry(size);pump(.12);d.viewport.canvas.yview_moveto(1);pump()
                sample=dict(size=size,window=d.winfo_width(),viewport=d.viewport.canvas.winfo_width(),inner=d.viewport.inner.winfo_width());samples.append(sample)
                check(size+' width bounded',sample['inner']<=sample['viewport']+3)
                check(size+' scrolling and wrapped details available',bool(d.viewport.canvas.cget('scrollregion')) and str(d.detail.text.cget('wrap'))=='word')
            check('keyboard traversal exits detail text',d.detail._advance_focus(False)=='break')
            e.preview();owned=e.job;summary.destroy();pump()
            check('parent closes all source windows',not d.winfo_exists() and not e.winfo_exists())
            check('parent closes outstanding worker',owned.process.poll() is not None and owned.result['owned_resources_closed'])
            check('registry pruned on close',not summary.navigation_card_windows)
            check('zero callbacks',not errors);check('final original files preserved',fingerprint()==after)
            proof['status']='passed' if all(c['passed'] for c in checks) else 'failed'
    except Exception as error:proof['error']=repr(error)
    finally:
        close();root.destroy()
        proof.update(checks=checks,callback_errors=errors,samples=samples,seconds=round(time.monotonic()-started,2),fixture=folder,fixture_removed=bool(folder and not Path(folder).exists()),
            jobs=[dict(pid=j.process.pid if j.process else None,started_at_epoch=j.started_at_epoch,exit_code=j.process.poll() if j.process else None,closed=bool(j.result and j.result.get('owned_resources_closed'))) for j in jobs])
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path);args=parser.parse_args();result=run()
    if args.output:args.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('checks','jobs','samples')},indent=2));print(json.dumps([c for c in result['checks'] if not c['passed']],indent=2))
    raise SystemExit(0 if result['status']=='passed' else 1)
