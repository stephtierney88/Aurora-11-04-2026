"""Guarded router disposition/child identity tests; never import live Aurora."""
import json
import queue
import unittest
from types import SimpleNamespace as NS

import tests.test_response_command_completion as completion
import test_aurora_pending_commands as pending_tests
from aurora_task_continuation import command_task_scope


class ResponseProposalChildTests(unittest.TestCase):
    setUp = completion.ResponseCommandCompletionTests.setUp
    entry = completion.ResponseCommandCompletionTests.entry
    receipt = completion.ResponseCommandCompletionTests.receipt
    view = completion.ResponseCommandCompletionTests.view

    def record(self, n=1, parent='', **counts):
        result=dict(executed_count=0,held_count=0,rejected_count=0,suppressed_count=0,**{})
        result.update(counts)
        return self.task.record_response_proposals(self.task_id,self.request_id,
            'proposal-'+format(n,'032x'),result,parent)

    def test_held_rejected_suppressed_are_visible_without_contents(self):
        with self.task.response_command_scope(self.delivery):
            self.record(held_count=1,rejected_count=2,suppressed_count=3,
                held_commands=[dict(pending_id='pending-1',command='PRIVATE_COMMAND')])
        view=self.view()
        self.assertEqual(view['status'],'held_proposals_recorded')
        self.assertEqual(view['proposals']['rejected_count'],2)
        records=self.task.snapshot(include_progress=True)['progress']['requests'][0]['response_commands']
        self.assertEqual(next(iter(records['proposal_routes'].values()))['pending_ids'],['pending-1'])
        self.assertNotIn('PRIVATE_COMMAND',json.dumps(records))

    def test_rejected_and_suppressed_empty_batches_do_not_look_successful(self):
        for field,status in [('rejected_count','proposals_rejected'),('suppressed_count','proposals_suppressed')]:
            self.setUp()
            with self.task.response_command_scope(self.delivery): self.record(**{field:1})
            self.assertEqual(self.view()['status'],status)

    def test_duplicate_and_conflicting_routes_preserve_first_counts(self):
        with self.task.response_command_scope(self.delivery):
            self.assertTrue(self.record(rejected_count=1))
            self.assertFalse(self.record(rejected_count=1))
            self.assertFalse(self.record(rejected_count=9))
        self.assertEqual(self.view()['proposals']['rejected_count'],1)
        self.assertEqual(self.view()['coverage'],'proposal_conflict')

    def test_invalid_and_capacity_limited_dispositions_stay_unknown(self):
        with self.task.response_command_scope(self.delivery):
            self.assertFalse(self.record(held_count=True))
        self.assertEqual(self.view()['coverage'],'invalid_proposal_evidence')
        self.setUp();self.task._progress.capacity=1
        with self.task.response_command_scope(self.delivery):
            self.record(1,rejected_count=1);self.record(2,rejected_count=1)
        self.assertEqual(self.view()['coverage'],'proposal_capacity_exceeded')

    def test_child_admitted_after_routing_waits_for_own_receipt(self):
        with self.task.response_command_scope(self.delivery): self.task.record_command_admission(self.entry('parent'))
        self.task.record_command_admission(self.entry('child',parent_command_batch_id='parent'))
        self.task.record_command(self.receipt('parent'))
        self.assertEqual(self.view()['status'],'waiting_for_receipts')
        self.task.record_command(self.receipt('child',parent_command_batch_id='parent'))
        self.assertEqual(self.view()['status'],'receipts_complete')
        self.assertEqual(self.view()['child_batch_count'],1)
        self.assertFalse(self.task.record_command(self.receipt('child')))

    def test_grandchild_and_held_child_route_remain_correlated(self):
        with self.task.response_command_scope(self.delivery): self.task.record_command_admission(self.entry('p'))
        self.task.record_command_admission(self.entry('c',parent_command_batch_id='p'))
        self.task.record_command(self.receipt('p'))
        self.task.record_command_admission(self.entry('g',parent_command_batch_id='c'))
        self.record(parent='c',held_count=1)
        self.task.record_command(self.receipt('c',parent_command_batch_id='p'))
        self.task.record_command(self.receipt('g',parent_command_batch_id='c'))
        self.assertEqual(self.view()['child_batch_count'],2)
        self.assertEqual(self.view()['status'],'held_proposals_recorded')

    def test_closed_missing_or_cross_request_parent_is_not_guessed(self):
        for kind in ('closed','missing','other_request'):
            self.setUp()
            with self.task.response_command_scope(self.delivery): self.task.record_command_admission(self.entry('p'))
            if kind=='closed': self.task.record_command(self.receipt('p'))
            if kind=='missing': self.task._progress.batches.pop('p')
            if kind=='other_request': self.task._progress.batches['p']['origin_request_id']='other'
            self.task.record_command_admission(self.entry('c',parent_command_batch_id='p'))
            self.assertEqual(self.view()['status'],'incomplete_evidence')
            self.assertEqual(self.view()['coverage'],'unverified_parent')

    def test_receipt_parent_conflict_and_cancelled_parent_do_not_hide_child(self):
        with self.task.response_command_scope(self.delivery): self.task.record_command_admission(self.entry('p'))
        self.task.record_command_admission(self.entry('c',parent_command_batch_id='p'))
        self.task.record_command(self.receipt('p','cancelled'))
        self.assertEqual(self.view()['status'],'waiting_for_receipts')
        self.task.record_command(self.receipt('c',parent_command_batch_id='other'))
        self.assertEqual(self.view()['coverage'],'parent_conflict')

    def test_legacy_and_late_unscoped_routes_never_acquire_ownership(self):
        self.assertFalse(self.record(rejected_count=1))
        with self.task.response_command_scope(self.delivery): pass
        self.record(rejected_count=1)
        self.assertEqual(self.view()['coverage'],'late_proposals')
        self.assertFalse(self.task.record_response_proposals('other',self.request_id,
            'proposal-'+'a'*32,dict(executed_count=0,held_count=1,rejected_count=0,suppressed_count=0)))


