"""Synthetic GUI publication tests. No provider, desktop input or capture calls."""
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch
import uuid

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT))
from aurora_transcript_panel import TranscriptBrowser
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_navigation_store import NavigationStore
import aurora_transcript_navigation_editor as view


def check_navigation_editor(window,archive,sid,pump,until,check,probe=None):
    cid=window.path.name[8:-5];service=NavigationStore(archive);nav=window.open_navigation()
    draft=dict(version=1,conversation_id=cid,chapters=[dict(chapter_id='gui-chapter',title='GUI publication chapter',
        ranges=[dict(segment_id=sid,start_seq=1,end_seq=2)])],collections=[])
    calls=[];jobs=[];original=view.TranscriptJob
    def tracked(root,request,**kwargs):
        assert request['operation'] in {'navigation_current','navigation_publish_preview','navigation_publish','navigation_status'}
        calls.append(request.copy());job=original(root,request,**kwargs);jobs.append(job);return job
    def wait(dialog):until(lambda:dialog.job is None,'navigation draft worker')
    def fresh():
        old=nav.editor_dialog
        if old is not None and old.winfo_exists():old.destroy()
        return nav.open_editor()
    with patch.object(view,'TranscriptJob',tracked):
        d=fresh();check('opening editor performs no I/O',not calls and d.base is None)
        check('editor reused without losing draft',nav.open_editor() is d)
        d.set_text(draft);pump();original_text=d.contents();d.read_button.invoke();wait(d)
        check('read versions preserves draft',d.contents()==original_text and d.base is not None)
        check('source and navigation versions displayed',d.base['catalog_version'] in d.versions.get() and 'Navigation pointer:' in d.versions.get())
        with patch.object(view.messagebox,'askokcancel',return_value=False):d.use_button.invoke()
        check('declining current-draft replacement preserves edits',d.contents()==original_text)
        originals={p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()}
        d.preview_button.invoke();wait(d);p=d.preview_result
        check('preview shows complete normalized request',p is not None and p['request']['draft']['chapters'][0]['chapter_id']=='gui-chapter')
        check('preview preserves every archive file',originals=={p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()})
        d.detail.mode.set('Raw JSON');d.detail.render()
        check('raw preview matches exact result',json.loads(d.detail.text.get('1.0','end'))==d.last_result)
        d.detail.mode.set('Readable');d.detail.render()
        check('readable preview shows identities and scope',p['request_hash'] in d.detail.text.get('1.0','end') and 'not replaced or attached' in d.detail.text.get('1.0','end'))
        if probe:probe(d)
        d.editor.insert('end',' ');pump()
        check('editing invalidates preview',d.preview_result is None and str(d.publish_button['state'])=='disabled')
        d.editor.delete('1.0','end');d.editor.insert('1.0','{bad json');pump();n=len(calls);d.preview_button.invoke()
        check('invalid JSON preserves text without worker',len(calls)==n and d.contents()=='{bad json' and 'Draft rejected' in d.status.get())
        d.editor.delete('1.0','end');d.editor.insert('1.0','x'*(128*1024+1));pump();d.preview_button.invoke()
        check('oversize draft rejected before worker',len(calls)==n and '128 KiB' in d.status.get())
        d.set_text(draft);pump();d.preview_button.invoke();wait(d);p=d.preview_result
        n=len(calls);d.publish_button.invoke();edit_id=d.edit_id.get();d.publish();d.publish_button.invoke();wait(d)
        check('double publish dispatches one job',len(calls)==n+1 and d.last_result['status']=='applied')
        check('publication retains draft and disables replay',d.terminal and d.contents()==original_text and str(d.publish_button['state'])=='disabled')
        check('exact edit identity exposed',d.last_result['edit_id']==edit_id and len(edit_id)==32)
        for name,raw in originals.items():
            if not name.startswith('navigation-head-'):check('original preserved '+name,(archive.root/name).read_bytes()==raw)
        duplicate=service.publish(cid,p['request']['catalog_version'],p['request']['parent_version'],p['request']['draft'],edit_id=edit_id,preview_hash=p['request_hash'])
        check('shared duplicate protection intact',duplicate['duplicate'] and duplicate['status']=='applied')
        check('duplicate feedback readable','Duplicate request: True' in view.readable_publication(duplicate))
        d.inspect_button.invoke();wait(d)
        check('exact receipt inspection succeeds',d.last_result['status']=='applied' and d.last_result['edit_id']==edit_id)
        copied=[]
        with patch.object(d,'clipboard_clear',lambda:None),patch.object(d,'clipboard_append',copied.append):d.copy_button.invoke()
        check('copy retains complete unsaved draft',copied==[original_text])
        d=fresh();d.read_current();wait(d)
        with patch.object(view.messagebox,'askokcancel',return_value=True):d.use_current()
        pump();d.preview();wait(d)
        check('current draft supports no-op preview',d.preview_result is not None and not d.preview_result['changed'])
        current=service.current(cid);d.publish();wait(d)
        check('no-op GUI publication preserves pointer',d.last_result['status']=='unchanged' and service.current(cid)['navigation_version']==current['navigation_version'])
        d=fresh();d.set_text(draft);pump();d.read_current();wait(d);saved=d.contents()
        other=json.loads(saved);other['chapters'][0]['title']='External publisher'
        base=service.current(cid);p=service.preview(cid,base['catalog_version'],base['navigation_version'],other)
        service.publish(cid,base['catalog_version'],base['navigation_version'],other,edit_id=uuid.uuid4().hex,preview_hash=p['request_hash'])
        d.preview();wait(d)
        check('stale navigation rejected with draft preserved',d.preview_result is None and 'changed' in d.status.get() and d.contents()==saved)
        d.read_current();wait(d);check('explicit rebase preserves draft',d.contents()==saved)
        d.preview();wait(d);d.publish();wait(d);published=d.last_result
        check('fresh preview permits deliberate rebase',published['status']=='applied')
        service._edit_path(published['edit_id'],'receipt').unlink() # owned synthetic interrupted receipt only
        n=len(calls);d.inspect();wait(d)
        check('missing receipt remains uncertain despite current bytes',d.last_result['status']=='uncertain' and d.last_result['current_matches']=='after' and 'UNCERTAIN' in d.detail.text.get('1.0','end'))
        d.publish();d.preview();pump()
        check('uncertain outcome never auto-retries',len(calls)==n+1 and str(d.publish_button['state'])=='disabled')
        d=fresh();d.set_text(draft);pump();d.read_current();wait(d);d.preview();wait(d);saved=d.contents()
        catalog=archive.catalog(cid)['catalog'];catalog['description']='source advanced after GUI preview'
        archive.catalog_path(cid).write_text(json.dumps(catalog),encoding='utf-8')
        d.publish();wait(d)
        check('source race cannot report publication success',d.last_result['status']=='uncertain' and d.contents()==saved and 'not confirmed' in d.status.get())
        d.edit_id.set('not-an-id');d.inspect();wait(d)
        check('invalid edit inspection preserves draft',d.last_result['status']=='error' and d.contents()==saved)
        d=fresh();d.read_current();job=d.job;d.cancel();pump()
        check('read cancellation cleans owned worker',job.result['owned_resources_closed'] and job.process.poll() is not None and d.base is None)
        d.set_text(draft);pump();d.read_current();wait(d);d.preview();wait(d);d.publish();job=d.job;d.cancel();pump()
        check('publication cancellation is uncertain and terminal',d.last_result['status']=='uncertain' and d.terminal and d.contents()==saved)
        check('publication cancellation closes owned worker',job.result['owned_resources_closed'] and job.process.poll() is not None)
        d=fresh();d.read_current();job=d.job;nav.destroy()
        check('parent close destroys editor and worker',not d.winfo_exists() and job.result['owned_resources_closed'] and job.process.poll() is not None)
        check('every worker cleaned',all(j.result and j.result.get('owned_resources_closed') and (j.process is None or j.process.poll() is not None) for j in jobs))
    return dict(jobs=[dict(pid=j.process.pid if j.process else None,started_at_epoch=j.started_at_epoch,
                          exit_code=j.process.poll() if j.process else None,closed=j.result.get('owned_resources_closed')) for j in jobs],operations=len(calls))


