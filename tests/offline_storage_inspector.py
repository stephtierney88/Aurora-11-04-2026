"""Guarded synthetic storage inspector workflow, geometry and owned worker cleanup."""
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
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_store import TranscriptStore
from aurora_transcript_panel import TranscriptBrowser
from aurora_transcript_navigation_store import NavigationStore
import aurora_transcript_storage_panel as view


def check_storage_inspector(window,archive,sid,pump,until,check,probe=None):
    cid=window.path.name[8:-5]
    for n in range(55):(archive.root/f'opaque-{n:03}.txt').write_text('UNREAD_CONTENT')
    staging='.'+'a'*32+'.pending';(archive.root/staging).write_text('UNREAD_STAGING')
    unlisted='segment-'+'f'*48+'.jsonl';(archive.root/unlisted).write_text('UNREAD_UNLISTED_EXPORT')
    (archive.root/'catalog-foreign.json').write_text('invalid foreign content')
    archive.compress_segment(cid,sid,publish=True,minimum_savings_percent=0)
    (archive.root/(sid+'.jsonl.gz')).unlink() # owned synthetic missing representation
    service=NavigationStore(archive);base=service.current(cid)
    draft=dict(version=1,conversation_id=cid,chapters=[dict(chapter_id='storage-ui',title='Storage UI fixture',
        ranges=[dict(segment_id=sid,start_seq=1,end_seq=2)])],collections=[])
    plan=service.preview(cid,base['catalog_version'],base['navigation_version'],draft)
    published=service.publish(cid,base['catalog_version'],base['navigation_version'],draft,edit_id=uuid.uuid4().hex,preview_hash=plan['request_hash'])
    receipt=service._edit_path(published['edit_id'],'receipt');receipt.unlink() # exact owned missing-receipt case
    intent=service._edit_path(published['edit_id'],'intent').name
    baseline={p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()}
    calls=[];jobs=[];original=view.TranscriptJob
    def tracked(root,request,**kw):
        assert request['operation'] in ('storage_inventory','storage_inspect'),'GUI attempted mutation or body-view operation'
        calls.append(dict(request));job=original(root,request,**kw);jobs.append(job);return job
    def wait(dialog):until(lambda:dialog.job is None,'storage worker')
    def choose(dialog,name):dialog.tree.selection_set(name);dialog.select();pump()
    def family(dialog,key):dialog.family.set(view.FAMILY_LABELS[key]);dialog.apply_filters();wait(dialog)
    with patch.object(view,'TranscriptJob',tracked):
        d=window.open_storage();check('storage opens with no automatic scan',d.job is None and d.loaded is None and not calls)
        check('storage window reused for same path',window.open_storage() is d)
        d.load_button.invoke();wait(d)
        check('inventory loads bounded page and versions',len(d.rows)==25 and d.loaded['inventory_version'] and d.next_offset==25)
        n=len(calls);d.family.set(view.FAMILY_LABELS['unrecognized']);pump()
        check('filter edits do not silently read or mispage',len(calls)==n and 'Filters changed' in d.snapshot.get() and str(d.next_button['state'])=='disabled')
        d.filter_button.invoke();wait(d)
        check('applied filter matches visible label',len(d.rows)==25 and 'Other entries' in d.snapshot.get() and d.last_result['total']==55)
        d.next_button.invoke();wait(d);check('next inventory page',d.offset==25 and len(d.rows)==25)
        d.next_button.invoke();wait(d);check('last inventory page bounded',d.offset==50 and len(d.rows)==5 and d.next_offset is None)
        d.previous_button.invoke();wait(d);check('previous inventory page',d.offset==25 and len(d.rows)==25)
        choose(d,'opaque-025.txt');n=len(calls)
        check('unknown selection is metadata only',len(calls)==n and str(d.verify_button['state'])=='disabled' and 'not verified' in d.text.get('1.0','end'))
        d.attention.set(True);pump();check('attention toggle is draft until applied',len(calls)==n)
        d.apply_filters();wait(d);check('empty filter clears stale row and controls',not d.rows and d.chosen() is None and str(d.copy_button['state'])=='disabled')
        d.attention.set(False);family(d,'staging');choose(d,staging)
        check('staging explains unknown ownership without verify action','Owner, target' in d.text.get('1.0','end') and str(d.verify_button['state'])=='disabled')
        family(d,'catalogue');choose(d,'catalog-foreign.json')
        check('foreign catalogue cannot be verified from wrong context',str(d.verify_button['state'])=='disabled' and 'own catalogue' in d.selection_note.get())
        family(d,'segment_gzip');choose(d,sid+'.jsonl.gz')
        check('missing declared file is not verifiable',str(d.verify_button['state'])=='disabled' and 'Declared file missing' in d.text.get('1.0','end'))
        family(d,'segment_plain');choose(d,sid+'.jsonl');n=len(calls)
        d.tree.event_generate('<Return>');pump()
        check('row selection and Enter do not read event bytes',len(calls)==n and 'authority' not in d.detail.value)
        check('registered plain file has explicit verifier',str(d.verify_button['state'])=='normal')
        copied=[]
        with patch.object(d,'clipboard_clear',lambda:None),patch.object(d,'clipboard_append',copied.append):d.copy_button.invoke()
        handle=json.loads(copied[0]);check('copy includes exact path filename and versions',handle['entry_name']==sid+'.jsonl' and handle['catalog_file']==str(window.path) and handle['inventory_version']==d.loaded['inventory_version'])
        d.verify_button.invoke();wait(d)
        check('explicit verification returns scope without events',d.last_result['status']=='inspected' and d.last_result['event_bodies_read'] and not d.last_result['event_bodies_returned'] and 'Local event bytes read: yes' in d.text.get('1.0','end'))
        check('event text absent from GUI','BODY_SENTINEL' not in d.text.get('1.0','end'))
        verified=d.detail.value;d.select();pump();check('reselect same row retains verified evidence',d.detail.value==verified)
        d.detail.mode.set('Raw JSON');d.detail.render();check('raw mode retains full response',json.loads(d.text.get('1.0','end'))==d.last_result)
        d.detail.mode.set('Readable');d.detail.render()
        if probe:probe(d)
        d.verify();choose(d,unlisted);wait(d)
        check('late verification cannot populate another row','late verification result discarded' in d.status.get() and d.detail.value['entry']['name']==unlisted and 'authority' not in d.detail.value)
        check('unlisted export cannot be verified or implicitly read',str(d.verify_button['state'])=='disabled' and 'UNREAD_UNLISTED_EXPORT' not in d.text.get('1.0','end'))
        family(d,'navigation_edit');choose(d,intent);d.verify();wait(d)
        check('uncertainty visible despite successful inspection',d.last_result['status']=='inspected' and d.last_result['publication_status']=='uncertain' and 'UNCERTAIN' in d.status.get() and 'UNCERTAIN' in d.text.get('1.0','end'))
        check('GUI reads preserved every archive byte',baseline=={p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()})
        d.family.set(view.FAMILY_LABELS['unrecognized']);d.apply_filters();wait(d)
        (archive.root/'opaque-new.txt').write_text('external inventory change')
        d.next_button.invoke();wait(d)
        check('stale page clears actionable rows',d.loaded is None and not d.rows and str(d.verify_button['state'])=='disabled' and 'changed' in d.status.get())
        check('stale failure keeps filter draft',d.family.get()==view.FAMILY_LABELS['unrecognized'])
        d.refresh();wait(d);check('explicit refresh adopts new inventory',d.last_result['total']==56)
        family(d,'segment_plain');choose(d,sid+'.jsonl');d.refresh();wait(d)
        check('refresh restores present selection as unverified metadata',d.chosen()['name']==sid+'.jsonl' and 'authority' not in d.detail.value)
        path=archive.root/(sid+'.jsonl');saved=path.read_bytes();path.write_bytes(saved+b'bad trailing bytes')
        d.refresh();wait(d);choose(d,sid+'.jsonl');d.verify();wait(d)
        check('corrupt selected bytes do not remain verified',d.last_result['status']=='error' and d.loaded is None and not d.rows and str(d.copy_button['state'])=='disabled')
        path.write_bytes(saved) # owned fixture only
        d.refresh();job=d.job;d.cancel();pump();check('cancel closes owned inventory worker',job.result['owned_resources_closed'] and job.process.poll() is not None and d.loaded is None)
        d.refresh();wait(d);choose(d,sid+'.jsonl');d.verify();job=d.job;d.destroy()
        check('close cancels owned verification worker',job.result['owned_resources_closed'] and job.process.poll() is not None)
        reopened=window.open_storage();check('reopen performs no automatic read',reopened.job is None and reopened.loaded is None)
        old_path=window.path;window.path=old_path.with_name('catalog-other-path.json');switched=window.open_storage()
        check('catalogue switch preserves frozen-path inspector',switched is not reopened and reopened.winfo_exists() and switched.path==window.path and switched.job is None)
        window.path=old_path;switched.destroy()
        check('returning to catalogue reuses its prior storage window',window.open_storage() is reopened)
        check('all GUI storage workers closed',all(job.result and job.result.get('owned_resources_closed') and (job.process is None or job.process.poll() is not None) for job in jobs))
    return dict(jobs=[dict(pid=j.process.pid if j.process else None,started_at_epoch=j.started_at_epoch,exit_code=j.process.poll() if j.process else None,closed=j.result.get('owned_resources_closed')) for j in jobs],operations=len(calls))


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
        selected=d.chosen();shown=d.detail.value;text=d.text.get('1.0','end')
        for geometry in ('360x400','520x420','1100x800'):
            d.geometry(geometry);pump(.3)
            check(geometry+' table readable height',d.tree.winfo_height()>=130)
            check(geometry+' evidence readable height',d.text.winfo_height()>=160)
            for widget in (d.load_button,d.family_picker,d.attention_toggle,d.filter_button,d.previous_button,d.verify_button,d.copy_button,d.detail.picker):
                check(geometry+' control fits',widget.winfo_rootx()-d.viewport.inner.winfo_rootx()+widget.winfo_width()<=d.viewport.inner.winfo_width()+1)
                d.viewport.reveal(widget);pump();y=widget.winfo_rooty()-d.viewport.canvas.winfo_rooty()
                check(geometry+' control reachable',-20<=y and y+widget.winfo_height()<=d.viewport.canvas.winfo_height()+20)
            check(geometry+' resize preserves selected evidence',d.chosen()==selected and d.detail.value==shown and d.text.get('1.0','end')==text)
            samples.append(dict(geometry=d.geometry(),table_height=d.tree.winfo_height(),text_height=d.text.winfo_height()))
        check('detail supports keyboard traversal',bool(d.text.bind('<Tab>')) and bool(d.text.bind('<Shift-Tab>')))
    try:
        with tempfile.TemporaryDirectory(prefix='.aurora-storage-ui-',dir=ROOT) as folder:
            store=TranscriptStore(folder)
            for n in range(4):store.append('storage','test',dict(text='BODY_SENTINEL '+str(n)))
            archive=TranscriptArchive(store.root);sid=archive.seal('storage',1,2)['segment']['handle']['segment_id'];archive.seal('storage',3,4)
            window=TranscriptBrowser(panel);window.load_catalog(archive.catalog_path('storage'));until(lambda:window.job is None,'catalogue')
            try:
                resources=check_storage_inspector(window,archive,sid,pump,until,check,probe)
                child=window.open_storage();child.refresh();job=child.job;window.destroy();window=None
                check('parent close destroys inspector and worker',not child.winfo_exists() and job.result['owned_resources_closed'] and job.process.poll() is not None)
            finally:
                if window is not None:window.destroy();window=None
        return dict(status='passed',count=len(checks),checks=checks,samples=samples,resources=resources,callback_errors=errors,
                    fixture_path=folder,fixture_removed=not Path(folder).exists(),owned_windows_closed=True,native_input_calls=0,provider_calls=0,geometry_only=True)
    finally:
        if window is not None and window.winfo_exists():window.destroy()
        root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
