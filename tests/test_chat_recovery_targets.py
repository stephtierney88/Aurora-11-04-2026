"""One explicit owner inspection. Queue acquisition remains separate from action."""
from copy import deepcopy
import os
from unittest import TestCase,skipUnless
from unittest.mock import patch

from aurora_chat_recovery_overview import owner_target
from aurora_runtime_work import WorkCancelled
from tests import test_chat_operator as operator
from tests import test_chat_edit_applications as edits
from tests import test_chat_worker_runtime as reviewers


def target_fields(page,item):
    return dict(chat_id=page['scope']['chat_id'],version=page['version'],
                offset=page['offset']+page['rows'].index(item),target=owner_target(item),acknowledge_open=True)


def observe(call,chat,offset=0,limit=25,version=None):
    value=call('recovery_overview',chat_id=chat,version=version,offset=offset,limit=limit)
    if not value['success']:raise AssertionError(value)
    return value['readback']


class TargetTests(TestCase):
    def setUp(self):
        self.o=operator.OperatorTests()
        self.o.setUp();self.addCleanup(self.o.doCleanups)
        self.t=self.o.base
        self.call=self.o.call
        self.a=self.t.a

    def cold(self):
        self.t.q.close()
        return observe(self.call,self.a)

    def test_explicit_owner_acquisition_converts_whole_queue_once_without_replay(self):
        first=self.t.enqueue(request='queued')[0]
        second=self.t.enqueue(request='held')[0]
        claim=self.t.q.claim(first['entry_id'],first['version'])
        self.addCleanup(claim.close)
        page=self.cold()
        self.assertEqual(page['counts'],dict(uncertain_on_open=1,held_on_open=1))
        fields=target_fields(page,next(r for r in page['rows'] if r['entry_id']==second['entry_id']))
        before=self.t.q.path.read_bytes()
        for invalid in (False,0,1,None,'yes'):
            with self.assertRaises(ValueError):
                self.call('open_recovery_target',**dict(fields,acknowledge_open=invalid))
        self.assertFalse(self.call('open_recovery_target',is_user=False,**fields)['success'])
        self.assertEqual(before,self.t.q.path.read_bytes())
        opened=self.call('open_recovery_target',**fields)
        self.assertTrue(opened['success'],opened)
        receipt=opened['readback']
        self.assertFalse(receipt['was_open']);self.assertTrue(receipt['is_open'])
        self.assertEqual(receipt['input']['entry_id'],second['entry_id'])
        self.assertEqual(receipt['input']['phase'],'held')
        self.assertNotEqual(receipt['input']['version'],second['version'])
        self.assertFalse(any(receipt[k] for k in ('execution_authorized','direct_service_checked','replay_attempted','model_request')))
        current=self.t.catalog.open_inputs(self.a)
        self.assertEqual(current.pending()['total'],0)
        self.assertEqual(observe(self.call,self.a)['counts'],dict(uncertain=1,held=1))
        after=current.path.read_bytes()
        self.assertFalse(self.call('open_recovery_target',**fields)['success'])
        self.assertEqual(current.path.read_bytes(),after)
        self.assertFalse(self.t.calls)

    def test_retained_page_and_fresh_owner_identity_required(self):
        self.t.enqueue()
        page=self.cold()
        fields=target_fields(page,page['rows'][0])
        for key,value in [('offset',1),('version','0'*64),('chat_id',self.t.b)]:
            self.assertFalse(self.call('open_recovery_target',**dict(fields,**{key:value}))['success'])
        for key,value in [('record_id','a'*64),('row_sha256','1'*64),('kind','other'),('extra',True)]:
            altered=deepcopy(fields);altered['target'][key]=value
            if key in ('kind','extra'):
                with self.assertRaises(ValueError):self.call('open_recovery_target',**altered)
            else:self.assertFalse(self.call('open_recovery_target',**altered)['success'])
        self.assertTrue(self.t.q.closed)
        self.assertNotIn(self.t.b,self.t.catalog._inputs)
        self.t.q=self.t.catalog.open_inputs(self.a)
        current=observe(self.call,self.a)
        self.t.q.close()
        self.t.q=self.t.catalog.open_inputs(self.a)
        # A new live input lease invalidates the old page even with identical disk bytes.
        stale=target_fields(current,current['rows'][0])
        self.assertFalse(self.call('open_recovery_target',**stale)['success'])
        self.assertFalse(self.t.calls)

    def test_exact_noninitial_page_and_lease_reuse_leave_fifo_and_drafts_alone(self):
        for i in range(31):self.t.enqueue(request='r'+str(i))
        first=observe(self.call,self.a,limit=20)
        page=observe(self.call,self.a,offset=20,version=first['version'])
        selected=page['rows'][-1]
        before=self.t.q.path.read_bytes()
        for _ in range(2):
            result=self.call('open_recovery_target',**target_fields(page,selected))['readback']
            self.assertTrue(result['was_open'])
            self.assertEqual(result['input']['entry_id'],selected['entry_id'])
            self.assertEqual(result['offset'],30)
        self.assertEqual(self.t.q.pending()['total'],31)
        self.assertEqual(self.t.q.path.read_bytes(),before)
        self.assertFalse(self.t.calls)

    def test_missing_original_queue_is_never_created_by_navigation(self):
        self.t.run_one(self.t.enqueue()[0])
        self.t.q.close();self.t.q.path.unlink()
        page=observe(self.call,self.a)
        self.assertIsNone(owner_target(page['rows'][0]))
        with self.assertRaises(ValueError):self.call('open_recovery_target',**target_fields(page,page['rows'][0]))
        self.assertFalse(self.t.q.path.exists())

    def test_cancel_local_decision_during_ownership_check_preserves_queue(self):
        receipt=self.t.enqueue()[0]
        before=self.t.q.path.read_bytes()
        authorize=self.t.catalog._authorize_chat
        def stop(chat,action,*args,**kwargs):
            authorized=authorize(chat,action,*args,**kwargs)
            if action=='cancel':self.o.rt.COMMAND_WORK.cancel('stop before local cancellation')
            return authorized
        with patch.object(self.t.catalog,'_authorize_chat',stop),self.assertRaises(WorkCancelled):
            self.call('cancel_input',chat_id=self.a,entry_id=receipt['entry_id'],version=receipt['version'])
        self.assertEqual(before,self.t.q.path.read_bytes())
        self.assertEqual(self.t.q.pending()['total'],1)
        self.assertFalse(self.t.calls)

    def test_cancel_at_last_inventory_read_does_not_acquire(self):
        from aurora_chat_recovery_overview import _inventory
        self.t.enqueue()
        page=self.cold()
        before=self.t.q.path.read_bytes()
        def cancel(*a):
            v=_inventory(*a)
            self.o.rt.COMMAND_WORK.cancel('late observation')
            return v
        with patch('aurora_chat_recovery_overview._inventory',cancel),self.assertRaises(WorkCancelled):
            self.call('open_recovery_target',**target_fields(page,page['rows'][0]))
        self.assertEqual(before,self.t.q.path.read_bytes())
        self.assertTrue(self.t.q.closed)
        self.assertFalse(self.t.calls)


