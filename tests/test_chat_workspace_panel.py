"""Real scoped owners behind a synthetic receipt transport; no providers/input."""
from copy import deepcopy
from types import SimpleNamespace
import tkinter as tk
import unittest

from aurora_chat_operator import parse_arguments,execute
from aurora_chat_workspace_panel import ChatWorkspacePane,chat_readback
from tests import test_chat_operator as fixtures


class Client:
    def __init__(self,rt):self.rt=rt;self.pending=None;self.calls=[];self.result=None;self.hold=False
    def start(self,command,**_kwargs):
        args=[command.split('(',1)[1][:-1]];value=parse_arguments(args);self.calls.append(value)
        self.result=dict(terminal=True,memory_command_results=[execute(self.rt,args,True)])
        self.pending=dict(identity={'request_id':str(len(self.calls))});return self.pending['identity']
    def poll(self):
        if self.hold:return None
        self.pending=None;return self.result


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.OperatorTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.window=tk.Tk();self.window.withdraw();self.addCleanup(self.window.destroy)
        self.errors=[];self.window.report_callback_exception=lambda kind,error,tb:self.errors.append(str(error))
        self.fresh=True;self.navigated=[]
        self.app=SimpleNamespace(ui_preferences={},show_tab=self.navigated.append,
            _get_control_panel_settings_snapshot=lambda:(dict(runtime={'running':self.fresh},state={'age_seconds':0}),None))
        self.client=Client(self.base.rt);self.pane=ChatWorkspacePane(self.window,self.app,client=self.client,cancel_client=Client(self.base.rt));self.pane.pack(fill='both',expand=True)
        self.a=self.base.base.a;self.b=self.base.base.b

    def drain(self):
        for _ in range(8):
            if not self.pane.pending:break
            if self.pane._after:self.pane.after_cancel(self.pane._after);self.pane._after=None
            self.pane.poll();self.window.update()
        self.assertFalse(self.errors);self.assertIsNone(self.pane.pending)

    def load(self):self.pane.refresh();self.drain()
    def choose(self,chat):self.pane.tree.selection_set(chat);self.pane.select_tree();self.window.update()

    def test_initial_idle_and_selection_do_not_dispatch(self):
        self.assertFalse(self.client.calls);self.assertIsNone(self.pane._after)
        self.load();before=len(self.client.calls);self.choose(self.a)
        self.assertEqual(len(self.client.calls),before);self.assertFalse(self.base.base.calls)
        self.assertIsNone(self.pane.plan)
        self.assertIs(self.pane.tree.master.master,self.pane.sidebar)

    def test_shared_navigation_icon_retains_its_tk_image(self):
        from aurora_workspace import OpenWorkspace
        workspace=OpenWorkspace.__new__(OpenWorkspace)
        workspace.app=self.window;workspace.icons={};workspace.scale=1
        first=workspace.icon('chat');second=workspace.icon('chat')
        self.assertIs(first,second);self.assertIn(str(first),self.window.tk.call('image','names'))

    def test_inspect_exact_selected_route_and_context(self):
        h=self.base.base.catalog.open_history(self.a)
        h.save_context(dict(instructions='KEEP',references=[dict(label='A reference',text='PRIVATE_A')]),expected_version=h.context()['version'],request_id='context')
        self.load();self.choose(self.a);self.pane.inspect_selected();self.drain()
        self.assertEqual(self.pane.plan['chat_id'],self.a)
        self.assertIn('PRIVATE_A',self.pane.detail.get('1.0','end'))
        self.pane.mode.set('Files');self.pane.render_tree();self.window.update()
        self.pane.tree.selection_set(self.a+'|ref|0');self.pane.select_tree()
        self.assertTrue(self.pane.detail.get('1.0','end').startswith('A reference\nPRIVATE_A'))
        self.assertFalse(self.base.base.calls)

    def test_late_selection_cannot_retarget_plan(self):
        self.load();self.choose(self.a);self.pane.inspect_selected();self.choose(self.b);self.drain()
        self.assertIsNone(self.pane.plan);self.assertIsNone(self.pane.context)
        self.assertIn('Selection changed',self.pane.status.get())
        self.assertEqual(self.client.calls[-1]['chat_id'],self.a)

    def test_collapsing_and_modes_preserve_selection_and_local_fields(self):
        self.load();self.choose(self.a);self.pane.title.set('Draft title');self.pane.location.set('Unsubmitted folder')
        before=len(self.client.calls)
        self.pane.toggle_sidebar();self.assertEqual(len(self.pane.panes.panes()),1)
        self.assertIn('Expand',self.pane.toggle['text']);self.pane.toggle_sidebar()
        self.pane.mode.set('Files');self.pane.render_tree();self.window.update()
        self.assertEqual(self.pane.selected,self.a);self.assertEqual(self.pane.title.get(),'Draft title')
        self.assertEqual(self.pane.location.get(),'Unsubmitted folder');self.assertEqual(len(self.client.calls),before)
        self.assertTrue(self.pane.detail.bind('<Tab>'))

    def test_pins_are_scoped_presentation_only(self):
        self.load();self.choose(self.a);before=len(self.client.calls);self.pane.pin_selected()
        self.assertEqual(self.pane.pinned(),[self.a]);self.assertEqual(self.pane.pins.get_children(),(self.a,))
        self.pane.pin_selected();self.assertEqual(self.pane.pinned(),[]);self.assertEqual(len(self.client.calls),before)

    def test_stopped_runtime_never_queues_open(self):
        self.load();before=len(self.client.calls);self.fresh=False;self.pane.open_catalog()
        self.assertEqual(len(self.client.calls),before);self.assertIsNone(self.pane.owner)

    def test_unknown_receipt_invalidates_binding_without_retry(self):
        self.load();self.choose(self.a);self.pane.inspect_selected()
        self.client.result=dict(terminal=False,reason='timeout');before=len(self.client.calls);self.drain()
        self.assertIsNone(self.pane.owner);self.assertIsNone(self.pane.plan)
        self.assertEqual(len(self.client.calls),before);self.assertIn('historical',self.pane.status.get())

    def test_create_and_close_use_existing_owners(self):
        self.load();self.pane.title.set('Created from GUI');self.pane.create_chat();self.drain()
        self.assertEqual(self.base.base.catalog.list_chats()['total'],3);self.assertEqual(self.pane.total,3)
        self.assertFalse(self.base.base.calls);self.pane.submit('close');self.drain()
        self.assertIsNone(self.base.service.owner);self.assertFalse(self.pane.rows)

    def test_late_create_and_refresh_preserve_new_drafts(self):
        self.load();self.pane.title.set('Submitted title');self.pane.create_chat()
        self.pane.title.set('Next title');self.drain()
        self.assertEqual(self.pane.title.get(),'Next title')
        self.pane.location.set('Unsubmitted folder');self.pane.refresh();self.drain()
        self.assertEqual(self.pane.location.get(),'Unsubmitted folder')

    def test_destroy_cancels_timer_but_never_closes_controller(self):
        self.load();self.client.hold=True;self.pane.refresh();self.pane.destroy()
        self.assertIsNone(self.pane._after);self.assertIsNotNone(self.base.service.owner)

    def test_wrong_action_or_failed_receipt_is_rejected(self):
        receipt=dict(terminal=True,memory_command_results=[dict(command='CHAT_WORKSPACE',action='close',success=True,
            schema_version='aurora_memory_command_result_v1',readback={})])
        with self.assertRaises(ValueError):chat_readback(receipt,'status')
        receipt['memory_command_results'][0]['action']='status';receipt['memory_command_results'][0]['success']=False
        with self.assertRaises(ValueError):chat_readback(receipt,'status')


if __name__=='__main__':unittest.main()
