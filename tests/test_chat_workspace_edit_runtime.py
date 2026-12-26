"""WE2a real local owners/read files, synthetic transport and exact operator commands."""
from copy import deepcopy
import hashlib
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import aurora_cli
from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_operator import encode_request,parse_arguments
from aurora_chat_runtime import prepare_plan
from aurora_chat_workspace_runtime import run_workspace_input,run_workspace_edit_input
from aurora_chat_workspace_edit_runtime import prepare_workspace_edit_selection,inspect_workspace_edit
from aurora_chat_workspace_edit_policy import PROPOSAL_SCHEMA
from aurora_chat_workspace_policy import workspace_policy
from aurora_direct_files import _WindowsFiles
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_workspace_runtime as read_runtime
from tests import test_chat_workspace_results as reads


def candidate(text='PROPOSED_REPLACEMENT',**kwargs):
    return dict(schema=PROPOSAL_SCHEMA,proposal_id='candidate-1',target_id='source',replacement_text=text,rationale='Preserve BLUE')|kwargs


@unittest.skipUnless(os.name=='nt','Qualified NTFS read owners required')
class EditRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.b=read_runtime.WorkspaceRuntimeTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.rt=self.b.rt;self.q=self.b.b.q;self.h=self.b.b.h;self.chat=self.b.b.c.a
        self.assertTrue(self.b.b.service.close());self.b.b.d.b['file_write_mode']='in_place_with_backup'
        self.b.b.d.policy.write_bytes(canonical(self.b.b.d.b));self.b.b.service=self.b.b.d.select();self.rt.DIRECT_TOOLS=self.b.b.service
        self.rt.run_scoped_workspace_edit_input=lambda *a,**kw:run_workspace_edit_input(self.rt,*a,**kw)
        self.calls=self.b.calls;self.call=self.b.call
    def select(self,data=b'Keep BLUE.',*,deadline=30,excerpt=1024):
        self.data=data;(self.b.b.d.workspace/'input.txt').write_bytes(data)
        self.sources=[dict(source_id='source',label='Target',path='input.txt',expected_sha256=hashlib.sha256(data).hexdigest(),source_bytes=len(data))]
        self.policy=workspace_policy(limits=dict(excerpt_bytes=excerpt,deadline_seconds=deadline))
        self.prepared=prepare_workspace_edit_selection(self.rt,self.b.b.c.catalog,self.chat,sources=self.sources,policy=self.policy,revision=1,target_id='source')
        return self.prepared
    def enqueue(self,prepared=None,*,context=None,text='Propose selected edit'):
        p=prepared or self.select();self.plan=prepare_plan(self.rt,self.b.b.c.catalog,self.chat)
        self.identity=dict(client_id='edit377',request_id='one',message_id='one')
        self.fields=dict(chat_id=self.chat,identity=self.identity,text=text,plan=self.plan.to_dict(),context_reference=context,
            workspace_selection=p['selection'],edit_selection=p['edit_selection'])
        result=self.call('enqueue_edit',**self.fields);self.assertTrue(result['success'],result);return result['readback']['receipt']
    def run_one(self,row):return run_workspace_edit_input(self.rt,self.b.b.c.catalog,self.chat,row['entry_id'],row['version'],timeout=2)
    def normal(self,text='PROPOSED_REPLACEMENT'):
        self.b.script=lambda packet:read_runtime.proposal(reads.read_call()) if not self.b.results(packet) else candidate(text)
    def status(self):
        row=self.q.inspect()['entries'][0]
        return self.call('edit_status',chat_id=self.chat,entry_id=row['entry_id'],version=row['version'])['readback']
    def test_prepare_observes_exact_target_without_content_or_model_execution(self):
        p=self.select();self.assertTrue(p['target_revision_observed']);self.assertTrue(p['target_identity_observed'])
        self.assertTrue(p['file_contents_read']);self.assertFalse(p['file_contents_returned']);self.assertFalse(self.calls)
        self.assertGreater(p['edit_selection']['target_identity']['file_id'],0);self.assertEqual(p['verified_bytes'],len(self.data))
        self.assertIsNone(self.b.b.service.output);self.assertEqual(self.q.pending()['total'],0)
    def test_stale_target_revision_and_wrong_capability_reject(self):
        self.select();self.sources[0]['expected_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'revision/size changed'):
            prepare_workspace_edit_selection(self.rt,self.b.b.c.catalog,self.chat,sources=self.sources,policy=self.policy,revision=1,target_id='source')
        self.assertFalse(self.calls);self.assertEqual(self.q.pending()['total'],0)
    def test_locked_observation_and_model_actor_cannot_prepare(self):
        self.select();fields=dict(chat_id=self.chat,sources=self.sources,workspace_policy=self.policy,selection_revision=2,
            target_id='source',editor_policy='unknown',max_target_bytes=8192,max_replacement_bytes=None)
        self.assertFalse(self.call('prepare_edit',is_user=False,**fields)['success'])
        with patch.object(self.rt,'require_runtime_setting_unlocked',side_effect=ValueError('locked')):
            self.assertFalse(self.call('prepare_edit',**fields)['success'])
        self.assertFalse(self.calls)
    def test_two_requests_save_proposal_and_release_owners_without_write(self):
        row=self.enqueue();self.normal()
        with patch('aurora_direct_write.write_direct_file',side_effect=AssertionError('never write')):out=self.run_one(row)
        self.assertEqual(out['status'],'proposed');self.assertEqual(out['proposal_status'],'proposed');self.assertEqual(out['request_count'],2)
        self.assertIsNone(out['output_text']);self.assertFalse(out['write_dispatched']);self.assertFalse(out['application_available'])
        self.assertEqual((self.b.b.d.workspace/'input.txt').read_bytes(),self.data);self.assertFalse(list(self.b.b.d.workspace.glob('.aurora-original-*')))
        self.b.close_claim_result();self.assertIsNone(self.b.b.service.output)
        self.assertEqual(self.q.inspect()['entries'][0]['workspace_execution'],'explicit_run_edit_proposal_only')
    def test_no_change_remains_proposed_not_applied(self):
        row=self.enqueue();self.normal(self.data.decode());out=self.run_one(row)
        self.assertEqual(out['proposal_status'],'no_change');self.assertEqual(out['before_sha256'],out['after_sha256']);self.assertFalse(out['write_dispatched'])
    def test_operator_prepare_enqueue_run_status_and_bounded_original(self):
        self.select();p=self.call('prepare_edit',chat_id=self.chat,sources=self.sources,workspace_policy=self.policy,selection_revision=2,
            target_id='source',editor_policy='unknown',max_target_bytes=8192,max_replacement_bytes=None)
        self.assertTrue(p['success']);row=self.enqueue(p['readback']);self.normal()
        result=self.call('run_edit',chat_id=self.chat,entry_id=row['entry_id'],version=row['version'],timeout=2)
        self.assertTrue(result['success'],result);self.assertNotIn('PROPOSED_REPLACEMENT',canonical(result).decode())
        view=self.status();self.assertTrue(view['proposal_complete']);self.assertNotIn('replacement_text',canonical(view).decode())
        self.assertEqual(view['recorded_results'],1);ref=view['candidate_reference']
        original=self.call('read_original',chat_id=self.chat,**ref,offset=0,limit=2048)
        self.assertTrue(original['success']);self.assertIn('PROPOSED_REPLACEMENT',canonical(original).decode())
    def test_raw_candidate_redaction_refuses_hidden_variant_before_save(self):
        row=self.enqueue();self.normal('private-token')
        with self.assertRaisesRegex(ValueError,'Changed/redacted'):self.run_one(row)
        state=self.h._load();self.assertEqual(len(state['workspace_responses']),1);self.assertFalse(self.status()['proposal_complete'])
        self.assertNotIn('private-token',canonical(state['events']).decode());self.b.close_claim_result()
    def test_redacted_or_partial_target_cannot_form_proposal(self):
        row=self.enqueue(self.select(b'private-token'))
        self.normal()
        with self.assertRaisesRegex(ValueError,'redacted'):self.run_one(row)
        self.assertFalse(self.status()['proposal_complete']);self.b.close_claim_result()
    def test_source_change_after_saved_read_does_not_reread_or_write(self):
        row=self.enqueue();self.normal();old=self.b.transport
        def transport(packet,token):
            if self.calls:(self.b.b.d.workspace/'input.txt').write_bytes(b'UNRELATED LATER REVISION')
            return old(packet,token)
        self.rt.perform_model_http_request=transport;out=self.run_one(row)
        self.assertEqual(out['before_sha256'],hashlib.sha256(self.data).hexdigest());self.assertEqual(out['request_count'],2)
        self.assertEqual((self.b.b.d.workspace/'input.txt').read_bytes(),b'UNRELATED LATER REVISION')
    def test_plain_and_read_entries_cannot_consume_edit_input(self):
        row=self.enqueue()
        with self.assertRaises(ValueError):run_workspace_input(self.rt,self.b.b.c.catalog,self.chat,row['entry_id'],row['version'])
        with self.assertRaises(ChatCatalogBlocked):self.b.b.c.run_one(row)
        self.assertEqual(self.q.pending()['total'],1);self.assertFalse(self.calls)
    def test_edit_entry_cannot_consume_read_input(self):
        row=self.b.enqueue(selection=self.select()['selection'])
        with self.assertRaises(ValueError):self.run_one(row)
        self.assertEqual(self.q.pending()['total'],1);self.assertFalse(self.calls)
    def test_model_tool_calls_unknown_mixed_proposal_and_standard_final_reject(self):
        row=self.enqueue();self.b.script=lambda packet:candidate(approved=True)
        with self.assertRaises(ValueError):self.run_one(row)
        self.assertEqual(len(self.calls),1);self.assertFalse(self.status()['proposal_complete'])
    def test_duplicate_input_run_and_restart_never_resubmit(self):
        row=self.enqueue();self.normal();out=self.run_one(row)
        dup=self.call('enqueue_edit',**self.fields);self.assertTrue(dup['readback']['duplicate_suppressed'])
        with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(row)
        self.assertEqual(len(self.calls),2)
        self.b.reopen();self.q=self.b.b.q;self.h=self.b.b.h
        view=self.status();self.assertTrue(view['proposal_complete']);self.assertEqual(view['candidate_reference'],out['response'])
        row=self.q.inspect()['entries'][0]
        with self.assertRaises((ValueError,ChatCatalogBlocked)):self.run_one(row)
        self.assertEqual(self.q.pending()['total'],0);self.assertEqual(len(self.calls),2)
    def test_exact_operator_cancel_discards_inflight_output(self):
        row=self.enqueue();entered=threading.Event();release=threading.Event();seen=[]
        def provider(packet,token):entered.set();release.wait(3);return read_runtime.response(candidate()),packet['auth']['mode'],'fixture'
        def control():
            if entered.is_set() and not seen:
                seen.append(self.call('cancel_run',chat_id=self.chat,entry_id=row['entry_id']));release.set()
        self.rt.perform_model_http_request=provider;self.rt.service_runtime_control_during_model_wait=control
        try:
            with self.assertRaises(WorkCancelled):self.call('run_edit',chat_id=self.chat,entry_id=row['entry_id'],version=row['version'],timeout=2)
        finally:release.set()
        self.assertTrue(seen[0]['success']);self.assertIsNone(self.b.operator.active);self.b.close_claim_result()
        self.assertEqual(self.status()['status'],'cancelled')
    def test_terminal_ack_loss_stays_saved_proposal_without_retry(self):
        row=self.enqueue();self.normal();append=self.h._store.append
        def lost(*a,**kw):
            result=append(*a,**kw)
            if a[1]=='chat_workspace_terminal':raise OSError('lost terminal acknowledgement')
            return result
        with patch.object(self.h._store,'append',lost),self.assertRaises(OSError):self.run_one(row)
        self.b.reopen();self.q=self.b.b.q;self.h=self.b.b.h
        self.assertTrue(self.status()['proposal_complete']);self.assertEqual(len(self.calls),2)
    def test_request_admission_ack_loss_sends_nothing(self):
        row=self.enqueue();self.normal();append=self.h._store.append
        def lost(*a,**kw):
            result=append(*a,**kw)
            if a[1]=='chat_workspace_submitted':raise OSError('lost submission acknowledgement')
            return result
        with patch.object(self.h._store,'append',lost),self.assertRaises(OSError):self.run_one(row)
        self.assertFalse(self.calls);self.b.close_claim_result()
    def test_cli_preserves_new_action_and_stopped_runtime_guard(self):
        p=self.select();value=dict(action='enqueue_edit',session_id=self.rt.COMMAND_LOG_SESSION_ID,owner_id=self.b.operator.owner_id,
            chat_id=self.chat,identity=dict(client_id='cli377',request_id='one',message_id='one'),text='Propose',
            plan=prepare_plan(self.rt,self.b.b.c.catalog,self.chat).to_dict(),context_reference=None,workspace_selection=p['selection'],edit_selection=p['edit_selection'])
        path=self.b.b.c.root/'edit-request.json';path.write_bytes(canonical(value));args=aurora_cli.build_parser().parse_args(['chats','--request-file',str(path),'--json'])
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':True}}),patch('aurora_cli.submit_command',return_value=0) as submit:
            self.assertEqual(aurora_cli.chats_command(args),0);command=submit.call_args.args[1];self.assertEqual(parse_arguments([command.split('(',1)[1][:-1]]),value)
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':False}}),patch('aurora_cli.submit_command') as submit:
            with self.assertRaises(ValueError):aurora_cli.chats_command(args)
            submit.assert_not_called()
    def test_maximum_target_generation_observes_bounded_cost(self):
        self.assertTrue(self.b.b.service.close());self.b.b.d.b['limits'].update(timeout_seconds=120,max_read_bytes=4096)
        self.b.b.d.policy.write_bytes(canonical(self.b.b.d.b));self.b.b.service=self.b.b.d.select();self.rt.DIRECT_TOOLS=self.b.b.service
        row=self.enqueue(self.select(b'x'*8192,deadline=120,excerpt=2048))
        def script(packet):
            results=self.b.results(packet)
            if not results:return read_runtime.proposal(reads.read_call(offset=0,limit=2048))
            if len(results)==1:return read_runtime.proposal(*[reads.read_call(call_id='read-'+str(i),offset=i*2048,limit=2048) for i in range(1,4)])
            return candidate('smaller')
        self.b.script=script;start=time.monotonic();out=self.run_one(row);elapsed=time.monotonic()-start
        self.assertEqual(out['before_bytes'],8192);self.assertEqual(out['tool_call_count'],4);self.assertEqual(out['request_count'],3)
        self.assertEqual(out['verification_bytes'],32768);self.assertLess(elapsed,120)
        print('MAX_TARGET_GENERATION_SECONDS='+str(round(elapsed,3)),flush=True)


if __name__=='__main__':unittest.main()
