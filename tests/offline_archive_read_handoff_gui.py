"""Hidden full-panel archive read/reference/adoption/attachment workflow."""
import tkinter as tk
from unittest.mock import patch
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive


def check_handoff(app,work,pump,until,snapshot,command):
    checks=[];windows=[];summary=app.switchboard.summary_panel
    def check(name,condition):
        assert condition,name
        checks.append(name)
    def wait_job(w,label):until(lambda:w.job is None,label)
    def wait_receipt(w,label):until(lambda:w.pending is None,label)
    show=tk.Toplevel.deiconify
    def hidden(window):window.attributes('-alpha',0);return show(window)
    with patch.object(tk.Toplevel,'deiconify',hidden):
        try:
            command('SET_TIME_LOGGING(on)');until(lambda:snapshot()['modes']['time_logging'],'raw UI toggle')
            check('raw UI command updates actual runtime state',snapshot()['modes']['time_logging'])
            command('SET_TIME_LOGGING(off)')
            journal=TranscriptStore(work/'archive-read156')
            for n in range(1,6):journal.append('fixture','observation',dict(text=f'ARCHIVE_GUI_EVENT_{n}_地図'))
            archive=TranscriptArchive(journal.root);archive.seal('fixture')
            originals={p:p.read_bytes() for p in archive.root.iterdir() if p.is_file()}
            browser=summary.transcript_dialog();windows.append(browser)
            browser.load_catalog(archive.catalog_path('fixture'));wait_job(browser,'archive metadata')
            sid=next(iter(browser.rows));browser.tree.selection_set(sid);browser.select()
            nav=browser.open_discovery();reader=nav.open_read()
            check('reference handoff disabled until verified read',str(reader.reference_button['state'])=='disabled')
            reader.variables['start'].set('2');reader.variables['end'].set('3');reader.read();wait_job(reader,'selected events')
            check('exact event read enables reference draft',reader.result is not None and str(reader.reference_button['state'])=='normal')
            evidence=reader.result['content_sha256'];ref=reader.prepare_reference()
            check('handoff opens without publication',ref is not None and ref.job is None and ref.preview_result is None and not list(archive.root.glob('transcript-reference-*')))
            check('same read reuses exact draft',reader.prepare_reference() is ref)
            check('read range and representation frozen with labels editable',all(str(w['state'])=='disabled' for w in ref.inputs[:2]) and str(ref.picker['state'])=='disabled' and str(ref.inputs[2]['state'])=='normal')
            reader.variables['start'].set('1')
            check('reader changes do not alter reference draft',ref.start.get()=='2' and ref.request()['read_evidence']['content_sha256']==evidence)
            ref.preview();wait_job(ref,'reference preview')
            check('preview retains exact content and read provenance',ref.preview_result is not None and ref.preview_result['payload']['read_evidence']['content_sha256']==evidence and [e['seq'] for e in ref.preview_result['payload']['events']]==[2,3])
            check('reference preview does not publish',not list(archive.root.glob('transcript-reference-*')))
            ref.label.set('Read handoff156')
            check('label edits invalidate preview',ref.preview_result is None and str(ref.publish_button['state'])=='disabled')
            ref.preview();wait_job(ref,'edited reference preview');ref.publish();worker=ref.job;ref.publish()
            check('double publication does not start another worker',ref.job is worker)
            wait_job(ref,'reference publication')
            check('published reference remains unincluded',ref.last_result['status']=='published' and not SummaryWorkspace(work/'aurora_context').attachments())
            ref.adopt();adopt=summary.archive_adoption_window;windows.append(adopt)
            check('adoption opens without submitting',adopt.pending is None and adopt.preview_result is None and str(adopt.attach_button['state'])=='disabled')
            adopt.preview();wait_receipt(adopt,'adoption preview');adopt.apply();wait_receipt(adopt,'adoption apply')
            check('registered receipt enables separate attachment',adopt.last_result['success'] and adopt.last_result['archive_adoption']['status']=='registered' and str(adopt.attach_button['state'])=='normal')
            source_id=adopt.source_id.get();until(lambda:any(r['id']==source_id for r in snapshot()['context_workspace']['records']),'workspace registration')
            app.refresh_now();summary.update_state();adopt.attach();attachment=summary.attachment_window;windows.append(attachment)
            check('attachment handoff selects exact adopted source without apply',attachment.selected_source_id()==source_id and attachment.pending is None and not SummaryWorkspace(work/'aurora_context').attachments())
            attachment.mode.set('full');attachment.destination.set('pinned');attachment.preview();pending=attachment.pending
            adopt.attach();check('pending attachment retains request identity',attachment.pending==pending)
            wait_receipt(attachment,'attachment preview')
            body=attachment.last_result['text']
            check('attachment preview includes exact events and digest',attachment.preview_result is not None and evidence in body and 'ARCHIVE_GUI_EVENT_2_' in body and 'ARCHIVE_GUI_EVENT_1_' not in body and 'ARCHIVE_GUI_EVENT_4_' not in body)
            attachment.apply();wait_receipt(attachment,'attachment apply')
            store=SummaryWorkspace(work/'aurora_context')
            check('explicit apply saves exact historical projection',attachment.last_result['success'] and any(r['id']==source_id and r['text']==body for d,r in store.attachments()))
            check('original archive files unchanged',all(p.read_bytes()==raw for p,raw in originals.items()))
            adopt.source_id.set('0'*32);check('edited source ID disables stale attachment handoff',str(adopt.attach_button['state'])=='disabled')
            attachment.destination.set('reference');attachment.mode.set('pointer');attachment.preview();wait_receipt(attachment,'detach preview');attachment.apply();wait_receipt(attachment,'detach apply')
            check('reference detach keeps durable original',not SummaryWorkspace(store.root).attachments() and store.read(source_id)['provenance']['archive_reference']['payload']['read_evidence']['content_sha256']==evidence)
            browser.destroy();check('browser closure cleans owned reference draft',not ref.winfo_exists())
            app.refresh_now();check('panel refresh healthy',app._last_refresh_perf.get('consecutive_errors',0)==0)
            return dict(status='passed',checks=checks,count=len(checks),real_api_calls=0,native_input_capture_calls=0,hidden_fixture=True)
        finally:
            for window in reversed(windows):
                if window.winfo_exists():window.destroy()
