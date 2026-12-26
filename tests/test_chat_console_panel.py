"""Guarded docked-console receipt, uncertainty and presentation regressions."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from aurora_chat_console_panel import ChatConsolePane
from tests.test_chat_workspace_panel import Client
from tests import test_chat_workspace_panel as workspace_fixtures


class ConsolePanelTests(unittest.TestCase):
    def setUp(self):
        self.base=workspace_fixtures.WorkspaceTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.host=self.base.pane;self.c=self.host.console;self.client=Client(self.base.base.rt);self.c.client=self.client
        self.base.load();self.core=lambda:self.base.base.service.console

    def drain(self):
        for _ in range(5):
            if not self.c.pending:break
            if self.c._after:self.c.after_cancel(self.c._after);self.c._after=None
            self.c.poll();self.base.window.update()
        self.assertIsNone(self.c.pending);self.assertFalse(self.base.errors)

    def connect(self):self.c.send('console_open');self.drain()
    def read(self,request):self.assertTrue(self.c.run(request));self.drain();return self.c.displayed
    def target(self):
        self.read('targets');target=next(iter(self.c.targets));self.c.target_tree.selection_set(target);return target

    def test_idle_selection_and_connect_do_not_read_or_send(self):
        self.assertFalse(self.client.calls);self.assertIsNone(self.c._after)
        self.connect();self.assertEqual(self.core().state()['requests'],0)
        self.assertFalse(self.base.base.base.calls)

    def test_discovery_multi_inspection_preserves_host_selection(self):
        self.connect();self.target();self.base.choose(self.base.a)
        self.c.target_tree.selection_set(*self.c.targets);self.c.inspect();self.drain()
        self.assertEqual(len(self.c.displayed['record']['data']['observations']),2)
        self.assertEqual(self.host.selected,self.base.a);self.assertFalse(self.base.base.base.calls)

    def test_unopened_history_is_visible_and_keeps_catalog(self):
        self.connect();self.target();owner=deepcopy(self.host.owner)
        self.c.history();self.drain()
        self.assertEqual(self.c.displayed['record']['status'],'unavailable')
        self.assertIn('history_owner_not_open',self.c.status.get());self.assertEqual(self.host.owner,owner)
        self.assertIsNone(self.c.uncertain)

    def test_exact_original_and_export_do_not_attach(self):
        self.connect();target=self.target();chat=self.c.targets[target]['chat_id']
        history=self.base.base.base.catalog.open_history(chat)
        # A context event has an exact canonical original and a shared excerpt path.
        history.save_context(dict(instructions='EXACT SOURCE',references=[]),expected_version=history.context()['version'],request_id='panel-context')
        self.c.history();self.drain();event=list(self.c.events)[-1];self.c.event_tree.selection_set(event)
        self.c.read_original();self.drain();original=self.c.displayed['record']
        self.assertEqual(original['data']['event_id'],event);self.assertFalse(original['data']['included_in_model_context'])
        exported=self.read(dict(operation='export',arguments=dict(result_id=original['result_id'])))
        self.assertEqual(exported['record']['data']['source_result'],original);self.assertFalse(self.base.base.base.calls)

    def test_lost_ack_status_inspects_without_resend(self):
        self.connect();self.assertTrue(self.c.run('targets'));rid=self.c.request_id.get()
        self.client.result=dict(terminal=False);self.drain();self.assertEqual(self.c.uncertain,rid)
        calls=len(self.client.calls);self.assertFalse(self.c.run('targets'));self.assertEqual(len(self.client.calls),calls)
        count=self.core().state()['requests'];self.c.check_request();self.drain()
        self.assertIsNone(self.c.uncertain);self.assertEqual(self.core().state()['requests'],count)
        self.assertEqual(self.client.calls[-1]['action'],'console_request_status')
        self.c.send('console_result',result_id=self.c.result_id.get());self.drain()
        self.assertTrue(self.c.displayed['retained_snapshot']);self.assertEqual(self.core().state()['requests'],count)

    def test_unknown_other_id_cannot_clear_uncertainty(self):
        self.connect();self.c.run('help');self.client.result=dict(terminal=False);self.drain();rid=self.c.uncertain
        self.c.request_id.set('not-delivered');self.c.check_request();self.drain()
        self.assertEqual(self.c.uncertain,rid);self.assertIn('not_recorded',self.c.status.get())
        self.assertEqual(self.core().state()['requests'],1)

    def test_send_exception_retains_request_id_and_owner(self):
        self.connect();owner=deepcopy(self.host.owner)
        with patch.object(self.client,'start',side_effect=OSError('transport')):self.assertFalse(self.c.run('help'))
        self.assertEqual(self.c.uncertain,self.c.request_id.get());self.assertEqual(self.host.owner,owner)

    def test_late_draft_ack_and_refresh_preserve_new_edits(self):
        self.connect();self.c.set_draft('help');self.c.save_draft();self.c.set_draft('targets');self.drain()
        self.assertEqual(self.c.draft(),'targets');self.assertEqual(self.core().draft,'help')
        self.c.send('console_state');self.c.set_draft('help history');self.drain()
        self.assertEqual(self.c.draft(),'help history');self.assertEqual(self.c.revision,1)

    def test_external_draft_revision_rejects_without_overwrite(self):
        self.connect();self.core().run('other-view',dict(operation='draft',arguments=dict(text='OTHER',expected_revision=0)))
        self.c.set_draft('MINE');self.c.save_draft();self.drain()
        self.assertEqual(self.core().draft,'OTHER');self.assertEqual(self.c.draft(),'MINE')
        self.assertIn('presentation_revision_changed',self.c.status.get())

    def test_reopen_view_restores_saved_draft_without_closing_session(self):
        self.connect();self.c.set_draft('help');self.c.save_draft();self.drain();cid=self.c.cid
        self.c.destroy();self.assertFalse(self.core().closed)
        self.base.window.update();self.c=self.host.console;self.client=self.c.client
        self.connect();self.assertEqual(self.c.cid,cid);self.assertEqual(self.c.draft(),'help')

    def test_owner_change_discards_late_response(self):
        self.connect();self.c.run('targets');self.host.owner=dict(self.host.owner,owner_id='foreign');self.drain()
        self.assertIsNone(self.c.cid);self.assertFalse(self.c.targets);self.assertIsNone(self.c.displayed)

    def test_foreign_or_corrupt_result_is_not_displayed(self):
        self.connect();self.c.run('help')
        self.client.result['memory_command_results'][0]['readback']['record']['data']['extra']='changed'
        self.drain();self.assertIsNone(self.c.displayed);self.assertIsNotNone(self.c.uncertain)

    def test_stale_runtime_and_invalid_raw_command_queue_nothing(self):
        self.connect();calls=len(self.client.calls)
        self.assertFalse(self.c.run('TASK_STOP()'));self.base.fresh=False;self.assertFalse(self.c.run('help'))
        self.assertEqual(len(self.client.calls),calls);self.assertIsNotNone(self.host.owner)

    def test_destroy_cancels_only_observer_timer(self):
        self.connect();self.c.run('help');self.c.destroy()
        self.assertIsNone(self.c._after);self.assertFalse(self.core().closed);self.assertEqual(self.core().state()['requests'],1)

    def test_keyboard_and_copy_are_local(self):
        self.connect();self.read('help');calls=len(self.client.calls)
        self.assertTrue(self.c.editor.bind('<Control-Return>'));self.assertTrue(self.c.editor.bind('<Tab>'))
        with patch.object(self.c,'clipboard_clear') as clear,patch.object(self.c,'clipboard_append') as append:
            self.c.copy_result();clear.assert_called_once();append.assert_called_once()
        self.assertEqual(len(self.client.calls),calls)

    def test_status_lookup_is_read_only_and_session_scoped(self):
        self.connect();core=self.core();before=core.state()
        self.assertEqual(core.request_status('unknown')['status'],'not_recorded');self.assertEqual(core.state(),before)
        core._requests['reserved']=dict(digest='0'*64,result_id=None)
        self.assertEqual(core.request_status('reserved')['status'],'in_progress_or_unresolved')
        core._requests.pop('reserved')
        core.run('known','help');status=core.request_status('known')
        self.assertEqual(status['status'],'recorded');self.assertFalse(status['safe_to_retry']);self.assertFalse(status['executed'])
        bad=self.base.base.call('console_request_status',console_id='0'*32,request_id='known')
        self.assertFalse(bad['success']);self.assertIs(core,self.core())
        core.close()
        with self.assertRaises(ValueError):core.request_status('known')
