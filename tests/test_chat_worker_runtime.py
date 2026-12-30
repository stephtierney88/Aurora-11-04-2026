"""TW2 lifecycle and operator checks using the real reader with a synthetic adapter."""
from copy import deepcopy
import json
from types import SimpleNamespace
import threading
import time
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_history import ChatHistory
from aurora_chat_worker_records import receipt
from aurora_chat_reader_runtime import run_reader_input
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_workers as fixtures
from tests import test_chat_reader_runtime as reader
from tests import test_chat_reader as calls


class ReviewerRuntimeTests(fixtures.ReviewerFixture):
    def setUp(self):
        super().setUp()
        self.reply = lambda packet: reader.final('Verified child reply.')
        self.rt.perform_model_http_request = self.transport

    def transport(self, packet, token):
        self.base.calls.append(deepcopy(packet))
        token.check()
        return reader.response(self.reply(packet)), packet['auth']['mode'], 'synthetic'

    def action(self, name, view, **kw):
        return self.op.call(name, chat_id=view['parent_id'], worker_id=view['worker_id'],
                            version=view['version'], **kw)

    def inspect(self, r):
        return self.workers.inspect(r['parent_id'], r['worker_id'])

    def run_one(self, r):
        return self.workers.run(r['parent_id'],r['worker_id'],r['version'],timeout=4)

    def test_api_child_gets_only_approved_bytes_no_parent_history_or_injection(self):
        data = self.original('SKIP START select me SKIP END')
        data.update(offset=11,length=9)
        old = self.save('Keep the proof.', [dict(label='saved',text='my reference')])
        self.save('Unapproved new instruction',request='later')
        parent=self.owner.open_history(self.a)
        before=parent.inspect()['head_hash']
        r=self.create(self.spec(context_reference=old['reference'],excerpts=[data]))
        result=self.action('run_reviewer',r,timeout=4)
        self.assertTrue(result['success'],result)
        view=result['readback']
        self.assertEqual(view['status'],'accepted_result')
        self.assertEqual(view['result_reference']['child_id'],r['child_id'])
        self.assertNotIn('Verified child reply',str(result))
        self.assertEqual(len(self.base.calls),1)
        packet=self.base.calls[0]
        messages=packet['payload']['messages']
        self.assertEqual(packet['auth']['mode'],'api_key')
        self.assertIn('Keep the proof.',[m['content'] for m in messages if m['role']=='system'])
        self.assertIn('select me',str([m for m in messages if m['role']=='user']))
        self.assertNotIn('select me',str([m for m in messages if m['role']=='system']))
        for text in ('SKIP START','SKIP END','Unapproved new instruction',self.a,'test-synthetic-key'):
            self.assertNotIn(text,str(messages))
        read=self.action('read_reviewer_result',view,offset=9,limit=5)['readback']
        self.assertEqual(read['text'],'child')
        self.assertFalse(read['included_in_model_context'])
        self.assertFalse(read['parent_injection'])
        self.assertEqual(parent.inspect()['head_hash'],before)
        self.assertFalse(self.base.q.pending()['total'])
        self.assertFalse(self.action('run_reviewer',r,timeout=4)['success'])
        self.assertEqual(len(self.base.calls),1)

    def test_subscription_and_bounded_child_tool_calls_only(self):
        r=self.create(self.spec(overrides={'auth.mode':'openai_chatgpt'},limits={'model_requests':2}))
        self.reply=lambda p:reader.proposal([calls.page()]) if len(self.base.calls)==1 else reader.final()
        value=self.run_one(r)
        self.assertEqual(value['status'],'accepted_result')
        self.assertEqual([p['auth']['mode'] for p in self.base.calls],['openai_chatgpt']*2)
        self.assertNotIn(self.a,str(self.base.calls[-1]['payload']))
        self.assertEqual(value['usage'],'unknown')
        self.assertNotIn('test-synthetic-key', str(self.owner.open_history(r['child_id'])._load()))

    def test_reported_usage_is_session_only_and_never_estimated(self):
        r=self.create()
        def with_usage(packet,token):
            resp,route,name=self.transport(packet,token)
            body=dict(resp.json(),usage=dict(total_tokens=27, irrelevant_secret='private'))
            return SimpleNamespace(status_code=200,json=lambda:body),route,name
        self.rt.perform_model_http_request=with_usage
        value=self.run_one(r)
        self.assertEqual(value['usage']['total_tokens'],27)
        self.assertNotIn('irrelevant_secret',str(value))
        value['usage']['total_tokens']=0
        self.assertEqual(self.inspect(r)['usage']['total_tokens'],27)
        self.reopen()
        self.assertEqual(self.inspect(r)['usage'],'unknown')

    def test_forbidden_proposal_and_general_text_cannot_get_result_or_retry(self):
        for i, response in enumerate((reader.proposal([dict(call_id='read',operation='read_file',arguments={})]),
                                      {'schema':'wrong','answer':'do not accept'})):
            r=self.create(self.spec('bad'+str(i)),self.a if not i else self.b)
            self.reply=lambda p:response
            end=self.run_one(r)
            self.assertEqual(end['status'],'failed')
            self.assertFalse(end['result_reference'])
            self.assertFalse(self.action('requeue_reviewer',end)['success'])
            with self.assertRaises(ValueError):self.run_one(end)
            self.assertFalse(self.action('read_reviewer_result',end,offset=0,limit=20)['success'])
        self.assertEqual(len(self.base.calls),2)

    def test_busy_paused_and_locked_never_consume_dispatch(self):
        r=self.create()
        with self.rt.MODEL_WORK.scope():
            with self.assertRaises(ChatCatalogBlocked):self.run_one(r)
        self.rt.SEND_TO_MODEL=False
        with self.assertRaises(WorkCancelled):self.run_one(r)
        self.rt.SEND_TO_MODEL=True
        self.base.locked.add('execution')
        with self.assertRaises(ValueError):self.run_one(r)
        self.base.locked.clear()
        after=self.inspect(r)
        self.assertTrue(after['can_run'])
        self.assertFalse(after['dispatch_reserved'])
        self.assertEqual(after['version'],r['version'])
        self.assertFalse(self.base.calls)

    def test_queued_stop_close_retains_guard_and_releases_parent_capacity(self):
        r=self.create()
        self.base.locked.add('execution')
        stopped=self.action('stop_reviewer',r)['readback']
        self.assertEqual(stopped['status'],'cancelled')
        closed=self.action('close_reviewer',stopped)['readback']
        self.assertEqual(closed['status'],'closed')
        self.base.locked.clear()
        self.reopen()
        self.assertEqual(self.inspect(r)['status'],'closed')
        q=self.owner.open_inputs(r['child_id'])
        with self.assertRaises(ChatCatalogBlocked):
            q.retry(r['entry_id'],self.inspect(r)['input_version'],allow_uncertain=True)
        other=self.create(self.spec('different'))
        self.assertNotEqual(r['child_id'],other['child_id'])
        self.assertEqual(self.owner.list_chats()['total'],4)
        self.assertFalse(self.base.calls)

    def test_restart_before_claim_requires_deliberate_requeue_same_binding(self):
        r=self.create()
        self.reopen()
        held=self.inspect(r)
        self.assertEqual(held['status'],'held')
        self.assertTrue(held['can_requeue'])
        with self.assertRaises(ValueError):self.run_one(held)
        self.assertFalse(self.action('requeue_reviewer',r)['success'])
        again=self.action('requeue_reviewer',held)['readback']
        self.assertEqual(again['attempt'],2)
        for key in ('worker_id','task_id','entry_id','child_id','child_plan_sha256','expires_at','context_reference'):
            self.assertEqual(again[key],r[key])
        self.assertFalse(self.action('requeue_reviewer',held)['success'])
        result=self.run_one(again)
        self.assertEqual(result['result_reference']['attempt'],2)
        self.reopen()
        reopened=self.inspect(r)
        self.assertEqual(reopened['result_reference'],result['result_reference'])
        self.assertFalse(reopened['can_requeue'])
        self.assertFalse(reopened['can_run'])
        self.assertEqual(len(self.base.calls),1)

    def test_lost_claim_ack_or_ambiguous_reservation_cannot_be_rearmed(self):
        r=self.create()
        channel=self.owner.open_inputs(r['child_id'])
        original=channel._recovery.claim
        def fail(ids):
            original(ids)
            raise OSError('claim acknowledgement lost')
        with patch.object(channel._recovery,'claim',side_effect=fail):
            with self.assertRaises(ChatCatalogBlocked):self.run_one(r)
        self.reopen()
        later=self.inspect(r)
        self.assertEqual(later['status'],'uncertain')
        self.assertTrue(later['dispatch_reserved'])
        self.assertFalse(later['can_requeue'])
        self.assertFalse(self.action('requeue_reviewer',later)['success'])
        self.assertFalse(self.base.calls)

    def test_result_relationship_repair_cannot_resubmit_or_append_parent_history(self):
        r=self.create()
        parent=self.owner.open_history(self.a)
        before=parent.inspect()['head_hash']
        original=self.owner._journal.record_terminal
        def interrupt(data):
            return False if data.get('status')=='result' else original(data)
        with patch.object(self.owner._journal,'record_terminal',side_effect=interrupt):
            value=self.run_one(r)
        self.assertEqual(value['status'],'result_unlinked')
        self.assertTrue(value['can_sync'])
        self.assertFalse(value['result_reference'])
        self.assertFalse(value['can_close'])
        self.assertEqual(parent.inspect()['head_hash'],before)
        self.reopen()
        held=self.inspect(r)
        with patch('aurora_chat_worker_runtime.run_reader_input',side_effect=AssertionError):
            linked=self.action('sync_reviewer',held)['readback']
        self.assertEqual(linked['status'],'accepted_result')
        self.assertEqual(self.action('read_reviewer_result',linked,offset=0,limit=2048)['readback']['text'],'Verified child reply.')
        closed=self.action('close_reviewer',linked)['readback']
        self.assertEqual(closed['status'],'closed')
        self.assertEqual(closed['result_reference'],linked['result_reference'])
        self.assertEqual(self.owner.open_history(self.a).inspect()['head_hash'],before)
        self.assertEqual(len(self.base.calls),1)

    def test_stop_exact_token_while_blocked_drains_and_ignores_late_answer(self):
        r=self.create()
        release=threading.Event()
        entered=threading.Event()
        seen=[]
        def transport(p,token):
            entered.set()
            release.wait(8)
            return reader.response(reader.final('too late')),p['auth']['mode'],'synthetic'
        self.rt.perform_model_http_request=transport
        def service():
            if not entered.is_set() or seen:return
            active=self.inspect(r)
            seen.append(active['status'])
            self.assertEqual(active['stop_version'],r['version'])
            wrong=dict(r,version='0'*64)
            seen.append(self.action('stop_reviewer',wrong)['success'])
            seen.append(self.action('stop_reviewer',r)['readback']['cancellation_sent'])
            successor=self.rt.MODEL_WORK.token()
            seen.append(self.action('stop_reviewer',r)['readback']['cancellation_sent'])
            seen.append(successor.event.is_set())
        self.rt.service_runtime_control_during_model_wait=service
        try:
            end=self.action('run_reviewer',r,timeout=4)['readback']
            self.assertEqual(seen,['running',False,True,False,False])
            self.assertTrue(end['draining'])
            self.assertFalse(end['can_close'])
            with self.assertRaises((ChatCatalogBlocked,ValueError)):self.op.service.close()
        finally:
            release.set()
        deadline=time.monotonic()+3
        while self.rt.MODEL_IO.busy and time.monotonic()<deadline:time.sleep(.01)
        later=self.inspect(r)
        self.assertEqual(later['status'],'cancelled')
        self.assertFalse(later['result_reference'])
        self.assertNotIn('too late', str(self.owner.open_history(r['child_id'])._load()))
        self.assertEqual(self.rt.MODEL_WORK.snapshot()['generation'],1)

    def test_expired_before_claim_and_rollback_cannot_extend_authority(self):
        r=self.create()
        for wall, phase in [(r['expires_at']+5,'expired'), (r['created_at']-4,'clock_held')]:
            with patch('aurora_chat_workers.time', SimpleNamespace(time=lambda:wall,monotonic=time.monotonic)):
                v=self.inspect(r)
                self.assertEqual(v['status'],phase)
                self.assertFalse(v['can_run'])
                with self.assertRaises(ValueError):self.run_one(v)
        self.assertFalse(self.base.calls)

    def test_expiry_in_transport_and_between_staging_and_acceptance(self):
        for index in (0,1):
            r=self.create(self.spec('expire'+str(index)),self.a if index==0 else self.b)
            clock=SimpleNamespace(monotonic=time.monotonic,time=time.time)
            def expire():clock.time=lambda:r['expires_at']+1
            original=ChatHistory._publish_event
            def publish(history,state,kind,*args):
                value=original(history,state,kind,*args)
                if index==1 and kind=='chat_reader_final':expire()
                return value
            def reply(p):
                if not index:expire()
                return reader.final('expired answer')
            self.reply=reply
            with patch('aurora_chat_workers.time',clock), patch.object(ChatHistory,'_publish_event',publish):
                value=self.run_one(r)
            self.assertFalse(value['result_reference'])
            self.assertFalse(value['can_run'])
            self.assertEqual(value['status'],'cancelled')
            self.assertNotIn('result',value['steps'])
        self.assertEqual(len(self.base.calls),2)

    def test_staged_answer_without_acceptance_cannot_be_linked(self):
        r=self.create()
        history=self.owner.open_history(r['child_id'])
        original=history._store.append
        def break_acceptance(*args,**kwargs):
            if args[1]=='chat_reader_terminal':raise OSError('terminal not committed')
            return original(*args,**kwargs)
        with patch.object(history._store,'append',side_effect=break_acceptance):
            with self.assertRaises(ChatCatalogBlocked):self.run_one(r)
        self.reopen()
        view=self.inspect(r)
        self.assertEqual(view['status'],'uncertain')
        self.assertEqual(view['input_phase'],'responded')
        self.assertFalse(view['result_reference'] or view['can_sync'] or view['can_requeue'])
        self.assertFalse(self.action('read_reviewer_result',view,offset=0,limit=20)['success'])
        self.assertEqual(len(self.base.calls),1)

    def test_committed_answer_with_lost_ack_is_linked_after_restart_without_replay(self):
        r=self.create()
        history=self.owner.open_history(r['child_id'])
        original=history._store.append
        def lose(*args,**kwargs):
            event=original(*args,**kwargs)
            if args[1]=='chat_reader_terminal':raise OSError('lost after accept')
            return event
        with patch.object(history._store,'append',side_effect=lose):
            with self.assertRaises(ChatCatalogBlocked):self.run_one(r)
        self.reopen()
        view=self.inspect(r)
        self.assertEqual(view['status'],'result_unlinked')
        self.assertTrue(view['can_sync'])
        self.assertEqual(self.action('sync_reviewer',view)['readback']['status'],'accepted_result')
        self.assertEqual(len(self.base.calls),1)

    def test_transport_timeout_capped_by_remaining_worker_lifetime(self):
        r=self.create(self.spec(lifetime_seconds=240))
        wall=r['expires_at']-6
        with patch('aurora_chat_workers.time',SimpleNamespace(time=lambda:wall,monotonic=time.monotonic)):
            result=self.workers.run(self.a,r['worker_id'],r['version'],timeout=60)
        self.assertEqual(result['status'],'accepted_result')
        self.assertLessEqual(self.base.calls[0]['timeout'],6.01)

    def test_lost_dispatch_reservation_must_not_rearm_a_held_or_queued_input(self):
        r=self.create()
        original=self.owner._journal.record_terminal
        def interrupt(data):
            return False if data.get('status')=='dispatch' else original(data)
        with patch.object(self.owner._journal,'record_terminal',side_effect=interrupt):
            end=self.run_one(r)
        self.assertEqual(end['status'],'uncertain')
        self.assertTrue(end['dispatch_reserved'])
        self.reopen()
        end=self.inspect(r)
        self.assertEqual(end['input_phase'],'held')
        self.assertFalse(end['can_requeue'] or end['can_run'])
        self.assertEqual(self.action('stop_reviewer',end)['readback']['status'],'cancelled')
        self.assertFalse(self.base.calls)

    def test_closed_evidence_and_expiry_are_separate(self):
        r=self.create()
        done=self.run_one(r)
        closed=self.action('close_reviewer',done)['readback']
        self.reopen()
        with patch('aurora_chat_workers.time',SimpleNamespace(time=lambda:r['expires_at']+100,monotonic=time.monotonic)):
            current=self.inspect(closed)
            self.assertEqual(current['status'],'closed')
            self.assertEqual(current['eligibility'],'expired')
            self.assertEqual(self.action('read_reviewer_result',current,offset=0,limit=10)['readback']['text'],'Verified c')
            self.assertFalse(current['can_run'] or current['can_requeue'])
        self.assertEqual(len(self.base.calls),1)

    def test_stop_on_expired_queue_preserves_identity_and_does_not_touch_model_token(self):
        r=self.create()
        current=self.rt.MODEL_WORK.current()
        with patch('aurora_chat_workers.time',SimpleNamespace(time=lambda:r['expires_at']+1,monotonic=time.monotonic)):
            v=self.inspect(r)
            self.assertTrue(v['can_stop'])
            self.assertFalse(v['can_close'])
            stop=self.action('stop_reviewer',v)['readback']
            self.assertEqual(stop['status'],'cancelled')
            self.assertEqual(self.action('close_reviewer',stop)['readback']['status'],'closed')
        self.assertIs(self.rt.MODEL_WORK.current(),current)
        self.assertFalse(self.base.calls)

    def test_changed_recovery_file_blocks_run_in_current_owner(self):
        r=self.create()
        q=self.owner.open_inputs(r['child_id'])
        data=json.loads(q.path.read_bytes())
        data['rows'][r['entry_id']]['revision']+=1
        q.path.write_bytes(canonical(data))
        with self.assertRaisesRegex(ChatCatalogBlocked,'outside its owner'):self.run_one(r)
        self.assertFalse(self.base.calls)

    def test_case_of_active_foreign_chat_never_cancels_current_reviewer(self):
        first=self.create()
        second=self.create(self.spec('second'),self.b)
        self.op.service.active=dict(chat_id=self.b,entry_id=second['entry_id'],token=self.rt.MODEL_WORK.current())
        try:
            self.assertFalse(self.action('stop_reviewer',first)['success'])
            self.assertFalse(self.action('run_reviewer',first,timeout=1)['success'])
            self.assertFalse(self.rt.MODEL_WORK.current().event.is_set())
        finally:
            self.op.service.active=None
        self.assertEqual(self.inspect(first)['status'],'queued')
        self.assertFalse(self.base.calls)
