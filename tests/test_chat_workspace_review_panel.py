"""WB3a real GUI receipts/owners with local files and synthetic model responses."""
from copy import deepcopy
import json
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aurora_chat_workspace_panel import ChatWorkspacePane
from aurora_chat_workspace_review_panel import parse_sources
from aurora_chat_runtime import prepare_plan
from tests.test_chat_workspace_panel import Client
from tests import test_chat_workspace_runtime as runtime_fixtures
from tests.test_chat_workspace_runtime import final, proposal
from tests.test_chat_workspace_results import read_call


class WorkspaceReviewTests(unittest.TestCase):
    def setUp(self):
        self.b=runtime_fixtures.WorkspaceRuntimeTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.rt=self.b.rt;self.rt.prepare_scoped_chat_plan=lambda *a,**kw:prepare_plan(self.rt,*a,**kw)
        self.selection=self.b.select();self.sources=self.selection['manifest']['entries']
        self.window=tk.Tk();self.window.withdraw();self.addCleanup(self.window.destroy)
        self.errors=[];self.window.report_callback_exception=lambda kind,error,tb:self.errors.append(str(error))
        self.app=SimpleNamespace(ui_preferences={},show_tab=lambda _:None,_get_control_panel_settings_snapshot=lambda:(dict(runtime={'running':True},state={'age_seconds':0}),None))
        self.client=Client(self.rt);self.host=ChatWorkspacePane(self.window,self.app,client=self.client,cancel_client=Client(self.rt));self.host.pack(fill='both',expand=True)
        self.c=self.host.composer;self.host.refresh();self.drain();self.choose(self.b.b.c.a)

    def drain(self):
        for _ in range(12):
            if not self.host.pending:break
            self.one()
        self.assertFalse(self.errors);self.assertIsNone(self.host.pending)

    def one(self):
        if self.host._after:self.host.after_cancel(self.host._after);self.host._after=None
        self.host.poll();self.window.update()

    def choose(self,chat):self.host.tree.selection_set(chat);self.host.select_tree();self.window.update()
    def text(self,text='Read selected evidence'):
        self.c.editor.delete('1.0','end');self.c.editor.insert('1.0',text);self.window.update()
    def review(self,apply=True):
        self.c.review_workspace();d=self.c.workspace_review;d.withdraw()
        d.editor.delete('1.0','end');d.editor.insert('1.0',json.dumps(self.sources));self.window.update()
        d.prepare();self.drain()
        self.assertIsNotNone(d.prepared,d.message.get())
        if apply:d.apply()
        return d
    def queue(self):
        self.review();self.text();self.c.send(False);self.drain()
        row=next(reversed(self.c.chat_state()['rows'].values()));self.c.queue.selection_set(row['entry_id']);self.c.controls();return row

    def test_parse_rejects_duplicates_path_aliases_and_oversize_without_reads(self):
        self.assertEqual(parse_sources(json.dumps(self.sources)),self.sources)
        for text in ('[{"source_id":"a","source_id":"b"}]', ' '*16385, json.dumps(self.sources*2), '{}'):
            with self.assertRaises(ValueError):parse_sources(text)

    def test_default_no_implicit_reader_and_preparation_is_inert(self):
        self.assertFalse(self.c.workspace.get());d=self.review(False)
        self.assertFalse(self.c.workspace.get());self.assertFalse(self.b.calls);self.assertIsNone(self.b.b.service.owner)
        self.assertEqual(self.b.b.q.pending()['total'],0);self.assertIn('NOT VERIFIED',d.output.get('1.0','end'))
        d.apply();self.assertTrue(self.c.workspace.get());self.assertFalse(self.c.reader.get())

    def test_mutually_exclusive_modes_preserve_review_for_deliberate_reuse(self):
        self.review();self.c.reader.set(True);self.c.reader_changed();self.assertFalse(self.c.workspace.get())
        self.c.workspace.set(True);self.c.workspace_changed();self.assertFalse(self.c.reader.get());self.assertTrue(self.c.workspace_ready())

    def test_invalid_manifest_or_limits_stays_local(self):
        self.c.review_workspace();d=self.c.workspace_review;d.withdraw();count=len(self.client.calls)
        d.prepare();self.assertIsNone(d.prepared);self.assertEqual(len(self.client.calls),count)
        d.editor.delete('1.0','end');d.editor.insert('1.0',json.dumps(self.sources));d.variables['tool_calls'].set('999');d.prepare()
        self.assertEqual(len(self.client.calls),count);self.assertFalse(self.b.calls)

    def test_changed_manifest_invalidates_preparation_even_before_tk_event(self):
        d=self.review(False);d.editor.insert('end',' ');d.apply()
        # Insignificant formatting does not change selected semantics.
        self.assertTrue(self.c.workspace.get());self.review(False);d=self.c.workspace_review
        altered=deepcopy(self.sources);altered[0]['label']='Changed'
        d.editor.delete('1.0','end');d.editor.insert('1.0',json.dumps(altered));d.apply()
        self.assertIsNone(d.prepared);self.assertFalse(d.closed)

    def test_changed_values_while_prepare_pending_are_not_applied(self):
        self.c.review_workspace();d=self.c.workspace_review;d.withdraw();d.editor.delete('1.0','end');d.editor.insert('1.0',json.dumps(self.sources));self.window.update()
        d.prepare();d.variables['tool_calls'].set('1');self.drain()
        self.assertIsNone(d.prepared);self.assertIn('Draft changed',d.message.get())

    def test_foreign_preparation_is_not_usable(self):
        self.c.review_workspace();d=self.c.workspace_review;d.withdraw();d.editor.delete('1.0','end');d.editor.insert('1.0',json.dumps(self.sources));self.window.update();d.prepare()
        self.client.result['memory_command_results'][0]['readback']['selection']['scope']['chat_id']=self.b.b.c.b
        self.drain();self.assertIsNone(d.prepared);self.assertFalse(self.c.workspace.get())

    def test_close_or_chat_change_during_review_does_not_attach(self):
        d=self.review(False);self.choose(self.b.b.c.b);d.apply();self.assertFalse(self.c.workspace.get())
        d.destroy();self.choose(self.b.b.c.a);self.assertFalse(self.c.workspace.get())

    def test_per_chat_selection_and_stale_owner_require_fresh_review(self):
        self.review();self.choose(self.b.b.c.b);self.assertFalse(self.c.workspace.get());self.choose(self.b.b.c.a);self.assertTrue(self.c.workspace_ready())
        self.host.owner['owner_id']='new-owner';self.c.controls();self.assertFalse(self.c.workspace_ready())
        self.text();before=len(self.client.calls);self.c.send(True);self.assertEqual(len(self.client.calls),before)

    def test_queue_freezes_selection_route_and_limits_before_plan_return(self):
        self.review();self.text();self.c.route.set('Subscription');self.c.send(False)
        self.c.workspace.set(False);self.c.chat_state()['workspace_selection']['revision']=500
        self.drain();row=next(iter(self.c.chat_state()['rows'].values()))
        self.assertEqual(row['workspace_task']['selection_revision'],1);self.assertEqual(row['route_intent']['mode'],'openai_chatgpt');self.assertFalse(self.b.calls)

    def test_send_runs_selected_read_and_displays_only_accepted_original(self):
        self.review();self.b.script=lambda packet:proposal(read_call()) if len(self.b.calls)==1 else final('Chosen file answer')
        self.text();self.c.send(True);self.c.send(True);self.drain()
        self.assertEqual(len(self.b.calls),2);self.assertIn('Workspace answer accepted',self.c.message.get())
        self.assertIn('Chosen file answer',self.c.output.get('1.0','end'));self.assertIsNone(self.c.active)
        self.assertIn('run_workspace',[v['action'] for v in self.client.calls]);self.assertNotIn('run',[v['action'] for v in self.client.calls])
        entry=next(iter(self.c.chat_state()['rows']));self.c.queue.selection_set(entry);self.c.inspect_reader();self.drain()
        evidence=self.c.chat_state()['workspace_views'][entry]['call_evidence'];self.assertEqual(evidence[0]['status'],'saved')
        h=self.b.b.c.catalog.open_history(self.b.b.c.a);ref=evidence[0]['result_reference'];event=h.read(ref['event_id'],ref['event_hash'])
        self.assertEqual(event['kind'],'chat_workspace_result');self.assertEqual(len(self.b.calls),2)

    def test_duplicate_enqueue_and_unknown_ack_never_autorun(self):
        self.review();self.text();self.c.send(True);self.one()
        self.client.result['memory_command_results'][0]['readback']['queued_now']=False;self.drain();self.assertFalse(self.b.calls)
        self.text('Second');self.c.send(True);self.one();self.client.result={'terminal':False};self.drain()
        self.assertIsNotNone(self.c.chat_state()['outstanding']);self.assertFalse(self.b.calls)
        self.host.refresh();self.drain();self.choose(self.b.b.c.a);self.c.inspect_queue(0);self.drain()
        self.assertIsNone(self.c.chat_state()['outstanding']);self.assertFalse(self.b.calls)

    def test_external_queue_requires_review_before_run_and_not_recorded_is_scoped(self):
        row=self.b.enqueue(selection=self.selection);self.c.inspect_queue(0);self.drain();self.c.queue.selection_set(row['entry_id']);self.c.controls()
        self.assertEqual(self.c.run_button['text'],'Review workspace');self.c.run_selected();self.drain();self.assertFalse(self.b.calls)
        self.assertEqual(self.c.run_button['text'],'Run workspace');self.assertIn('NOT VERIFIED',self.c.output.get('1.0','end'))
        self.assertEqual(self.c.chat_state()['workspace_views'][row['entry_id']]['pending_calls'],0)
        self.c.run_selected();self.drain();self.assertEqual(len(self.b.calls),1)

    def test_run_timeout_and_exact_active_cancel_target(self):
        row=self.queue();start=self.client.start;seen=[]
        def hold(command,**kw):
            seen.append(kw);self.client.pending={};self.client.hold=True
        with patch.object(self.client,'start',side_effect=hold):self.c.run_selected()
        self.assertEqual(seen,[{'receipt_timeout':135}]);self.assertIn('may be running',self.host.status.get())
        self.c.cancel_run();self.assertEqual(self.c.cancel_client.calls[-1]['entry_id'],row['entry_id'])
        self.assertEqual(self.c.cancel_client.calls[-1]['chat_id'],self.b.b.c.a)

    def test_selection_change_after_enqueue_leaves_original_queued(self):
        self.review();self.text();self.c.send(True);self.one();self.choose(self.b.b.c.b);self.drain()
        self.assertFalse(self.b.calls);self.assertEqual(self.b.b.q.pending()['total'],1)

    def test_reopen_requires_fresh_queue_and_status_without_replay(self):
        row=self.queue();self.c.run_selected();self.drain();count=len(self.b.calls)
        self.host.submit('close');self.drain();self.host.open_catalog();self.drain();self.choose(self.b.b.c.a)
        self.assertFalse(self.c.rows_current());self.assertFalse(self.c.workspace_ready())
        self.c.inspect_queue(0);self.drain();self.c.queue.selection_set(row['entry_id']);self.c.inspect_reader();self.drain()
        self.assertIn('Workspace answer accepted',self.c.message.get());self.assertEqual(len(self.b.calls),count)
        self.c.read_reply(0);self.drain();self.assertIn('Workspace answer',self.c.output.get('1.0','end'))

    def test_wrong_source_revision_is_failure_with_visible_gap(self):
        row=self.queue();(self.b.b.d.workspace/'input.txt').write_text('changed')
        self.b.script=lambda _:proposal(read_call());self.c.run_selected();self.drain()
        self.assertIsNone(self.c.chat_state()['reply']);self.host.refresh();self.drain();self.choose(self.b.b.c.a)
        self.c.inspect_queue(0);self.drain();self.c.queue.selection_set(row['entry_id']);self.c.inspect_reader();self.drain()
        self.assertIn('1 unresolved calls',self.c.message.get());self.assertIn('Workspace failed',self.c.message.get());self.assertEqual(len(self.b.calls),1)
        self.assertIsNone(self.c.chat_state()['workspace_views'][row['entry_id']]['call_evidence'][0]['result_reference'])

    def test_staged_final_never_becomes_accepted_in_gui(self):
        row=self.queue();h=self.b.b.c.catalog.open_history(self.b.b.c.a);append=h._store.append
        def fail(*a,**kw):
            if a[1]=='chat_workspace_terminal':raise OSError('fixture accepted publication failure')
            return append(*a,**kw)
        with patch.object(h._store,'append',side_effect=fail):self.c.run_selected();self.drain()
        self.host.refresh();self.drain();self.host.submit('close');self.drain();self.host.open_catalog();self.drain();self.choose(self.b.b.c.a)
        self.c.inspect_queue(0);self.drain();self.c.queue.selection_set(row['entry_id']);self.c.inspect_reader();self.drain()
        self.assertIn('acceptance unconfirmed',self.c.message.get());self.assertIsNone(self.c.chat_state()['reply']);self.assertEqual(len(self.b.calls),1)

    def test_old_controller_retains_text_controls_and_no_workspace_forwarding(self):
        self.host.owner['capabilities']=[];self.c.controls()
        self.assertEqual(str(self.c.workspace_button['state']),'disabled');self.assertEqual(self.c.send_button['text'],'Send')
        self.c.workspace.set(True);self.text();count=len(self.client.calls);self.c.send(True);self.assertEqual(count,len(self.client.calls))

    def test_workspace_dialog_focus_and_close_are_local(self):
        d=self.review(False);count=len(self.client.calls)
        self.assertTrue(d.editor.bind('<Tab>'));self.assertTrue(d.output.bind('<Shift-Tab>'));self.assertTrue(d.bind('<Escape>'))
        self.assertTrue(self.c.workspace_check.bind('<Tab>'));self.assertTrue(self.c.workspace_button.bind('<Shift-Tab>'))
        self.host.destroy();self.assertTrue(d.closed);self.assertEqual(len(self.client.calls),count);self.assertFalse(self.b.calls)


if __name__=='__main__':unittest.main()
