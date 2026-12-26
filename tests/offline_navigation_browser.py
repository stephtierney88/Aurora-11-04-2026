"""Guarded synthetic navigation UI, geometry and lifecycle qualification."""
import json
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aurora_transcript_panel import TranscriptBrowser
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_store import TranscriptStore
from offline_panel_smoke import check_navigation_browser


def run():
    root=tk.Tk();root.withdraw();errors=[];root.report_callback_exception=lambda *args:errors.append(str(args))
    panel=ttk.Frame(root);panel.app=root;checks=[];samples=[];window=None
    def pump(seconds=.02):
        end=time.monotonic()+seconds
        while time.monotonic()<end:root.update();time.sleep(.005)
        assert not errors,errors
    def until(predicate,label):
        deadline=time.monotonic()+12
        while not predicate() and time.monotonic()<deadline:pump()
        assert predicate(),label
    def check(name,value):
        assert value,name
        checks.append(name)
    def probe(dialog):
        frozen=dialog.chosen();text=dialog.text.get('1.0','end')
        for size in ('360x400','520x420','1100x800'):
            dialog.geometry(size);pump(.35);viewport=dialog.viewport
            check(size+' details remain mapped/readable',dialog.text.winfo_ismapped() and dialog.text.winfo_height()>=160)
            check(size+' chapter table retains height',dialog.tree.winfo_ismapped() and dialog.tree.winfo_height()>=100)
            for widget in (dialog.current_button,dialog.revision_entry,dialog.revision_button,dialog.search_button,
                           dialog.next_button,dialog.backlinks_button,dialog.detail.picker):
                check(size+' control fits content',widget.winfo_rootx()-viewport.inner.winfo_rootx()+widget.winfo_width()<=viewport.inner.winfo_width()+1)
                viewport.reveal(widget);pump(.02)
                y=widget.winfo_rooty()-viewport.canvas.winfo_rooty()
                check(size+' control is scroll reachable',-20<=y and y+widget.winfo_height()<=viewport.canvas.winfo_height()+20)
            check(size+' resize keeps selection/text',dialog.chosen()==frozen and dialog.text.get('1.0','end')==text)
            samples.append(dict(geometry=dialog.geometry(),text_height=dialog.text.winfo_height(),table_height=dialog.tree.winfo_height(),
                                viewport_height=viewport.canvas.winfo_height(),content_height=viewport.inner.winfo_height()))
    try:
        with ExitStack() as cleanup:
            folder=cleanup.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-navigation-ui-',dir=ROOT))
            cleanup.callback(lambda:window.destroy() if window is not None and window.winfo_exists() else None)
            store=TranscriptStore(folder)
            for n in range(4):store.append('browser','test',dict(text='BODY_SENTINEL_MUST_NOT_BE_LOADED '+str(n)))
            archive=TranscriptArchive(store.root);sealed=archive.seal('browser');sid=sealed['segment']['handle']['segment_id']
            window=TranscriptBrowser(panel);window.load_catalog(archive.catalog_path('browser'));until(lambda:window.job is None,'catalogue')
            check_navigation_browser(window,archive,sid,pump,until,check,probe=probe)
            child=window.open_navigation();child.load_current();job=child.job
            window.destroy();window=None
            check('parent close cancels owned navigation worker',job.result['owned_resources_closed'] and job.process.poll() is not None)
            check('parent close destroys navigation inspector',not child.winfo_exists())
        return dict(status='passed',checks=checks,count=len(checks),samples=samples,callback_errors=errors,
                    fixture_path=folder,fixture_removed=not Path(folder).exists(),native_input_calls=0,provider_calls=0,
                    geometry_only=True,owned_windows_closed=True)
    finally:
        if window is not None and window.winfo_exists():window.destroy()
        root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
