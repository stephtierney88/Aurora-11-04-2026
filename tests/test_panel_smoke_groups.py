"""Scope/compatibility and truthful failure evidence for the panel test runner."""
import json
from pathlib import Path
import tempfile
import subprocess
import unittest

from panel_smoke_groups import GROUPS, LEGACY_FLAGS, GroupLedger, parent_failure_report, resolve_group


class PanelGroupTests(unittest.TestCase):
    def test_memory_scope_does_not_change_existing_groups(self):
        self.assertEqual(resolve_group('memory-cockpit', {}), 'memory-cockpit')
        self.assertEqual(GROUPS['memory-cockpit'], ('memory-cockpit',))
        self.assertNotIn('memory-cockpit', GROUPS['full'])
        self.assertNotIn('memory-cockpit', LEGACY_FLAGS.values())

    def test_annotation_scope_is_explicit_and_does_not_expand_legacy_full(self):
        self.assertEqual(resolve_group('annotations', {}), 'annotations')
        self.assertEqual(GROUPS['annotations'], ('annotations',))
        self.assertNotIn('annotations', GROUPS['full'])
        self.assertNotIn('annotations', LEGACY_FLAGS.values())

    def test_parent_failure_or_timeout_cannot_claim_full_success(self):
        worker = {'status': 'passed', 'legacy_full_suite_passed': True,
                  'components': {'core': {'status': 'passed'}}}
        for error, status in ((RuntimeError('cleanup failure'), 'failed'),
                              (subprocess.TimeoutExpired('fixture', 300), 'interrupted')):
            result = parent_failure_report(worker, error)
            self.assertEqual(result['status'], status)
            self.assertEqual(result['worker_status'], 'passed')
            self.assertFalse(result['legacy_full_suite_passed'])
            self.assertTrue(worker['legacy_full_suite_passed'])
            self.assertEqual(result['components']['core']['status'], 'passed')

    def test_default_and_all_legacy_selectors(self):
        self.assertEqual(resolve_group(env={}), 'full')
        for flag, group in LEGACY_FLAGS.items():
            with self.subTest(group=group):
                self.assertEqual(resolve_group(env={flag: '1'}), group)
                self.assertEqual(resolve_group(group, {flag: '1'}), group)
        self.assertEqual(resolve_group(env={key: '1' for key in LEGACY_FLAGS}), 'read-attachment')

    def test_explicit_scope_cannot_silently_conflict(self):
        with self.assertRaises(ValueError):
            resolve_group('archives', {'AURORA_PANEL_SMOKE_WORKSPACE_ONLY': '1'})
        with self.assertRaises(ValueError):
            resolve_group('misspelled', {})

    def test_partition_retains_every_legacy_component_and_archive_order(self):
        self.assertEqual(set(GROUPS['core']) | set(GROUPS['archives']), set(GROUPS['full']))
        self.assertEqual(GROUPS['archives'], ('transcript-browser', 'archive-adoption', 'attachments'))

    def test_failure_does_not_mark_remaining_groups_passed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'progress.json'
            now = [10.0]
            ledger = GroupLedger(path, 'archives', clock=lambda: now[0])
            ledger.run('setup', lambda: None)
            ledger.begin('transcript-browser'); now[0] = 12.5
            ledger.phase('navigation')
            ledger.fail(RuntimeError('synthetic failure'))
            saved = json.loads(path.read_text())
            self.assertEqual(saved['status'], 'failed')
            self.assertEqual(saved['components']['transcript-browser']['elapsed_seconds'], 2.5)
            self.assertEqual(saved['components']['archive-adoption']['status'], 'pending')
            self.assertEqual(saved['components']['core']['status'], 'not_selected')
            self.assertFalse(saved['legacy_full_suite_passed'])
            self.assertFalse(path.with_suffix('.pending').exists())

    def test_focused_success_is_not_a_full_suite_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = GroupLedger(Path(folder) / 'progress.json', 'workspace')
            ledger.run('setup', lambda: None)
            self.assertEqual(ledger.run('workspace', lambda: 42), 42)
            saved = ledger.snapshot()
            self.assertEqual(saved['status'], 'passed')
            self.assertFalse(saved['legacy_full_suite_passed'])
            self.assertEqual(saved['components']['core']['status'], 'not_selected')
            saved['components']['workspace']['status'] = 'failed'
            self.assertEqual(ledger.snapshot()['components']['workspace']['status'], 'passed')

    def test_running_checkpoint_is_incomplete_until_finished(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'progress.json'
            ledger = GroupLedger(path, 'core')
            ledger.run('setup', lambda: None); ledger.begin('core')
            saved = json.loads(path.read_text())
            self.assertEqual(saved['status'], 'incomplete')
            self.assertEqual(saved['components']['core']['status'], 'running')
            with self.assertRaises(ValueError):
                ledger.begin('layout-persistence')
            ledger.finish(); ledger.run('layout-persistence', lambda: None)
            self.assertEqual(ledger.snapshot()['status'], 'passed')
            self.assertFalse(ledger.snapshot()['legacy_full_suite_passed'])

    def test_full_requires_all_legacy_components(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = GroupLedger(Path(folder) / 'progress.json', 'full')
            ledger.run('setup', lambda: None)
            for name in GROUPS['full']:
                self.assertFalse(ledger.snapshot()['legacy_full_suite_passed'])
                ledger.run(name, lambda: None)
            self.assertTrue(ledger.snapshot()['legacy_full_suite_passed'])
            ledger.fail(RuntimeError('late cleanup failure'))
            self.assertFalse(ledger.snapshot()['legacy_full_suite_passed'])


if __name__ == '__main__':
    unittest.main()
