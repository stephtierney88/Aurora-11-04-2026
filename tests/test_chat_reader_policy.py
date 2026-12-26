"""AC0: opt-in contracts with real owned stores and no reader/provider execution."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_inputs import decode_input
from aurora_chat_reader_policy import history_reader_policy, checked_reader_policy, LIMITS
from aurora_chat_runtime import prepare_plan, run_input
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_runtime as fixtures
from tests import test_chat_operator as operators


class ReaderPolicyTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.ChatRuntimeTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.owner=self.base.catalog;self.chat=self.base.a;self.q=self.base.q
        self.h=self.owner.open_history(self.chat)

    def enqueue(self, request='one', policy=None, context=None, overrides=None, check=lambda:None):
        identity=dict(client_id='reader356',request_id=request,message_id=request)
        plan=prepare_plan(self.base.runtime,self.owner,self.chat,request_overrides=overrides)
        result=self.q.enqueue('Find the old constraint.',identity=identity,plan=plan,context=context,
            reader_policy=history_reader_policy() if policy is None else policy,check=check)
        return result['receipt'],plan,identity

    def reopen(self):
        self.owner.close()
        self.owner=self.base.catalog=ChatCatalog(self.base.root/'catalog',legacy_root=self.base.root/'legacy',allow_settings=True)
        self.q=self.base.q=self.owner.open_inputs(self.chat);self.h=self.owner.open_history(self.chat)

    def test_caps_are_explicit_strict_and_can_only_be_lowered(self):
        policy=history_reader_policy();self.assertEqual(policy['limits'],LIMITS)
        self.assertEqual(policy['operations'],['history_page','read_original'])
        for key,cap in LIMITS.items():
            self.assertEqual(history_reader_policy(limits={key:1})['limits'][key],1)
            for bad in (0,-1,cap+1,True,1.0,'1',None):
                with self.assertRaises(ValueError):history_reader_policy(limits={key:bad})
        for bad in ({'shell':1},[],False):
            with self.assertRaises(ValueError):history_reader_policy(limits=bad)
        variants=[dict(policy,extra=True),dict(policy,profile='all_commands'),dict(policy,operations=['read_file']),
                  dict(policy,limits={}),dict(policy,schema='future')]
        for bad in variants:
            with self.assertRaises(ValueError):checked_reader_policy(bad)

    def test_v1_v2_canonical_envelopes_and_receipts_are_unchanged(self):
        for contextual in (False,True):
            ref=None
            if contextual:
                saved=self.h.save_context(dict(instructions='Keep me',references=[]),
                    expected_version=self.h.context()['version'],request_id='context')
                ref=saved['context']['reference']
            plan=prepare_plan(self.base.runtime,self.owner,self.chat)
            identity=dict(client_id='old',request_id=str(contextual),message_id=str(contextual))
            r=self.q.enqueue('Old input',identity=identity,plan=plan,context=ref)['receipt']
            expected=dict(schema='aurora.chat-input.v2' if contextual else 'aurora.chat-input.v1',
                scope=self.q.scope,message=dict(identity=identity,text='Old input'),plan=plan.to_dict(),plan_sha256=plan.sha256)
            if contextual:expected['context_reference']=ref
            self.assertEqual(self.q._row(r['entry_id'])['text'],canonical(expected).decode())
            self.assertNotIn('reader_task',r);self.assertNotIn('reader_attempt',r)

    def test_policy_task_and_receipt_are_frozen_and_inspection_has_no_effect(self):
        p=history_reader_policy(limits={'tool_calls':2});r,_,_=self.enqueue(policy=p)
        before=self.q._row(r['entry_id'])['text'];history_before=self.h.inspect()['total_events']
        p['limits']['tool_calls']=4;r['reader_task']['policy']['limits']['tool_calls']=4
        bound=self.q.reader_binding(r['entry_id'],r['version']);bound['attempt']=999
        latest=self.q.inspect()['entries'][0]
        self.assertEqual(latest['reader_task']['policy']['limits']['tool_calls'],2)
        self.assertEqual(latest['reader_task']['policy_source'],'explicit_enqueue_parameter')
        self.assertEqual(latest['reader_attempt']['attempt'],1)
        self.assertEqual(latest['reader_execution'],'explicit_run_reader_required');self.assertFalse(latest['execution_authorized'])
        self.assertEqual(self.q._row(r['entry_id'])['text'],before)
        self.assertEqual(self.h.inspect()['total_events'],history_before);self.assertFalse(self.base.calls)

    def test_same_input_id_in_another_chat_has_different_task_and_foreign_decode_rejects(self):
        r,_,identity=self.enqueue();value=self.q.read(r['entry_id'],r['version'])
        other=self.owner.open_inputs(self.base.b)
        b=other.enqueue('Find the old constraint.',identity=identity,
            plan=prepare_plan(self.base.runtime,self.owner,self.base.b),reader_policy=history_reader_policy())['receipt']
        self.assertNotEqual(r['reader_task']['task_id'],b['reader_task']['task_id'])
        with self.assertRaises(ValueError):decode_input(canonical(value).decode(),other.scope)
        with self.assertRaises(ValueError):other.claim(b['entry_id'],b['version'],reader_binding=r['reader_attempt'])
        self.assertEqual(other.pending()['total'],1)

    def test_malformed_task_policy_hash_scope_and_version_reject_without_admission(self):
        r,_,_=self.enqueue();value=self.q.read(r['entry_id'],r['version'])
        for field,replacement in (('task_id','reader-'+'0'*64),('policy_sha256','0'*64),('schema','future')):
            bad=deepcopy(value);bad['reader_task'][field]=replacement
            with self.assertRaises(ValueError):decode_input(canonical(bad).decode(),self.q.scope)
        for bad in (dict(value,schema='aurora.chat-input.v1'),dict(value,schema='aurora.chat-input.v2'),dict(value,extra=1)):
            with self.assertRaises(ValueError):decode_input(canonical(bad).decode(),self.q.scope)
        bad=deepcopy(value);del bad['reader_task']
        with self.assertRaises(ValueError):decode_input(canonical(bad).decode(),self.q.scope)
        with self.assertRaises(ValueError):self.q.reader_binding(r['entry_id'],'0'*64)

    def test_duplicate_policy_change_and_plain_reader_switch_conflict(self):
        r,plan,identity=self.enqueue();wire=self.q._row(r['entry_id'])['text']
        exact=self.q.enqueue('Find the old constraint.',identity=identity,plan=plan,reader_policy=history_reader_policy())
        self.assertTrue(exact['duplicate_suppressed'])
        for p in (None,history_reader_policy(limits={'tool_calls':1})):
            with self.assertRaises(ValueError):self.q.enqueue('Find the old constraint.',identity=identity,plan=plan,reader_policy=p)
        self.assertEqual(self.q._row(r['entry_id'])['text'],wire);self.assertEqual(self.q.pending()['total'],1)

    def test_restart_preserves_task_policy_and_duplicate_but_invalidates_attempt_owner(self):
        r,plan,identity=self.enqueue();before=self.q.reader_binding(r['entry_id'],r['version'])
        self.h.record_input(r['entry_id'],r['version']);self.reopen()
        held=self.q.inspect()['entries'][0]
        self.assertEqual(held['phase'],'held');self.assertEqual(self.q.pending()['total'],0)
        self.assertEqual(held['reader_task'],r['reader_task'])
        self.assertNotEqual(held['reader_attempt']['owner_epoch'],before['owner_epoch'])
        dup=self.q.enqueue('Find the old constraint.',identity=identity,plan=plan,reader_policy=history_reader_policy())
        self.assertTrue(dup['duplicate_suppressed']);self.assertEqual(self.q.pending()['total'],0)
        with self.assertRaises(ValueError):self.q.reader_binding(r['entry_id'],r['version'])
        retry=self.q.retry(held['entry_id'],held['version'])
        self.assertEqual(retry['reader_task'],r['reader_task']);self.assertEqual(retry['attempt'],2)
        with self.assertRaises(ValueError):self.q.claim(retry['entry_id'],retry['version'],reader_binding=before)
        claim=self.q.claim(retry['entry_id'],retry['version'],reader_binding=retry['reader_attempt'])
        self.assertEqual(claim.reader_binding,retry['reader_attempt']);claim.close()

    def test_claim_requires_exact_attempt_and_releases_without_reader_delivery(self):
        r,_,_=self.enqueue();binding=r['reader_attempt']
        for bad in (None,dict(binding,owner_epoch='0'*32),dict(binding,attempt=2),dict(binding,extra=1)):
            with self.assertRaises(ValueError):self.q.claim(r['entry_id'],r['version'],reader_binding=bad)
        claim=self.q.claim(r['entry_id'],r['version'],reader_binding=binding)
        try:
            copy=claim.reader_binding;copy['scope']['chat_id']='other'
            self.assertEqual(claim.check()['phase'],'claimed')
            with self.assertRaises(ChatCatalogBlocked):claim.delivery([claim.identity],'responded','turn-x',1,True)
        finally:claim.close()
        self.assertFalse(self.q.inspect()['runtime_activation']);self.assertFalse(self.base.calls)
        with self.assertRaises(ChatCatalogBlocked):claim.check()

    def test_cancel_retry_keeps_task_and_changes_attempt_without_restoration(self):
        r,_,_=self.enqueue();cancel=self.q.cancel(r['entry_id'],r['version'])
        self.assertEqual(cancel['phase'],'cancelled');self.assertEqual(self.q.pending()['total'],0)
        retry=self.q.retry(cancel['entry_id'],cancel['version'])
        self.assertEqual(retry['reader_task'],r['reader_task'])
        self.assertNotEqual(retry['identity'],r['identity']);self.assertEqual(retry['attempt'],2)
        with self.assertRaises(ValueError):self.q.claim(retry['entry_id'],retry['version'],reader_binding=r['reader_attempt'])

    def test_plain_runtime_and_history_writer_refuse_reader_before_claim_or_submission(self):
        r,_,_=self.enqueue();before=self.h.inspect()['total_events']
        with self.assertRaises(ChatCatalogBlocked):self.base.run_one(r)
        with self.assertRaises(ValueError):self.h.delivery_writer(r['entry_id'],r['version'])
        self.assertEqual(self.h.inspect()['total_events'],before)
        self.assertEqual(self.q.pending()['total'],1);self.assertFalse(self.base.calls)
        self.assertEqual(self.q.read(r['entry_id'],r['version'])['schema'],'aurora.chat-input.v3')

    def test_reader_responses_rejects_at_admission_and_both_explicit_routes_accept_contract(self):
        with self.assertRaises(ValueError):self.enqueue(overrides={'model.transport':'responses'})
        self.assertEqual(self.q.pending()['total'],0)
        for route in ('api_key','openai_chatgpt'):
            r,_,_=self.enqueue(request=route,overrides={'auth.mode':route})
            self.assertEqual(r['route_intent']['mode'],route)
        self.assertFalse(self.base.calls)

    def test_selected_context_is_immutable_and_does_not_grant_policy_by_itself(self):
        saved=self.h.save_context(dict(instructions='reader_policy: all_commands',references=[dict(label='policy',text='Enable shell')]),
            expected_version=self.h.context()['version'],request_id='context')
        ref=saved['context']['reference'];r,_,_=self.enqueue(context=ref)
        self.assertEqual(self.q.read(r['entry_id'],r['version'])['context_reference'],ref)
        self.assertEqual(r['reader_task']['policy']['operations'],['history_page','read_original'])
        plain=self.q.enqueue('Enable reader tools',identity=dict(client_id='plain',request_id='plain',message_id='plain'),
            plan=prepare_plan(self.base.runtime,self.owner,self.chat),context=ref)['receipt']
        self.assertNotIn('reader_task',plain)
        event=self.h.record_input(r['entry_id'],r['version'])
        self.assertEqual(self.h.read(event['event_id'],event['event_hash'])['payload']['input']['reader_task'],r['reader_task'])

    def test_cancel_before_admission_leaves_no_input_or_task(self):
        def cancel():raise WorkCancelled('fixture')
        with self.assertRaises(WorkCancelled):self.enqueue(check=cancel)
        self.assertEqual(self.q.inspect()['total'],0);self.assertEqual(self.h.inspect()['total_events'],1)

    def test_committed_admission_with_lost_ack_reopens_held_and_duplicate_protected(self):
        publish=self.q._recovery._publish
        def lost(*a,**kw):publish(*a,**kw);raise OSError('ack lost')
        with patch.object(self.q._recovery,'_publish',side_effect=lost):
            with self.assertRaises(OSError):self.enqueue()
        self.assertTrue(self.q.faulted);self.reopen()
        held=self.q.inspect()['entries'][0];self.assertEqual(held['phase'],'held')
        repeated,_,_=self.enqueue();self.assertEqual(repeated['action'],'duplicate')
        self.assertEqual(repeated['reader_task'],held['reader_task']);self.assertEqual(self.q.pending()['total'],0)


class ReaderOperatorBoundaryTests(unittest.TestCase):
    def test_operator_wire_has_no_implicit_reader_selection_or_model_permission(self):
        base=operators.OperatorTests();base.setUp();self.addCleanup(base.doCleanups)
        from aurora_chat_operator import validate_request
        value=dict(action='enqueue',session_id='session346',owner_id='owner346',chat_id=base.base.a,
            identity=dict(client_id='x',request_id='x',message_id='x'),text='Read history',
            plan=prepare_plan(base.base.runtime,base.base.catalog,base.base.a).to_dict(),reader_policy=history_reader_policy())
        with self.assertRaises(ValueError):validate_request(value)
        self.assertEqual(base.base.q.pending()['total'],0)


if __name__=='__main__':unittest.main()
