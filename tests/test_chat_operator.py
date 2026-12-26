"""Operator bridge, strict envelopes, exact scopes and existing Chat authorities."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import aurora_cli
from aurora_chat_operator import ChatOperator, execute, encode_request, parse_arguments, validate_request, close_runtime_chats
from aurora_chat_runtime import prepare_plan,run_input
from aurora_runtime_work import CancellationDomain,WorkCancelled
from tests import test_chat_runtime as fixtures


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.ChatRuntimeTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.rt=self.base.runtime;self.rt.script_directory=str(self.base.root/'legacy')
        self.rt.COMMAND_LOG_SESSION_ID='session346';self.rt.COMMAND_WORK=CancellationDomain()
        self.rt.prepare_scoped_chat_plan=lambda *a,**kw:prepare_plan(self.rt,*a,**kw)
        self.rt.run_scoped_chat_input=lambda *a,**kw:run_input(self.rt,*a,**kw)
        self.service=ChatOperator(self.rt);self.rt.CHAT_OPERATOR=self.service
        self.service.owner=self.base.catalog;self.service.owner_id='owner346'
        self.addCleanup(self.service.close)

    def call(self,action,is_user=True,**fields):
        ids={} if action=='status' else dict(session_id='session346') if action=='open' else dict(session_id='session346',owner_id=self.service.owner_id)
        ids.update(fields);command=encode_request(action,**ids)
        return execute(self.rt,[command.split('(',1)[1][:-1]],is_user)

    def test_status_and_model_actor_do_not_open_or_dispatch(self):
        self.service.close();status=self.call('status')
        self.assertTrue(status['success']);self.assertIsNone(status['readback']['owner_id'])
        denied=self.call('status',is_user=False);self.assertFalse(denied['success'])
        self.assertFalse(self.base.calls);self.assertIsNone(self.service.owner)

    def test_owner_session_and_controller_identity_are_required(self):
        for fields in (dict(session_id='old'),dict(owner_id='old')):
            self.assertFalse(self.call('list',offset=0,limit=10,**fields)['success'])
        with patch('aurora_chat_operator.os.getpid',return_value=-1):self.assertFalse(self.call('status')['success'])

    def test_explicit_open_preserves_legacy_and_close_releases_owner(self):
        self.service.close();root=str(self.base.root/'chosen-catalog')
        opened=self.call('open',root=root);self.assertTrue(opened['success'])
        owner=opened['readback']['owner_id'];self.assertIsNotNone(owner)
        self.assertFalse(self.call('open',root=str(self.base.root/'other-catalog'))['success'])
        self.assertFalse((self.base.root/'other-catalog').exists())
        self.assertTrue(self.call('close')['success']);self.assertTrue(self.call('open',root=root)['success'])
        self.assertNotEqual(self.service.owner_id,owner)

    def test_open_rejects_legacy_overlap_without_removing_data(self):
        self.service.close();marker=Path(self.rt.script_directory)/'keep';marker.write_text('preserve')
        result=self.call('open',root=str(Path(self.rt.script_directory)/'nested'))
        self.assertFalse(result['success']);self.assertEqual(marker.read_text(),'preserve')

    def test_create_duplicate_and_conflict_use_catalog_journal(self):
        first=self.call('create',title='C',request_id='c');self.assertTrue(first['success'])
        self.assertTrue(self.call('create',title='C',request_id='c')['success'])
        self.assertFalse(self.call('create',title='changed',request_id='c')['success'])
        self.assertEqual(self.call('list',offset=0,limit=10)['readback']['total'],3)

    def test_plan_enqueue_run_original_read_and_duplicate(self):
        chat=self.base.a
        plan=self.call('plan',chat_id=chat,request_overrides={})['readback']['plan']
        identity=dict(client_id='op346',request_id='one',message_id='one')
        fields=dict(chat_id=chat,identity=identity,text='Exact operator input\n',plan=plan)
        queued=self.call('enqueue',**fields)['readback'];row=queued['receipt']
        result=self.call('run',chat_id=chat,entry_id=row['entry_id'],version=row['version'],timeout=2)
        self.assertTrue(result['success']);view=result['readback']
        self.assertNotIn('output_text',view);self.assertEqual(view['command_execution'],'not_enabled')
        ref=view['response'];read=self.call('read_original',chat_id=chat,event_id=ref['event_id'],event_hash=ref['event_hash'],offset=0,limit=5)
        self.assertEqual(read['readback']['text'],'Exact');self.assertGreater(read['readback']['omitted_after'],0)
        self.assertFalse(read['readback']['included_in_model_context'])
        self.assertTrue(self.call('enqueue',**fields)['readback']['duplicate_suppressed'])
        self.assertFalse(self.call('run',chat_id=chat,entry_id=row['entry_id'],version=row['version'],timeout=2)['success'])
        self.assertEqual(len(self.base.calls),1)

    def test_preferences_use_existing_versions_and_conflicts(self):
        chat=self.base.a;version=self.call('preferences',chat_id=chat)['readback']['version']
        saved=self.call('save_preferences',chat_id=chat,overrides={'auth.mode':'openai_chatgpt'},version=version,request_id='prefs')
        self.assertTrue(saved['success'])
        self.assertFalse(self.call('save_preferences',chat_id=chat,overrides={},version=version,request_id='stale')['success'])

    def test_cancel_retry_and_stale_versions_do_not_wake(self):
        row,_,_=self.base.enqueue();chat=self.base.a
        result=self.call('cancel_input',chat_id=chat,entry_id=row['entry_id'],version=row['version'])
        self.assertTrue(result['success']);cancelled=result['readback']
        retried=self.call('retry_input',chat_id=chat,entry_id=row['entry_id'],version=cancelled['version'],allow_uncertain=False)
        self.assertTrue(retried['success']);self.assertEqual(self.base.q.pending()['total'],1);self.assertFalse(self.base.calls)

    def test_exact_active_cancel_does_not_cancel_other_input(self):
        token=self.rt.MODEL_WORK.current();self.service.active=dict(chat_id=self.base.a,entry_id='a'*64,token=token)
        try:
            self.assertFalse(self.call('cancel_run',chat_id=self.base.b,entry_id='a'*64)['success'])
            self.assertFalse(token.event.is_set())
            self.assertFalse(self.call('close')['success'])
            self.assertTrue(self.call('cancel_run',chat_id=self.base.a,entry_id='a'*64)['success'])
            self.assertTrue(token.event.is_set())
        finally:self.service.active=None
        new=self.rt.MODEL_WORK.current()
        self.assertFalse(self.call('cancel_run',chat_id=self.base.a,entry_id='a'*64)['success'])
        self.assertFalse(new.event.is_set())

    def test_execution_lock_blocks_mutations_but_not_inspection(self):
        self.base.locked.add('execution')
        self.assertFalse(self.call('create',title='blocked',request_id='blocked')['success'])
        self.assertTrue(self.call('list',offset=0,limit=10)['success'])

    def test_closed_runtime_cleanup_is_repeatable(self):
        self.assertTrue(close_runtime_chats(self.rt));self.assertTrue(close_runtime_chats(self.rt))
        self.assertIsNone(self.service.owner)


class EnvelopeAndCliTests(unittest.TestCase):
    def test_strict_unknown_duplicate_and_oversized_envelopes(self):
        for value in ({'action':'status','extra':True},{'action':[]},{'action':'unknown'}):
            with self.assertRaises(ValueError):validate_request(value)
        raw=base64.urlsafe_b64encode(b'{"action":"status","action":"status"}').decode()
        with self.assertRaises(ValueError):parse_arguments([raw])
        for args in ([],['!bad!'],['a'*32769]):
            with self.assertRaises(ValueError):parse_arguments(args)

    def test_roundtrip_and_bounded_original_read(self):
        fields=dict(session_id='s',owner_id='o',chat_id='chat-'+'a'*32,event_id='e',event_hash='b'*64,offset=0,limit=2048)
        command=encode_request('read_original',**fields)
        self.assertEqual(parse_arguments([command.split('(',1)[1][:-1]]),dict(action='read_original',**fields))
        with self.assertRaises(ValueError):encode_request('read_original',**dict(fields,limit=2049))

    def test_cli_stopped_does_not_queue_for_future_startup(self):
        args=aurora_cli.build_parser().parse_args(['chats','--json'])
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':False}}),patch('aurora_cli.submit_command') as submit:
            with self.assertRaisesRegex(ValueError,'nothing queued'):aurora_cli.chats_command(args)
            submit.assert_not_called()

    def test_cli_reuses_raw_submission_and_does_not_store_shell_body(self):
        args=aurora_cli.build_parser().parse_args(['chats','--request-id','cli346','--json'])
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':True}}),patch('aurora_cli.submit_command',return_value=0) as submit:
            self.assertEqual(aurora_cli.chats_command(args),0)
            self.assertEqual(submit.call_args.args[1],encode_request('status'))
        for line in ('chats --request-file private.json','CHAT_WORKSPACE(secret)','command CHAT_WORKSPACE(secret)'):
            self.assertTrue(aurora_cli.shell_history_is_sensitive(line))


if __name__=='__main__':unittest.main()
