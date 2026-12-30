"""Offline response/receipt joins; no provider or desktop adapters."""
import ast
from copy import deepcopy
import json
from pathlib import Path
import threading
from types import SimpleNamespace as NS
import unittest

from aurora_delivery_receipts import bind_response_origin, RESPONSE_ORIGIN_SCHEMA
from aurora_message_card_reads import execute
from aurora_runtime_work import WorkCancelled
from aurora_task_continuation import TaskContinuation


class ResponseCommandCompletionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse(Path('aurora2.py').read_text(encoding='utf-8-sig'))
        cls.routing = next(node for node in ast.walk(tree) if isinstance(node, ast.With)
            and isinstance(node.items[0].context_expr, ast.Call)
            and isinstance(node.items[0].context_expr.func, ast.Attribute)
            and node.items[0].context_expr.func.attr == 'response_command_scope')

    def setUp(self):
        self.task = TaskContinuation()
        self.task.reserve(max_turns=20, max_seconds=120)
        self.task_id = self.task.snapshot()['task_id']
        self.request_id = 'turn-' + 'a'*32
        self.delivery = NS(task_id=self.task_id, inference_request_id=self.request_id, model='fixture')
        self.task.record_request_progress(self.delivery, 'responded')

    def entry(self, batch='b1', **extra):
        return dict(task_id=self.task_id, inference_request_id=self.request_id,
                    command_batch_id=batch, prepared_commands=[('private', 'SHOW_RUNTIME', [])], **extra)

    def receipt(self, batch='b1', status='processed', **extra):
        return dict(task_id=self.task_id, inference_request_id=self.request_id,
                    command_batch_id=batch, receipt_id='receipt-'+batch, status=status, **extra)

    def view(self):
        return self.task.response_command_completion(self.task_id, self.request_id)

    def test_response_alone_is_not_completion_and_empty_scope_is_explicit(self):
        self.assertEqual(self.view()['status'], 'not_recorded')
        with self.task.response_command_scope(self.delivery):
            self.assertEqual(self.view()['status'], 'open')
        self.assertEqual(self.view()['status'], 'no_submitted_batches')
        self.assertEqual(self.view()['task_completion'], 'not_established')

    def test_waits_for_all_receipts_and_ignores_duplicates(self):
        with self.task.response_command_scope(self.delivery):
            for batch in ('b1', 'b2'): self.task.record_command_admission(self.entry(batch))
            self.task.record_command(self.receipt('b2'))
        self.assertEqual(self.view()['status'], 'waiting_for_receipts')
        self.assertFalse(self.task.record_command(self.receipt('b2')))
        self.assertFalse(self.task.record_command_admission(self.entry('b1')))
        self.task.record_command(self.receipt('b1'))
        self.assertEqual(self.view()['status'], 'receipts_complete')
        self.assertEqual(self.view()['batch_count'], 2)
        self.assertEqual(self.task.snapshot()['accounting']['command_batches'], 2)

    def test_non_success_receipts_are_terminal_but_not_success(self):
        with self.task.response_command_scope(self.delivery):
            for status in ('failed', 'blocked', 'cancelled'):
                self.task.record_command_admission(self.entry(status))
                self.task.record_command(self.receipt(status, status))
        self.assertEqual(self.view()['status'], 'receipts_complete_with_issues')
        self.assertEqual(self.view()['counts']['cancelled'], 1)

    def test_denied_submission_receipt_and_receipt_before_admission(self):
        with self.task.response_command_scope(self.delivery):
            self.task.record_command(self.receipt('denied', 'failed'))
            self.task.record_command(self.receipt())
            self.task.record_command_admission(self.entry())
        self.assertEqual(self.view()['counts']['processed'], 1)
        self.assertEqual(self.view()['status'], 'receipts_complete_with_issues')

    def test_missing_or_unknown_receipt_is_never_success(self):
        with self.task.response_command_scope(self.delivery):
            self.task.record_command_admission(self.entry())
        invalid = self.receipt(status='unknown')
        self.task.record_command(invalid)
        self.assertEqual(self.view()['status'], 'incomplete_evidence')

    def test_wrong_request_receipt_does_not_complete_original(self):
        with self.task.response_command_scope(self.delivery):
            self.task.record_command_admission(self.entry())
        receipt = self.receipt(); receipt['inference_request_id'] = 'unrelated'
        self.task.record_command(receipt)
        self.assertEqual(self.view()['status'], 'incomplete_evidence')

    def test_late_submission_invalidates_closed_set(self):
        with self.task.response_command_scope(self.delivery): pass
        self.task.record_command_admission(self.entry())
        self.task.record_command(self.receipt())
        self.assertEqual(self.view()['coverage'], 'late_submission')
        self.assertEqual(self.view()['status'], 'incomplete_evidence')

    def test_capacity_and_eviction_cannot_look_empty_or_finished(self):
        self.task._progress.capacity = 2
        with self.task.response_command_scope(self.delivery):
            for n in range(3):
                self.task.record_command_admission(self.entry(str(n)))
                self.task.record_command(self.receipt(str(n)))
        self.assertEqual(self.view()['coverage'], 'capacity_exceeded')
        self.assertEqual(self.view()['status'], 'incomplete_evidence')
        self.assertEqual(self.view()['counts']['missing'], 1)

    def test_interrupt_skip_and_duplicate_scope_preserve_first_boundary(self):
        with self.assertRaises(WorkCancelled):
            with self.task.response_command_scope(self.delivery):
                raise WorkCancelled('fixture')
        self.assertEqual(self.view()['status'], 'interrupted')
        with self.task.response_command_scope(self.delivery): pass
        self.assertEqual(self.view()['status'], 'interrupted')

    def test_old_task_restart_and_legacy_have_no_completion(self):
        legacy = NS(inference_request_id=self.request_id)
        with self.task.response_command_scope(legacy): pass
        self.assertEqual(self.view()['status'], 'not_recorded')
        with self.task.response_command_scope(self.delivery): pass
        self.task.stop('cancelled')
        self.task.reserve(max_turns=20, max_seconds=120, operator_input=True)
        self.assertEqual(self.view()['status'], 'not_recorded_in_current_task')
        fresh = TaskContinuation()
        self.assertEqual(fresh.response_command_completion(self.task_id,self.request_id)['status'],
                         'not_recorded_in_current_task')

    def test_scope_does_not_change_optional_recording_protocol(self):
        self.task.start_recording()
        before=self.task.recording_status()
        with self.task.response_command_scope(self.delivery): pass
        self.assertEqual(self.task.recording_status(),before)
        self.assertEqual(self.view()['status'],'no_submitted_batches')

    def test_real_runtime_routing_scope_budget_and_cancellation(self):
        from contextlib import nullcontext
        for mode in ('normal', 'skip', 'deadline', 'handler_error'):
            with self.subTest(mode=mode):
                self.setUp()
                calls=[]
                def process(text):
                    calls.append(text)
                    if mode=='handler_error': raise ValueError('fixture')
                    self.task.record_command_admission(self.entry())
                if mode=='deadline': self.task.check_deadline=lambda:False
                scope=dict(TASK_CONTINUATION=self.task, delivery=self.delivery,
                    skip_commands=mode=='skip', budget_stop='usage_unknown',
                    TASK_CONTINUATION_MODE='bounded', WorkCancelled=WorkCancelled,
                    set_runtime_value=lambda *a:None, append_runtime_feedback=lambda *a:None,
                    history_actor_scope=lambda *a:nullcontext(), model_name='fixture',
                    process_assistant_response=process, ai_response='fixture response')
                code=compile(ast.Module(body=[self.routing],type_ignores=[]),'real-runtime-routing','exec')
                if mode in ('deadline','handler_error'):
                    with self.assertRaises((WorkCancelled,ValueError)): exec(code,scope)
                    expected='interrupted'
                else:
                    exec(code,scope)
                    expected='skipped' if mode=='skip' else 'waiting_for_receipts'
                self.assertEqual(self.view()['status'],expected)
                self.assertEqual(len(calls),int(mode in ('normal','handler_error')))

    def test_read_message_card_joins_without_mutation_or_prompt_overhead(self):
        row=dict(message_id='b'*32,role='assistant',content='fixture')
        origin=dict(schema=RESPONSE_ORIGIN_SCHEMA,inference_request_id=self.request_id,
                    task_id=self.task_id,request_phase='submitted',request_started=True)
        rows=bind_response_origin([row],origin); before=deepcopy(rows)
        with self.task.response_command_scope(self.delivery):
            self.task.record_command_admission(self.entry())
        runtime=NS(TASK_CONTINUATION=self.task,HISTORY_LOCK=threading.RLock(),get_chat_history_store=lambda:rows,
            COMMAND_WORK=NS(current=lambda:NS(check=lambda:None)),WorkCancelled=WorkCancelled,
            COMMAND_READBACKS=NS(record_chars=6000),READBACK_SCOPE='reviewed',TASK_CONTINUATION_MODE='bounded',
            sanitize_sensitive_payload=deepcopy,display_message=lambda *a:None)
        shown=execute(runtime,[row['message_id']],True)
        self.assertTrue(shown['success'])
        self.assertEqual(shown['readback']['command_completion']['status'],'waiting_for_receipts')
        self.assertEqual(rows,before)
        compact=self.task.snapshot()['progress']
        self.assertNotIn('response_commands',compact['latest_request'])
        full=self.task.snapshot(include_progress=True)['progress']
        self.assertEqual(full['requests'][0]['command_completion']['status'],'waiting_for_receipts')
        self.assertNotIn('private',json.dumps(full))


if __name__=='__main__': unittest.main()
