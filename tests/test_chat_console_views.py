"""One receipt observer across dock/pop-out, with no replay or retired callbacks."""
from copy import deepcopy
import tkinter as tk
import unittest
from unittest.mock import patch

from tests import test_chat_workspace_panel as fixtures
from aurora_chat_console_panel import ChatConsolePane


class ConsoleViewTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.WorkspaceTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.host=self.base.pane;self.owner=self.host.console_views;self.client=fixtures.Client(self.base.base.rt)
        self.host.console.client=self.client;self.base.load();self.host.console.send('console_open');self.drain()

    @property
    def c(self):return self.host.console

    def drain(self):
        for _ in range(8):
            if not self.c.pending:break
            if self.c._after:self.c.after_cancel(self.c._after);self.c._after=None
            self.c.poll();self.base.window.update()
        self.assertIsNone(self.c.pending);self.assertFalse(self.base.errors)

    def read(self,request):self.assertTrue(self.c.run(request));self.drain();return deepcopy(self.c.displayed)

    def test_roundtrip_preserves_unsaved_draft_caret_selection_and_session(self):
        cid=self.c.cid;self.c.set_draft('help history\nunsaved');self.c.editor.mark_set('insert','1.4');self.c.editor.tag_add('sel','1.0','1.4')
        count=len(self.client.calls);old=self.c
        self.assertTrue(self.owner.pop_out());self.base.window.update_idletasks()
        self.assertIsNot(self.c,old);self.assertEqual(self.c.cid,cid);self.assertEqual(self.c.draft(),'help history\nunsaved')
        self.assertEqual(self.c.editor.index('insert'),'1.4');self.assertEqual([str(v) for v in self.c.editor.tag_ranges('sel')],['1.0','1.4'])
        self.assertTrue(self.owner.dock());self.base.window.update_idletasks()
        self.assertIsNone(self.owner.popup);self.assertEqual(self.c.draft(),'help history\nunsaved');self.assertEqual(len(self.client.calls),count)

    def test_result_and_multi_target_selection_survive_without_reread(self):
        result=self.read('targets');self.c.target_tree.selection_set(*self.c.targets)
        selected=self.c.target_tree.selection();count=len(self.client.calls);output=self.c.output.get('1.0','end')
        self.owner.pop_out();self.owner.dock()
        self.assertEqual(self.c.displayed,result);self.assertEqual(self.c.target_tree.selection(),selected)
        self.assertEqual(self.c.output.get('1.0','end'),output);self.assertEqual(len(self.client.calls),count)

    def test_pending_receipt_has_one_observer_and_one_request(self):
        self.client.hold=True;self.c.run('help');old=self.c;request=deepcopy(old.pending);identity=self.client.pending
        count=len(self.client.calls);self.owner.pop_out()
        self.assertIsNone(old._after);self.assertIsNone(old.pending);self.assertIs(self.c.client,self.client)
        self.assertEqual(self.c.pending,request);self.assertIs(self.client.pending,identity)
        old.poll();self.assertEqual(len(self.client.calls),count)
        self.owner.dock();self.client.hold=False;self.drain()
        self.assertEqual(self.c.displayed['record']['operation'],'help');self.assertEqual(len(self.client.calls),count)

    def test_late_draft_ack_preserves_typing_after_move(self):
        self.c.set_draft('help');self.client.hold=True;self.c.save_draft();self.owner.pop_out();self.c.set_draft('new local draft')
        self.client.hold=False;self.drain();self.owner.dock()
        self.assertEqual(self.c.draft(),'new local draft');self.assertEqual(self.c._saved_draft,'help')

    def test_uncertain_id_stays_blocked_across_move_until_exact_lookup(self):
        self.c.run('help');self.client.result=dict(terminal=False);self.drain();rid=self.c.uncertain
        self.owner.pop_out();self.owner.dock();count=len(self.client.calls)
        self.assertEqual(self.c.uncertain,rid);self.assertEqual(self.c.request_id.get(),rid);self.assertFalse(self.c.run('help'))
        self.assertEqual(len(self.client.calls),count);self.c.check_request();self.drain();self.assertIsNone(self.c.uncertain)
        self.assertEqual(self.client.calls[-1]['action'],'console_request_status')

    def test_retired_actions_and_callbacks_are_inert(self):
        old=self.c;self.owner.pop_out();count=len(self.client.calls);current=self.c;message=current.status.get()
        for action in (lambda:old.run('help'),lambda:old.send('console_state'),old.save_draft,old.inspect,old.remember,
                       old.history,old.read_original,old.check_request,old.move_view):self.assertFalse(action())
        old.accept({},{});old.failed({});old.poll();old.copy_result();old.set_draft('stale')
        self.assertEqual(len(self.client.calls),count);self.assertEqual(current.status.get(),message)

    def test_failed_popup_keeps_original_and_pending_cursor(self):
        self.client.hold=True;self.c.run('help');old=self.c;identity=self.client.pending;timer=old._after
        with patch.object(self.owner,'_make_window',side_effect=tk.TclError('fixture')):self.assertFalse(self.owner.pop_out())
        self.assertIs(self.c,old);self.assertIs(self.client.pending,identity);self.assertEqual(old._after,timer)
        self.client.hold=False;self.drain();self.assertEqual(self.c.displayed['record']['status'],'ok')

    def test_failed_restore_cleans_new_window_without_discarding_receipt(self):
        self.client.hold=True;self.c.run('help');old=self.c;before=self.base.window.winfo_children();identity=self.client.pending
        with patch.object(ChatConsolePane,'restore_view',side_effect=ValueError('fixture')):self.assertFalse(self.owner.pop_out())
        self.assertEqual(self.base.window.winfo_children(),before);self.assertIs(self.c,old);self.assertIs(self.client.pending,identity)
        self.client.hold=False;self.drain()

    def test_failed_window_show_cleans_only_candidate(self):
        old=self.c;before=self.base.window.winfo_children()
        with patch('aurora_chat_console_views.tk.Toplevel.deiconify',side_effect=tk.TclError('fixture')):self.assertFalse(self.owner.pop_out())
        self.assertEqual(self.base.window.winfo_children(),before);self.assertIs(self.c,old);self.assertTrue(old.current_view())

    def test_window_close_protocol_docks_without_console_close(self):
        cid=self.c.cid;count=len(self.client.calls);self.owner.pop_out();popup=self.owner.popup
        self.base.window.tk.call(popup.protocol('WM_DELETE_WINDOW'));self.base.window.update_idletasks()
        self.assertIsNone(self.owner.popup);self.assertEqual(self.c.cid,cid);self.assertEqual(self.c.location,'dock');self.assertEqual(len(self.client.calls),count)

    def test_unexpected_python_window_destruction_restores_observer(self):
        self.client.hold=True;self.c.run('help');self.owner.pop_out();old=self.c;rid=old.request_id.get();count=len(self.client.calls)
        self.owner.popup.destroy();self.base.window.update_idletasks()
        self.assertEqual(self.c.location,'dock');self.assertEqual(self.c.request_id.get(),rid);self.assertIsNot(self.c,old)
        self.client.hold=False;self.drain();self.assertEqual(len(self.client.calls),count)

    def test_failed_dock_keeps_popout_and_draft(self):
        self.owner.pop_out();old=self.c;popup=self.owner.popup;old.set_draft('Keep')
        with patch.object(ChatConsolePane,'restore_view',side_effect=ValueError('fixture')):self.assertFalse(self.owner.dock())
        self.assertIs(self.c,old);self.assertIs(self.owner.popup,popup);self.assertEqual(self.c.draft(),'Keep');self.assertTrue(popup.winfo_exists())

    def test_owner_change_while_popped_out_invalidates_binding_without_replay(self):
        self.owner.pop_out();count=len(self.client.calls);self.host.owner=dict(self.host.owner,owner_id='foreign');self.host.controls()
        self.assertIsNone(self.c.cid);self.assertIn('historical',self.c.status.get());self.assertEqual(len(self.client.calls),count)
        self.owner.dock();self.assertIsNone(self.c.cid)

    def test_panel_shutdown_closes_popup_not_controller(self):
        self.owner.pop_out();popup=self.owner.popup;self.client.hold=True;self.c.run('help');old=self.c
        self.host.destroy();self.assertFalse(popup.winfo_exists());self.assertIsNone(old._after);self.assertIsNone(self.client.pending)
        self.assertIsNotNone(self.base.base.service.console);self.assertFalse(self.base.base.service.console.closed)

    def test_lease_change_rejects_old_token_even_with_same_console_id(self):
        old=self.c;lease=old._view_lease;cid=old.cid;self.owner.pop_out()
        self.assertEqual(self.c.cid,cid);self.assertFalse(self.owner.current(old,lease));self.assertFalse(self.owner.current(self.c,lease))

    def test_repeated_popout_focus_does_not_create_duplicates(self):
        self.owner.pop_out();popup=self.owner.popup;active=self.c;count=len(self.client.calls)
        self.owner.pop_out();self.owner.focus()
        self.assertIs(self.owner.popup,popup);self.assertIs(self.c,active);self.assertEqual(len(self.client.calls),count)
