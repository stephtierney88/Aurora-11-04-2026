"""Keep ordinary Chat history verification, attempt ownership and receipts aligned."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
from unittest import TestCase
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalogBlocked
from aurora_runtime_work import WorkCancelled
from aurora_transcript_store import TranscriptStore
from tests import test_chat_runtime as fixtures


class ConditionalAppendTests(TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory(prefix='aurora-chat-head-')
        self.addCleanup(root.cleanup)
        self.store=TranscriptStore(Path(root.name)/'local')

    def test_only_new_events_require_the_prior_head_and_legacy_appends_stay_available(self):
        s=self.store
        first=s.append('one','sample',{},event_id='input',expected_head='')
        with self.assertRaisesRegex(ValueError,'changed before append'):
            s.append('one','sample',{},event_id='lost',expected_head='')
        other=s.append('other','sample',{},expected_head='')
        self.assertEqual(other['seq'],1)
        second=s.append('one','sample',{},expected_head=first['event_hash'])
        self.assertEqual(second['seq'],2)
        again=s.append('one','sample',{},event_id='input',expected_head='')
        self.assertTrue(again['duplicate'])
        self.assertEqual(first['event_hash'],again['event_hash'])
        with self.assertRaisesRegex(ValueError,'different content'):
            s.append('one','sample',{'new':True},event_id='input',expected_head='')
        self.assertEqual(s.append('one','legacy',{})['seq'],3)
        self.assertEqual(s.verify('one')['verified_events'],3)

    def test_bad_head_never_creates_a_store(self):
        for value in (True,0,[],{},'x','0'*63,'G'*64,'1'*64+'\n'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.store.append('one','sample',{},expected_head=value)
        self.assertFalse(self.store.path.exists())

    def test_two_writers_one_predecessor_one_new_event(self):
        first=self.store.append('one','sample',{})
        barrier=threading.Barrier(2,timeout=5)
        def contender(i):
            s=TranscriptStore(self.store.root)
            barrier.wait()
            try:return s.append('one','step',{'i':i},event_id='e'+str(i),expected_head=first['event_hash'])
            except ValueError as error:
                self.assertIn('changed before append',str(error))
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(contender,range(2)))
        self.assertEqual(sum(r is not None for r in results),1)
        self.assertEqual(self.store.verify('one')['verified_events'],2)
        self.assertEqual(self.store.verify('one')['head_hash'],next(r for r in results if r)['event_hash'])


class FullHistoryHandoffTests(TestCase):
    def test_selected_reference_survives_full_source_and_unclaimed_message(self):
        from aurora_chat_history import MAX_EVENTS
        from aurora_chat_runtime import prepare_plan,RequestPreparationBlocked
        from tests.offline_chat_pressure import seed
        from tests.test_chat_context_sharing import SharedReferencesTests
        f=SharedReferencesTests()
        f.setUp();self.addCleanup(f.doCleanups)
        source=f.owner.open_history(f.b)
        seed(source,504,15000)
        snapshot=f.seed()
        old=f.base.enqueue(chat=f.b,request='last',text='ONLY_OLD_CONVERSATION')[0]
        f.base.run_one(old,chat=f.b)
        tail=source.inspect(limit=1)
        self.assertEqual(tail['total_events'],MAX_EVENTS)
        waiting=f.base.enqueue(chat=f.b,request='blocked',text='NEVER_MOVED')[0]
        with self.assertRaises(RequestPreparationBlocked) as raised:
            f.base.run_one(waiting,chat=f.b)
        self.assertEqual(raised.exception.reason,'history_capacity')
        q=f.owner.open_inputs(f.b)
        before=q.path.read_bytes()
        f.save('DESTINATION_INSTRUCTION')
        request,review=f.review()
        self.assertEqual(review['excluded'],[1,2])
        receipt=f.ok('apply_context_copy',**request)
        self.assertEqual(len(f.base.calls),1)
        self.assertEqual(source.inspect(limit=1),tail)
        self.assertEqual(source.context(),snapshot)
        self.assertEqual(q.pending()['entries'][0]['entry_id'],waiting['entry_id'])
        self.assertEqual(q.path.read_bytes(),before)
        f.reopen()
        another=f.ok('apply_context_copy',**request)
        self.assertTrue(another['receipt']['duplicate'])
        self.assertEqual(receipt['reference'],another['reference'])
        self.assertNotIn(f.b,f.owner._inputs)
        self.assertEqual(q.path.read_bytes(),before)
        current=f.base.q=f.owner.open_inputs(f.a)
        self.assertFalse(current.pending()['total'])
        fresh=current.enqueue('New question',identity=dict(client_id='manual',request_id='one',message_id='new'),
            plan=prepare_plan(f.rt,f.owner,f.a),context=receipt['reference'])['receipt']
        self.assertEqual(len(f.base.calls),1)
        f.base.run_one(fresh)
        self.assertEqual(len(f.base.calls),2)
        payload=str(f.base.calls[-1]['payload'])
        for permitted in ('Keep BLUE','DESTINATION_INSTRUCTION','New question'):
            self.assertEqual(payload.count(permitted),1)
        for excluded in ('PRIVATE SOURCE','DO NOT COPY','ONLY_OLD_CONVERSATION','NEVER_MOVED','Offline revision','Exact reply'):
            self.assertNotIn(excluded,payload)
        self.assertNotIn(f.b,f.owner._inputs)
        self.assertEqual(q.path.read_bytes(),before)


class OrdinaryTurnIntegrityTests(TestCase):
    def setUp(self):
        self.b=fixtures.ChatRuntimeTests()
        self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.r=self.b.enqueue()[0]
        self.h=self.b.catalog.open_history(self.b.a)

    def independent(self):
        return self.h.save_context(dict(instructions='An unrelated change',references=[]),
            expected_version=self.h.context()['version'],request_id='change')

    @staticmethod
    def matches(phase,kind,payload):
        return ((kind=='chat_turn_delivery' and payload['evidence']['phase']==phase)
                or (phase=='response_body' and kind=='chat_response_original'))

    def interleave(self,phase,*,before):
        added=[]
        publish=self.h._publish_event
        append=self.h._store.append
        def inserted():
            added.append(self.independent()['receipt'])
        def between(chat,kind,payload,**kw):
            if self.matches(phase,kind,payload):inserted()
            return append(chat,kind,payload,**kw)
        def following(state,kind,payload,key,operation):
            result=publish(state,kind,payload,key,operation)
            if self.matches(phase,kind,payload):inserted()
            return result
        hook=patch.object(self.h._store,'append',between) if before else patch.object(self.h,'_publish_event',following)
        with hook,self.assertRaises((ChatCatalogBlocked,ValueError)):
            self.b.run_one(self.r)
        self.assertEqual(len(added),1)
        self.assertEqual(len(self.b.calls),0 if phase=='submitted' else 1)
        self.assertEqual(self.h._store.verify(self.b.a)['head_hash'],added[0]['event_hash'])
        self.assertEqual(self.b.q.pending()['total'],0)
        self.assertNotEqual(self.b.q.inspect()['entries'][0]['phase'],'responded')
        self.assertIsNone(self.b.q._active_claim)
        self.assertFalse(self.b.runtime.MODEL_IO.busy)

    def test_other_commit_before_submit_insert(self):
        self.interleave('submitted',before=True)

    def test_other_commit_before_answer_insert(self):
        self.interleave('response_body',before=True)

    def test_other_commit_before_terminal_insert(self):
        self.interleave('responded',before=True)

    def test_other_commit_after_submit_ack(self):
        self.interleave('submitted',before=False)

    def test_other_commit_after_answer_ack(self):
        self.interleave('response_body',before=False)

    def test_other_commit_after_terminal_ack(self):
        self.interleave('responded',before=False)

    def test_preparation_change_does_not_consume_a_queue_item(self):
        writer=self.h.delivery_writer
        def change(*args,**kw):
            result=writer(*args,**kw)
            self.independent()
            return result
        with patch.object(self.h,'delivery_writer',change),self.assertRaisesRegex(ChatCatalogBlocked,'selected input'):
            self.b.run_one(self.r)
        self.assertFalse(self.b.calls)
        self.assertEqual(self.b.q.pending()['entries'][0]['version'],self.r['version'])
        self.assertIsNone(self.b.q._active_claim)

    def test_cancel_during_final_transport_verification_keeps_provider_unentered(self):
        domain=self.b.runtime.MODEL_WORK
        token=domain.current()
        read=self.h._read_chain
        caller=threading.get_ident()
        hits=[]
        def delayed(*a,**kw):
            result=read(*a,**kw)
            if not hits and threading.get_ident()!=caller:
                hits.append(domain.cancel_if_current(token,'cancel during transport verification'))
            return result
        with patch.object(self.h,'_read_chain',delayed),self.assertRaises(WorkCancelled):
            self.b.run_one(self.r)
        self.assertEqual(hits,[True])
        self.assertFalse(self.b.calls)
        self.assertIsNone(self.b.q._active_claim)
        self.assertFalse(self.b.q.pending()['total'])
        self.assertEqual(self.b.q.inspect()['entries'][0]['phase'],'cancelled')

    def test_changed_claim_version_without_owner_change_prevents_transport(self):
        verify=self.h._matches_head
        caller=threading.get_ident()
        hits=[]
        def invalidate(*a,**kw):
            result=verify(*a,**kw)
            if not hits and threading.get_ident()!=caller:
                hits.append(True)
                self.b.q._recovery.rows[self.r['entry_id']]['revision']+=1
            return result
        with patch.object(self.h,'_matches_head',invalidate),self.assertRaises((ChatCatalogBlocked,ValueError)):
            self.b.run_one(self.r)
        self.assertEqual(hits,[True])
        self.assertFalse(self.b.calls)
        self.assertIsNone(self.b.q._active_claim)

    def test_inflight_checks_verify_the_chain_without_rebuilding_a_second_state(self):
        read=self.h._read_chain
        calls=[]
        def observe(state=None,**kw):
            calls.append(state is not None)
            return read(state,**kw)
        with patch.object(self.h,'_read_chain',observe):
            result=self.b.run_one(self.r)
        self.assertIn(False,calls)
        self.assertIn(True,calls)
        self.assertEqual(len(self.b.calls),1)
        self.assertEqual(result['input']['phase'],'responded')
        self.assertEqual(self.h.inspect()['total_events'],7)
