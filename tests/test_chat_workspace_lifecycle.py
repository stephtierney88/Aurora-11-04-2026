"""WB2a local owners, synthetic model evidence, and explicit lost-ack boundaries."""
from copy import deepcopy
import json
import unittest
import uuid
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog,ChatCatalogBlocked
from aurora_chat_runtime import prepare_plan
from aurora_chat_workspace_policy import workspace_policy,PROPOSAL_SCHEMA
from aurora_chat_workspace_results import ChatWorkspaceResults,WorkspaceDeadlineExpired
from aurora_chat_workspace_lifecycle import ChatWorkspaceTurn,FINAL_SCHEMA,inspect_workspace_turn
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled,WorkToken
from tests import test_chat_runtime as chats
from tests import test_chat_workspace_results as direct_fixtures
from tests.test_chat_workspace_policy import selected
from tests.test_chat_reader import reference
from tests.test_direct_contract import binding as direct_binding


def metadata(call_id='sources'):
    return dict(call_id=call_id,operation='workspace_sources',arguments=dict(after=0,limit=1))


class WorkspaceLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.b=chats.ChatRuntimeTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.h=self.b.catalog.open_history(self.b.a);self.q=self.b.q;self.sessions=[];self.claims=[];self.serial=0
        self.addCleanup(self.close_sessions)

    def close_sessions(self):
        for s in self.sessions:s.close()
        for c in self.claims:c.close()
        self.sessions.clear();self.claims.clear()

    def enqueue(self,limits=None,**kw):
        self.serial+=1
        declared=direct_binding();declared['limits']['timeout_seconds']=120
        selection=selected(self.h.scope,direct_binding=declared,policy=workspace_policy(limits=dict(excerpt_bytes=128,deadline_seconds=120)|(limits or {})))
        return self.q.enqueue('Read selected workspace evidence',identity=dict(client_id='wb369',request_id=str(self.serial),message_id=str(self.serial)),
            plan=prepare_plan(self.b.runtime,self.b.catalog,self.b.a),workspace_selection=selection,**kw)['receipt']

    def start(self,limits=None,context_reference=None,**kw):
        row=self.enqueue(limits,context=context_reference);binding=self.q.workspace_binding(row['entry_id'],row['version'])
        claim=self.q.claim(row['entry_id'],row['version'],workspace_binding=binding);self.claims.append(claim)
        turn=ChatWorkspaceTurn(self.h,claim,check=kw.pop('check',lambda:None),**kw);self.sessions.append(turn);return turn

    def prepare(self,s,*,request=None,body=None,sources=None,results=None):
        context=s.request_context()
        return s.prepare_request(request or 'turn-'+uuid.uuid4().hex,
            body if body is not None else dict(model='fixture',messages=context['messages']),
            sources=context['sources'] if sources is None else sources,
            result_references=context['result_references'] if results is None else results)

    def submit(self,s,p=None):return s.submit_request(reference((p or self.prepare(s))['receipt']))
    def response(self,s,ticket,*,answer=None,calls=None,content=None):
        if content is None:content=canonical(dict(schema=FINAL_SCHEMA,answer=answer) if answer is not None else dict(schema=PROPOSAL_SCHEMA,calls=calls or [metadata()])).decode()
        return s.record_response(ticket['request_id'],ticket['request_sha256'],content)
    def final(self,s,answer='Bounded answer'):
        return reference(self.response(s,self.submit(s),answer=answer)['receipt'])
    def inspect(self,s):return inspect_workspace_turn(self.h,json.loads(s.binding))
    def row(self,s):return self.q._row(s.entry_id)
    def reopen(self):
        self.b.catalog.close();self.b.catalog=ChatCatalog(self.b.root/'catalog',legacy_root=self.b.root/'legacy',allow_settings=True)
        self.h=self.b.catalog.open_history(self.b.a);self.q=self.b.q=self.b.catalog.open_inputs(self.b.a)
    def saved_metadata(self,s,calls=None):
        calls=calls or [metadata()];r=self.response(s,self.submit(s),calls=calls)
        for c in calls:
            admission=s.reserve_call(reference(r['receipt']),c['call_id']);s.publish_result(reference(admission['receipt']))
        return r

    def test_exact_claim_fifo_binding_and_ordinary_run_stays_closed(self):
        first=self.enqueue();second=self.enqueue();binding=self.q.workspace_binding(first['entry_id'],first['version'])
        for selected_binding in (None,dict(binding,owner_epoch='0'*32)):
            with self.assertRaises((ValueError,ChatCatalogBlocked)):self.q.claim(first['entry_id'],first['version'],workspace_binding=selected_binding)
        with self.assertRaises(ChatCatalogBlocked):self.q.claim(second['entry_id'],second['version'],workspace_binding=self.q.workspace_binding(second['entry_id'],second['version']))
        with self.assertRaises(ChatCatalogBlocked):self.b.run_one(first)
        claim=self.q.claim(first['entry_id'],first['version'],workspace_binding=binding);self.claims.append(claim)
        with self.assertRaises(ChatCatalogBlocked):claim.delivery([claim.identity],'preparing','turn-'+'a'*32,1,False)
        with self.assertRaises((ValueError,ChatCatalogBlocked)):self.q.workspace_binding(first['entry_id'],first['version'])
        self.assertFalse(self.b.calls)

    def test_plain_claim_cannot_receive_workspace_binding(self):
        row,_,_=self.b.enqueue();workspace=self.enqueue();binding=self.q.workspace_binding(workspace['entry_id'],workspace['version'])
        with self.assertRaises(ValueError):self.q.claim(row['entry_id'],row['version'],workspace_binding=binding)
        claim=self.q.claim(row['entry_id'],row['version']);self.claims.append(claim)
        self.assertIsNone(claim.workspace_binding)
        with self.assertRaises(ValueError):ChatWorkspaceTurn(self.h,claim,check=lambda:None)

    def test_claim_close_abandons_without_requeue(self):
        s=self.start();s.close();s.claim.close();self.assertEqual(self.row(s)['phase'],'not_sent');self.assertEqual(self.q.pending()['total'],0)
        with self.assertRaises(ChatCatalogBlocked):s.request_context()

    def test_preparation_and_submission_advance_exact_versions_once(self):
        s=self.start();initial=s.version;p=self.prepare(s);prepared=s.version
        self.assertNotEqual(initial,prepared);self.assertFalse(p['dispatch_allowed']);self.assertFalse(self.row(s)['request_started'])
        body=self.h.read(**reference(p['receipt']))['payload']
        with self.assertRaises(ValueError):s.record_response(body['request_id'],body['request_sha256'],'unsubmitted')
        t=self.submit(s,p);self.assertTrue(t['dispatch_allowed']);self.assertFalse(t['remote_submission_confirmed']);self.assertNotEqual(prepared,s.version)
        dup=self.submit(s,p);self.assertFalse(dup['dispatch_allowed']);self.assertNotIn('payload',dup)
        t['payload']['messages'].clear();self.assertTrue(self.h.read(**reference(p['receipt']))['payload']['payload']['messages'])
        with self.assertRaises(ValueError):s.record_response(t['request_id'],'0'*64,'bad producer')
        self.assertFalse(self.b.calls)

    def test_identical_request_id_returns_receipt_only_changed_intent_conflicts(self):
        s=self.start();ctx=s.request_context();body=dict(model='fixture',messages=ctx['messages']);rid='turn-'+uuid.uuid4().hex
        kw=dict(sources=ctx['sources'],result_references=[]);p=s.prepare_request(rid,body,**kw)
        dup=s.prepare_request(rid,body,**kw);self.assertTrue(dup['receipt']['duplicate']);self.assertFalse(dup['dispatch_allowed'])
        with self.assertRaises(ValueError):s.prepare_request(rid,dict(body,model='other'),**kw)
        self.submit(s,p)

    def test_no_publisher_reconstruction_or_deadline_reset(self):
        s=self.start();self.prepare(s);s.close()
        with self.assertRaises(ChatCatalogBlocked):ChatWorkspaceTurn(self.h,s.claim,check=lambda:None)
        self.reopen();r=self.q.inspect()['entries'][0];self.assertEqual(r['phase'],'uncertain');self.assertEqual(self.q.pending()['total'],0)
        with self.assertRaises((ValueError,ChatCatalogBlocked)):self.q.claim(r['entry_id'],r['version'],workspace_binding=json.loads(s.binding))

    def test_history_reopen_cannot_reset_live_claim_before_first_request(self):
        s=self.start();s.close();self.h.close();self.h=self.b.catalog.open_history(self.b.a)
        with self.assertRaises(ChatCatalogBlocked):ChatWorkspaceTurn(self.h,s.claim,check=lambda:None)
        self.assertEqual(self.inspect(s)['status'],'not_recorded');self.assertFalse(self.row(s)['request_started'])

    def test_frozen_context_and_accepted_pairs_then_only_one_workspace_pair(self):
        prior,_,_=self.b.enqueue(text='Prior request');self.b.run_one(prior)
        context=self.h.save_context(dict(instructions='Keep blue triangle.',references=[]),expected_version=self.h.context()['version'],request_id='ctx')
        s=self.start(context_reference=context['context']['reference']);request=s.request_context();self.assertIn('Keep blue triangle.',canonical(request).decode())
        self.assertIn('Prior request',canonical(request).decode());self.saved_metadata(s)
        final=self.final(s);done=s.finish(final);self.assertEqual(done['status'],'accepted');self.assertEqual(self.row(s)['phase'],'responded')
        before=self.h.inspect()['total_events'];self.assertTrue(s.finish(final)['duplicate']);self.assertEqual(before,self.h.inspect()['total_events'])
        self.close_sessions();row,_,_=self.b.enqueue(request='after',text='Continue');run=self.b.run_one(row)
        messages=self.b.calls[-1]['payload']['messages'];self.assertEqual(sum(m['content']=='Bounded answer' for m in messages),1)
        self.assertNotIn('workspace-proposal',canonical(messages).decode());self.assertEqual(run['command_execution'],'not_enabled')

    def test_identical_results_from_distinct_calls_are_referenced_once(self):
        s=self.start();self.saved_metadata(s,[metadata('a'),metadata('b')]);ctx=s.request_context()
        self.assertEqual(len(ctx['result_references']),2)
        results=[m for m in ctx['messages'] if m['content'].startswith('Workspace result')]
        self.assertEqual(len(results),2);self.assertNotEqual(results[0]['content'],results[1]['content'])
        p=self.prepare(s);self.assertGreater(self.h.read(**reference(p['receipt']))['payload']['included_result_bytes'],ctx['result_bytes'])
        r=self.response(s,self.submit(s,p),answer='Two saved results');self.assertEqual(s.finish(reference(r['receipt']))['status'],'accepted')

    def test_omitted_or_duplicated_results_refuse_request(self):
        for mode in ('omit','duplicate'):
            s=self.start();self.saved_metadata(s);ctx=s.request_context();messages=deepcopy(ctx['messages'])
            if mode=='omit':messages.pop()
            else:messages.append(deepcopy(messages[-1]))
            with self.assertRaises(ValueError):self.prepare(s,body=dict(model='fixture',messages=messages))
            s.stop(reason='invalid context');self.close_sessions()

    def test_unadmitted_proposal_or_result_gap_blocks_next_request(self):
        s=self.start();r=self.response(s,self.submit(s));ref=reference(r['receipt'])
        with self.assertRaises(ValueError):self.prepare(s)
        c=s.reserve_call(ref,'sources')
        with self.assertRaises(ValueError):self.prepare(s)
        s.publish_result(reference(c['receipt']));self.prepare(s)

    def test_request_model_options_credentials_and_sources_are_exact(self):
        for mode in ('model','credentials','temperature','source','context'):
            s=self.start();ctx=s.request_context();body=dict(model='fixture',messages=ctx['messages']);sources=ctx['sources']
            if mode=='model':body['model']='changed'
            elif mode=='credentials':body['api_key']='synthetic-not-secret'
            elif mode=='temperature':body['temperature']=777
            elif mode=='source':sources=[]
            else:body['messages']=[dict(role='user',content='changed')]
            before=self.h.inspect()['total_events']
            with self.assertRaises(ValueError):self.prepare(s,body=body,sources=sources)
            self.assertEqual(self.h.inspect()['total_events'],before);self.assertFalse(self.row(s)['request_started'])
            s.stop(reason='bad request');self.close_sessions()

    def test_request_budget_and_capacity_hold_before_admission(self):
        s=self.start(limits={'model_requests':1});self.saved_metadata(s)
        with self.assertRaises(ValueError):self.prepare(s)
        self.assertEqual(self.inspect(s)['request_count'],1);s.stop();self.close_sessions()
        s=self.start();before=self.h.inspect()['total_events']
        with patch('aurora_chat_history.MAX_EVENTS',before+2):
            with self.assertRaises(ValueError):self.prepare(s)
        with patch('aurora_chat_workspace_lifecycle.MAX_REQUEST_BYTES',10):
            with self.assertRaises(ValueError):self.prepare(s)
        self.assertEqual(self.h.inspect()['total_events'],before);self.assertFalse(self.row(s)['request_started'])

    def test_poll_checks_terminal_event_for_exact_attempt(self):
        first=self.start()
        first.check_current()
        first.stop(cancelled=True,reason='user')
        with self.assertRaisesRegex(ChatCatalogBlocked,'terminal'):first.check_current()
        first.close();first.claim.close()
        next_turn=self.start()
        self.assertIsNone(next_turn.check_current())

    def test_poll_detects_history_change_inside_live_callback(self):
        s=self.start()
        s.check_current()
        def append():
            self.h.save_context(dict(instructions='unrelated',references=[]),
                                expected_version=self.h.context()['version'],request_id='other')
        s.check=append
        with self.assertRaisesRegex(ChatCatalogBlocked,'outside this publisher'):s.check_current()

    def test_single_fresh_catalog_per_guard_still_validates_exact_claim_and_lease(self):
        s=self.start()
        with patch.object(self.b.catalog,'_refresh',wraps=self.b.catalog._refresh) as refresh, \
                patch.object(self.q,'_check_lease',wraps=self.q._check_lease) as lease, \
                patch.object(s.claim,'_validate_claim',wraps=s.claim._validate_claim) as claim:
            for n in (1,2):
                s.check_current()
                self.assertEqual((refresh.call_count,lease.call_count,claim.call_count),(n,n,n))
        with patch.object(self.q,'_guard_id',[0,0]),self.assertRaisesRegex(ChatCatalogBlocked,'lease'):
            s.check_current()
        with patch.object(self.q,'_active_claim',None),self.assertRaisesRegex(ChatCatalogBlocked,'claim expired'):
            s.request_context()
        with patch.object(s.claim,'_workspace_edit_task',b'{}'),self.assertRaisesRegex(ChatCatalogBlocked,'profile changed'):
            s.check_current()
        self.assertFalse(self.row(s)['request_started'])

    def test_clock_crossing_during_a_verified_read_withholds_poll_context_and_submission(self):
        now=[0];s=self.start(limits={'deadline_seconds':1},clock=lambda:now[0])
        prepared=self.prepare(s)
        for method,action in (('_matches_head',s.check_current),('_load',s.request_context),
                              ('_load',lambda:self.submit(s,prepared))):
            now[0]=0
            original=getattr(self.h,method)
            def late(*a,**kw):
                state=original(*a,**kw);now[0]=1;return state
            with patch.object(self.h,method,side_effect=late),self.assertRaises(WorkspaceDeadlineExpired):
                action()
        self.assertFalse(self.row(s)['request_started'])
        self.assertEqual(self.inspect(s)['submission_count'],0)
        self.assertEqual(s.stop(cancelled=True)['status'],'cancelled')

    def test_token_cancelled_during_poll_does_not_reenter_the_permission_callback(self):
        calls=[];token=WorkToken(1)
        s=self.start(work_token=token,check=lambda:calls.append(1))
        calls.clear();verify=self.h._matches_head
        def during(*args,**kw):
            matched=verify(*args,**kw)
            token.event.set()
            return matched
        with patch.object(self.h,'_matches_head',side_effect=during),self.assertRaises(WorkCancelled):
            s.check_current()
        self.assertEqual(calls,[1])
        self.assertFalse(self.row(s)['request_started'])
        self.assertEqual(s.stop(cancelled=True)['status'],'cancelled')

    def test_cancel_during_submission_readback_never_reissues_a_ticket(self):
        token=WorkToken(1);s=self.start(work_token=token)
        prepared=self.prepare(s);publish=self.h._publish_event
        def during(state,kind,*args,**kwargs):
            receipt=publish(state,kind,*args,**kwargs)
            if kind=='chat_workspace_submitted':token.event.set()
            return receipt
        with patch.object(self.h,'_publish_event',side_effect=during),self.assertRaises(WorkCancelled):
            self.submit(s,prepared)
        with self.assertRaises(WorkCancelled):self.submit(s,prepared)
        self.assertTrue(self.row(s)['request_started'])
        self.assertEqual(self.inspect(s)['submission_count'],1)
        self.assertEqual(s.stop(cancelled=True)['status'],'cancelled')
        self.assertTrue(s.stop(cancelled=True)['duplicate'])

    def test_publisher_cannot_adopt_later_unrelated_append_as_its_own_head(self):
        s=self.start()
        original=self.h._publish_event
        def append_between(state,kind,*args,**kwargs):
            receipt=original(state,kind,*args,**kwargs)
            if kind=='chat_workspace_request':
                self.h.save_context(dict(instructions='other',references=[]),
                    expected_version=self.h.context()['version'],request_id='later')
            return receipt
        with patch.object(self.h,'_publish_event',side_effect=append_between):
            prepared=self.prepare(s)
        self.assertEqual(s.head,prepared['receipt']['event_hash'])
        with self.assertRaisesRegex(ChatCatalogBlocked,'outside this publisher'):self.submit(s,prepared)
        self.assertFalse(self.row(s)['request_started'])

    def test_external_history_change_blocks_submission(self):
        s=self.start();p=self.prepare(s);self.h.save_context(dict(instructions='other',references=[]),expected_version=self.h.context()['version'],request_id='external')
        with self.assertRaises(ChatCatalogBlocked):self.submit(s,p)
        self.assertFalse(self.row(s)['request_started'])

    def test_external_input_version_cannot_be_adopted_by_publisher(self):
        s=self.start();version=s.version;s.claim._workspace_progress('preparing','turn-'+'a'*32,1,False,expected_version=version)
        with self.assertRaises((ValueError,ChatCatalogBlocked)):s.request_context()
        self.assertEqual(s.version,version)

    def test_stop_after_token_expiry_without_submission_is_not_sent(self):
        s=self.start();self.prepare(s);s.check=lambda:(_ for _ in ()).throw(WorkCancelled('fixture'))
        self.assertEqual(s.stop(reason='cancelled token')['status'],'failed');self.assertEqual(self.row(s)['phase'],'not_sent')
        self.assertTrue(s.stop()['duplicate']);self.assertIsNone(self.inspect(s)['output_text'])

    def test_late_response_rejected_and_cancel_retains_possible_submission(self):
        now=[0];s=self.start(limits={'deadline_seconds':1},clock=lambda:now[0]);ticket=self.submit(s);now[0]=2
        with self.assertRaises(ChatCatalogBlocked):self.response(s,ticket,answer='late')
        self.assertEqual(s.stop(cancelled=True)['status'],'cancelled');self.assertTrue(self.row(s)['request_started'])
        row=self.q.inspect()['entries'][0]
        with self.assertRaises(ValueError):self.q.retry(row['entry_id'],row['version'])

    def test_malformed_or_plain_final_stays_unaccepted(self):
        for text in ('ordinary prose',canonical(dict(schema=FINAL_SCHEMA,answer='x',extra=True)).decode()):
            s=self.start();r=self.response(s,self.submit(s),content=text)
            with self.assertRaises(ValueError):s.finish(reference(r['receipt']))
            self.assertIsNone(self.inspect(s)['output_text']);s.stop();self.close_sessions()

    def test_terminal_and_staged_final_block_new_result_events(self):
        s=self.start();final=self.final(s);s.finish(final)
        with self.assertRaises(ChatCatalogBlocked):s.request_context()
        with self.assertRaises(ValueError):s.stop(cancelled=True)
        with self.assertRaises(ChatCatalogBlocked):ChatWorkspaceResults.record_response(s,'turn-'+uuid.uuid4().hex,'0'*64,'late')

    def test_reducer_rejects_wrong_producer_even_through_base_writer(self):
        s=self.start();self.submit(s)
        with self.assertRaises(ValueError):ChatWorkspaceResults.record_response(s,'turn-'+uuid.uuid4().hex,'0'*64,'wrong producer')
        self.assertFalse(self.h._load().get('workspace_responses'))

    def test_supplied_only_results_cannot_gain_retroactive_request_admission(self):
        s=self.start();ChatWorkspaceResults.record_response(s,'turn-'+uuid.uuid4().hex,'0'*64,'supplied-only')
        with self.assertRaises(ValueError):self.prepare(s)
        self.assertFalse(self.row(s)['request_started'])

    def test_claim_commit_ack_loss_has_no_claim_or_queue_replay(self):
        row=self.enqueue();binding=self.q.workspace_binding(row['entry_id'],row['version']);publish=self.q._recovery._publish
        def lost(*a,**kw):publish(*a,**kw);raise OSError('claim ack lost')
        with patch.object(self.q._recovery,'_publish',side_effect=lost):
            with self.assertRaises(OSError):self.q.claim(row['entry_id'],row['version'],workspace_binding=binding)
        self.reopen();self.assertEqual(self.q.pending()['total'],0);self.assertEqual(self.q.inspect()['entries'][0]['phase'],'uncertain')

    def test_recovery_submission_ack_loss_never_returns_ticket_or_new_version(self):
        s=self.start();p=self.prepare(s);version=s.version;publish=self.q._recovery._publish
        def lost(*a,**kw):publish(*a,**kw);raise OSError('submission mirror ack lost')
        with patch.object(self.q._recovery,'_publish',side_effect=lost):
            with self.assertRaises(OSError):self.submit(s,p)
        self.assertEqual(s.version,version);self.reopen();self.assertEqual(self.inspect(s)['submission_count'],0)
        row=self.q.inspect()['entries'][0];self.assertEqual(row['phase'],'uncertain');self.assertTrue(row['request_started'])

    def test_preparation_recovery_ack_loss_blocks_ticket(self):
        s=self.start();publish=self.q._recovery._publish
        def lost(*a,**kw):publish(*a,**kw);raise OSError('prepare mirror ack lost')
        with patch.object(self.q._recovery,'_publish',side_effect=lost):
            with self.assertRaises(OSError):self.prepare(s)
        self.reopen();self.assertEqual(self.inspect(s)['request_count'],1);self.assertEqual(self.inspect(s)['submission_count'],0)
        self.assertFalse(self.q.inspect()['entries'][0]['request_started'])

    def history_gap(self,kind,commit=True):
        s=self.start();p=self.prepare(s) if kind=='chat_workspace_submitted' else None
        final=self.final(s) if kind in ('chat_workspace_final','chat_workspace_terminal') else None
        append=self.h._store.append
        def fault(*a,**kw):
            if a[1]==kind and not commit:raise OSError('before commit')
            result=append(*a,**kw)
            if a[1]==kind:raise OSError('after commit, acknowledgement lost')
            return result
        with patch.object(self.h._store,'append',side_effect=fault):
            with self.assertRaises(OSError):
                if kind=='chat_workspace_request':self.prepare(s)
                elif kind=='chat_workspace_submitted':self.submit(s,p)
                else:s.finish(final)
        self.reopen();self.assertFalse(self.b.calls);self.assertEqual(self.q.pending()['total'],0);return s

    def test_request_history_ack_loss_has_no_submission(self):
        s=self.history_gap('chat_workspace_request');self.assertEqual(self.inspect(s)['request_count'],1);self.assertEqual(self.inspect(s)['submission_count'],0)

    def test_submission_history_ack_loss_preserves_possible_submission(self):
        s=self.history_gap('chat_workspace_submitted');self.assertEqual(self.inspect(s)['submission_count'],1);self.assertEqual(self.row(s)['phase'],'uncertain')

    def test_submission_history_failure_preserves_mirror_uncertainty(self):
        s=self.history_gap('chat_workspace_submitted',False);self.assertEqual(self.inspect(s)['submission_count'],0);self.assertTrue(self.row(s)['request_started'])

    def test_final_history_ack_loss_does_not_project(self):
        s=self.history_gap('chat_workspace_final');self.assertEqual(self.inspect(s)['status'],'final_staged');self.assertIsNone(self.inspect(s)['output_text'])

    def test_acceptance_history_ack_loss_is_readable_without_replay(self):
        s=self.history_gap('chat_workspace_terminal');self.assertEqual(self.inspect(s)['status'],'accepted');self.assertEqual(self.inspect(s)['output_text'],'Bounded answer')

    def test_acceptance_failure_does_not_project_even_if_recovery_responded(self):
        s=self.history_gap('chat_workspace_terminal',False);self.assertEqual(self.inspect(s)['status'],'final_staged');self.assertEqual(self.row(s)['phase'],'responded')
        row,_,_=self.b.enqueue(request='after',text='After gap');self.b.run_one(row)
        self.assertEqual(self.b.calls[-1]['payload']['messages'],[dict(role='user',content='After gap')])

    def test_final_recovery_ack_loss_leaves_answer_staged(self):
        s=self.start();ref=self.final(s);publish=self.q._recovery._publish
        def lost(*a,**kw):publish(*a,**kw);raise OSError('final mirror ack lost')
        with patch.object(self.q._recovery,'_publish',side_effect=lost):
            with self.assertRaises(OSError):s.finish(ref)
        self.reopen();self.assertEqual(self.inspect(s)['status'],'final_staged');self.assertIsNone(self.inspect(s)['output_text']);self.assertEqual(self.row(s)['phase'],'responded')

    def test_real_scoped_direct_result_survives_request_phase_progression(self):
        d=direct_fixtures.WorkspaceResultsTests();d.setUp();self.addCleanup(d.doCleanups)
        def factory(history,entry,version,**kw):
            claim=d.q.claim(entry,version,workspace_binding=d.q.workspace_binding(entry,version));self.addCleanup(claim.close)
            return ChatWorkspaceTurn(history,claim,**kw)
        with patch.object(direct_fixtures,'ChatWorkspaceResults',factory):s=d.start()
        ticket=self.submit(s);r=self.response(s,ticket,calls=[direct_fixtures.read_call()]);c=s.reserve_call(reference(r['receipt']),'read')
        value=d.dispatch(s,c);result=d.publish(s,reference(c['receipt']),value,lambda t:t.replace('private-token','[redacted]'))
        self.assertIn('[redacted]',result['result']['text']);self.assertNotIn('private-token',canonical(s.request_context()).decode())
        final=self.final(s);self.assertEqual(s.finish(final)['status'],'accepted');self.assertFalse(d.c.calls)

    def test_retained_responses_require_reset_after_workspace_acceptance(self):
        from types import SimpleNamespace
        from aurora_responses_reasoning import ASTRA_MODEL,ResponsesReasoningError
        rt=self.b.runtime;rt.supports_temperature_override=lambda m:m!=ASTRA_MODEL
        def transport(packet,token):
            self.b.calls.append(deepcopy(packet));token.check()
            data=dict(id='resp_'+str(len(self.b.calls)),model=ASTRA_MODEL,status='completed',
                usage=dict(input_tokens=12,input_tokens_details=dict(cached_tokens=0)),
                output=[dict(type='message',role='assistant',status='completed',content=[dict(type='output_text',text='Prior answer')])])
            return SimpleNamespace(status_code=200,json=lambda:data),packet['auth']['mode'],'fixture'
        rt.perform_model_http_request=transport
        options={'model.transport':'responses','model.text':ASTRA_MODEL}
        old,_,_=self.b.enqueue(request='responses',overrides=options);self.b.run_one(old)
        s=self.start();s.finish(self.final(s));self.close_sessions()
        row,_,_=self.b.enqueue(request='next-responses',overrides=options)
        with self.assertRaises(ResponsesReasoningError):self.b.run_one(row)
        self.assertEqual(len(self.b.calls),1)
        owner=self.h.responses_owner();owner.reset(owner.snapshot()['version']);self.b.run_one(row)
        self.assertNotIn('previous_response_id',self.b.calls[-1]['payload'])
        self.assertEqual(len(self.b.calls[-1]['payload']['input']),5)


if __name__=='__main__':unittest.main()
