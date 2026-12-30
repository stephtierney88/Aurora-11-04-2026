"""Guarded model/read/result/final orchestration and explicit controller entry."""
import ast
from copy import deepcopy
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_cli
from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_operator import encode_request, parse_arguments
from aurora_chat_reader import PROPOSAL_SCHEMA
from aurora_chat_reader_lifecycle import FINAL_SCHEMA, RESULT_PREFIX
from aurora_chat_reader_policy import history_reader_policy
from aurora_chat_reader_runtime import run_reader_input
from aurora_chat_runtime import prepare_plan
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_reader as fixtures
from tests import test_chat_operator as operators


def final(text='Reader answer'):return dict(schema=FINAL_SCHEMA,answer=text)
def proposal(calls):return dict(schema=PROPOSAL_SCHEMA,calls=calls)
def response(value):return SimpleNamespace(status_code=200,json=lambda:dict(model='synthetic',choices=[dict(message=dict(content=canonical(value).decode()))]))


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.b=fixtures.ReaderTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.rt=self.b.base.runtime;self.calls=self.b.base.calls;self.rt.perform_model_http_request=self.transport
        self.script=lambda packet:final();self.number=0

    def transport(self,packet,token):
        self.calls.append(deepcopy(packet));token.check()
        return response(self.script(packet)),packet['auth']['mode'],'fixture359'

    def enqueue(self,*,limits=None,overrides=None,context=None,text='Find my old constraint'):
        self.number+=1;identity=dict(client_id='runtime359',request_id=str(self.number),message_id=str(self.number))
        plan=prepare_plan(self.rt,self.b.owner,self.b.chat,request_overrides=overrides)
        result=self.b.q.enqueue(text,identity=identity,plan=plan,context=context,reader_policy=history_reader_policy(limits=limits))
        return result['receipt'],plan,identity

    def run_one(self,row,**kw):return run_reader_input(self.rt,self.b.owner,self.b.chat,row['entry_id'],row['version'],**kw)
    def results(self,packet):
        return [json.loads(m['content'][len(RESULT_PREFIX):]) for m in packet['payload']['messages'] if m['content'].startswith(RESULT_PREFIX)]

    def test_three_round_reader_discovers_metadata_and_recovers_exact_original(self):
        source=self.b.seed();self.b.seed('FOREIGN_SECRET',chat=self.b.base.b)
        def script(packet):
            results=self.results(packet)
            if not results:return proposal([fixtures.page()])
            if len(results)==1:
                first=next(e for e in results[0]['entries'] if e['kind']=='chat_input_original')
                return proposal([fixtures.original(first)])
            return final(results[-1]['text'])
        self.script=script;row,_,_=self.enqueue();result=self.run_one(row)
        self.assertEqual(result['output_text'],'Rare constraint: preserve the blue triangle.')
        self.assertEqual(result['request_count'],3);self.assertEqual(result['tool_call_count'],2)
        self.assertEqual(result['input']['phase'],'responded');self.assertEqual(result['command_execution'],'own_chat_history_only')
        self.assertNotIn('Rare constraint',str(self.calls[0]['payload']));self.assertNotIn('FOREIGN_SECRET',str(self.calls))
        self.assertEqual([len(self.results(p)) for p in self.calls],[0,1,2])
        self.assertEqual(self.results(self.calls[-1])[-1]['event_hash'],source['event_hash'])
        self.assertEqual(result['emitted_result_bytes'],sum(len(canonical(r)) for r in self.results(self.calls[-1])))
        self.assertNotIn('synthetic-key',str(self.b.h._load()))
        self.assertEqual(self.rt.MODEL_WORK.snapshot()['active_scopes'],0)

    def test_routes_are_explicit_and_frozen_across_later_preferences(self):
        for route in ('api_key','openai_chatgpt'):
            row,_,_=self.enqueue(overrides={'auth.mode':route,'model.text':'frozen-model'})
            pref=self.b.owner.settings.inspect(self.b.chat)
            self.b.owner.settings.save(self.b.chat,{'auth.mode':'api_key','model.text':'later-model'},expected_version=pref['version'],request_id=route)
            result=self.run_one(row);self.assertEqual(result['requests'][0]['resolved_route'],route)
            self.assertEqual(self.calls[-1]['payload']['model'],'frozen-model')
            self.assertTrue(self.calls[-1]['url'].endswith('/chat/completions'))

    def test_selected_context_is_exact_and_does_not_grant_other_tools(self):
        saved=self.b.h.save_context(dict(instructions='Keep instruction',references=[dict(label='data',text='SOURCE DATA')]),
            expected_version=self.b.h.context()['version'],request_id='context')
        row,_,_=self.enqueue(context=saved['context']['reference'])
        self.b.h.save_context(dict(instructions='Later instruction',references=[]),expected_version=self.b.h.context()['version'],request_id='later')
        self.run_one(row);text=str(self.calls[0]['payload'])
        self.assertIn('Keep instruction',text);self.assertIn('SOURCE DATA',text);self.assertNotIn('Later instruction',text)
        state=self.b.h._load();request=next(e for e in state['events'] if e['kind']=='chat_reader_request')
        self.assertIn(fixtures.reference(saved['context']['reference']),request['payload']['sources'])

    def test_legacy_run_refuses_reader_and_reader_run_refuses_plain_before_claim(self):
        row,_,_=self.enqueue()
        with self.assertRaises(ChatCatalogBlocked):self.b.base.run_one(row)
        self.b.q.cancel(row['entry_id'],row['version']);plain,_,_=self.b.base.enqueue(request='plain')
        with self.assertRaises(ValueError):self.run_one(plain)
        self.assertFalse(self.calls);self.assertEqual(self.b.q.pending()['total'],1)

    def test_model_commands_and_malformed_or_mixed_json_never_execute(self):
        for value in (dict(schema=PROPOSAL_SCHEMA,calls=[fixtures.page(),dict(call_id='bad',operation='run_process',arguments={})]),dict(answer='missing schema')):
            self.script=lambda packet,value=value:value;row,_,_=self.enqueue()
            with self.assertRaises(ValueError):self.run_one(row)
            self.assertNotEqual(self.b.q.inspect()['entries'][-1]['phase'],'responded')
        self.assertFalse(self.b.h._load().get('reader_calls'));self.assertEqual(len(self.calls),2)

    def test_last_round_proposal_does_not_execute_unusable_reads_or_send_again(self):
        self.script=lambda packet:proposal([fixtures.page()]);row,_,_=self.enqueue(limits={'model_requests':1})
        with self.assertRaisesRegex(ValueError,'No model request'):self.run_one(row)
        self.assertEqual(len(self.calls),1);self.assertFalse(self.b.h._load().get('reader_calls'))

    def test_native_provider_tool_calls_cannot_bypass_typed_reader_protocol(self):
        row,_,_=self.enqueue()
        def transport(packet,token):
            self.calls.append(deepcopy(packet))
            data=dict(choices=[dict(message=dict(content=canonical(final()).decode(),tool_calls=[dict(id='native',type='function')]))])
            return SimpleNamespace(status_code=200,json=lambda:data),packet['auth']['mode'],'fixture'
        self.rt.perform_model_http_request=transport
        with self.assertRaisesRegex(ValueError,'Native provider tool'):self.run_one(row)
        self.assertFalse(self.b.h._load().get('reader_responses'));self.assertEqual(len(self.calls),1)

    def test_unknown_original_is_a_bounded_result_not_cross_chat_access(self):
        foreign=self.b.seed('OTHER_CHAT',chat=self.b.base.b)
        self.script=lambda p:final(self.results(p)[0]['reason']) if self.results(p) else proposal([fixtures.original(foreign)])
        row,_,_=self.enqueue();result=self.run_one(row)
        self.assertEqual(result['output_text'],'original_unavailable_in_this_chat');self.assertNotIn('OTHER_CHAT',str(self.calls))

    def test_duplicate_finished_and_reopened_inputs_do_not_repeat_provider_calls(self):
        row,plan,identity=self.enqueue();self.run_one(row)
        dup=self.b.q.enqueue('Find my old constraint',identity=identity,plan=plan,reader_policy=history_reader_policy())
        self.assertTrue(dup['duplicate_suppressed'])
        with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(dup['receipt'])
        self.b.reopen();current=self.b.q.inspect()['entries'][0]
        with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(current)
        self.assertEqual(len(self.calls),1);self.assertEqual(self.b.q.pending()['total'],0)

    def test_paused_unauthorized_and_execution_locked_keep_input_queued(self):
        row,_,_=self.enqueue();self.rt.SEND_TO_MODEL=False
        with self.assertRaises(WorkCancelled):self.run_one(row)
        self.rt.SEND_TO_MODEL=True;self.b.base.authorized=False
        with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.b.base.authorized=True;self.b.base.locked.add('execution')
        with self.assertRaises(ValueError):self.run_one(row)
        self.assertEqual(self.b.q.pending()['total'],1);self.assertFalse(self.calls)

    def test_current_model_locks_and_whole_request_size_apply_before_claim(self):
        row,_,_=self.enqueue(overrides={'model.text':'override'});self.b.base.locked.add('models')
        with self.assertRaises(ValueError):self.run_one(row)
        self.b.base.locked.clear()
        with patch('aurora_chat_reader_runtime.MAX_REQUEST_BYTES',1):
            with self.assertRaises(ValueError):self.run_one(row)
        self.assertEqual(self.b.q.pending()['total'],1);self.assertFalse(self.calls)

    def test_active_model_scope_and_draining_slot_refuse_before_claim(self):
        row,_,_=self.enqueue()
        with self.rt.MODEL_WORK.scope():
            with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.rt.MODEL_IO._slot.acquire()
        try:
            with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        finally:self.rt.MODEL_IO._slot.release()
        self.assertEqual(self.b.q.pending()['total'],1);self.assertFalse(self.calls)

    def test_http_or_resolved_route_failure_does_not_retry_or_accept(self):
        for mode in ('http','route'):
            row,_,_=self.enqueue()
            def transport(packet,token):
                self.calls.append(deepcopy(packet))
                return (SimpleNamespace(status_code=503) if mode=='http' else response(final())),('api_key' if mode=='http' else 'openai_chatgpt'),'fixture'
            self.rt.perform_model_http_request=transport
            with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
            state=self.b.q.inspect()['entries'][-1];self.assertTrue(state['request_started']);self.assertEqual(state['phase'],'failed')
            with self.assertRaises(ValueError):self.b.q.retry(state['entry_id'],state['version'])
        self.assertEqual(len(self.calls),2)

    def test_api_credential_change_rejects_late_response_and_further_rounds(self):
        row,_,_=self.enqueue()
        def transport(packet,token):
            self.rt.API_KEY='test-only-rotated-placeholder';return self.transport(packet,token)
        self.rt.perform_model_http_request=transport
        with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertEqual(len(self.calls),1);self.assertFalse(self.b.h._load().get('reader_responses'))

    def test_external_history_change_while_waiting_never_accepts_stale_output(self):
        row,_,_=self.enqueue()
        def transport(packet,token):
            self.b.h.save_context(dict(instructions='outside',references=[]),expected_version=self.b.h.context()['version'],request_id='outside')
            return self.transport(packet,token)
        self.rt.perform_model_http_request=transport
        with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertFalse(self.b.h._load().get('reader_responses'));self.assertEqual(self.b.q.pending()['total'],0)

    def test_cancel_discards_late_output_and_keeps_slot_bounded_while_draining(self):
        row,_,_=self.enqueue();entered=threading.Event();release=threading.Event()
        def transport(packet,token):
            self.calls.append(deepcopy(packet));entered.set();release.wait(3)
            return response(final('late')),packet['auth']['mode'],'fixture'
        self.rt.perform_model_http_request=transport
        def service():
            if entered.is_set():self.rt.MODEL_WORK.cancel('fixture exact cancel')
        self.rt.service_runtime_control_during_model_wait=service
        try:
            with self.assertRaises(WorkCancelled):self.run_one(row)
            self.assertTrue(self.rt.MODEL_IO.busy);self.assertEqual(self.b.q.inspect()['entries'][-1]['phase'],'cancelled')
            other,_,_=self.enqueue()
            with self.assertRaises(ChatCatalogBlocked):self.run_one(other)
            self.assertEqual(self.b.q.pending()['total'],1)
        finally:release.set()
        self.assertEqual(len(self.calls),1);self.assertFalse(self.b.h._load().get('reader_responses'))

    def test_deadline_cancels_wait_even_when_transport_ignores_timeout(self):
        row,_,_=self.enqueue(limits={'deadline_seconds':1});release=threading.Event()
        def transport(packet,token):
            self.calls.append(deepcopy(packet));release.wait(3)
            return response(final('too late')),packet['auth']['mode'],'fixture'
        self.rt.perform_model_http_request=transport;started=time.monotonic()
        try:
            with self.assertRaises(WorkCancelled):self.run_one(row)
        finally:release.set()
        self.assertLess(time.monotonic()-started,2.5);self.assertLessEqual(self.calls[0]['timeout'],1)
        self.assertFalse(self.b.h._load().get('reader_responses'))

    def test_expiry_between_runtime_and_session_checks_is_still_cancellation(self):
        from aurora_chat_reader import ReaderDeadlineExpired
        from aurora_chat_reader_lifecycle import ChatReaderTurn
        class ExpiringTurn(ChatReaderTurn):
            def _ready(self):
                state=super()._ready()
                if state['events'][-1]['kind']=='chat_reader_submitted':
                    raise ReaderDeadlineExpired('fixture expiry between checks')
                return state
        row,_,_=self.enqueue()
        with patch('aurora_chat_reader_runtime.ChatReaderTurn',ExpiringTurn):
            with self.assertRaises(WorkCancelled):self.run_one(row)
        self.assertEqual(self.b.q.inspect()['entries'][-1]['phase'],'cancelled')
        self.assertEqual(self.rt.MODEL_WORK.snapshot()['generation'],1);self.assertFalse(self.calls)

    def test_submission_publication_failure_sends_nothing_and_stays_uncertain(self):
        row,_,_=self.enqueue();append=self.b.h._store.append
        def lost(*args,**kw):
            result=append(*args,**kw)
            if args[1]=='chat_reader_submitted':raise OSError('submission ack lost')
            return result
        with patch.object(self.b.h._store,'append',side_effect=lost):
            with self.assertRaises(OSError):self.run_one(row)
        self.assertFalse(self.calls);self.b.reopen();self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'uncertain')

    def test_final_ack_loss_is_inspectable_after_restart_without_resend(self):
        row,_,_=self.enqueue();append=self.b.h._store.append
        def lost(*args,**kw):
            result=append(*args,**kw)
            if args[1]=='chat_reader_terminal':raise OSError('terminal ack lost')
            return result
        with patch.object(self.b.h._store,'append',side_effect=lost):
            with self.assertRaises(OSError):self.run_one(row)
        self.b.reopen();current=self.b.q.inspect()['entries'][0];self.assertEqual(current['phase'],'responded')
        with self.assertRaises(ChatCatalogBlocked):self.run_one(current)
        self.assertEqual(len(self.calls),1)


