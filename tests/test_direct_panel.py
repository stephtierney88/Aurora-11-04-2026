"""Reviewed direct-tool sessions and hidden Tk controls over owned fixtures only."""
import ast
import gc
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from aurora_control_plane import MutationAdmissionJournal, control_plane_paths
from aurora_direct_session import ReviewedDirectSession, DirectSessionError, direct_session_text, _output_page
from aurora_direct_panel import open_direct_tools, _direct_operation
from aurora_worker_admission_owner import WorkerAdmissionOwner
from tests.test_direct_contract import binding, request, wire
from tests.test_direct_process_lifecycle import open_exact

OWNED=[]
PROCESSES=[]
REPORT=None


def save_progress(**updates):
    if REPORT:
        value=dict(resources=OWNED,processes=PROCESSES,**updates)
        Path(REPORT).write_text(json.dumps(value,indent=2)+'\n')


@unittest.skipUnless(os.name=='nt','Windows direct backend')
class DirectPanelTests(unittest.TestCase):
    def setUp(self):
        # Collect destroyed Tk cycles on their creating thread before a new worker.
        gc.collect()
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-direct-panel-272-')
        self.root=Path(self.temp.name);OWNED.append(str(self.root));save_progress(current=self.id())
        self.workspace=self.root/'workspace';self.workspace.mkdir()
        self.state=self.root/'receipts';self.state.mkdir()
        self.b=binding();self.b.update(workspace_root=str(self.workspace),executables=[dict(id='python',path=sys.executable)])
        self.b['limits']['max_read_bytes']=32768
        self.bp=self.root/'binding.json';self.rp=self.root/'request.json';self.bp.write_bytes(wire(self.b))
        self.options=dict(binding=str(self.bp),request=str(self.rp),state_root=str(self.state),disk_only_writes=False)
        self.services=[];self.windows=[];self.gui=None;self.events=[]
        self.addCleanup(self.cleanup);self.read_request()

    def cleanup(self):
        import _winapi
        for event in self.events:event.set()
        for window in self.windows:
            if window.winfo_exists():window.destroy()
            window.pane.cleanup_future.result(timeout=8)
        for service in self.services:service.close()
        if self.gui is not None:self.gui.destroy()
        journal=control_plane_paths(self.state)['mutation_log']
        if journal.exists():
            for line in journal.read_text().splitlines():
                row=json.loads(line)
                if row.get('event')=='mutation_progress' and row['progress']['progress_id']=='direct_process_registered':
                    record=row['progress']['payload']['process'];PROCESSES.append(record)
                    handle=open_exact(record)
                    if handle is not None:
                        try:self.assertEqual(_winapi.WaitForSingleObject(handle,3000),0)
                        finally:_winapi.CloseHandle(handle)
        self.temp.cleanup();self.assertFalse(self.root.exists())
        self.windows.clear();self.gui=None;gc.collect();save_progress(current=None)

    def read_request(self,data=b'owned fixture text',**changes):
        (self.workspace/'in.txt').write_bytes(data)
        r=request();r['payload'].update(path='in.txt',expected_sha256=hashlib.sha256(data).hexdigest(),limit=min(len(data),32768))
        r.update(changes);self.rp.write_bytes(wire(r));return r

    def process_request(self,code="print('owned process result')"):
        r=request('run_process');r['payload'].update(argv=['-I','-S','-c',code],environment={},timeout_seconds=4)
        self.rp.write_bytes(wire(r));return r

    def service(self,**kwargs):
        service=ReviewedDirectSession(**kwargs);self.services.append(service);return service

    def opened(self):
        service=self.service();review=service.review(self.options);service.open(review['selection_sha256'])
        return service,review['selection_sha256']

    def window(self):
        if self.gui is None:self.gui=tk.Tk();self.gui.withdraw()
        window=open_direct_tools(self.gui);window.withdraw();self.windows.append(window);return window

    def populate(self,pane):
        for key,var in pane.fields.items():var.set(self.options[key])
        pane.disk_only.set(self.options['disk_only_writes'])

    def settle(self,pane):
        end=time.monotonic()+8
        while pane.pending is not None and time.monotonic()<end:self.gui.update();time.sleep(.005)
        self.assertIsNone(pane.pending,'bounded GUI operation did not finish')

    def test_review_inert_open_selects_only_run_delivers_and_inspect_is_historical(self):
        service=self.service();review=service.review(self.options)
        self.assertEqual(list(self.state.iterdir()),[]);self.assertFalse(review['preview']['dispatched'])
        opened=service.open(review['selection_sha256'])
        self.assertIn('SESSION OPEN',direct_session_text(opened));self.assertIn('Allowed operations',direct_session_text(opened))
        self.assertFalse(opened['binding_change']['dispatched']);self.assertIsNone(opened['binding_change']['before'])
        self.assertEqual(service.owner.summary()['journal']['reserved_count'],0)
        result=service.run(review['selection_sha256'])
        self.assertEqual(result['output']['text'],'owned fixture text')
        self.assertIn('not established',direct_session_text(result));self.assertTrue(service.inspect()['observation_is_historical'])
        self.assertIn('Request: request-a',direct_session_text(service.inspect()))
        self.assertEqual(service.result_view(),result)
        service.release();self.assertIsNone(service.output);self.assertIsNone(service.result)
        with self.assertRaises(DirectSessionError):service.result_view()
        self.assertTrue(control_plane_paths(self.state)['mutation_log'].exists())

    def test_changed_request_requires_review_and_never_dispatches(self):
        service,digest=self.opened();self.read_request(b'changed text')
        with self.assertRaisesRegex(DirectSessionError,'changed'):service.run(digest)
        self.assertEqual(service.owner.summary()['journal']['reserved_count'],0)

    def test_changed_binding_rejects_even_if_fields_unchanged(self):
        service=self.service();review=service.review(self.options);self.b['limits']['max_read_bytes']=4096
        self.bp.write_bytes(wire(self.b))
        with self.assertRaisesRegex(DirectSessionError,'changed'):service.open(review['selection_sha256'])
        self.assertEqual(list(self.state.iterdir()),[])

    def test_changed_receipt_folder_identity_rejects(self):
        service=self.service();review=service.review(self.options)
        self.state.rename(self.root/'old-receipts');self.state.mkdir()
        with self.assertRaisesRegex(DirectSessionError,'changed'):service.open(review['selection_sha256'])

    def test_unrelated_folder_is_preserved_and_rejected(self):
        p=self.state/'unrelated.txt';p.write_text('keep')
        with self.assertRaisesRegex(DirectSessionError,'unrelated'):self.service().review(self.options)
        self.assertEqual(p.read_text(),'keep')

    def test_workspace_reserved_missing_and_nonordinary_roots_reject(self):
        for path in (self.workspace,self.root/'missing',self.bp):
            with self.subTest(path=path),self.assertRaises((ValueError,OSError)):
                self.service().review(self.options|dict(state_root=str(path)))
        with self.assertRaisesRegex(DirectSessionError,'dedicated'):
            self.service(reserved_roots=(self.root,)).review(self.options)

    def test_busy_owner_prevents_second_open(self):
        with WorkerAdmissionOwner(self.state,allow_direct=True):
            service=self.service();review=service.review(self.options)
            with self.assertRaises(Exception):service.open(review['selection_sha256'])
            self.assertFalse(service.state()['open'])

    def test_release_restart_preserves_duplicate_without_output(self):
        service,digest=self.opened();service.run(digest);service.release()
        review=service.review(self.options);service.open(review['selection_sha256']);result=service.run(review['selection_sha256'])
        self.assertTrue(result['receipt']['duplicate_suppressed']);self.assertIsNone(result['output'])
        self.assertTrue(service.inspect()['record']['terminal_receipt'])

    def test_new_binding_requires_revision_one(self):
        self.b['revision']=2;self.bp.write_bytes(wire(self.b))
        r=self.read_request();r['binding_revision']=2;self.rp.write_bytes(wire(r))
        service=self.service();review=service.review(self.options)
        with self.assertRaisesRegex(DirectSessionError,'revision 1'):service.open(review['selection_sha256'])

    def test_open_policy_cannot_silently_change(self):
        service,_=self.opened()
        with self.assertRaisesRegex(DirectSessionError,'differs'):service.review(self.options|dict(disk_only_writes=True))
        self.assertFalse(service.state()['policy']['disk_only_writes'])

    def test_write_editor_policy_is_explicit(self):
        r=request('write_file');r['payload'].update(path='out.txt',expected_sha256='absent',text='owned write')
        self.rp.write_bytes(wire(r));service,digest=self.opened();result=service.run(digest)
        self.assertIsNone(result['output']);self.assertFalse((self.workspace/'out.txt').exists());service.release()
        self.options['disk_only_writes']=True;r['request_id']='request-b';self.rp.write_bytes(wire(r))
        review=service.review(self.options);service.open(review['selection_sha256']);service.run(review['selection_sha256'])
        self.assertEqual((self.workspace/'out.txt').read_text(),'owned write')

    def test_process_has_readable_streams_and_nonzero_is_not_task_success(self):
        self.process_request("import sys;print('owned result');print('owned error',file=sys.stderr);sys.exit(7)")
        service,digest=self.opened();result=service.run(digest);text=direct_session_text(result)
        self.assertIn('owned result',text);self.assertIn('owned error',text)
        self.assertIn('not established',text);self.assertEqual(result['receipt']['status'],'process_exited')

    def test_output_paging_is_exact_bounded_and_invalidated_on_release(self):
        data=b'a'*10000;self.read_request(data);service,digest=self.opened();result=service.run(digest)
        page=result['output'];self.assertEqual(page['end'],8192)
        tail=service.output_page(page['sha256'],page['end'])['output']
        self.assertEqual(page['text']+tail['text'],data.decode());self.assertEqual(tail['remaining_bytes'],0)
        with self.assertRaises(DirectSessionError):service.output_page('0'*64,0)
        service.release()
        with self.assertRaises(DirectSessionError):service.output_page(page['sha256'],0)

    def test_binary_and_invalid_page_boundaries(self):
        page=_output_page(b'\xff\x00');self.assertEqual(page['encoding'],'base64')
        for offset,limit in ((-1,1),(3,1),(0,0),(True,1),(0,65537)):
            with self.assertRaises(DirectSessionError):_output_page(b'ab',offset,limit)

    def test_cancel_and_close_invalidate_queued_operations_before_start(self):
        for close in (False,True):
            service=self.service();ticket=service.ticket()
            if close:service.request_close()
            else:service.invalidate()
            with self.assertRaises(DirectSessionError):service.review(self.options,generation=ticket)
            self.assertFalse(service.state()['open']);self.assertEqual(list(self.state.iterdir()),[])

    def test_cancel_after_backend_withholds_output(self):
        from aurora_direct_files import read_direct_file
        service,digest=self.opened()
        def cancelled(*args,**kwargs):
            result=read_direct_file(*args,**kwargs);service.invalidate();return result
        with patch('aurora_direct_routes.read_direct_file',cancelled):result=service.run(digest)
        self.assertIsNone(result['output']);self.assertFalse(result['receipt']['output_deliverable'])

    def test_lost_ack_retains_inspection_and_blocks_replay(self):
        service,digest=self.opened();original=MutationAdmissionJournal.record_terminal
        def lost(journal,receipt):original(journal,receipt);raise OSError('private-error')
        with patch.object(MutationAdmissionJournal,'record_terminal',lost):result=service.run(digest)
        self.assertIsNone(result['output']);self.assertNotIn('private-error',json.dumps(result))
        self.assertIsNotNone(service.inspect()['record']['terminal_receipt'])
        review=service.review(self.options)
        with self.assertRaisesRegex(RuntimeError,'faulted'):service.run(review['selection_sha256'])
        service.release();review=service.review(self.options);service.open(review['selection_sha256'])
        self.assertTrue(service.run(review['selection_sha256'])['receipt']['duplicate_suppressed'])

    def test_error_wrapper_does_not_echo_untrusted_exception(self):
        def fail():raise OSError('private body')
        value=_direct_operation(fail);self.assertFalse(value['ok']);self.assertNotIn('private body',str(value))

    def test_gui_opens_inert_reuses_and_reviews_runs_inspects_releases(self):
        w=self.window();pane=w.pane;self.assertIs(open_direct_tools(self.gui),w)
        self.assertEqual(str(pane.buttons['run']['state']),'disabled');self.assertEqual(list(self.state.iterdir()),[])
        self.populate(pane);pane.buttons['review'].invoke();self.settle(pane)
        self.assertIsNotNone(pane.reviewed);self.assertEqual(str(pane.buttons['open']['state']),'normal')
        pane.buttons['open'].invoke();self.settle(pane)
        self.assertEqual(str(pane.entries['binding']['state']),'disabled');self.assertEqual(str(pane.entries['request']['state']),'normal')
        pane.buttons['run'].invoke();self.settle(pane)
        self.assertIn('owned fixture text',pane.detail.text.get('1.0','end'))
        self.assertEqual(str(pane.buttons['run']['state']),'disabled')
        pane.buttons['inspect'].invoke();self.settle(pane);self.assertIn('Historical',pane.status.get())
        self.assertIn('Request: request-a',pane.detail.text.get('1.0','end'))
        pane.last_result.invoke();self.settle(pane);self.assertIn('owned fixture text',pane.detail.text.get('1.0','end'))
        pane.buttons['release'].invoke();self.settle(pane);self.assertFalse(pane.active)
        self.assertIsNone(pane.service.output);self.assertEqual(str(pane.entries['binding']['state']),'normal')

    def test_gui_selection_edit_invalidates_review(self):
        pane=self.window().pane;self.populate(pane);pane.review();self.settle(pane)
        pane.fields['request'].set(str(self.root/'another.json'))
        self.assertIsNone(pane.reviewed);self.assertEqual(str(pane.buttons['open']['state']),'disabled')

    def test_gui_cancel_and_close_before_worker_starts_has_no_effect(self):
        window=self.window();pane=window.pane;self.populate(pane)
        entered,release=threading.Event(),threading.Event();self.events.append(release)
        def block():entered.set();release.wait(5)
        pane.executor.submit(block);self.assertTrue(entered.wait(2));pane.review();pane.cancel();window.destroy();release.set()
        pane.cleanup_future.result(timeout=6);self.assertEqual(list(self.state.iterdir()),[])
        self.assertTrue(pane.service.closed)

    def test_gui_close_active_process_drains_and_preserves_receipt(self):
        self.process_request('import time;time.sleep(3)');window=self.window();pane=window.pane
        self.populate(pane);pane.review();self.settle(pane);pane.open();self.settle(pane)
        pane.run();deadline=time.monotonic()+3
        journal=control_plane_paths(self.state)['mutation_log']
        while time.monotonic()<deadline:
            self.gui.update()
            if journal.exists() and 'direct_process_registered' in journal.read_text():break
            time.sleep(.01)
        self.assertIn('direct_process_registered',journal.read_text());window.destroy()
        pane.cleanup_future.result(timeout=6);self.assertIsNone(pane.service.owner)
        rows=[json.loads(line) for line in journal.read_text().splitlines()]
        observed=next(r['progress']['payload']['evidence'] for r in rows if r.get('event')=='mutation_progress' and r['progress']['progress_id']=='direct_result_observed')
        self.assertEqual(observed['status'],'uncertain');self.assertFalse(observed['replay_permitted'])
        service=self.service();review=service.review(self.options);service.open(review['selection_sha256'])
        duplicate=service.run(review['selection_sha256'])
        self.assertTrue(duplicate['receipt']['duplicate_suppressed']);self.assertIsNone(duplicate['output'])

    def test_gui_cancel_queued_run_never_admits(self):
        window=self.window();pane=window.pane;self.populate(pane)
        pane.review();self.settle(pane);pane.open();self.settle(pane)
        entered,release=threading.Event(),threading.Event();self.events.append(release)
        def block():entered.set();release.wait(4)
        pane.executor.submit(block);self.assertTrue(entered.wait(2));pane.run();pane.cancel();release.set();self.settle(pane)
        self.assertEqual(pane.service.owner.summary()['journal']['reserved_count'],0)
        self.assertIn('cancelled',pane.status.get());self.assertIsNone(pane.reviewed)

    def test_gui_output_paging_and_raw_evidence(self):
        self.read_request(b'a'*10000);pane=self.window().pane;self.populate(pane)
        pane.review();self.settle(pane);pane.open();self.settle(pane);pane.run();self.settle(pane)
        pane.next.invoke();self.settle(pane);self.assertEqual(pane.output['offset'],8192)
        pane.previous.invoke();self.settle(pane);self.assertEqual(pane.output['offset'],0)
        pane.detail.mode.set('Raw JSON');pane.detail.render();self.assertIn('sha256',pane.detail.text.get('1.0','end'))

    def test_actual_agents_button_routes_to_explicit_window(self):
        tree=ast.parse(Path('aurora2_control_panel.py').read_text(encoding='utf-8'))
        method=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='_build_agents_tab')
        method.body=method.body[:5]
        code=compile(ast.fix_missing_locations(ast.Module(body=[method],type_ignores=[])),'agents-prefix','exec')
        self.gui=tk.Tk();self.gui.withdraw();frame=ttk.Frame(self.gui)
        class App:
            def _new_work_page(self,name):return frame
        scope={'ttk':ttk,'Path':Path,'__file__':str(Path('aurora2_control_panel.py').absolute())};exec(code,scope)
        with patch('aurora_direct_panel.open_direct_tools') as opening:
            app=App();scope['_build_agents_tab'](app)
            button=next(w for w in frame.winfo_children() if isinstance(w,ttk.Button) and 'Direct file' in str(w['text']))
            button.invoke();self.assertIs(opening.call_args.args[0],app)
            self.assertEqual(opening.call_args.kwargs['reserved_roots'],(str(Path.cwd()),))


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--report',required=True);args=parser.parse_args()
    REPORT=args.report
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(DirectPanelTests))
    Path(args.report).write_text(json.dumps(dict(tests=result.testsRun,errors=len(result.errors),failures=len(result.failures),
        skips=len(result.skipped),resources=OWNED,processes=PROCESSES),indent=2)+'\n')
    raise SystemExit(not result.wasSuccessful())
