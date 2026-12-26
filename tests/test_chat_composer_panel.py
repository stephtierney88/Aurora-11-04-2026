"""Composer requests retain scope, original identities and late drafts."""
import unittest
from pathlib import Path
import tempfile
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from tests import test_chat_workspace_panel as fixture
from aurora_recovery_panel import RecoveryReceiptClient


class ComposerTests(unittest.TestCase):
    def setUp(self):
        self.base=fixture.WorkspaceTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.base.load();self.base.choose(self.base.a)
        self.host=self.base.pane;self.c=self.host.composer;self.rt=self.base.base.rt

    def text(self,value):
        self.c.editor.delete('1.0','end');self.c.editor.insert('1.0',value);self.base.window.update()
    def drain(self):self.base.drain()
    def one(self):
        if self.host._after:self.host.after_cancel(self.host._after);self.host._after=None
        self.host.poll();self.base.window.update()

    def test_send_runs_once_and_reads_original_reply(self):
        self.text('Original draft');self.c.send(True);self.c.send(True);self.drain()
        self.assertEqual(len(self.base.base.base.calls),1)
        self.assertEqual(self.base.base.base.calls[0]['payload']['messages'],[dict(role='user',content='Original draft')])
        self.assertIn('Exact reply',self.c.output.get('1.0','end'))
        self.assertIn('Reply input:',self.c.output.get('1.0','end'))
        self.assertNotIn('Waiting',self.host.status.get())
        self.assertEqual(self.c.editor.get('1.0','end-1c'),'')
        self.assertEqual(next(iter(self.c.chat_state()['rows'].values()))['phase'],'responded')

    def test_queue_only_then_explicit_run(self):
        self.text('Queue me');self.c.send(False);self.drain();self.assertFalse(self.base.base.base.calls)
        entry=next(iter(self.c.chat_state()['rows']));self.c.queue.selection_set(entry);self.c.run_selected();self.drain()
        self.assertEqual(len(self.base.base.base.calls),1)
        self.c.run_selected();self.assertIsNone(self.host.pending)

    def test_drafts_follow_chat_and_late_enqueue_cannot_clear_new_draft(self):
        self.text('A draft');self.base.choose(self.base.b);self.text('B draft');self.base.choose(self.base.a)
        self.assertEqual(self.c.editor.get('1.0','end-1c'),'A draft')
        self.c.send(False);self.one()  # enqueue has executed; receipt still pending
        self.text('New A draft');self.drain()
        self.assertEqual(self.c.editor.get('1.0','end-1c'),'New A draft')
        self.base.choose(self.base.b);self.assertEqual(self.c.editor.get('1.0','end-1c'),'B draft')

    def test_selection_change_before_enqueue_aborts_send(self):
        self.text('A');self.c.send(True);self.base.choose(self.base.b);self.drain()
        self.assertFalse(self.base.base.base.calls)
        self.assertFalse(self.base.base.base.catalog.open_inputs(self.base.a).inspect()['entries'])

    def test_selection_change_after_enqueue_does_not_run_other_chat(self):
        self.text('A');self.c.send(True);self.one();self.base.choose(self.base.b);self.drain()
        self.assertFalse(self.base.base.base.calls)
        self.assertEqual(self.base.base.base.catalog.open_inputs(self.base.a).pending()['total'],1)
        self.base.choose(self.base.a);self.assertIn('Selection changed',self.c.message.get())

    def test_explicit_route_and_context_do_not_change_global_preferences(self):
        h=self.base.base.base.catalog.open_history(self.base.a)
        h.save_context(dict(instructions='KEEP',references=[]),expected_version=h.context()['version'],request_id='saved')
        self.host.inspect_selected();self.drain();self.c.use_context.set(True);self.c.route.set('Subscription')
        before=deepcopy(self.base.base.base.state);self.text('Use selected snapshot');self.c.send(True);self.drain()
        packet=self.base.base.base.calls[-1];self.assertEqual(packet['auth']['mode'],'openai_chatgpt')
        self.assertEqual(packet['payload']['messages'][0],dict(role='system',content='KEEP'))
        self.assertEqual(before,self.base.base.base.state)

    def test_missing_selected_context_does_not_queue(self):
        self.c.use_context.set(True);self.text('A');before=len(self.base.client.calls);self.c.send(True)
        self.assertEqual(len(self.base.client.calls),before)
        self.assertIn('Inspect a saved',self.c.message.get())

    def test_lost_enqueue_ack_blocks_resend_then_exact_queue_inspection_resolves(self):
        self.text('Once');self.c.send(True);self.one();self.base.client.result=dict(terminal=False)
        self.drain();state=self.c.chat_state();self.assertIsNotNone(state['outstanding']);self.assertFalse(self.base.base.base.calls)
        self.host.refresh();self.drain();self.base.choose(self.base.a)
        before=len(self.base.client.calls);self.c.send(True);self.assertEqual(len(self.base.client.calls),before)
        self.c.inspect_queue(0);self.drain();self.assertIsNone(self.c.chat_state()['outstanding'])
        self.assertEqual(self.c.editor.get('1.0','end-1c'),'')
        self.assertEqual(len(self.base.base.base.catalog.open_inputs(self.base.a).inspect()['entries']),1)
        self.assertFalse(self.base.base.base.calls)

    def test_failed_run_keeps_input_for_inspection_without_auto_retry(self):
        self.rt.SEND_TO_MODEL=False;self.text('Paused');self.c.send(True);self.drain()
        self.assertFalse(self.base.base.base.calls);self.assertIsNone(self.c.active)
        self.assertEqual(self.base.base.base.catalog.open_inputs(self.base.a).pending()['total'],1)

    def test_duplicate_enqueue_receipt_never_autoruns(self):
        self.text('Once');self.c.send(True);self.one()
        view=self.base.client.result['memory_command_results'][0]['readback'];view['queued_now']=False;view['duplicate_suppressed']=True
        self.drain();self.assertFalse(self.base.base.base.calls);self.assertIn('Duplicate suppressed',self.c.message.get())

    def test_reply_pages_are_bounded_and_exact(self):
        self.rt.perform_model_http_request=lambda p,t:(SimpleNamespace(status_code=200,json=lambda:{'choices':[{'message':{'content':'Z'*3000}}]}),'api_key','fixture')
        self.text('Long');self.c.send(True);self.drain();self.assertEqual(self.c.chat_state()['next_reply'],2048)
        self.c.read_reply(2048);self.drain();self.assertIsNone(self.c.chat_state()['next_reply'])
        self.assertIn('2048–3000',self.c.output.get('1.0','end'))

    def test_cancel_targets_original_run_after_selection_change(self):
        # Keep a real Run receipt pending, then inspect the cancellation envelope.
        self.text('A');self.c.send(True);self.one();self.one()
        self.assertEqual(self.host.pending['action'],'run');scope=deepcopy(self.c.active['scope']);entry=self.c.active['entry_id']
        self.base.choose(self.base.b);self.c.cancel_run()
        command=self.c.cancel_client.calls[-1]
        self.assertEqual(command,dict(action='cancel_run',**scope,entry_id=entry))
        self.assertNotEqual(command['chat_id'],self.base.b)
        self.drain()


class ReceiptTimeoutTests(unittest.TestCase):
    def test_long_run_receipt_window_and_legacy_default(self):
        with tempfile.TemporaryDirectory(prefix='aurora-receipt350-') as directory:
            now=[100];calls=[]
            def send(command):
                calls.append(command);return dict(client_id='fixture',request_id='r',message_id='m')
            client=RecoveryReceiptClient(Path(directory),send,clock=lambda:now[0])
            client.start('RUN',receipt_timeout=75);now[0]=121
            self.assertIsNone(client.poll());now[0]=176;self.assertFalse(client.poll()['terminal'])
            client.start('READ');now[0]=197;self.assertFalse(client.poll()['terminal'])
            for timeout in (0,-1,151,float('nan'),True):
                with self.assertRaises(ValueError):client.start('BAD',receipt_timeout=timeout)
            self.assertEqual(calls,['RUN','READ'])


if __name__=='__main__':unittest.main()
