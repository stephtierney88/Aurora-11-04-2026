"""Exact-task recovery admission, budgets and observation fences; no native I/O."""
import copy
import threading
import unittest

from aurora_provider_failures import provider_failure
from aurora_task_continuation import TaskContinuation
from aurora_provider_recovery import capture_target


class ProviderRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.owner = TaskContinuation(clock=lambda: self.now)
        self.failure = provider_failure(code='server_is_overloaded', transport='api_http', stage='inference',
            boundary='http_error', http_status=503, partial_output_observed=False).snapshot()
        self.plan = dict(model_name='gpt-6-astra', reasoning_effort='medium', configured_auth='api_key',
                         configured_transport='chat_completions', note='PRIVATE_PLAN')
        self.frame = dict(path='fixture.png', geometry=dict(status='bracketed', target=dict(kind='foreground_client', hwnd=4, pid=8)),
                          provenance=dict(status='acquired', frame_id='old', request_generation=1))

    def start(self, **options):
        self.owner.reserve(max_turns=options.pop('max_turns', 4), max_seconds=options.pop('max_seconds', 120),
                           operator_input=True, provider_recovery=options.pop('provider_recovery', 'overload_once'), **options)
        self.task = self.owner.snapshot()['task_id']
        self.owner.record_request(self.task, 'failed-1', started=True, phase='failed', model='gpt-6-astra',
                                  provider_failure=self.failure)

    def arm(self, **options):
        arguments = dict(task_id=self.task, request_id='failed-1', failure=self.failure, plan=self.plan,
                         generations=dict(model_generation=2, command_generation=3), observation='readback')
        arguments.update(options)
        return self.owner.arm_provider_recovery(**arguments)

    def reserve(self, ticket):
        return self.owner.reserve(max_turns=999, max_seconds=999, provider_ticket=ticket)

    def test_off_preserves_old_failure_path(self):
        self.start(provider_recovery='off')
        self.assertFalse(self.arm())

    def test_wait_one_request_same_budgets_and_no_plan_leak(self):
        self.start()
        self.assertTrue(self.arm())
        state = self.owner.provider_recovery_status()
        self.assertEqual(state['state'], 'waiting')
        self.assertFalse(self.reserve(state['ticket']))
        self.assertFalse(self.owner.reserve(max_turns=4, max_seconds=120))
        self.assertNotIn('PRIVATE_PLAN', str(self.owner.snapshot(include_progress=True)))
        self.now += 5
        self.assertTrue(self.reserve(state['ticket']))
        self.assertFalse(self.reserve(state['ticket']))
        self.assertEqual(self.owner.snapshot()['max_turns'], 4)
        self.assertEqual(self.owner.snapshot()['turns'], 2)
        self.assertEqual(self.owner.budget_snapshot()['unknown_usage_requests'], 1)
        self.assertEqual(self.owner.provider_recovery_context(state['ticket'])['plan'], self.plan)

    def test_failed_record_identity_cannot_be_forged(self):
        self.start()
        self.assertFalse(self.arm(request_id='unrelated'))
        self.assertFalse(self.arm(task_id='task-'+'a'*32))
        forged = dict(self.failure, partial_output_observed=True)
        self.assertFalse(self.arm(failure=forged))

    def test_partial_unknown_auth_and_auto_routes_stop(self):
        for change in ({'partial_output_observed': True}, {'partial_output_observed': None}, {'http_status': 401}):
            self.setUp()
            args = dict(code='server_is_overloaded', transport='api_http', stage='inference', boundary='http_error', http_status=503, partial_output_observed=False)
            args.update(change)
            self.failure = provider_failure(**args).snapshot()
            self.start()
            self.assertFalse(self.arm())
        for auth, transport in [('auto','chat_completions'),('api_key','responses'),('openai_chatgpt','chat_completions')]:
            self.setUp(); self.start()
            self.assertFalse(self.arm(plan=dict(self.plan, configured_auth=auth, configured_transport=transport)))

    def test_unknown_usage_and_turn_command_time_budgets_win(self):
        for options in ({'max_reported_tokens': 50, 'unknown_usage_policy': 'stop'}, {'max_turns': 1}, {'max_seconds': 4}):
            self.setUp(); self.start(**options)
            self.assertFalse(self.arm())
        self.setUp(); self.start(max_commands=1)
        self.owner.admit_commands(self.task,'batch',1)
        self.assertFalse(self.arm())
        self.setUp(); self.start(); self.assertTrue(self.arm())
        ticket = self.owner.provider_recovery_status()['ticket']
        self.now += 121
        self.assertFalse(self.reserve(ticket))
        self.assertEqual(self.owner.snapshot()['stop_reason'], 'time_limit')

    def test_cancel_and_replacement_cannot_revive(self):
        self.start(); self.arm()
        old = self.owner.provider_recovery_status()['ticket']
        self.owner.stop('operator_cancelled'); self.now += 5
        self.assertFalse(self.reserve(old))
        self.start()
        replacement = self.owner.snapshot()['task_id']
        self.assertFalse(self.reserve(old))
        self.assertEqual(self.owner.snapshot()['task_id'], replacement)
        self.assertEqual(self.owner.snapshot()['status'], 'running')

    def test_operator_input_replaces_waiting_task(self):
        self.start(); self.arm(); old = self.task
        self.owner.reserve(max_turns=3, max_seconds=60, operator_input=True)
        self.assertNotEqual(old, self.owner.snapshot()['task_id'])
        self.assertFalse(self.owner.provider_recovery_status()['used'])

    def test_visual_requires_correct_new_capture_and_target(self):
        self.start()
        self.assertFalse(self.arm(observation='visual'))
        self.assertTrue(self.arm(observation='visual', frame=self.frame))
        ticket = self.owner.provider_recovery_status()['ticket']
        self.assertFalse(self.owner.bind_provider_recovery_capture(ticket, 2, {}))
        self.now += 5
        self.assertTrue(self.owner.bind_provider_recovery_capture(ticket, 2, {'after_monotonic':105}))
        self.assertFalse(self.owner.accept_provider_recovery_frame(ticket,self.frame,fresh=True))
        fresh = copy.deepcopy(self.frame); fresh['provenance'].update(frame_id='new',request_generation=2)
        wrong = copy.deepcopy(fresh); wrong['geometry']['target']['pid'] = 9
        self.assertFalse(self.owner.accept_provider_recovery_frame(ticket,wrong,fresh=True))
        self.assertFalse(self.owner.accept_provider_recovery_frame(ticket,fresh,fresh=False))
        self.assertTrue(self.owner.accept_provider_recovery_frame(ticket,fresh,fresh=True))
        self.assertTrue(self.reserve(ticket))
        self.assertEqual(self.owner.provider_recovery_status()['frame_id'], 'new')

    def test_observation_timeout_does_not_grant_new_turn(self):
        self.start(); self.arm(observation='visual',frame=self.frame)
        ticket = self.owner.provider_recovery_status()['ticket']
        self.now += 21
        self.assertFalse(self.owner.bind_provider_recovery_capture(ticket,2,{}))
        self.assertFalse(self.reserve(ticket))

    def test_competing_reservations_spend_once(self):
        self.start(); self.arm(); self.now += 5
        ticket = self.owner.provider_recovery_status()['ticket']
        results=[]
        workers=[threading.Thread(target=lambda: results.append(self.reserve(ticket))) for _ in range(8)]
        for w in workers:w.start()
        for w in workers:w.join(2); self.assertFalse(w.is_alive())
        self.assertEqual(results.count(True),1)

    def test_second_overload_cannot_arm(self):
        self.start(); self.arm(); self.now += 5
        ticket = self.owner.provider_recovery_status()['ticket']; self.reserve(ticket)
        self.owner.link_provider_recovery_request(ticket,'failed-2')
        self.owner.record_request(self.task,'failed-2',started=True,phase='failed',model='gpt-6-astra',provider_failure=self.failure)
        self.assertFalse(self.arm(request_id='failed-2'))
        self.owner.finish_provider_recovery(ticket,'failed')
        self.assertEqual(self.owner.provider_recovery_status()['state'],'stopped')

    def test_success_still_prevents_another_recovery(self):
        self.start(); self.arm(); self.now += 5
        ticket = self.owner.provider_recovery_status()['ticket']; self.reserve(ticket)
        self.owner.finish_provider_recovery(ticket,'responded')
        self.assertEqual(self.owner.provider_recovery_status()['state'],'completed')
        self.assertFalse(self.arm())

    def test_commands_cannot_bypass_wait(self):
        self.start(); self.arm()
        self.assertFalse(self.owner.admit_commands(self.task,'bypass',1)['allowed'])

    def test_geometry_must_have_known_identity(self):
        self.assertIsNotNone(capture_target(self.frame))
        self.frame['geometry']['target']['hwnd'] = 0
        self.assertIsNone(capture_target(self.frame))


if __name__ == '__main__':
    unittest.main()
