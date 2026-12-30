"""Mixed recovery observations. No lease acquisition, execution, repair or retry."""
from copy import deepcopy
import json
import os
from unittest import TestCase,skipUnless
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_chat_recovery_overview import recovery_overview,RESULT_LIMIT
from aurora_delivery_receipts import TurnDelivery
from aurora_execution_history import canonical
from aurora_input_recovery import PHASES,phase_after_reopen
from aurora_runtime_work import CancellationDomain,WorkCancelled
from tests import test_chat_operator as operator
from tests import test_chat_edit_applications as edits
from tests import test_chat_worker_runtime as reviewers


class RecoveryOverviewTests(TestCase):
    def setUp(self):
        self.f=operator.OperatorTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.b=self.f.base;self.a=self.b.a;self.q=self.b.q;self.file=self.q.path

    def call(self,**kw):
        fields=dict(chat_id=self.a,offset=0,limit=25,version=None)
        fields.update(kw)
        return self.f.call('recovery_overview',**fields)

    def page(self,**kw):
        result=self.call(**kw)
        self.assertTrue(result['success'],result)
        view=result['readback']
        self.assertLessEqual(len(canonical(view)),RESULT_LIMIT)
        self.assertTrue(view['read_only'])
        self.assertFalse(any(view[k] for k in ('replay_attempted','queue_opened','model_request',
                        'execution_authorized','direct_service_checked','child_queues_opened')))
        return view

    def reopen(self):
        root=self.f.service.owner.root
        self.assertTrue(self.f.call('close')['success'])
        self.assertTrue(self.f.call('open',root=str(root))['success'])
        self.b.catalog=self.f.service.owner
        return self.b.catalog

    def queue(self,k='Q'):
        return self.b.enqueue(request=k,text='NO_BODY_'+k)[0]

    def test_empty_observation_creates_no_queue_history_or_lease(self):
        chat=self.b.b
        root=self.b.catalog.root/chat
        self.assertFalse(list((root/'history').iterdir()))
        self.assertFalse(list((root/'queue').iterdir()))
        with patch.object(self.b.catalog,'open_inputs',side_effect=AssertionError('lease')), \
             patch.object(self.b.catalog,'open_history',side_effect=AssertionError('history')):
            empty=self.page(chat_id=chat)
        self.assertEqual(empty['rows'],[])
        self.assertFalse(empty['history']['initialized'])
        self.assertFalse(empty['queue']['input_owner_open'])
        self.assertFalse(list((root/'history').iterdir()))
        self.assertFalse(list((root/'queue').iterdir()))

    def test_before_after_restart_queued_stays_byte_identical_until_actual_acquisition(self):
        first=self.queue('a')
        self.queue('b')
        exposed=self.page()
        self.assertEqual(exposed['counts'],{'queued':2})
        self.assertEqual([r['fifo_position'] for r in exposed['rows']],[1,2])
        original=self.file.read_bytes()
        catalog=self.reopen()
        with patch.object(catalog,'open_inputs',side_effect=AssertionError('must not reopen inputs')):
            observed=self.page()
            self.assertEqual(self.page(),observed)
        self.assertEqual(self.file.read_bytes(),original)
        self.assertFalse(catalog._inputs)
        self.assertEqual(observed['counts'],dict(held_on_open=2))
        self.assertFalse(observed['queue']['input_owner_open'])
        self.assertNotIn('NO_BODY',str(observed))
        channel=catalog.open_inputs(self.a)
        self.assertEqual(channel.pending()['total'],0)
        self.assertEqual(self.page()['counts'],dict(held=2))
        self.assertFalse(self.call(version=observed['version'])['success'])
        self.assertEqual(channel.inspect()['entries'][0]['entry_id'],first['entry_id'])
        self.assertFalse(self.b.calls)

    def test_live_claim_is_distinct_from_unowned_uncertainty(self):
        row=self.queue()
        claim=self.q.claim(row['entry_id'],row['version'])
        self.addCleanup(claim.close)
        live=self.page()
        self.assertEqual(live['counts'],dict(active_claim=1))
        self.assertEqual(live['rows'][0]['on_reopen'],'uncertain')
        self.q.close()
        original=self.file.read_bytes()
        catalog=self.reopen()
        cold=self.page()
        self.assertEqual(cold['counts'],dict(uncertain_on_open=1))
        self.assertEqual(original,self.file.read_bytes())
        current=catalog.open_inputs(self.a)
        self.assertEqual(self.page()['counts'],dict(uncertain=1))
        self.assertEqual(current.pending()['total'],0)
        self.assertFalse(self.b.calls)

    def test_all_reopen_predictions_use_actual_restore_rules(self):
        mapped={s:phase_after_reopen(s) for s in PHASES}
        self.assertEqual(mapped.pop('queued'),'held')
        for key in ('claimed','preparing','prepared','submitted'):
            self.assertEqual(mapped.pop(key),'uncertain')
        self.assertTrue(all(k==v for k,v in mapped.items()))
        with self.assertRaises(ValueError):phase_after_reopen('other')

    def test_verified_response_and_saved_context_no_body_or_secret(self):
        history=self.b.catalog.open_history(self.a)
        history.save_context(dict(instructions='NOBODY_SYSTEM',references=[]),
            expected_version=history.context()['version'],request_id='instructions')
        self.b.run_one(self.queue())
        before=history.inspect()['head_hash']
        page=self.page()
        self.assertEqual(page['counts'],dict(saved_context=1,response_confirmed=1))
        self.assertEqual(page['history']['head'],before)
        self.assertFalse(any(x in str(page) for x in ('NO_BODY','NOBODY_SYSTEM','Exact reply','test-synthetic-key',str(self.file))))
        self.assertTrue(next(x for x in page['rows'] if x['kind']=='input')['original'])
        self.reopen();cold=self.page()
        self.assertEqual(cold['counts'],page['counts'])
        self.assertEqual(len(self.b.calls),1)

    def test_responded_flag_alone_never_becomes_a_verified_response(self):
        self.queue()
        self.reopen()
        data=json.loads(self.file.read_bytes())
        row=next(iter(data['rows'].values()))
        row.update(request_started=True,phase='responded',turn_id='turn-'+'a'*32,sequence=3)
        self.file.write_bytes(canonical(data))
        self.assertEqual(self.page()['counts'],dict(response_gap=1))
        self.assertFalse(self.b.calls)

    def test_missing_queue_doc_keeps_orphaned_original_visible(self):
        self.b.run_one(self.queue())
        self.reopen()
        self.file.unlink()
        observed=self.page()
        self.assertFalse(observed['queue']['document_present'])
        self.assertEqual(observed['counts'],dict(queue_gap=1))
        self.assertTrue(observed['rows'][0]['original'])
        self.assertFalse(self.file.exists())
        self.b.q=self.b.catalog.open_inputs(self.a)
        with self.assertRaisesRegex(ChatCatalogBlocked,'No readmission'):self.queue()
        self.assertEqual(self.b.q.pending()['total'],0)
        self.assertEqual(len(self.b.calls),1)
        self.assertEqual(self.queue('different')['phase'],'queued')

    def test_restoring_pre_delivery_file_cannot_repeat_a_recorded_reply(self):
        row=self.queue()
        queued=self.file.read_bytes()
        self.b.run_one(row)
        catalog=self.reopen()
        self.file.write_bytes(queued)
        view=self.page()
        self.assertEqual(view['counts'],dict(delivery_conflict=1))
        self.assertEqual(view['rows'][0]['conflict'],'completed_attempt')
        self.assertTrue(view['rows'][0]['original'])
        self.assertEqual(self.file.read_bytes(),queued)
        channel=catalog.open_inputs(self.a)
        held=channel.inspect()['entries'][0]
        for expected in ('held','cancelled'):
            self.assertEqual(held['phase'],expected)
            before=self.file.read_bytes()
            for acknowledge in (False,True):
                with self.assertRaisesRegex(ChatCatalogBlocked,'completed_attempt'):
                    channel.retry(held['entry_id'],held['version'],allow_uncertain=acknowledge)
                self.assertEqual(self.file.read_bytes(),before)
            if expected=='held':held=channel.cancel(held['entry_id'],held['version'])
        self.assertEqual(channel.pending()['total'],0)
        self.assertEqual(len(self.b.calls),1)

    def test_prior_submission_requires_acknowledgement_and_new_attempt(self):
        row=self.queue()
        h=self.b.catalog.open_history(self.a)
        writer=h.delivery_writer(row['entry_id'],row['version'])
        delivery=TurnDelivery(writer,[row['identity']],route_intent=row['route_intent'])
        delivery.emit('preparing');delivery.emit('prepared');delivery.emit('submitted')
        self.assertFalse(delivery.receipt_errors)
        self.assertEqual(self.page()['counts'],dict(submission_gap=1))
        with self.assertRaisesRegex(ChatCatalogBlocked,'submission_gap'):
            self.q.claim(row['entry_id'],row['version'])
        self.assertEqual(self.q.pending()['total'],1)
        channel=self.reopen().open_inputs(self.a)
        held=channel.inspect()['entries'][0]
        with self.assertRaisesRegex(ValueError,'allow_uncertain'):
            channel.retry(held['entry_id'],held['version'])
        fresh=channel.retry(held['entry_id'],held['version'],allow_uncertain=True)
        self.assertEqual(fresh['attempt'],2)
        self.assertEqual(self.page()['counts'],dict(queued=1))
        self.assertFalse(self.b.calls)

    def test_live_claim_guard_preserves_fifo_if_a_response_already_exists(self):
        row=self.queue()
        h=self.b.catalog.open_history(self.a)
        writer=h.delivery_writer(row['entry_id'],row['version'])
        delivery=TurnDelivery(writer,[row['identity']],route_intent=row['route_intent'])
        delivery.emit('preparing');delivery.emit('prepared');delivery.emit('submitted');delivery.emit('responded')
        self.assertFalse(delivery.receipt_errors)
        prior=self.file.read_bytes()
        with self.assertRaisesRegex(ChatCatalogBlocked,'completed_attempt'):
            self.b.run_one(row)
        self.assertEqual(self.file.read_bytes(),prior)
        self.assertEqual(self.q.pending()['total'],1)
        self.assertFalse(self.b.calls)

    def test_missing_or_wrong_owner_and_malformed_snapshots_refuse_without_writing(self):
        self.queue()
        raw=self.file.read_bytes()
        changed=json.loads(raw)
        changed['binding_id']='0'*64
        self.file.write_bytes(canonical(changed))
        bad=self.file.read_bytes()
        self.assertFalse(self.call()['success'])
        self.assertEqual(self.file.read_bytes(),bad)
        self.reopen()
        for unsafe in (bad,raw[:-1],b'{"rows":{},"rows":{}}',b'{}'):
            self.file.write_bytes(unsafe)
            self.assertFalse(self.call()['success'])
            self.assertEqual(self.file.read_bytes(),unsafe)
        self.file.write_bytes(raw)
        self.file.with_suffix('.lock').unlink()
        self.assertFalse(self.call()['success'])
        self.assertFalse(self.file.with_suffix('.lock').exists())

    def test_malformed_entry_or_route_and_live_queue_drift_never_become_advice(self):
        self.queue()
        original=json.loads(self.file.read_bytes())
        for field,value in (('phase','cancelled'),('text','wrong'),('route_intent',None)):
            data=deepcopy(original)
            next(iter(data['rows'].values()))[field]=value
            self.file.write_bytes(canonical(data))
            self.assertFalse(self.call()['success'])
        self.file.write_bytes(canonical(original))
        self.assertEqual(self.page()['counts'],{'queued':1})

    def test_hard_link_is_not_accepted_as_an_independent_snapshot(self):
        self.queue()
        self.reopen()
        alias=self.b.root/'copy-link'
        os.link(self.file,alias)
        try:self.assertFalse(self.call()['success'])
        finally:alias.unlink()
        self.assertEqual(self.page()['counts'],{'held_on_open':1})

    def test_stale_pages_reject_queue_and_history_changes_without_dispatch(self):
        for i in range(5):self.queue(str(i))
        first=self.page(limit=2)
        second=self.page(offset=first['next_offset'],limit=2,version=first['version'])
        self.assertFalse(set(x['entry_id'] for x in first['rows']) & set(x['entry_id'] for x in second['rows']))
        self.assertEqual(first['version'],second['version'])
        self.queue('more')
        self.assertFalse(self.call(offset=2,version=first['version'])['success'])
        current=self.page(limit=2)
        h=self.b.catalog.open_history(self.a)
        h.save_context(dict(instructions='update',references=[]),expected_version=h.context()['version'],request_id='x')
        self.assertFalse(self.call(offset=2,version=current['version'])['success'])
        self.assertFalse(self.b.calls)

    def test_operator_and_page_contract_and_cancellation(self):
        self.b.locked.add('execution')
        self.assertTrue(self.page()['read_only'])
        self.assertFalse(self.call(is_user=False)['success'])
        for fields in (dict(offset=1),dict(limit=26),dict(offset=False),dict(limit=True),
                       dict(limit=0),dict(version='not a digest'),dict(extras=True)):
            with self.assertRaises(ValueError):self.call(**fields)
        token=self.f.rt.COMMAND_WORK.current()
        self.f.rt.COMMAND_WORK.cancel('cancelled')
        with self.assertRaises(WorkCancelled):
            recovery_overview(self.b.catalog,self.a,offset=0,limit=25,version=None,controller={},token=token)
        self.assertFalse(self.b.calls)


