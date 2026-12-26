"""Bounded synthetic Tk geometry/focus checks; no injected input or provider/runtime."""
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
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive


def run():
    root=tk.Tk();root.withdraw();errors=[];root.report_callback_exception=lambda *args:errors.append(str(args))
    panel=ttk.Frame(root);panel.app=root
    checks=[];samples=[];window=None
    def pump(seconds=.16):
        end=time.monotonic()+seconds
        while time.monotonic()<end:root.update();time.sleep(.005)
        assert not errors,errors
    def until(predicate):
        deadline=time.monotonic()+12
        while not predicate() and time.monotonic()<deadline:pump(.02)
        assert predicate(),'owned archive worker timeout'
    def check(name,value):
        assert value,name
        checks.append(name)
    def probe(dialog,body,controls):
        for size in ('360x400','520x420','1100x800'):
            dialog.geometry(size);pump(.4)
            view=dialog.viewport;view.reveal_top();pump(.04)
            check(f'{dialog.title()} {size} content mapped ({body.winfo_ismapped()}, {body.winfo_height()})',body.winfo_ismapped() and body.winfo_height()>=100)
            for control in controls:
                check(f'{dialog.title()} {size} control fits content width',
                      control.winfo_rootx()-view.inner.winfo_rootx()+control.winfo_width()<=view.inner.winfo_width()+1)
                view.reveal(control);pump(.02)
                y=control.winfo_rooty()-view.canvas.winfo_rooty()
                check(f'{dialog.title()} {size} focused control reachable',-20<=y and y+control.winfo_height()<=view.canvas.winfo_height()+20)
            samples.append(dict(dialog=dialog.title(),geometry=dialog.geometry(),body_height=body.winfo_height(),
                                content_height=view.inner.winfo_height(),viewport_height=view.canvas.winfo_height()))
    try:
        with ExitStack() as cleanup:
            folder=cleanup.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-archive-layout-',dir=ROOT))
            # Stop the owning dialog/worker before deleting its archive on failures.
            cleanup.callback(lambda:window.destroy() if window is not None and window.winfo_exists() else None)
            store=TranscriptStore(folder);store.append('layout','test',{'text':'SYNTHETIC_ARCHIVE_LAYOUT'})
            archive=TranscriptArchive(store.root);sealed=archive.seal('layout')
            window=TranscriptBrowser(panel);window.load_catalog(sealed['catalog_path']);until(lambda:window.job is None)
            sid=next(iter(window.rows));window.tree.selection_set(sid);window.select();pump(.03);window.read();until(lambda:window.job is None)
            probe(window,window.text,[window.choose_button,window.read_button,window.detail_view.picker])
            check('browser resize preserves verified body','SYNTHETIC_ARCHIVE_LAYOUT' in window.text.get('1.0','end'))
            window.detail_view.mode.set('Raw JSON');window.detail_view.render()
            check('raw evidence survives resizing',json.loads(window.text.get('1.0','end'))==window.page)
            check('readonly body Tab traversal is explicitly bound',bool(window.text.bind('<Tab>')) and bool(window.text.bind('<Shift-Tab>')))
            dialog=window.reference_range();dialog.preview();until(lambda:dialog.job is None)
            probe(dialog,dialog.text,[dialog.inputs[0],dialog.preview_button,dialog.publish_button,dialog.inspect_button,dialog.adopt_button,dialog.detail_view.picker])
            check('reference resize preserves preview identity',dialog.preview_result is not None and dialog.request()==dialog.preview_request)
            dialog.destroy()
            metadata=window.edit_metadata();probe(metadata,metadata.evidence,[metadata.picker,metadata.preview_button,metadata.apply_button,metadata.inspect_button])
            check('metadata edit draft remains available',bool(json.loads(metadata.contents())))
            metadata.destroy();window.destroy();window=None
        result=dict(status='passed',checks=checks,count=len(checks),samples=samples,callback_errors=errors,
                    native_input_calls=0,real_api_calls=0,geometry_only=True,fixture_path=folder,fixture_removed=not Path(folder).exists())
        return result
    finally:
        if window is not None and window.winfo_exists():window.destroy()
        root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
