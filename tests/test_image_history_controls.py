"""Image-policy contracts and fault/readback boundaries without runtime import."""
import ast
import copy
import json
import threading
import unittest

import test_aurora_command_ingress as ingress
from aurora_command_contracts import (
    command_failure_stops_batch, describe_command_contract,
    reviewed_command_description, validate_command_arguments,
)
from aurora_history_controls import HISTORY_RESULT_SCHEMA, current_history_actor
from aurora_image_history_controls import (
    IMAGE_HISTORY_COMMANDS, image_history_policy_snapshot,
    parse_image_history_arguments,
)
from aurora_runtime_work import CancellationDomain, WorkCancelled


class PolicyContractTests(unittest.TestCase):
    def test_legacy_integer_text_and_aliases(self):
        for name in ('SET_MAX_IMAGES_IN_HISTORY', 'SET_HIGH_DETAIL'):
            for text in ('+3', '1_000', ' １２ ', '0', str(10**100)):
                with self.subTest(name=name, text=text):
                    self.assertEqual(parse_image_history_arguments(name, [text])['value'], int(text))
        for text in ('-2', 'ALL', ' true ', 'T', 'a'):
            expected = -2 if text == '-2' else text.strip().lower()
            self.assertEqual(parse_image_history_arguments('SET_HIGH_DETAIL', [text])['value'], expected)

    def test_invalid_arguments_reject_without_coercive_queries(self):
        for name in IMAGE_HISTORY_COMMANDS:
            for args in ([None], [''], ['1', 'extra'], ['NaN'], ['1.5']):
                with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                    validate_command_arguments(name, args)
            if name != 'TOGGLE_LATEST_IMAGE_DETAIL':
                with self.assertRaises(ValueError):
                    validate_command_arguments(name, [])
        with self.assertRaises(ValueError):
            validate_command_arguments('SET_MAX_IMAGES_IN_HISTORY', ['-1'])

    def test_discovery_and_failure_contracts(self):
        for name in IMAGE_HISTORY_COMMANDS:
            with self.subTest(name=name):
                contract = describe_command_contract(name)
                self.assertEqual(contract['parameter_validation'], 'pre_dispatch')
                self.assertEqual(contract['result']['protocol'], HISTORY_RESULT_SCHEMA)
                self.assertEqual(contract['result']['receipt_field'], 'history_command_results')
                self.assertTrue(command_failure_stops_batch(name))
                self.assertTrue(reviewed_command_description(name))

    def test_snapshot_digest_scope_and_detachment(self):
        snapshot = image_history_policy_snapshot(3, 'all', 'low')
        self.assertEqual(snapshot, image_history_policy_snapshot(3, 'all', 'low'))
        self.assertNotEqual(snapshot['version'], image_history_policy_snapshot(3, 0, 'low')['version'])
        self.assertEqual(snapshot['version_scope'], 'image_history_policy')
        snapshot['values']['high_detail'] = 999
        self.assertEqual(image_history_policy_snapshot(3, 'all', 'low')['values']['high_detail'], 'all')


