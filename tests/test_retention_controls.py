"""Retention policy evidence, faults and serialization without native runtime."""
import ast
import copy
import json
import threading
import unittest

import test_aurora_command_ingress as ingress
import test_aurora_history_controls as history_tests
from probe_retention_controls import ROWS
from aurora_command_contracts import (describe_command_contract, reviewed_command_description,
    command_failure_stops_batch, validate_command_arguments)
from aurora_history_controls import HISTORY_RESULT_SCHEMA, current_history_actor
from aurora_retention_controls import (RETENTION_COMMANDS, RETENTION_TOGGLES,
    RETENTION_SETS, RETENTION_FIELDS, BOOLEAN_VALUES, parse_retention_arguments,
    retention_policy_snapshot)
from aurora_runtime_work import WorkCancelled


class ContractTests(unittest.TestCase):
    def test_all_valid_forms_and_reviewed_discovery(self):
        for name, field in RETENTION_COMMANDS.items():
            with self.subTest(command=name):
                value = parse_retention_arguments(name.lower(), [])
                self.assertEqual(value['field'], field)
                self.assertEqual(value['operation'], 'toggle' if name in RETENTION_TOGGLES else 'query')
                self.assertTrue(command_failure_stops_batch(name))
                contract = describe_command_contract(name)
                self.assertEqual(contract['result']['protocol'], HISTORY_RESULT_SCHEMA)
                self.assertEqual(contract['result']['receipt_field'], 'history_command_results')
                self.assertEqual(contract['parameter_validation'], 'pre_dispatch')
                self.assertTrue(reviewed_command_description(name))
        for name in RETENTION_SETS:
            for text, expected in BOOLEAN_VALUES.items():
                self.assertIs(parse_retention_arguments(name, [' '+text.upper()+' '])['value'], expected)

    def test_malformed_arguments_are_never_implicit_queries_or_toggles(self):
        for name in RETENTION_COMMANDS:
            for args in ([''], ['maybe'], [None], [True], ['on', 'off'], ['unused']):
                with self.subTest(command=name, args=args), self.assertRaises(ValueError):
                    validate_command_arguments(name, args)
        for name in RETENTION_TOGGLES:
            with self.assertRaises(ValueError):
                parse_retention_arguments(name, ['on'])
        with self.assertRaises(ValueError):
            parse_retention_arguments('unknown', [])

    def test_digest_is_exact_detached_policy_only(self):
        baseline = retention_policy_snapshot(*([True]*6))
        for i in range(6):
            flags = [True]*6
            flags[i] = False
            self.assertNotEqual(baseline['version'], retention_policy_snapshot(*flags)['version'])
        baseline['values'][RETENTION_FIELDS[0]] = False
        self.assertTrue(retention_policy_snapshot(*([True]*6))['values'][RETENTION_FIELDS[0]])
        self.assertEqual(baseline['version_scope'], 'retention_policy')
        for args in ([True]*5, [True]*7, [1]*6, [None]*6):
            with self.assertRaises(ValueError):
                retention_policy_snapshot(*args)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = history_tests.HistoryRuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.scope = s = self.fixture.scope
        self.messages, self.feedback = [], []
        s.update(parse_retention_arguments=parse_retention_arguments,
            retention_policy_snapshot=retention_policy_snapshot,
            current_history_actor=current_history_actor, WorkCancelled=WorkCancelled,
            SETTINGS_TRANSACTION_LOCK=threading.RLock(), json=json,
            display_message=lambda *args: self.messages.append(args),
            append_runtime_feedback=self.feedback.append)
        names = [name for row in ROWS for name in (row[1], row[3], row[4])] + ['execute_retention_command']
        nodes = [copy.deepcopy(ingress.FUNCTIONS[name]) for name in names]
        for node in nodes:
            node.decorator_list = []
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'aurora2.py', 'exec'), s)
        for toggle, handler, setter, shandler, _, _ in ROWS:
            s['command_dispatch'][toggle] = s[handler]
            s['command_dispatch'][setter] = s[shandler]

    def call(self, name='SET_UNIMPORTANT_MESSAGES', args=None):
        return self.scope['execute_retention_command'](name, ['off'] if args is None else args)

    def test_queries_never_call_setters_or_feedback(self):
        def reject(_):
            self.fail('query invoked a mutator')
        for _, _, name, _, mutator, field in ROWS:
            self.scope[mutator] = reject
            self.scope[field] = False
            result = self.call(name, [])
            self.assertTrue(result['success'])
            self.assertEqual(result['operation'], 'query')
            self.assertFalse(result['requested_value'])
            self.assertFalse(result['changed'])
            self.assertEqual(result['before_version'], result['after_version'])
        self.assertEqual(self.feedback, [])

    def test_changed_unchanged_and_independent_flags(self):
        first = self.call()
        self.assertTrue(first['success'] and first['changed'])
        self.assertEqual(first['effect_status'], 'applied')
        self.assertTrue(all(v for k, v in first['after']['values'].items() if k != 'enable_unimportant_messages'))
        second = self.call()
        self.assertTrue(second['success'])
        self.assertFalse(second['changed'])
        self.assertEqual(second['effect_status'], 'unchanged')
        self.assertEqual(first['after_version'], second['before_version'])

    def test_invalid_direct_handler_keeps_state(self):
        for name in RETENTION_COMMANDS:
            result = self.call(name, ['invalid'])
            self.assertFalse(result['success'])
            self.assertEqual(result['effect_status'], 'not_started')
            self.assertTrue(all(result['after']['values'].values()))

    def test_feedback_failure_stops_tails_for_each_toggle_and_set(self):
        def fail(_):
            raise OSError('synthetic feedback fault')
        self.scope['append_runtime_feedback'] = fail
        for row in ROWS:
            for command in (row[0]+'()', row[2]+'(off)'):
                with self.subTest(command=command):
                    self.scope[row[-1]] = True
                    result = self.scope['handle_commands'](command+'; UPDATE_NOTES(tail)')
                    self.assertFalse(result['success'])
                    self.assertEqual(result['blocked_commands'], ['UPDATE_NOTES(tail)'])
                    evidence = result['history_command_results'][0]
                    self.assertEqual(evidence['effect_status'], 'failed_uncertain')
                    self.assertTrue(evidence['changed'])
                    self.assertFalse(evidence['after']['values'][row[-1]])
                    self.assertEqual(self.fixture.fixture.executed, [])

    def test_persistent_display_fault_cannot_erase_success_or_failure(self):
        def fail(*_):
            raise ValueError('display unavailable')
        self.scope['display_message'] = fail
        result = self.call()
        self.assertTrue(result['success'])
        self.assertIn('display unavailable', result['notification_error'])
        self.scope['append_runtime_feedback'] = fail
        result = self.scope['handle_commands']('TOGGLE_UMSGS(); UPDATE_NOTES(tail)')
        self.assertFalse(result['success'])
        self.assertEqual(result['blocked_commands'], ['UPDATE_NOTES(tail)'])
        self.assertIn('notification_error', result['history_command_results'][0])

    def test_failed_initial_snapshot_prevents_mutation(self):
        calls = []
        def snapshot(*flags):
            calls.append(flags)
            if len(calls) == 1:
                raise OSError('initial evidence unavailable')
            return retention_policy_snapshot(*flags)
        self.scope['retention_policy_snapshot'] = snapshot
        result = self.call()
        self.assertFalse(result['success'])
        self.assertEqual(result['effect_status'], 'not_started')
        self.assertTrue(self.scope['enable_unimportant_messages'])

    def test_failed_after_snapshot_never_rolls_back_or_claims_success(self):
        calls = []
        def snapshot(*flags):
            calls.append(flags)
            if len(calls) == 2:
                raise OSError('after evidence unavailable')
            return retention_policy_snapshot(*flags)
        self.scope['retention_policy_snapshot'] = snapshot
        result = self.call()
        self.assertFalse(result['success'])
        self.assertEqual(result['effect_status'], 'failed_uncertain')
        self.assertIsNone(result['after'])
        self.assertIsNone(result['changed'])
        self.assertFalse(self.scope['enable_unimportant_messages'])

    def test_mismatched_setter_returns_uncertainty(self):
        self.scope['set_unimportant_messages_enabled'] = lambda _: False
        result = self.call()
        self.assertFalse(result['success'])
        self.assertEqual(result['effect_status'], 'failed_uncertain')
        self.assertFalse(result['changed'])

    def test_stale_token_prevents_mutation(self):
        with self.scope['COMMAND_WORK'].scope():
            self.scope['COMMAND_WORK'].cancel('before action')
            result = self.call()
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['effect_status'], 'not_started')
        self.assertTrue(self.scope['enable_unimportant_messages'])

    def test_cancellation_after_assignment_preserves_observation(self):
        self.scope['append_runtime_feedback'] = lambda _: self.scope['COMMAND_WORK'].cancel('after assignment')
        result = self.scope['handle_commands']('TOGGLE_UMSGS(); UPDATE_NOTES(tail)')
        evidence = result['history_command_results'][0]
        self.assertTrue(evidence['cancelled'] and evidence['changed'])
        self.assertEqual(evidence['effect_status'], 'failed_uncertain')
        self.assertFalse(self.scope['enable_unimportant_messages'])
        self.assertEqual(self.fixture.fixture.executed, [])

    def test_concurrent_toggles_are_serial_and_threads_finish(self):
        results, errors = [], []
        barrier = threading.Barrier(3)
        def toggle():
            try:
                barrier.wait(timeout=3)
                for _ in range(20):
                    results.append(self.call('TOGGLE_UMSGS', []))
            except BaseException as error:
                errors.append(repr(error))
        threads = [threading.Thread(target=toggle, daemon=True, name='aurora-retention322') for _ in range(2)]
        try:
            for thread in threads:
                thread.start()
            barrier.wait(timeout=3)
        finally:
            for thread in threads:
                thread.join(timeout=5)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 40)
        self.assertTrue(all(row['success'] and row['changed'] for row in results))
        self.assertTrue(self.scope['enable_unimportant_messages'])


if __name__ == '__main__':
    unittest.main()
