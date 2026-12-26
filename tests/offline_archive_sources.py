"""Guarded two-source archive dialog lifecycle; synthetic data, no native input."""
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

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import aurora_transcript_panel as browser_module
import aurora_transcript_metadata_panel as metadata_module
import aurora_transcript_reference_panel as reference_module
import aurora_transcript_navigation_panel as navigation_module
import aurora_transcript_navigation_editor as editor_module
import aurora_transcript_storage_panel as storage_module
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive


def run():
    root=tk.Tk();root.withdraw();panel=ttk.Frame(root);panel.app=root
    checks=[];jobs=[];windows=[];errors=[];samples=[];folder=None;browser=None
    proof=dict(status='failed',native_input_capture_calls=0,provider_calls=0,geometry_only=True)
    root.report_callback_exception=lambda *args:errors.append(str(args))
    def check(name,value):checks.append(dict(name=name,passed=bool(value)))
    def pump(seconds=.03):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:root.update();time.sleep(.005)
    def wait(d):
        deadline=time.monotonic()+15
        while d.job is not None and time.monotonic()<deadline:pump()
        assert d.job is None,'owned worker timeout'
        pump()
    def tracked(factory):
        def launch(*a,**kw):
            job=factory(*a,**kw);jobs.append(job);return job
        return launch
    def choose(archive,sid):
        browser.load_catalog(archive.catalog_path('shared'));wait(browser)
        browser.tree.selection_set(sid);browser.select();pump()
    def open_all():
        m=browser.edit_metadata();r=browser.reference_range();n=browser.open_navigation();s=browser.open_storage();e=n.open_editor()
        result=dict(metadata=m,reference=r,navigation=n,storage=s,editor=e)
        windows.extend(result.values());return result
    def set_editor(d,text):d.editor.delete('1.0','end');d.editor.insert('1.0',text);pump()
    def fingerprint(archive):return {p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()}
    original_show=tk.Toplevel.deiconify
    def transparent(d):d.attributes('-alpha',0);return original_show(d)
    def close_owned():
        if browser is not None and browser.winfo_exists():browser.destroy()
        for d in windows:
            if d.winfo_exists():d.destroy()
        for job in jobs:
            if job.process is not None and job.process.poll() is None:job.cancel()
    started=time.monotonic()
    try:
        with ExitStack() as stack:
            folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-archive-sources-',dir=ROOT))
            assert ROOT.resolve() in Path(folder).resolve().parents
            stack.enter_context(patch.object(tk.Toplevel,'deiconify',transparent))
            for module in (browser_module,metadata_module,reference_module,navigation_module,editor_module,storage_module):
                stack.enter_context(patch.object(module,'TranscriptJob',tracked(module.TranscriptJob)))
            stack.callback(close_owned)
            archives=[]
            for name in ('source-a','source-b'):
                store=TranscriptStore(Path(folder)/name)
                for i in range(4):store.append('shared','test',dict(text=name+' SYNTHETIC '+str(i)))
                archive=TranscriptArchive(store.root);sealed=archive.seal('shared');archives.append((archive,sealed['segment']['handle']['segment_id']))
            (a,asid),(b,bsid)=archives;before_a=fingerprint(a);before_b=fingerprint(b)
            browser=browser_module.TranscriptBrowser(panel);choose(a,asid);first=open_all()
            metadata_text='{"title":"Unsaved source A"}'
            set_editor(first['metadata'],metadata_text);first['reference'].description.set('Reference source A draft')
            first['editor'].set_text(dict(version=1,conversation_id='shared',chapters=[],collections=[]));pump()
            nav_text=first['editor'].contents()
            first['editor'].read_current();wait(first['editor'])
            first['editor'].preview();wait(first['editor']);preview=first['editor'].preview_result
            check('A preview is nonmutating and available',preview is not None and fingerprint(a)==before_a)
            first['storage'].refresh() # source A worker may finish after main browser selects B
            choose(b,bsid);second=open_all();wait(first['storage']) if first['storage'].winfo_exists() else None
            for kind in first:
                check(kind+' source A remains open',first[kind].winfo_exists())
                check(kind+' source B is a separate correctly bound window',second[kind] is not first[kind] and second[kind].path==b.catalog_path('shared'))
            intact=all(d.winfo_exists() for d in first.values()) and all(first[k] is not second[k] for k in first)
            if intact:
                check('drafts and preview survive switching',first['metadata'].contents()==metadata_text and
                      first['reference'].description.get()=='Reference source A draft' and first['editor'].contents()==nav_text and first['editor'].preview_result==preview)
                for kind,d in first.items():
                    notice=getattr(d,'source_notice',None)
                    check(kind+' source notice shows exact path and mismatch',notice is not None and str(a.catalog_path('shared')) in notice.get() and 'different catalogue' in notice.get())
                # Preview from the old source must still read A, without mutating the main B page.
                b_version=browser.version;b_status=browser.status.get()
                first['metadata'].preview();wait(first['metadata'])
                check('old metadata preview uses its original source',first['metadata'].preview_result['after']['title']=='Unsaved source A' and fingerprint(b)==before_b)
                first['reference'].preview();wait(first['reference']);ref_plan=first['reference'].preview_result
                check('old reference preview retains its segment',ref_plan is not None and first['reference'].row['handle']['segment_id']==asid)
                first['reference'].publish();first['reference'].cancel();pump()
                check('old-source publication cancel cannot overwrite main B feedback',browser.version==b_version and browser.status.get()==b_status)
                check('cancellation preserves original reference draft',first['reference'].description.get()=='Reference source A draft')
                check('B bytes unchanged by A operations',fingerprint(b)==before_b)
                first['metadata'].apply();wait(first['metadata'])
                check('old-source metadata write changes only A',first['metadata'].last_result['status']=='applied' and
                      a.catalog('shared')['catalog']['segments'][0]['title']=='Unsaved source A' and fingerprint(b)==before_b)
                check('A metadata completion cannot invalidate B page or feedback',browser.version==b_version and browser.status.get()==b_status)
                receipt_id=first['metadata'].edit_id.get();first['metadata'].inspect();wait(first['metadata'])
                check('old-source exact receipt remains inspectable',first['metadata'].last_result['status']=='applied' and first['metadata'].edit_id.get()==receipt_id)
                choose(a,asid)
                check('returning to A reuses exact metadata draft',browser.edit_metadata() is first['metadata'] and first['metadata'].contents()==metadata_text)
                check('returning to A reuses reference and nested navigation draft',browser.reference_range() is first['reference'] and browser.open_navigation().open_editor() is first['editor'])
                check('returning to A reuses existing storage view',browser.open_storage() is first['storage'])
                check('A notice updates after return','Matches main archive selection' in first['editor'].source_notice.get())
                # Cancelling a background read preserves another archive's loaded page and drafts.
                choose(b,bsid);b_version=browser.version;first['editor'].read_current();first['editor'].cancel();pump()
                check('old navigation cancellation preserves B and A draft',browser.version==b_version and first['editor'].contents()==nav_text)
                first['storage'].refresh();storage_job=first['storage'].job;first['storage'].destroy();pump()
                check('closing old storage ends only its worker',storage_job.process.poll() is not None and all(second[k].winfo_exists() for k in second))
                choose(a,asid);reopened=browser.open_storage();windows.append(reopened)
                check('explicit reopening creates fresh reader without scan',reopened is not first['storage'] and reopened.loaded is None and reopened.job is None)
                for geometry in ('360x400','520x420','1100x800'):
                    d=first['editor'];d.geometry(geometry);pump(.25);d.viewport.reveal(d.preview_button);pump()
                    y=d.preview_button.winfo_rooty()-d.viewport.canvas.winfo_rooty()
                    check(geometry+' source label wraps and action remains reachable',d.source_notice_label.winfo_width()<=d.winfo_width() and d.editor.winfo_height()>=100 and -20<=y and y+d.preview_button.winfo_height()<=d.viewport.canvas.winfo_height()+20)
                    samples.append(dict(geometry=d.geometry(),notice_height=d.source_notice_label.winfo_height(),viewport_height=d.viewport.canvas.winfo_height()))
                check('original A journal and export bytes preserved',all((a.root/name).read_bytes()==raw for name,raw in before_a.items() if name!='catalog-shared.json'))
                # Close the parent while both sources own background readers.
                first['navigation'].load_current();second['navigation'].load_current();reopened.refresh()
                browser.destroy();browser=None;pump()
                check('parent close destroys every source and nested editor',all(not d.winfo_exists() for d in windows))
            close_owned()
            check('all owned workers closed',all(j.result and j.result.get('owned_resources_closed') and (j.process is None or j.process.poll() is not None) for j in jobs))
            check('no Tk callback errors',not errors)
        proof['status']='passed' if all(c['passed'] for c in checks) else 'failed'
    except Exception as error:proof['exception']=str(error)
    finally:
        close_owned();root.destroy()
        proof.update(check_count=len(checks),checks=checks,callback_errors=errors,samples=samples,duration_seconds=round(time.monotonic()-started,2),fixture_path=folder,
            fixture_removed=folder is not None and not Path(folder).exists(),
            jobs=[dict(pid=j.process.pid if j.process else None,started_at_epoch=j.started_at_epoch,exit_code=j.process.poll() if j.process else None,closed=bool(j.result and j.result.get('owned_resources_closed'))) for j in jobs])
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path);args=parser.parse_args();result=run()
    if args.output:args.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('checks','jobs','samples')},indent=2))
    print(json.dumps([c for c in result['checks'] if not c['passed']],indent=2))
    raise SystemExit(0 if result['status']=='passed' else 1)
