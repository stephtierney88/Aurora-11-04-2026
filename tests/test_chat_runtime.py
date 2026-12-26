"""Scoped text execution using real stores, recovery, receipt and model-slot owners."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_runtime import prepare_plan, run_input
from aurora_chat_settings import KEYS
from aurora_runtime_work import CancellationDomain, BoundedModelIO, WorkCancelled
from aurora_settings_registry import resolve_setting_definition


class ChatRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='aurora-chat-runtime345-')
        self.root=Path(self.tmp.name);legacy=self.root/'legacy';legacy.mkdir()
        self.catalog=ChatCatalog(self.root/'catalog',legacy_root=legacy,allow_settings=True)
        self.a=self.catalog.create('A',request_id='a')['chat']['chat_id']
        self.b=self.catalog.create('B',request_id='b')['chat']['chat_id']
        self.q=self.catalog.open_inputs(self.a);self.calls=[];self.locked=set();self.authorized=True
        values={'auth.mode':'api_key','auth.subscription_policy':'legacy','model.text':'fixture',
            'model.vision':'vision','model.reasoning':'reason','model.transport':'chat_completions',
            'inference.service_tier':'regular','inference.reasoning_effort':'high',
            'inference.verbosity':'medium','inference.temperature':.25}
        self.state={'locks':{}}
        for key,value in values.items():
            target=self.state;path=resolve_setting_definition(key).state_path
            for part in path[:-1]:target=target.setdefault(part,{})
            target[path[-1]]=value
        def unlocked(key,*_):
            if key in self.locked:raise ValueError('locked '+key)
        self.runtime=SimpleNamespace(SETTINGS_TRANSACTION_LOCK=threading.RLock(),MODEL_TURN_LOCK=threading.RLock(),
            MODEL_WORK=CancellationDomain(),MODEL_IO=BoundedModelIO(),API_KEY='test-synthetic-key',
            is_agent_running=lambda:True,SEND_TO_MODEL=True,ENABLE_MODEL_RESPONSES=True,
            is_operator_authorized=lambda:self.authorized,validate_message_route_permission=lambda route:None,
            build_registered_settings_runtime_state=lambda:deepcopy(self.state),require_runtime_setting_unlocked=unlocked,
            supports_temperature_override=lambda m:True,supports_reasoning_effort=lambda m:True,
            supports_model_verbosity=lambda m:True,uses_max_completion_tokens=lambda m:False,
            service_runtime_control_during_model_wait=lambda:None,
            perform_model_http_request=self.transport)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.catalog.close()
        deadline=time.monotonic()+3
        while self.runtime.MODEL_IO.busy and time.monotonic()<deadline:time.sleep(.01)
        self.assertFalse(self.runtime.MODEL_IO.busy)
        self.tmp.cleanup();self.assertFalse(self.root.exists())

    def transport(self,packet,token):
        self.calls.append(deepcopy(packet));token.check()
        return SimpleNamespace(status_code=200,json=lambda:{'model':'returned-fixture','choices':[{'message':{'content':'Exact reply\n'}}]}),packet['auth']['mode'],'fixture'

    def enqueue(self, chat=None, request='one', text='Exact input\n', overrides=None):
        chat=chat or self.a;plan=prepare_plan(self.runtime,self.catalog,chat,request_overrides=overrides)
        q=self.catalog.open_inputs(chat);identity=dict(client_id='fixture',request_id=request,message_id=request)
        receipt=q.enqueue(text,identity=identity,plan=plan)['receipt']
        return receipt,plan,identity

    def run_one(self, receipt, chat=None):
        return run_input(self.runtime,self.catalog,chat or self.a,receipt['entry_id'],receipt['version'])

    def test_plan_captures_real_registry_without_changing_defaults(self):
        before=deepcopy(self.state);plan=prepare_plan(self.runtime,self.catalog,self.a)
        self.assertEqual(set(plan.to_dict()['effective']),KEYS)
        self.assertEqual(self.state,before);self.assertFalse(self.calls)

    def test_success_is_durable_and_scoped_without_global_context_or_commands(self):
        row,_,_=self.enqueue();before=deepcopy(self.state);result=self.run_one(row)
        self.assertEqual(result['output_text'],'Exact reply\n');self.assertEqual(result['input']['phase'],'responded')
        self.assertEqual(result['command_execution'],'not_enabled');self.assertEqual(result['scope']['chat_id'],self.a)
        self.assertEqual(self.calls[0]['payload']['messages'],[{'role':'user','content':'Exact input\n'}])
        self.assertEqual(self.state,before);self.assertFalse(self.q.inspect()['runtime_activation'])
        h=self.catalog.open_history(self.a);event=h.read(result['response']['event_id'],result['response']['event_hash'])
        self.assertEqual(event['payload']['row']['content'],'Exact reply\n')
        self.assertEqual(h.inspect()['turns'][0]['phase'],'responded')

    def test_second_turn_uses_only_this_chats_verified_pair(self):
        row,_,_=self.enqueue();self.run_one(row)
        b,_,_=self.enqueue(self.b,text='PRIVATE_B');self.run_one(b,self.b)
        row,_,_=self.enqueue(request='two',text='follow-up');r=self.run_one(row)
        self.assertEqual([m['content'] for m in self.calls[-1]['payload']['messages']],['Exact input\n','Exact reply\n','follow-up'])
        self.assertEqual(len(r['context']['sources']),2);self.assertNotIn('PRIVATE_B',str(r))

    def test_duplicate_stale_and_responded_inputs_never_resend(self):
        row,plan,identity=self.enqueue();self.run_one(row)
        duplicate=self.q.enqueue('Exact input\n',identity=identity,plan=plan)
        self.assertTrue(duplicate['duplicate_suppressed']);self.assertFalse(duplicate['queued_now'])
        for receipt in (row,duplicate['receipt']):
            with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(receipt)
        self.assertEqual(len(self.calls),1)

    def test_fifo_and_shared_runtime_busy_leave_queue_intact(self):
        first,_,_=self.enqueue();second,_,_=self.enqueue(request='two')
        with self.assertRaises(ChatCatalogBlocked):self.run_one(second)
        self.runtime.MODEL_TURN_LOCK.acquire()
        try:
            with self.runtime.MODEL_WORK.scope():
                with self.assertRaises(ChatCatalogBlocked):self.run_one(first)
        finally:self.runtime.MODEL_TURN_LOCK.release()
        self.assertEqual(self.q.pending()['total'],2);self.assertFalse(self.calls)

    def test_pause_and_authorization_stop_before_claim(self):
        row,_,_=self.enqueue();self.runtime.SEND_TO_MODEL=False
        with self.assertRaises(WorkCancelled):self.run_one(row)
        self.runtime.SEND_TO_MODEL=True;self.authorized=False
        with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertEqual(self.q.pending()['total'],1);self.assertFalse(self.calls)

    def test_frozen_subscription_route_and_model_survive_later_preferences(self):
        row,_,_=self.enqueue(overrides={'auth.mode':'openai_chatgpt','model.text':'frozen-model'})
        state=self.catalog.settings.inspect(self.a)
        self.catalog.settings.save(self.a,{'auth.mode':'api_key','model.text':'new-model'},expected_version=state['version'],request_id='edit')
        result=self.run_one(row)
        self.assertEqual(self.calls[0]['auth']['mode'],'openai_chatgpt')
        self.assertEqual(self.calls[0]['payload']['model'],'frozen-model')
        self.assertEqual(result['input']['route_intent']['mode'],'openai_chatgpt')

    def test_current_locks_still_block_frozen_overrides(self):
        row,_,_=self.enqueue(overrides={'model.text':'other'});self.locked.add('models')
        with self.assertRaises(ValueError):self.run_one(row)
        self.assertFalse(self.calls);self.assertEqual(self.q.pending()['total'],1)

    def test_unsupported_transport_and_capacity_leave_input_queued(self):
        row,_,_=self.enqueue(overrides={'model.transport':'responses'})
        with self.assertRaisesRegex(ValueError,'Responses'):self.run_one(row)
        self.assertEqual(self.q.pending()['total'],1)
        self.q.cancel(row['entry_id'],row['version']);row,_,_=self.enqueue(request='next')
        with patch('aurora_chat_runtime.MAX_REQUEST_BYTES',1):
            with self.assertRaisesRegex(ValueError,'KiB'):self.run_one(row)
        self.assertEqual(self.q.pending()['total'],1);self.assertFalse(self.calls)
        with patch('aurora_chat_runtime.MAX_EVENTS',1):
            with self.assertRaisesRegex(ValueError,'complete turn'):self.run_one(row)
        self.assertEqual(self.q.pending()['total'],1);self.assertFalse(self.calls)

    def test_http_failure_requires_explicit_uncertain_retry(self):
        row,_,_=self.enqueue()
        self.runtime.perform_model_http_request=lambda p,t:(SimpleNamespace(status_code=503),'api_key','fixture')
        with self.assertRaisesRegex(ChatCatalogBlocked,'503'):self.run_one(row)
        failed=self.q.inspect()['entries'][0];self.assertEqual(failed['phase'],'failed')
        self.assertTrue(failed['request_started']);self.assertEqual(self.q.pending()['total'],0)
        with self.assertRaises(ValueError):self.q.retry(failed['entry_id'],failed['version'])
        retried=self.q.retry(failed['entry_id'],failed['version'],allow_uncertain=True)
        self.runtime.perform_model_http_request=self.transport;self.run_one(retried)
        self.assertEqual(len(self.calls),1);self.assertEqual(self.q.inspect()['entries'][0]['attempt'],2)

    def test_wrong_route_never_publishes_response(self):
        row,_,_=self.enqueue()
        self.runtime.perform_model_http_request=lambda p,t:(SimpleNamespace(status_code=200),'openai_chatgpt','fixture')
        with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertFalse(self.catalog.open_history(self.a).inspect()['turns'][0]['response_recorded'])

    def test_empty_answer_never_reports_response_success(self):
        row,_,_=self.enqueue()
        self.runtime.perform_model_http_request=lambda p,t:(SimpleNamespace(status_code=200,json=lambda:{'choices':[{'message':{'content':'  '}}]}),'api_key','fixture')
        with self.assertRaises(ValueError):self.run_one(row)
        self.assertFalse(self.catalog.open_history(self.a).inspect()['turns'][0]['response_recorded'])

    def test_owner_close_during_transport_does_not_accept_late_answer(self):
        row,_,_=self.enqueue()
        def close(p,t):self.catalog.close();return self.transport(p,t)
        self.runtime.perform_model_http_request=close
        with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.catalog=ChatCatalog(self.root/'catalog',legacy_root=self.root/'legacy',allow_settings=True)
        self.q=self.catalog.open_inputs(self.a)
        self.assertEqual(self.q.pending()['total'],0);self.assertEqual(self.q.inspect()['entries'][0]['phase'],'uncertain')
        self.assertFalse(self.catalog.open_history(self.a).inspect()['turns'][0]['response_recorded'])

    def test_history_write_failure_before_submit_sends_nothing(self):
        row,_,_=self.enqueue();h=self.catalog.open_history(self.a);publish=h._publish_event
        def fail(state,kind,payload,key,operation):
            if kind=='chat_turn_delivery' and payload['evidence']['phase']=='submitted':raise OSError('fixture journal failure')
            return publish(state,kind,payload,key,operation)
        with patch.object(h,'_publish_event',side_effect=fail):
            with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertFalse(self.calls);self.assertEqual(self.q.pending()['total'],0)
        self.assertNotEqual(self.q.inspect()['entries'][0]['phase'],'responded')

    def test_recovery_write_failure_before_submit_sends_nothing(self):
        row,_,_=self.enqueue();original=self.q._recovery.delivery
        def fail(refs,phase,*args):
            if phase=='submitted':raise OSError('fixture recovery failure')
            return original(refs,phase,*args)
        with patch.object(self.q._recovery,'delivery',side_effect=fail):
            with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertFalse(self.calls);self.assertTrue(self.q.faulted)

    def test_late_cancellation_discards_result_and_does_not_requeue(self):
        row,_,_=self.enqueue();entered=threading.Event();release=threading.Event()
        def blocked(p,t):
            entered.set();self.assertTrue(release.wait(2));return self.transport(p,t)
        self.runtime.perform_model_http_request=blocked
        def control():
            if entered.is_set():self.runtime.MODEL_WORK.cancel('fixture cancel');release.set()
        self.runtime.service_runtime_control_during_model_wait=control
        try:
            with self.assertRaises(WorkCancelled):self.run_one(row)
        finally:release.set()
        self.assertEqual(self.q.inspect()['entries'][0]['phase'],'cancelled')
        self.assertEqual(self.q.pending()['total'],0)
        self.assertFalse(self.catalog.open_history(self.a).inspect()['turns'][0]['response_recorded'])

    def test_changed_history_while_inflight_rejects_stale_result(self):
        row,_,_=self.enqueue();other,_,_=self.enqueue(request='other',text='later input')
        def change(p,t):
            self.catalog.open_history(self.a).record_input(other['entry_id'],other['version'])
            return self.transport(p,t)
        self.runtime.perform_model_http_request=change
        with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertFalse(self.catalog.open_history(self.a).inspect()['turns'][0]['response_recorded'])

    def test_response_publication_failure_never_reports_success(self):
        row,_,_=self.enqueue();h=self.catalog.open_history(self.a)
        with patch.object(h,'record_response',side_effect=OSError('fixture response disk failure')):
            with self.assertRaises(OSError):self.run_one(row)
        self.assertEqual(len(self.calls),1);self.assertEqual(self.q.inspect()['entries'][0]['phase'],'failed')

    def test_committed_claim_with_lost_ack_faults_owner_and_never_replays(self):
        row,_,_=self.enqueue();publish=self.q._recovery._publish
        def lost_ack(*args,**kwargs):publish(*args,**kwargs);raise OSError('claim ack lost')
        with patch.object(self.q._recovery,'_publish',side_effect=lost_ack):
            with self.assertRaises(OSError):self.run_one(row)
        self.assertTrue(self.q.faulted);self.assertFalse(self.calls)
        self.catalog.close();self.catalog=ChatCatalog(self.root/'catalog',legacy_root=self.root/'legacy',allow_settings=True)
        self.q=self.catalog.open_inputs(self.a)
        self.assertEqual(self.q.pending()['total'],0);self.assertEqual(self.q.inspect()['entries'][0]['phase'],'uncertain')

    def test_committed_response_receipt_with_lost_ack_stays_inspectable_without_resend(self):
        row,plan,identity=self.enqueue();h=self.catalog.open_history(self.a);publish=h._publish_event
        def lost_ack(state,kind,payload,key,operation):
            result=publish(state,kind,payload,key,operation)
            if kind=='chat_turn_delivery' and payload['evidence']['phase']=='responded':raise OSError('receipt ack lost')
            return result
        with patch.object(h,'_publish_event',side_effect=lost_ack):
            with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertEqual(len(self.calls),1)
        self.assertTrue(h.inspect()['turns'][0]['response_recorded'])
        self.assertNotEqual(self.q.inspect()['entries'][0]['phase'],'responded')
        self.assertTrue(self.q.enqueue('Exact input\n',identity=identity,plan=plan)['duplicate_suppressed'])
        self.assertEqual(self.q.pending()['total'],0)

    def test_reopen_preserves_response_and_never_replays_pending(self):
        row,_,_=self.enqueue();result=self.run_one(row);pending,_,_=self.enqueue(request='waiting')
        self.catalog.close();self.catalog=ChatCatalog(self.root/'catalog',legacy_root=self.root/'legacy',allow_settings=True)
        self.q=self.catalog.open_inputs(self.a)
        self.assertEqual(self.q.pending()['total'],0)
        self.assertEqual(self.q.inspect()['entries'][-1]['phase'],'held')
        h=self.catalog.open_history(self.a)
        self.assertEqual(h.read(result['response']['event_id'],result['response']['event_hash'])['payload']['row']['content'],'Exact reply\n')
        with self.assertRaises(ValueError):self.run_one(pending)
        self.assertEqual(len(self.calls),1)


if __name__=='__main__':unittest.main()
