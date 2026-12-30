"""Exact metadata jumps, explicit body reads and acknowledgement boundaries."""
from unittest import TestCase
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_history_panel import PAGE
from aurora_chat_runtime import prepare_plan
from aurora_runtime_work import WorkCancelled
from tests import test_chat_workspace_panel as fixtures
from tests.offline_chat_pressure import seed


class RecoveryLinkTests(TestCase):
    def setUp(self):
        self.b=fixtures.WorkspaceTests()
        self.b.setUp()
        self.addCleanup(self.b.doCleanups)
        self.b.load();self.b.choose(self.b.a)
        self.host=self.b.pane
        self.runtime=self.b.base.base
        self.h=self.runtime.catalog.open_history(self.b.a)
        self.history=self.host.history
        self.log=self.b.client.calls

    def overview(self):
        d=self.host.open_recovery()
        d.withdraw();d.refresh.invoke();self.b.drain()
        self.assertIsNotNone(d.page,self.host.status.get())
        return d

    def test_one_page_locates_event_481_without_loading_body_or_changing_filter(self):
        seed(self.h,480,16000)
        d=self.overview()
        link=d.selected()['history_link']
        self.assertEqual(link['sequence'],481)
        start=len(self.log)
        d.locate_button.invoke();self.b.drain()
        self.assertEqual([v['action'] for v in self.log[start:]],['history'])
        self.assertEqual((self.log[-1]['after'],self.log[-1]['limit']),(480,PAGE))
        self.assertEqual(self.host.tabs.select(),str(self.history))
        self.assertIsNone(self.host.recovery_view)
        self.assertEqual(self.history.mode.get(),'Messages')
        self.assertEqual(self.history.selected()['event_hash'],link['event_hash'])
        self.assertEqual(self.history.tree.selection(),(link['event_id'],))
        self.assertFalse(self.history.view()['loaded'])
        self.assertNotIn('Offline revision',self.history.text.get('1.0','end'))
        self.assertIn('alongside messages',self.history.status.get())
        self.history.read_button.invoke();self.b.drain()
        self.assertEqual(self.log[-1]['action'],'read_original')
        self.assertEqual(self.log[-1]['event_hash'],link['event_hash'])
        self.assertEqual(len(self.history.view()['body']),2048)
        self.assertIn('Offline revision 480',self.history.view()['body'])
        self.history.filter_changed()
        self.assertIsNone(self.history.selected())
        self.assertFalse(self.history.view()['loaded'])
        self.assertFalse(self.runtime.calls)

    def test_exact_reply_after_append_remains_metadata_until_read(self):
        self.runtime.run_one(self.runtime.enqueue()[0])
        d=self.overview()
        link=d.selected()['history_link']
        self.assertEqual(link['kind'],'chat_response_original')
        self.h.save_context(dict(instructions='later',references=[]),request_id='later',
                            expected_version=self.h.context()['version'])
        d.locate_button.invoke();self.b.drain()
        self.assertEqual(self.history.selected()['event_id'],link['event_id'])
        self.assertNotIn('Exact reply',self.history.text.get('1.0','end'))
        self.history.read_original(0);self.b.drain()
        self.assertEqual(self.history.view()['body'],'Exact reply\n')
        self.assertEqual(len(self.runtime.calls),1)

    def test_queued_only_has_no_fabricated_link(self):
        self.runtime.enqueue()
        d=self.overview()
        self.assertFalse(d.selected().get('history_link'))
        self.assertIn('disabled',d.locate_button.state())
        count=len(self.log)
        d.locate()
        self.assertEqual(count,len(self.log))
        self.assertFalse(self.runtime.calls)

    def test_wrong_reference_cannot_load_neighbor(self):
        self.runtime.run_one(self.runtime.enqueue()[0])
        d=self.overview()
        link=d.selected()['history_link']
        d.locate_button.invoke()
        body=self.b.client.result['memory_command_results'][0]['readback']
        body['entries'][link['sequence']-1]['event_hash']='0'*64
        self.b.drain()
        self.assertIn('Linked event',self.host.status.get())
        self.assertIsNone(self.history.selected())
        self.assertFalse(self.history.view()['loaded'])
        self.assertIn('No fallback',self.history.status.get())
        self.assertEqual(self.log[-1]['action'],'history')
        self.assertEqual(len(self.runtime.calls),1)

    def test_late_click_does_not_jump_after_switching_chats_and_back(self):
        self.runtime.run_one(self.runtime.enqueue()[0])
        d=self.overview()
        self.b.client.hold=True
        d.locate_button.invoke()
        self.b.choose(self.b.b);self.b.choose(self.b.a)
        self.b.client.hold=False
        self.b.drain()
        self.assertIsNone(self.history.selected())
        self.assertIsNone(self.history._location)
        self.assertIn('Selection changed',self.history.status.get())
        self.assertFalse(self.history.view()['loaded'])
        self.assertEqual(len(self.runtime.calls),1)

    def test_wrong_overview_link_fails_before_navigation(self):
        self.runtime.run_one(self.runtime.enqueue()[0])
        d=self.host.open_recovery();d.withdraw()
        d.refresh.invoke()
        result=self.b.client.result['memory_command_results'][0]['readback']
        result['rows'][0]['history_link']['event_hash']='0'*64
        self.b.drain()
        self.assertIsNone(d.page)
        self.assertIn('disabled',d.locate_button.state())
        self.assertIn('differs',self.host.status.get())
        self.assertEqual(len(self.runtime.calls),1)

    def test_missing_terminal_ack_retains_explicit_uncertain_retry_only(self):
        row=self.runtime.enqueue()[0]
        publish=self.h._publish_event
        def lose_ack(state,kind,payload,key,operation):
            saved=publish(state,kind,payload,key,operation)
            if kind=='chat_turn_delivery' and payload['evidence']['phase']=='responded':
                raise OSError('lost acknowledgement')
            return saved
        with patch.object(self.h,'_publish_event',side_effect=lose_ack):
            with self.assertRaises(ChatCatalogBlocked):self.runtime.run_one(row)
        self.runtime.q.close()
        d=self.overview()
        self.assertEqual(d.selected()['status'],'response_gap')
        self.assertEqual(d.selected()['conflict'],'response_unacknowledged')
        self.assertEqual(d.selected()['history_link']['kind'],'chat_response_original')
        d.destroy()
        channel=self.runtime.q=self.runtime.catalog.open_inputs(self.b.a)
        uncertain_bytes=channel.path.read_bytes()
        prior=channel.inspect()['entries'][0]
        self.assertEqual(prior['phase'],'uncertain')
        with self.assertRaises(ValueError):channel.retry(prior['entry_id'],prior['version'])
        retry=channel.retry(prior['entry_id'],prior['version'],allow_uncertain=True)
        self.assertEqual(len(self.runtime.calls),1)
        self.runtime.run_one(retry)
        d=self.overview()
        self.assertEqual(d.selected()['status'],'response_confirmed')
        self.assertEqual(d.selected()['attempt'],2)
        self.assertEqual(len(self.runtime.calls),2)
        d.destroy()
        channel.close()
        channel.path.write_bytes(uncertain_bytes)
        d=self.overview()
        self.assertEqual(d.selected()['conflict'],'later_attempt')
        current=self.runtime.catalog.open_inputs(self.b.a)
        earlier=current.inspect()['entries'][0]
        with self.assertRaisesRegex(ChatCatalogBlocked,'later_attempt'):
            current.retry(earlier['entry_id'],earlier['version'],allow_uncertain=True)
        self.assertFalse(current.pending()['total'])
        self.assertEqual(len(self.runtime.calls),2)

    def cancel_during_lookup(self,domain,operation):
        from aurora_chat_history import existing_history_state
        token=domain.current()
        results=[]
        def late(*args,**kw):
            value=existing_history_state(*args,**kw)
            results.append(domain.cancel_if_current(token,'during history verification'))
            return value
        before=self.runtime.q.inspect()
        with patch('aurora_chat_history.existing_history_state',late),self.assertRaises(WorkCancelled):
            operation()
        self.assertEqual(results,[True])
        self.assertEqual(self.runtime.q.inspect(),before)
        self.assertFalse(self.runtime.calls)
        self.assertIsNot(domain.current(),token)

    def test_command_cancel_during_new_admission_preserves_queue_and_future_input(self):
        f=self.b.base
        plan=prepare_plan(f.rt,self.runtime.catalog,self.b.a).to_dict()
        fields=dict(chat_id=self.b.a,plan=plan,text='New',
            identity=dict(client_id='guard',request_id='one',message_id='one'))
        self.cancel_during_lookup(f.rt.COMMAND_WORK,lambda:f.call('enqueue',**fields))
        self.assertTrue(f.call('enqueue',**fields)['readback']['queued_now'])
        self.assertTrue(f.call('enqueue',**fields)['readback']['duplicate_suppressed'])
        self.assertEqual(self.runtime.q.pending()['total'],1)

    def test_command_cancel_during_requeue_cannot_consume_a_new_attempt(self):
        f=self.b.base
        row=self.runtime.enqueue()[0]
        old=self.runtime.q.cancel(row['entry_id'],row['version'])
        fields=dict(chat_id=self.b.a,entry_id=old['entry_id'],version=old['version'],allow_uncertain=False)
        self.cancel_during_lookup(f.rt.COMMAND_WORK,lambda:f.call('retry_input',**fields))
        self.assertEqual(f.call('retry_input',**fields)['readback']['attempt'],2)
        self.assertFalse(f.call('retry_input',**fields)['success'])
        self.assertFalse(self.runtime.calls)

    def test_model_cancel_during_claim_keeps_the_fifo_and_same_generation_evidence(self):
        first=self.runtime.enqueue()[0]
        self.runtime.enqueue(request='second')
        self.cancel_during_lookup(self.runtime.runtime.MODEL_WORK,lambda:self.runtime.run_one(first))
        self.assertEqual(self.runtime.q.pending()['entries'][0]['entry_id'],first['entry_id'])
        self.runtime.run_one(first)
        self.assertEqual(len(self.runtime.calls),1)
        self.assertEqual(self.runtime.q.pending()['total'],1)

    def test_narrow_keyboard_jump_then_explicit_read(self):
        self.runtime.run_one(self.runtime.enqueue()[0])
        win=self.b.window;win.attributes('-alpha',0.0);win.geometry('880x660+25000+25000');win.deiconify()
        d=self.overview()
        d.attributes('-alpha',0.0);d.geometry('440x490+25000+25000');d.deiconify();win.update()
        for button in (d.goto,d.locate_button):
            self.assertTrue(button.winfo_ismapped())
            self.assertLessEqual(button.winfo_rootx()+button.winfo_width(),d.winfo_rootx()+d.winfo_width())
            self.assertLessEqual(button.winfo_rooty()+button.winfo_height(),d.winfo_rooty()+d.winfo_height())
        self.assertTrue(d.locate_button.winfo_rooty()>=d.goto.winfo_rooty()+d.goto.winfo_height()
            or d.locate_button.winfo_rootx()>=d.goto.winfo_rootx()+d.goto.winfo_width())
        d.locate_button.focus_force();win.update()
        d.locate_button.event_generate('<space>');self.b.drain()
        self.assertFalse(self.history.view()['loaded'])
        self.history.tree.focus_force();win.update()
        self.history.tree.event_generate('<Return>');self.b.drain()
        self.assertEqual(self.history.view()['body'],'Exact reply\n')
        self.assertEqual(len(self.runtime.calls),1)
        self.assertFalse(self.b.errors)