def run():
    root=tk.Tk();root.withdraw();errors=[];root.report_callback_exception=lambda *args:errors.append(str(args))
    panel=ttk.Frame(root);panel.app=root;checks=[];samples=[];window=None
    def pump(seconds=.025):
        end=time.monotonic()+seconds
        while time.monotonic()<end:root.update();time.sleep(.005)
        assert not errors,errors
    def until(predicate,label):
        end=time.monotonic()+12
        while not predicate() and time.monotonic()<end:pump()
        assert predicate(),label
    def check(name,value):
        assert value,name
        checks.append(name)
    def probe(d):
        saved=d.contents();preview=d.preview_result
        for geometry in ('360x400','520x420','1100x800'):
            d.geometry(geometry);pump(.3)
            check(geometry+' editor readable height',d.editor.winfo_height()>=160)
            check(geometry+' evidence readable height',d.detail.text.winfo_height()>=160)
            for control in (d.read_button,d.use_button,d.copy_button,d.preview_button,d.publish_button,d.id_entry,d.inspect_button,d.detail.picker):
                check(geometry+' control fits',control.winfo_rootx()-d.viewport.inner.winfo_rootx()+control.winfo_width()<=d.viewport.inner.winfo_width()+1)
                d.viewport.reveal(control);pump()
                y=control.winfo_rooty()-d.viewport.canvas.winfo_rooty()
                check(geometry+' control reachable',-20<=y and y+control.winfo_height()<=d.viewport.canvas.winfo_height()+20)
            check(geometry+' preserves draft and preview',d.contents()==saved and d.preview_result==preview)
            samples.append(dict(geometry=d.geometry(),editor_height=d.editor.winfo_height(),evidence_height=d.detail.text.winfo_height()))
        check('editor supports keyboard traversal',bool(d.editor.bind('<Tab>')) and bool(d.editor.bind('<Shift-Tab>')))
    try:
        with tempfile.TemporaryDirectory(prefix='.aurora-navigation-editor-ui-',dir=ROOT) as folder:
            store=TranscriptStore(folder)
            for n in range(4):store.append('editor','test',dict(text='DO NOT READ BODY '+str(n)))
            archive=TranscriptArchive(store.root);sid=archive.seal('editor')['segment']['handle']['segment_id']
            window=TranscriptBrowser(panel);window.load_catalog(archive.catalog_path('editor'));until(lambda:window.job is None,'catalogue')
            try:resources=check_navigation_editor(window,archive,sid,pump,until,check,probe)
            finally:window.destroy();window=None
        return dict(status='passed',count=len(checks),checks=checks,samples=samples,resources=resources,
                    callback_errors=errors,fixture_path=folder,fixture_removed=not Path(folder).exists(),owned_windows_closed=True,
                    native_input_calls=0,provider_calls=0,geometry_only=True)
    finally:
        if window is not None and window.winfo_exists():window.destroy()
        root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
