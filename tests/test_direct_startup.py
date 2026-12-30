"""Guarded startup-selection and Tk handoff; launcher/provider are never invoked."""
import argparse
import ast
import base64
import gc
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aurora_direct_startup import (RuntimeStartupSelection,review_startup,decode_ticket,
    select_runtime_tools,runtime_direct_state,startup_review_text)
from aurora_direct_startup_panel import open_runtime_direct_startup
from aurora_direct_runtime import execute
from aurora_runtime_work import CancellationDomain,WorkCancelled
from aurora_task_continuation import CommandReadbacks
from tests.test_direct_contract import binding,request,wire

ROOT=Path(__file__).resolve().parents[1]
OWNED=[]


@unittest.skipUnless(os.name=='nt','Windows startup path qualification')
class DirectStartupTests(unittest.TestCase):
    def setUp(self):
        gc.collect();self.tmp=tempfile.TemporaryDirectory(prefix='aurora-direct-startup-274-')
        self.root=Path(self.tmp.name);OWNED.append(str(self.root));self.workspace=self.root/'workspace';self.workspace.mkdir()
        self.state=self.root/'receipts';self.state.mkdir();self.policy=self.root/'policy & %PATH%.json'
        self.b=binding();self.b.update(workspace_root=str(self.workspace),executables=[dict(id='python',path=sys.executable)])
        self.policy.write_bytes(wire(self.b));self.options=dict(binding_path=str(self.policy),state_root=str(self.state),disk_only_writes=False)
        self.services=[];self.windows=[];self.gui=None;self.events=[];self.futures=[];self.addCleanup(self.cleanup)

    def cleanup(self):
        for event in self.events:event.set()
        for window in self.windows:
            if window.winfo_exists():window.destroy()
            if window.pane.pending is not None:self.futures.append(window.pane.pending)
        for future in self.futures:
            if not future.cancelled():future.result(timeout=5)
        for service in self.services:self.assertTrue(service.close())
        if self.gui is not None:self.gui.destroy()
        self.tmp.cleanup();self.assertFalse(self.root.exists());self.windows.clear();self.gui=None;gc.collect()

    def selection(self):return review_startup(self.options)
    def service(self,**kwargs):
        service=select_runtime_tools(**kwargs);self.services.append(service);return service
    def window(self):
        if self.gui is None:self.gui=tk.Tk();self.gui.withdraw();self.gui.state_cache={}
        window=open_runtime_direct_startup(self.gui);window.withdraw();self.windows.append(window);return window
    def populate(self,pane):
        for key,var in pane.fields.items():var.set(self.options[key])
        pane.disk_only.set(self.options['disk_only_writes'])
    def settle(self,pane):
        deadline=time.monotonic()+5
        while pane.pending is not None and time.monotonic()<deadline:self.gui.update();time.sleep(.005)
        self.assertIsNone(pane.pending,'bounded review did not finish')
    def applied(self):
        w=self.window();self.populate(w.pane);w.pane.review();self.settle(w.pane);w.pane.apply();self.settle(w.pane);return w

    def test_default_off_and_old_flags_remain(self):
        self.assertIsNone(select_runtime_tools());s=self.service(binding_path=self.policy,state_root=self.state)
        self.assertIsNone(s.owner);self.assertIsNone(s.executor);self.assertNotIn('startup_review_sha256',s.__dict__)
        self.assertFalse(runtime_direct_state(None)['enabled'])

    def test_review_is_inert_and_exact_selection_opens_without_execution(self):
        selected=self.selection();self.assertEqual(list(self.state.iterdir()),[])
        self.assertRegex(selected.ticket,r'^[A-Za-z0-9_-]+$');self.assertNotIn('%',selected.ticket)
        service=self.service(ticket=selected.ticket)
        self.assertIsNone(service.owner);self.assertIsNone(service.executor)
        state=runtime_direct_state(service)
        self.assertEqual(state['startup_review_sha256'],selected.preview()['review_sha256'])
        self.assertNotIn('request_template',state);self.assertNotIn('ticket',state)
        self.assertIn('current runtime unchanged',startup_review_text(selected))

    def test_changed_policy_and_editor_choice_reject(self):
        selected=self.selection();self.b['limits']['max_read_bytes']=500;self.policy.write_bytes(wire(self.b))
        with self.assertRaisesRegex(ValueError,'changed'):self.service(ticket=selected.ticket)
        self.assertEqual(list(self.state.iterdir()),[])
        packet=decode_ticket(selected.ticket);packet['disk_only_writes']=True
        ticket=base64.urlsafe_b64encode(wire(packet)).decode().rstrip('=')
        with self.assertRaises(ValueError):self.service(ticket=ticket)

    def test_directory_replacement_and_unrelated_files_reject(self):
        selected=self.selection();self.state.rename(self.root/'preserved');self.state.mkdir()
        with self.assertRaisesRegex(ValueError,'changed'):self.service(ticket=selected.ticket)
        (self.state/'keep.txt').write_text('keep')
        with self.assertRaises(ValueError):self.selection()
        self.assertEqual((self.state/'keep.txt').read_text(),'keep')

    def test_mixed_ticket_legacy_flags_and_invalid_shapes_reject(self):
        selected=self.selection()
        with self.assertRaises(ValueError):self.service(ticket=selected.ticket,binding_path=self.policy)
        for ticket in ('%', 'a'*4097,'!!','e30'):
            with self.assertRaises(ValueError):decode_ticket(ticket)
        options=dict(self.options,extra='not allowed')
        with self.assertRaises(ValueError):review_startup(options)
        with self.assertRaises(ValueError):review_startup(self.options,reserved_roots=(str(self.root),))

    def test_same_effective_policy_whitespace_is_not_false_conflict(self):
        selected=self.selection();self.policy.write_text(json.dumps(self.b,indent=4))
        service=self.service(ticket=selected.ticket);self.assertTrue(runtime_direct_state(service)['enabled'])

    def test_reviewed_model_read_and_restart_keep_duplicate_evidence(self):
        selected=self.selection();service=self.service(ticket=selected.ticket)
        (self.workspace/'note.txt').write_bytes(b'only fixture evidence');r=request();r['payload'].update(path='note.txt',expected_sha256=hashlib.sha256(b'only fixture evidence').hexdigest())
        runtime=SimpleNamespace(DIRECT_TOOLS=service,COMMAND_WORK=CancellationDomain(),WorkCancelled=WorkCancelled,
            COMMAND_READBACKS=CommandReadbacks(),READBACK_SCOPE='reviewed',TASK_CONTINUATION_MODE='bounded',
            require_runtime_setting_unlocked=lambda *a:None,service_runtime_control_during_model_wait=lambda:None,
            sanitize_sensitive_payload=lambda v:json.loads(json.dumps(v)),display_message=lambda *a:None)
        first=execute(runtime,'RUN_DIRECT_TOOL',[wire(r).decode()],False);self.assertTrue(first['success'],first)
        self.assertIn('only fixture evidence',first['readback']['output']['text']);service.close()
        runtime.DIRECT_TOOLS=self.service(ticket=selected.ticket)
        duplicate=execute(runtime,'RUN_DIRECT_TOOL',[wire(r).decode()],False)
        self.assertFalse(duplicate['success']);self.assertTrue(duplicate['readback']['receipt']['duplicate_suppressed'])

    def test_gui_review_apply_clear_and_readback_are_distinct(self):
        window=self.window();pane=window.pane;self.populate(pane);pane.review();self.settle(pane)
        self.assertIsNone(getattr(self.gui,'_runtime_direct_startup',None));self.assertEqual(list(self.state.iterdir()),[])
        pane.apply();self.settle(pane);selected=self.gui._runtime_direct_startup
        self.assertIsInstance(selected,RuntimeStartupSelection);self.assertEqual(list(self.state.iterdir()),[])
        self.gui.state_cache={'direct_tools':runtime_direct_state(self.service(ticket=selected.ticket))};pane.refresh()
        self.assertIn('review match: True',pane.effective.get());self.assertIn('may be stale',pane.effective.get())
        pane.clear();self.assertIsNone(self.gui._runtime_direct_startup)
        self.assertIn('current runtime unchanged',pane.status.get().lower())

    def test_gui_changed_file_apply_rejects_and_keeps_previous_selection(self):
        window=self.applied();pane=window.pane;old=self.gui._runtime_direct_startup
        self.b['mode']='off';self.policy.write_bytes(wire(self.b));pane.apply();self.settle(pane)
        self.assertIs(self.gui._runtime_direct_startup,old);self.assertIsNone(pane.reviewed)
        self.assertIn('changed since review',pane.status.get())

    def test_gui_field_edit_requires_review_without_unselecting_previous_policy(self):
        pane=self.applied().pane;selected=self.gui._runtime_direct_startup
        pane.disk_only.set(True)
        self.assertIsNone(pane.reviewed);self.assertIs(self.gui._runtime_direct_startup,selected)
        self.assertEqual(str(pane.buttons['apply']['state']),'disabled')

    def test_clear_during_queued_apply_cannot_reapply(self):
        pane=self.applied().pane;gate=threading.Event();self.events.append(gate)
        import aurora_direct_startup_panel as panel
        original=panel._review
        def delayed(*args):gate.wait(3);return original(*args)
        with patch.object(panel,'_review',side_effect=delayed):
            pane.apply();pane.clear();gate.set();self.settle(pane)
        self.assertIsNone(self.gui._runtime_direct_startup)

    def test_close_during_review_has_no_selection_and_reopen_prefills_selected(self):
        window=self.window();pane=window.pane;self.populate(pane);pane.review();self.futures.append(pane.pending)
        window.destroy();self.assertIsNone(getattr(self.gui,'_runtime_direct_startup',None))
        if not self.futures[-1].cancelled():self.futures[-1].result(timeout=5)
        self.gui._runtime_direct_startup=self.selection();again=self.window()
        self.assertEqual(again.pane.fields['binding_path'].get(),str(self.policy).lower())
        self.assertIsNone(again.pane.reviewed)

    def test_closed_pending_review_blocks_duplicate_helper_until_drained(self):
        window=self.window();pane=window.pane;self.populate(pane)
        entered=threading.Event();gate=threading.Event();self.events.append(gate)
        import aurora_direct_startup_panel as panel
        original=panel._review
        def delayed(*args):entered.set();gate.wait(3);return original(*args)
        with patch.object(panel,'_review',side_effect=delayed),patch.object(panel.messagebox,'showinfo') as info:
            pane.review();self.assertTrue(entered.wait(2));future=pane.pending;window.destroy()
            self.assertIsNone(open_runtime_direct_startup(self.gui));info.assert_called_once()
            gate.set();future.result(timeout=5)
        self.assertIsNone(getattr(self.gui,'_runtime_direct_startup',None));self.window()

    def test_unexpected_review_error_is_reported_without_changing_selection(self):
        pane=self.applied().pane;old=self.gui._runtime_direct_startup
        with patch('aurora_direct_startup_panel.review_startup',side_effect=LookupError('private detail')):
            pane.review();self.settle(pane)
        self.assertIn('could not be reviewed',pane.status.get())
        self.assertNotIn('private detail',pane.status.get());self.assertIs(self.gui._runtime_direct_startup,old)

    def test_window_reuse_and_narrow_keyboard_controls(self):
        window=self.window();self.assertIs(open_runtime_direct_startup(self.gui),window)
        self.populate(window.pane);window.geometry('520x620')
        # A withdrawn toplevel's child geometry is still 1x1; realize this owned fixture.
        window.deiconify();window.update_idletasks()
        for button in window.pane.buttons.values():self.assertTrue(button.winfo_exists())
        scroll=window.pane.detail_scroll
        self.assertGreater(scroll.winfo_width(),1)
        self.assertLessEqual(scroll.winfo_x()+scroll.winfo_width(),scroll.master.winfo_width())
        window.withdraw()
        self.assertEqual(str(window.pane.buttons['apply']['state']),'disabled')
        self.assertIn('unknown',window.pane.effective.get())

    def test_real_launcher_passes_only_shell_safe_token_and_preserves_paused_flags(self):
        tree=ast.parse((ROOT/'aurora2_control_panel.py').read_text(encoding='utf-8-sig'))
        functions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
        calls=[];(self.root/'launch_aurora2.cmd').write_text('fixture only')
        scope=dict(ROOT=self.root,os=os,DETACHED_PROCESS=8,CREATE_NEW_PROCESS_GROUP=512,
            subprocess=SimpleNamespace(Popen=lambda command,**kwargs:calls.append((command,kwargs))))
        for name in ('paused_runtime_options','launch_runtime_process'):
            exec(compile(ast.Module(body=[functions[name]],type_ignores=[]),'launcher','exec'),scope)
        selected=self.selection();scope['launch_runtime_process'](with_ui=False,paused=True,direct_startup=selected)
        command,kwargs=calls[0];self.assertIn('--offline',command);self.assertIn('--no-ui',command)
        token=command[command.index('--direct-startup-ticket')+1]
        self.assertEqual(token,selected.ticket);self.assertNotIn(str(self.policy),command)
        with self.assertRaises(ValueError):scope['launch_runtime_process'](direct_startup={'unreviewed':'object'})
        self.assertEqual(len(calls),1)

    def test_primary_start_handoff_and_active_runtime_do_not_rebind(self):
        tree=ast.parse((ROOT/'aurora2_control_panel.py').read_text(encoding='utf-8-sig'))
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='AuroraControlPanel')
        fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='start_or_enable_runtime')
        calls=[];commands=[];scope=dict(decorate_state_processes=lambda s:s,launch_runtime_process=lambda **kw:calls.append(kw))
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'start','exec'),scope)
        selected=self.selection();app=SimpleNamespace(state_cache={},_runtime_direct_startup=selected,
            startup_init_mode=SimpleNamespace(get=lambda:'load'),conversation_delivery_var=SimpleNamespace(set=lambda t:None),
            send_raw=commands.append,after=lambda *a:None,refresh_now=lambda:None)
        scope['start_or_enable_runtime'](app);self.assertIs(calls[0]['direct_startup'],selected)
        app.state_cache={'processes':{'runtime':{'active':True}}};scope['start_or_enable_runtime'](app)
        self.assertEqual(len(calls),1);self.assertEqual(commands,['SET_LIVE_MODE(on)'])

    def test_runtime_parser_and_startup_prefix_verify_review(self):
        tree=ast.parse((ROOT/'aurora2.py').read_text(encoding='utf-8-sig'));fns={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
        # Execute actual direct-argument parser declarations and the startup selection prefix only.
        parser=argparse.ArgumentParser();scope={'parser':parser}
        direct_args=[n for n in fns['build_cli_parser'].body if isinstance(n,ast.Expr) and '--direct-' in ast.unparse(n)]
        exec(compile(ast.Module(body=direct_args,type_ignores=[]),'direct-args','exec'),scope)
        selected=self.selection();args=parser.parse_args(selected.launch_args())
        body=[]
        for node in fns['apply_cli_args'].body:
            if isinstance(node,ast.Global) and 'MODEL_TRANSPORT' in node.names:break
            body.append(node)
        fn=ast.FunctionDef(name='apply',args=fns['apply_cli_args'].args,body=body,decorator_list=[])
        scope=dict(DIRECT_TOOLS=None,Path=Path,__file__=str(ROOT/'aurora2.py'))
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[])),'startup-prefix','exec'),scope)
        with patch('atexit.register') as registered:scope['apply'](args);registered.assert_called_once()
        self.services.append(scope['DIRECT_TOOLS']);self.assertIsNone(scope['DIRECT_TOOLS'].owner)
        self.assertEqual(runtime_direct_state(scope['DIRECT_TOOLS'])['startup_review_sha256'],selected.preview()['review_sha256'])


if __name__=='__main__':unittest.main()
