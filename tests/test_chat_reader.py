"""AC1a exact proposal/read/result lifecycle; no model submission or runtime loop."""
from copy import deepcopy
import hashlib
import json
import unittest
import uuid
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_reader import ChatReaderSession, inspect_reader_call, parse_proposal, PROPOSAL_SCHEMA
from aurora_chat_reader_policy import history_reader_policy
from aurora_chat_runtime import prepare_plan
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_runtime as fixtures


def page(call_id='page',limit=30):return dict(call_id=call_id,operation='history_page',arguments=dict(after=0,limit=limit))
def original(ref,call_id='original',offset=0,limit=2048):
    return dict(call_id=call_id,operation='read_original',arguments=dict(event_id=ref['event_id'],event_hash=ref['event_hash'],offset=offset,limit=limit))
def reference(receipt):return {k:receipt[k] for k in ('event_id','event_hash')}


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.ChatRuntimeTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.owner=self.base.catalog;self.chat=self.base.a;self.q=self.base.q;self.h=self.owner.open_history(self.chat)
        self.sessions=[];self.claims=[];self.addCleanup(self.close_sessions);self.serial=0

    def close_sessions(self):
        for session in self.sessions:session.close()
        for claim in self.claims:
            if not claim.closed and not claim.owner.closed:claim.close()

    def seed(self,text='Rare constraint: preserve the blue triangle.',chat=None):
        chat=chat or self.chat;self.serial+=1;q=self.owner.open_inputs(chat);h=self.owner.open_history(chat)
        ident=dict(client_id='seed357',request_id=str(self.serial),message_id=str(self.serial))
        r=q.enqueue(text,identity=ident,plan=prepare_plan(self.base.runtime,self.owner,chat))['receipt']
        ref=h.record_input(r['entry_id'],r['version']);q.cancel(r['entry_id'],r['version']);return reference(ref)

    def start(self,limits=None,check=lambda:None,clock=None):
        self.serial+=1;ident=dict(client_id='reader357',request_id=str(self.serial),message_id=str(self.serial))
        r=self.q.enqueue('Recover a prior constraint',identity=ident,plan=prepare_plan(self.base.runtime,self.owner,self.chat),
            reader_policy=history_reader_policy(limits=limits))['receipt']
        claim=self.q.claim(r['entry_id'],r['version'],reader_binding=r['reader_attempt']);self.claims.append(claim)
        s=ChatReaderSession(self.h,claim,check=check,**({'clock':clock} if clock else {}));self.sessions.append(s);return s

    def response(self,s,calls=None,content=None,request=None,digest=None):
        content=content if content is not None else canonical(dict(schema=PROPOSAL_SCHEMA,calls=calls if calls is not None else [page()])).decode()
        request=request or 'turn-'+uuid.uuid4().hex;digest=digest or hashlib.sha256(b'synthetic prepared request').hexdigest()
        result=s.record_response(request,digest,content)
        return reference(result['receipt']),result,request,digest,content

    def reopen(self):
        self.close_sessions();self.owner.close()
        self.owner=self.base.catalog=ChatCatalog(self.base.root/'catalog',legacy_root=self.base.root/'legacy',allow_settings=True)
        self.q=self.base.q=self.owner.open_inputs(self.chat);self.h=self.owner.open_history(self.chat)

    def test_metadata_then_exact_original_returns_rare_constraint_with_durable_lineage(self):
        source=self.seed();s=self.start();ref,_,_,_,_=self.response(s)
        first=s.execute_call(ref,'page');self.assertEqual(first['status'],'recorded')
        self.assertNotIn('Rare constraint',first['serialized_result'])
        self.assertIn(source['event_id'],str(first['result']['entries']))
        second_ref,_,_,_,_=self.response(s,[original(source)])
        second=s.execute_call(second_ref,'original')
        self.assertEqual(second['result']['text'],'Rare constraint: preserve the blue triangle.')
        self.assertEqual(second['result']['event_hash'],source['event_hash'])
        self.assertEqual(second['serialized_result'],canonical(second['result']).decode())
        self.assertEqual(second['emitted_bytes'],len(second['serialized_result'].encode('utf-8')))
        self.assertFalse(second['included_in_model_context']);self.assertFalse(self.base.calls)
        self.assertEqual(self.h.inspect()['total_turns'],0)
        self.assertEqual(self.q.inspect()['entries'][-1]['phase'],'claimed')

    def test_mixed_or_malformed_proposals_are_wholly_inert(self):
        policy=history_reader_policy()
        variants=[{'schema':PROPOSAL_SCHEMA,'calls':[page(),dict(call_id='write',operation='write_file',arguments={})]},
            {'schema':PROPOSAL_SCHEMA,'calls':[page(),page()]},dict(schema=PROPOSAL_SCHEMA,calls=[],extra=True),
            dict(schema=PROPOSAL_SCHEMA,calls=[dict(page(),arguments=dict(after=False,limit=1))]),
            dict(schema=PROPOSAL_SCHEMA,calls=[dict(page(),arguments=dict(after=0,limit=31))]),
            dict(schema=PROPOSAL_SCHEMA,calls=[dict(page(),arguments=dict(after=0,limit=1,chat_id=self.base.b))])]
        for value in variants:
            with self.assertRaises(ValueError):parse_proposal(canonical(value).decode(),policy)
        for value in ('READ_FILE(x)','```json\n{}\n```','{"schema":"x","schema":"y","calls":[]}'):
            with self.assertRaises(ValueError):parse_proposal(value,policy)
        s=self.start();ref,result,_,_,_=self.response(s,content=canonical(variants[0]).decode())
        self.assertEqual(result['decision']['kind'],'inert')
        with self.assertRaises(ValueError):s.execute_call(ref,'page')
        self.assertFalse(self.h._load().get('reader_calls'));self.assertFalse(self.base.calls)

    def test_literal_reply_is_preserved_without_legacy_dispatch_or_final_completion(self):
        s=self.start();text='TYPE(hello) and RUN_PROCESS(x) are just text.'
        ref,result,_,_,_=self.response(s,content=text)
        self.assertEqual(result['decision']['kind'],'inert')
        self.assertEqual(self.h.read(**ref)['payload']['content'],text)
        self.assertEqual(self.h.inspect()['total_turns'],0);self.assertFalse(self.base.calls)

    def test_repeated_call_returns_same_recorded_result_without_appending_or_recounting(self):
        s=self.start();ref,_,_,_,_=self.response(s);first=s.execute_call(ref,'page');before=self.h.inspect()['total_events']
        first['result']['entries'].clear();second=s.execute_call(ref,'page')
        self.assertTrue(second['duplicate']);self.assertTrue(second['result']['entries'])
        self.assertEqual(self.h.inspect()['total_events'],before)
        self.assertEqual(len(self.h._load()['reader_calls']),1)

    def test_response_duplicate_conflicting_payload_and_cross_response_call_reuse(self):
        s=self.start();ref,r,request,digest,content=self.response(s)
        self.assertTrue(s.record_response(request,digest,content)['receipt']['duplicate'])
        for changed in ((request,'0'*64,content),(request,digest,content+' ')):
            with self.assertRaises(ValueError):s.record_response(*changed)
        s.execute_call(ref,'page');_,r2,_,_,_=self.response(s)
        self.assertEqual(r2['decision'],dict(kind='rejected',reason='call_id_already_proposed'))
        self.assertEqual(len(self.h._load()['reader_calls']),1)

    def test_foreign_original_and_bad_hash_are_rejected_without_leaking_other_chat(self):
        foreign=self.seed('OTHER_CHAT_PRIVATE',chat=self.base.b);local=self.seed();s=self.start()
        ref,_,_,_,_=self.response(s,[original(foreign,'foreign'),original(dict(local,event_hash='0'*64),'bad_hash')])
        for name in ('foreign','bad_hash'):
            r=s.execute_call(ref,name);self.assertEqual(r['result']['reason'],'original_unavailable_in_this_chat')
            self.assertNotIn('OTHER_CHAT_PRIVATE',r['serialized_result'])

    def test_response_reference_scope_hash_and_call_selection_are_exact(self):
        s=self.start();ref,_,_,_,_=self.response(s)
        for bad in (dict(ref,event_hash='0'*64),dict(ref,event_id='h-'+'0'*64),dict(ref,extra=True)):
            with self.assertRaises(ValueError):s.execute_call(bad,'page')
        with self.assertRaises(ValueError):s.execute_call(ref,'unproposed')
        self.assertFalse(self.h._load().get('reader_calls'))

    def test_utf8_serialized_bytes_character_ranges_and_empty_end_excerpt(self):
        source=self.seed('猫😀constraint');s=self.start()
        ref,_,_,_,_=self.response(s,[original(source,'part',1,2),original(source,'end',12,2),original(source,'past',13,2)])
        r=s.execute_call(ref,'part');self.assertEqual(r['result']['text'],'😀c')
        self.assertEqual(r['emitted_bytes'],len(canonical(r['result'])))
        self.assertEqual(s.execute_call(ref,'end')['result']['text'],'')
        self.assertEqual(s.execute_call(ref,'past')['result']['reason'],'offset_past_original')

    def test_byte_budget_rejects_oversized_result_without_truncating_original(self):
        source=self.seed('猫'*2048);s=self.start(limits={'result_bytes':1024})
        ref,_,_,_,_=self.response(s,[original(source)])
        r=s.execute_call(ref,'original');self.assertEqual(r['result']['reason'],'result_byte_budget_exceeded')
        self.assertLessEqual(r['emitted_bytes'],1024)
        self.assertEqual(len(self.h.read(**source)['payload']['input']['message']['text']),2048)

    def test_tiny_result_budget_refuses_before_call_admission(self):
        s=self.start(limits={'result_bytes':1});ref,_,_,_,_=self.response(s)
        with self.assertRaises(ValueError):s.execute_call(ref,'page')
        self.assertFalse(self.h._load().get('reader_calls'))

    def test_total_proposed_calls_are_bounded_before_partial_next_batch(self):
        s=self.start(limits={'tool_calls':2});ref,_,_,_,_=self.response(s,[page('first',1)])
        s.execute_call(ref,'first');ref2,r,_,_,_=self.response(s,[page('second',1),page('third',1)])
        self.assertEqual(r['decision']['reason'],'remaining_call_budget_exceeded')
        with self.assertRaises(ValueError):s.execute_call(ref2,'second')
        self.assertEqual(len(self.h._load()['reader_calls']),1)

    def test_observed_response_budget_and_outstanding_calls_block_continuation(self):
        s=self.start(limits={'model_requests':1});ref,_,_,_,_=self.response(s)
        s.execute_call(ref,'page')
        with self.assertRaises(ValueError):self.response(s,[page('next')])
        self.assertEqual(len(self.h._load()['reader_responses']),1)

    def test_unexecuted_proposal_cannot_be_skipped_by_another_response(self):
        s=self.start();self.response(s)
        with self.assertRaises(ValueError):self.response(s,[page('next')])
        self.assertEqual(len(self.h._load()['reader_responses']),1)

    def test_deadline_cannot_be_reset_by_another_helper_and_expiry_does_not_read(self):
        now=[0];s=self.start(limits={'deadline_seconds':2},clock=lambda:now[0]);ref,_,_,_,_=self.response(s)
        with self.assertRaises(ValueError):ChatReaderSession(self.h,s.claim)
        now[0]=2
        with self.assertRaises(ChatCatalogBlocked):s.execute_call(ref,'page')
        self.assertFalse(self.h._load().get('reader_calls'))

    def test_cancel_after_admission_leaves_unresolved_record_and_refuses_replay(self):
        s=self.start();ref,_,_,_,_=self.response(s)
        def cancel():
            if self.h._load()['events'][-1]['kind']=='chat_reader_call':raise WorkCancelled('fixture read cancelled')
        s.check=cancel
        with self.assertRaises(WorkCancelled):s.execute_call(ref,'page')
        self.assertEqual(inspect_reader_call(self.h,ref,'page')['status'],'unresolved')
        s.check=lambda:None
        with self.assertRaises(ChatCatalogBlocked):s.execute_call(ref,'page')
        self.reopen();self.assertEqual(inspect_reader_call(self.h,ref,'page')['status'],'unresolved')
        self.assertEqual(self.q.pending()['total'],0)

    def test_result_committed_before_lost_ack_can_be_inspected_after_restart(self):
        s=self.start();ref,_,_,_,_=self.response(s);append=self.h._store.append
        def lost(*a,**kw):
            result=append(*a,**kw)
            if a[1]=='chat_reader_result':raise OSError('ack lost')
            return result
        with patch.object(self.h._store,'append',side_effect=lost):
            with self.assertRaises(OSError):s.execute_call(ref,'page')
        self.assertTrue(self.h.faulted);self.reopen();before=self.h.inspect()['total_events']
        result=inspect_reader_call(self.h,ref,'page');self.assertEqual(result['status'],'recorded')
        self.assertFalse(result['replay_attempted']);self.assertEqual(self.h.inspect()['total_events'],before)
        self.assertEqual(self.q.inspect()['entries'][0]['phase'],'not_sent')
        self.assertFalse(self.q.inspect()['entries'][0]['request_started'])
        with self.assertRaises(ChatCatalogBlocked):s.execute_call(ref,'page')

    def test_call_admission_ack_loss_does_not_guess_or_rerun_read(self):
        s=self.start();ref,_,_,_,_=self.response(s);append=self.h._store.append
        def lost(*a,**kw):
            result=append(*a,**kw)
            if a[1]=='chat_reader_call':raise OSError('admission ack lost')
            return result
        with patch.object(self.h._store,'append',side_effect=lost):
            with self.assertRaises(OSError):s.execute_call(ref,'page')
        self.reopen();self.assertEqual(inspect_reader_call(self.h,ref,'page')['status'],'unresolved')
        self.assertFalse(self.h._load().get('reader_results'))

    def test_external_history_change_during_read_prevents_publication(self):
        s=self.start();ref,_,_,_,_=self.response(s);changed=[]
        def change():
            if not changed and self.h._load()['events'][-1]['kind']=='chat_reader_call':
                changed.append(True);self.h.save_context(dict(instructions='external',references=[]),
                    expected_version=self.h.context()['version'],request_id='outside')
        s.check=change
        with self.assertRaises(ChatCatalogBlocked):s.execute_call(ref,'page')
        self.assertEqual(inspect_reader_call(self.h,ref,'page')['status'],'unresolved')

    def test_capacity_is_reserved_before_proposal_or_read_admission(self):
        s=self.start();before=self.h.inspect()['total_events']
        with patch('aurora_chat_history.MAX_EVENTS',before+1):
            with self.assertRaises(ValueError):self.response(s)
        self.assertEqual(self.h.inspect()['total_events'],before)
        ref,_,_,_,_=self.response(s);before=self.h.inspect()['total_events']
        with patch('aurora_chat_history.MAX_EVENTS',before+1):
            with self.assertRaises(ValueError):s.execute_call(ref,'page')
        self.assertEqual(self.h.inspect()['total_events'],before)

    def test_forged_result_is_rejected_by_history_reducer(self):
        s=self.start();ref,_,_,_,_=self.response(s)
        def cancel():
            if self.h._load()['events'][-1]['kind']=='chat_reader_call':raise WorkCancelled('fixture')
        s.check=cancel
        with self.assertRaises(WorkCancelled):s.execute_call(ref,'page')
        state=self.h._load();call=list(state['reader_calls'].values())[0];before=len(state['events'])
        payload=dict(schema='aurora.chat-history.v1',scope=self.h.scope,call_event_id=call['event_id'],result={'text':'fabricated'})
        with self.assertRaises(ValueError):self.h._append('chat_reader_result',payload,call['event_id'],call['operation_id'])
        self.assertEqual(self.h.inspect()['total_events'],before)

    def test_new_owner_and_other_chat_cannot_reuse_live_claim(self):
        s=self.start()
        with self.assertRaises(ValueError):ChatReaderSession(self.owner.open_history(self.base.b),s.claim)
        self.reopen()
        with self.assertRaises((TypeError,ChatCatalogBlocked)):ChatReaderSession(self.h,s.claim)

    def test_plain_followup_does_not_import_reader_decisions_or_results(self):
        s=self.start();ref,_,_,_,_=self.response(s);s.execute_call(ref,'page')
        self.close_sessions();row,_,_=self.base.enqueue(request='plain',text='Ordinary followup')
        result=self.base.run_one(row)
        self.assertEqual(self.base.calls[-1]['payload']['messages'],[dict(role='user',content='Ordinary followup')])
        self.assertEqual(result['command_execution'],'not_enabled')
        self.assertEqual(len(result['context']['omitted_input_ids']),1)


if __name__=='__main__':unittest.main()
