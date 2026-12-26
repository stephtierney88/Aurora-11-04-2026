"""Bounded synthetic CD0 preview workflow; transparent Tk, no native input/capture."""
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
import aurora_navigation_card_panel as dialog_module
import aurora_transcript_panel as browser_module
from aurora_navigation_card import DEFAULTS
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive


def run():
    root=tk.Tk();root.withdraw();panel=ttk.Frame(root);panel.app=root
    browser=None;folder=None;jobs=[];checks=[];errors=[];samples=[];started=time.monotonic()
    root.report_callback_exception=lambda *args:errors.append(str(args))
    proof=dict(status='failed',provider_calls=0,native_input_capture_calls=0,geometry_only=True)
    def check(name,value):checks.append(dict(name=name,passed=bool(value)))
    def pump(seconds=.04):
        end=time.monotonic()+seconds
        while time.monotonic()<end:root.update();time.sleep(.005)
    def wait(window):
        end=time.monotonic()+15
        while window.job is not None and time.monotonic()<end:pump()
        assert window.job is None,'preview worker timed out';pump()
    def tracked(factory):
        def launch(*args,**kwargs):
            job=factory(*args,**kwargs);jobs.append(job);return job
        return launch
    original_show=tk.Toplevel.deiconify
    def transparent(window):window.attributes('-alpha',0);return original_show(window)
    def close():
        if browser is not None and browser.winfo_exists():browser.destroy()
        for job in jobs:
            if job.process is not None and job.process.poll() is None:job.cancel()
    def files():return {str(p):p.read_bytes() for p in Path(folder).rglob('*') if p.is_file()}
    def choose(archive):
        browser.load_catalog(archive.catalog_path('shared'));wait(browser)
        first=next(iter(browser.rows));browser.tree.selection_set(first);browser.select();pump();return first
    def select(window,ids):window.tree.selection_set(ids);window.changed();pump()
    def reset_options(window):
        for key,value in DEFAULTS.items():window.variables[key].set(str(value))
        pump()
    try:
        with ExitStack() as stack:
            folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-nav-preview-',dir=ROOT))
            assert ROOT.resolve() in Path(folder).resolve().parents
            stack.enter_context(patch.object(tk.Toplevel,'deiconify',transparent))
            for module in (dialog_module,browser_module):stack.enter_context(patch.object(module,'TranscriptJob',tracked(module.TranscriptJob)))
            stack.callback(close)
            archives=[]
            for name in ('a','b'):
                store=TranscriptStore(Path(folder)/name)
                for i in range(22):store.append('shared','test',dict(text='PRIVATE_BODY_'+name+str(i)))
                archive=TranscriptArchive(store.root)
                for i in range(22):archive.seal('shared',i+1,i+1,metadata=dict(segment_title='Source '+name+' '+str(i)))
                archives.append(archive)
            a,b=archives;before=files();browser=browser_module.TranscriptBrowser(panel);aid=choose(a)
            check('new action enabled for loaded metadata',str(browser.discovery_button.cget('state'))=='normal')
            d=browser.open_discovery();pump();ids=list(d.rows)
            check('opening uses current page with no worker/body read',d.job is None and d.result is None and len(ids)==20 and d.tree.selection()==(aid,))
            check('opening unchanged source bytes',before==files())
            check('same-source reopening reuses inspector',browser.open_discovery() is d)
            check('source heading has exact fixed path',str(a.catalog_path('shared')) in d.source_notice.get())
            check('limited page scope is explicit','current page' in d.choices_note.get() and '20 candidates' in d.choices_note.get())
            select(d,ids[:2]);d.variables['max_cards'].set('1');d.preview();wait(d)
            result=d.result
            check('selected preview records one omission',result and result['coverage']['selected']==2 and result['coverage']['included']==1 and result['coverage']['omitted']==1)
            check('readable result explains unknowns and omission',all(x in d.detail.text.get('1.0','end') for x in ('OMITTED','heuristic','not included','Bodies read: 0')))
            check('body text absent','PRIVATE_BODY_' not in json.dumps(result))
            copied=[]
            with patch.object(d,'clipboard_clear'),patch.object(d,'clipboard_append',side_effect=copied.append):
                d.copy('text');d.copy('handles')
            check('copy retains exact proposed text',copied[0]==result['text'])
            handle=json.loads(copied[1]);check('copied handles preserve selected IDs and version',handle['selection']==result['selection'] and handle['source']['version']==d.version and len(handle['omissions'])==1)
            d.detail.mode.set('Proposed text');d.detail.render()
            check('exact text view has no added content',d.detail.text.get('1.0','end-1c')==result['text'])
            d.detail.mode.set('Raw JSON');d.detail.render()
            check('raw JSON retains full diagnostics',json.loads(d.detail.text.get('1.0','end'))['coverage']['omitted']==1)
            d.variables['max_cards'].set('invalid');pump()
            check('changing limits invalidates old result and copy',d.result is None and str(d.copy_text_button.cget('state'))=='disabled')
            d.preview();check('invalid numeric input names the visible field','Card cap must be a whole number' in d.status.get() and d.job is None)
            reset_options(d);d.variables['max_tokens'].set('1');d.preview();wait(d)
            check('header-too-small state has explicit recovery',d.result['status']=='budget_too_small' and 'Increase limits' in d.status.get() and str(d.copy_text_button.cget('state'))=='disabled')
            reset_options(d);select(d,ids[:17]);check('more than 16 does not enable preview',str(d.preview_button.cget('state'))=='disabled')
            d.preview();check('programmatic oversize selection still rejects','1–16' in d.status.get() and d.job is None)
            select(d,[]);check('empty selection never selects all',str(d.preview_button.cget('state'))=='disabled' and d.result is None)
            select(d,ids[:2]);d.preview();owned=d.job;d.cancel();pump()
            check('cancel closes owned worker and retains draft',owned.process.poll() is not None and owned.result['owned_resources_closed'] and d.result is None and len(d.tree.selection())==2)
            d.preview();owned=d.job;select(d,ids[:1])
            check('selection change cancels pending preview',d.job is None and owned.process.poll() is not None and d.result is None)
            with patch.object(dialog_module,'TranscriptJob',side_effect=RuntimeError('fixture launch failure')):d.preview()
            check('worker startup failure remains recoverable','fixture launch failure' in d.status.get() and str(d.preview_button.cget('state'))=='normal')
            d.preview();wait(d);saved=d.result;d.variables['max_chars'].set('5999');d.finish(saved)
            check('late response with changed limits discarded',d.result is None and 'late preview discarded' in d.status.get())
            reset_options(d)
            check('all preview/copy/cancel paths preserved files',files()==before)
            # Deliberate fixture-only external metadata edit proves a stale frozen view rejects.
            path=a.catalog_path('shared');catalog=json.loads(path.read_text());catalog['title']='Externally changed fixture';path.write_text(json.dumps(catalog),encoding='utf-8');after_edit=files()
            d.preview();wait(d)
            check('stale catalogue invalidates actionable preview',d.result is None and 'changed' in d.status.get() and str(d.copy_handles_button.cget('state'))=='disabled')
            check('stale rejection preserves external edit',files()==after_edit)
            browser.refresh();wait(browser);d.load_choices();d.preview();wait(d)
            check('explicit refresh recovers with new version',d.result and d.result['source']['version']==browser.version)
            browser.refresh(20);wait(browser);d.load_choices();pump()
            check('explicit page reload shows remaining candidates',len(d.rows)==2 and not d.tree.selection() and d.result is None and 'starting at 20' in d.choices_note.get())
            select(d,list(d.rows)[:1]);d.preview();wait(d)
            old_ids=d.tree.selection();old_version=d.version
            choose(b);other=browser.open_discovery();pump()
            check('different archive owns separate dialog',other is not d and other.path==b.catalog_path('shared') and d.winfo_exists())
            check('source mismatch clearly shown','different catalogue' in d.source_notice.get())
            d.load_choices();check('cross-source reload refuses without erasing draft',d.tree.selection()==old_ids and d.version==old_version and 'Return to this fixed catalogue' in d.status.get())
            d.preview();wait(d);check('old window still previews its fixed archive',d.result and d.result['source']['location']==str(a.catalog_path('shared')))
            check('switching sources preserves all bytes',files()==after_edit)
            for size in ('360x400','520x420','1100x800'):
                d.geometry(size);pump(.12);d.viewport.canvas.yview_moveto(0);pump()
                widths=dict(window=d.winfo_width(),viewport=d.viewport.canvas.winfo_width(),inner=d.viewport.inner.winfo_width())
                samples.append(dict(size=size,**widths))
                check(size+' viewport width bounded',widths['inner']<=widths['viewport']+3)
                d.viewport.canvas.yview_moveto(1);pump()
                region=d.viewport.canvas.cget('scrollregion');check(size+' scrolling available',bool(region))
                check(size+' text retains readable wrapping',str(d.detail.text.cget('wrap'))=='word')
            d.detail.mode.set('Readable');d.detail.render();d.detail.text.focus_set();pump()
            check('keyboard traversal leaves read-only text',d.detail._advance_focus(False)=='break')
            other.preview();closing=other.job;browser.destroy();pump()
            check('parent closure removes both inspectors',not d.winfo_exists() and not other.winfo_exists())
            check('parent closure stops pending child',closing.process.poll() is not None and closing.result['owned_resources_closed'])
            check('zero callback errors',not errors)
            check('original bytes preserved after workflow',files()==after_edit)
            proof['status']='passed' if all(row['passed'] for row in checks) else 'failed'
    except Exception as error:proof['error']=repr(error)
    finally:
        close();root.destroy()
        proof.update(checks=checks,callback_errors=errors,samples=samples,seconds=round(time.monotonic()-started,2),fixture=folder,fixture_removed=bool(folder and not Path(folder).exists()),
            jobs=[dict(pid=j.process.pid if j.process else None,started_at_epoch=j.started_at_epoch,exit_code=j.process.poll() if j.process else None,closed=bool(j.result and j.result.get('owned_resources_closed'))) for j in jobs])
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path);args=parser.parse_args();result=run()
    if args.output:args.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('checks','jobs','samples')},indent=2))
    print(json.dumps([c for c in result['checks'] if not c['passed']],indent=2))
    raise SystemExit(0 if result['status']=='passed' else 1)