class OtherOwnerTests(TestCase):
    def observe(self,owner,chat,rt):
        return recovery_overview(owner,chat,offset=0,limit=25,version=None,
            controller={'session_id':'fixture','owner_id':'local'},token=rt.COMMAND_WORK.current())

    def verify_rollback(self,channel,before,rt):
        owner,chat=channel.catalog,channel.chat_id
        channel.close()
        channel.path.write_bytes(before)
        view=self.observe(owner,chat,rt)
        self.assertEqual(view['rows'][0]['status'],'delivery_conflict')
        self.assertEqual(view['rows'][0]['conflict'],'completed_attempt')
        current=owner.open_inputs(chat)
        row=current.inspect()['entries'][0]
        with self.assertRaisesRegex(ChatCatalogBlocked,'completed_attempt'):
            current.retry(row['entry_id'],row['version'],allow_uncertain=True)
        self.assertFalse(current.pending()['total'])

    def test_reader_response_needs_its_actual_terminal_and_final(self):
        from tests.test_chat_reader_runtime import RuntimeTests
        t=RuntimeTests()
        try:
            t.setUp()
            t.rt.COMMAND_WORK=CancellationDomain()
            row,_,_=t.enqueue()
            before=t.b.q.path.read_bytes()
            t.run_one(row)
            view=self.observe(t.b.owner,t.b.chat,t.rt)
            self.assertEqual(view['counts'],{'response_confirmed':1})
            self.assertEqual(view['rows'][0]['profile'],'reader')
            self.assertIsNotNone(view['rows'][0]['original'])
            self.verify_rollback(t.b.q,before,t.rt)
            self.assertEqual(len(t.calls),1)
        finally:self.assertTrue(t.doCleanups())

    @skipUnless(os.name=='nt','Windows scoped reader')
    def test_workspace_response_after_reopen_never_rereads_source_file(self):
        from tests.test_chat_workspace_runtime import WorkspaceRuntimeTests
        t=WorkspaceRuntimeTests()
        try:
            t.setUp()
            pending=t.enqueue()
            before=t.b.q.path.read_bytes()
            t.run_one(pending)
            (t.b.d.workspace/'input.txt').unlink()
            t.reopen()
            view=self.observe(t.b.c.catalog,t.b.c.a,t.rt)
            self.assertEqual(view['counts'],{'response_confirmed':1})
            self.assertEqual(view['rows'][0]['profile'],'workspace')
            self.assertIsNotNone(view['rows'][0]['original'])
            self.verify_rollback(t.b.q,before,t.rt)
            self.assertEqual(len(t.calls),1)
        finally:self.assertTrue(t.doCleanups())

    def test_worker_relationship_never_reopens_a_cold_child(self):
        t=reviewers.ReviewerRuntimeTests()
        try:
            t.setUp();worker=t.create()
            t.reopen()
            path=t.owner.root/worker['child_id']/'queue'/'chat-input-recovery.json'
            before=path.read_bytes()
            with patch.object(t.owner,'open_inputs',side_effect=AssertionError('would modify queue')):
                view=self.observe(t.owner,t.a,t.rt)
            self.assertEqual(view['counts'],{'review_ready':1})
            self.assertFalse(t.owner._inputs)
            self.assertEqual(path.read_bytes(),before)
            self.assertFalse(t.op.call('recovery_overview',chat_id=worker['child_id'],version=None,limit=25,offset=0)['success'])
            self.assertFalse(t.base.calls)
        finally:self.assertTrue(t.doCleanups())

    @skipUnless(os.name=='nt','Windows NTFS scoped writer')
    def test_older_queue_cannot_regenerate_a_recorded_edit_proposal(self):
        t=edits.EditApplicationTests()
        try:
            t.setUp()
            row=t.b.enqueue()
            before=t.q.path.read_bytes()
            t.b.normal('new bytes')
            t.b.run_one(row)
            self.verify_rollback(t.q,before,t.rt)
            self.assertFalse(list(t.target.parent.glob('.aurora-original-*')))
        finally:self.assertTrue(t.doCleanups())

    @skipUnless(os.name=='nt','Windows NTFS scoped writer')
    def test_edit_outcome_means_historical_receipt_only(self):
        t=edits.EditApplicationTests()
        try:
            t.setUp();t.generate()
            proposal=self.observe(t.catalog,t.chat,t.rt)
            self.assertEqual(proposal['counts'],{'proposal_confirmed':1,'proposal_only':1})
            preview=t.preview()
            t.apply(preview)
            before=t.h.inspect()['head_hash']
            with patch.object(t.service,'run_scoped_edit',side_effect=AssertionError('unexpected dispatch')):
                view=self.observe(t.catalog,t.chat,t.rt)
            self.assertFalse(view['direct_service_checked'])
            self.assertEqual(view['counts'],{'proposal_confirmed':1,'applied':1})
            self.assertEqual(view['history']['head'],before)
            self.assertEqual(len(list(t.target.parent.glob('.aurora-original-*'))),1)
            self.assertNotIn('new bytes',str(view))
        finally:self.assertTrue(t.doCleanups())
