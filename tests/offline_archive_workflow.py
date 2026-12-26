"""Novice archive workflow using real local workers and transparent synthetic Tk windows."""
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import aurora_transcript_panel as archive_view
import aurora_transcript_navigation_panel as nav_view
import aurora_transcript_navigation_editor as editor_view
import aurora_transcript_storage_panel as storage_view
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_store import TranscriptStore
from aurora_transcript_navigation_store import NavigationStore


def run():
    checks = []; jobs = []; errors = []; samples = []; window = None; folder = None
    root = tk.Tk(); root.withdraw()
    root.report_callback_exception = lambda *args: errors.append(str(args))
    panel = ttk.Frame(root); panel.app = root
    proof = dict(status='failed', native_input_capture_calls=0, provider_calls=0, geometry_only=True)
    def check(name, value):
        checks.append(dict(name=name, passed=bool(value)))
    def pump(seconds=.03):
        end = time.monotonic()+seconds
        while time.monotonic()<end: root.update(); time.sleep(.005)
    def wait(dialog):
        end = time.monotonic()+15
        while dialog.job is not None and time.monotonic()<end: pump()
        assert dialog.job is None, 'owned GUI worker timeout'
        pump()
    def choose(dialog, identity):
        dialog.tree.selection_set(identity); dialog.select(); pump()
    def track(factory):
        def launch(*args, **kwargs):
            job = factory(*args, **kwargs); jobs.append(job); return job
        return launch
    def probe(dialog, body, controls):
        for geometry in ('360x400', '520x420', '1100x800'):
            dialog.geometry(geometry); pump(.25)
            check(dialog.title()+' '+geometry+' legible body height', body.winfo_ismapped() and body.winfo_height()>=100)
            for control in controls:
                view = dialog.viewport; view.reveal(control); pump()
                y = control.winfo_rooty()-view.canvas.winfo_rooty()
                check(dialog.title()+' '+geometry+' reachable '+control.winfo_class(),
                      -20<=y and y+control.winfo_height()<=view.canvas.winfo_height()+20 and
                      control.winfo_rootx()-view.inner.winfo_rootx()+control.winfo_width()<=view.inner.winfo_width()+1)
            samples.append(dict(window=dialog.title(),geometry=dialog.geometry(),body_height=body.winfo_height()))
    original_show = tk.Toplevel.deiconify
    def transparent_show(dialog):
        dialog.attributes('-alpha', 0); return original_show(dialog)
    started = time.monotonic()
    try:
        with ExitStack() as cleanup:
            folder = cleanup.enter_context(tempfile.TemporaryDirectory(prefix='.aurora-archive-workflow-',dir=ROOT))
            assert ROOT.resolve() in Path(folder).resolve().parents
            cleanup.enter_context(patch.object(tk.Toplevel, 'deiconify', transparent_show))
            for module in (archive_view, nav_view, editor_view, storage_view):
                cleanup.enter_context(patch.object(module, 'TranscriptJob', track(module.TranscriptJob)))
            def close_owned():
                if window is not None and window.winfo_exists(): window.destroy()
                for job in jobs:
                    if job.process is not None and job.process.poll() is None: job.cancel()
            cleanup.callback(close_owned)
            store = TranscriptStore(folder)
            for n in range(30): store.append('novice', 'test', dict(text='SYNTHETIC_WORKFLOW_BODY '+str(n)))
            archive = TranscriptArchive(store.root); seal = archive.seal('novice')
            sid = seal['segment']['handle']['segment_id']; archive.compress_segment('novice',sid,publish=True,minimum_savings_percent=0)
            original_bytes = {p.name:p.read_bytes() for p in archive.root.iterdir() if p.is_file()}
            window = archive_view.TranscriptBrowser(panel)
            window.load_catalog(archive.catalog_path('novice')); wait(window); choose(window,sid)
            window.read_button.invoke(); wait(window)
            check('explicit body read works', window.page and len(window.page['events'])==20)
            window.refresh_button.invoke(); wait(window)
            check('refresh preserves selected segment as metadata only', window.chosen() and window.chosen()['handle']['segment_id']==sid and window.page is None)
            window.tree.selection_remove(*window.tree.selection());window.select();pump();window.refresh();wait(window)
            check('explicitly cleared archive selection remains clear',window.chosen() is None)
            choose(window,sid)
            storage = window.open_storage(); check('storage opening performs no read', storage.job is None and storage.loaded is None)
            storage.load_button.invoke(); wait(storage); choose(storage,sid+'.jsonl')
            storage.verify_button.invoke(); wait(storage)
            check('separate storage verification gives evidence without body',storage.last_result['status']=='inspected' and not storage.last_result['event_bodies_returned'])
            probe(storage,storage.text,(storage.load_button,storage.verify_button,storage.detail.picker))

            nav = window.open_navigation(); nav.current_button.invoke(); wait(nav)
            check('empty chapters are explained as empty with next step', 'No chapters' in nav.status.get() and 'Edit navigation draft' in nav.status.get())
            d = nav.open_editor(); d.read_button.invoke(); wait(d)
            draft = dict(version=1,conversation_id='novice',chapters=[dict(chapter_id='first',title='First steps',ranges=[dict(segment_id=sid,start_seq=1,end_seq=8)])],collections=[])
            d.set_text(draft); pump(); text = d.contents(); d.preview_button.invoke(); wait(d)
            check('preview retains draft and does not publish', d.preview_result is not None and d.contents()==text and NavigationStore(archive).current('novice')['status']=='empty')
            probe(d,d.editor,(d.read_button,d.preview_button,d.publish_button,d.inspect_button,d.detail.picker))
            d.publish_button.invoke(); wait(d); edit_id = d.edit_id.get()
            check('publication returns exact receipt and leaves browser frozen',d.last_result['status']=='applied' and d.last_result['edit_id']==edit_id and not nav.rows)
            d.inspect_button.invoke(); wait(d)
            check('receipt inspection does not republish',d.last_result['status']=='applied' and d.edit_id.get()==edit_id and str(d.publish_button['state'])=='disabled')
            nav.current_button.invoke(); wait(nav); choose(nav,'first')
            check('explicit reload reveals published chapter',nav.chosen()['title']=='First steps')
            nav.current_button.invoke(); wait(nav)
            check('chapter reload preserves still-present selection',nav.chosen() and nav.chosen()['handle']['chapter_id']=='first')
            nav.tree.selection_remove(*nav.tree.selection());nav.select();pump();nav.load_current();wait(nav)
            check('explicitly cleared chapter selection remains clear',nav.chosen() is None)
            service=NavigationStore(archive); service._edit_path(edit_id,'receipt').unlink() # owned synthetic uncertain receipt
            d.inspect_button.invoke(); wait(d)
            check('missing receipt remains uncertain and draft preserved',d.last_result['status']=='uncertain' and d.contents()==text and str(d.publish_button['state'])=='disabled')
            nav.current_button.invoke(); wait(nav)
            check('browser shows uncertain publication without retry', 'UNCERTAIN' in nav.snapshot_label.get())
            probe(nav,nav.text,(nav.current_button,nav.edit_button,nav.copy_button,nav.detail.picker))

            path = archive.catalog_path('novice'); saved = path.read_bytes(); path.write_text('invalid synthetic catalogue')
            window.refresh_button.invoke(); wait(window)
            check('failed refresh invalidates old version and editable metadata',window.version is None and window.catalog_metadata is None and str(window.edit_button['state'])=='disabled')
            check('failed refresh explains explicit recovery', 'Refresh metadata' in window.status.get())
            check('failed refresh disables old-page navigation',str(window.previous_button['state'])=='disabled' and str(window.next_button['state'])=='disabled')
            path.write_bytes(saved); window.refresh_button.invoke(); wait(window); choose(window,sid)
            window.refresh(); window.cancel(); pump()
            check('cancelled catalogue refresh cannot enable old metadata edits',window.version is None and window.catalog_metadata is None and str(window.edit_button['state'])=='disabled')
            window.refresh(); wait(window); choose(window,sid)
            with patch.object(archive_view,'TranscriptJob',side_effect=OSError('synthetic worker unavailable')):
                window.refresh_button.invoke(); pump()
            check('archive worker launch error becomes recoverable feedback',not errors and window.job is None and window.version is None and 'synthetic worker unavailable' in window.status.get())
            errors_before = len(errors)
            with patch.object(nav_view,'TranscriptJob',side_effect=OSError('synthetic navigation worker unavailable')):
                nav.current_button.invoke(); pump()
            check('navigation worker launch error becomes recoverable feedback',len(errors)==errors_before and nav.job is None and nav.loaded is None and 'synthetic navigation worker unavailable' in nav.status.get())
            # Recovery is explicit; the open draft and its exact receipt ID are not rewritten.
            window.refresh(); wait(window); nav.load_current(); wait(nav)
            check('explicit reads recover without losing open draft',window.version and nav.loaded and d.contents()==text and d.edit_id.get()==edit_id)
            probe(window,window.text,(window.refresh_button,window.navigation_button,window.storage_button,window.edit_button))
            check('original catalogue journal exports and gzip preserved',all((archive.root/name).read_bytes()==raw for name,raw in original_bytes.items()))
            window.destroy(); window=None
        proof['status'] = 'passed' if all(c['passed'] for c in checks) and not errors else 'failed'
    except Exception as error:
        proof['exception'] = str(error)
    finally:
        if window is not None and window.winfo_exists(): window.destroy()
        for job in jobs:
            if job.process is not None and job.process.poll() is None: job.cancel()
        root.destroy()
        proof.update(check_count=len(checks),checks=checks,callback_errors=errors,samples=samples,duration_seconds=round(time.monotonic()-started,2),
            fixture_path=folder,fixture_removed=folder is not None and not Path(folder).exists(),
            jobs=[dict(pid=j.process.pid if j.process else None,started_at_epoch=j.started_at_epoch,
                       exit_code=j.process.poll() if j.process else None,closed=bool(j.result and j.result.get('owned_resources_closed'))) for j in jobs])
    return proof


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path);args=parser.parse_args()
    result=run()
    if args.output:args.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('jobs','checks','samples')},indent=2))
    print(json.dumps([c for c in result['checks'] if not c['passed']],indent=2))
    raise SystemExit(0 if result['status']=='passed' else 1)