class RealResponseRoutingTests(unittest.TestCase):
    def setUp(self):
        self.fixture=pending_tests.PendingRuntimeTests(methodName='runTest')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.s=self.fixture.scope;self.task=self.s['TASK_CONTINUATION']
        self.task.reserve(max_turns=20,max_seconds=120)
        self.task_id=self.task.snapshot()['task_id'];self.request_id='turn-'+'b'*32
        self.delivery=NS(task_id=self.task_id,inference_request_id=self.request_id,model='fixture')
        self.task.record_request_progress(self.delivery,'responded')
        self.s['current_delivery']=lambda:self.delivery

    def test_real_router_reports_hold_and_both_rejection_paths(self):
        with self.task.response_command_scope(self.delivery):
            held=self.s['route_assistant_commands']('WAIT(0)')
            rejected=self.s['route_assistant_commands']('NO_SUCH_COMMAND()')
            malformed=self.s['route_assistant_commands']('WAIT(0')
        self.assertEqual((held['held_count'],rejected['rejected_count'],malformed['rejected_count']),(1,1,1))
        view=self.task.response_command_completion(self.task_id,self.request_id)
        self.assertEqual(view['proposals']['held_count'],1)
        self.assertEqual(view['proposals']['rejected_count'],2)
        self.assertEqual(len(self.fixture.store),1)
        self.assertEqual(self.fixture.fixture.executed,[])

    def test_real_queue_and_execution_preserve_parent_identity(self):
        parent=dict(task_id=self.task_id,inference_request_id=self.request_id,command_batch_id='parent',prepared_commands=[])
        with self.task.response_command_scope(self.delivery): self.task.record_command_admission(parent)
        self.s['current_delivery']=lambda:None
        self.s['active_command_queue']=queue.Queue()
        with command_task_scope(parent): entry=self.s['enqueue_or_execute_command']('WAIT(0)',False)
        child=self.s['active_command_queue'].get_nowait()
        self.assertEqual(entry['submission_status'],'queued')
        self.assertEqual(child['parent_command_batch_id'],'parent')
        self.assertEqual(child['inference_request_id'],self.request_id)
        result=self.s['execute_command_entry'](child)
        self.assertEqual(result['parent_command_batch_id'],'parent')
        self.assertEqual(self.task.response_command_completion(self.task_id,self.request_id)['child_batch_count'],1)

    def pending_submission(self, *, origin=None, parent=None, mode='bounded', delivery=None):
        """Run actual pending submission and queue admission, without native I/O."""
        self.s['TASK_CONTINUATION_MODE']=mode
        self.s['current_delivery']=lambda:delivery
        self.s['active_command_queue']=queue.Queue()
        entry=dict(command='WAIT(0)',pending_id='pending-fixture',pending_attempt_id='attempt-fixture',
            _prepared_commands=self.s['prepare_command_batch']('WAIT(0)'),
            task_origin=origin if origin is not None else dict(schema=self.s['TASK_ORIGIN_SCHEMA'],kind='model',
                task_id=self.task_id,inference_request_id=self.request_id))
        with command_task_scope(parent or dict(command_batch_id='operator-approval')):
            result=self.s['submit_pending_entry'](entry,self.s['COMMAND_WORK'].current())
        self.assertEqual(result['status'],'queued',result)
        return self.s['active_command_queue'].get_nowait()

    def test_operator_approval_preserves_current_recorded_model_origin(self):
        child=self.pending_submission()
        self.assertEqual((child['task_id'],child['inference_request_id']),(self.task_id,self.request_id))
        self.assertEqual(child['parent_command_batch_id'],'operator-approval')
        self.assertEqual((child['pending_id'],child['pending_attempt_id']),('pending-fixture','attempt-fixture'))
        self.assertFalse(child['is_user'])

    def test_old_unattributed_or_malformed_origins_never_retag_current_task(self):
        base=dict(schema=self.s['TASK_ORIGIN_SCHEMA'],kind='model',task_id=self.task_id,inference_request_id=self.request_id)
        for origin in ({},dict(base,task_id='task-'+'c'*32),dict(base,kind='operator'),
                       dict(base,inference_request_id='guessed'),dict(base,inference_request_id=123)):
            with self.subTest(origin=origin):
                child=self.pending_submission(origin=origin)
                self.assertEqual((child['task_id'],child['inference_request_id']),('',''))

    def test_legacy_approval_keeps_original_unscoped_behavior(self):
        child=self.pending_submission(mode='legacy')
        self.assertEqual((child['task_id'],child['inference_request_id']),('',''))

    def test_existing_nested_owner_is_not_replaced(self):
        parent=dict(task_id=self.task_id,inference_request_id='turn-'+'c'*32,command_batch_id='existing-parent')
        child=self.pending_submission(parent=parent)
        self.assertEqual((child['task_id'],child['inference_request_id'],child['parent_command_batch_id']),
                         (self.task_id,parent['inference_request_id'],'existing-parent'))

    def test_existing_delivery_is_not_replaced(self):
        delivery=NS(task_id=self.task_id,inference_request_id='turn-'+'d'*32)
        child=self.pending_submission(delivery=delivery)
        self.assertEqual(child['inference_request_id'],delivery.inference_request_id)

    def test_cancelled_pending_submission_cannot_acquire_origin_or_execute(self):
        self.s['current_delivery']=lambda:None
        token=self.s['COMMAND_WORK'].current();self.s['COMMAND_WORK'].cancel('fixture')
        result=self.s['submit_pending_entry']({},token)
        self.assertEqual(result['status'],'not_started')
        self.assertTrue(result['cancelled'])
        self.assertEqual(self.fixture.fixture.executed,[])


if __name__=='__main__':unittest.main()
