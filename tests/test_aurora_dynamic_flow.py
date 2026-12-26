"""Quiet recovery is a budgeted exact-task continuation, never a repeating timer."""
import queue
import unittest
from concurrent.futures import ThreadPoolExecutor

from aurora_dynamic_flow import dynamic_preset_changes
from aurora_settings_registry import coerce_setting_value
from aurora_task_continuation import TaskContinuation
import test_aurora_turn_flow as turn_flow


class QuietRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.task = TaskContinuation(clock=lambda: self.now)
        self.reserve(quiet_recovery='once')
        self.respond()
        self.now += 5

    def reserve(self, **kwargs):
        return self.task.reserve(max_turns=10, max_seconds=120, **kwargs)

    def respond(self, request='request-1', phase='responded'):
        self.task.record_request(self.task.snapshot()['task_id'], request, started=True, phase=phase)

    def test_inspection_does_not_spend_and_competing_reservations_only_admit_once(self):
        ticket = self.task.quiet_recovery_status()['ticket']
        for _ in range(10):
            self.assertEqual(self.task.snapshot()['quiet_recovery_status']['ticket'], ticket)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: self.reserve(quiet_ticket=ticket), range(2)))
        self.assertEqual(outcomes.count(True), 1)
        self.assertEqual(self.task.snapshot()['turns'], 2)
        self.respond('request-2')
        self.now += 60
        self.assertEqual(self.task.quiet_recovery_status()['state'], 'used')

    def test_new_turn_and_replacement_invalidate_old_ticket(self):
        old = self.task.quiet_recovery_status()['ticket']
        self.reserve()
        self.respond('request-2')
        self.now += 5
        self.assertFalse(self.reserve(quiet_ticket=old))
        self.task.stop('cancelled')
        self.reserve(operator_input=True, quiet_recovery='once')
        self.respond('request-3')
        self.now += 5
        self.assertFalse(self.reserve(quiet_ticket=old))
        self.assertEqual(self.task.snapshot()['turns'], 1)

    def test_pause_or_mode_changes_cannot_rearm_a_spent_attempt(self):
        self.reserve(quiet_ticket=self.task.quiet_recovery_status()['ticket'])
        self.respond('request-2')
        self.reserve(quiet_recovery='off')
        self.reserve(quiet_recovery='once')
        self.assertEqual(self.task.quiet_recovery_status()['state'], 'used')

    def test_failure_stop_expiry_and_operator_input_cannot_use_ticket(self):
        ticket = self.task.quiet_recovery_status()['ticket']
        self.assertFalse(self.reserve(quiet_ticket=ticket, operator_input=True))
        self.respond('failed', phase='failed')
        self.now += 6
        self.assertEqual(self.task.quiet_recovery_status()['state'], 'awaiting_response')
        self.assertFalse(self.reserve(quiet_ticket=ticket))
        self.respond('recovered')
        self.now += 121
        self.assertEqual(self.task.quiet_recovery_status()['state'], 'budget_exhausted')
        self.assertFalse(self.reserve(quiet_ticket=ticket))
        self.task.stop('approval')
        self.assertFalse(self.reserve(quiet_ticket=ticket))

    def test_no_response_legacy_and_delay(self):
        task = TaskContinuation(clock=lambda: self.now)
        task.reserve(max_turns=10, max_seconds=120)
        self.assertEqual(task.quiet_recovery_status()['state'], 'off')
        task.stop('done')
        task.reserve(max_turns=10, max_seconds=120, operator_input=True, quiet_recovery='once')
        self.assertEqual(task.quiet_recovery_status()['state'], 'awaiting_response')
        task.record_request(task.snapshot()['task_id'], 'r', started=True, phase='responded')
        self.assertEqual(task.quiet_recovery_status()['remaining_seconds'], 5.0)

    def test_normal_turns_do_not_refund_limits_or_change_latched_mode(self):
        before = self.task.snapshot()
        self.reserve(quiet_ticket=self.task.quiet_recovery_status()['ticket'])
        after = self.task.snapshot()
        self.assertEqual(after['max_turns'], before['max_turns'])
        self.assertEqual(after['remaining_seconds'], before['remaining_seconds'])
        self.assertEqual(after['task_id'], before['task_id'])
        self.assertEqual(after['turns'], before['turns'] + 1)

    def test_preset_validated_and_no_permission_or_billing_change(self):
        changes = dynamic_preset_changes()
        for row in changes:
            self.assertEqual(row['value'], coerce_setting_value(row['key'], row['value']))
        self.assertTrue({'task.quiet_recovery', 'task.objective_mode', 'scheduler.readback_scope'} <= {row['key'] for row in changes})
        self.assertFalse({'runtime.execution', 'runtime.live', 'auth.mode', 'model.text', 'inference.service_tier'} & {row['key'] for row in changes})
        changes[0]['value'] = 'corrupted'
        self.assertNotEqual(dynamic_preset_changes()[0]['value'], 'corrupted')