class OperatorReaderTests(unittest.TestCase):
    def setUp(self):
        self.b=operators.OperatorTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.b.rt.run_scoped_reader_input=lambda *a,**kw:run_reader_input(self.b.rt,*a,**kw)
        self.b.rt.perform_model_http_request=self.transport
    def transport(self,packet,token):
        self.b.base.calls.append(deepcopy(packet));token.check()
        return response(final('Explicit reader answer')),packet['auth']['mode'],'fixture359'
    def fields(self):
        return dict(chat_id=self.b.base.a,identity=dict(client_id='op359',request_id='one',message_id='one'),
            text='Question',plan=self.b.call('plan',chat_id=self.b.base.a,request_overrides={})['readback']['plan'],
            context_reference=None,reader_policy=history_reader_policy())

    def test_explicit_operator_enqueue_run_receipt_and_bounded_answer(self):
        fields=self.fields();row=self.b.call('enqueue_reader',**fields)['readback']['receipt']
        self.assertFalse(self.b.call('run',chat_id=self.b.base.a,entry_id=row['entry_id'],version=row['version'],timeout=2)['success'])
        result=self.b.call('run_reader',chat_id=self.b.base.a,entry_id=row['entry_id'],version=row['version'],timeout=2)
        self.assertTrue(result['success']);view=result['readback'];self.assertNotIn('output_text',view)
        self.assertEqual(view['command_execution'],'own_chat_history_only');self.assertIsNone(self.b.service.active)
        ref=view['response'];read=self.b.call('read_original',chat_id=self.b.base.a,event_id=ref['event_id'],event_hash=ref['event_hash'],offset=0,limit=8)
        self.assertEqual(read['readback']['text'],'Explicit');self.assertFalse(read['readback']['included_in_model_context'])
        self.assertTrue(self.b.call('enqueue_reader',**fields)['readback']['duplicate_suppressed'])

    def test_model_actor_stale_owner_and_execution_lock_cannot_enable_reader(self):
        fields=self.fields()
        for extra in (dict(is_user=False),dict(owner_id='old'),dict(session_id='old')):
            self.assertFalse(self.b.call('enqueue_reader',**fields,**extra)['success'])
        self.b.base.locked.add('execution');self.assertFalse(self.b.call('enqueue_reader',**fields)['success'])
        self.assertFalse(self.b.base.calls);self.assertEqual(self.b.base.q.pending()['total'],0)

    def test_operator_cancel_matches_active_reader_and_releases_controller(self):
        row=self.b.call('enqueue_reader',**self.fields())['readback']['receipt'];entered=threading.Event();release=threading.Event()
        def transport(packet,token):
            entered.set();release.wait(3);return response(final('late')),packet['auth']['mode'],'fixture'
        self.b.rt.perform_model_http_request=transport;seen=[]
        def service():
            if entered.is_set() and not seen:
                self.assertFalse(self.b.call('cancel_run',chat_id=self.b.base.b,entry_id=row['entry_id'])['success'])
                seen.append(self.b.call('cancel_run',chat_id=self.b.base.a,entry_id=row['entry_id']))
        self.b.rt.service_runtime_control_during_model_wait=service
        try:
            with self.assertRaises(WorkCancelled):self.b.call('run_reader',chat_id=self.b.base.a,entry_id=row['entry_id'],version=row['version'],timeout=2)
        finally:release.set()
        self.assertTrue(seen[0]['success']);self.assertIsNone(self.b.service.active)
        self.assertEqual(self.b.base.q.inspect()['entries'][0]['phase'],'cancelled')

    def test_cli_request_file_encodes_exact_new_action_without_queuing_when_stopped(self):
        value=dict(action='enqueue_reader',session_id='session346',owner_id='owner346',**self.fields())
        path=self.b.base.root/'reader-request.json';path.write_bytes(canonical(value))
        args=aurora_cli.build_parser().parse_args(['chats','--request-file',str(path),'--json'])
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':True}}),patch('aurora_cli.submit_command',return_value=0) as submit:
            self.assertEqual(aurora_cli.chats_command(args),0);encoded=submit.call_args.args[1]
            self.assertEqual(parse_arguments([encoded.split('(',1)[1][:-1]]),value)
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':False}}),patch('aurora_cli.submit_command') as submit:
            with self.assertRaises(ValueError):aurora_cli.chats_command(args)
            submit.assert_not_called()

    def test_main_wrapper_delegates_to_reader_consumer_with_exact_runtime(self):
        tree=ast.parse((Path(__file__).resolve().parents[1]/'aurora2.py').read_text(encoding='utf-8-sig'))
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='run_scoped_reader_input')
        marker=object();namespace=dict(__name__='fixture',sys=SimpleNamespace(modules={'fixture':marker}))
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'reader-wrapper-fixture','exec'),namespace)
        with patch('aurora_chat_reader_runtime.run_reader_input',return_value='wired') as run:
            self.assertEqual(namespace['run_scoped_reader_input']('catalog','chat','entry','version',timeout=2),'wired')
            run.assert_called_once_with(marker,'catalog','chat','entry','version',timeout=2)


if __name__=='__main__':unittest.main()
