"""Reviewed operator contracts and the final activation cancellation boundary."""
import unittest
from unittest.mock import patch

from aurora_input_recovery import parse_arguments, describe_contract, RecoveryArchiveCommitUncertain
from aurora_command_contracts import validate_command_arguments, command_failure_stops_batch, reviewed_command_description
import test_aurora_recovery_archive_activation as activation_tests

PREVIEW = 'PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION'
APPLY = 'ACTIVATE_INPUT_RECOVERY_ARCHIVE'


class ArchiveCommandContractTests(unittest.TestCase):
    def test_preview_default_and_bounds(self):
        self.assertEqual(parse_arguments(PREVIEW, []), dict(limit=1000))
        for value in ('1', '10000'):
            self.assertEqual(parse_arguments(PREVIEW, [value]), dict(limit=int(value)))

    def test_apply_requires_exact_acknowledgement(self):
        self.assertEqual(parse_arguments(APPLY, ['1', 'a'*64, 'activate_v3']), dict(limit=1, version='a'*64))
        for args in ([], ['1'], ['1','a'*64], ['1','a'*64,'yes'], ['1','a'*64,'activate_v3','extra']):
            with self.subTest(args=args), self.assertRaises(ValueError): parse_arguments(APPLY, args)

    def test_invalid_limits_and_versions_reject(self):
        for value in ('0', '-1', '10001', '1.0', 'nan', ''):
            with self.subTest(value=value), self.assertRaises(ValueError): parse_arguments(PREVIEW,[value])
        for value in ('', 'A'*64, 'a'*63, '../file', 'g'*64):
            with self.subTest(value=value), self.assertRaises(ValueError): parse_arguments(APPLY,['1',value,'activate_v3'])

    def test_nontext_nul_and_extra_preview_arguments_reject(self):
        for args in ([1], ['1\0'], ['1','extra']):
            with self.subTest(args=args), self.assertRaises(ValueError): parse_arguments(PREVIEW,args)

    def test_both_commands_are_reviewed_and_stop_failed_batches(self):
        for name,args in ((PREVIEW,[]),(APPLY,['1','a'*64,'activate_v3'])):
            validate_command_arguments(name,args)
            self.assertTrue(command_failure_stops_batch(name))
            self.assertEqual(describe_contract(name)['parameter_validation'],'pre_dispatch')
            self.assertIn(name,reviewed_command_description(name)['signature'])
        with self.assertRaises(ValueError): validate_command_arguments(APPLY,['1','a'*64,'yes'])

    def test_uncertain_commit_has_distinct_runtime_type(self):
        self.assertTrue(issubclass(RecoveryArchiveCommitUncertain,RuntimeError))


class ArchiveFinalBoundaryTests(unittest.TestCase):
    def test_cancellation_after_reference_verification_prevents_replace(self):
        # Reuse setup helpers, without inheriting/rerunning the entire service suite.
        fixture=activation_tests.ArchiveActivationTests('test_preview_is_readonly_and_detached')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        verified=fixture.store._verified_archive_index
        cancelled=False
        def verify(**kwargs):
            nonlocal cancelled
            result=verified(**kwargs)
            if kwargs.get('archives') and list(fixture.path.parent.glob('.aurora-input-*.tmp')):
                cancelled=True
            return result
        def check():
            if cancelled: raise InterruptedError('late cancellation')
        with patch.object(fixture.store,'_verified_archive_index',side_effect=verify), \
             self.assertRaisesRegex(InterruptedError,'late cancellation'):
            fixture.apply(check=check)
        self.assertTrue(cancelled)
        fixture.unchanged()


if __name__=='__main__': unittest.main()