class QuietSchedulerTests(unittest.TestCase):
    setUp = turn_flow.TurnFlowTests.setUp
    decision = turn_flow.TurnFlowTests.decision
    pending_capture = turn_flow.TurnFlowTests.pending_capture

    def enable(self):
        self.scope.update(TASK_CONTINUATION_MODE='bounded', TASK_QUIET_RECOVERY='once')
        task = self.scope['TASK_CONTINUATION']
        task.reserve(max_turns=10, max_seconds=120, quiet_recovery='once')
        task.record_request(task.snapshot()['task_id'], 'request', started=True, phase='responded')
        self.now += 5
        return task

    def test_wake_omits_stale_frame_and_becomes_explicit_attention_after_use(self):
        task = self.enable()
        sent = []
        self.scope['send_prompt_to_chatgpt'] = lambda *args, **kwargs: sent.append((args, kwargs))
        self.assertTrue(self.scope['maybe_run_due_inference_turn']())
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][1]['role'], 'system')
        self.assertNotIn('image_path', sent[0][1])
        task.reserve(max_turns=10, max_seconds=120, quiet_ticket=sent[0][1]['quiet_ticket'])
        self.assertEqual(self.decision()['state'], 'quiet_needs_operator')
        self.assertFalse(self.scope['maybe_run_due_inference_turn']())

    def test_capture_boundary_pause_pending_queue_timer_and_off_win(self):
        self.enable()
        for key, value in [('TASK_QUIET_RECOVERY', 'off'), ('SEND_TO_MODEL', False),
                           ('CAPTURE_MODE', 'heartbeat'), ('TURN_SCHEDULER_HEARTBEAT_SECONDS', 30)]:
            before = self.scope[key]
            self.scope[key] = value
            self.assertNotIn('quiet_recovery', self.decision()['reasons'])
            self.scope[key] = before
        self.pending_capture(required=2)
        self.assertEqual(self.decision()['state'], 'waiting_capture')
        self.state['turn_scheduler_pending_command_result'] = False
        commands = queue.Queue()
        commands.put('work')
        self.scope['active_command_queue'] = commands
        self.assertEqual(self.decision()['state'], 'commands_running')

    def test_operator_arrival_supersedes_ticket_without_spending_it(self):
        task = self.enable()
        ticket = self.decision()['quiet_ticket']
        sent = []
        self.scope['send_prompt_to_chatgpt'] = lambda *args, **kwargs: sent.append(kwargs)
        self.inputs.put('Clarification')
        self.scope['handle_queued_input']('', '', wake_reason='quiet_recovery', quiet_ticket=ticket)
        self.assertEqual(sent[0]['wake_reason'], 'user_input')
        self.assertNotIn('quiet_ticket', sent[0])
        self.assertFalse(task.quiet_recovery_status()['used'])

    def test_inflight_capture_minimum_gap_and_model_work_block_recovery(self):
        self.enable()
        self.scope['MODEL_IO'].busy = True
        self.assertNotIn('quiet_recovery', self.decision()['reasons'])
        self.scope['MODEL_IO'].busy = False
        self.scope['TURN_SCHEDULER_MIN_GAP_SECONDS'] = 30
        self.assertNotIn('quiet_recovery', self.decision()['reasons'])
        self.scope['TURN_SCHEDULER_MIN_GAP_SECONDS'] = 0
        self.scope['CAPTURE_SERVICE'].begin('fixture')
        self.assertEqual(self.decision()['state'], 'waiting_capture')


if __name__ == '__main__':
    unittest.main()