class RuntimePolicyTests(unittest.TestCase):
    def setUp(self):
        self.messages = []
        self.feedback = []
        self.scope = dict(
            json=json, HISTORY_RESULT_SCHEMA=HISTORY_RESULT_SCHEMA,
            current_history_actor=current_history_actor, WorkCancelled=WorkCancelled,
            COMMAND_WORK=CancellationDomain(), SETTINGS_TRANSACTION_LOCK=threading.RLock(),
            HISTORY_LOCK=threading.RLock(), MAX_IMAGES_IN_HISTORY=3,
            High_Detail=0, latest_image_detail='low',
            ALLOWED_IMAGE_DETAIL_LEVELS={'low', 'high', 'auto', 'original'},
            IMAGE_DETAIL_CHOICES_TEXT='low|high|auto|original',
            parse_image_history_arguments=parse_image_history_arguments,
            image_history_policy_snapshot=image_history_policy_snapshot,
            display_message=lambda *args: self.messages.append(args),
            append_runtime_feedback=self.feedback.append,
        )
        names = ['normalize_text_content', 'normalize_image_detail',
                 'set_max_images_in_history', 'set_high_detail', 'set_latest_image_detail',
                 'execute_image_history_command']
        nodes = [copy.deepcopy(ingress.FUNCTIONS[name]) for name in names]
        for node in nodes:
            node.decorator_list = []
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'aurora2.py', 'exec'), self.scope)

    def run_command(self, name='SET_MAX_IMAGES_IN_HISTORY', args=None):
        return self.scope['execute_image_history_command'](name, ['1'] if args is None else args)

    def test_changed_and_unchanged_use_policy_only_versions(self):
        first = self.run_command()
        self.assertTrue(first['success'])
        self.assertTrue(first['changed'])
        self.assertEqual(first['effect_status'], 'applied')
        self.assertEqual(first['before']['values']['max_images_in_history'], 3)
        second = self.run_command()
        self.assertTrue(second['success'])
        self.assertFalse(second['changed'])
        self.assertEqual(second['effect_status'], 'unchanged')
        self.assertEqual(first['after_version'], second['before_version'])

    def test_invalid_direct_handler_never_calls_setter(self):
        self.scope['set_max_images_in_history'] = lambda _: self.fail('invalid call reached mutation')
        result = self.run_command(args=['-1'])
        self.assertFalse(result['success'])
        self.assertEqual(result['effect_status'], 'not_started')
        self.assertEqual(result['after']['values']['max_images_in_history'], 3)

    def test_feedback_fault_retains_effect_uncertainty(self):
        def fail(_):
            raise OSError('synthetic feedback failure')
        self.scope['append_runtime_feedback'] = fail
        result = self.run_command()
        self.assertFalse(result['success'])
        self.assertTrue(result['changed'])
        self.assertEqual(result['effect_status'], 'failed_uncertain')
        self.assertEqual(result['after']['values']['max_images_in_history'], 1)

    def test_notification_failure_does_not_erase_verified_result(self):
        def fail(*_):
            raise OSError('synthetic display failure')
        self.scope['display_message'] = fail
        result = self.run_command()
        self.assertTrue(result['success'])
        self.assertEqual(result['effect_status'], 'applied')
        self.assertIn('display failure', result['notification_error'])

    def test_failed_before_snapshot_prevents_mutation(self):
        calls = []
        def fail_once(*args):
            calls.append(args)
            if len(calls) == 1:
                raise OSError('before unavailable')
            return image_history_policy_snapshot(*args)
        self.scope['image_history_policy_snapshot'] = fail_once
        result = self.run_command()
        self.assertFalse(result['success'])
        self.assertEqual(result['effect_status'], 'not_started')
        self.assertEqual(self.scope['MAX_IMAGES_IN_HISTORY'], 3)
        self.assertIsNone(result['changed'])

    def test_failed_after_snapshot_is_not_success_or_rollback(self):
        calls = []
        def fail_second(*args):
            calls.append(args)
            if len(calls) == 2:
                raise OSError('after unavailable')
            return image_history_policy_snapshot(*args)
        self.scope['image_history_policy_snapshot'] = fail_second
        result = self.run_command()
        self.assertFalse(result['success'])
        self.assertEqual(result['effect_status'], 'failed_uncertain')
        self.assertIsNone(result['after'])
        self.assertIsNone(result['changed'])
        self.assertEqual(self.scope['MAX_IMAGES_IN_HISTORY'], 1)

    def test_setter_mismatch_is_failed_even_without_exception(self):
        self.scope['set_max_images_in_history'] = lambda _: 1
        result = self.run_command()
        self.assertFalse(result['success'])
        self.assertFalse(result['changed'])
        self.assertEqual(result['effect_status'], 'failed_uncertain')
        self.assertIn('did not match', result['reason'])

    def test_cancelled_scope_prevents_effects(self):
        with self.scope['COMMAND_WORK'].scope():
            self.scope['COMMAND_WORK'].cancel('synthetic prior cancel')
            result = self.run_command()
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['effect_status'], 'not_started')
        self.assertEqual(self.scope['MAX_IMAGES_IN_HISTORY'], 3)

    def test_direct_cancellation_during_mutation_keeps_original_token(self):
        self.scope['append_runtime_feedback'] = lambda _: self.scope['COMMAND_WORK'].cancel('during feedback')
        result = self.run_command()
        self.assertTrue(result['cancelled'])
        self.assertFalse(result['success'])
        self.assertTrue(result['changed'])
        self.assertEqual(result['effect_status'], 'failed_uncertain')

    def test_concurrent_toggles_are_serial_and_leave_no_worker(self):
        results, errors = [], []
        barrier = threading.Barrier(3)
        def toggle():
            try:
                barrier.wait(timeout=3)
                for _ in range(20):
                    results.append(self.run_command('TOGGLE_LATEST_IMAGE_DETAIL', []))
            except BaseException as error:
                errors.append(repr(error))
        threads = [threading.Thread(target=toggle, daemon=True, name='aurora-policy318-test') for _ in range(2)]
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
        self.assertEqual(self.scope['latest_image_detail'], 'low')

    def test_profile_setters_still_accept_saved_values(self):
        for name, values in [('set_high_detail', [-3, 0, 3, 'all', 't']),
                             ('set_max_images_in_history', [0, 5]),
                             ('set_latest_image_detail', ['low', 'high', 'auto', 'original'])]:
            for value in values:
                with self.subTest(setter=name, value=value):
                    self.assertEqual(self.scope[name](value), value)


if __name__ == '__main__':
    unittest.main()