class OtherOwners(TestCase):
    def test_selected_review_does_not_open_parent_or_sibling_queue(self):
        t=reviewers.ReviewerRuntimeTests();t.setUp();self.addCleanup(t.doCleanups)
        first=t.create()
        done=t.run_one(first)
        t.workers.close(t.a,first['worker_id'],done['version'])
        second=t.create(t.spec(request='sibling'))
        t.reopen()
        page=observe(t.op.call,t.a)
        selected=next(r for r in page['rows'] if r['worker_id']==second['worker_id'])
        before=t.owner.root/first['child_id']/'queue'/'chat-input-recovery.json'
        original=before.read_bytes()
        out=t.op.call('open_recovery_target',**target_fields(page,selected))
        self.assertTrue(out['success'],out)
        view=out['readback']
        self.assertEqual(view['reviewer']['status'],'held')
        self.assertEqual(view['reviewer']['worker_id'],second['worker_id'])
        self.assertEqual(view['queue_id'],second['child_id'])
        self.assertEqual(list(t.owner._inputs),[second['child_id']])
        self.assertEqual(before.read_bytes(),original)
        self.assertEqual(len(t.base.calls),1)

    @skipUnless(os.name=='nt','Windows scoped edit')
    def test_historical_edit_locates_exact_candidate_without_file_or_service_access(self):
        t=edits.EditApplicationTests();t.setUp();self.addCleanup(t.doCleanups)
        t.generate();t.apply(t.preview())
        t.q.close()
        count=len(t.b.calls)
        page=observe(t.b.call,t.chat)
        selected=next(r for r in page['rows'] if r['kind']=='edit')
        t.target.unlink()
        with patch.object(t.service,'run_scoped_edit',side_effect=AssertionError('write')):
            out=t.b.call('open_recovery_target',**target_fields(page,selected))
        self.assertTrue(out['success'],out)
        result=out['readback']
        self.assertEqual(result['edit']['candidate_reference'],selected['candidate'])
        self.assertEqual(result['edit']['candidate']['application_id'],selected['application_id'])
        self.assertEqual(result['edit']['input_version'],result['input']['version'])
        self.assertFalse(result['edit']['application_available'])
        self.assertFalse(result['direct_service_checked'])
        self.assertFalse(t.target.exists())
        self.assertEqual(len(t.b.calls),count)
