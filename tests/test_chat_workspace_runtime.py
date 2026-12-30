"""WB2b real local owners/files with synthetic model transport; no native input."""
import ast
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_cli
from aurora_chat_catalog import ChatCatalog,ChatCatalogBlocked
from aurora_chat_operator import ChatOperator,execute,encode_request,parse_arguments
from aurora_chat_runtime import prepare_plan,run_input
from aurora_chat_workspace_runtime import prepare_workspace_selection,run_workspace_input
from aurora_chat_workspace_policy import workspace_policy,PROPOSAL_SCHEMA
from aurora_chat_workspace_lifecycle import FINAL_SCHEMA,RESULT_PREFIX
from aurora_chat_workspace_results import ChatWorkspaceResults,WorkspaceDeadlineExpired
from aurora_direct_files import _WindowsFiles
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled,CancellationDomain
from tests import test_chat_workspace_results as fixtures


def final(text='Workspace answer'):return dict(schema=FINAL_SCHEMA,answer=text)
def proposal(*calls):return dict(schema=PROPOSAL_SCHEMA,calls=list(calls))
def response(value):return SimpleNamespace(status_code=200,json=lambda:dict(model='synthetic',choices=[dict(message=dict(content=canonical(value).decode()))]))


@unittest.skipUnless(os.name=='nt','Selected workspace reads require qualified NTFS handles')
class WorkspaceRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.b=fixtures.WorkspaceResultsTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.rt=self.b.c.runtime;self.calls=self.b.c.calls;self.number=0;self.sanitize_calls=[]
        self.rt.DIRECT_TOOLS=self.b.service;self.rt.COMMAND_LOG_SESSION_ID='guarded372';self.rt.COMMAND_WORK=CancellationDomain()
        self.rt.script_directory=str(self.b.c.root/'legacy');self.rt.sanitize_sensitive_payload=self.sanitize
        self.rt.perform_model_http_request=self.transport;self.script=lambda packet:final()
        self.rt.run_scoped_workspace_input=lambda *a,**kw:run_workspace_input(self.rt,*a,**kw)
        self.operator=ChatOperator(self.rt);self.operator.owner=self.b.c.catalog;self.operator.owner_id='owner372';self.rt.CHAT_OPERATOR=self.operator
        self.addCleanup(self.operator.close)

    def sanitize(self,text,*,visible):
        self.assertFalse(visible);self.assertFalse(self.b.h.catalog._lock._is_owned());self.assertFalse(self.b.service.lock._is_owned())
        self.sanitize_calls.append(text);return text.replace('private-token','[redacted]')

    def transport(self,packet,token):
        self.calls.append(deepcopy(packet));token.check()
        acquired=self.b.c.catalog._lock.acquire(blocking=False);self.assertTrue(acquired)
        if acquired:self.b.c.catalog._lock.release()
        return response(self.script(packet)),packet['auth']['mode'],'fixture372'

    def select(self,data=b'Keep BLUE. private-token.',*,limits=None,sources=None):
        (self.b.d.workspace/'input.txt').write_bytes(data)
        sources=sources or [dict(source_id='source',label='Chosen evidence',path='input.txt',expected_sha256=hashlib.sha256(data).hexdigest(),source_bytes=len(data))]
        policy=workspace_policy(limits=dict(excerpt_bytes=1024,deadline_seconds=30)|(limits or {}))
        selected=prepare_workspace_selection(self.rt,self.b.c.catalog,self.b.c.a,sources=sources,policy=policy,revision=1)
        self.selection=selected['selection'];return self.selection

    def enqueue(self,*,selection=None,overrides=None,context=None,limits=None,text='Read chosen files'):
        self.number+=1;selection=selection or self.select(limits=limits)
        self.plan=prepare_plan(self.rt,self.b.c.catalog,self.b.c.a,request_overrides=overrides)
        self.identity=dict(client_id='runtime372',request_id=str(self.number),message_id=str(self.number))
        return self.b.q.enqueue(text,identity=self.identity,plan=self.plan,context=context,workspace_selection=selection)['receipt']

    def run_one(self,row):return run_workspace_input(self.rt,self.b.c.catalog,self.b.c.a,row['entry_id'],row['version'],timeout=2)
    def results(self,packet):return [json.loads(m['content'][len(RESULT_PREFIX):]) for m in packet['payload']['messages'] if m['content'].startswith(RESULT_PREFIX)]
    def call(self,action,is_user=True,**fields):
        value=dict(action=action,session_id=self.rt.COMMAND_LOG_SESSION_ID,owner_id=self.operator.owner_id,**fields)
        command=encode_request(**value);return execute(self.rt,[command.split('(',1)[1][:-1]],is_user)
    def close_claim_result(self):
        self.assertFalse(self.rt.MODEL_TURN_LOCK._is_owned());self.assertIsNone(self.b.q._active_claim)
    def reopen(self):
        self.b.reopen();self.operator.owner=self.b.c.catalog

    def test_selection_is_inert_metadata_and_does_not_read_source_content(self):
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('selection must not read content')):selected=self.select()
        self.assertEqual(selected['verification'],'declared_unverified');self.assertFalse(selected['execution_authorized'])
        self.assertIsNone(self.b.service.owner);self.assertFalse(self.calls);self.assertEqual(self.b.q.pending()['total'],0)

    def test_three_requests_manifest_read_and_final_use_saved_sanitized_bytes(self):
        row=self.enqueue()
        def script(packet):
            if len(self.calls)==1:return proposal(fixtures.metadata())
            if len(self.calls)==2:return proposal(fixtures.read_call())
            return final(self.results(packet)[-1]['result']['text'])
        self.script=script;result=self.run_one(row)
        self.assertEqual(result['output_text'],'Keep BLUE. [redacted].');self.assertEqual(result['request_count'],3)
        self.assertEqual(result['tool_call_count'],2);self.assertEqual(result['verification_bytes'],len(b'Keep BLUE. private-token.'))
        self.assertEqual(len(result['result_references']),2);self.assertEqual(len(self.sanitize_calls),1);self.assertIsNone(self.b.service.output)
        payloads=canonical([p['payload'] for p in self.calls]).decode();self.assertNotIn('private-token',payloads)
        self.assertNotIn(str(self.b.service.directory),payloads);self.assertNotIn('synthetic-key',canonical(self.b.h._load()['events']).decode())
        self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'responded');self.close_claim_result()

    def test_read_then_final_does_not_reread_when_file_changes_after_saved_result(self):
        row=self.enqueue();self.script=lambda p:proposal(fixtures.read_call()) if len(self.calls)==1 else final(self.results(p)[0]['result']['text'])
        original=self.transport
        def transport(packet,token):
            if self.calls:(self.b.d.workspace/'input.txt').write_text('new unrelated revision')
            return original(packet,token)
        self.rt.perform_model_http_request=transport;out=self.run_one(row)
        self.assertEqual(out['output_text'],'Keep BLUE. [redacted].');self.assertEqual(len(self.sanitize_calls),1)

    def test_accepted_pair_only_enters_later_plain_chat(self):
        row=self.enqueue();self.script=lambda p:final('Do not execute RUN_PROCESS(secret)')
        self.run_one(row);later,_,_=self.b.c.enqueue(request='after',text='Continue')
        self.rt.perform_model_http_request=self.b.c.transport;self.b.c.run_one(later)
        self.assertEqual([m['content'] for m in self.calls[-1]['payload']['messages']],['Read chosen files','Do not execute RUN_PROCESS(secret)','Continue'])
        self.assertIsNone(self.b.service.owner)

    def test_selected_context_and_subscription_route_are_frozen_without_default_changes(self):
        context=self.b.h.save_context(dict(instructions='Preserve triangle',references=[]),expected_version=self.b.h.context()['version'],request_id='context')
        before=deepcopy(self.b.c.state);row=self.enqueue(overrides={'auth.mode':'openai_chatgpt','model.text':'chosen-model'},context=context['context']['reference'])
        self.run_one(row);self.assertEqual(self.calls[0]['auth']['mode'],'openai_chatgpt');self.assertEqual(self.calls[0]['payload']['model'],'chosen-model')
        self.assertIn('Preserve triangle',canonical(self.calls[0]['payload']).decode());self.assertEqual(self.b.c.state,before)

    def test_preflight_busy_model_or_direct_service_leaves_input_queued(self):
        row=self.enqueue()
        with self.rt.MODEL_WORK.scope():
            with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.b.service.active_call=object()
        try:
            with self.assertRaises(ValueError):self.run_one(row)
        finally:self.b.service.active_call=None
        self.assertEqual(self.b.q.pending()['total'],1);self.assertFalse(self.calls);self.close_claim_result()

    def test_wrong_session_service_binding_and_root_identity_refuse_before_claim(self):
        for field,value in (('controller_session','old'),('direct_service_id','other'),('workspace_identity',dict(volume_serial=0,file_id=1)),('receipt_identity',dict(volume_serial=0,file_id=1))):
            selected=deepcopy(self.select());selected[field]=value;row=self.enqueue(selection=selected)
            with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(row)
            self.assertFalse(self.calls);self.assertEqual(self.b.q.pending()['total'],1);self.b.q.cancel(row['entry_id'],row['version'])

    def test_wrong_source_revision_leaves_gap_and_no_followup(self):
        row=self.enqueue();(self.b.d.workspace/'input.txt').write_text('changed');self.script=lambda p:proposal(fixtures.read_call())
        with self.assertRaises(ValueError):self.run_one(row)
        state=self.b.h._load();self.assertEqual(len(state['workspace_calls']),1);self.assertFalse(state['workspace_results'])
        self.assertEqual(len(self.calls),1);self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'failed');self.close_claim_result()

    def test_plain_and_history_inputs_cannot_be_consumed_as_workspace_tasks(self):
        row,_,_=self.b.c.enqueue()
        with self.assertRaises(ValueError):self.run_one(row)
        self.assertEqual(self.b.q.pending()['total'],1);self.assertFalse(self.calls)

    def test_ordinary_run_remains_blocked_for_workspace_input(self):
        row=self.enqueue()
        with self.assertRaises(ChatCatalogBlocked):run_input(self.rt,self.b.c.catalog,self.b.c.a,row['entry_id'],row['version'])
        self.assertEqual(self.b.q.pending()['total'],1);self.assertFalse(self.calls)

    def test_mixed_or_invalid_proposals_execute_nothing(self):
        for value in (dict(schema=PROPOSAL_SCHEMA,calls=[fixtures.read_call(),dict(call_id='bad',operation='run_process',arguments={})]),dict(schema=FINAL_SCHEMA,answer='x',extra=True)):
            row=self.enqueue();self.script=lambda p,v=value:v
            with self.assertRaises(ValueError):self.run_one(row)
            self.assertIsNone(self.b.service.owner);self.assertFalse(self.b.h._load()['workspace_calls']);self.close_claim_result()

    def test_last_round_proposal_does_not_read_unconsumable_result(self):
        row=self.enqueue(limits={'model_requests':1});self.script=lambda p:proposal(fixtures.read_call())
        with self.assertRaisesRegex(ValueError,'No model request remains'):self.run_one(row)
        self.assertIsNone(self.b.service.owner);self.assertFalse(self.b.h._load()['workspace_calls'])

    def test_changed_api_binding_or_execution_lock_rejects_late_response(self):
        for mode in ('key','lock'):
            row=self.enqueue();original=self.transport
            def transport(packet,token):
                result=original(packet,token)
                if mode=='key':self.rt.API_KEY='test-replacement-fixture'
                else:self.b.c.locked.add('execution')
                return result
            self.rt.perform_model_http_request=transport
            with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(row)
            self.assertFalse(self.b.h._load().get('workspace_responses'));self.b.c.locked.clear();self.close_claim_result()

    def test_provider_native_tools_and_route_mismatch_never_accept(self):
        for native in (True,False):
            row=self.enqueue()
            self.rt.perform_model_http_request=lambda p,t:(SimpleNamespace(status_code=200,json=lambda:dict(choices=[dict(message=dict(content=canonical(final()).decode(),tool_calls=[{}] if native else []))])),p['auth']['mode'] if native else 'other','fixture')
            with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(row)
            self.assertFalse(self.b.h._load().get('workspace_responses'));self.close_claim_result()

    def test_cancelled_model_wait_keeps_transport_slot_until_drain(self):
        row=self.enqueue();entered=threading.Event();release=threading.Event()
        def transport(p,t):entered.set();release.wait(3);return response(final('late')),p['auth']['mode'],'fixture'
        self.rt.perform_model_http_request=transport
        def service():
            if entered.is_set():self.rt.MODEL_WORK.cancel_if_current(token,'cancel')
        self.rt.service_runtime_control_during_model_wait=service
        token=self.rt.MODEL_WORK.token()
        try:
            with self.assertRaises(WorkCancelled):self.run_one(row)
            self.assertTrue(self.rt.MODEL_IO.busy);self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'cancelled')
            self.assertFalse(self.b.h._load().get('workspace_responses'))
        finally:release.set()

    def test_deadline_stops_uncooperative_model_and_leaves_no_accepted_answer(self):
        row=self.enqueue(limits={'deadline_seconds':1});release=threading.Event()
        self.rt.perform_model_http_request=lambda p,t:(release.wait(3) and response(final()),p['auth']['mode'],'fixture')
        try:
            with self.assertRaises(WorkCancelled):self.run_one(row)
        finally:release.set()
        self.assertFalse(self.b.h._load().get('workspace_final'));self.close_claim_result()

    def test_expiry_between_runtime_and_publisher_checks_is_cancellation(self):
        row=self.enqueue()
        with patch.object(ChatWorkspaceResults,'_ready',side_effect=WorkspaceDeadlineExpired('between checks')):
            with self.assertRaises(WorkCancelled):self.run_one(row)
        self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'cancelled');self.assertFalse(self.calls);self.close_claim_result()

    def test_faulted_direct_owner_cannot_produce_a_ready_selection(self):
        self.b.service._open();self.b.service.owner.direct_routes.faulted=True
        with self.assertRaises(ChatCatalogBlocked):self.select()
        self.assertEqual(self.b.q.pending()['total'],0);self.assertFalse(self.calls)

    def test_change_during_ancestor_walk_blocks_reads_before_dispatch(self):
        row=self.enqueue()
        self.script=lambda p:proposal(fixtures.read_call())
        probe=ChatWorkspaceResults._check_ancestor
        changed=[]
        def change(turn):
            probe(turn)
            if not changed:
                changed.append(True)
                self.b.h.save_context(dict(instructions='other',references=[]),
                    expected_version=self.b.h.context()['version'],request_id='interleaved')
        with patch.object(ChatWorkspaceResults,'_check_ancestor',change), \
                patch.object(_WindowsFiles,'read',side_effect=AssertionError('unexpected source read')) as read:
            with self.assertRaises(ChatCatalogBlocked):self.run_one(row)
        self.assertTrue(changed);read.assert_not_called()
        self.assertIsNone(self.b.service.owner)
        self.assertEqual(len(self.calls),1);self.assertFalse(self.b.h._load()['workspace_results'])
        self.close_claim_result()

    def test_cancel_during_direct_read_preserves_gap_without_second_request(self):
        row=self.enqueue();self.script=lambda p:proposal(fixtures.read_call());read=_WindowsFiles.read
        def cancelled(api,*args):
            result=read(api,*args);self.rt.MODEL_WORK.cancel('during read');return result
        with patch.object(_WindowsFiles,'read',cancelled),self.assertRaises(WorkCancelled):self.run_one(row)
        self.assertEqual(len(self.calls),1);self.assertFalse(self.b.h._load()['workspace_results']);self.assertIsNone(self.b.service.output)

    def test_sanitizer_failure_preserves_gap_and_stored_direct_terminal(self):
        row=self.enqueue();self.script=lambda p:proposal(fixtures.read_call())
        self.rt.sanitize_sensitive_payload=lambda *a,**kw:(_ for _ in ()).throw(ValueError('sanitizer failed'))
        with self.assertRaises(ValueError):self.run_one(row)
        state=self.b.h._load();call=next(iter(state['workspace_calls'].values()));rid=call['payload']['direct_request']['request_id']
        self.assertIsNotNone(self.b.service.commands.inspect(rid)['record']['terminal_receipt']);self.assertFalse(state['workspace_results']);self.assertEqual(len(self.calls),1)

    def test_result_commit_ack_loss_reopens_saved_result_without_reread(self):
        row=self.enqueue();self.script=lambda p:proposal(fixtures.read_call());append=self.b.h._store.append
        def lost(*a,**kw):
            result=append(*a,**kw)
            if a[1]=='chat_workspace_result':raise OSError('result ack lost')
            return result
        with patch.object(self.b.h._store,'append',side_effect=lost),self.assertRaises(OSError):self.run_one(row)
        (self.b.d.workspace/'input.txt').unlink();self.reopen()
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no reread')):
            self.assertEqual(len(self.b.h._load()['workspace_results']),1)
        self.assertEqual(len(self.calls),1);self.assertEqual(self.b.q.pending()['total'],0);self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'uncertain')

    def test_duplicate_input_and_run_never_reexecute_after_success_or_restart(self):
        row=self.enqueue();self.run_one(row)
        for reopened in (False,True):
            if reopened:self.reopen()
            dup=self.b.q.enqueue('Read chosen files',identity=self.identity,plan=self.plan,workspace_selection=self.selection)
            self.assertTrue(dup['duplicate_suppressed']);self.assertFalse(dup['queued_now'])
            with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(row)
        self.assertEqual(len(self.calls),1)

    def test_submission_ack_loss_never_crosses_model_boundary(self):
        row=self.enqueue();append=self.b.h._store.append
        def lost(*a,**kw):
            result=append(*a,**kw)
            if a[1]=='chat_workspace_submitted':raise OSError('submission acknowledgement lost')
            return result
        with patch.object(self.b.h._store,'append',side_effect=lost),self.assertRaises(OSError):self.run_one(row)
        self.assertFalse(self.calls);self.close_claim_result();self.reopen()
        self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'uncertain')
        self.assertEqual(len(next(iter(self.b.h._load()['workspace_lifecycle'].values()))['submitted']),1)

    def test_accepted_terminal_ack_loss_is_inspectable_without_resending(self):
        row=self.enqueue();append=self.b.h._store.append
        def lost(*a,**kw):
            result=append(*a,**kw)
            if a[1]=='chat_workspace_terminal':raise OSError('acceptance acknowledgement lost')
            return result
        with patch.object(self.b.h._store,'append',side_effect=lost),self.assertRaises(OSError):self.run_one(row)
        self.reopen();row=self.b.q.inspect()['entries'][0]
        view=self.call('workspace_status',chat_id=self.b.c.a,entry_id=row['entry_id'],version=row['version'])
        self.assertEqual(view['readback']['status'],'accepted');self.assertEqual(len(self.calls),1)
        self.assertEqual(self.b.q.pending()['total'],0)

    def test_operator_cancel_targets_only_active_workspace_run(self):
        row=self.enqueue();entered=threading.Event();release=threading.Event();seen=[]
        def transport(packet,token):entered.set();release.wait(3);return response(final()),packet['auth']['mode'],'fixture'
        def service():
            if entered.is_set() and not seen:
                seen.append(self.call('cancel_run',chat_id=self.b.c.a,entry_id=row['entry_id']));release.set()
        self.rt.perform_model_http_request=transport;self.rt.service_runtime_control_during_model_wait=service
        try:
            with self.assertRaises(WorkCancelled):self.call('run_workspace',chat_id=self.b.c.a,entry_id=row['entry_id'],version=row['version'],timeout=2)
        finally:release.set()
        self.assertTrue(seen[0]['success']);self.assertIsNone(self.operator.active)
        self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'cancelled')

    def test_operator_prepare_enqueue_run_status_and_exact_original(self):
        selected=self.select();chat=self.b.c.a
        prepared=self.call('prepare_workspace',chat_id=chat,sources=selected['manifest']['entries'],workspace_policy=selected['policy'],selection_revision=2)
        self.assertTrue(prepared['success']);selected=prepared['readback']['selection']
        fields=dict(chat_id=chat,identity=dict(client_id='op372',request_id='one',message_id='one'),text='Finish',plan=prepare_plan(self.rt,self.b.c.catalog,chat).to_dict(),context_reference=None,workspace_selection=selected)
        row=self.call('enqueue_workspace',**fields)['readback']['receipt']
        pre=self.call('workspace_status',chat_id=chat,entry_id=row['entry_id'],version=row['version']);self.assertEqual(pre['readback']['status'],'not_recorded')
        result=self.call('run_workspace',chat_id=chat,entry_id=row['entry_id'],version=row['version'],timeout=2)
        self.assertTrue(result['success'],result);view=result['readback'];self.assertNotIn('output_text',view)
        status=self.call('workspace_status',chat_id=chat,entry_id=row['entry_id'],version=view['input']['version']);self.assertEqual(status['readback']['status'],'accepted')
        ref=view['response'];read=self.call('read_original',chat_id=chat,event_id=ref['event_id'],event_hash=ref['event_hash'],offset=0,limit=100)
        self.assertEqual(read['readback']['text'],'Workspace answer');self.assertTrue(self.call('enqueue_workspace',**fields)['readback']['duplicate_suppressed'])

    def test_model_actor_and_extra_selection_fields_never_gain_workspace_authority(self):
        row=self.enqueue();fields=dict(chat_id=self.b.c.a,entry_id=row['entry_id'],version=row['version'],timeout=2)
        self.assertFalse(self.call('run_workspace',is_user=False,**fields)['success']);self.assertFalse(self.calls)
        with self.assertRaises(ValueError):encode_request(action='run_workspace',session_id='guarded372',owner_id='owner372',**fields,path='outside')

    def test_cli_uses_existing_request_file_and_refuses_stopped_runtime(self):
        row=self.enqueue();value=dict(action='run_workspace',session_id='guarded372',owner_id='owner372',chat_id=self.b.c.a,entry_id=row['entry_id'],version=row['version'],timeout=2)
        path=self.b.c.root/'request.json';path.write_bytes(canonical(value));args=aurora_cli.build_parser().parse_args(['chats','--request-file',str(path),'--json'])
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':True}}),patch('aurora_cli.submit_command',return_value=0) as submit:
            self.assertEqual(aurora_cli.chats_command(args),0);command=submit.call_args.args[1];self.assertEqual(parse_arguments([command.split('(',1)[1][:-1]]),value)
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':False}}),patch('aurora_cli.submit_command') as submit:
            with self.assertRaises(ValueError):aurora_cli.chats_command(args)
            submit.assert_not_called()

    def test_main_wrapper_uses_existing_runtime_and_exact_workspace_entry(self):
        tree=ast.parse((Path(__file__).resolve().parents[1]/'aurora2.py').read_text(encoding='utf-8-sig'))
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='run_scoped_workspace_input')
        marker=object();scope=dict(__name__='fixture',sys=SimpleNamespace(modules={'fixture':marker}))
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'workspace-wrapper-fixture','exec'),scope)
        with patch('aurora_chat_workspace_runtime.run_workspace_input',return_value='wired') as run:
            self.assertEqual(scope['run_scoped_workspace_input']('catalog','chat','entry','version',timeout=2),'wired')
            run.assert_called_once_with(marker,'catalog','chat','entry','version',timeout=2)


if __name__=='__main__':unittest.main()
